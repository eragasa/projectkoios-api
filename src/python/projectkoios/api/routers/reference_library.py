"""Project audience-bound reference metadata and operator page search."""

from __future__ import annotations

import urllib.parse as urlparse
from typing import Annotated, Any

import fastapi
import projectkoios.api.boundary_models as boundary
import projectkoios.api.error_models as errors
import projectkoios.api.reference_library as library
import projectkoios.api.reference_library_models as models
import pydantic

_PROVIDER_RESPONSES: dict[int | str, dict[str, Any]] = {
    fastapi.status.HTTP_502_BAD_GATEWAY: {
        "model": errors.ApiErrorResponse,
        "description": "The configured owner returned an invalid projection.",
    },
    fastapi.status.HTTP_503_SERVICE_UNAVAILABLE: {
        "model": errors.ApiErrorResponse,
        "description": "The configured owner is unavailable.",
    },
}
_NOT_FOUND_RESPONSE: dict[str, Any] = {
    "model": errors.ApiErrorResponse,
    "description": "The document is absent from the admitted catalog.",
}
ReferenceDocumentPath = Annotated[
    boundary.OpaqueId,
    fastapi.Path(
        description="Short document ID returned by the admitted catalog."
    ),
]


def create_reference_catalog_router(
    *,
    provider: library.ReferenceCatalogProvider,
    scope: library.ReferenceCatalogScope,
) -> fastapi.APIRouter:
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
    projection: _ReferenceProjection = _ReferenceProjection()
    router: fastapi.APIRouter = fastapi.APIRouter(
        prefix="/api/references", tags=["references"]
    )

    @router.get(
        path="",
        response_model=models.ReferenceLibraryResponse,
        responses=_PROVIDER_RESPONSES,
    )
    def documents() -> models.ReferenceLibraryResponse:
        """List only the documents visible to the deployment audience.

        Returns
        -------
        ReferenceLibraryResponse
            Ordered records admitted for the selected audience.
        """
        try:
            owner_documents: tuple[library.ReferenceLibraryDocument, ...] = (
                provider.documents(scope=scope)
            )
            projected: tuple[models.ReferenceLibraryDocumentResponse, ...] = (
                tuple(
                    projection.document_response(document=document, scope=scope)
                    for document in owner_documents
                )
            )
            return models.ReferenceLibraryResponse(
                total_documents=len(projected),
                documents=projected,
            )
        except (
            library.ReferenceLibraryMalformed,
            pydantic.ValidationError,
        ) as error:
            raise projection.malformed() from error
        except library.ReferenceLibraryUnavailable as error:
            raise projection.unavailable() from error

    @router.get(
        path="/{document_id}",
        response_model=models.ReferenceLibraryDocumentDetailResponse,
        responses={
            fastapi.status.HTTP_404_NOT_FOUND: _NOT_FOUND_RESPONSE,
            **_PROVIDER_RESPONSES,
        },
    )
    def document(
        *,
        document_id: ReferenceDocumentPath,
    ) -> models.ReferenceLibraryDocumentDetailResponse:
        """Read one visible record using its catalog identity.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.

        Returns
        -------
        ReferenceLibraryDocumentDetailResponse
            Matching bibliographic detail with the same audience limits.
        """
        try:
            owner_document: library.ReferenceLibraryDocumentDetail = (
                provider.document(document_id=str(document_id), scope=scope)
            )
            if owner_document.document_id != document_id:
                raise library.ReferenceLibraryMalformed
            return projection.document_detail_response(
                document=owner_document, scope=scope
            )
        except library.ReferenceLibraryNotFound as error:
            raise projection.not_found() from error
        except (
            library.ReferenceLibraryMalformed,
            pydantic.ValidationError,
        ) as error:
            raise projection.malformed() from error
        except library.ReferenceLibraryUnavailable as error:
            raise projection.unavailable() from error

    return router


def create_reference_search_router(
    *,
    provider: library.ReferenceSearchProvider,
) -> fastapi.APIRouter:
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
    projection: _ReferenceProjection = _ReferenceProjection()
    router: fastapi.APIRouter = fastapi.APIRouter(
        prefix="/reference-search", tags=["reference-search"]
    )

    @router.get(
        path="",
        response_model=models.ReferenceSearchResponse,
        responses=_PROVIDER_RESPONSES,
    )
    def search(
        *,
        query: Annotated[str, fastapi.Query(min_length=1, max_length=256)],
        limit: Annotated[int, fastapi.Query(ge=1, le=50)] = 20,
        offset: Annotated[int, fastapi.Query(ge=0, le=1_000)] = 0,
    ) -> models.ReferenceSearchResponse:
        """Search admitted pages with bounded pagination in CONTROL.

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
        ReferenceSearchResponse
            Owner-ranked results with a bounded continuation offset.
        """
        try:
            if not 1 <= len(query.split()) <= 16:
                raise library.ReferenceSearchQueryInvalid
            owner_page: library.ReferenceLibrarySearchPage = provider.search(
                query=query,
                limit=limit,
                offset=offset,
            )
            # A valid page for a different query or cursor is not a valid
            # answer to this request, even if every individual hit is safe.
            if (owner_page.query, owner_page.limit, owner_page.offset) != (
                query,
                limit,
                offset,
            ):
                raise library.ReferenceLibraryMalformed
            results: tuple[models.ReferenceSearchResultResponse, ...] = tuple(
                projection.search_result_response(result=result)
                for result in owner_page.results
            )
            return models.ReferenceSearchResponse(
                query=owner_page.query,
                limit=owner_page.limit,
                offset=owner_page.offset,
                total_hits=owner_page.total_hits,
                next_offset=owner_page.next_offset,
                result_count=len(results),
                results=results,
            )
        except library.ReferenceSearchQueryInvalid as error:
            raise fastapi.HTTPException(
                status_code=fastapi.status.HTTP_422_UNPROCESSABLE_CONTENT,
                # Match FastAPI's advertised HTTPValidationError without
                # echoing rejected query text or backend diagnostics.
                detail=[
                    {
                        "loc": ["query", "query"],
                        "msg": "reference search query is invalid",
                        "type": "value_error",
                    }
                ],
            ) from error
        except (
            library.ReferenceLibraryMalformed,
            pydantic.ValidationError,
        ) as error:
            raise projection.malformed() from error
        except library.ReferenceLibraryUnavailable as error:
            raise projection.unavailable() from error

    return router


