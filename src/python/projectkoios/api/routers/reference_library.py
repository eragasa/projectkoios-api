"""Project audience-bound reference metadata and operator page search."""

from __future__ import annotations

from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Path, Query, status
from projectkoios.api.boundary_models import OpaqueId
from projectkoios.api.error_models import ApiErrorResponse
from projectkoios.api.reference_library import (
    PUBLIC_SEARCH_REASON,
    ReferenceCatalogProvider,
    ReferenceCatalogScope,
    ReferenceLibraryDocument,
    ReferenceLibraryDocumentDetail,
    ReferenceLibraryMalformed,
    ReferenceLibraryNotFound,
    ReferenceLibrarySearchResult,
    ReferenceLibraryUnavailable,
    ReferenceSearchProvider,
    ReferenceSearchQueryInvalid,
)
from projectkoios.api.reference_library_models import (
    ReferenceLibraryDocumentDetailResponse,
    ReferenceLibraryDocumentResponse,
    ReferenceLibraryResponse,
    ReferencePublicationEligibility,
    ReferenceSearchResponse,
    ReferenceSearchResultResponse,
    ReferenceSearchStatus,
)
from pydantic import ValidationError

_PROVIDER_RESPONSES: dict[int | str, dict[str, Any]] = {
    status.HTTP_502_BAD_GATEWAY: {
        "model": ApiErrorResponse,
        "description": "The configured owner returned an invalid projection.",
    },
    status.HTTP_503_SERVICE_UNAVAILABLE: {
        "model": ApiErrorResponse,
        "description": "The configured owner is unavailable.",
    },
}
_NOT_FOUND_RESPONSE: dict[str, Any] = {
    "model": ApiErrorResponse,
    "description": "The document is absent from the admitted catalog.",
}
ReferenceDocumentPath = Annotated[
    OpaqueId,
    Path(description="Short document ID returned by the admitted catalog."),
]


def create_reference_catalog_router(
    provider: ReferenceCatalogProvider,
    *,
    scope: ReferenceCatalogScope,
) -> APIRouter:
    """Bind one catalog audience at registration, not at request time.

    Parameters
    ----------
    provider, scope
        Owner boundary and its fixed deployment audience.

    Returns
    -------
    APIRouter
        Collection and detail reads without a search route.
    """
    router: APIRouter = APIRouter(prefix="/api/references", tags=["references"])

    @router.get(
        "",
        response_model=ReferenceLibraryResponse,
        responses=_PROVIDER_RESPONSES,
    )
    def documents() -> ReferenceLibraryResponse:
        try:
            owner_documents: tuple[ReferenceLibraryDocument, ...] = (
                provider.documents(scope=scope)
            )
            projected: tuple[ReferenceLibraryDocumentResponse, ...] = tuple(
                _document_response(document, scope=scope)
                for document in owner_documents
            )
            return ReferenceLibraryResponse(
                total_documents=len(projected),
                documents=projected,
            )
        except (ReferenceLibraryMalformed, ValidationError) as error:
            raise _malformed() from error
        except ReferenceLibraryUnavailable as error:
            raise _unavailable() from error

    @router.get(
        "/{document_id}",
        response_model=ReferenceLibraryDocumentDetailResponse,
        responses={
            status.HTTP_404_NOT_FOUND: _NOT_FOUND_RESPONSE,
            **_PROVIDER_RESPONSES,
        },
    )
    def document(
        document_id: ReferenceDocumentPath,
    ) -> ReferenceLibraryDocumentDetailResponse:
        try:
            owner_document: ReferenceLibraryDocumentDetail = provider.document(
                document_id=str(document_id), scope=scope
            )
            if owner_document.document_id != document_id:
                raise ReferenceLibraryMalformed
            return _document_detail_response(owner_document, scope=scope)
        except ReferenceLibraryNotFound as error:
            raise _not_found() from error
        except (ReferenceLibraryMalformed, ValidationError) as error:
            raise _malformed() from error
        except ReferenceLibraryUnavailable as error:
            raise _unavailable() from error

    return router


