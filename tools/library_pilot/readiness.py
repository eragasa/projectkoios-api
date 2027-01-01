"""Verify synthetic catalog custody, exact publication replay and HTTP reads.

No listener or general CONTROL application is constructed here. The only
successful result retains an admitted in-memory library, not the inputs.
"""

from __future__ import annotations

import dataclasses
import enum
import hashlib

import fastapi
import fastapi.testclient as clients
import httpx2
import projectkoios.api.control_reference_library as adapter
import projectkoios.api.reference_library as ports
import projectkoios.api.reference_library_models as models
import projectkoios.api.routers.reference_library as routes
import projectkoios.ingestion.artifact.managed.media.type as media
import projectkoios.ingestion.artifact.managed.reference as artifacts
import projectkoios.ingestion.integrations.disk.page.projection.publication.load.runtime as disk  # noqa: E501
import projectkoios.ingestion.page.projection.publication.load.error as errors
import projectkoios.ingestion.page.projection.publication.load.result as results
import projectkoios.references.catalog.documents as documents
import projectkoios.search.page_projection_chunking as chunking
import projectkoios.search.reference_library as library

import tools.library_pilot.synthetic as synthetic


class Refusal(enum.StrEnum):
    """Report only the failed boundary; never carry evidence or diagnostics."""

    CATALOG = "catalog-mismatch"
    STATUS = "unsupported-status"
    SOURCE = "source-mismatch"
    COVERAGE = "coverage-mismatch"
    UNAVAILABLE = "publication-unavailable"
    INVALID = "publication-invalid"
    HTTP = "library-projection-failed"


@dataclasses.dataclass(frozen=True, slots=True, repr=False)
class VerifiedLibrary:
    """Hold the three-route application and measured, non-identifying counts."""

    application: fastapi.FastAPI
    indexed_pages: int
    searchable_pages: int


