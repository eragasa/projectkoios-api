"""Control-only HTML delivery for semantic documents."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Path, Response, status
from fastapi.responses import HTMLResponse

from projectkoios.docs.semantic.document import SemanticDocument
from projectkoios.rendering import HtmlDocumentRenderer

from .errors import (
    InvalidSemanticDocumentProjection,
    SemanticDocumentNotFound,
    SemanticDocumentProviderUnavailable,
)
from .identifiers import MAX_DOCUMENT_ID_LENGTH, validate_document_id
from .provider import SemanticDocumentProvider

HTML_MEDIA_TYPE = HtmlDocumentRenderer.MEDIA_TYPE
HTML_SECURITY_HEADERS: dict[str, str] = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; base-uri 'none'; form-action 'none'; "
        "frame-ancestors 'self'; sandbox"
    ),
    "Cross-Origin-Resource-Policy": "same-origin",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
}

_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    status.HTTP_404_NOT_FOUND: {
        "description": "The authoritative semantic document was not found."
    },
    status.HTTP_500_INTERNAL_SERVER_ERROR: {
        "description": "The semantic-document boundary failed unexpectedly."
    },
    status.HTTP_502_BAD_GATEWAY: {
        "description": "The configured owner returned an invalid document."
    },
    status.HTTP_503_SERVICE_UNAVAILABLE: {
        "description": "The configured semantic-document owner is unavailable."
    },
}


def create_semantic_document_router(
    provider: SemanticDocumentProvider | None,
    *,
    renderer: HtmlDocumentRenderer | None = None,
) -> APIRouter:
    """Create the isolated semantic-document presentation router."""

    html_renderer = renderer or HtmlDocumentRenderer()
    router = APIRouter(
        prefix="/api/semantic-documents",
        tags=["semantic-documents"],
    )

    @router.get(
        "/{document_id}/html",
        response_class=HTMLResponse,
        responses=_ERROR_RESPONSES,
    )
    def read_document_html(
        document_id: Annotated[
            str,
            Path(
                min_length=1,
                max_length=MAX_DOCUMENT_ID_LENGTH,
                pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$",
            ),
        ],
    ) -> Response:
        try:
            identity = validate_document_id(document_id)
        except ValueError as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="document identity is invalid",
            ) from error
        if provider is None:
            raise _provider_unavailable()
        try:
            document = provider.read_document(identity)
        except SemanticDocumentNotFound as error:
            raise _document_not_found() from error
        except SemanticDocumentProviderUnavailable as error:
            raise _provider_unavailable() from error
        except InvalidSemanticDocumentProjection as error:
            raise _invalid_projection() from error
        except Exception as error:
            raise _unexpected_failure() from error
        if type(document) is not SemanticDocument or document.id != identity:
            raise _invalid_projection()
        try:
            html = html_renderer.render(document=document)
            body = html.encode("utf-8", errors="strict")
        except (KeyError, TypeError, UnicodeError, ValueError) as error:
            raise _invalid_projection() from error
        except Exception as error:
            raise _unexpected_failure() from error
        return Response(
            content=body,
            media_type=HTML_MEDIA_TYPE,
            headers=HTML_SECURITY_HEADERS,
        )

    return router


def _document_not_found() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="semantic document was not found",
    )


def _provider_unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="semantic document provider is unavailable",
    )


def _invalid_projection() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="semantic document provider returned an invalid projection",
    )


def _unexpected_failure() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="semantic document boundary failed unexpectedly",
    )
