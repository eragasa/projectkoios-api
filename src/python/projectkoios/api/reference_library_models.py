"""Closed HTTP models for catalog records and bounded page citations."""

from __future__ import annotations

import enum
import re
from typing import Annotated, ClassVar

import pydantic

_MAX_DOCUMENTS: int = 10_000
_MAX_PAGES: int = 10_000
_MAX_SEARCH_RESULTS: int = 50
_MAX_TEXT_CHARACTERS: int = 4_000
_CONTROL_CHARACTER: re.Pattern[str] = re.compile(pattern=r"[\x00-\x1f\x7f]")
_PATH_SEPARATOR: re.Pattern[str] = re.compile(pattern=r"[/\\]")
_HASH_LIKE: re.Pattern[str] = re.compile(
    pattern=r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])", flags=re.I
)
REFERENCE_DOCUMENT_ID_PATTERN: str = r"^doc-[0-9]{2,5}$"
ReferenceLibraryDocumentId = Annotated[
    str,
    pydantic.Field(
        min_length=6, max_length=9, pattern=REFERENCE_DOCUMENT_ID_PATTERN
    ),
]


class ReferenceSourceStatus(enum.StrEnum):
    """Identify source custody evidence, not publication rights."""

    OBSERVED_SOURCE_COPY = "observed-source-copy"
    MANAGED_PRIVATE_INTEGRITY_VALIDATED_SOURCE = (
        "managed-private-integrity-validated-source"
    )


class ReferenceReviewStatus(enum.StrEnum):
    """Report current technical or human review evidence, not approval."""

    NOT_ESTABLISHED = "not-established"
    RECORDED = "recorded"


class ReferenceCatalogStatus(enum.StrEnum):
    """Describe membership in the selected reference catalog."""

    CATALOGED = "cataloged"


class ReferenceIdentityStatus(enum.StrEnum):
    """Keep proposed references distinct from accepted identities."""

    UNACCEPTED_CANDIDATE = "unaccepted-candidate"


class ReferenceCitekeyStatus(enum.StrEnum):
    """Distinguish proposed keys from canonical citations."""

    PROPOSED_NONCANONICAL = "proposed-noncanonical"


class ReferencePublicationEligibility(enum.StrEnum):
    """Require explicit eligibility before exposing public records."""

    ELIGIBLE = "eligible"
    NOT_ESTABLISHED = "not-established"


class ReferenceSearchStatus(enum.StrEnum):
    """Distinguish indexed pages from pending or excluded records."""

    INDEXED = "indexed"
    EXCLUDED = "excluded"
    PENDING = "pending"


