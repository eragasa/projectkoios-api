"""Verify reference library profile selection through the API factory.

Routine software checks use a synthetic provider and the pinned References
reader. They do not establish live index support or publication permission.
"""

from __future__ import annotations

import dataclasses
import pathlib

import fastapi.testclient as testclient
import httpx2
import projectkoios.api.app as application
import projectkoios.api.config as config
import projectkoios.api.reference_library as library
import projectkoios.api.reference_library_models as models
import projectkoios.api.reference_library_owner as owner
import projectkoios.references.catalog as catalogs
import projectkoios.references.catalog.documents as reference_documents
import projectkoios.references.filesystem.root.preflight.storage as storage
import pytest


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _Library:
    """Supply synthetic owner records with deliberately private coverage.

    Parameters
    ----------
    audience
        Required scope for this client; a wrong scope fails the test.
    eligibility
        Independent publication decision returned for both reads.
    review_status
        Presence of review evidence, independent of publication and access.
    searchable_pages
        Owner count within the eleven indexed pages, or a malformed value.
    echoed_query, total_hits, next_offset
        Independent owner metadata, including inconsistent page windows.
    include_hit, score
        Whether to return the synthetic citation and its reported relevance.
    corrupt_flag
        Simulate an injected owner bypassing record construction checks.
    """

    audience: library.ReferenceCatalogScope
    eligibility: models.ReferencePublicationEligibility
    review_status: models.ReferenceReviewStatus = (
        models.ReferenceReviewStatus.NOT_ESTABLISHED
    )
    searchable_pages: int = 9
    echoed_query: str = "example"
    total_hits: int = 1
    next_offset: int | None = None
    include_hit: bool = True
    score: float = 2.5
    corrupt_flag: str | None = None

    def documents(
        self, *, scope: library.ReferenceCatalogScope
    ) -> tuple[library.ReferenceLibraryDocumentDetail, ...]:
        """Provide one record so a public filter cannot pass vacuously.

        Parameters
        ----------
        scope
            Application-selected audience, never a query parameter.

        Returns
        -------
        tuple[ReferenceLibraryDocumentDetail, ...]
            Ordered records admitted for the selected audience.
        """
        return (self.document(document_id="doc-01", scope=scope),)

    def document(
        self, *, document_id: str, scope: library.ReferenceCatalogScope
    ) -> library.ReferenceLibraryDocumentDetail:
        """Return an indexed record whether or not publication is allowed.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.
        scope
            Application-selected audience, never a query parameter.

        Returns
        -------
        ReferenceLibraryDocumentDetail
            Matching bibliographic detail with the same audience limits.
        """
        assert scope is self.audience
        record: library.ReferenceLibraryDocumentDetail
        record = library.ReferenceLibraryDocumentDetail(
            document_id=document_id,
            filename="example.pdf",
            title="Example",
            collection_id="catalog",
            collection_label="Catalog",
            source_asset_count=1,
            source_status=models.ReferenceSourceStatus.OBSERVED_SOURCE_COPY,
            review_status=self.review_status,
            catalog_status=models.ReferenceCatalogStatus.CATALOGED,
            identity_status=models.ReferenceIdentityStatus.UNACCEPTED_CANDIDATE,
            citekey_status=models.ReferenceCitekeyStatus.PROPOSED_NONCANONICAL,
            publication_eligibility=self.eligibility,
            search_status=models.ReferenceSearchStatus.INDEXED,
            search_status_reason="operator-only coverage",
            indexed_page_count=11,
            searchable_page_count=self.searchable_pages,
            source_available=True,
            transcript_available=True,
            entry_type="book",
            authors=("Example, Ada",),
            year="2026",
        )
        if self.corrupt_flag is not None:
            object.__setattr__(record, self.corrupt_flag, "false")
        return record

    def search(
        self, *, query: str, limit: int, offset: int
    ) -> library.ReferenceLibrarySearchPage:
        """Return one page for the CONTROL query, never a live search.

        Parameters
        ----------
        query
            Bounded query supplied by the caller.
        limit
            Maximum number of matching records to return.
        offset
            Number of matching records to skip.

        Returns
        -------
        ReferenceLibrarySearchPage
            Owner-ranked results with a bounded continuation offset.
        """
        assert self.audience is library.ReferenceCatalogScope.CONTROL
        assert (query, limit) == ("example", 5)
        page: library.ReferenceLibrarySearchPage = (
            library.ReferenceLibrarySearchPage(
                query=self.echoed_query,
                limit=limit,
                offset=offset,
                total_hits=self.total_hits,
                next_offset=self.next_offset,
                results=(
                    library.ReferenceLibrarySearchResult(
                        document_id="doc-01",
                        filename="example.pdf",
                        title="Example",
                        rank=offset + 1,
                        score=self.score,
                        physical_page=3,
                        printed_page_label="iii",
                        snippet="An example.",
                        source_available=True,
                        transcript_available=False,
                    ),
                )
                if self.include_hit
                else (),
            )
        )
        if self.corrupt_flag is not None:
            object.__setattr__(page.results[0], self.corrupt_flag, "false")
        return page


