"""Read selected CONTROL processing resources by opaque identity only."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Path, Query, status
from fastapi.responses import FileResponse, Response
from projectkoios.api.boundary_models import OpaqueId
from projectkoios.api.error_models import ApiErrorResponse
from projectkoios.api.transcript_processing import (
    TranscriptProcessingMalformed,
    TranscriptProcessingNotFound,
    TranscriptProcessingRepository,
    TranscriptProcessingUnavailable,
)
from projectkoios.api.transcript_processing_models import (
    TranscriptProcessingChosenSource,
    TranscriptProcessingPageEvidenceResponse,
    TranscriptProcessingRunResponse,
    TranscriptProcessingTranscriptPageResponse,
    TranscriptProcessingTranscriptResponse,
)

_PROVIDER_RESPONSES: dict[int | str, dict[str, Any]] = {
    status.HTTP_502_BAD_GATEWAY: {
        "model": ApiErrorResponse,
        "description": "The live page-resolution projection is malformed.",
    },
    status.HTTP_503_SERVICE_UNAVAILABLE: {
        "model": ApiErrorResponse,
        "description": "The configured page-resolution owner is unavailable.",
    },
}
_NOT_FOUND_RESPONSE: dict[str, Any] = {
    "model": ApiErrorResponse,
    "description": (
        "The requested bounded page-resolution resource was not found."
    ),
}
_PNG_RESPONSE: dict[int | str, dict[str, Any]] = {
    status.HTTP_200_OK: {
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
    status.HTTP_404_NOT_FOUND: _NOT_FOUND_RESPONSE,
    **_PROVIDER_RESPONSES,
}
RunDocumentPath = Annotated[
    OpaqueId,
    Path(description="Short run-scoped document ID from the active run."),
]


def create_transcript_processing_router(
    repository: TranscriptProcessingRepository,
) -> APIRouter:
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
    router: APIRouter = APIRouter(
        prefix="/transcript-processing",
        tags=["transcript-processing"],
    )

    @router.get(
        "/runs/active",
        response_model=TranscriptProcessingRunResponse,
        responses={
            status.HTTP_404_NOT_FOUND: _NOT_FOUND_RESPONSE,
            **_PROVIDER_RESPONSES,
        },
    )
    def active_run() -> TranscriptProcessingRunResponse:
        try:
            return repository.active_run()
        except TranscriptProcessingNotFound as error:
            raise _not_found(
                "active transcript processing run was not found"
            ) from error
        except TranscriptProcessingMalformed as error:
            raise _malformed() from error
        except TranscriptProcessingUnavailable as error:
            raise _unavailable() from error

    @router.get(
        "/documents/{document_id}/source",
        response_class=FileResponse,
        responses={
            status.HTTP_200_OK: {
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
            status.HTTP_404_NOT_FOUND: _NOT_FOUND_RESPONSE,
            **_PROVIDER_RESPONSES,
        },
    )
    def source(document_id: RunDocumentPath) -> FileResponse:
        try:
            source_path = repository.source_path(str(document_id))
        except TranscriptProcessingNotFound as error:
            raise _not_found(
                "transcript processing source was not found"
            ) from error
        except TranscriptProcessingMalformed as error:
            raise _malformed() from error
        except TranscriptProcessingUnavailable as error:
            raise _unavailable() from error
        return FileResponse(
            source_path,
            media_type="application/pdf",
            headers={
                "Content-Disposition": "inline",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get(
        "/documents/{document_id}/transcript",
        response_model=TranscriptProcessingTranscriptResponse,
        responses={
            status.HTTP_404_NOT_FOUND: _NOT_FOUND_RESPONSE,
            **_PROVIDER_RESPONSES,
        },
    )
    def transcript(
        document_id: RunDocumentPath,
        offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
        limit: Annotated[int, Query(ge=1, le=50)] = 50,
        query: Annotated[
            str | None,
            Query(min_length=1, max_length=200),
        ] = None,
        chosen_source: Annotated[
            TranscriptProcessingChosenSource | None,
            Query(),
        ] = None,
    ) -> TranscriptProcessingTranscriptResponse:
        try:
            return repository.transcript(
                str(document_id),
                offset=offset,
                limit=limit,
                query=query,
                chosen_source=(
                    chosen_source.value if chosen_source is not None else None
                ),
            )
        except TranscriptProcessingNotFound as error:
            raise _not_found(
                "transcript processing transcript was not found"
            ) from error
        except TranscriptProcessingMalformed as error:
            raise _malformed() from error
        except TranscriptProcessingUnavailable as error:
            raise _unavailable() from error

    @router.get(
        "/documents/{document_id}/transcript/pages/{physical_page}",
        response_model=TranscriptProcessingTranscriptPageResponse,
        responses={
            status.HTTP_404_NOT_FOUND: _NOT_FOUND_RESPONSE,
            **_PROVIDER_RESPONSES,
        },
    )
    def transcript_page(
        document_id: RunDocumentPath,
        physical_page: Annotated[int, Path(ge=1, le=10_000)],
    ) -> TranscriptProcessingTranscriptPageResponse:
        try:
            return repository.transcript_page(
                str(document_id),
                physical_page,
            )
        except TranscriptProcessingNotFound as error:
            raise _not_found(
                "transcript processing transcript page was not found"
            ) from error
        except TranscriptProcessingMalformed as error:
            raise _malformed() from error
        except TranscriptProcessingUnavailable as error:
            raise _unavailable() from error

    @router.get(
        (
            "/documents/{document_id}/transcript/pages/{physical_page}/"
            "equations/{equation_id}/image"
        ),
        response_class=Response,
        responses=_PNG_RESPONSE,
    )
    def equation_image(
        document_id: RunDocumentPath,
        physical_page: Annotated[int, Path(ge=1, le=10_000)],
        equation_id: Annotated[
            OpaqueId,
            Path(
                description="Short equation ID scoped to the transcript page."
            ),
        ],
    ) -> Response:
        return _enrichment_image(
            repository,
            str(document_id),
            physical_page,
            kind="equations",
            asset_id=str(equation_id),
        )

    @router.get(
        (
            "/documents/{document_id}/transcript/pages/{physical_page}/"
            "figures/{figure_id}/image"
        ),
        response_class=Response,
        responses=_PNG_RESPONSE,
    )
    def figure_image(
        document_id: RunDocumentPath,
        physical_page: Annotated[int, Path(ge=1, le=10_000)],
        figure_id: Annotated[
            OpaqueId,
            Path(description="Short figure ID scoped to the transcript page."),
        ],
    ) -> Response:
        return _enrichment_image(
            repository,
            str(document_id),
            physical_page,
            kind="figures",
            asset_id=str(figure_id),
        )

    @router.get(
        "/documents/{document_id}/pages/{physical_page}/evidence",
        response_model=TranscriptProcessingPageEvidenceResponse,
        responses={
            status.HTTP_404_NOT_FOUND: _NOT_FOUND_RESPONSE,
            **_PROVIDER_RESPONSES,
        },
    )
    def page_evidence(
        document_id: RunDocumentPath,
        physical_page: Annotated[int, Path(ge=1, le=1_000_000)],
    ) -> TranscriptProcessingPageEvidenceResponse:
        try:
            return repository.page_evidence(str(document_id), physical_page)
        except TranscriptProcessingNotFound as error:
            raise _not_found(
                "transcript processing page evidence was not found"
            ) from error
        except TranscriptProcessingMalformed as error:
            raise _malformed() from error
        except TranscriptProcessingUnavailable as error:
            raise _unavailable() from error

    return router


def _enrichment_image(
    repository: TranscriptProcessingRepository,
    document_id: str,
    physical_page: int,
    *,
    kind: str,
    asset_id: str,
) -> Response:
    try:
        image = repository.enrichment_image(
            document_id,
            physical_page,
            kind=kind,
            asset_id=asset_id,
        )
    except TranscriptProcessingNotFound as error:
        raise _not_found(
            "transcript processing enrichment image was not found"
        ) from error
    except TranscriptProcessingMalformed as error:
        raise _malformed() from error
    except TranscriptProcessingUnavailable as error:
        raise _unavailable() from error
    return Response(
        content=image,
        media_type="image/png",
        headers={
            "Content-Disposition": "inline",
            "X-Content-Type-Options": "nosniff",
        },
    )


def _not_found(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)


def _malformed() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="transcript processing owner returned an invalid projection",
    )


def _unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="transcript processing owner is unavailable",
    )
