"""Project public References reads without opening private Search stores."""

from __future__ import annotations

from projectkoios.api.reference_library import (
    PUBLIC_SEARCH_REASON,
    ReferenceCatalogScope,
    ReferenceLibraryDocument,
    ReferenceLibraryDocumentDetail,
    ReferenceLibraryMalformed,
    ReferenceLibraryNotFound,
    ReferenceLibraryUnavailable,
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
from projectkoios.references.catalog import CatalogError
from projectkoios.references.catalog.documents import (
    ReferenceDocumentAudience,
    ReferenceDocumentMetadata,
    ReferenceDocumentNotFound,
    ReferenceDocumentReader,
    ReferenceDocumentReadError,
    ReferenceDocumentReadRequest,
)


class PublicReferenceCatalog:
    """Adapt an explicit References reader to the public catalog port.

    The pinned owner currently returns no public records. Never substitute a
    CONTROL read or infer publication from availability of a local copy.
    """

    def __init__(self, *, reader: ReferenceDocumentReader) -> None:
        """Bind the owner and its registry without discovering storage.

        Parameters
        ----------
        reader
            References reader constructed with owner-authorized bindings.
        """
        self._reader: ReferenceDocumentReader = reader

    def documents(
        self, *, scope: ReferenceCatalogScope
    ) -> tuple[ReferenceLibraryDocument, ...]:
        """List the bounded owner audience in document order.

        Parameters
        ----------
        scope
            PUBLIC only; CONTROL requires separate Search coverage evidence.

        Returns
        -------
        tuple of ReferenceLibraryDocument
            Publication-eligible metadata without private resource links.
        """
        return self._read(scope=scope, document_id=None)

    def document(
        self, *, document_id: str, scope: ReferenceCatalogScope
    ) -> ReferenceLibraryDocumentDetail:
        """Select one public document without probing another audience.

        Parameters
        ----------
        document_id, scope
            Requested opaque ID and application audience.

        Returns
        -------
        ReferenceLibraryDocumentDetail
            Matching public bibliography entry.

        Raises
        ------
        ReferenceLibraryNotFound
            No visible record has that ID.
        """
        records: tuple[ReferenceLibraryDocumentDetail, ...] = self._read(
            scope=scope, document_id=document_id
        )
        if not records:
            raise ReferenceLibraryNotFound
        if len(records) != 1 or records[0].document_id != document_id:
            raise ReferenceLibraryMalformed
        return records[0]

    def _read(
        self, *, scope: ReferenceCatalogScope, document_id: str | None
    ) -> tuple[ReferenceLibraryDocumentDetail, ...]:
        """Request public metadata without exposing owner exceptions.

        Parameters
        ----------
        scope, document_id
            Deployment audience and optional single-record selector.

        Returns
        -------
        tuple of ReferenceLibraryDocumentDetail
            Owner-ordered results for the current registry.
        """
        if scope is not ReferenceCatalogScope.PUBLIC:
            raise ReferenceLibraryUnavailable
        try:
            records: tuple[ReferenceDocumentMetadata, ...] = (
                self._reader.action(
                    request=ReferenceDocumentReadRequest(
                        registry_id=self._reader.registry.registry_id,
                        audience=ReferenceDocumentAudience.PUBLIC,
                        document_id=document_id,
                        max_documents=100,
                    )
                ).documents
            )
        except ReferenceDocumentNotFound as error:
            raise ReferenceLibraryNotFound from error
        except (ReferenceDocumentReadError, CatalogError, OSError) as error:
            raise ReferenceLibraryUnavailable from error
        return tuple(self._project(record=record) for record in records)

    def _project(
        self, *, record: ReferenceDocumentMetadata
    ) -> ReferenceLibraryDocumentDetail:
        """Map only explicitly publishable metadata into the HTTP port.

        Parameters
        ----------
        record
            One owner result, never a raw catalog row or path.

        Returns
        -------
        ReferenceLibraryDocumentDetail
            Closed display vocabulary with no private search or file access.
        """
        if record.publication_eligibility != "eligible" or record.title is None:
            raise ReferenceLibraryMalformed
        try:
            return ReferenceLibraryDocumentDetail(
                document_id=record.document_id,
                filename=record.filename,
                title=record.title,
                collection_id=record.collection_id,
                collection_label=record.collection_label,
                source_asset_count=record.source_asset_count,
                source_status=ReferenceSourceStatus(record.source_status),
                review_status=ReferenceReviewStatus(record.review_status),
                catalog_status=ReferenceCatalogStatus.CATALOGED,
                identity_status=ReferenceIdentityStatus(record.identity_status),
                citekey_status=ReferenceCitekeyStatus(record.citekey_status),
                publication_eligibility=ReferencePublicationEligibility.ELIGIBLE,
                search_status=ReferenceSearchStatus.EXCLUDED,
                search_status_reason=PUBLIC_SEARCH_REASON,
                indexed_page_count=0,
                searchable_page_count=0,
                source_available=False,
                transcript_available=False,
                entry_type=record.entry_type,
                authors=record.authors,
                year=record.year,
            )
        except (TypeError, ValueError) as error:
            raise ReferenceLibraryMalformed from error
