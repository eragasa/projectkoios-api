"""Project public References reads without opening private Search stores."""

from __future__ import annotations

import projectkoios.api.reference_library as library
import projectkoios.api.reference_library_models as models
import projectkoios.references.catalog as catalogs
import projectkoios.references.catalog.documents as reference_documents


class PublicReferenceCatalog:
    """Adapt an explicit References reader to the public catalog port.

    The pinned owner currently returns no public records. Never substitute a
    CONTROL read or infer publication from availability of a local copy.
    """

    def __init__(
        self, *, reader: reference_documents.ReferenceDocumentReader
    ) -> None:
        """Bind the owner and its registry without discovering storage.

        Parameters
        ----------
        reader
            References reader constructed with owner-authorized bindings.
        """
        self._reader: reference_documents.ReferenceDocumentReader = reader

    def documents(
        self, *, scope: library.ReferenceCatalogScope
    ) -> tuple[library.ReferenceLibraryDocument, ...]:
        """List the bounded owner audience in document order.

        Parameters
        ----------
        scope
            PUBLIC only; CONTROL requires separate Search coverage evidence.

        Returns
        -------
        tuple of ReferenceLibraryDocument
            Publication-eligible metadata without private resource links.

        Raises
        ------
        ReferenceLibraryUnavailable, ReferenceLibraryNotFound
            The public reader cannot serve this scope or selection.
        ReferenceLibraryMalformed
            An owner record is not suitable for publication.
        """
        return self._read(scope=scope, document_id=None)

    def document(
        self, *, document_id: str, scope: library.ReferenceCatalogScope
    ) -> library.ReferenceLibraryDocumentDetail:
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
        ReferenceLibraryUnavailable
            The scope is private or the owner cannot be read.
        ReferenceLibraryMalformed
            Identity, cardinality or publication requirements failed.
        """
        records: tuple[library.ReferenceLibraryDocumentDetail, ...] = (
            self._read(scope=scope, document_id=document_id)
        )
        if not records:
            raise library.ReferenceLibraryNotFound
        if len(records) != 1 or records[0].document_id != document_id:
            raise library.ReferenceLibraryMalformed
        return records[0]

    def _read(
        self, *, scope: library.ReferenceCatalogScope, document_id: str | None
    ) -> tuple[library.ReferenceLibraryDocumentDetail, ...]:
        """Request public metadata without exposing owner exceptions.

        Parameters
        ----------
        scope, document_id
            Deployment audience and optional single-record selector.

        Returns
        -------
        tuple of ReferenceLibraryDocumentDetail
            Owner-ordered results for the current registry.

        Raises
        ------
        ReferenceLibraryUnavailable, ReferenceLibraryNotFound
            The public reader cannot serve this scope or selection.
        ReferenceLibraryMalformed
            An owner record cannot be safely projected.
        """
        if scope is not library.ReferenceCatalogScope.PUBLIC:
            raise library.ReferenceLibraryUnavailable
        try:
            records: tuple[
                reference_documents.ReferenceDocumentMetadata, ...
            ] = self._reader.action(
                request=reference_documents.ReferenceDocumentReadRequest(
                    registry_id=self._reader.registry.registry_id,
                    audience=reference_documents.ReferenceDocumentAudience.PUBLIC,
                    document_id=document_id,
                    max_documents=100,
                )
            ).documents
        except reference_documents.ReferenceDocumentNotFound as error:
            raise library.ReferenceLibraryNotFound from error
        except (
            reference_documents.ReferenceDocumentReadError,
            catalogs.CatalogError,
            OSError,
        ) as error:
            raise library.ReferenceLibraryUnavailable from error
        return tuple(self._project(record=record) for record in records)

    def _project(
        self, *, record: reference_documents.ReferenceDocumentMetadata
    ) -> library.ReferenceLibraryDocumentDetail:
        """Map only explicitly publishable metadata into the HTTP port.

        Parameters
        ----------
        record
            One owner result, never a raw catalog row or path.

        Returns
        -------
        ReferenceLibraryDocumentDetail
            Closed display vocabulary with no private search or file access.

        Raises
        ------
        ReferenceLibraryMalformed
            Publication, title or vocabulary requirements are not satisfied.
        """
        if record.publication_eligibility != "eligible" or record.title is None:
            raise library.ReferenceLibraryMalformed
        try:
            return library.ReferenceLibraryDocumentDetail(
                document_id=record.document_id,
                filename=record.filename,
                title=record.title,
                collection_id=record.collection_id,
                collection_label=record.collection_label,
                source_asset_count=record.source_asset_count,
                source_status=models.ReferenceSourceStatus(
                    record.source_status
                ),
                review_status=models.ReferenceReviewStatus(
                    record.review_status
                ),
                catalog_status=models.ReferenceCatalogStatus.CATALOGED,
                identity_status=models.ReferenceIdentityStatus(
                    record.identity_status
                ),
                citekey_status=models.ReferenceCitekeyStatus(
                    record.citekey_status
                ),
                publication_eligibility=models.ReferencePublicationEligibility.ELIGIBLE,
                search_status=models.ReferenceSearchStatus.EXCLUDED,
                search_status_reason=library.PUBLIC_SEARCH_REASON,
                indexed_page_count=0,
                searchable_page_count=0,
                source_available=False,
                transcript_available=False,
                entry_type=record.entry_type,
                authors=record.authors,
                year=record.year,
            )
        except (TypeError, ValueError) as error:
            raise library.ReferenceLibraryMalformed from error