def create_reference_search_router(
    provider: ReferenceSearchProvider,
) -> APIRouter:
    """Expose the bounded page-search port in CONTROL only.

    Parameters
    ----------
    provider
        Owner of page selection, ranking and link availability.

    Returns
    -------
    APIRouter
        Search endpoint with a sanitized error boundary.
    """
    router: APIRouter = APIRouter(
        prefix="/reference-search", tags=["reference-search"]
    )

    @router.get(
        "",
        response_model=ReferenceSearchResponse,
        responses=_PROVIDER_RESPONSES,
    )
    def search(
        query: Annotated[str, Query(min_length=1, max_length=256)],
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
        offset: Annotated[int, Query(ge=0, le=1_000)] = 0,
    ) -> ReferenceSearchResponse:
        try:
            if not 1 <= len(query.split()) <= 16:
                raise ReferenceSearchQueryInvalid
            owner_page = provider.search(
                query=query,
                limit=limit,
                offset=offset,
            )
            results = tuple(
                _search_result_response(result) for result in owner_page.results
            )
            return ReferenceSearchResponse(
                query=owner_page.query,
                limit=owner_page.limit,
                offset=owner_page.offset,
                total_hits=owner_page.total_hits,
                next_offset=owner_page.next_offset,
                result_count=len(results),
                results=results,
            )
        except ReferenceSearchQueryInvalid as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="reference search query is invalid",
            ) from error
        except (ReferenceLibraryMalformed, ValidationError) as error:
            raise _malformed() from error
        except ReferenceLibraryUnavailable as error:
            raise _unavailable() from error

    return router


def _document_response(
    document: ReferenceLibraryDocument,
    *,
    scope: ReferenceCatalogScope,
) -> ReferenceLibraryDocumentResponse:
    if (
        scope is ReferenceCatalogScope.PUBLIC
        and document.publication_eligibility
        is not ReferencePublicationEligibility.ELIGIBLE
    ):
        raise ReferenceLibraryMalformed
    # Even an eligible record does not authorize publication of private
    # index coverage, operational reasons or processing links.
    control: bool = scope is ReferenceCatalogScope.CONTROL
    document_id: str = str(document.document_id)
    private_base: str = (
        f"/transcript-processing/documents/{quote(document_id, safe='')}"
    )
    source_available = (
        scope is ReferenceCatalogScope.CONTROL and document.source_available
    )
    transcript_available = (
        scope is ReferenceCatalogScope.CONTROL and document.transcript_available
    )
    return ReferenceLibraryDocumentResponse(
        document_id=document_id,
        filename=document.filename,
        title=document.title,
        collection_id=document.collection_id,
        collection_label=document.collection_label,
        source_asset_count=document.source_asset_count,
        source_status=document.source_status,
        review_status=document.review_status,
        catalog_status=document.catalog_status,
        identity_status=document.identity_status,
        citekey_status=document.citekey_status,
        publication_eligibility=document.publication_eligibility,
        search_status=(
            document.search_status
            if control
            else ReferenceSearchStatus.EXCLUDED
        ),
        search_status_reason=(
            document.search_status_reason if control else PUBLIC_SEARCH_REASON
        ),
        indexed_page_count=document.indexed_page_count if control else 0,
        searchable_page_count=document.searchable_page_count if control else 0,
        detail_href=f"/api/references/{quote(document_id, safe='')}",
        source_href=f"{private_base}/source" if source_available else None,
        transcript_href=(
            f"{private_base}/transcript" if transcript_available else None
        ),
        reader_href=(
            f"/control/transcript-processing/{quote(document_id, safe='')}"
            "/transcript"
            if transcript_available
            else None
        ),
    )


def _document_detail_response(
    document: ReferenceLibraryDocumentDetail,
    *,
    scope: ReferenceCatalogScope,
) -> ReferenceLibraryDocumentDetailResponse:
    summary = _document_response(document, scope=scope)
    return ReferenceLibraryDocumentDetailResponse(
        **summary.model_dump(),
        entry_type=document.entry_type,
        authors=document.authors,
        year=document.year,
    )


def _search_result_response(
    result: ReferenceLibrarySearchResult,
) -> ReferenceSearchResultResponse:
    document_id = str(result.document_id)
    physical_page = int(result.physical_page)
    private_base = (
        f"/transcript-processing/documents/{quote(document_id, safe='')}"
    )
    return ReferenceSearchResultResponse(
        rank=result.rank,
        score=result.score,
        document_id=document_id,
        filename=result.filename,
        title=result.title,
        physical_page=physical_page,
        printed_page_label=result.printed_page_label,
        snippet=result.snippet,
        catalog_document_href=(
            f"/api/references/{quote(document_id, safe='')}"
        ),
        transcript_page_href=(
            f"{private_base}/transcript/pages/{physical_page}"
            if result.transcript_available
            else None
        ),
        pdf_page_href=(
            f"{private_base}/source#page={physical_page}"
            if result.source_available
            else None
        ),
        reader_href=(
            f"/control/transcript-processing/{quote(document_id, safe='')}"
            f"/transcript?page={physical_page}"
            if result.transcript_available
            else None
        ),
    )


def _not_found() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="reference document was not found",
    )


def _malformed() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="reference owner returned an invalid projection",
    )


def _unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="reference owner is unavailable",
    )
