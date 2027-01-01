"""Verify the CONTROL reference library composition across owner and HTTP.

Routine software verification with invented SQLite rows and generated PDFs.
This does not verify an operator's crosswalk, a live corpus, publication
approval or the scientific meaning of retrieved text.
"""

from __future__ import annotations

import dataclasses
import hashlib
import pathlib
from collections.abc import Callable

import fastapi.testclient as clients
import httpx2
import projectkoios.api.app as application
import projectkoios.api.config as config
import projectkoios.api.control_reference_library as adapter
import projectkoios.api.reference_library as ports
import projectkoios.api.reference_library_owner as public
import projectkoios.ingestion.artifact.managed.inventory as inventory
import projectkoios.ingestion.artifact.managed.media.type as media
import projectkoios.ingestion.artifact.managed.reference as artifacts
import projectkoios.ingestion.artifact.managed.verification.actionizer as verify  # noqa: E501
import projectkoios.ingestion.artifact.managed.verification.request as requests
import projectkoios.ingestion.artifact.managed.verification.result as results
import projectkoios.ingestion.integrations.disk.artifact.managed.binding as disk_bindings  # noqa: E501
import projectkoios.ingestion.integrations.disk.artifact.managed.provider as disk  # noqa: E501
import projectkoios.ingestion.page.projection.publication.configuration as settings  # noqa: E501
import projectkoios.ingestion.page.projection.publication.evidence as evidence
import projectkoios.ingestion.page.projection.publication.production as production  # noqa: E501
import projectkoios.ingestion.page.projection.publication.status as status
import projectkoios.references.catalog as catalog
import projectkoios.references.catalog.documents as documents
import projectkoios.references.filesystem.root.preflight.storage as storage
import projectkoios.references.identity as identity
import projectkoios.references.models as records
import projectkoios.search.page_projection_chunking as chunking
import projectkoios.search.reference_library as search
import pymupdf
import pytest


