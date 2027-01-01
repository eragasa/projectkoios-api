"""Read selected CONTROL processing resources by opaque identity only."""

from __future__ import annotations

import pathlib
from collections.abc import Iterator
from typing import Annotated, Any

import fastapi
import fastapi.responses as responses
import projectkoios.api.boundary_models as boundary
import projectkoios.api.error_models as errors
import projectkoios.api.transcript_processing as processing
import projectkoios.api.transcript_processing_models as models

_PROVIDER_RESPONSES: dict[int | str, dict[str, Any]] = {
    fastapi.status.HTTP_502_BAD_GATEWAY: {
        "model": errors.ApiErrorResponse,
        "description": "The live page-resolution projection is malformed.",
    },
    fastapi.status.HTTP_503_SERVICE_UNAVAILABLE: {
        "model": errors.ApiErrorResponse,
        "description": "The configured page-resolution owner is unavailable.",
    },
}
_NOT_FOUND_RESPONSE: dict[str, Any] = {
    "model": errors.ApiErrorResponse,
    "description": (
        "The requested bounded page-resolution resource was not found."
    ),
}
_PNG_RESPONSE: dict[int | str, dict[str, Any]] = {
    fastapi.status.HTTP_200_OK: {
        "description": (
            "Validated page-scoped enrichment evidence returned inline."
        ),
        "headers": {
            "Content-Disposition": {
                "description": (
                    "Always inline; local filenames are not exposed."
                ),
                "schema": {"type": "string", "const": "inline"},
            },
            "X-Content-Type-Options": {
                "description": "Prevents media-type sniffing.",
                "schema": {"type": "string", "const": "nosniff"},
            },
        },
        "content": {
            "image/png": {
                "schema": {
                    "type": "string",
                    "format": "binary",
                    "minLength": 1,
                    "x-maximum-bytes": 20_000_000,
                }
            }
        },
    },
    fastapi.status.HTTP_404_NOT_FOUND: _NOT_FOUND_RESPONSE,
    **_PROVIDER_RESPONSES,
}
RunDocumentPath = Annotated[
    boundary.OpaqueId,
    fastapi.Path(
        description="Short run-scoped document ID from the active run."
    ),
]


