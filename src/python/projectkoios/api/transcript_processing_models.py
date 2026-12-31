"""Validate CONTROL queue, transcript, evidence and enrichment responses."""

from __future__ import annotations

import enum
from typing import Annotated, ClassVar

import projectkoios.api.boundary_models as boundary
import pydantic

_MAX_DOCUMENTS: int = 10_000
_MAX_FAILURES: int = 20
_MAX_PAGES: int = 1_000_000
_MAX_TRANSCRIPT_PAGES: int = 10_000
_MAX_TRANSCRIPT_PAGE_LIMIT: int = 50
_MAX_SECONDS: int = 10_000_000_000
_MAX_TEXT_CHARACTERS: int = 2_000_000
_MAX_ENRICHMENT_ITEMS: int = 256
_MAX_ASSOCIATIONS: int = 256
_MAX_ASSOCIATION_TEXT_CHARACTERS: int = 65_536
_MAX_LATEX_CHARACTERS: int = 2_048
_MAX_ORDER_INDEX: int = 1_000_000
RunScopedDocumentId = Annotated[
    str,
    pydantic.Field(min_length=6, max_length=9, pattern=r"^doc-[0-9]{2,5}$"),
]
BoundedUtcTimestamp = Annotated[
    str, pydantic.Field(min_length=20, max_length=40)
]


class TranscriptProcessingRunStatus(enum.StrEnum):
    """Report worker activity separately from document completion."""

    RUNNING = "RUNNING"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"


