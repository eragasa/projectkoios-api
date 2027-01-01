"""Owner ports and immutable catalog and search projections for HTTP."""

from __future__ import annotations

import dataclasses
import enum
import re
from typing import TYPE_CHECKING, Protocol

import projectkoios.api.reference_library_models as models
import projectkoios.base as base

if TYPE_CHECKING:
    import projectkoios.references.catalog.documents as documents
    import projectkoios.search.reference_library as search


class ReferenceLibraryUnavailable(RuntimeError):
    """The explicitly configured owner cannot currently be read."""


class ReferenceLibraryMalformed(ValueError):
    """The configured owner returned an invalid safe projection."""


class ReferenceLibraryNotFound(LookupError):
    """The requested document is absent from the admitted projection."""


class ReferenceSearchQueryInvalid(ValueError):
    """The bounded owner rejected the caller's search query."""


PUBLIC_SEARCH_REASON: str = (
    "Private search is unavailable in the public profile."
)


class ReferenceCatalogScope(enum.StrEnum):
    """Deployment-selected audience, never selected by an HTTP caller."""

    CONTROL = "CONTROL"
    PUBLIC = "PUBLIC"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ReferenceResourceAvailability(base.DataObjectModel):
    """Identity-bound transcript-processing resources safe for linking."""

    source_documents: frozenset[tuple[str, str]] = frozenset()
    transcript_documents: frozenset[tuple[str, str]] = frozenset()

    def __post_init__(self) -> None:
        """Reject ambiguous identities and transcripts without a source.

        Raises
        ------
        TypeError
            Bindings are not stored in immutable sets.
        ValueError
            An ID is invalid or reused, a basename is unsafe or a binding
            is incomplete.
        """
        for resources in (self.source_documents, self.transcript_documents):
            if not isinstance(resources, frozenset):
                raise TypeError("resource bindings must be immutable")
            document_ids: set[str] = set()
            for document_id, filename in resources:
                if not isinstance(document_id, str) or not re.fullmatch(
                    pattern=models.REFERENCE_DOCUMENT_ID_PATTERN,
                    string=document_id,
                ):
                    raise ValueError("invalid resource document identity")
                if document_id in document_ids:
                    raise ValueError(
                        "resource document identities must be unique"
                    )
                document_ids.add(document_id)
                if (
                    not isinstance(filename, str)
                    or filename in {".", ".."}
                    or not re.fullmatch(
                        pattern=r"[^/\\\x00-\x1f\x7f]{1,500}", string=filename
                    )
                ):
                    raise ValueError(
                        "resource identities require safe basenames"
                    )
        if not self.transcript_documents <= self.source_documents:
            raise ValueError("transcript resources require matching sources")

    @staticmethod
    def validate_permissions(*, source: bool, transcript: bool) -> None:
        """Require explicit decisions rather than truthy provider values.

        Parameters
        ----------
        source, transcript
            Link permissions for a single selected document or page.

        Raises
        ------
        ReferenceLibraryMalformed
            The decisions are not Boolean or the transcript lacks a source.
        """
        if type(source) is not bool or type(transcript) is not bool:
            raise ReferenceLibraryMalformed("permissions must be Boolean")
        if transcript and not source:
            raise ReferenceLibraryMalformed("a transcript requires a source")

    def has_source(self, *, document_id: str, filename: str) -> bool:
        """Check declared source availability, not filesystem existence.

        Parameters
        ----------
        document_id, filename
            Run-local ID and catalog basename. Neither suffices alone.

        Returns
        -------
        bool
            Whether this pair appears in the declared source inventory.
        """
        return (document_id, filename) in self.source_documents

    def has_transcript(self, *, document_id: str, filename: str) -> bool:
        """Check transcript availability without inferring it from a PDF.

        Parameters
        ----------
        document_id, filename
            Run-local ID and catalog basename.

        Returns
        -------
        bool
            Whether the pair also has a completed transcript.
        """
        return (document_id, filename) in self.transcript_documents


@dataclasses.dataclass(frozen=True, kw_only=True)
class ReferenceLibraryDocument(base.DataObjectModel):
    """One catalog entry with independent coverage and link permissions.

    The archived provider interface expands the summary fields into a detail
    via ``__dict__``. Retain that interface for existing provider adapters.
    """

    document_id: str
    filename: str
    title: str
    collection_id: str
    collection_label: str
    source_asset_count: int
    source_status: models.ReferenceSourceStatus
    review_status: models.ReferenceReviewStatus
    catalog_status: models.ReferenceCatalogStatus
    identity_status: models.ReferenceIdentityStatus
    citekey_status: models.ReferenceCitekeyStatus
    publication_eligibility: models.ReferencePublicationEligibility
    search_status: models.ReferenceSearchStatus
    search_status_reason: str
    indexed_page_count: int
    searchable_page_count: int
    source_available: bool
    transcript_available: bool

    def __post_init__(self) -> None:
        """Require explicit link decisions even before HTTP projection."""
        ReferenceResourceAvailability.validate_permissions(
            source=self.source_available, transcript=self.transcript_available
        )