class ReadinessCheck:
    """Admit the fixed three-book scenario or return a closed refusal."""

    def check(
        self, *, evidence: synthetic.PilotEvidence
    ) -> VerifiedLibrary | Refusal:
        """Check associations before reading any private-format payload.

        Parameters
        ----------
        evidence
            Typed synthetic setup, not a request or filesystem manifest.

        Returns
        -------
        VerifiedLibrary or Refusal
            A servable snapshot only after successful in-process HTTP probes.
            Missing or wrong-length objects are unavailable. A digest
            mismatch after an exact-length read is invalid evidence.
        """
        reader: documents.ReferenceDocumentReader = (
            documents.ReferenceDocumentReader(
                catalog=evidence.catalog, registry=evidence.registry
            )
        )
        try:
            failure: Refusal | None = self._validate(
                evidence=evidence, reader=reader
            )
            if failure is not None:
                return failure
        except TypeError, ValueError, LookupError, AttributeError:
            return Refusal.CATALOG
        try:
            loaded: results.PageProjectionPublicationLoadResult = (
                disk.DiskPageProjectionPublicationLoadRuntime(
                    publication_root=evidence.publication_root
                )
                .create_actionizer()
                .action(request=evidence.request)
            )
        except errors.PageProjectionPublicationLoadError as error:
            if error.reason in (
                errors.PageProjectionPublicationLoadFailureReason.RECEIPT_UNAVAILABLE,
                errors.PageProjectionPublicationLoadFailureReason.PAYLOAD_UNAVAILABLE,
            ):
                return Refusal.UNAVAILABLE
            return Refusal.INVALID
        except ValueError, OSError:
            return Refusal.UNAVAILABLE
        indexed: library.IndexedProjection = library.IndexedProjection(
            document_id="doc-01",
            filename="orbits.pdf",
            request=chunking.PageProjectionChunkingRequest(
                projection_result=loaded.projection
            ),
        )
        owner: adapter.ControlReferenceLibraryAdapter = (
            adapter.ControlReferenceLibraryAdapter(
                inputs=ports.ControlReferenceLibraryInputs(
                    reader=reader,
                    crosswalk=evidence.crosswalk,
                    index=(indexed,),
                )
            )
        )
        app: fastapi.FastAPI = fastapi.FastAPI(
            openapi_url=None,
            docs_url=None,
            redoc_url=None,
            redirect_slashes=False,
        )
        app.include_router(
            router=routes.create_reference_catalog_router(
                provider=owner,
                scope=ports.ReferenceCatalogScope.CONTROL,
            )
        )
        app.include_router(
            router=routes.create_reference_search_router(provider=owner)
        )
        with clients.TestClient(
            app=app, raise_server_exceptions=False, follow_redirects=False
        ) as client:
            return self._probe(client=client, app=app)

    def _validate(
        self,
        *,
        evidence: synthetic.PilotEvidence,
        reader: documents.ReferenceDocumentReader,
    ) -> Refusal | None:
        """Correlate all three candidates and byte selections without guessing.

        Parameters
        ----------
        evidence, reader
            Fixed authority decisions and the owner reader of the same slice.

        Returns
        -------
        Refusal or None
            First failing boundary, or permission to attempt the typed load.
            The pilot requires one unambiguous asset per candidate, even for
            pending or excluded documents. No status translation is allowed.
        """
        catalog: synthetic.FrozenCatalog = evidence.catalog
        registry: documents.ReferenceDocumentRegistry = evidence.registry
        if any(
            len(group) != 3
            for group in (
                registry.bindings,
                catalog.candidates,
                catalog.observations,
                catalog.assets,
                evidence.selections,
            )
        ):
            return Refusal.CATALOG
        decisions: dict[str, library.CoverageBinding] = {
            row.document_id: row for row in evidence.crosswalk.bindings
        }
        policy: dict[str, library.CoverageStatus] = {
            "doc-01": library.CoverageStatus.INDEXED,
            "doc-02": library.CoverageStatus.PENDING,
            "doc-03": library.CoverageStatus.EXCLUDED,
        }
        if (
            evidence.crosswalk.registry_id != registry.registry_id
            or len(evidence.crosswalk.bindings) != 3
            or decisions.keys() != policy.keys()
            or {b.document_id for b in registry.bindings} != policy.keys()
        ):
            return Refusal.COVERAGE
        pin: str = evidence.request.expected_page_projection_result_id
        for binding in registry.bindings:
            expected: library.CoverageStatus = policy[binding.document_id]
            decision: library.CoverageBinding = decisions[binding.document_id]
            if (
                decision.status is not expected
                or decision.filename != binding.filename
                or decision.page_projection_result_id
                != (pin if expected is library.CoverageStatus.INDEXED else None)
            ):
                return Refusal.COVERAGE
        snapshot: documents.ReferenceDocumentReadResult = reader.action(
            request=documents.ReferenceDocumentReadRequest(
                registry_id=registry.registry_id,
                audience=documents.ReferenceDocumentAudience.CONTROL,
                document_id=None,
                max_documents=3,
            )
        )
        for item in snapshot.documents:
            try:
                models.ReferenceSourceStatus(item.source_status)
                models.ReferenceReviewStatus(item.review_status)
            except ValueError:
                return Refusal.STATUS
            (candidate,) = (
                row
                for row in catalog.candidates
                if row.proposed_citekey == item.proposed_citekey
            )
            (observation,) = (
                obs
                for obs in catalog.observations
                if candidate.source_observation_ids == (obs.observation_id,)
            )
            if observation.observed_citekey != item.proposed_citekey:
                return Refusal.CATALOG
            (asset,) = (
                a
                for a in catalog.assets
                if a.candidate_id == candidate.candidate_id
            )
            (source,) = (
                s
                for s in evidence.selections
                if s.document_id == item.document_id
            )
            if (
                source.candidate_id != candidate.candidate_id
                or asset.proposed_citekey != item.proposed_citekey
                or asset.identity_status != candidate.lifecycle_status
                or asset.citekey_status != candidate.citekey_status
                or type(source.content) is not bytes
                or not source.content
                or asset.byte_size != len(source.content)
                or asset.sha256 != hashlib.sha256(source.content).hexdigest()
            ):
                return Refusal.SOURCE
            if item.document_id == "doc-01":
                artifact: artifacts.ManagedArtifactReference = (
                    evidence.request.source_artifact
                )
                if (
                    artifact.media_type
                    is not media.ManagedArtifactMediaType.APPLICATION_PDF
                    or artifact.sha256.value != asset.sha256
                    or artifact.byte_length != asset.byte_size
                ):
                    return Refusal.SOURCE
        return None

    def _probe(
        self, *, client: clients.TestClient, app: fastapi.FastAPI
    ) -> VerifiedLibrary | Refusal:
        """Prove the actual response projections, not just router construction.

        Parameters
        ----------
        client, app
            In-process transport and its isolated three-read application.

        Returns
        -------
        VerifiedLibrary or Refusal
            Success requires the complete ordered slice, detail agreement,
            a ranked positive query with a blank page gap and no resource links.
        """
        response: httpx2.Response = client.get(url="/api/references")
        if response.status_code != 200:
            return Refusal.HTTP
        catalog: models.ReferenceLibraryResponse = (
            models.ReferenceLibraryResponse.model_validate_json(
                json_data=response.content
            )
        )
        if catalog.total_documents != 3 or [
            (
                row.document_id,
                row.search_status.value,
                row.indexed_page_count,
                row.searchable_page_count,
            )
            for row in catalog.documents
        ] != [
            ("doc-01", "indexed", 3, 2),
            ("doc-02", "pending", 0, 0),
            ("doc-03", "excluded", 0, 0),
        ]:
            return Refusal.HTTP
        for row in catalog.documents:
            detail: httpx2.Response = client.get(url=row.detail_href)
            if (
                detail.status_code != 200
                or row.source_href is not None
                or row.transcript_href is not None
                or row.reader_href is not None
                or not row.model_dump(mode="json").items()
                <= detail.json().items()
            ):
                return Refusal.HTTP
        response = client.get(
            url="/reference-search", params={"query": "orbit"}
        )
        if response.status_code != 200:
            return Refusal.HTTP
        page: models.ReferenceSearchResponse = (
            models.ReferenceSearchResponse.model_validate_json(
                json_data=response.content
            )
        )
        if page.total_hits != 2 or [
            (
                hit.document_id,
                hit.rank,
                hit.physical_page,
                hit.pdf_page_href,
                hit.transcript_page_href,
                hit.reader_href,
            )
            for hit in page.results
        ] != [
            ("doc-01", 1, 1, None, None, None),
            ("doc-01", 2, 3, None, None, None),
        ]:
            return Refusal.HTTP
        return VerifiedLibrary(
            application=app,
            indexed_pages=catalog.documents[0].indexed_page_count,
            searchable_pages=catalog.documents[0].searchable_page_count,
        )