def create_transcript_processing_router(
    *,
    repository: processing.TranscriptProcessingRepository,
) -> fastapi.APIRouter:
    """Bind the read-only page-resolution projection to seven private GETs.

    Parameters
    ----------
    repository
        Reader scoped to one corpus, queue and optional enrichment tree.

    Returns
    -------
    APIRouter
        Processing routes with sanitized owner failures and bounded media.
    """
    projection: _ProcessingHttpAdapter = _ProcessingHttpAdapter()
    router: fastapi.APIRouter = fastapi.APIRouter(
        prefix="/transcript-processing",
        tags=["transcript-processing"],
    )

    @router.get(
        path="/runs/active",
        response_model=models.TranscriptProcessingRunResponse,
        responses={
            fastapi.status.HTTP_404_NOT_FOUND: _NOT_FOUND_RESPONSE,
            **_PROVIDER_RESPONSES,
        },
    )
    def active_run() -> models.TranscriptProcessingRunResponse:
        """Read the active page-resolution queue without starting a worker.

        Returns
        -------
        TranscriptProcessingRunResponse
            Current document queue and bounded failure summary.
        """
        try:
            return repository.active_run()
        except processing.TranscriptProcessingNotFound as error:
            raise projection.not_found(
                detail="active transcript processing run was not found"
            ) from error
        except processing.TranscriptProcessingMalformed as error:
            raise projection.malformed() from error
        except processing.TranscriptProcessingUnavailable as error:
            raise projection.unavailable() from error

    def verified_pdf(*, document_id: RunDocumentPath) -> Iterator[pathlib.Path]:
        """Keep a verified snapshot until ASGI finishes or aborts delivery.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.

        Yields
        ------
        Path
            Request-private snapshot for full and partial PDF responses.

        Raises
        ------
        HTTPException
            The document is absent, malformed or unavailable.
        """
        try:
            with repository.verified_source(
                document_id=str(document_id)
            ) as path:
                yield path
        except processing.TranscriptProcessingNotFound as error:
            raise projection.not_found(
                detail="transcript processing source was not found"
            ) from error
        except processing.TranscriptProcessingMalformed as error:
            raise projection.malformed() from error
        except processing.TranscriptProcessingUnavailable as error:
            raise projection.unavailable() from error

    snapshot = fastapi.Depends(dependency=verified_pdf)

    @router.get(
        path="/documents/{document_id}/source",
        response_class=responses.FileResponse,
        responses={
            fastapi.status.HTTP_200_OK: {
                "description": (
                    "Configured corpus PDF selected by opaque document "
                    "identity; the response may use bounded file streaming "
                    "and byte ranges."
                ),
                "headers": {
                    "Content-Disposition": {
                        "description": (
                            "Always inline; local filenames are not exposed."
                        ),
                        "schema": {"type": "string", "const": "inline"},
                    },
                    "X-Content-Type-Options": {
                        "description": "Prevents media-type sniffing.",
                        "schema": {"type": "string", "const": "nosniff"},
                    },
                },
                "content": {
                    "application/pdf": {
                        "schema": {
                            "type": "string",
                            "format": "binary",
                            "minLength": 1,
                            "x-maximum-bytes": 1_000_000_000,
                        }
                    }
                },
            },
            fastapi.status.HTTP_404_NOT_FOUND: _NOT_FOUND_RESPONSE,
            **_PROVIDER_RESPONSES,
        },
    )
    def source(
        *, source_path: pathlib.Path = snapshot
    ) -> responses.FileResponse:
        """Stream the selected PDF inline without revealing the local path.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.

        Returns
        -------
        FileResponse
            Inline PDF response with sniffing disabled.
        \f
        The HTTP parameter above is consumed by verified_pdf. FastAPI injects
        its verified snapshot as source_path for this request only.
        """
        return responses.FileResponse(
            path=source_path,
            media_type="application/pdf",
            headers={
                "Content-Disposition": "inline",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get(
        path="/documents/{document_id}/transcript",
        response_model=models.TranscriptProcessingTranscriptResponse,
        responses={
            fastapi.status.HTTP_404_NOT_FOUND: _NOT_FOUND_RESPONSE,
            **_PROVIDER_RESPONSES,
        },
    )
    def transcript(
        *,
        document_id: RunDocumentPath,
        offset: Annotated[int, fastapi.Query(ge=0, le=10_000)] = 0,
        limit: Annotated[int, fastapi.Query(ge=1, le=50)] = 50,
        query: Annotated[
            str | None,
            fastapi.Query(min_length=1, max_length=200),
        ] = None,
        chosen_source: Annotated[
            models.TranscriptProcessingChosenSource | None,
            fastapi.Query(),
        ] = None,
    ) -> models.TranscriptProcessingTranscriptResponse:
        """Filter and paginate a completed transcript in physical page order.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.
        offset
            Number of matching records to skip.
        limit
            Maximum number of matching records to return.
        query
            Optional case-insensitive substring applied before paging.
        chosen_source
            Optional source label limiting the transcript window.

        Returns
        -------
        TranscriptProcessingTranscriptResponse
            Window of matching pages and counts before pagination.
        """
        try:
            return repository.transcript(
                document_id=str(document_id),
                offset=offset,
                limit=limit,
                query=query,
                chosen_source=(
                    chosen_source.value if chosen_source is not None else None
                ),
            )
        except processing.TranscriptProcessingNotFound as error:
            raise projection.not_found(
                detail="transcript processing transcript was not found"
            ) from error
        except processing.TranscriptProcessingMalformed as error:
            raise projection.malformed() from error
        except processing.TranscriptProcessingUnavailable as error:
            raise projection.unavailable() from error

    @router.get(
        path="/documents/{document_id}/transcript/pages/{physical_page}",
        response_model=models.TranscriptProcessingTranscriptPageResponse,
        responses={
            fastapi.status.HTTP_404_NOT_FOUND: _NOT_FOUND_RESPONSE,
            **_PROVIDER_RESPONSES,
        },
    )
    def transcript_page(
        *,
        document_id: RunDocumentPath,
        physical_page: Annotated[int, fastapi.Path(ge=1, le=10_000)],
    ) -> models.TranscriptProcessingTranscriptPageResponse:
        """Read one completed transcript page and its enrichment state.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.
        physical_page
            One-based page number independent of printed labels.

        Returns
        -------
        TranscriptProcessingTranscriptPageResponse
            Ordered text and page-local enrichment information.
        """
        try:
            return repository.transcript_page(
                document_id=str(document_id),
                physical_page=physical_page,
            )
        except processing.TranscriptProcessingNotFound as error:
            raise projection.not_found(
                detail="transcript processing transcript page was not found"
            ) from error
        except processing.TranscriptProcessingMalformed as error:
            raise projection.malformed() from error
        except processing.TranscriptProcessingUnavailable as error:
            raise projection.unavailable() from error

    @router.get(
        path=(
            "/documents/{document_id}/transcript/pages/{physical_page}/"
            "equations/{equation_id}/image"
        ),
        response_class=responses.Response,
        responses=_PNG_RESPONSE,
    )
    def equation_image(
        *,
        document_id: RunDocumentPath,
        physical_page: Annotated[int, fastapi.Path(ge=1, le=10_000)],
        equation_id: Annotated[
            boundary.OpaqueId,
            fastapi.Path(
                description="Short equation ID scoped to the transcript page."
            ),
        ],
    ) -> responses.Response:
        """Serve the selected primary equation image on this page.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.
        physical_page
            One-based page number independent of printed labels.
        equation_id
            Equation identifier on the requested page.

        Returns
        -------
        Response
            Inline image for the selected equation.
        """
        return projection.enrichment_image(
            repository=repository,
            document_id=str(document_id),
            physical_page=physical_page,
            kind="equations",
            asset_id=str(equation_id),
        )

    @router.get(
        path=(
            "/documents/{document_id}/transcript/pages/{physical_page}/"
            "figures/{figure_id}/image"
        ),
        response_class=responses.Response,
        responses=_PNG_RESPONSE,
    )
    def figure_image(
        *,
        document_id: RunDocumentPath,
        physical_page: Annotated[int, fastapi.Path(ge=1, le=10_000)],
        figure_id: Annotated[
            boundary.OpaqueId,
            fastapi.Path(
                description="Short figure ID scoped to the transcript page."
            ),
        ],
    ) -> responses.Response:
        """Serve the selected figure proposal on this page.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.
        physical_page
            One-based page number independent of printed labels.
        figure_id
            Figure identifier on the requested page.

        Returns
        -------
        Response
            Inline image for the selected figure.
        """
        return projection.enrichment_image(
            repository=repository,
            document_id=str(document_id),
            physical_page=physical_page,
            kind="figures",
            asset_id=str(figure_id),
        )

    @router.get(
        path="/documents/{document_id}/pages/{physical_page}/evidence",
        response_model=models.TranscriptProcessingPageEvidenceResponse,
        responses={
            fastapi.status.HTTP_404_NOT_FOUND: _NOT_FOUND_RESPONSE,
            **_PROVIDER_RESPONSES,
        },
    )
    def page_evidence(
        *,
        document_id: RunDocumentPath,
        physical_page: Annotated[int, fastapi.Path(ge=1, le=1_000_000)],
    ) -> models.TranscriptProcessingPageEvidenceResponse:
        """Read evidence for one queued deficient page.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.
        physical_page
            One-based page number independent of printed labels.

        Returns
        -------
        TranscriptProcessingPageEvidenceResponse
            Native text and any verified resolved text.
        """
        try:
            return repository.page_evidence(
                document_id=str(document_id), physical_page=physical_page
            )
        except processing.TranscriptProcessingNotFound as error:
            raise projection.not_found(
                detail="transcript processing page evidence was not found"
            ) from error
        except processing.TranscriptProcessingMalformed as error:
            raise projection.malformed() from error
        except processing.TranscriptProcessingUnavailable as error:
            raise projection.unavailable() from error

    return router


class _ProcessingHttpAdapter:
    """Constrain image selection and sanitize processing failures."""

    def enrichment_image(
        self,
        *,
        repository: processing.TranscriptProcessingRepository,
        document_id: str,
        physical_page: int,
        kind: str,
        asset_id: str,
    ) -> responses.Response:
        """Return the verified PNG inline without a filesystem name.

        Parameters
        ----------
        repository
            Reader scoped to the current processing queue.
        document_id
            Short document identity in the selected owner scope.
        physical_page
            One-based page number independent of printed labels.
        kind
            Page-local asset collection: equations or figures.
        asset_id
            Canonical page-local media identifier.

        Returns
        -------
        Response
            Selected image with its byte identity checked.
        """
        try:
            image: bytes = repository.enrichment_image(
                document_id=document_id,
                physical_page=physical_page,
                kind=kind,
                asset_id=asset_id,
            )
        except processing.TranscriptProcessingNotFound as error:
            raise self.not_found(
                detail="transcript processing enrichment image was not found"
            ) from error
        except processing.TranscriptProcessingMalformed as error:
            raise self.malformed() from error
        except processing.TranscriptProcessingUnavailable as error:
            raise self.unavailable() from error
        return responses.Response(
            content=image,
            media_type="image/png",
            headers={
                "Content-Disposition": "inline",
                "X-Content-Type-Options": "nosniff",
            },
        )

    def not_found(self, *, detail: str) -> fastapi.HTTPException:
        """Hide private owner identifiers when the selection is absent.

        Parameters
        ----------
        detail
            Sanitized diagnostic, never the underlying exception.

        Returns
        -------
        HTTPException
            HTTP 404 with a fixed public diagnostic.
        """
        return fastapi.HTTPException(
            status_code=fastapi.status.HTTP_404_NOT_FOUND, detail=detail
        )

    def malformed(self) -> fastapi.HTTPException:
        """Report inconsistent owner data without exposing its contents.

        Returns
        -------
        HTTPException
            HTTP 502 with no backend content.
        """
        return fastapi.HTTPException(
            status_code=fastapi.status.HTTP_502_BAD_GATEWAY,
            detail="transcript processing owner returned an invalid projection",
        )

    def unavailable(self) -> fastapi.HTTPException:
        """Distinguish unavailable owner storage from an empty result.

        Returns
        -------
        HTTPException
            HTTP 503 without a storage path.
        """
        return fastapi.HTTPException(
            status_code=fastapi.status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="transcript processing owner is unavailable",
        )