class _ReferenceProjection:
    """Build audience-safe display links and sanitized HTTP errors."""

    def document_response(
        self,
        *,
        document: library.ReferenceLibraryDocument,
        scope: library.ReferenceCatalogScope,
    ) -> models.ReferenceLibraryDocumentResponse:
        """Project one summary without leaking operator-only links or coverage.

        Parameters
        ----------
        document
            Owner record in the requested audience.
        scope
            Application-selected audience, never a query parameter.

        Returns
        -------
        ReferenceLibraryDocumentResponse
            Summary with links only where separately authorized.
        """
        if (
            scope is library.ReferenceCatalogScope.PUBLIC
            and document.publication_eligibility
            is not models.ReferencePublicationEligibility.ELIGIBLE
        ):
            raise library.ReferenceLibraryMalformed
        # Even an eligible record does not authorize publication of private
        # index coverage, operational reasons or processing links.
        library.ReferenceResourceAvailability.validate_permissions(
            source=document.source_available,
            transcript=document.transcript_available,
        )
        control: bool = scope is library.ReferenceCatalogScope.CONTROL
        document_id: str = str(document.document_id)
        encoded_id: str = urlparse.quote(string=document_id, safe="")
        private_base: str = f"/transcript-processing/documents/{encoded_id}"
        source_available: bool = (
            scope is library.ReferenceCatalogScope.CONTROL
            and document.source_available
        )
        transcript_available: bool = (
            scope is library.ReferenceCatalogScope.CONTROL
            and document.transcript_available
        )
        return models.ReferenceLibraryDocumentResponse(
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
                else models.ReferenceSearchStatus.EXCLUDED
            ),
            search_status_reason=(
                document.search_status_reason
                if control
                else library.PUBLIC_SEARCH_REASON
            ),
            indexed_page_count=document.indexed_page_count if control else 0,
            searchable_page_count=document.searchable_page_count
            if control
            else 0,
            detail_href=f"/api/references/{encoded_id}",
            source_href=f"{private_base}/source" if source_available else None,
            transcript_href=(
                f"{private_base}/transcript" if transcript_available else None
            ),
            reader_href=(
                f"/control/transcript-processing/{encoded_id}/transcript"
                if transcript_available
                else None
            ),
        )

    def document_detail_response(
        self,
        *,
        document: library.ReferenceLibraryDocumentDetail,
        scope: library.ReferenceCatalogScope,
    ) -> models.ReferenceLibraryDocumentDetailResponse:
        """Extend the checked summary without bypassing audience validation.

        Parameters
        ----------
        document
            Owner record in the requested audience.
        scope
            Application-selected audience, never a query parameter.

        Returns
        -------
        ReferenceLibraryDocumentDetailResponse
            Visible summary plus entry type, ordered authors and year.
        """
        summary: models.ReferenceLibraryDocumentResponse = (
            self.document_response(document=document, scope=scope)
        )
        return models.ReferenceLibraryDocumentDetailResponse(
            **summary.model_dump(),
            entry_type=document.entry_type,
            authors=document.authors,
            year=document.year,
        )

    def search_result_response(
        self,
        *,
        result: library.ReferenceLibrarySearchResult,
    ) -> models.ReferenceSearchResultResponse:
        """Construct resource links for one admitted physical page.

        Parameters
        ----------
        result
            Ranked owner hit with independent media permissions.

        Returns
        -------
        ReferenceSearchResultResponse
            Cited page with links scoped to the returned document.
        """
        library.ReferenceResourceAvailability.validate_permissions(
            source=result.source_available,
            transcript=result.transcript_available,
        )
        document_id: str = str(result.document_id)
        physical_page: int = result.physical_page
        encoded_id: str = urlparse.quote(string=document_id, safe="")
        private_base: str = f"/transcript-processing/documents/{encoded_id}"
        return models.ReferenceSearchResultResponse(
            rank=result.rank,
            score=result.score,
            document_id=document_id,
            filename=result.filename,
            title=result.title,
            physical_page=physical_page,
            printed_page_label=result.printed_page_label,
            snippet=result.snippet,
            catalog_document_href=(f"/api/references/{encoded_id}"),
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
                f"/control/transcript-processing/{encoded_id}"
                f"/transcript?page={physical_page}"
                if result.transcript_available
                else None
            ),
        )

    def not_found(self) -> fastapi.HTTPException:
        """Hide private owner identifiers when the selection is absent.

        Returns
        -------
        HTTPException
            HTTP 404 with a fixed public diagnostic.
        """
        return fastapi.HTTPException(
            status_code=fastapi.status.HTTP_404_NOT_FOUND,
            detail="reference document was not found",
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
            detail="reference owner returned an invalid projection",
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
            detail="reference owner is unavailable",
        )
