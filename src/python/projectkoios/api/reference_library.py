"""Owner ports and immutable catalog and search projections for HTTP."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from projectkoios.api.reference_library_models import (
    ReferenceCatalogStatus,
    ReferenceCitekeyStatus,
    ReferenceIdentityStatus,
    ReferencePublicationEligibility,
    ReferenceReviewStatus,
    ReferenceSearchStatus,
    ReferenceSourceStatus,
)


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


class ReferenceCatalogScope(StrEnum):
    """Deployment-selected audience, never selected by an HTTP caller."""

    CONTROL = "CONTROL"
    PUBLIC = "PUBLIC"


@dataclass(frozen=True)
class ReferenceResourceAvailability:
    """Identity-bound transcript-processing resources safe for linking."""

    source_documents: frozenset[tuple[str, str]] = frozenset()
    transcript_documents: frozenset[tuple[str, str]] = frozenset()

    def __post_init__(self) -> None:
        for resources in (self.source_documents, self.transcript_documents):
            document_ids = [document_id for document_id, _ in resources]
            if len(document_ids) != len(set(document_ids)):
                raise ValueError("resource document identities must be unique")
            if any(
                not document_id
                or not filename
                or filename in {".", ".."}
                or "/" in filename
                or "\\" in filename
                for document_id, filename in resources
            ):
                raise ValueError("resource identities require safe basenames")
        if not self.transcript_documents <= self.source_documents:
            raise ValueError("transcript resources require matching sources")

    def has_source(self, document_id: str, filename: str) -> bool:
        return (document_id, filename) in self.source_documents

    def has_transcript(self, document_id: str, filename: str) -> bool:
        return (document_id, filename) in self.transcript_documents


@dataclass(frozen=True, kw_only=True)
class ReferenceLibraryDocument:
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
    source_status: ReferenceSourceStatus
    review_status: ReferenceReviewStatus
    catalog_status: ReferenceCatalogStatus
    identity_status: ReferenceIdentityStatus
    citekey_status: ReferenceCitekeyStatus
    publication_eligibility: ReferencePublicationEligibility
    search_status: ReferenceSearchStatus
    search_status_reason: str
    indexed_page_count: int
    searchable_page_count: int
    source_available: bool
    transcript_available: bool


@dataclass(frozen=True, kw_only=True)
class ReferenceLibraryDocumentDetail(ReferenceLibraryDocument):
    """Extend a visible entry with bibliographic fields, not storage data."""

    entry_type: str
    authors: tuple[str, ...]
    year: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ReferenceLibrarySearchResult:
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


@dataclass(frozen=True, slots=True, kw_only=True)
class ReferenceLibrarySearchPage:
    """Bounded result window with ranks relative to the whole query."""

    query: str
    limit: int
    offset: int
    total_hits: int
    next_offset: int | None
    results: tuple[ReferenceLibrarySearchResult, ...]


class ReferenceCatalogProvider(Protocol):
    """Select documents for an explicit owner audience."""

    def documents(
        self, *, scope: ReferenceCatalogScope
    ) -> tuple[ReferenceLibraryDocument, ...]:
        """Return the ordered visible records for this scope."""
        ...

    def document(
        self, *, document_id: str, scope: ReferenceCatalogScope
    ) -> ReferenceLibraryDocumentDetail:
        """Return only a matching record visible to this scope."""
        ...


class ReferenceSearchProvider(Protocol):
    """Serve CONTROL results from an owner-admitted page index."""

    def search(
        self, *, query: str, limit: int, offset: int
    ) -> ReferenceLibrarySearchPage:
        """Return a ranked window for a bounded query."""
        ...


class UnavailableReferenceLibraryProvider:
    """Fail-closed default when owner stores are not configured."""

    def documents(
        self, *, scope: ReferenceCatalogScope
    ) -> tuple[ReferenceLibraryDocument, ...]:
        """Offer no public documents and never report empty private state."""
        if scope is ReferenceCatalogScope.PUBLIC:
            return ()
        raise ReferenceLibraryUnavailable

    def document(
        self, *, document_id: str, scope: ReferenceCatalogScope
    ) -> ReferenceLibraryDocumentDetail:
        """Hide unknown public identities and signal missing CONTROL data."""
        if scope is ReferenceCatalogScope.PUBLIC:
            raise ReferenceLibraryNotFound
        raise ReferenceLibraryUnavailable

    def search(
        self, *, query: str, limit: int, offset: int
    ) -> ReferenceLibrarySearchPage:
        """Distinguish a missing page index from a query with no hits."""
        raise ReferenceLibraryUnavailable