@dataclasses.dataclass(frozen=True, kw_only=True)
class ReferenceLibraryDocumentDetail(ReferenceLibraryDocument):
    """Extend a visible entry with bibliographic fields, not storage data."""

    entry_type: str
    authors: tuple[str, ...]
    year: str | None

    def __post_init__(self) -> None:
        """Retain the publication binding and immutable author order."""
        super().__post_init__()
        if not isinstance(self.authors, tuple):
            raise ReferenceLibraryMalformed("authors must be an ordered tuple")


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ReferenceLibrarySearchResult(base.DataObjectModel):
    """One operator-only page citation and its owner-admitted links."""

    rank: int
    score: float
    document_id: str
    filename: str
    title: str
    physical_page: int
    printed_page_label: str | None
    snippet: str
    source_available: bool
    transcript_available: bool

    def __post_init__(self) -> None:
        """Disallow orphaned transcript links and Boolean page numbers."""
        ReferenceResourceAvailability.validate_permissions(
            source=self.source_available, transcript=self.transcript_available
        )
        if type(self.physical_page) is not int or type(self.rank) is not int:
            raise ReferenceLibraryMalformed("page and rank must be integers")


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ReferenceLibrarySearchPage(base.DataObjectModel):
    """Bounded result window with ranks relative to the whole query."""

    query: str
    limit: int
    offset: int
    total_hits: int
    next_offset: int | None
    results: tuple[ReferenceLibrarySearchResult, ...]

    def __post_init__(self) -> None:
        """Keep the result window immutable across projection and rendering."""
        if not isinstance(self.results, tuple):
            raise ReferenceLibraryMalformed("results must be an ordered tuple")


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class ControlReferenceLibraryInputs(base.DataObjectModel):
    """Explicit startup inputs for one private snapshot, never HTTP fields.

    Parameters
    ----------
    reader
        Authorized catalog reader with its complete ordered registry.
    crosswalk
        Trusted decisions supplied independently of the page index.
    index
        Exact evidence for indexed bindings. An empty tuple is an explicit
        inventory, not a missing input. None means unavailable.

    Notes
    -----
    The owner validates the binding and producer evidence only in CONTROL.
    These inputs do not authorize links to processing files.
    """

    reader: documents.ReferenceDocumentReader
    crosswalk: search.LibraryCrosswalk | None
    index: tuple[search.IndexedProjection, ...] | None


class ReferenceCatalogProvider(Protocol):
    """Select documents for an explicit owner audience."""

    def documents(
        self, *, scope: ReferenceCatalogScope
    ) -> tuple[ReferenceLibraryDocument, ...]:
        """Return the ordered visible records for this scope.

        Parameters
        ----------
        scope
            Application-selected audience, never a query parameter.

        Returns
        -------
        tuple[ReferenceLibraryDocument, ...]
            Ordered records admitted for the selected audience.
        """
        ...

    def document(
        self, *, document_id: str, scope: ReferenceCatalogScope
    ) -> ReferenceLibraryDocumentDetail:
        """Return only a matching record visible to this scope.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.
        scope
            Application-selected audience, never a query parameter.

        Returns
        -------
        ReferenceLibraryDocumentDetail
            Matching bibliographic detail with the same audience limits.
        """
        ...


class ReferenceSearchProvider(Protocol):
    """Serve CONTROL results from an owner-admitted page index."""

    def search(
        self, *, query: str, limit: int, offset: int
    ) -> ReferenceLibrarySearchPage:
        """Return a ranked window for a bounded query.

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
        ReferenceLibrarySearchPage
            Owner-ranked results with a bounded continuation offset.
        """
        ...


class UnavailableReferenceLibraryProvider:
    """Fail-closed default when owner stores are not configured."""

    def documents(
        self, *, scope: ReferenceCatalogScope
    ) -> tuple[ReferenceLibraryDocument, ...]:
        """Offer no public documents and never report empty private state.

        Parameters
        ----------
        scope
            Application-selected audience, never a query parameter.

        Returns
        -------
        tuple[ReferenceLibraryDocument, ...]
            Empty public collection. No record has been admitted.

        Raises
        ------
        ReferenceLibraryUnavailable
            CONTROL cannot infer an empty catalog from a missing provider.
        """
        if scope is ReferenceCatalogScope.PUBLIC:
            return ()
        raise ReferenceLibraryUnavailable

    def document(
        self, *, document_id: str, scope: ReferenceCatalogScope
    ) -> ReferenceLibraryDocumentDetail:
        """Hide unknown public identities and signal missing CONTROL data.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.
        scope
            Application-selected audience, never a query parameter.

        Raises
        ------
        ReferenceLibraryNotFound
            No public document has been admitted for this ID.
        ReferenceLibraryUnavailable
            CONTROL requires a configured catalog provider.
        """
        if scope is ReferenceCatalogScope.PUBLIC:
            raise ReferenceLibraryNotFound
        raise ReferenceLibraryUnavailable

    def search(
        self, *, query: str, limit: int, offset: int
    ) -> ReferenceLibrarySearchPage:
        """Distinguish a missing page index from a query with no hits.

        Parameters
        ----------
        query
            Bounded query supplied by the caller.
        limit
            Maximum number of matching records to return.
        offset
            Number of matching records to skip.

        Raises
        ------
        ReferenceLibraryUnavailable
            A missing page index cannot establish that no page matched.
        """
        raise ReferenceLibraryUnavailable
