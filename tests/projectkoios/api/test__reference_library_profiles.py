"""Verify reference library profile selection through the API factory.

Routine software checks use a synthetic provider and the pinned References
reader. They do not establish live index support or publication permission.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from projectkoios.api.app import ProjectKoiosApp
from projectkoios.api.config import (
    DeploymentProfile,
    ProjectKoiosAppConfiguration,
)
from projectkoios.api.reference_library import (
    ReferenceCatalogScope,
    ReferenceLibraryDocumentDetail,
    ReferenceLibrarySearchPage,
    ReferenceLibrarySearchResult,
)
from projectkoios.api.reference_library_models import (
    ReferenceCatalogStatus,
    ReferenceCitekeyStatus,
    ReferenceIdentityStatus,
    ReferencePublicationEligibility,
    ReferenceReviewStatus,
    ReferenceSearchStatus,
    ReferenceSourceStatus,
)
from projectkoios.api.reference_library_owner import PublicReferenceCatalog
from projectkoios.references.catalog import ReferenceCatalog
from projectkoios.references.catalog.documents import (
    ReferenceDocumentBinding,
    ReferenceDocumentReader,
    ReferenceDocumentRegistry,
)
from projectkoios.references.filesystem.root.preflight.storage import (
    RootStorageClass,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Library:
    """Supply synthetic owner records with deliberately private coverage.

    Parameters
    ----------
    audience
        Required scope for this client; a wrong scope fails the test.
    eligibility
        Independent publication decision returned for both reads.
    """

    audience: ReferenceCatalogScope
    eligibility: ReferencePublicationEligibility

    def documents(
        self, *, scope: ReferenceCatalogScope
    ) -> tuple[ReferenceLibraryDocumentDetail, ...]:
        """Provide one record so a public filter cannot pass vacuously."""
        return (self.document(document_id="doc-01", scope=scope),)

    def document(
        self, *, document_id: str, scope: ReferenceCatalogScope
    ) -> ReferenceLibraryDocumentDetail:
        """Return an indexed record whether or not publication is allowed."""
        assert scope is self.audience
        return ReferenceLibraryDocumentDetail(
            document_id=document_id,
            filename="example.pdf",
            title="Example",
            collection_id="catalog",
            collection_label="Catalog",
            source_asset_count=1,
            source_status=ReferenceSourceStatus.OBSERVED_SOURCE_COPY,
            review_status=ReferenceReviewStatus.NOT_ESTABLISHED,
            catalog_status=ReferenceCatalogStatus.CATALOGED,
            identity_status=ReferenceIdentityStatus.UNACCEPTED_CANDIDATE,
            citekey_status=ReferenceCitekeyStatus.PROPOSED_NONCANONICAL,
            publication_eligibility=self.eligibility,
            search_status=ReferenceSearchStatus.INDEXED,
            search_status_reason="operator-only coverage",
            indexed_page_count=11,
            searchable_page_count=9,
            source_available=True,
            transcript_available=True,
            entry_type="book",
            authors=("Example, Ada",),
            year="2026",
        )

    def search(
        self, *, query: str, limit: int, offset: int
    ) -> ReferenceLibrarySearchPage:
        """Return one page for the CONTROL query, never a live search."""
        assert self.audience is ReferenceCatalogScope.CONTROL
        assert (query, limit, offset) == ("example", 5, 0)
        return ReferenceLibrarySearchPage(
            query=query,
            limit=limit,
            offset=offset,
            total_hits=1,
            next_offset=None,
            results=(
                ReferenceLibrarySearchResult(
                    document_id="doc-01",
                    filename="example.pdf",
                    title="Example",
                    rank=1,
                    score=2.5,
                    physical_page=3,
                    printed_page_label="iii",
                    snippet="An example.",
                    source_available=True,
                    transcript_available=False,
                ),
            ),
        )


class TestReferenceLibraryProfiles:
    """Exercise the application boundary rather than standalone routers."""

    def test_public_owner(self, *, tmp_path: Path) -> None:
        """Require empty PUBLIC reads from the real pinned reader.

        Parameters
        ----------
        tmp_path
            Isolates a synthetic binding. No CONTROL catalog exists, so a
            private fallback could not provide the expected empty collection.
        """
        catalog: ReferenceCatalog = ReferenceCatalog(
            path=tmp_path / "absent.sqlite3",
            storage_class=RootStorageClass.LOCAL,
        )
        reader: ReferenceDocumentReader = ReferenceDocumentReader(
            catalog=catalog,
            registry=ReferenceDocumentRegistry(
                bindings=(
                    ReferenceDocumentBinding(
                        document_id="doc-01",
                        proposed_citekey="Example",
                        collection_id="catalog",
                        collection_label="Catalog",
                        filename="example.pdf",
                    ),
                )
            ),
        )
        client: TestClient = TestClient(
            app=ProjectKoiosApp.create_app(
                configuration=ProjectKoiosAppConfiguration(
                    deployment_profile=DeploymentProfile.PUBLIC
                ),
                reference_catalog=PublicReferenceCatalog(reader=reader),
            )
        )
        response: Response = client.get(url="/api/references")
        assert response.status_code == 200
        assert response.json() == {"total_documents": 0, "documents": []}
        assert client.get(url="/api/references/doc-01").status_code == 404
        assert not (tmp_path / "absent.sqlite3").exists()

    def test_public_projection(
        self, *, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An eligible title cannot publish CONTROL links or index coverage.

        Parameters
        ----------
        monkeypatch
            Supply invalid private settings for this test only; constructing
            a public app must not depend on a private processing store.
        """
        monkeypatch.setenv(name="KOIOS_REFERENCE_CORPUS_ROOT", value="")
        provider: _Library = _Library(
            audience=ReferenceCatalogScope.PUBLIC,
            eligibility=ReferencePublicationEligibility.ELIGIBLE,
        )
        client: TestClient = TestClient(
            app=ProjectKoiosApp.create_app(
                configuration=ProjectKoiosAppConfiguration(
                    deployment_profile=DeploymentProfile.PUBLIC
                ),
                reference_catalog=provider,
                reference_search=provider,
            )
        )
        listing: Response = client.get(url="/api/references")
        detail: Response = client.get(url="/api/references/doc-01")
        assert listing.status_code == detail.status_code == 200
        assert listing.json()["total_documents"] == 1
        for entry in (listing.json()["documents"][0], detail.json()):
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
    def test_public_rejects_unadmitted_records(self, *, url: str) -> None:
        """Require a sanitized failure for an owner returning a candidate.

        Parameters
        ----------
        url
            Public read to exercise with a nonempty, ineligible projection.
        """
        client: TestClient = TestClient(
            app=ProjectKoiosApp.create_app(
                configuration=ProjectKoiosAppConfiguration(
                    deployment_profile=DeploymentProfile.PUBLIC
                ),
                reference_catalog=_Library(
                    audience=ReferenceCatalogScope.PUBLIC,
                    eligibility=ReferencePublicationEligibility.NOT_ESTABLISHED,
                ),
            )
        )
        response: Response = client.get(url=url)
        assert response.status_code == 502
        assert response.json() == {
            "detail": "reference owner returned an invalid projection"
        }

    def test_control_projection(self) -> None:
        """Admit private coverage but do not infer a transcript from a PDF.

        Compare the injected catalog and page citation to fixed owner values;
        successful routing does not establish a working production index.
        """
        provider: _Library = _Library(
            audience=ReferenceCatalogScope.CONTROL,
            eligibility=ReferencePublicationEligibility.NOT_ESTABLISHED,
        )
        client: TestClient = TestClient(
            app=ProjectKoiosApp.create_app(
                configuration=ProjectKoiosAppConfiguration(
                    deployment_profile=DeploymentProfile.CONTROL
                ),
                reference_catalog=provider,
                reference_search=provider,
            )
        )
        detail: Response = client.get(url="/api/references/doc-01")
        assert detail.status_code == 200
        assert detail.json()["searchable_page_count"] == 9
        assert detail.json()["publication_eligibility"] == "not-established"
        response: Response = client.get(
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

    def test_control_unconfigured(self) -> None:
        """Require missing providers to report unavailability, not zero hits."""
        client: TestClient = TestClient(
            app=ProjectKoiosApp.create_app(
                configuration=ProjectKoiosAppConfiguration(
                    deployment_profile=DeploymentProfile.CONTROL
                )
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