class TranscriptProcessingDocumentStatus(enum.StrEnum):
    """Describe the state of selected deficient pages."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"


class TranscriptProcessingChosenSource(enum.StrEnum):
    """Identify which source supplied the displayed page text."""

    NATIVE = "native"
    OCR = "ocr"
    OLLAMA = "ollama"


class TranscriptProcessingReviewStatus(enum.StrEnum):
    """Mark machine output as unreviewed, not accepted evidence."""

    AUTOMATED_UNREVIEWED = "AUTOMATED_UNREVIEWED"


class TranscriptProcessingEnrichmentAvailability(enum.StrEnum):
    """Separate missing enrichment from work in progress."""

    AVAILABLE = "AVAILABLE"
    PROCESSING = "PROCESSING"
    UNAVAILABLE = "UNAVAILABLE"


class TranscriptProcessingEquationRole(enum.StrEnum):
    """Limit displayed equations to primary assemblies."""

    PRIMARY = "PRIMARY"


class TranscriptProcessingEquationStatus(enum.StrEnum):
    """Mark an equation as a proposal, not a verified transcription."""

    PROPOSED = "PROPOSED"


class TranscriptProcessingEquationDisplayMode(enum.StrEnum):
    """Select inline or display presentation for proposed mathematics."""

    DISPLAY = "DISPLAY"
    INLINE = "INLINE"


class TranscriptProcessingFigureStatus(enum.StrEnum):
    """Report whether the figure proposal is ambiguous."""

    PROPOSED = "PROPOSED"
    AMBIGUOUS = "AMBIGUOUS"


class TranscriptProcessingFigureAssociationRole(enum.StrEnum):
    """Describe how nearby text relates to a figure."""

    CAPTION = "CAPTION"
    SUBFIGURE_LABEL = "SUBFIGURE_LABEL"
    LEGEND = "LEGEND"


class DeficientPageCounts(pydantic.BaseModel):
    """Count queued pages by mutually exclusive processing state."""

    model_config: ClassVar[pydantic.ConfigDict] = pydantic.ConfigDict(
        frozen=True, extra="forbid"
    )

    total: int = pydantic.Field(ge=0, le=_MAX_PAGES)
    complete: int = pydantic.Field(ge=0, le=_MAX_PAGES)
    running: int = pydantic.Field(ge=0, le=_MAX_PAGES)
    failed: int = pydantic.Field(ge=0, le=_MAX_PAGES)
    pending: int = pydantic.Field(ge=0, le=_MAX_PAGES)

    @pydantic.model_validator(mode="after")
    def has_consistent_total(self) -> DeficientPageCounts:
        """Require all four page states to partition the selected pages.

        Returns
        -------
        DeficientPageCounts
            The validated response, unchanged.

        Raises
        ------
        ValueError
            The supplied projection violates this constraint.
        """
        if self.total != (
            self.complete + self.running + self.failed + self.pending
        ):
            raise ValueError("deficient page counts must sum to the total")
        return self


class ChosenSourceCounts(pydantic.BaseModel):
    """Count completed deficient pages by their selected text source."""

    model_config: ClassVar[pydantic.ConfigDict] = pydantic.ConfigDict(
        frozen=True, extra="forbid"
    )

    native: int = pydantic.Field(ge=0, le=_MAX_PAGES)
    ocr: int = pydantic.Field(ge=0, le=_MAX_PAGES)
    ollama: int = pydantic.Field(ge=0, le=_MAX_PAGES)

    @property
    def total(self) -> int:
        """Count all completed pages with a selected source.

        Returns
        -------
        int
            Count of pages resolved by any supported text source.
        """
        return self.native + self.ocr + self.ollama


class TranscriptProcessingCurrentResponse(pydantic.BaseModel):
    """Locate current work in the physical and deficient page sequences."""

    model_config: ClassVar[pydantic.ConfigDict] = pydantic.ConfigDict(
        frozen=True, extra="forbid"
    )

    document_id: RunScopedDocumentId
    physical_page: int = pydantic.Field(ge=1, le=_MAX_PAGES)
    deficient_page_position: int = pydantic.Field(ge=1, le=_MAX_PAGES)


class TranscriptProcessingDocumentResponse(pydantic.BaseModel):
    """Identify a queue selection and its available reading resources."""

    model_config: ClassVar[pydantic.ConfigDict] = pydantic.ConfigDict(
        frozen=True, extra="forbid"
    )

    document_id: RunScopedDocumentId
    operator_label: str = pydantic.Field(min_length=1, max_length=500)
    source_name: boundary.SafeRelativePosixPath
    source_href: str = pydantic.Field(
        min_length=1,
        max_length=1000,
        pattern=r"^/transcript-processing/documents/[^/]+/source$",
    )
    transcript_href: str | None = pydantic.Field(
        pattern=r"^/transcript-processing/documents/[^/]+/transcript$"
    )
    queue_position: int = pydantic.Field(ge=1, le=_MAX_DOCUMENTS)
    status: TranscriptProcessingDocumentStatus
    deficient_pages: DeficientPageCounts
    chosen_sources: ChosenSourceCounts

    @pydantic.model_validator(mode="after")
    def has_consistent_sources(self) -> TranscriptProcessingDocumentResponse:
        """Match source counts and reading links to document completion.

        Returns
        -------
        TranscriptProcessingDocumentResponse
            The validated response, unchanged.

        Raises
        ------
        ValueError
            The supplied projection violates this constraint.
        """
        if self.chosen_sources.total != self.deficient_pages.complete:
            raise ValueError("chosen source counts must sum to complete pages")
        expected_base: str = (
            f"/transcript-processing/documents/{self.document_id}"
        )
        if self.source_href != f"{expected_base}/source":
            raise ValueError("source link must match the run-scoped document")
        expected_transcript: str | None = (
            f"{expected_base}/transcript"
            if self.status is TranscriptProcessingDocumentStatus.COMPLETE
            else None
        )
        if self.transcript_href != expected_transcript:
            raise ValueError(
                "transcript link must match completed document availability"
            )
        return self


class TranscriptProcessingFailureResponse(pydantic.BaseModel):
    """Report one recent page failure without private diagnostics."""

    model_config: ClassVar[pydantic.ConfigDict] = pydantic.ConfigDict(
        frozen=True, extra="forbid"
    )

    failure_id: boundary.OpaqueId
    document_id: RunScopedDocumentId
    physical_page: int = pydantic.Field(ge=1, le=_MAX_PAGES)
    code: str = pydantic.Field(
        min_length=1,
        max_length=100,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$",
    )
    display_message: str = pydantic.Field(min_length=1, max_length=500)
    occurred_at_utc: BoundedUtcTimestamp


class TranscriptProcessingRunResponse(pydantic.BaseModel):
    """Describe a single queue snapshot with UTC times and a rate estimate."""

    model_config: ClassVar[pydantic.ConfigDict] = pydantic.ConfigDict(
        frozen=True, extra="forbid"
    )

    run_id: boundary.OpaqueId
    status: TranscriptProcessingRunStatus
    started_at_utc: BoundedUtcTimestamp
    updated_at_utc: BoundedUtcTimestamp
    elapsed_seconds: int = pydantic.Field(ge=0, le=_MAX_SECONDS)
    estimated_remaining_seconds: int | None = pydantic.Field(
        default=None,
        ge=0,
        le=_MAX_SECONDS,
    )
    current: TranscriptProcessingCurrentResponse | None
    selected_documents: tuple[TranscriptProcessingDocumentResponse, ...] = (
        pydantic.Field(min_length=1, max_length=_MAX_DOCUMENTS)
    )
    recent_failures: tuple[TranscriptProcessingFailureResponse, ...] = (
        pydantic.Field(max_length=_MAX_FAILURES)
    )

    @pydantic.model_validator(mode="after")
    def has_consistent_queue(self) -> TranscriptProcessingRunResponse:
        """Require consecutive positions and a known current document.

        Returns
        -------
        TranscriptProcessingRunResponse
            The validated response, unchanged.

        Raises
        ------
        ValueError
            The supplied projection violates this constraint.
        """
        positions: list[int] = [
            item.queue_position for item in self.selected_documents
        ]
        if positions != list(range(1, len(positions) + 1)):
            raise ValueError(
                "selected documents must have contiguous queue order"
            )
        document_ids: list[str] = [
            item.document_id for item in self.selected_documents
        ]
        if len(document_ids) != len(set(document_ids)):
            raise ValueError("selected document identities must be unique")
        if self.current is not None and (
            self.current.document_id not in set(document_ids)
        ):
            raise ValueError("current work must belong to the selected queue")
        return self


class TranscriptProcessingEquationCounts(pydantic.BaseModel):
    """Summarize assembly tiers and recognition outcomes on one page."""

    model_config: ClassVar[pydantic.ConfigDict] = pydantic.ConfigDict(
        frozen=True, extra="forbid"
    )

    primary: int = pydantic.Field(ge=0, le=_MAX_ENRICHMENT_ITEMS)
    auxiliary: int = pydantic.Field(ge=0, le=_MAX_ENRICHMENT_ITEMS)
    rejected: int = pydantic.Field(ge=0, le=_MAX_ENRICHMENT_ITEMS)
    failed: int = pydantic.Field(ge=0, le=_MAX_ENRICHMENT_ITEMS)
    not_requested: int = pydantic.Field(ge=0, le=_MAX_ENRICHMENT_ITEMS)


class TranscriptProcessingEquationResponse(pydantic.BaseModel):
    """Expose a primary proposal through a page-local image identity."""

    model_config: ClassVar[pydantic.ConfigDict] = pydantic.ConfigDict(
        frozen=True, extra="forbid"
    )

    equation_id: str = pydantic.Field(pattern=r"^equation-[0-9]{3}$")
    role: TranscriptProcessingEquationRole
    status: TranscriptProcessingEquationStatus
    latex: str = pydantic.Field(min_length=1, max_length=_MAX_LATEX_CHARACTERS)
    display_mode: TranscriptProcessingEquationDisplayMode
    order_index: int = pydantic.Field(ge=0, le=_MAX_ORDER_INDEX)
    image_href: str = pydantic.Field(
        min_length=1,
        max_length=1000,
        pattern=(
            r"^/transcript-processing/documents/[^/]+/transcript/pages/"
            r"[1-9][0-9]*/equations/equation-[0-9]{3}/image$"
        ),
    )


class TranscriptProcessingFigureAssociationResponse(pydantic.BaseModel):
    """Preserve the label role without internal component identifiers."""

    model_config: ClassVar[pydantic.ConfigDict] = pydantic.ConfigDict(
        frozen=True, extra="forbid"
    )

    role: TranscriptProcessingFigureAssociationRole
    text: str = pydantic.Field(
        min_length=1,
        max_length=_MAX_ASSOCIATION_TEXT_CHARACTERS,
    )


class TranscriptProcessingFigureResponse(pydantic.BaseModel):
    """Project figure text and image links in document reading order."""

    model_config: ClassVar[pydantic.ConfigDict] = pydantic.ConfigDict(
        frozen=True, extra="forbid"
    )

    figure_id: str = pydantic.Field(pattern=r"^figure-[0-9]{3}$")
    status: TranscriptProcessingFigureStatus
    label: str | None = pydantic.Field(
        default=None, min_length=1, max_length=500
    )
    caption: str | None = pydantic.Field(
        default=None,
        min_length=1,
        max_length=_MAX_ASSOCIATION_TEXT_CHARACTERS,
    )
    associations: tuple[TranscriptProcessingFigureAssociationResponse, ...] = (
        pydantic.Field(max_length=_MAX_ASSOCIATIONS)
    )
    order_index: int = pydantic.Field(ge=0, le=_MAX_ORDER_INDEX)
    image_href: str = pydantic.Field(
        min_length=1,
        max_length=1000,
        pattern=(
            r"^/transcript-processing/documents/[^/]+/transcript/pages/"
            r"[1-9][0-9]*/figures/figure-[0-9]{3}/image$"
        ),
    )

    @pydantic.model_validator(mode="after")
    def has_consistent_caption(self) -> TranscriptProcessingFigureResponse:
        """Require a unique caption consistent with the association list.

        Returns
        -------
        TranscriptProcessingFigureResponse
            The validated response, unchanged.

        Raises
        ------
        ValueError
            The supplied projection violates this constraint.
        """
        captions: tuple[str, ...] = tuple(
            association.text
            for association in self.associations
            if association.role
            is TranscriptProcessingFigureAssociationRole.CAPTION
        )
        expected_caption: str | None = captions[0] if captions else None
        if len(captions) > 1 or self.caption != expected_caption:
            raise ValueError(
                "figure caption must match its caption association"
            )
        return self


class TranscriptProcessingPageEnrichmentResponse(pydantic.BaseModel):
    """Attach page proposals only when the owner completed enrichment."""

    model_config: ClassVar[pydantic.ConfigDict] = pydantic.ConfigDict(
        frozen=True, extra="forbid"
    )

    availability: TranscriptProcessingEnrichmentAvailability
    equation_counts: TranscriptProcessingEquationCounts | None
    equations: tuple[TranscriptProcessingEquationResponse, ...] = (
        pydantic.Field(max_length=_MAX_ENRICHMENT_ITEMS)
    )
    figure_count: int | None = pydantic.Field(
        default=None,
        ge=0,
        le=_MAX_ENRICHMENT_ITEMS,
    )
    figures: tuple[TranscriptProcessingFigureResponse, ...] = pydantic.Field(
        max_length=_MAX_ENRICHMENT_ITEMS
    )

    @pydantic.model_validator(mode="after")
    def has_consistent_availability(
        self,
    ) -> TranscriptProcessingPageEnrichmentResponse:
        """Keep incomplete enrichment empty rather than implying zero items.

        Returns
        -------
        TranscriptProcessingPageEnrichmentResponse
            The validated response, unchanged.

        Raises
        ------
        ValueError
            The supplied projection violates this constraint.
        """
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


class TranscriptProcessingTranscriptPageResponse(pydantic.BaseModel):
    """Expose baseline text separately from proposed figures and equations."""

    model_config: ClassVar[pydantic.ConfigDict] = pydantic.ConfigDict(
        frozen=True, extra="forbid"
    )

    physical_page: int = pydantic.Field(ge=1, le=_MAX_TRANSCRIPT_PAGES)
    printed_page_label: str | None = pydantic.Field(
        min_length=1,
        max_length=100,
    )
    chosen_source: TranscriptProcessingChosenSource
    text: str = pydantic.Field(max_length=_MAX_TEXT_CHARACTERS)
    review_status: TranscriptProcessingReviewStatus
    pdf_page_href: str = pydantic.Field(
        min_length=1,
        max_length=1000,
        pattern=(
            r"^/transcript-processing/documents/[^/]+/source#page=[1-9][0-9]*$"
        ),
    )
    enrichment: TranscriptProcessingPageEnrichmentResponse

    @pydantic.model_validator(mode="after")
    def has_consistent_enrichment_links(
        self,
    ) -> TranscriptProcessingTranscriptPageResponse:
        """Check contiguous media identities against the physical page.

        Returns
        -------
        TranscriptProcessingTranscriptPageResponse
            The validated response, unchanged.

        Raises
        ------
        ValueError
            The supplied projection violates this constraint.
        """
        transcript_base: str = (
            self.pdf_page_href.split(sep="/source#page=", maxsplit=1)[0]
            + f"/transcript/pages/{self.physical_page}"
        )
        expected_equation_ids: list[str] = [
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
        expected_figure_ids: list[str] = [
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


class TranscriptProcessingTranscriptResponse(pydantic.BaseModel):
    """Return ordered physical pages from one completed transcript."""

    model_config: ClassVar[pydantic.ConfigDict] = pydantic.ConfigDict(
        frozen=True, extra="forbid"
    )

    document_id: RunScopedDocumentId
    operator_label: str = pydantic.Field(min_length=1, max_length=500)
    status: TranscriptProcessingDocumentStatus
    total_pages: int = pydantic.Field(ge=1, le=_MAX_TRANSCRIPT_PAGES)
    matching_pages: int = pydantic.Field(ge=0, le=_MAX_TRANSCRIPT_PAGES)
    offset: int = pydantic.Field(ge=0, le=_MAX_TRANSCRIPT_PAGES)
    limit: int = pydantic.Field(ge=1, le=_MAX_TRANSCRIPT_PAGE_LIMIT)
    pages: tuple[TranscriptProcessingTranscriptPageResponse, ...] = (
        pydantic.Field(max_length=_MAX_TRANSCRIPT_PAGE_LIMIT)
    )

    @pydantic.model_validator(mode="after")
    def has_consistent_page_window(
        self,
    ) -> TranscriptProcessingTranscriptResponse:
        """Keep the filtered window ordered and within the complete document.

        Returns
        -------
        TranscriptProcessingTranscriptResponse
            The validated response, unchanged.

        Raises
        ------
        ValueError
            The supplied projection violates this constraint.
        """
        if self.status is not TranscriptProcessingDocumentStatus.COMPLETE:
            raise ValueError("available transcript must be complete")
        if self.matching_pages > self.total_pages:
            raise ValueError("matching pages cannot exceed total pages")
        if len(self.pages) > self.limit:
            raise ValueError("transcript page window cannot exceed its limit")
        physical_pages: list[int] = [page.physical_page for page in self.pages]
        if physical_pages != sorted(set(physical_pages)):
            raise ValueError("transcript pages must be unique and ordered")
        pdf_base: str = (
            f"/transcript-processing/documents/{self.document_id}/source"
        )
        if any(
            page.pdf_page_href != f"{pdf_base}#page={page.physical_page}"
            for page in self.pages
        ):
            raise ValueError("PDF page links must match transcript pages")
        return self


class TranscriptProcessingPageEvidenceResponse(pydantic.BaseModel):
    """Compare native and composed text for a selected deficient page."""

    model_config: ClassVar[pydantic.ConfigDict] = pydantic.ConfigDict(
        frozen=True, extra="forbid"
    )

    document_id: RunScopedDocumentId
    physical_page: int = pydantic.Field(ge=1, le=_MAX_PAGES)
    printed_page_label: str | None = pydantic.Field(
        default=None,
        min_length=1,
        max_length=100,
    )
    status: TranscriptProcessingDocumentStatus
    chosen_source: TranscriptProcessingChosenSource | None
    native_text: str = pydantic.Field(max_length=_MAX_TEXT_CHARACTERS)
    composed_text: str | None = pydantic.Field(
        default=None,
        max_length=_MAX_TEXT_CHARACTERS,
    )
