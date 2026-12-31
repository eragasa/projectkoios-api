"""Validate CONTROL queue, transcript, evidence and enrichment responses."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated

from projectkoios.api.boundary_models import OpaqueId, SafeRelativePosixPath
from pydantic import BaseModel, ConfigDict, Field, model_validator

_MAX_DOCUMENTS = 10_000
_MAX_FAILURES = 20
_MAX_PAGES = 1_000_000
_MAX_TRANSCRIPT_PAGES = 10_000
_MAX_TRANSCRIPT_PAGE_LIMIT = 50
_MAX_SECONDS = 10_000_000_000
_MAX_TEXT_CHARACTERS = 2_000_000
_MAX_ENRICHMENT_ITEMS = 256
_MAX_ASSOCIATIONS = 256
_MAX_ASSOCIATION_TEXT_CHARACTERS = 65_536
_MAX_LATEX_CHARACTERS = 2_048
_MAX_ORDER_INDEX = 1_000_000
RunScopedDocumentId = Annotated[
    str,
    Field(min_length=6, max_length=9, pattern=r"^doc-[0-9]{2,5}$"),
]
BoundedUtcTimestamp = Annotated[str, Field(min_length=20, max_length=40)]


class TranscriptProcessingRunStatus(StrEnum):
    RUNNING = "RUNNING"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"


class TranscriptProcessingDocumentStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"


class TranscriptProcessingChosenSource(StrEnum):
    NATIVE = "native"
    OCR = "ocr"
    OLLAMA = "ollama"


class TranscriptProcessingReviewStatus(StrEnum):
    AUTOMATED_UNREVIEWED = "AUTOMATED_UNREVIEWED"


class TranscriptProcessingEnrichmentAvailability(StrEnum):
    AVAILABLE = "AVAILABLE"
    PROCESSING = "PROCESSING"
    UNAVAILABLE = "UNAVAILABLE"


class TranscriptProcessingEquationRole(StrEnum):
    PRIMARY = "PRIMARY"


class TranscriptProcessingEquationStatus(StrEnum):
    PROPOSED = "PROPOSED"


class TranscriptProcessingEquationDisplayMode(StrEnum):
    DISPLAY = "DISPLAY"
    INLINE = "INLINE"


class TranscriptProcessingFigureStatus(StrEnum):
    PROPOSED = "PROPOSED"
    AMBIGUOUS = "AMBIGUOUS"


class TranscriptProcessingFigureAssociationRole(StrEnum):
    CAPTION = "CAPTION"
    SUBFIGURE_LABEL = "SUBFIGURE_LABEL"
    LEGEND = "LEGEND"


class DeficientPageCounts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: int = Field(ge=0, le=_MAX_PAGES)
    complete: int = Field(ge=0, le=_MAX_PAGES)
    running: int = Field(ge=0, le=_MAX_PAGES)
    failed: int = Field(ge=0, le=_MAX_PAGES)
    pending: int = Field(ge=0, le=_MAX_PAGES)

    @model_validator(mode="after")
    def has_consistent_total(self) -> DeficientPageCounts:
        if self.total != (
            self.complete + self.running + self.failed + self.pending
        ):
            raise ValueError("deficient page counts must sum to the total")
        return self


class ChosenSourceCounts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    native: int = Field(ge=0, le=_MAX_PAGES)
    ocr: int = Field(ge=0, le=_MAX_PAGES)
    ollama: int = Field(ge=0, le=_MAX_PAGES)

    @property
    def total(self) -> int:
        return self.native + self.ocr + self.ollama


class TranscriptProcessingCurrentResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: RunScopedDocumentId
    physical_page: int = Field(ge=1, le=_MAX_PAGES)
    deficient_page_position: int = Field(ge=1, le=_MAX_PAGES)


class TranscriptProcessingDocumentResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: RunScopedDocumentId
    operator_label: str = Field(min_length=1, max_length=500)
    source_name: SafeRelativePosixPath
    source_href: str = Field(
        min_length=1,
        max_length=1000,
        pattern=r"^/transcript-processing/documents/[^/]+/source$",
    )
    transcript_href: str | None = Field(
        pattern=r"^/transcript-processing/documents/[^/]+/transcript$"
    )
    queue_position: int = Field(ge=1, le=_MAX_DOCUMENTS)
    status: TranscriptProcessingDocumentStatus
    deficient_pages: DeficientPageCounts
    chosen_sources: ChosenSourceCounts

    @model_validator(mode="after")
    def has_consistent_sources(self) -> TranscriptProcessingDocumentResponse:
        if self.chosen_sources.total != self.deficient_pages.complete:
            raise ValueError("chosen source counts must sum to complete pages")
        expected_base = f"/transcript-processing/documents/{self.document_id}"
        if self.source_href != f"{expected_base}/source":
            raise ValueError("source link must match the run-scoped document")
        expected_transcript = (
            f"{expected_base}/transcript"
            if self.status is TranscriptProcessingDocumentStatus.COMPLETE
            else None
        )
        if self.transcript_href != expected_transcript:
            raise ValueError(
                "transcript link must match completed document availability"
            )
        return self


class TranscriptProcessingFailureResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    failure_id: OpaqueId
    document_id: RunScopedDocumentId
    physical_page: int = Field(ge=1, le=_MAX_PAGES)
    code: str = Field(
        min_length=1,
        max_length=100,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$",
    )
    display_message: str = Field(min_length=1, max_length=500)
    occurred_at_utc: BoundedUtcTimestamp


class TranscriptProcessingRunResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: OpaqueId
    status: TranscriptProcessingRunStatus
    started_at_utc: BoundedUtcTimestamp
    updated_at_utc: BoundedUtcTimestamp
    elapsed_seconds: int = Field(ge=0, le=_MAX_SECONDS)
    estimated_remaining_seconds: int | None = Field(
        default=None,
        ge=0,
        le=_MAX_SECONDS,
    )
    current: TranscriptProcessingCurrentResponse | None
    selected_documents: tuple[TranscriptProcessingDocumentResponse, ...] = (
        Field(min_length=1, max_length=_MAX_DOCUMENTS)
    )
    recent_failures: tuple[TranscriptProcessingFailureResponse, ...] = Field(
        max_length=_MAX_FAILURES
    )

    @model_validator(mode="after")
    def has_consistent_queue(self) -> TranscriptProcessingRunResponse:
        positions = [item.queue_position for item in self.selected_documents]
        if positions != list(range(1, len(positions) + 1)):
            raise ValueError(
                "selected documents must have contiguous queue order"
            )
        document_ids = [item.document_id for item in self.selected_documents]
        if len(document_ids) != len(set(document_ids)):
            raise ValueError("selected document identities must be unique")
        if self.current is not None and (
            self.current.document_id not in set(document_ids)
        ):
            raise ValueError("current work must belong to the selected queue")
        return self


class TranscriptProcessingEquationCounts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    primary: int = Field(ge=0, le=_MAX_ENRICHMENT_ITEMS)
    auxiliary: int = Field(ge=0, le=_MAX_ENRICHMENT_ITEMS)
    rejected: int = Field(ge=0, le=_MAX_ENRICHMENT_ITEMS)
    failed: int = Field(ge=0, le=_MAX_ENRICHMENT_ITEMS)
    not_requested: int = Field(ge=0, le=_MAX_ENRICHMENT_ITEMS)


class TranscriptProcessingEquationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    equation_id: str = Field(pattern=r"^equation-[0-9]{3}$")
    role: TranscriptProcessingEquationRole
    status: TranscriptProcessingEquationStatus
    latex: str = Field(min_length=1, max_length=_MAX_LATEX_CHARACTERS)
    display_mode: TranscriptProcessingEquationDisplayMode
    order_index: int = Field(ge=0, le=_MAX_ORDER_INDEX)
    image_href: str = Field(
        min_length=1,
        max_length=1000,
        pattern=(
            r"^/transcript-processing/documents/[^/]+/transcript/pages/"
            r"[1-9][0-9]*/equations/equation-[0-9]{3}/image$"
        ),
    )


class TranscriptProcessingFigureAssociationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: TranscriptProcessingFigureAssociationRole
    text: str = Field(
        min_length=1,
        max_length=_MAX_ASSOCIATION_TEXT_CHARACTERS,
    )


class TranscriptProcessingFigureResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    figure_id: str = Field(pattern=r"^figure-[0-9]{3}$")
    status: TranscriptProcessingFigureStatus
    label: str | None = Field(default=None, min_length=1, max_length=500)
    caption: str | None = Field(
        default=None,
        min_length=1,
        max_length=_MAX_ASSOCIATION_TEXT_CHARACTERS,
    )
    associations: tuple[TranscriptProcessingFigureAssociationResponse, ...] = (
        Field(max_length=_MAX_ASSOCIATIONS)
    )
    order_index: int = Field(ge=0, le=_MAX_ORDER_INDEX)
    image_href: str = Field(
        min_length=1,
        max_length=1000,
        pattern=(
            r"^/transcript-processing/documents/[^/]+/transcript/pages/"
            r"[1-9][0-9]*/figures/figure-[0-9]{3}/image$"
        ),
    )

    @model_validator(mode="after")
    def has_consistent_caption(self) -> TranscriptProcessingFigureResponse:
        captions = tuple(
            association.text
            for association in self.associations
            if association.role
            is TranscriptProcessingFigureAssociationRole.CAPTION
        )
        expected_caption = captions[0] if captions else None
        if len(captions) > 1 or self.caption != expected_caption:
            raise ValueError(
                "figure caption must match its caption association"
            )
        return self


class TranscriptProcessingPageEnrichmentResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    availability: TranscriptProcessingEnrichmentAvailability
    equation_counts: TranscriptProcessingEquationCounts | None
    equations: tuple[TranscriptProcessingEquationResponse, ...] = Field(
        max_length=_MAX_ENRICHMENT_ITEMS
    )
    figure_count: int | None = Field(
        default=None,
        ge=0,
        le=_MAX_ENRICHMENT_ITEMS,
    )
    figures: tuple[TranscriptProcessingFigureResponse, ...] = Field(
        max_length=_MAX_ENRICHMENT_ITEMS
    )

    @model_validator(mode="after")
    def has_consistent_availability(
        self,
    ) -> TranscriptProcessingPageEnrichmentResponse:
        if (
            self.availability
            is TranscriptProcessingEnrichmentAvailability.AVAILABLE
        ):
            if self.equation_counts is None or self.figure_count is None:
                raise ValueError("available enrichment must include counts")
            if self.equation_counts.primary != len(self.equations):
                raise ValueError("primary equation count must match equations")
            if self.figure_count != len(self.figures):
                raise ValueError("figure count must match figures")
        elif (
            self.equation_counts is not None
            or self.figure_count is not None
            or self.equations
            or self.figures
        ):
            raise ValueError("unavailable enrichment cannot include content")
        return self


class TranscriptProcessingTranscriptPageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    physical_page: int = Field(ge=1, le=_MAX_TRANSCRIPT_PAGES)
    printed_page_label: str | None = Field(
        min_length=1,
        max_length=100,
    )
    chosen_source: TranscriptProcessingChosenSource
    text: str = Field(max_length=_MAX_TEXT_CHARACTERS)
    review_status: TranscriptProcessingReviewStatus
    pdf_page_href: str = Field(
        min_length=1,
        max_length=1000,
        pattern=(
            r"^/transcript-processing/documents/[^/]+/source#page=[1-9][0-9]*$"
        ),
    )
    enrichment: TranscriptProcessingPageEnrichmentResponse

    @model_validator(mode="after")
    def has_consistent_enrichment_links(
        self,
    ) -> TranscriptProcessingTranscriptPageResponse:
        transcript_base = (
            self.pdf_page_href.split("/source#page=", maxsplit=1)[0]
            + f"/transcript/pages/{self.physical_page}"
        )
        expected_equation_ids = [
            f"equation-{position:03d}"
            for position in range(1, len(self.enrichment.equations) + 1)
        ]
        if [item.equation_id for item in self.enrichment.equations] != (
            expected_equation_ids
        ):
            raise ValueError("equation IDs must be contiguous page-scoped IDs")
        if any(
            item.image_href
            != f"{transcript_base}/equations/{item.equation_id}/image"
            for item in self.enrichment.equations
        ):
            raise ValueError(
                "equation image links must match the transcript page"
            )
        expected_figure_ids = [
            f"figure-{position:03d}"
            for position in range(1, len(self.enrichment.figures) + 1)
        ]
        if [item.figure_id for item in self.enrichment.figures] != (
            expected_figure_ids
        ):
            raise ValueError("figure IDs must be contiguous page-scoped IDs")
        if any(
            item.image_href
            != f"{transcript_base}/figures/{item.figure_id}/image"
            for item in self.enrichment.figures
        ):
            raise ValueError(
                "figure image links must match the transcript page"
            )
        return self


class TranscriptProcessingTranscriptResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: RunScopedDocumentId
    operator_label: str = Field(min_length=1, max_length=500)
    status: TranscriptProcessingDocumentStatus
    total_pages: int = Field(ge=1, le=_MAX_TRANSCRIPT_PAGES)
    matching_pages: int = Field(ge=0, le=_MAX_TRANSCRIPT_PAGES)
    offset: int = Field(ge=0, le=_MAX_TRANSCRIPT_PAGES)
    limit: int = Field(ge=1, le=_MAX_TRANSCRIPT_PAGE_LIMIT)
    pages: tuple[TranscriptProcessingTranscriptPageResponse, ...] = Field(
        max_length=_MAX_TRANSCRIPT_PAGE_LIMIT
    )

    @model_validator(mode="after")
    def has_consistent_page_window(
        self,
    ) -> TranscriptProcessingTranscriptResponse:
        if self.status is not TranscriptProcessingDocumentStatus.COMPLETE:
            raise ValueError("available transcript must be complete")
        if self.matching_pages > self.total_pages:
            raise ValueError("matching pages cannot exceed total pages")
        if len(self.pages) > self.limit:
            raise ValueError("transcript page window cannot exceed its limit")
        physical_pages = [page.physical_page for page in self.pages]
        if physical_pages != sorted(set(physical_pages)):
            raise ValueError("transcript pages must be unique and ordered")
        pdf_base = f"/transcript-processing/documents/{self.document_id}/source"
        if any(
            page.pdf_page_href != f"{pdf_base}#page={page.physical_page}"
            for page in self.pages
        ):
            raise ValueError("PDF page links must match transcript pages")
        return self


class TranscriptProcessingPageEvidenceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: RunScopedDocumentId
    physical_page: int = Field(ge=1, le=_MAX_PAGES)
    printed_page_label: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
    )
    status: TranscriptProcessingDocumentStatus
    chosen_source: TranscriptProcessingChosenSource | None
    native_text: str = Field(max_length=_MAX_TEXT_CHARACTERS)
    composed_text: str | None = Field(
        default=None,
        max_length=_MAX_TEXT_CHARACTERS,
    )