class ReferenceLibraryDocumentResponse(pydantic.BaseModel):
    """Display catalog metadata and independently admitted resource links."""

    model_config: ClassVar[pydantic.ConfigDict] = pydantic.ConfigDict(
        frozen=True, extra="forbid"
    )

    document_id: ReferenceLibraryDocumentId
    filename: str = pydantic.Field(min_length=1, max_length=500)
    title: str = pydantic.Field(min_length=1, max_length=1_000)
    collection_id: str = pydantic.Field(
        min_length=1,
        max_length=100,
        pattern=r"^[a-z][a-z0-9._-]*$",
    )
    collection_label: str = pydantic.Field(min_length=1, max_length=200)
    source_asset_count: int = pydantic.Field(strict=True, ge=1, le=10_000)
    source_status: ReferenceSourceStatus
    review_status: ReferenceReviewStatus
    catalog_status: ReferenceCatalogStatus
    identity_status: ReferenceIdentityStatus
    citekey_status: ReferenceCitekeyStatus
    publication_eligibility: ReferencePublicationEligibility
    search_status: ReferenceSearchStatus
    search_status_reason: str = pydantic.Field(min_length=1, max_length=500)
    indexed_page_count: int = pydantic.Field(strict=True, ge=0, le=_MAX_PAGES)
    searchable_page_count: int = pydantic.Field(
        strict=True, ge=0, le=_MAX_PAGES
    )
    detail_href: str = pydantic.Field(
        min_length=1,
        max_length=1_000,
        pattern=r"^/api/references/doc-[0-9]{2,5}$",
    )
    source_href: str | None = pydantic.Field(
        default=None,
        pattern=(r"^/transcript-processing/documents/doc-[0-9]{2,5}/source$"),
    )
    transcript_href: str | None = pydantic.Field(
        default=None,
        pattern=(
            r"^/transcript-processing/documents/doc-[0-9]{2,5}/transcript$"
        ),
    )
    reader_href: str | None = pydantic.Field(
        default=None,
        pattern=(r"^/control/transcript-processing/doc-[0-9]{2,5}/transcript$"),
    )

    @pydantic.field_validator(
        "filename",
        "title",
        "collection_id",
        "collection_label",
        "search_status_reason",
    )
    @classmethod
    def has_safe_display_text(cls, value: str) -> str:
        """Keep private integrity markers out of display fields.

        Parameters
        ----------
        value
            Candidate field supplied by the model validator.

        Returns
        -------
        str
            Display text without private integrity identifiers.

        Raises
        ------
        ValueError
            The supplied projection violates this constraint.
        """
        if (
            _CONTROL_CHARACTER.search(string=value) is not None
            or "sha256" in value.casefold()
            or _HASH_LIKE.search(string=value) is not None
        ):
            raise ValueError("display text contains private integrity metadata")
        return value

    @pydantic.field_validator("filename")
    @classmethod
    def is_basename(cls, value: str) -> str:
        """Reject traversal and directory syntax in a display filename.

        Parameters
        ----------
        value
            Candidate field supplied by the model validator.

        Returns
        -------
        str
            Safe filename without directory components.

        Raises
        ------
        ValueError
            The supplied projection violates this constraint.
        """
        if _PATH_SEPARATOR.search(string=value) is not None or value in {
            ".",
            "..",
        }:
            raise ValueError("filename must not contain path syntax")
        return value

    @pydantic.model_validator(mode="after")
    def has_consistent_links(self) -> ReferenceLibraryDocumentResponse:
        """Check document links and coverage against the selected identity.

        Returns
        -------
        ReferenceLibraryDocumentResponse
            The validated response, unchanged.

        Raises
        ------
        ValueError
            The supplied projection violates this constraint.
        """
        expected_detail: str = f"/api/references/{self.document_id}"
        if self.detail_href != expected_detail:
            raise ValueError("detail link must match the document")
        private_base: str = (
            f"/transcript-processing/documents/{self.document_id}"
        )
        if self.source_href is not None and self.source_href != (
            f"{private_base}/source"
        ):
            raise ValueError("source link must match the document")
        if self.transcript_href is not None and self.transcript_href != (
            f"{private_base}/transcript"
        ):
            raise ValueError("transcript link must match the document")
        expected_reader: str = (
            f"/control/transcript-processing/{self.document_id}/transcript"
        )
        if self.reader_href is not None and self.reader_href != expected_reader:
            raise ValueError("reader link must match the document")
        if self.searchable_page_count > self.indexed_page_count:
            raise ValueError("searchable pages cannot exceed indexed pages")
        if self.search_status is ReferenceSearchStatus.INDEXED:
            if self.indexed_page_count < 1:
                raise ValueError("indexed documents must have indexed pages")
        elif self.indexed_page_count or self.searchable_page_count:
            raise ValueError("non-indexed documents cannot have page coverage")
        return self


