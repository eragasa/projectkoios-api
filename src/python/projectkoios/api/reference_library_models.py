"""Closed HTTP models for catalog records and bounded page citations."""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

_MAX_DOCUMENTS = 10_000
_MAX_PAGES = 10_000
_MAX_SEARCH_RESULTS = 50
_MAX_TEXT_CHARACTERS = 4_000
_CONTROL_CHARACTER = re.compile(r"[\x00-\x1f\x7f]")
_PATH_SEPARATOR = re.compile(r"[/\\]")
_HASH_LIKE = re.compile(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])", re.I)
ReferenceLibraryDocumentId = Annotated[
    str,
    Field(min_length=6, max_length=9, pattern=r"^doc-[0-9]{2,5}$"),
]


class ReferenceSourceStatus(StrEnum):
    OBSERVED_SOURCE_COPY = "observed-source-copy"
    MANAGED_PRIVATE_INTEGRITY_VALIDATED_SOURCE = (
        "managed-private-integrity-validated-source"
    )


class ReferenceReviewStatus(StrEnum):
    NOT_ESTABLISHED = "not-established"


class ReferenceCatalogStatus(StrEnum):
    CATALOGED = "cataloged"


class ReferenceIdentityStatus(StrEnum):
    UNACCEPTED_CANDIDATE = "unaccepted-candidate"


class ReferenceCitekeyStatus(StrEnum):
    PROPOSED_NONCANONICAL = "proposed-noncanonical"


class ReferencePublicationEligibility(StrEnum):
    ELIGIBLE = "eligible"
    NOT_ESTABLISHED = "not-established"


class ReferenceSearchStatus(StrEnum):
    INDEXED = "indexed"
    EXCLUDED = "excluded"
    PENDING = "pending"


class ReferenceLibraryDocumentResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: ReferenceLibraryDocumentId
    filename: str = Field(min_length=1, max_length=500)
    title: str = Field(min_length=1, max_length=1_000)
    collection_id: str = Field(
        min_length=1,
        max_length=100,
        pattern=r"^[a-z][a-z0-9._-]*$",
    )
    collection_label: str = Field(min_length=1, max_length=200)
    source_asset_count: int = Field(ge=1, le=10_000)
    source_status: ReferenceSourceStatus
    review_status: ReferenceReviewStatus
    catalog_status: ReferenceCatalogStatus
    identity_status: ReferenceIdentityStatus
    citekey_status: ReferenceCitekeyStatus
    publication_eligibility: ReferencePublicationEligibility
    search_status: ReferenceSearchStatus
    search_status_reason: str = Field(min_length=1, max_length=500)
    indexed_page_count: int = Field(ge=0, le=_MAX_PAGES)
    searchable_page_count: int = Field(ge=0, le=_MAX_PAGES)
    detail_href: str = Field(
        min_length=1,
        max_length=1_000,
        pattern=r"^/api/references/doc-[0-9]{2,5}$",
    )
    source_href: str | None = Field(
        default=None,
        pattern=(r"^/transcript-processing/documents/doc-[0-9]{2,5}/source$"),
    )
    transcript_href: str | None = Field(
        default=None,
        pattern=(
            r"^/transcript-processing/documents/doc-[0-9]{2,5}/transcript$"
        ),
    )
    reader_href: str | None = Field(
        default=None,
        pattern=(r"^/control/transcript-processing/doc-[0-9]{2,5}/transcript$"),
    )

    @field_validator(
        "filename",
        "title",
        "collection_id",
        "collection_label",
        "search_status_reason",
    )
    @classmethod
    def has_safe_display_text(cls, value: str) -> str:
        if (
            _CONTROL_CHARACTER.search(value) is not None
            or "sha256" in value.casefold()
            or _HASH_LIKE.search(value) is not None
        ):
            raise ValueError("display text contains private integrity metadata")
        return value

    @field_validator("filename")
    @classmethod
    def is_basename(cls, value: str) -> str:
        if _PATH_SEPARATOR.search(value) is not None or value in {".", ".."}:
            raise ValueError("filename must not contain path syntax")
        return value

    @model_validator(mode="after")
    def has_consistent_links(self) -> ReferenceLibraryDocumentResponse:
        expected_detail = f"/api/references/{self.document_id}"
        if self.detail_href != expected_detail:
            raise ValueError("detail link must match the document")
        private_base = f"/transcript-processing/documents/{self.document_id}"
        if self.source_href is not None and self.source_href != (
            f"{private_base}/source"
        ):
            raise ValueError("source link must match the document")
        if self.transcript_href is not None and self.transcript_href != (
            f"{private_base}/transcript"
        ):
            raise ValueError("transcript link must match the document")
        expected_reader = (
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
    entry_type: str = Field(
        min_length=1,
        max_length=100,
        pattern=r"^[a-z][a-z0-9-]*$",
    )
    authors: tuple[str, ...] = Field(max_length=100)
    year: str | None = Field(default=None, pattern=r"^[0-9]{4}$")

    @field_validator("authors")
    @classmethod
    def has_safe_authors(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if any(
            not 1 <= len(value) <= 500
            or _CONTROL_CHARACTER.search(value) is not None
            or "sha256" in value.casefold()
            or _HASH_LIKE.search(value) is not None
            for value in values
        ):
            raise ValueError("authors contain invalid display text")
        return values


class ReferenceLibraryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_documents: int = Field(ge=0, le=_MAX_DOCUMENTS)
    documents: tuple[ReferenceLibraryDocumentResponse, ...] = Field(
        max_length=_MAX_DOCUMENTS
    )

    @model_validator(mode="after")
    def has_consistent_documents(self) -> ReferenceLibraryResponse:
        if self.total_documents != len(self.documents):
            raise ValueError("document count must match the collection")
        identities = [item.document_id for item in self.documents]
        if identities != sorted(set(identities)):
            raise ValueError("documents must have unique ordered identities")
        return self


class ReferenceSearchResultResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    rank: int = Field(ge=1, le=1_000 + _MAX_SEARCH_RESULTS)
    score: float = Field(ge=0)
    document_id: ReferenceLibraryDocumentId
    filename: str = Field(min_length=1, max_length=500)
    title: str = Field(min_length=1, max_length=1_000)
    physical_page: int = Field(ge=1, le=_MAX_PAGES)
    printed_page_label: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
    )
    snippet: str = Field(min_length=1, max_length=_MAX_TEXT_CHARACTERS)
    catalog_document_href: str = Field(
        min_length=1,
        max_length=1_000,
        pattern=r"^/api/references/doc-[0-9]{2,5}$",
    )
    transcript_page_href: str | None = Field(
        default=None,
        min_length=1,
        max_length=1_000,
        pattern=(
            r"^/transcript-processing/documents/doc-[0-9]{2,5}/"
            r"transcript/pages/[1-9][0-9]*$"
        ),
    )
    pdf_page_href: str | None = Field(
        default=None,
        min_length=1,
        max_length=1_000,
        pattern=(
            r"^/transcript-processing/documents/doc-[0-9]{2,5}/"
            r"source#page=[1-9][0-9]*$"
        ),
    )
    reader_href: str | None = Field(
        default=None,
        min_length=1,
        max_length=1_000,
        pattern=(
            r"^/control/transcript-processing/doc-[0-9]{2,5}/"
            r"transcript\?page=[1-9][0-9]*$"
        ),
    )

    @field_validator("filename", "title", "printed_page_label", "snippet")
    @classmethod
    def has_safe_text(cls, value: str | None) -> str | None:
        if value is not None and (
            _CONTROL_CHARACTER.search(value) is not None
            or "sha256" in value.casefold()
            or _HASH_LIKE.search(value) is not None
        ):
            raise ValueError("search text contains private integrity metadata")
        return value

    @field_validator("filename")
    @classmethod
    def has_safe_filename(cls, value: str) -> str:
        if _PATH_SEPARATOR.search(value) is not None or value in {".", ".."}:
            raise ValueError("filename must not contain path syntax")
        return value

    @model_validator(mode="after")
    def has_consistent_links(self) -> ReferenceSearchResultResponse:
        catalog = f"/api/references/{self.document_id}"
        transcript = (
            f"/transcript-processing/documents/{self.document_id}/"
            f"transcript/pages/{self.physical_page}"
        )
        pdf = (
            f"/transcript-processing/documents/{self.document_id}/"
            f"source#page={self.physical_page}"
        )
        reader = (
            f"/control/transcript-processing/{self.document_id}/"
            f"transcript?page={self.physical_page}"
        )
        if self.catalog_document_href != catalog:
            raise ValueError("catalog link must match the cited document")
        if self.pdf_page_href not in {None, pdf}:
            raise ValueError("PDF link must match the cited page")
        transcript_links = (self.transcript_page_href, self.reader_href)
        if transcript_links not in {(None, None), (transcript, reader)}:
            raise ValueError("transcript links must match the cited page")
        return self


class ReferenceSearchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=256)
    limit: int = Field(ge=1, le=_MAX_SEARCH_RESULTS)
    offset: int = Field(ge=0, le=1_000)
    total_hits: int = Field(ge=0, le=1_000_000_000)
    next_offset: int | None = Field(default=None, ge=0, le=1_000)
    result_count: int = Field(ge=0, le=_MAX_SEARCH_RESULTS)
    results: tuple[ReferenceSearchResultResponse, ...] = Field(
        max_length=_MAX_SEARCH_RESULTS
    )

    @model_validator(mode="after")
    def has_consistent_results(self) -> ReferenceSearchResponse:
        if self.result_count != len(self.results):
            raise ValueError("result count must match results")
        if len(self.results) > self.limit:
            raise ValueError("results cannot exceed the request limit")
        ranks = [item.rank for item in self.results]
        if ranks != list(range(self.offset + 1, self.offset + len(ranks) + 1)):
            raise ValueError("search ranks must be contiguous")
        consumed = self.offset + len(self.results)
        expected_next = (
            consumed
            if consumed < self.total_hits and consumed <= 1_000
            else None
        )
        if self.next_offset != expected_next:
            raise ValueError("next offset must match the bounded result window")
        return self
