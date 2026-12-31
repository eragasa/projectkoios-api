"""Read one operator-selected queue and its bounded processing artifacts.

Run-local IDs are not catalog authority. Read-only database snapshots select
resources; no request supplies a filesystem path or triggers processing.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import math
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, cast
from urllib.parse import quote

from projectkoios.api.boundary_models import OpaqueId, SafeRelativePosixPath
from projectkoios.api.config import ReferencePageResolutionConfiguration
from projectkoios.api.transcript_processing_models import (
    ChosenSourceCounts,
    DeficientPageCounts,
    TranscriptProcessingCurrentResponse,
    TranscriptProcessingDocumentResponse,
    TranscriptProcessingDocumentStatus,
    TranscriptProcessingEnrichmentAvailability,
    TranscriptProcessingEquationCounts,
    TranscriptProcessingEquationDisplayMode,
    TranscriptProcessingEquationResponse,
    TranscriptProcessingEquationRole,
    TranscriptProcessingEquationStatus,
    TranscriptProcessingFailureResponse,
    TranscriptProcessingFigureAssociationResponse,
    TranscriptProcessingFigureAssociationRole,
    TranscriptProcessingFigureResponse,
    TranscriptProcessingFigureStatus,
    TranscriptProcessingPageEnrichmentResponse,
    TranscriptProcessingPageEvidenceResponse,
    TranscriptProcessingReviewStatus,
    TranscriptProcessingRunResponse,
    TranscriptProcessingRunStatus,
    TranscriptProcessingTranscriptPageResponse,
    TranscriptProcessingTranscriptResponse,
)
from pydantic import ValidationError

_MAX_DATABASE_BYTES = 1_000_000_000
_MAX_SOURCE_METADATA_BYTES = 100_000
_MAX_TRANSCRIPT_BYTES = 200_000_000
_MAX_COMPOSED_PAGE_BYTES = 5_000_000
_MAX_COMPOSED_TRANSCRIPT_BYTES = 100_000_000
_MAX_TRANSCRIPT_PAGES = 10_000
_MAX_TRANSCRIPT_TOTAL_TEXT_CHARACTERS = 20_000_000
_MAX_SOURCE_PDF_BYTES = 1_000_000_000
_MAX_MULTIMODAL_PROGRESS_BYTES = 100_000
_MAX_ENRICHED_TRANSCRIPT_BYTES = 128_000_000
_MAX_ENRICHMENT_CHUNK_BYTES = 20_000_000
_MAX_ENRICHMENT_IMAGE_BYTES = 20_000_000
_MAX_ENRICHMENT_ITEMS_PER_PAGE = 256
_RECENT_FAILURE_LIMIT = 20
_ALLOWED_PAGE_STATUSES = frozenset(
    {"pending", "running", "succeeded", "failed"}
)
_ALLOWED_CHOSEN_SOURCES = frozenset({"native", "ocr", "ollama"})
_SHA256_TEXT = re.compile(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])", re.I)
_MULTIMODAL_DOCUMENT_DIRECTORY = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$"
)
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


@dataclass(frozen=True, slots=True)
class _EnrichmentImageAsset:
    """Bind a private artifact location to its expected byte identity."""

    relative_path: Path
    expected_sha256: str


@dataclass(frozen=True, slots=True)
class _EnrichmentPageProjection:
    """Keep a display page separate from its two ordered media lists."""

    response: TranscriptProcessingPageEnrichmentResponse
    equation_assets: tuple[_EnrichmentImageAsset, ...]
    figure_assets: tuple[_EnrichmentImageAsset, ...]


@dataclass(frozen=True, slots=True)
class _EnrichmentProjection:
    """Align optional enrichment with the baseline physical page order."""

    pages: tuple[_EnrichmentPageProjection, ...]


class TranscriptProcessingUnavailable(RuntimeError):
    """The configured live status owner cannot currently be read."""


class TranscriptProcessingMalformed(ValueError):
    """The live status owner supplied an inconsistent projection."""


class TranscriptProcessingNotFound(LookupError):
    """No bounded run, document, or page has the requested identity."""


class TranscriptProcessingRepository:
    """Read one explicitly configured page-resolution status projection."""

    def __init__(
        self,
        configuration: ReferencePageResolutionConfiguration,
    ) -> None:
        """Bind explicit roots without opening anything before a read.

        Parameters
        ----------
        configuration
            Page-resolution owner locations for this CONTROL runtime.
        """
        self._configuration: ReferencePageResolutionConfiguration = (
            configuration
        )

    def active_run(self) -> TranscriptProcessingRunResponse:
        """Project counts and recent failures from one read transaction."""
        try:
            with self._connection() as connection:
                rows = connection.execute(
                    """
                    SELECT q.priority, q.source_relative_path,
                           COUNT(p.page_index) AS total,
                           SUM(p.status = 'succeeded') AS complete,
                           SUM(p.status = 'running') AS running,
                           SUM(p.status = 'failed') AS failed,
                           SUM(p.status = 'pending') AS pending,
                           SUM(
                               p.status = 'succeeded'
                               AND p.chosen_source = 'native'
                           ) AS native,
                           SUM(
                               p.status = 'succeeded'
                               AND p.chosen_source = 'ocr'
                           ) AS ocr,
                           SUM(
                               p.status = 'succeeded'
                               AND p.chosen_source = 'ollama'
                           ) AS ollama,
                           MIN(p.updated_unix_seconds) AS first_updated,
                           MAX(p.updated_unix_seconds) AS last_updated
                    FROM run_queue AS q
                    JOIN documents AS d
                      ON d.source_sha256 = q.source_sha256
                    JOIN pages AS p
                      ON p.source_sha256 = q.source_sha256
                    GROUP BY q.priority, q.source_relative_path
                    ORDER BY q.priority
                    """
                ).fetchall()
                if not rows:
                    raise TranscriptProcessingNotFound
                self._validate_page_states(connection)
                current_rows = connection.execute(
                    """
                    SELECT q.priority, p.page_index,
                           (
                               SELECT COUNT(*)
                               FROM pages AS earlier
                               WHERE earlier.source_sha256 = p.source_sha256
                                 AND earlier.page_index <= p.page_index
                           ) AS deficient_page_position
                    FROM run_queue AS q
                    JOIN pages AS p
                      ON p.source_sha256 = q.source_sha256
                    WHERE p.status = 'running'
                    ORDER BY q.priority, p.page_index
                    LIMIT 2
                    """
                ).fetchall()
                failure_rows = connection.execute(
                    """
                    SELECT q.priority, p.page_index, p.error_code,
                           p.updated_unix_seconds
                    FROM run_queue AS q
                    JOIN pages AS p
                      ON p.source_sha256 = q.source_sha256
                    WHERE p.status = 'failed'
                    ORDER BY p.updated_unix_seconds DESC,
                             q.priority, p.page_index
                    LIMIT ?
                    """,
                    (_RECENT_FAILURE_LIMIT,),
                ).fetchall()
        except TranscriptProcessingNotFound:
            raise
        except OSError as error:
            raise TranscriptProcessingUnavailable from error
        except (sqlite3.DatabaseError, TypeError, ValueError) as error:
            raise TranscriptProcessingMalformed from error

        try:
            return self._run_response(rows, current_rows, failure_rows)
        except (KeyError, TypeError, ValueError, ValidationError) as error:
            raise TranscriptProcessingMalformed from error

    def source_path(self, document_id: str) -> Path:
        """Resolve the selected PDF against queue and corpus metadata."""
        row: sqlite3.Row = self._document_row(document_id)
        source_sha256 = str(row["source_sha256"])
        corpus_root, _ = self._roots()
        metadata_path = self._regular_file(
            corpus_root,
            Path(source_sha256) / "source.json",
            maximum_bytes=_MAX_SOURCE_METADATA_BYTES,
        )
        metadata: dict[str, Any] = self._json_object(metadata_path)
        if (
            metadata.get("source_sha256") != source_sha256
            or metadata.get("source_byte_size") != row["source_byte_size"]
            or metadata.get("source_relative_path")
            != row["source_relative_path"]
        ):
            raise TranscriptProcessingMalformed
        source = self._regular_file(
            corpus_root,
            Path(source_sha256) / "document.pdf",
            maximum_bytes=_MAX_SOURCE_PDF_BYTES,
        )
        try:
            if source.stat().st_size != row["source_byte_size"]:
                raise TranscriptProcessingMalformed
            with source.open("rb") as stream:
                if stream.read(5) != b"%PDF-":
                    raise TranscriptProcessingMalformed
        except OSError as error:
            raise TranscriptProcessingUnavailable from error
        return source

    def page_evidence(
        self,
        document_id: str,
        physical_page: int,
    ) -> TranscriptProcessingPageEvidenceResponse:
        """Read native and resolved text only for a queued deficient page."""
        page_index: int = physical_page - 1
        if page_index < 0:
            raise TranscriptProcessingNotFound
        queue_position = _queue_position(document_id)
        try:
            with self._connection() as connection:
                row = connection.execute(
                    """
                    SELECT p.source_sha256, p.page_id, p.printed_page_label,
                           p.native_text_sha256, p.native_text_utf8_bytes,
                           p.status, p.chosen_source,
                           p.composed_text_sha256,
                           p.output_relative_path, p.error_code
                    FROM run_queue AS q
                    JOIN pages AS p
                      ON p.source_sha256 = q.source_sha256
                    WHERE q.priority = ? AND p.page_index = ?
                    """,
                    (queue_position, page_index),
                ).fetchone()
        except OSError as error:
            raise TranscriptProcessingUnavailable from error
        except sqlite3.DatabaseError as error:
            raise TranscriptProcessingMalformed from error
        if row is None:
            raise TranscriptProcessingNotFound
        try:
            self._validate_one_page_state(row)
            source_sha256 = str(row["source_sha256"])
            native = self._native_page(source_sha256, physical_page, row)
            composed_text = self._composed_text(
                source_sha256,
                physical_page,
                row,
            )
            return TranscriptProcessingPageEvidenceResponse(
                document_id=document_id,
                physical_page=physical_page,
                printed_page_label=native.get("printed_page_label"),
                status=_page_status(str(row["status"])),
                chosen_source=row["chosen_source"],
                native_text=native["text"],
                composed_text=composed_text,
            )
        except TranscriptProcessingUnavailable:
            raise
        except TranscriptProcessingNotFound:
            raise
        except (KeyError, TypeError, ValueError, ValidationError) as error:
            raise TranscriptProcessingMalformed from error

    def transcript(
        self,
        document_id: str,
        *,
        offset: int,
        limit: int,
        query: str | None,
        chosen_source: str | None,
    ) -> TranscriptProcessingTranscriptResponse:
        """Filter a completed document before slicing the requested window."""
        if (
            not 0 <= offset <= _MAX_TRANSCRIPT_PAGES
            or not 1 <= limit <= 50
            or (query is not None and not 1 <= len(query) <= 200)
            or (
                chosen_source is not None
                and chosen_source not in _ALLOWED_CHOSEN_SOURCES
            )
        ):
            raise TranscriptProcessingNotFound
        row, payload = self._transcript_payload(document_id)
        pages = cast(list[dict[str, Any]], payload["pages"])
        enrichment = self._enrichment_projection(
            document_id,
            row,
            payload,
        )
        query_folded = query.casefold() if query is not None else None
        matching = [
            page
            for page in pages
            if (
                query_folded is None
                or query_folded in cast(str, page["text"]).casefold()
            )
            and (
                chosen_source is None or page["chosen_source"] == chosen_source
            )
        ]
        window = matching[offset : offset + limit]
        return TranscriptProcessingTranscriptResponse(
            document_id=document_id,
            operator_label=PurePosixPath(str(row["source_relative_path"])).name,
            status=TranscriptProcessingDocumentStatus.COMPLETE,
            total_pages=len(pages),
            matching_pages=len(matching),
            offset=offset,
            limit=limit,
            pages=tuple(
                self._transcript_page_response(
                    document_id,
                    page,
                    enrichment.pages[int(page["page_index"])].response,
                )
                for page in window
            ),
        )

    def transcript_page(
        self,
        document_id: str,
        physical_page: int,
    ) -> TranscriptProcessingTranscriptPageResponse:
        """Select one physical page, independent of printed page labels."""
        if physical_page < 1:
            raise TranscriptProcessingNotFound
        row, payload = self._transcript_payload(document_id)
        pages = cast(list[dict[str, Any]], payload["pages"])
        if physical_page > len(pages):
            raise TranscriptProcessingNotFound
        enrichment = self._enrichment_projection(
            document_id,
            row,
            payload,
        )
        return self._transcript_page_response(
            document_id,
            pages[physical_page - 1],
            enrichment.pages[physical_page - 1].response,
        )

    def enrichment_image(
        self,
        document_id: str,
        physical_page: int,
        *,
        kind: str,
        asset_id: str,
    ) -> bytes:
        """Serve a page-scoped image after checking the current owner digest."""
        if physical_page < 1 or kind not in {"equations", "figures"}:
            raise TranscriptProcessingNotFound
        row, payload = self._transcript_payload(document_id)
        pages = cast(list[dict[str, Any]], payload["pages"])
        if physical_page > len(pages):
            raise TranscriptProcessingNotFound
        projection = self._enrichment_projection(document_id, row, payload)
        page = projection.pages[physical_page - 1]
        prefix = "equation-" if kind == "equations" else "figure-"
        if not asset_id.startswith(prefix):
            raise TranscriptProcessingNotFound
        try:
            position = int(asset_id.removeprefix(prefix))
        except ValueError as error:
            raise TranscriptProcessingNotFound from error
        if asset_id != f"{prefix}{position:03d}" or position < 1:
            raise TranscriptProcessingNotFound
        assets = (
            page.equation_assets if kind == "equations" else page.figure_assets
        )
        if position > len(assets):
            raise TranscriptProcessingNotFound
        document_root = self._multimodal_document_root(row)
        if document_root is None:
            raise TranscriptProcessingNotFound
        asset = assets[position - 1]
        path = self._regular_file(
            document_root,
            asset.relative_path,
            maximum_bytes=_MAX_ENRICHMENT_IMAGE_BYTES,
        )
        try:
            content = path.read_bytes()
        except OSError as error:
            raise TranscriptProcessingUnavailable from error
        if (
            not 0 < len(content) <= _MAX_ENRICHMENT_IMAGE_BYTES
            or not content.startswith(_PNG_SIGNATURE)
            or hashlib.sha256(content).hexdigest() != asset.expected_sha256
        ):
            raise TranscriptProcessingMalformed
        return content

    def _run_response(
        self,
        rows: list[sqlite3.Row],
        current_rows: list[sqlite3.Row],
        failure_rows: list[sqlite3.Row],
    ) -> TranscriptProcessingRunResponse:
        if len(rows) > 10_000 or len(current_rows) > 1:
            raise TranscriptProcessingMalformed
        positions = [int(row["priority"]) for row in rows]
        if positions != list(range(1, len(rows) + 1)):
            raise TranscriptProcessingMalformed

        documents: list[TranscriptProcessingDocumentResponse] = []
        first_updated = min(int(row["first_updated"]) for row in rows)
        last_updated = max(int(row["last_updated"]) for row in rows)
        total_complete = 0
        total_pending = 0
        total_running = 0
        total_failed = 0
        for row in rows:
            complete = int(row["complete"])
            running = int(row["running"])
            failed = int(row["failed"])
            pending = int(row["pending"])
            total = int(row["total"])
            total_complete += complete
            total_running += running
            total_failed += failed
            total_pending += pending
            source_name = str(row["source_relative_path"])
            queue_position = int(row["priority"])
            document_id = _document_id(queue_position)
            document_status = _document_status(
                complete=complete,
                running=running,
                failed=failed,
                pending=pending,
            )
            documents.append(
                TranscriptProcessingDocumentResponse(
                    document_id=document_id,
                    operator_label=PurePosixPath(source_name).name,
                    source_name=SafeRelativePosixPath(source_name),
                    source_href=(
                        "/transcript-processing/documents/"
                        f"{quote(document_id, safe='')}/source"
                    ),
                    transcript_href=(
                        "/transcript-processing/documents/"
                        f"{quote(document_id, safe='')}/transcript"
                        if document_status
                        is TranscriptProcessingDocumentStatus.COMPLETE
                        else None
                    ),
                    queue_position=queue_position,
                    status=document_status,
                    deficient_pages=DeficientPageCounts(
                        total=total,
                        complete=complete,
                        running=running,
                        failed=failed,
                        pending=pending,
                    ),
                    chosen_sources=ChosenSourceCounts(
                        native=int(row["native"]),
                        ocr=int(row["ocr"]),
                        ollama=int(row["ollama"]),
                    ),
                )
            )

        has_live_lock = self._run_lock_is_held()
        if total_pending or total_running:
            run_status = (
                TranscriptProcessingRunStatus.RUNNING
                if has_live_lock
                else TranscriptProcessingRunStatus.FAILED
            )
        elif total_failed:
            run_status = TranscriptProcessingRunStatus.FAILED
        else:
            run_status = TranscriptProcessingRunStatus.COMPLETE

        now = int(datetime.now(UTC).timestamp())
        elapsed_end = (
            max(now, last_updated)
            if run_status is TranscriptProcessingRunStatus.RUNNING
            else last_updated
        )
        elapsed = max(0, elapsed_end - first_updated)
        remaining = total_pending + total_running
        estimated_remaining: int | None = None
        if (
            run_status is TranscriptProcessingRunStatus.RUNNING
            and total_complete > 0
        ):
            estimated_remaining = math.ceil(
                (elapsed / total_complete) * remaining
            )

        current = None
        if current_rows:
            row = current_rows[0]
            current = TranscriptProcessingCurrentResponse(
                document_id=_document_id(int(row["priority"])),
                physical_page=int(row["page_index"]) + 1,
                deficient_page_position=int(row["deficient_page_position"]),
            )
        failures = tuple(self._failure(row) for row in failure_rows)
        return TranscriptProcessingRunResponse(
            run_id=_run_id(first_updated),
            status=run_status,
            started_at_utc=_utc_timestamp(first_updated),
            updated_at_utc=_utc_timestamp(last_updated),
            elapsed_seconds=elapsed,
            estimated_remaining_seconds=estimated_remaining,
            current=current,
            selected_documents=tuple(documents),
            recent_failures=failures,
        )

    def _failure(self, row: sqlite3.Row) -> TranscriptProcessingFailureResponse:
        owner_error_code = row["error_code"]
        if not isinstance(owner_error_code, str) or not owner_error_code:
            raise TranscriptProcessingMalformed
        error_code = (
            "page-resolution-failed"
            if _SHA256_TEXT.search(owner_error_code) is not None
            else owner_error_code
        )
        queue_position = int(row["priority"])
        physical_page = int(row["page_index"]) + 1
        return TranscriptProcessingFailureResponse(
            failure_id=OpaqueId(
                f"failure-{queue_position:02d}-{physical_page:06d}"
            ),
            document_id=_document_id(queue_position),
            physical_page=physical_page,
            code=error_code,
            display_message=f"Page resolution failed ({error_code}).",
            occurred_at_utc=_utc_timestamp(int(row["updated_unix_seconds"])),
        )

    def _document_row(self, document_id: str) -> sqlite3.Row:
        queue_position = _queue_position(document_id)
        try:
            with self._connection() as connection:
                row = connection.execute(
                    """
                    SELECT q.source_sha256, d.source_byte_size,
                           q.source_relative_path,
                           SUM(p.status != 'succeeded') AS incomplete_pages
                    FROM run_queue AS q
                    JOIN documents AS d
                      ON d.source_sha256 = q.source_sha256
                    JOIN pages AS p
                      ON p.source_sha256 = q.source_sha256
                    WHERE q.priority = ?
                    GROUP BY q.source_sha256, d.source_byte_size,
                             q.source_relative_path
                    """,
                    (queue_position,),
                ).fetchone()
        except OSError as error:
            raise TranscriptProcessingUnavailable from error
        except sqlite3.DatabaseError as error:
            raise TranscriptProcessingMalformed from error
        if row is None:
            raise TranscriptProcessingNotFound
        return cast(sqlite3.Row, row)

    def _transcript_payload(
        self,
        document_id: str,
    ) -> tuple[sqlite3.Row, dict[str, Any]]:
        row = self._document_row(document_id)
        if int(row["incomplete_pages"]) != 0:
            raise TranscriptProcessingNotFound
        source_sha256 = str(row["source_sha256"])
        _, resolution_root = self._roots()
        transcript_path = self._regular_file(
            resolution_root,
            Path(
                "objects",
                source_sha256[:2],
                source_sha256,
                "composed-transcript.json",
            ),
            maximum_bytes=_MAX_COMPOSED_TRANSCRIPT_BYTES,
        )
        payload: dict[str, Any] = self._json_object(transcript_path)
        if (
            type(payload.get("schema_version")) is not int
            or payload.get("schema_version") != 1
            or payload.get("complete") is not True
            or payload.get("source_sha256") != source_sha256
            or payload.get("review_status") != "automated_unreviewed"
            or type(payload.get("page_count")) is not int
            or type(payload.get("pages")) is not list
            or payload["page_count"] != len(payload["pages"])
            or not 1 <= payload["page_count"] <= _MAX_TRANSCRIPT_PAGES
        ):
            raise TranscriptProcessingMalformed
        total_text_characters = 0
        for page_index, page in enumerate(payload["pages"]):
            if type(page) is not dict:
                raise TranscriptProcessingMalformed
            text = page.get("text")
            label = page.get("printed_page_label")
            if (
                type(page.get("page_index")) is not int
                or page.get("page_index") != page_index
                or "printed_page_label" not in page
                or type(page.get("chosen_source")) is not str
                or page.get("chosen_source") not in _ALLOWED_CHOSEN_SOURCES
                or not isinstance(text, str)
                or len(text) > 2_000_000
                or page.get("text_utf8_byte_length") != len(text.encode())
                or page.get("text_sha256")
                != hashlib.sha256(text.encode()).hexdigest()
                or (
                    label is not None
                    and (
                        not isinstance(label, str) or not 1 <= len(label) <= 100
                    )
                )
            ):
                raise TranscriptProcessingMalformed
            total_text_characters += len(text)
        if total_text_characters > _MAX_TRANSCRIPT_TOTAL_TEXT_CHARACTERS:
            raise TranscriptProcessingMalformed
        return row, payload

    def _transcript_page_response(
        self,
        document_id: str,
        page: dict[str, Any],
        enrichment: TranscriptProcessingPageEnrichmentResponse,
    ) -> TranscriptProcessingTranscriptPageResponse:
        physical_page = int(page["page_index"]) + 1
        return TranscriptProcessingTranscriptPageResponse(
            physical_page=physical_page,
            printed_page_label=page["printed_page_label"],
            chosen_source=page["chosen_source"],
            text=page["text"],
            review_status=(
                TranscriptProcessingReviewStatus.AUTOMATED_UNREVIEWED
            ),
            pdf_page_href=(
                "/transcript-processing/documents/"
                f"{quote(document_id, safe='')}/source#page={physical_page}"
            ),
            enrichment=enrichment,
        )

    def _enrichment_projection(
        self,
        document_id: str,
        row: sqlite3.Row,
        transcript: dict[str, Any],
    ) -> _EnrichmentProjection:
        page_count = int(transcript["page_count"])
        document_root = self._multimodal_document_root(row)
        if document_root is None:
            return self._empty_enrichment_projection(
                TranscriptProcessingEnrichmentAvailability.UNAVAILABLE,
                page_count,
            )
        progress_path = self._optional_regular_file(
            document_root,
            Path("progress.json"),
            maximum_bytes=_MAX_MULTIMODAL_PROGRESS_BYTES,
        )
        if progress_path is None:
            return self._empty_enrichment_projection(
                TranscriptProcessingEnrichmentAvailability.UNAVAILABLE,
                page_count,
            )
        progress = self._json_object(progress_path)
        pages_detected = progress.get("pages_detected")
        if (
            progress.get("pages_total") != page_count
            or type(pages_detected) is not int
            or not 0 <= pages_detected <= page_count
            or not isinstance(progress.get("phase"), str)
        ):
            raise TranscriptProcessingMalformed
        if progress["phase"] != "complete":
            return self._empty_enrichment_projection(
                TranscriptProcessingEnrichmentAvailability.PROCESSING,
                page_count,
            )
        if pages_detected != page_count:
            raise TranscriptProcessingMalformed
        artifacts = progress.get("artifacts")
        if (
            type(artifacts) is not dict
            or artifacts.get("transcript") != "enriched-transcript.json"
        ):
            raise TranscriptProcessingMalformed
        artifact_path = self._regular_file(
            document_root,
            Path("enriched-transcript.json"),
            maximum_bytes=_MAX_ENRICHED_TRANSCRIPT_BYTES,
        )
        # Run positions are reusable. The enriched file's mtime alone cannot
        # establish that the baseline and chunk metadata still match it.
        try:
            return self._build_enrichment_projection(
                document_id=document_id,
                document_root=document_root,
                artifact_path=artifact_path,
                transcript=transcript,
            )
        except TranscriptProcessingMalformed, TranscriptProcessingUnavailable:
            raise
        except (KeyError, TypeError, ValueError) as error:
            raise TranscriptProcessingMalformed from error

    def _build_enrichment_projection(
        self,
        document_id: str,
        document_root: Path,
        artifact_path: Path,
        transcript: dict[str, Any],
    ) -> _EnrichmentProjection:
        artifact = self._json_object(artifact_path)
        baseline_pages = cast(list[dict[str, Any]], transcript["pages"])
        pages = artifact.get("pages")
        if (
            type(artifact.get("schema_version")) is not int
            or artifact.get("schema_version") != 1
            or artifact.get("status") != "automated_unreviewed"
            or artifact.get("composition_policy")
            != (
                "page_ordered_baseline_text_plus_owner_structured_items_"
                "primary_equations_and_deterministic_figure_artifacts"
            )
            or artifact.get("page_count") != len(baseline_pages)
            or type(pages) is not list
            or len(pages) != len(baseline_pages)
        ):
            raise TranscriptProcessingMalformed
        (
            page_equation_counts,
            primary_assemblies,
            recognition_statuses,
            aggregate_equation_counts,
        ) = self._equation_metadata(document_root, len(baseline_pages))
        if artifact.get("equation_counts") != aggregate_equation_counts:
            raise TranscriptProcessingMalformed

        projected_pages: list[_EnrichmentPageProjection] = []
        aggregate_figure_count = 0
        aggregate_associated_figures = 0
        aggregate_captioned_figures = 0
        for page_offset, (page, baseline) in enumerate(
            zip(pages, baseline_pages, strict=True)
        ):
            if type(page) is not dict:
                raise TranscriptProcessingMalformed
            physical_page = page_offset + 1
            if (
                page.get("page_number") != physical_page
                or page.get("composed_text") != baseline["text"]
                or page.get("composed_text_source") != baseline["chosen_source"]
                or page.get("printed_page_label")
                != baseline["printed_page_label"]
            ):
                raise TranscriptProcessingMalformed
            order_by_owner = self._structured_item_order(page, page_offset)
            equations, equation_assets = self._project_equations(
                document_id,
                physical_page,
                page.get("equations"),
                order_by_owner,
                primary_assemblies[page_offset],
                recognition_statuses,
            )
            figures, figure_assets = self._project_figures(
                document_id,
                physical_page,
                page.get("figures"),
                order_by_owner,
            )
            aggregate_figure_count += len(figures)
            aggregate_associated_figures += sum(
                bool(figure.associations) for figure in figures
            )
            aggregate_captioned_figures += sum(
                figure.caption is not None for figure in figures
            )
            counts = page_equation_counts[page_offset]
            projected_pages.append(
                _EnrichmentPageProjection(
                    response=TranscriptProcessingPageEnrichmentResponse(
                        availability=(
                            TranscriptProcessingEnrichmentAvailability.AVAILABLE
                        ),
                        equation_counts=TranscriptProcessingEquationCounts(
                            **counts
                        ),
                        equations=equations,
                        figure_count=len(figures),
                        figures=figures,
                    ),
                    equation_assets=equation_assets,
                    figure_assets=figure_assets,
                )
            )
        figure_counts = artifact.get("figure_counts")
        if type(figure_counts) is not dict or figure_counts != {
            "detected": aggregate_figure_count,
            "with_associations": aggregate_associated_figures,
            "with_captions": aggregate_captioned_figures,
            "without_captions": (
                aggregate_figure_count - aggregate_captioned_figures
            ),
        }:
            raise TranscriptProcessingMalformed
        return _EnrichmentProjection(pages=tuple(projected_pages))

    def _equation_metadata(
        self,
        document_root: Path,
        page_count: int,
    ) -> tuple[
        list[dict[str, int]],
        list[set[str]],
        dict[str, str],
        dict[str, int],
    ]:
        counts = [
            {
                "primary": 0,
                "auxiliary": 0,
                "rejected": 0,
                "failed": 0,
                "not_requested": 0,
            }
            for _ in range(page_count)
        ]
        primary_assemblies = [set[str]() for _ in range(page_count)]
        recognition_statuses: dict[str, str] = {}
        for chunk_number in range(1, math.ceil(page_count / 10) + 1):
            chunk = Path("chunks", f"chunk-{chunk_number:03d}")
            index_path = self._optional_regular_file(
                document_root,
                chunk / "equation-enrichment" / "index.json",
                maximum_bytes=_MAX_ENRICHMENT_CHUNK_BYTES,
            )
            if index_path is None:
                detection_path = self._regular_file(
                    document_root,
                    chunk / "equation-detection.json",
                    maximum_bytes=_MAX_ENRICHMENT_CHUNK_BYTES,
                )
                detection = self._json_object(detection_path)
                if detection.get("candidates") != []:
                    raise TranscriptProcessingMalformed
                continue
            recognition_path = self._regular_file(
                document_root,
                chunk / "equation-enrichment" / "recognition.json",
                maximum_bytes=_MAX_ENRICHMENT_CHUNK_BYTES,
            )
            index = self._json_object(index_path)
            recognition = self._json_object(recognition_path)
            records = index.get("records")
            proposals = recognition.get("proposals")
            if (
                type(records) is not list
                or type(proposals) is not list
                or len(records) > _MAX_ENRICHMENT_ITEMS_PER_PAGE * 10
                or len(proposals) != len(records)
            ):
                raise TranscriptProcessingMalformed
            chunk_statuses: dict[str, str] = {}
            for proposal in proposals:
                if type(proposal) is not dict:
                    raise TranscriptProcessingMalformed
                assembly_id = proposal.get("assembly_id")
                recognition_status = proposal.get("status")
                if (
                    not isinstance(assembly_id, str)
                    or not 1 <= len(assembly_id) <= 500
                    or recognition_status
                    not in {"proposed", "failed", "not_requested"}
                    or assembly_id in chunk_statuses
                ):
                    raise TranscriptProcessingMalformed
                chunk_statuses[assembly_id] = recognition_status
            for record in records:
                if type(record) is not dict:
                    raise TranscriptProcessingMalformed
                assembly_id = record.get("assembly_id")
                tier = record.get("tier")
                local_page = record.get("page_index")
                if (
                    not isinstance(assembly_id, str)
                    or assembly_id not in chunk_statuses
                    or tier not in {"primary", "auxiliary", "rejected"}
                    or type(local_page) is not int
                    or not 0 <= local_page < 10
                ):
                    raise TranscriptProcessingMalformed
                page_offset = (chunk_number - 1) * 10 + local_page
                if page_offset >= page_count:
                    raise TranscriptProcessingMalformed
                counts[page_offset][tier] += 1
                recognition_status = chunk_statuses[assembly_id]
                if recognition_status in {"failed", "not_requested"}:
                    counts[page_offset][recognition_status] += 1
                if tier == "primary":
                    if recognition_status != "proposed":
                        raise TranscriptProcessingMalformed
                    primary_assemblies[page_offset].add(assembly_id)
                if assembly_id in recognition_statuses:
                    raise TranscriptProcessingMalformed
                recognition_statuses[assembly_id] = recognition_status
            if set(chunk_statuses) != {
                cast(str, record["assembly_id"]) for record in records
            }:
                raise TranscriptProcessingMalformed
        aggregate = {
            key: sum(page[key] for page in counts)
            for key in (
                "primary",
                "auxiliary",
                "rejected",
                "failed",
                "not_requested",
            )
        }
        return counts, primary_assemblies, recognition_statuses, aggregate

    def _structured_item_order(
        self,
        page: dict[str, Any],
        page_offset: int,
    ) -> dict[str, int]:
        items = page.get("structured_items")
        if type(items) is not list or len(items) > 100_000:
            raise TranscriptProcessingMalformed
        order_by_owner: dict[str, int] = {}
        for item in items:
            if type(item) is not dict:
                raise TranscriptProcessingMalformed
            owner_id = item.get("source_object_id")
            order_index = item.get("order_index")
            if (
                not isinstance(owner_id, str)
                or not 1 <= len(owner_id) <= 500
                or type(order_index) is not int
                or not 0 <= order_index <= 1_000_000
                or owner_id in order_by_owner
                or item.get("page_index") != page_offset % 10
            ):
                raise TranscriptProcessingMalformed
            order_by_owner[owner_id] = order_index
        return order_by_owner

    def _project_equations(
        self,
        document_id: str,
        physical_page: int,
        raw_equations: object,
        order_by_owner: dict[str, int],
        expected_assemblies: set[str],
        recognition_statuses: dict[str, str],
    ) -> tuple[
        tuple[TranscriptProcessingEquationResponse, ...],
        tuple[_EnrichmentImageAsset, ...],
    ]:
        if (
            type(raw_equations) is not list
            or len(raw_equations) > _MAX_ENRICHMENT_ITEMS_PER_PAGE
        ):
            raise TranscriptProcessingMalformed
        chunk_number = (physical_page - 1) // 10 + 1
        local_page = (physical_page - 1) % 10
        projected: list[tuple[int, str, str, Path, str]] = []
        seen_assemblies: set[str] = set()
        for raw in raw_equations:
            if type(raw) is not dict:
                raise TranscriptProcessingMalformed
            record = raw.get("owner_index_record")
            relative_raw = raw.get("evidence_path")
            if type(record) is not dict or not isinstance(relative_raw, str):
                raise TranscriptProcessingMalformed
            assembly_id = record.get("assembly_id")
            candidate_ids = record.get("candidate_ids")
            latex = record.get("latex_proposal")
            expected_hash = record.get("rendered_region_sha256")
            if (
                not isinstance(assembly_id, str)
                or assembly_id not in expected_assemblies
                or assembly_id in seen_assemblies
                or recognition_statuses.get(assembly_id) != "proposed"
                or record.get("tier") != "primary"
                or record.get("page_index") != local_page
                or type(candidate_ids) is not list
                or not candidate_ids
                or not all(isinstance(item, str) for item in candidate_ids)
                or not isinstance(latex, str)
                or not 1 <= len(latex) <= 2_048
                or not isinstance(expected_hash, str)
                or re.fullmatch(r"[0-9a-f]{64}", expected_hash) is None
            ):
                raise TranscriptProcessingMalformed
            orders = [
                order_by_owner[candidate_id]
                for candidate_id in candidate_ids
                if candidate_id in order_by_owner
            ]
            relative = Path(relative_raw)
            if (
                not orders
                or relative.is_absolute()
                or relative.as_posix()
                != (
                    f"chunks/chunk-{chunk_number:03d}/equation-enrichment/"
                    + relative.name
                )
                or re.fullmatch(r"assembly-[0-9]{3}\.png", relative.name)
                is None
            ):
                raise TranscriptProcessingMalformed
            seen_assemblies.add(assembly_id)
            projected.append(
                (min(orders), assembly_id, latex, relative, expected_hash)
            )
        if seen_assemblies != expected_assemblies:
            raise TranscriptProcessingMalformed
        projected.sort(key=lambda item: (item[0], item[1]))
        equations: list[TranscriptProcessingEquationResponse] = []
        assets: list[_EnrichmentImageAsset] = []
        base = (
            f"/transcript-processing/documents/{quote(document_id, safe='')}"
            f"/transcript/pages/{physical_page}/equations"
        )
        for position, (
            order_index,
            _,
            latex,
            relative,
            expected_hash,
        ) in enumerate(projected, 1):
            equation_id = f"equation-{position:03d}"
            equations.append(
                TranscriptProcessingEquationResponse(
                    equation_id=equation_id,
                    role=TranscriptProcessingEquationRole.PRIMARY,
                    status=TranscriptProcessingEquationStatus.PROPOSED,
                    latex=latex,
                    display_mode=(
                        TranscriptProcessingEquationDisplayMode.DISPLAY
                    ),
                    order_index=order_index,
                    image_href=f"{base}/{equation_id}/image",
                )
            )
            assets.append(
                _EnrichmentImageAsset(
                    relative_path=relative,
                    expected_sha256=expected_hash,
                )
            )
        return tuple(equations), tuple(assets)

    def _project_figures(
        self,
        document_id: str,
        physical_page: int,
        raw_figures: object,
        order_by_owner: dict[str, int],
    ) -> tuple[
        tuple[TranscriptProcessingFigureResponse, ...],
        tuple[_EnrichmentImageAsset, ...],
    ]:
        if (
            type(raw_figures) is not list
            or len(raw_figures) > _MAX_ENRICHMENT_ITEMS_PER_PAGE
        ):
            raise TranscriptProcessingMalformed
        chunk_number = (physical_page - 1) // 10 + 1
        local_page = (physical_page - 1) % 10
        projected: list[
            tuple[
                int,
                str,
                str,
                str | None,
                str | None,
                tuple[TranscriptProcessingFigureAssociationResponse, ...],
                Path,
                str,
            ]
        ] = []
        seen_candidates: set[str] = set()
        for raw in raw_figures:
            if type(raw) is not dict:
                raise TranscriptProcessingMalformed
            candidate = raw.get("owner_candidate")
            rendered = raw.get("owner_rendered_region")
            relative_raw = raw.get("png_path")
            associations_raw = raw.get("associations")
            if (
                type(candidate) is not dict
                or type(rendered) is not dict
                or not isinstance(relative_raw, str)
                or type(associations_raw) is not list
                or len(associations_raw) > _MAX_ENRICHMENT_ITEMS_PER_PAGE
            ):
                raise TranscriptProcessingMalformed
            candidate_id = candidate.get("candidate_id")
            status = candidate.get("evidence_status")
            expected_hash = rendered.get("content_sha256")
            label = candidate.get("source_label")
            if (
                not isinstance(candidate_id, str)
                or candidate_id in seen_candidates
                or candidate_id not in order_by_owner
                or candidate.get("page_index") != local_page
                or status not in {"proposed", "ambiguous"}
                or rendered.get("media_type") != "image/png"
                or not isinstance(expected_hash, str)
                or re.fullmatch(r"[0-9a-f]{64}", expected_hash) is None
                or (label is not None and not isinstance(label, str))
            ):
                raise TranscriptProcessingMalformed
            associations: list[
                TranscriptProcessingFigureAssociationResponse
            ] = []
            caption: str | None = None
            for association in associations_raw:
                if type(association) is not dict:
                    raise TranscriptProcessingMalformed
                role_raw = association.get("role")
                text = association.get("text")
                try:
                    role = TranscriptProcessingFigureAssociationRole(
                        str(role_raw).upper()
                    )
                except ValueError as error:
                    raise TranscriptProcessingMalformed from error
                if not isinstance(text, str) or not 1 <= len(text) <= 65_536:
                    raise TranscriptProcessingMalformed
                if role is TranscriptProcessingFigureAssociationRole.CAPTION:
                    if caption is not None:
                        raise TranscriptProcessingMalformed
                    caption = text
                associations.append(
                    TranscriptProcessingFigureAssociationResponse(
                        role=role,
                        text=text,
                    )
                )
            if raw.get("caption_status") != (
                "associated"
                if caption is not None
                else "detected_unreviewed_without_caption"
            ):
                raise TranscriptProcessingMalformed
            relative = Path(relative_raw)
            if (
                relative.is_absolute()
                or relative.as_posix()
                != (
                    f"chunks/chunk-{chunk_number:03d}/figures/"
                    + relative.parent.name
                    + "/candidate.png"
                )
                or re.fullmatch(r"figure-[0-9]{3}", relative.parent.name)
                is None
            ):
                raise TranscriptProcessingMalformed
            seen_candidates.add(candidate_id)
            projected.append(
                (
                    order_by_owner[candidate_id],
                    candidate_id,
                    status,
                    label,
                    caption,
                    tuple(associations),
                    relative,
                    expected_hash,
                )
            )
        projected.sort(key=lambda item: (item[0], item[1]))
        figures: list[TranscriptProcessingFigureResponse] = []
        assets: list[_EnrichmentImageAsset] = []
        base = (
            f"/transcript-processing/documents/{quote(document_id, safe='')}"
            f"/transcript/pages/{physical_page}/figures"
        )
        for position, (
            order_index,
            _,
            status,
            label,
            caption,
            projected_associations,
            relative,
            expected_hash,
        ) in enumerate(projected, 1):
            figure_id = f"figure-{position:03d}"
            figures.append(
                TranscriptProcessingFigureResponse(
                    figure_id=figure_id,
                    status=TranscriptProcessingFigureStatus(status.upper()),
                    label=label,
                    caption=caption,
                    associations=projected_associations,
                    order_index=order_index,
                    image_href=f"{base}/{figure_id}/image",
                )
            )
            assets.append(
                _EnrichmentImageAsset(
                    relative_path=relative,
                    expected_sha256=expected_hash,
                )
            )
        return tuple(figures), tuple(assets)

    def _multimodal_document_root(
        self,
        row: sqlite3.Row,
    ) -> Path | None:
        configured = self._configuration.multimodal_root
        if configured is None:
            return None
        try:
            root = configured.resolve(strict=True)
        except OSError as error:
            raise TranscriptProcessingUnavailable from error
        if not root.is_dir():
            raise TranscriptProcessingUnavailable
        source_name = PurePosixPath(str(row["source_relative_path"])).name
        directory_name = PurePosixPath(source_name).stem
        if _MULTIMODAL_DOCUMENT_DIRECTORY.fullmatch(directory_name) is None:
            raise TranscriptProcessingMalformed
        candidate = root / directory_name
        try:
            if candidate.is_symlink():
                raise TranscriptProcessingUnavailable
            if not candidate.exists():
                return None
            resolved = candidate.resolve(strict=True)
            resolved.relative_to(root)
        except ValueError as error:
            raise TranscriptProcessingUnavailable from error
        except OSError as error:
            raise TranscriptProcessingUnavailable from error
        if not resolved.is_dir():
            raise TranscriptProcessingUnavailable
        return resolved

    def _empty_enrichment_projection(
        self,
        availability: TranscriptProcessingEnrichmentAvailability,
        page_count: int,
    ) -> _EnrichmentProjection:
        response = TranscriptProcessingPageEnrichmentResponse(
            availability=availability,
            equation_counts=None,
            equations=(),
            figure_count=None,
            figures=(),
        )
        page = _EnrichmentPageProjection(
            response=response,
            equation_assets=(),
            figure_assets=(),
        )
        return _EnrichmentProjection(pages=(page,) * page_count)

    def _unique_fields(
        self, pairs: list[tuple[str, object]]
    ) -> dict[str, object]:
        """Reject ambiguous members at every level of an owner artifact."""
        fields: dict[str, object] = dict(pairs)
        if len(fields) != len(pairs):
            raise TranscriptProcessingMalformed
        return fields

    def _json_object(self, path: Path) -> dict[str, Any]:
        """Decode an already size-bounded owner file without last-key wins."""
        try:
            payload: object = json.loads(
                path.read_text(encoding="utf-8"),
                object_pairs_hook=self._unique_fields,
            )
        except (OSError, ValueError, RecursionError) as error:
            raise TranscriptProcessingMalformed from error
        if type(payload) is not dict:
            raise TranscriptProcessingMalformed
        return cast(dict[str, Any], payload)

    def _optional_regular_file(
        self,
        root: Path,
        relative: Path,
        *,
        maximum_bytes: int,
    ) -> Path | None:
        if relative.is_absolute() or ".." in relative.parts:
            raise TranscriptProcessingMalformed
        candidate = root / relative
        if candidate.is_symlink():
            raise TranscriptProcessingUnavailable
        if not candidate.exists():
            return None
        return self._regular_file(
            root,
            relative,
            maximum_bytes=maximum_bytes,
        )

    def _native_page(
        self,
        source_sha256: str,
        physical_page: int,
        status_row: sqlite3.Row,
    ) -> dict[str, Any]:
        corpus_root, _ = self._roots()
        transcript_path = self._regular_file(
            corpus_root,
            Path(source_sha256) / "transcript.json",
            maximum_bytes=_MAX_TRANSCRIPT_BYTES,
        )
        payload: dict[str, Any] = self._json_object(transcript_path)
        if (
            payload.get("source_sha256") != source_sha256
            or type(payload.get("pages")) is not list
            or len(payload["pages"]) < physical_page
        ):
            raise TranscriptProcessingMalformed
        page = payload["pages"][physical_page - 1]
        if (
            type(page) is not dict
            or page.get("physical_page_number") != physical_page
            or page.get("page_id") != status_row["page_id"]
            or not isinstance(page.get("text"), str)
            or hashlib.sha256(page["text"].encode()).hexdigest()
            != status_row["native_text_sha256"]
            or len(page["text"].encode())
            != status_row["native_text_utf8_bytes"]
            or (
                page.get("printed_page_label") is not None
                and not isinstance(page.get("printed_page_label"), str)
            )
        ):
            raise TranscriptProcessingMalformed
        return page

    def _composed_text(
        self,
        source_sha256: str,
        physical_page: int,
        row: sqlite3.Row,
    ) -> str | None:
        if row["status"] != "succeeded":
            if any(
                row[key] is not None
                for key in (
                    "chosen_source",
                    "composed_text_sha256",
                    "output_relative_path",
                )
            ):
                raise TranscriptProcessingMalformed
            return None
        _, resolution_root = self._roots()
        output_directory = Path(
            "objects",
            source_sha256[:2],
            source_sha256,
            "pages",
            f"page-{physical_page:04d}",
        )
        if row["output_relative_path"] != output_directory.as_posix():
            raise TranscriptProcessingMalformed
        composed_path = self._regular_file(
            resolution_root,
            output_directory / "composed.json",
            maximum_bytes=_MAX_COMPOSED_PAGE_BYTES,
        )
        payload: dict[str, Any] = self._json_object(composed_path)
        text: object = payload.get("composed_text")
        if (
            not isinstance(text, str)
            or payload.get("source_sha256") != source_sha256
            or payload.get("page_index") != physical_page - 1
            or payload.get("page_id") != row["page_id"]
            or payload.get("chosen_source") != row["chosen_source"]
            or hashlib.sha256(text.encode()).hexdigest()
            != row["composed_text_sha256"]
        ):
            raise TranscriptProcessingMalformed
        return text

    def _validate_page_states(self, connection: sqlite3.Connection) -> None:
        rows = connection.execute(
            """
            SELECT p.status, p.chosen_source, p.composed_text_sha256,
                   p.output_relative_path, p.error_code
            FROM run_queue AS q
            JOIN pages AS p ON p.source_sha256 = q.source_sha256
            """
        ).fetchall()
        if len(rows) > 1_000_000:
            raise TranscriptProcessingMalformed
        for row in rows:
            self._validate_one_page_state(row)

    def _validate_one_page_state(self, row: sqlite3.Row) -> None:
        page_status = row["status"]
        chosen_source = row["chosen_source"]
        if page_status not in _ALLOWED_PAGE_STATUSES:
            raise TranscriptProcessingMalformed
        if chosen_source is not None and chosen_source not in (
            _ALLOWED_CHOSEN_SOURCES
        ):
            raise TranscriptProcessingMalformed
        if page_status == "succeeded":
            if (
                chosen_source is None
                or row["composed_text_sha256"] is None
                or row["output_relative_path"] is None
                or row["error_code"] is not None
            ):
                raise TranscriptProcessingMalformed
        elif page_status == "failed":
            if chosen_source is not None or not row["error_code"]:
                raise TranscriptProcessingMalformed
        elif chosen_source is not None:
            raise TranscriptProcessingMalformed

    def _run_lock_is_held(self) -> bool:
        _, resolution_root = self._roots()
        lock_path = resolution_root / "run.lock"
        if lock_path.is_symlink():
            raise TranscriptProcessingUnavailable
        try:
            with lock_path.open("rb") as stream:
                try:
                    fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError:
                    return True
                fcntl.flock(stream, fcntl.LOCK_UN)
                return False
        except FileNotFoundError:
            return False
        except OSError as error:
            raise TranscriptProcessingUnavailable from error

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        _, resolution_root = self._roots()
        database = self._regular_file(
            resolution_root,
            Path("status.sqlite3"),
            maximum_bytes=_MAX_DATABASE_BYTES,
        )
        try:
            connection = sqlite3.connect(
                f"{database.as_uri()}?mode=ro",
                uri=True,
                timeout=2,
            )
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only = ON")
            connection.execute("BEGIN")
        except sqlite3.Error as error:
            raise TranscriptProcessingUnavailable from error
        try:
            yield connection
        finally:
            connection.close()

    def _roots(self) -> tuple[Path, Path]:
        corpus = self._configuration.corpus_root
        resolution = self._configuration.resolution_root
        if corpus is None or resolution is None:
            raise TranscriptProcessingUnavailable
        try:
            corpus_root = corpus.resolve(strict=True)
            resolution_root = resolution.resolve(strict=True)
        except OSError as error:
            raise TranscriptProcessingUnavailable from error
        if not corpus_root.is_dir() or not resolution_root.is_dir():
            raise TranscriptProcessingUnavailable
        return corpus_root, resolution_root

    def _regular_file(
        self,
        root: Path,
        relative: Path,
        *,
        maximum_bytes: int,
    ) -> Path:
        if relative.is_absolute() or ".." in relative.parts:
            raise TranscriptProcessingMalformed
        candidate = root / relative
        current = root
        try:
            for part in relative.parts:
                current = current / part
                if current.is_symlink():
                    raise TranscriptProcessingUnavailable
            resolved = candidate.resolve(strict=True)
            resolved.relative_to(root)
            stat = resolved.stat()
        except (FileNotFoundError, ValueError) as error:
            raise TranscriptProcessingUnavailable from error
        except OSError as error:
            raise TranscriptProcessingUnavailable from error
        if not resolved.is_file() or not 0 < stat.st_size <= maximum_bytes:
            raise TranscriptProcessingUnavailable
        return resolved


def _document_status(
    *,
    complete: int,
    running: int,
    failed: int,
    pending: int,
) -> TranscriptProcessingDocumentStatus:
    if not running and not failed and not pending:
        return TranscriptProcessingDocumentStatus.COMPLETE
    if failed and not running and not pending:
        return TranscriptProcessingDocumentStatus.FAILED
    if running or complete or failed:
        return TranscriptProcessingDocumentStatus.RUNNING
    return TranscriptProcessingDocumentStatus.PENDING


def _page_status(value: str) -> TranscriptProcessingDocumentStatus:
    return {
        "pending": TranscriptProcessingDocumentStatus.PENDING,
        "running": TranscriptProcessingDocumentStatus.RUNNING,
        "succeeded": TranscriptProcessingDocumentStatus.COMPLETE,
        "failed": TranscriptProcessingDocumentStatus.FAILED,
    }[value]


def _document_id(queue_position: int) -> str:
    if not 1 <= queue_position <= 10_000:
        raise TranscriptProcessingMalformed
    return f"doc-{queue_position:02d}"


def _queue_position(document_id: str) -> int:
    if not document_id.startswith("doc-"):
        raise TranscriptProcessingNotFound
    try:
        queue_position = int(document_id.removeprefix("doc-"))
    except ValueError as error:
        raise TranscriptProcessingNotFound from error
    if (
        not 1 <= queue_position <= 10_000
        or _document_id(queue_position) != document_id
    ):
        raise TranscriptProcessingNotFound
    return queue_position


def _run_id(started_unix_seconds: int) -> OpaqueId:
    started = datetime.fromtimestamp(started_unix_seconds, UTC)
    return OpaqueId(started.strftime("run-%Y%m%dT%H%M%SZ"))


def _utc_timestamp(unix_seconds: int) -> str:
    return (
        datetime.fromtimestamp(unix_seconds, UTC)
        .isoformat()
        .replace("+00:00", "Z")
    )