@pytest.mark.usefixtures("isolated_api_environment")
class TestReferenceLibraryProfiles:
    """Exercise the application boundary rather than standalone routers."""

    def test__reference_library__public_owner(
        self, *, tmp_path: pathlib.Path
    ) -> None:
        """Require empty PUBLIC reads from the real pinned reader.

        Parameters
        ----------
        tmp_path
            Isolates a synthetic binding. No CONTROL catalog exists, so a
            private fallback could not provide the expected empty collection.
        """
        catalog: catalogs.ReferenceCatalog = catalogs.ReferenceCatalog(
            path=tmp_path / "absent.sqlite3",
            storage_class=storage.RootStorageClass.LOCAL,
        )
        reader: reference_documents.ReferenceDocumentReader = (
            reference_documents.ReferenceDocumentReader(
                catalog=catalog,
                registry=reference_documents.ReferenceDocumentRegistry(
                    bindings=(
                        reference_documents.ReferenceDocumentBinding(
                            document_id="doc-01",
                            proposed_citekey="Example",
                            collection_id="catalog",
                            collection_label="Catalog",
                            filename="example.pdf",
                        ),
                    )
                ),
            )
        )
        client: testclient.TestClient = testclient.TestClient(
            app=application.ProjectKoiosApp.create_app(
                configuration=config.ProjectKoiosAppConfiguration(
                    deployment_profile=config.DeploymentProfile.PUBLIC
                ),
                reference_catalog=owner.PublicReferenceCatalog(reader=reader),
            )
        )
        response: httpx2.Response = client.get(url="/api/references")
        assert response.status_code == 200
        assert response.json() == {"total_documents": 0, "documents": []}
        assert client.get(url="/api/references/doc-01").status_code == 404
        assert not (tmp_path / "absent.sqlite3").exists()

    @pytest.mark.parametrize(
        "status",
        [
            pytest.param("not-established", id="no-review-evidence"),
            pytest.param("recorded", id="review-evidence-present"),
        ],
    )
    def test__reference_library__public_projection(
        self, *, monkeypatch: pytest.MonkeyPatch, status: str
    ) -> None:
        """An eligible title cannot publish CONTROL links or index coverage.

        Parameters
        ----------
        monkeypatch
            Supply invalid private settings for this test only; constructing
            a public app must not depend on a private processing store.
        status
            Expected wire status for an independently eligible record.
        """
        monkeypatch.setenv(name="KOIOS_REFERENCE_CORPUS_ROOT", value="")
        provider: _Library = _Library(
            audience=library.ReferenceCatalogScope.PUBLIC,
            eligibility=models.ReferencePublicationEligibility.ELIGIBLE,
            review_status=models.ReferenceReviewStatus(value=status),
        )
        client: testclient.TestClient = testclient.TestClient(
            app=application.ProjectKoiosApp.create_app(
                configuration=config.ProjectKoiosAppConfiguration(
                    deployment_profile=config.DeploymentProfile.PUBLIC
                ),
                reference_catalog=provider,
                reference_search=provider,
            )
        )
        listing: httpx2.Response = client.get(url="/api/references")
        detail: httpx2.Response = client.get(url="/api/references/doc-01")
        assert listing.status_code == detail.status_code == 200
        assert listing.json()["total_documents"] == 1
        for entry in (listing.json()["documents"][0], detail.json()):
            assert entry["review_status"] == status
            assert entry["publication_eligibility"] == "eligible"
            assert entry["detail_href"] == "/api/references/doc-01"
            assert entry["search_status"] == "excluded"
            assert entry["search_status_reason"] == (
                "Private search is unavailable in the public profile."
            )
            assert entry["indexed_page_count"] == 0
            assert entry["searchable_page_count"] == 0
            assert entry["reader_href"] is None
            assert entry["source_href"] is None
            assert entry["transcript_href"] is None
        assert (
            client.get(url="/reference-search?query=example").status_code == 404
        )
        assert (
            client.get(url="/transcript-processing/runs/active").status_code
            == 404
        )

    @pytest.mark.parametrize(
        "url",
        [
            pytest.param("/api/references", id="collection"),
            pytest.param("/api/references/doc-01", id="detail"),
        ],
    )
    @pytest.mark.parametrize(
        "status",
        [
            pytest.param("not-established", id="no-review-evidence"),
            pytest.param("recorded", id="review-evidence-present"),
        ],
    )
    def test__reference_library__public_rejects_unadmitted_records(
        self, *, url: str, status: str
    ) -> None:
        """Require a sanitized failure for an owner returning a candidate.

        Parameters
        ----------
        url
            Public read to exercise with a nonempty, ineligible projection.
        status
            Neither absence nor presence of review establishes eligibility.
        """
        client: testclient.TestClient = testclient.TestClient(
            app=application.ProjectKoiosApp.create_app(
                configuration=config.ProjectKoiosAppConfiguration(
                    deployment_profile=config.DeploymentProfile.PUBLIC
                ),
                reference_catalog=_Library(
                    audience=library.ReferenceCatalogScope.PUBLIC,
                    eligibility=models.ReferencePublicationEligibility.NOT_ESTABLISHED,
                    review_status=models.ReferenceReviewStatus(value=status),
                ),
            )
        )
        response: httpx2.Response = client.get(url=url)
        assert response.status_code == 502
        assert response.json() == {
            "detail": "reference owner returned an invalid projection"
        }

    @pytest.mark.parametrize(
        "searchable_pages",
        [
            pytest.param(True, id="boolean-count"),
            pytest.param(12, id="more-searchable-than-indexed"),
        ],
    )
    def test__reference_library__rejects_invalid_coverage(
        self,
        *,
        searchable_pages: int,
        isolated_control_configuration: config.ProjectKoiosAppConfiguration,
    ) -> None:
        """Require valid page counts before displaying CONTROL coverage.

        Parameters
        ----------
        isolated_control_configuration
            No resolver or file owners to supply fallback coverage.
        searchable_pages
            A Boolean masquerading as a count or a count above the known
            eleven indexed pages. Neither may become an HTTP success.
        """
        client: testclient.TestClient = testclient.TestClient(
            app=application.ProjectKoiosApp.create_app(
                configuration=isolated_control_configuration,
                reference_catalog=_Library(
                    audience=library.ReferenceCatalogScope.CONTROL,
                    eligibility=models.ReferencePublicationEligibility.NOT_ESTABLISHED,
                    searchable_pages=searchable_pages,
                ),
            )
        )
        response: httpx2.Response = client.get(url="/api/references/doc-01")
        assert response.status_code == 502
        assert response.json() == {
            "detail": "reference owner returned an invalid projection"
        }

    def test__reference_library__control_projection(
        self,
        *,
        isolated_control_configuration: config.ProjectKoiosAppConfiguration,
    ) -> None:
        """Admit private coverage but do not infer a transcript from a PDF.

        Compare the injected catalog and page citation to fixed owner values;
        successful routing does not establish a working production index.

        Parameters
        ----------
        isolated_control_configuration
            Explicitly disconnected resolver and document stores.
        """
        provider: _Library = _Library(
            audience=library.ReferenceCatalogScope.CONTROL,
            eligibility=models.ReferencePublicationEligibility.NOT_ESTABLISHED,
        )
        client: testclient.TestClient = testclient.TestClient(
            app=application.ProjectKoiosApp.create_app(
                configuration=isolated_control_configuration,
                reference_catalog=provider,
                reference_search=provider,
            )
        )
        detail: httpx2.Response = client.get(url="/api/references/doc-01")
        assert detail.status_code == 200
        assert detail.json()["searchable_page_count"] == 9
        assert detail.json()["publication_eligibility"] == "not-established"
        response: httpx2.Response = client.get(
            url="/reference-search?query=example&limit=5"
        )
        assert response.status_code == 200
        assert response.json()["results"] == [
            {
                "rank": 1,
                "score": 2.5,
                "document_id": "doc-01",
                "filename": "example.pdf",
                "title": "Example",
                "physical_page": 3,
                "printed_page_label": "iii",
                "snippet": "An example.",
                "catalog_document_href": "/api/references/doc-01",
                "pdf_page_href": (
                    "/transcript-processing/documents/doc-01/source#page=3"
                ),
                "transcript_page_href": None,
                "reader_href": None,
            }
        ]

    @pytest.mark.parametrize(
        "echoed_query,total_hits,next_offset,include_hit,score",
        [
            pytest.param("earlier", 1, None, True, 2.5, id="stale-query"),
            pytest.param("example", 0, None, True, 2.5, id="hit-past-total"),
            pytest.param("example", 1, 0, False, 2.5, id="stalled-cursor"),
            pytest.param("example", 3, 2, True, 2.5, id="skipped-rank"),
            pytest.param("example", 1, 1, True, 2.5, id="cursor-after-end"),
            pytest.param("example", True, None, True, 2.5, id="boolean-total"),
            pytest.param("example", 1, None, True, True, id="boolean-score"),
            pytest.param("example", 1, None, True, -1.0, id="negative-score"),
            pytest.param(
                "example", 1, None, True, float("inf"), id="infinite-score"
            ),
        ],
    )
    def test__reference_library__rejects_invalid_search_pages(
        self,
        *,
        isolated_control_configuration: config.ProjectKoiosAppConfiguration,
        echoed_query: str,
        total_hits: int,
        next_offset: int | None,
        include_hit: bool,
        score: float,
    ) -> None:
        """Reject malformed owner pages without disclosing a snippet.

        Parameters
        ----------
        isolated_control_configuration
            No resolver or file owners to mask a bad provider result.
        echoed_query, total_hits, next_offset
            Metadata for a stale query, impossible count or stalled cursor.
        include_hit, score
            Citation presence and owner score. Booleans must not become
            numeric counts or relevance scores at the HTTP boundary.
        """
        provider: _Library = _Library(
            audience=library.ReferenceCatalogScope.CONTROL,
            eligibility=models.ReferencePublicationEligibility.NOT_ESTABLISHED,
            echoed_query=echoed_query,
            total_hits=total_hits,
            next_offset=next_offset,
            include_hit=include_hit,
            score=score,
        )
        client: testclient.TestClient = testclient.TestClient(
            app=application.ProjectKoiosApp.create_app(
                configuration=isolated_control_configuration,
                reference_search=provider,
            )
        )
        response: httpx2.Response = client.get(
            url="/reference-search?query=example&limit=5"
        )
        assert response.status_code == 502
        assert response.json() == {
            "detail": "reference owner returned an invalid projection"
        }

    @pytest.mark.parametrize(
        "offset,next_offset,rank",
        [
            pytest.param(999, 1000, 1000, id="last-allowed-cursor"),
            pytest.param(1000, None, 1001, id="stop-at-offset-cap"),
        ],
    )
    def test__reference_library__bounded_search_continuation(
        self,
        *,
        offset: int,
        next_offset: int | None,
        rank: int,
        isolated_control_configuration: config.ProjectKoiosAppConfiguration,
    ) -> None:
        """Check the last two legal offsets with more hits still available.

        Parameters
        ----------
        isolated_control_configuration
            No resolver or file owners outside this synthetic index.
        offset, next_offset, rank
            Requested window, expected continuation and one-based global
            rank. The synthetic owner has 1,002 hits so the final cursor
            disappears because of the offset cap, not index exhaustion.
        """
        client: testclient.TestClient = testclient.TestClient(
            app=application.ProjectKoiosApp.create_app(
                configuration=isolated_control_configuration,
                reference_search=_Library(
                    audience=library.ReferenceCatalogScope.CONTROL,
                    eligibility=models.ReferencePublicationEligibility.NOT_ESTABLISHED,
                    total_hits=1_002,
                    next_offset=next_offset,
                ),
            )
        )
        response: httpx2.Response = client.get(
            url=f"/reference-search?query=example&limit=5&offset={offset}"
        )
        assert response.status_code == 200
        assert response.json()["offset"] == offset
        assert response.json()["next_offset"] == next_offset
        assert response.json()["total_hits"] == 1_002
        assert response.json()["result_count"] == 1
        assert response.json()["results"][0]["rank"] == rank

    def test__reference_library__empty_window_after_last_hit(
        self,
        *,
        isolated_control_configuration: config.ProjectKoiosAppConfiguration,
    ) -> None:
        """Allow an empty page past the last hit without offering a cursor.

        Parameters
        ----------
        isolated_control_configuration
            Only the synthetic one-hit provider can contribute results.
        """
        client: testclient.TestClient = testclient.TestClient(
            app=application.ProjectKoiosApp.create_app(
                configuration=isolated_control_configuration,
                reference_search=_Library(
                    audience=library.ReferenceCatalogScope.CONTROL,
                    eligibility=models.ReferencePublicationEligibility.NOT_ESTABLISHED,
                    total_hits=1,
                    include_hit=False,
                ),
            )
        )
        response: httpx2.Response = client.get(
            url="/reference-search?query=example&limit=5&offset=5"
        )
        assert response.status_code == 200
        assert response.json() == {
            "query": "example",
            "limit": 5,
            "offset": 5,
            "total_hits": 1,
            "next_offset": None,
            "result_count": 0,
            "results": [],
        }

    @pytest.mark.parametrize(
        "flag",
        [
            pytest.param("source_available", id="source"),
            pytest.param("transcript_available", id="transcript"),
        ],
    )
    def test__resource_flags__invalid_owner_cannot_issue_links(
        self,
        *,
        flag: str,
        isolated_control_configuration: config.ProjectKoiosAppConfiguration,
    ) -> None:
        """Reject truthy text in a permission before building any URL.

        Parameters
        ----------
        isolated_control_configuration
            Disable unrelated resources independently of the injected flags.
        flag
            Permission replaced after construction to simulate a malformed
            external provider. Require the same closed error on all reads.
        """
        provider: _Library = _Library(
            audience=library.ReferenceCatalogScope.CONTROL,
            eligibility=models.ReferencePublicationEligibility.NOT_ESTABLISHED,
            corrupt_flag=flag,
        )
        client: testclient.TestClient = testclient.TestClient(
            app=application.ProjectKoiosApp.create_app(
                configuration=isolated_control_configuration,
                reference_catalog=provider,
                reference_search=provider,
            )
        )
        for url in (
            "/api/references",
            "/api/references/doc-01",
            "/reference-search?query=example&limit=5",
        ):
            response: httpx2.Response = client.get(url=url)
            assert response.status_code == 502
            assert response.json() == {
                "detail": "reference owner returned an invalid projection"
            }

    def test__resource_flags__records_require_exact_booleans(self) -> None:
        """Reconstruct both record types with integer or text permissions.

        Dataclasses call their real validation hooks on replacement. Values
        equal to True or commonly read as false cannot stand for permission.
        """
        provider: _Library = _Library(
            audience=library.ReferenceCatalogScope.CONTROL,
            eligibility=models.ReferencePublicationEligibility.NOT_ESTABLISHED,
        )
        document: library.ReferenceLibraryDocumentDetail = provider.document(
            document_id="doc-01", scope=library.ReferenceCatalogScope.CONTROL
        )
        hit: library.ReferenceLibrarySearchResult = provider.search(
            query="example", limit=5, offset=0
        ).results[0]
        with pytest.raises(library.ReferenceLibraryMalformed):
            dataclasses.replace(document, source_available=1)  # type: ignore[arg-type]
        with pytest.raises(library.ReferenceLibraryMalformed):
            dataclasses.replace(hit, transcript_available="false")  # type: ignore[arg-type]

    def test__processing__only_implicit_control_reads_environment(
        self,
        *,
        monkeypatch: pytest.MonkeyPatch,
        isolated_control_configuration: config.ProjectKoiosAppConfiguration,
    ) -> None:
        """Discover processing paths only on explicit CONTROL startup.

        Parameters
        ----------
        isolated_control_configuration
            Explicit roots override the test setting until removed.
        monkeypatch
            An invalid optional root signals any unwanted environment read.
            Explicit configuration, PUBLIC and OpenAPI must all ignore it.
        """
        monkeypatch.setenv(name="KOIOS_REFERENCE_CORPUS_ROOT", value="")
        explicit: config.ReferencePageResolutionConfiguration = (
            config.ReferencePageResolutionConfiguration()
        )
        assert explicit.corpus_root is None
        application.ProjectKoiosApp.create_app(
            configuration=isolated_control_configuration
        )
        implicit: config.ProjectKoiosAppConfiguration = dataclasses.replace(
            isolated_control_configuration, reference_page_resolution=None
        )
        application.ProjectKoiosApp.create_app(
            configuration=dataclasses.replace(
                implicit, deployment_profile=config.DeploymentProfile.PUBLIC
            )
        )
        with pytest.raises(ValueError, match="KOIOS_REFERENCE_CORPUS_ROOT"):
            application.ProjectKoiosApp.create_app(configuration=implicit)

    def test__reference_library__control_unconfigured(
        self,
        *,
        isolated_control_configuration: config.ProjectKoiosAppConfiguration,
    ) -> None:
        """Require missing providers to report unavailability, not zero hits.

        With no provider, valid reads return 503. Invalid query bounds are
        still a request error, independent of any live service.

        Parameters
        ----------
        isolated_control_configuration
            No resolver or document roots and no injected provider.
        """
        client: testclient.TestClient = testclient.TestClient(
            app=application.ProjectKoiosApp.create_app(
                configuration=isolated_control_configuration
            )
        )
        assert client.get(url="/api/references").status_code == 503
        assert client.get(url="/api/references/doc-01").status_code == 503
        assert (
            client.get(url="/reference-search?query=example").status_code == 503
        )
        assert (
            client.get(url="/reference-search?query=x&limit=51").status_code
            == 422
        )