@pytest.mark.usefixtures("isolated_api_environment")
class TestControlReferenceLibraryComposition:
    """Check how profile selection, owner admission and HTTP results agree."""

    def _projection(
        self,
        *,
        root: pathlib.Path,
        document_id: str,
        filename: str,
        pages: tuple[str, ...],
    ) -> search.IndexedProjection:
        """Produce fresh evidence from synthetic pages for HTTP search tests.

        Parameters
        ----------
        root
            Per-test directory for the bounded disk verification provider.
        document_id, filename
            Invented catalog keys, not derived from ingestion identities.
        pages
            Each string occupies its own physical page, including blanks.

        Returns
        -------
        IndexedProjection
            Verified producer input, not a catalog admission decision.
        """
        # PyMuPDF's Document constructor has no argument annotations.
        new_pdf: Callable[[], pymupdf.Document] = pymupdf.open
        with new_pdf() as pdf:
            for text in pages:
                page: pymupdf.Page = pdf.new_page()
                if text:
                    page.insert_text(point=(72, 72), text=text)
            content: bytes = pdf.tobytes(no_new_id=True)
        (root / filename).write_bytes(data=content)
        artifact: artifacts.ManagedArtifactReference = (
            artifacts.ManagedArtifactReference(
                sha256=hashlib.sha256(content).hexdigest(),
                byte_length=len(content),
                media_type=media.ManagedArtifactMediaType.APPLICATION_PDF,
            )
        )
        provider: disk.DiskManagedArtifactByteProvider = (
            disk.DiskManagedArtifactByteProvider(
                root=root,
                bindings=disk_bindings.DiskManagedArtifactBindingInventory(
                    disk_bindings.DiskManagedArtifactBinding(
                        artifact_id=artifact.artifact_id, relative_path=filename
                    )
                ),
                authority_id="synthetic",
            )
        )
        verification: results.ManagedArtifactVerificationResult = (
            verify.ManagedArtifactVerificationActionizer(
                provider=provider
            ).action(
                request=requests.ManagedArtifactVerificationRequest(
                    references=inventory.ManagedArtifactReferenceInventory(
                        artifact
                    ),
                    provider_implementation_id=provider.implementation_id,
                    authority_id="synthetic",
                    maximum_artifact_bytes=len(content),
                    maximum_aggregate_bytes=len(content),
                    stream_chunk_bytes=256,
                )
            )
        )
        proof: evidence.PageProjectionPublicationEvidence
        proof = production.derive_native_pdf_publication_evidence(
            content=content,
            source_artifact=artifact,
            artifact_verification=verification,
            configuration=settings.PageProjectionPublicationConfiguration(
                profile=status.PageProjectionPublicationProfile.NATIVE_PDF_TEXT_V1,
                authority_id="synthetic",
                maximum_page_count=3,
                maximum_block_count=10,
            ),
            pipeline_configuration_id="synthetic:1",
            maximum_page_count=3,
            maximum_block_count=10,
        )
        return search.IndexedProjection(
            document_id=document_id,
            filename=filename,
            request=chunking.PageProjectionChunkingRequest(
                projection_result=proof.enrichment.request.projection
            ),
        )

    @pytest.fixture
    def inputs(
        self, *, tmp_path: pathlib.Path
    ) -> ports.ControlReferenceLibraryInputs:
        """Create one complete four-document snapshot per test.

        Parameters
        ----------
        tmp_path
            Fresh directory for the real SQLite reader and PDF producer.

        Returns
        -------
        ControlReferenceLibraryInputs
            Two indexed books and two independently decided non-indexed
            entries. No processing resources or publication rights exist.
        """
        first: search.IndexedProjection = self._projection(
            root=tmp_path,
            document_id="doc-01",
            filename="ash.pdf",
            pages=("Signal north.",),
        )
        second: search.IndexedProjection = self._projection(
            root=tmp_path,
            document_id="doc-02",
            filename="elm.pdf",
            pages=("Signal signal east.", "", "Signal south."),
        )
        store: catalog.ReferenceCatalog = catalog.ReferenceCatalog(
            path=tmp_path / "synthetic.sqlite3",
            storage_class=storage.RootStorageClass.LOCAL,
        )
        store.initialize()
        bindings: list[documents.ReferenceDocumentBinding] = []
        producer: identity.ProducerIdentity = identity.ProducerIdentity(
            name="fixture", version="1"
        )
        for number, name in enumerate(("Ash", "Elm", "Oak", "Yew"), start=1):
            key: str = name.lower()
            filename: str = f"{key}.pdf"
            entry: str = f"@book{{{key}, title={{{name}}}}}"
            observation: identity.SourceBibliographyObservation = (
                identity.SourceBibliographyObservation.create(
                    source_id="catalog-collection:books",
                    asserted_source_revision=None,
                    source_path="books.bib",
                    bibliography_bytes=entry.encode(),
                    entry_index=0,
                    observed_citekey=key,
                    verbatim_entry=entry,
                    parser=producer,
                )
            )
            candidate: identity.ReferenceCandidate = (
                identity.ReferenceCandidate.create(
                    proposed_citekey=key,
                    entry_type="book",
                    title=name,
                    authors=("Lee, Ada",),
                    year="2024",
                    source_observation_ids=(observation.observation_id,),
                    generator=producer,
                )
            )
            store.import_candidates(
                candidates=(candidate,), observations=(observation,)
            )
            # Pending/excluded assets have catalog observations but no index
            # files. Neither a source observation nor index coverage is a link.
            asset: bytes = (
                (tmp_path / filename).read_bytes()
                if number <= 2
                else name.encode()
            )
            store.record_source_asset(
                asset=records.SourceAssetRecord(
                    candidate_id=candidate.candidate_id,
                    proposed_citekey=key,
                    identity_status=candidate.lifecycle_status,
                    citekey_status=candidate.citekey_status,
                    sha256=hashlib.sha256(asset).hexdigest(),
                    byte_size=len(asset),
                    root_alias="synthetic",
                    relative_path=f"books/{filename}",
                    rights_status="not-assessed",
                    asset_status="observed-source-copy",
                )
            )
            bindings.append(
                documents.ReferenceDocumentBinding(
                    document_id=f"doc-{number:02}",
                    proposed_citekey=key,
                    collection_id="books",
                    collection_label="Books",
                    filename=filename,
                )
            )
        registry: documents.ReferenceDocumentRegistry = (
            documents.ReferenceDocumentRegistry(bindings=tuple(bindings))
        )
        # Specify each key and disposition independently; reverse the index
        # order so joining on tuple position would select the wrong PDF.
        crosswalk: search.LibraryCrosswalk = search.LibraryCrosswalk(
            registry_id=registry.registry_id,
            bindings=(
                search.CoverageBinding(
                    document_id="doc-01",
                    filename="ash.pdf",
                    status=search.CoverageStatus.INDEXED,
                    page_projection_result_id=first.request.projection_result.result_id,
                ),
                search.CoverageBinding(
                    document_id="doc-02",
                    filename="elm.pdf",
                    status=search.CoverageStatus.INDEXED,
                    page_projection_result_id=second.request.projection_result.result_id,
                ),
                search.CoverageBinding(
                    document_id="doc-03",
                    filename="oak.pdf",
                    status=search.CoverageStatus.PENDING,
                ),
                search.CoverageBinding(
                    document_id="doc-04",
                    filename="yew.pdf",
                    status=search.CoverageStatus.EXCLUDED,
                ),
            ),
        )
        return ports.ControlReferenceLibraryInputs(
            reader=documents.ReferenceDocumentReader(
                catalog=store, registry=registry
            ),
            crosswalk=crosswalk,
            index=(second, first),
        )

    def _control(
        self,
        *,
        inputs: ports.ControlReferenceLibraryInputs,
        configuration: config.ProjectKoiosAppConfiguration,
    ) -> clients.TestClient:
        """Opt into the real catalog and page provider for one application.

        Parameters
        ----------
        inputs
            Valid or deliberately inconsistent synthetic admission inputs.
        configuration
            CONTROL settings with unrelated stores disabled.

        Returns
        -------
        TestClient
            In-process CONTROL client, without processing roots.
        """
        return clients.TestClient(
            app=application.ProjectKoiosApp.create_app(
                configuration=configuration,
                control_reference_library=inputs,
            )
        )

    def test__catalog__preserves_coverage_without_granting_links(
        self,
        *,
        inputs: ports.ControlReferenceLibraryInputs,
        isolated_control_configuration: config.ProjectKoiosAppConfiguration,
    ) -> None:
        """Compare the full catalog and non-first detail to the invented books.

        Parameters
        ----------
        inputs
            The second book has a blank middle page. All three physical
            pages count as indexed but only two are searchable.
        isolated_control_configuration
            Disable document stores independently of index admission.
        """
        client: clients.TestClient = self._control(
            inputs=inputs, configuration=isolated_control_configuration
        )
        listing: httpx2.Response = client.get(url="/api/references")
        assert listing.status_code == 200
        assert listing.json()["total_documents"] == 4
        assert [
            (
                row["document_id"],
                row["filename"],
                row["search_status"],
                row["indexed_page_count"],
                row["searchable_page_count"],
            )
            for row in listing.json()["documents"]
        ] == [
            ("doc-01", "ash.pdf", "indexed", 1, 1),
            ("doc-02", "elm.pdf", "indexed", 3, 2),
            ("doc-03", "oak.pdf", "pending", 0, 0),
            ("doc-04", "yew.pdf", "excluded", 0, 0),
        ]
        for row in listing.json()["documents"]:
            assert (
                row["reader_href"]
                is row["source_href"]
                is row["transcript_href"]
                is None
            )
        detail: httpx2.Response = client.get(url="/api/references/doc-02")
        assert detail.status_code == 200
        assert detail.json() == {
            "document_id": "doc-02",
            "filename": "elm.pdf",
            "title": "Elm",
            "collection_id": "books",
            "collection_label": "Books",
            "source_asset_count": 1,
            "source_status": "observed-source-copy",
            "review_status": "not-established",
            "catalog_status": "cataloged",
            "identity_status": "unaccepted-candidate",
            "citekey_status": "proposed-noncanonical",
            "publication_eligibility": "not-established",
            "search_status": "indexed",
            "indexed_page_count": 3,
            "searchable_page_count": 2,
            "search_status_reason": "Page projection admitted for search.",
            "detail_href": "/api/references/doc-02",
            "reader_href": None,
            "source_href": None,
            "transcript_href": None,
            "entry_type": "book",
            "authors": ["Lee, Ada"],
            "year": "2024",
        }
        missing: httpx2.Response = client.get(url="/api/references/doc-99")
        assert missing.status_code == 404
        assert missing.json() == {"detail": "reference document was not found"}

    def test__search__orders_and_pages_literal_hits(
        self,
        *,
        inputs: ports.ControlReferenceLibraryInputs,
        isolated_control_configuration: config.ProjectKoiosAppConfiguration,
    ) -> None:
        """Check frequency, stable registry order and physical page numbers.

        Parameters
        ----------
        inputs
            Two occurrences outrank one. Tied pages retain registry order
            even though the supplied index is reversed. No file is linked.
        isolated_control_configuration
            Only the synthetic index can supply results.
        """
        client: clients.TestClient = self._control(
            inputs=inputs, configuration=isolated_control_configuration
        )
        start: httpx2.Response = client.get(
            url="/reference-search?query=SIGNAL&limit=2"
        )
        end: httpx2.Response = client.get(
            url="/reference-search?query=SIGNAL&limit=2&offset=2"
        )
        assert start.status_code == end.status_code == 200
        assert start.json()["query"] == end.json()["query"] == "SIGNAL"
        assert start.json()["total_hits"] == end.json()["total_hits"] == 3
        assert start.json()["next_offset"] == 2
        assert end.json()["next_offset"] is None
        assert start.json()["result_count"] == 2
        assert end.json()["result_count"] == 1
        hits: list[dict[str, object]] = (
            start.json()["results"] + end.json()["results"]
        )
        assert [
            (
                hit["rank"],
                hit["score"],
                hit["document_id"],
                hit["physical_page"],
                hit["snippet"],
            )
            for hit in hits
        ] == [
            (1, 2.0, "doc-02", 1, "Signal signal east."),
            (2, 1.0, "doc-01", 1, "Signal north."),
            (3, 1.0, "doc-02", 3, "Signal south."),
        ]
        for hit in hits:
            assert (
                hit["catalog_document_href"]
                == f"/api/references/{hit['document_id']}"
            )
            assert (
                hit["reader_href"]
                is hit["pdf_page_href"]
                is hit["transcript_page_href"]
                is None
            )
        empty: httpx2.Response = client.get(
            url="/reference-search?query=east+south&limit=50&offset=1000"
        )
        assert empty.status_code == 200
        assert empty.json() == {
            "query": "east south",
            "limit": 50,
            "offset": 1000,
            "total_hits": 0,
            "result_count": 0,
            "next_offset": None,
            "results": [],
        }
        invalid: httpx2.Response = client.get(
            url="/reference-search?query=signal%00"
        )
        assert invalid.status_code == 422
        assert invalid.json() == {
            "detail": [
                {
                    "loc": ["query", "query"],
                    "type": "value_error",
                    "msg": "reference search query is invalid",
                }
            ]
        }
        assert (
            client.get(url="/reference-search?query=x&offset=1001").status_code
            == 422
        )
        assert (
            client.get(url="/reference-search?query=x&limit=51").status_code
            == 422
        )

    @pytest.mark.parametrize(
        "fault",
        [
            pytest.param("crosswalk", id="missing-admission"),
            pytest.param("index", id="missing-index"),
            pytest.param("catalog", id="unavailable-reader-storage"),
        ],
    )
    def test__admission__unavailable_is_not_empty(
        self,
        *,
        inputs: ports.ControlReferenceLibraryInputs,
        tmp_path: pathlib.Path,
        isolated_control_configuration: config.ProjectKoiosAppConfiguration,
        fault: str,
    ) -> None:
        """Require a fixed 503 rather than fabricated coverage or zero hits.

        Parameters
        ----------
        isolated_control_configuration
            Disable unrelated fallback stores.
        inputs, tmp_path
            Working synthetic inventory and its isolated storage directory.
        fault
            One missing dependency. A storage error must not disclose paths.
        """
        if fault == "catalog":
            reader: documents.ReferenceDocumentReader = (
                documents.ReferenceDocumentReader(
                    catalog=catalog.ReferenceCatalog(
                        path=tmp_path / "absent.sqlite3",
                        storage_class=storage.RootStorageClass.LOCAL,
                    ),
                    registry=inputs.reader.registry,
                )
            )
            inputs = dataclasses.replace(inputs, reader=reader)
        elif fault == "index":
            inputs = dataclasses.replace(inputs, index=None)
        else:
            inputs = dataclasses.replace(inputs, crosswalk=None)
        client: clients.TestClient = self._control(
            inputs=inputs, configuration=isolated_control_configuration
        )
        for url in (
            "/api/references",
            "/api/references/doc-01",
            "/reference-search?query=signal",
        ):
            response: httpx2.Response = client.get(url=url)
            assert response.status_code == 503
            assert response.json() == {
                "detail": "reference owner is unavailable"
            }
        assert client.get(url="/health").status_code == 200

    @pytest.mark.parametrize(
        "fault",
        [
            pytest.param("registry", id="foreign-registry"),
            pytest.param("filename", id="wrong-file-for-id"),
            pytest.param("pin", id="untrusted-projection"),
            pytest.param("inventory", id="missing-indexed-key"),
            pytest.param("status", id="unsupported-status-on-excluded-book"),
        ],
    )
    def test__admission__invalid_snapshot_fails_atomically(
        self,
        *,
        inputs: ports.ControlReferenceLibraryInputs,
        fault: str,
        isolated_control_configuration: config.ProjectKoiosAppConfiguration,
    ) -> None:
        """Withhold even unaffected records when a single binding is invalid.

        Parameters
        ----------
        isolated_control_configuration
            Disable unrelated fallback stores.
        inputs
            Populated registry with known hits. A partial success would leak
            an untrusted snapshot or imply that the other books are absent.
        fault
            One conflicting input. The status case exercises a valid owner
            record that cannot be expressed by the HTTP source-status enum.
        """
        crosswalk: search.LibraryCrosswalk | None = inputs.crosswalk
        index: tuple[search.IndexedProjection, ...] | None = inputs.index
        assert crosswalk is not None and index is not None
        if fault == "registry":
            inputs = dataclasses.replace(
                inputs,
                crosswalk=dataclasses.replace(
                    crosswalk, registry_id="another-private-registry"
                ),
            )
        elif fault == "filename":
            inputs = dataclasses.replace(
                inputs,
                index=(
                    dataclasses.replace(index[0], filename="private.pdf"),
                    index[1],
                ),
            )
        elif fault == "pin":
            row: search.CoverageBinding = dataclasses.replace(
                crosswalk.bindings[0],
                page_projection_result_id="page-projection-result:sha256:"
                + "0" * 64,
            )
            inputs = dataclasses.replace(
                inputs,
                crosswalk=dataclasses.replace(
                    crosswalk,
                    bindings=(row, *crosswalk.bindings[1:]),
                ),
            )
        elif fault == "inventory":
            inputs = dataclasses.replace(inputs, index=())
        else:
            store: catalog.ReferenceCatalog = inputs.reader.catalog
            excluded: records.SourceAssetRecord = next(
                asset
                for asset in store.read_source_assets()
                if asset.proposed_citekey == "yew"
            )
            store.record_source_asset(
                asset=dataclasses.replace(
                    excluded,
                    relative_path="books/other.pdf",
                    sha256="a" * 64,
                    asset_status="private-alternate-observation",
                )
            )
            native: search.ControlReferenceLibrary = (
                search.ControlReferenceLibrary(
                    reader=inputs.reader,
                    crosswalk=inputs.crosswalk,
                    index=inputs.index,
                )
            )
            assert (
                native.document(document_id="doc-04").metadata.source_status
                == "multiple-source-observations"
            )
        client: clients.TestClient = self._control(
            inputs=inputs, configuration=isolated_control_configuration
        )
        for url in (
            "/api/references",
            "/api/references/doc-03",
            "/reference-search?query=signal",
        ):
            response: httpx2.Response = client.get(url=url)
            assert response.status_code == 502
            assert response.json() == {
                "detail": "reference owner returned an invalid projection"
            }
        assert client.get(url="/health").status_code == 200

    def test__admission__explicit_empty_inventory_preserves_decisions(
        self,
        *,
        inputs: ports.ControlReferenceLibraryInputs,
        isolated_control_configuration: config.ProjectKoiosAppConfiguration,
    ) -> None:
        """Permit no-page searches only after explicit complete admission.

        Parameters
        ----------
        isolated_control_configuration
            Only the explicitly supplied inventory is available.
        inputs
            Reclassify both indexed bindings as pending and remove their
            pins. The catalog remains nonempty despite an empty index.
        """
        assert inputs.crosswalk is not None
        rows: tuple[search.CoverageBinding, ...] = (
            tuple(
                dataclasses.replace(
                    row,
                    status=search.CoverageStatus.PENDING,
                    page_projection_result_id=None,
                )
                for row in inputs.crosswalk.bindings[:2]
            )
            + inputs.crosswalk.bindings[2:]
        )
        client: clients.TestClient = self._control(
            configuration=isolated_control_configuration,
            inputs=dataclasses.replace(
                inputs,
                index=(),
                crosswalk=dataclasses.replace(inputs.crosswalk, bindings=rows),
            ),
        )
        listing: httpx2.Response = client.get(url="/api/references")
        assert listing.status_code == 200
        assert [
            item["search_status"] for item in listing.json()["documents"]
        ] == ["pending", "pending", "pending", "excluded"]
        response: httpx2.Response = client.get(
            url="/reference-search?query=signal"
        )
        assert response.status_code == 200
        assert response.json()["total_hits"] == 0
        assert response.json()["results"] == []

    def test__public__never_constructs_control_owner(
        self,
        *,
        inputs: ports.ControlReferenceLibraryInputs,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Keep PUBLIC reads independent even with valid private inputs.

        Parameters
        ----------
        inputs
            The same four-document reader admits no PUBLIC records. Its
            CONTROL snapshot would expose populated results.
        monkeypatch
            Forbid even constructing the external private owner for the
            lifetime of this test, not merely sending its records to HTTP.
        """
        monkeypatch.setattr(
            target=search,
            name="ControlReferenceLibrary",
            value=self._forbid_private_owner,
        )
        client: clients.TestClient = clients.TestClient(
            app=application.ProjectKoiosApp.create_app(
                configuration=config.ProjectKoiosAppConfiguration(
                    deployment_profile=config.DeploymentProfile.PUBLIC
                ),
                reference_catalog=public.PublicReferenceCatalog(
                    reader=inputs.reader
                ),
                control_reference_library=inputs,
            )
        )
        response: httpx2.Response = client.get(url="/api/references")
        assert response.status_code == 200
        assert response.json() == {"total_documents": 0, "documents": []}
        for url in (
            "/api/references/doc-01",
            "/reference-search?query=signal",
            "/transcript-processing/runs/active",
        ):
            assert client.get(url=url).status_code == 404

    def _forbid_private_owner(self, **kwargs: object) -> None:
        """Fail the PUBLIC test immediately on an external owner construction.

        Parameters
        ----------
        kwargs
            Private inputs, which the test must neither read nor display.
        """
        pytest.fail(reason="PUBLIC attempted CONTROL admission")

    def test__catalog__refuses_public_scope(
        self, *, inputs: ports.ControlReferenceLibraryInputs
    ) -> None:
        """Reject cross-profile use even outside the HTTP factory.

        Parameters
        ----------
        inputs
            First establish a populated private snapshot so that a failed
            admission cannot masquerade as correct scope handling.
        """
        provider: adapter.ControlReferenceLibraryAdapter = (
            adapter.ControlReferenceLibraryAdapter(inputs=inputs)
        )
        assert (
            provider.document(
                document_id="doc-01", scope=ports.ReferenceCatalogScope.CONTROL
            ).title
            == "Ash"
        )
        with pytest.raises(ports.ReferenceLibraryUnavailable):
            provider.documents(scope=ports.ReferenceCatalogScope.PUBLIC)
        with pytest.raises(ports.ReferenceLibraryUnavailable):
            provider.document(
                document_id="doc-01", scope=ports.ReferenceCatalogScope.PUBLIC
            )

    @pytest.mark.parametrize(
        "port",
        [
            pytest.param("catalog", id="catalog-conflict"),
            pytest.param("search", id="search-conflict"),
        ],
    )
    def test__control__rejects_mixed_sources(
        self,
        *,
        inputs: ports.ControlReferenceLibraryInputs,
        port: str,
        isolated_control_configuration: config.ProjectKoiosAppConfiguration,
    ) -> None:
        """Never silently choose between independent CONTROL registries.

        Parameters
        ----------
        isolated_control_configuration
            Disconnected resolver and document stores.
        inputs, port
            Valid snapshot and one explicitly supplied alternative port.
            Either conflict must fail at startup, not during an HTTP read.
        """
        other: ports.UnavailableReferenceLibraryProvider = (
            ports.UnavailableReferenceLibraryProvider()
        )
        with pytest.raises(
            ValueError, match="one CONTROL reference library source"
        ):
            application.ProjectKoiosApp.create_app(
                configuration=isolated_control_configuration,
                control_reference_library=inputs,
                reference_catalog=other if port == "catalog" else None,
                reference_search=other if port == "search" else None,
            )
