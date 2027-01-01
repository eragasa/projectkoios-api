"""Translate one admitted Search snapshot into the two CONTROL HTTP ports.

Admission is explicit and atomic. Neither a catalog record nor a matching
page projection establishes access to a PDF or a completed transcript.
"""

from __future__ import annotations

import projectkoios.api.reference_library as ports
import projectkoios.api.reference_library_models as models
import projectkoios.references.catalog.documents as documents
import projectkoios.search.reference_library as native


class ControlReferenceLibraryAdapter:
    """Serve catalog and page reads from the same immutable owner snapshot.

    Construction failures stay local to these reads. Retain only a failure
    category, never the reader, input inventory or a backend exception.
    """

    def __init__(self, *, inputs: ports.ControlReferenceLibraryInputs) -> None:
        """Admit the complete snapshot before serving even a single hit.

        Parameters
        ----------
        inputs
            Server-supplied reader, independent admission decisions and
            producer evidence. Missing evidence is not an empty index.
        """
        self._owner: native.ControlReferenceLibrary | None = None
        self._malformed: bool = False
        self._records: dict[str, ports.ReferenceLibraryDocumentDetail] = {}
        if inputs.reader is None:
            return
        try:
            owner: native.ControlReferenceLibrary = (
                native.ControlReferenceLibrary(
                    reader=inputs.reader,
                    crosswalk=inputs.crosswalk,
                    index=inputs.index,
                )
            )
            # Validate even unindexed records against the narrower HTTP
            # vocabulary. A partial catalog would misrepresent coverage.
            records: dict[str, ports.ReferenceLibraryDocumentDetail] = {
                item.metadata.document_id: self._project(item=item)
                for item in owner.documents()
            }
        except native.LibraryUnavailable:
            return
        except ValueError:
            # Includes InvalidLibraryEvidence and unknown closed enum values.
            self._malformed = True
            return
        self._records = records
        self._owner = owner

    def _require_owner(self) -> native.ControlReferenceLibrary:
        """Translate admission failure without disclosing the input.

        Returns
        -------
        ControlReferenceLibrary
            Fully admitted CONTROL snapshot.

        Raises
        ------
        ReferenceLibraryMalformed
            An input was inconsistent or outside the HTTP vocabulary.
        ReferenceLibraryUnavailable
            Required inputs or catalog storage were unavailable.
        """
        if self._malformed:
            raise ports.ReferenceLibraryMalformed
        if self._owner is None:
            raise ports.ReferenceLibraryUnavailable
        return self._owner

    def documents(
        self, *, scope: ports.ReferenceCatalogScope
    ) -> tuple[ports.ReferenceLibraryDocumentDetail, ...]:
        """Return every admitted record in registry order, including exclusions.

        Parameters
        ----------
        scope
            CONTROL only. A private adapter cannot serve PUBLIC reads.

        Returns
        -------
        tuple of ReferenceLibraryDocumentDetail
            Safe metadata and truthful per-document coverage.

        Raises
        ------
        ReferenceLibraryUnavailable, ReferenceLibraryMalformed
            The scope is not CONTROL or admission failed.
        """
        if scope is not ports.ReferenceCatalogScope.CONTROL:
            raise ports.ReferenceLibraryUnavailable
        self._require_owner()
        return tuple(self._records.values())

    def document(
        self, *, document_id: str, scope: ports.ReferenceCatalogScope
    ) -> ports.ReferenceLibraryDocumentDetail:
        """Look up one document after full-registry admission.

        Parameters
        ----------
        document_id, scope
            Exact short registry ID and application-selected CONTROL scope.

        Returns
        -------
        ReferenceLibraryDocumentDetail
            The same record used for collection and hit validation.

        Raises
        ------
        ReferenceLibraryNotFound
            The admitted registry does not contain the ID.
        ReferenceLibraryUnavailable, ReferenceLibraryMalformed
            Access is not permitted or admission failed.
        """
        if scope is not ports.ReferenceCatalogScope.CONTROL:
            raise ports.ReferenceLibraryUnavailable
        owner: native.ControlReferenceLibrary = self._require_owner()
        try:
            item: native.LibraryDocument = owner.document(
                document_id=document_id
            )
        except documents.ReferenceDocumentNotFound:
            raise ports.ReferenceLibraryNotFound from None
        if item.metadata.document_id != document_id:
            raise ports.ReferenceLibraryMalformed
        return self._records[document_id]

    def search(
        self, *, query: str, limit: int, offset: int
    ) -> ports.ReferenceLibrarySearchPage:
        """Preserve literal queries, global ranks and owner pagination.

        Parameters
        ----------
        query, limit, offset
            Original text, maximum hits and zero-based window position.

        Returns
        -------
        ReferenceLibrarySearchPage
            Ranked page citations without processing permissions.

        Raises
        ------
        ReferenceSearchQueryInvalid
            The owner rejected the query or window.
        ReferenceLibraryUnavailable, ReferenceLibraryMalformed
            The snapshot is unavailable or inconsistent.
        """
        owner: native.ControlReferenceLibrary = self._require_owner()
        try:
            window: native.LibraryWindow = owner.search(
                query=query, limit=limit, offset=offset
            )
        except native.InvalidLibraryQuery:
            raise ports.ReferenceSearchQueryInvalid from None
        except native.InvalidLibraryEvidence:
            raise ports.ReferenceLibraryMalformed from None
        except native.LibraryUnavailable:
            raise ports.ReferenceLibraryUnavailable from None
        return ports.ReferenceLibrarySearchPage(
            query=window.query,
            limit=window.limit,
            offset=window.offset,
            total_hits=window.total_hits,
            next_offset=window.next_offset,
            results=tuple(self._hit(hit=hit) for hit in window.results),
        )

    def _hit(
        self, *, hit: native.LibraryHit
    ) -> ports.ReferenceLibrarySearchResult:
        """Bind a page citation to the admitted catalog, never a queue slot.

        Parameters
        ----------
        hit
            One ranked owner citation.

        Returns
        -------
        ReferenceLibrarySearchResult
            Display fields and the original page coordinates.

        Raises
        ------
        ReferenceLibraryMalformed
            A citation cannot be reconciled with the admitted projection.
        """
        record: ports.ReferenceLibraryDocumentDetail | None = self._records.get(
            hit.document_id
        )
        if (
            record is None
            or record.filename != hit.filename
            or record.title != hit.title
            or not 1 <= hit.physical_page <= record.indexed_page_count
            or not record.searchable_page_count
        ):
            raise ports.ReferenceLibraryMalformed
        return ports.ReferenceLibrarySearchResult(
            rank=hit.rank,
            score=hit.score,
            document_id=hit.document_id,
            filename=hit.filename,
            title=hit.title,
            physical_page=hit.physical_page,
            printed_page_label=hit.printed_page_label,
            snippet=hit.snippet,
            source_available=False,
            transcript_available=False,
        )

    def _project(
        self, *, item: native.LibraryDocument
    ) -> ports.ReferenceLibraryDocumentDetail:
        """Select the bibliographic fields allowed by the HTTP contract.

        Parameters
        ----------
        item
            Owner metadata and independent search coverage.

        Returns
        -------
        ReferenceLibraryDocumentDetail
            Cataloged entry without a proposed key or storage identifiers.

        Raises
        ------
        ValueError
            A required title is missing or an owner status is unsupported.
        """
        metadata: documents.ReferenceDocumentMetadata = item.metadata
        if metadata.title is None:
            raise ports.ReferenceLibraryMalformed
        return ports.ReferenceLibraryDocumentDetail(
            document_id=metadata.document_id,
            filename=metadata.filename,
            title=metadata.title,
            collection_id=metadata.collection_id,
            collection_label=metadata.collection_label,
            source_asset_count=metadata.source_asset_count,
            source_status=models.ReferenceSourceStatus(metadata.source_status),
            review_status=models.ReferenceReviewStatus(metadata.review_status),
            catalog_status=models.ReferenceCatalogStatus.CATALOGED,
            identity_status=models.ReferenceIdentityStatus(
                metadata.identity_status
            ),
            citekey_status=models.ReferenceCitekeyStatus(
                metadata.citekey_status
            ),
            publication_eligibility=models.ReferencePublicationEligibility(
                metadata.publication_eligibility
            ),
            search_status=models.ReferenceSearchStatus(item.status.value),
            search_status_reason=item.reason,
            indexed_page_count=item.indexed_page_count,
            searchable_page_count=item.searchable_page_count,
            source_available=False,
            transcript_available=False,
            entry_type=metadata.entry_type,
            authors=metadata.authors,
            year=metadata.year,
        )