class ReferenceLibraryDocumentDetailResponse(ReferenceLibraryDocumentResponse):
    """Add ordered bibliographic metadata to one visible document."""

    entry_type: str = pydantic.Field(
        min_length=1,
        max_length=100,
        pattern=r"^[a-z][a-z0-9-]*$",
    )
    authors: tuple[str, ...] = pydantic.Field(max_length=100)
    year: str | None = pydantic.Field(default=None, pattern=r"^[0-9]{4}$")

    @pydantic.field_validator("authors")
    @classmethod
    def has_safe_authors(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        """Bound each author label and reject private integrity metadata.

        Parameters
        ----------
        values
            Ordered author labels from the visible record.

        Returns
        -------
        tuple[str, ...]
            Checked author names in input order.

        Raises
        ------
        ValueError
            The supplied projection violates this constraint.
        """
        if any(
            not 1 <= len(value) <= 500
            or _CONTROL_CHARACTER.search(string=value) is not None
            or "sha256" in value.casefold()
            or _HASH_LIKE.search(string=value) is not None
            for value in values
        ):
            raise ValueError("authors contain invalid display text")
        return values


class ReferenceLibraryResponse(pydantic.BaseModel):
    """Return an ordered audience-specific catalog without duplicate IDs."""

    model_config: ClassVar[pydantic.ConfigDict] = pydantic.ConfigDict(
        frozen=True, extra="forbid"
    )

    total_documents: int = pydantic.Field(ge=0, le=_MAX_DOCUMENTS)
    documents: tuple[ReferenceLibraryDocumentResponse, ...] = pydantic.Field(
        max_length=_MAX_DOCUMENTS
    )

    @pydantic.model_validator(mode="after")
    def has_consistent_documents(self) -> ReferenceLibraryResponse:
        """Require the advertised count and unique sorted document IDs.

        Returns
        -------
        ReferenceLibraryResponse
            The validated response, unchanged.

        Raises
        ------
        ValueError
            The supplied projection violates this constraint.
        """
        if self.total_documents != len(self.documents):
            raise ValueError("document count must match the collection")
        identities: list[str] = [item.document_id for item in self.documents]
        if identities != sorted(set(identities)):
            raise ValueError("documents must have unique ordered identities")
        return self


class ReferenceSearchResultResponse(pydantic.BaseModel):
    """Cite one physical page without exposing its storage identity."""

    model_config: ClassVar[pydantic.ConfigDict] = pydantic.ConfigDict(
        frozen=True, extra="forbid", strict=True, allow_inf_nan=False
    )

    rank: int = pydantic.Field(ge=1, le=1_000 + _MAX_SEARCH_RESULTS)
    score: float = pydantic.Field(ge=0)
    document_id: ReferenceLibraryDocumentId
    filename: str = pydantic.Field(min_length=1, max_length=500)
    title: str = pydantic.Field(min_length=1, max_length=1_000)
    physical_page: int = pydantic.Field(ge=1, le=_MAX_PAGES)
    printed_page_label: str | None = pydantic.Field(
        default=None,
        min_length=1,
        max_length=100,
    )
    snippet: str = pydantic.Field(min_length=1, max_length=_MAX_TEXT_CHARACTERS)
    catalog_document_href: str = pydantic.Field(
        min_length=1,
        max_length=1_000,
        pattern=r"^/api/references/doc-[0-9]{2,5}$",
    )
    transcript_page_href: str | None = pydantic.Field(
        default=None,
        min_length=1,
        max_length=1_000,
        pattern=(
            r"^/transcript-processing/documents/doc-[0-9]{2,5}/"
            r"transcript/pages/[1-9][0-9]*$"
        ),
    )
    pdf_page_href: str | None = pydantic.Field(
        default=None,
        min_length=1,
        max_length=1_000,
        pattern=(
            r"^/transcript-processing/documents/doc-[0-9]{2,5}/"
            r"source#page=[1-9][0-9]*$"
        ),
    )
    reader_href: str | None = pydantic.Field(
        default=None,
        min_length=1,
        max_length=1_000,
        pattern=(
            r"^/control/transcript-processing/doc-[0-9]{2,5}/"
            r"transcript\?page=[1-9][0-9]*$"
        ),
    )

    @pydantic.field_validator(
        "filename", "title", "printed_page_label", "snippet"
    )
    @classmethod
    def has_safe_text(cls, value: str | None) -> str | None:
        """Exclude private integrity tokens from search display text.

        Parameters
        ----------
        value
            Candidate field supplied by the model validator.

        Returns
        -------
        str | None
            Validated display text or the missing optional label.

        Raises
        ------
        ValueError
            The supplied projection violates this constraint.
        """
        if value is not None and (
            _CONTROL_CHARACTER.search(string=value) is not None
            or "sha256" in value.casefold()
            or _HASH_LIKE.search(string=value) is not None
        ):
            raise ValueError("search text contains private integrity metadata")
        return value

    @pydantic.field_validator("filename")
    @classmethod
    def has_safe_filename(cls, value: str) -> str:
        """Require a basename rather than exposing a search index path.

        Parameters
        ----------
        value
            Candidate field supplied by the model validator.

        Returns
        -------
        str
            Display basename without directory syntax.

        Raises
        ------
        ValueError
            The supplied projection violates this constraint.
        """
        if _PATH_SEPARATOR.search(string=value) is not None or value in {
            ".",
            "..",
        }:
            raise ValueError("filename must not contain path syntax")
        return value

    @pydantic.model_validator(mode="after")
    def has_consistent_links(self) -> ReferenceSearchResultResponse:
        """Bind each search link to its document and physical page.

        Returns
        -------
        ReferenceSearchResultResponse
            The validated response, unchanged.

        Raises
        ------
        ValueError
            The supplied projection violates this constraint.
        """
        catalog: str = f"/api/references/{self.document_id}"
        transcript: str = (
            f"/transcript-processing/documents/{self.document_id}/"
            f"transcript/pages/{self.physical_page}"
        )
        pdf: str = (
            f"/transcript-processing/documents/{self.document_id}/"
            f"source#page={self.physical_page}"
        )
        reader: str = (
            f"/control/transcript-processing/{self.document_id}/"
            f"transcript?page={self.physical_page}"
        )
        if self.catalog_document_href != catalog:
            raise ValueError("catalog link must match the cited document")
        if self.pdf_page_href not in {None, pdf}:
            raise ValueError("PDF link must match the cited page")
        transcript_links: tuple[str | None, str | None] = (
            self.transcript_page_href,
            self.reader_href,
        )
        if transcript_links not in {(None, None), (transcript, reader)}:
            raise ValueError("transcript links must match the cited page")
        return self


class ReferenceSearchResponse(pydantic.BaseModel):
    """Represent a bounded, globally ranked page-search window."""

    model_config: ClassVar[pydantic.ConfigDict] = pydantic.ConfigDict(
        frozen=True, extra="forbid", strict=True
    )

    query: str = pydantic.Field(min_length=1, max_length=256)
    limit: int = pydantic.Field(ge=1, le=_MAX_SEARCH_RESULTS)
    offset: int = pydantic.Field(ge=0, le=1_000)
    total_hits: int = pydantic.Field(ge=0, le=1_000_000_000)
    next_offset: int | None = pydantic.Field(default=None, ge=0, le=1_000)
    result_count: int = pydantic.Field(ge=0, le=_MAX_SEARCH_RESULTS)
    results: tuple[ReferenceSearchResultResponse, ...] = pydantic.Field(
        max_length=_MAX_SEARCH_RESULTS
    )

    @pydantic.model_validator(mode="after")
    def has_consistent_results(self) -> ReferenceSearchResponse:
        """Check rank continuity and the bounded pagination cursor.

        Returns
        -------
        ReferenceSearchResponse
            The validated response, unchanged.

        Raises
        ------
        ValueError
            The supplied projection violates this constraint.
        """
        if self.result_count != len(self.results):
            raise ValueError("result count must match results")
        if len(self.results) > self.limit:
            raise ValueError("results cannot exceed the request limit")
        ranks: list[int] = [item.rank for item in self.results]
        if ranks != list(range(self.offset + 1, self.offset + len(ranks) + 1)):
            raise ValueError("search ranks must be contiguous")
        consumed: int = self.offset + len(self.results)
        # An offset beyond the final hit is legal only for an empty page.
        # Before the end, an empty window would repeat the same cursor.
        if self.results and consumed > self.total_hits:
            raise ValueError("search rank exceeds the total hit count")
        if not self.results and self.offset < self.total_hits:
            raise ValueError("search page did not advance")
        expected_next: int | None = (
            consumed
            if consumed < self.total_hits and consumed <= 1_000
            else None
        )
        if self.next_offset != expected_next:
            raise ValueError("next offset must match the bounded result window")
        return self
