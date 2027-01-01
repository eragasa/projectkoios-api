"""Read one operator-selected queue and its bounded processing artifacts.

Run-local IDs are not catalog authority. Read-only database snapshots select
resources; no request supplies a filesystem path or triggers processing.
"""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import fcntl
import hashlib
import json
import math
import os
import pathlib
import re
import sqlite3
import tempfile
from collections.abc import Iterator, Mapping
from types import MappingProxyType
from typing import BinaryIO

import projectkoios.api.boundary_models as boundary
import projectkoios.api.config as config
import projectkoios.api.transcript_processing_models as models
import projectkoios.base as base
import pydantic

type _SqliteValue = int | float | str | bytes | None
type _JsonValue = (
    str | int | float | bool | None | list[_JsonValue] | dict[str, _JsonValue]
)

# Bound even the portions of upstream metadata not displayed by the API.
_MAX_JSON_DEPTH: int = 32
_MAX_JSON_MEMBERS: int = 100_000
_MAX_JSON_TEXT: int = 2_000_000
_MAX_DATABASE_BYTES: int = 1_000_000_000
_MAX_SOURCE_METADATA_BYTES: int = 100_000
_MAX_TRANSCRIPT_BYTES: int = 200_000_000
_MAX_COMPOSED_PAGE_BYTES: int = 5_000_000
_MAX_COMPOSED_TRANSCRIPT_BYTES: int = 100_000_000
_MAX_TRANSCRIPT_PAGES: int = 10_000
_MAX_TRANSCRIPT_TOTAL_TEXT_CHARACTERS: int = 20_000_000
_MAX_SOURCE_PDF_BYTES: int = 1_000_000_000
_MAX_MULTIMODAL_PROGRESS_BYTES: int = 100_000
_MAX_ENRICHED_TRANSCRIPT_BYTES: int = 128_000_000
_MAX_ENRICHMENT_CHUNK_BYTES: int = 20_000_000
_MAX_ENRICHMENT_IMAGE_BYTES: int = 20_000_000
_MAX_ENRICHMENT_ITEMS_PER_PAGE: int = 256
_RECENT_FAILURE_LIMIT: int = 20
# Inclusive UTC calendar bounds (0001-01-01 through 9999-12-31). These
# constrain absolute timestamps, not the separate HTTP duration budget.
_MIN_UTC_SECOND: int = -62_135_596_800
_MAX_UTC_SECOND: int = 253_402_300_799
_ALLOWED_PAGE_STATUSES: frozenset[str] = frozenset(
    {"pending", "running", "succeeded", "failed"}
)
_ALLOWED_CHOSEN_SOURCES: frozenset[str] = frozenset({"native", "ocr", "ollama"})
_SHA256_TEXT: re.Pattern[str] = re.compile(
    pattern=r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])", flags=re.I
)
_MULTIMODAL_DOCUMENT_DIRECTORY: re.Pattern[str] = re.compile(
    pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$"
)
_PNG_SIGNATURE: bytes = b"\x89PNG\r\n\x1a\n"


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _EnrichmentImageAsset(base.DataObjectModel):
    """Bind a private artifact location to its expected byte identity."""

    relative_path: pathlib.Path
    expected_sha256: str


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _EnrichmentPageProjection(base.DataObjectModel):
    """Keep a display page separate from its two ordered media lists."""

    response: models.TranscriptProcessingPageEnrichmentResponse
    equation_assets: tuple[_EnrichmentImageAsset, ...]
    figure_assets: tuple[_EnrichmentImageAsset, ...]


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _EnrichmentProjection(base.DataObjectModel):
    """Align optional enrichment with the baseline physical page order."""

    pages: tuple[_EnrichmentPageProjection, ...]


class TranscriptProcessingUnavailable(RuntimeError):
    """The configured live status owner cannot currently be read."""


class TranscriptProcessingMalformed(ValueError):
    """The live status owner supplied an inconsistent projection."""


class TranscriptProcessingNotFound(LookupError):
    """No bounded run, document, or page has the requested identity."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _TranscriptPage(base.DataObjectModel):
    """One checked composed page, with zero-based physical position."""

    page_index: int
    printed_page_label: str | None
    chosen_source: models.TranscriptProcessingChosenSource
    text: str


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _IndexedAssembly(base.DataObjectModel):
    """Bind one full owner record to its ordinal among all chunk tiers."""

    ordinal: int
    record_json: str


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _EquationEvidence(base.DataObjectModel):
    """Reconciled owner counts and primary evidence in physical page order."""

    page_counts: tuple[models.TranscriptProcessingEquationCounts, ...]
    primary: tuple[Mapping[str, _IndexedAssembly], ...]
    totals: Mapping[str, int]


class _ProcessingArtifactReader:
    """Apply the selected artifact's actual byte limit before decoding JSON."""

    def read_json(
        self, *, path: pathlib.Path, maximum_bytes: int
    ) -> dict[str, _JsonValue]:
        """Decode a single bounded object, including unprojected fields.

        Parameters
        ----------
        path, maximum_bytes
            Containment-checked file and its own inclusive byte ceiling.

        Returns
        -------
        dict
            Unambiguous JSON object for owner-specific validation.

        Raises
        ------
        TranscriptProcessingMalformed
            The opened file has changed size, exceeds its limit, or is not
            a bounded, well-formed UTF-8 object.
        """
        try:
            # Path selection can precede the actual open by another write.
            # Check this descriptor and read at most one byte past its size.
            with path.open(mode="rb") as stream:
                size: int = os.fstat(stream.fileno()).st_size
                if not 0 < size <= maximum_bytes:
                    raise TranscriptProcessingMalformed
                raw: bytes = stream.read(size + 1)
            if len(raw) != size:
                raise TranscriptProcessingMalformed
            payload: _JsonValue = json.loads(
                s=raw.decode(encoding="utf-8"),
                object_pairs_hook=self._unique_fields,
            )
            if type(payload) is not dict:
                raise TranscriptProcessingMalformed
            self._check_bounds(value=payload, depth=0)
        except (OSError, ValueError, RecursionError) as error:
            raise TranscriptProcessingMalformed from error
        return payload

    def _unique_fields(
        self, pairs: list[tuple[str, _JsonValue]], /
    ) -> dict[str, _JsonValue]:
        """Enforce the object budget before accepting any duplicate keys.

        Parameters
        ----------
        pairs
            Positional input required by the JSON decoder hook.

        Returns
        -------
        dict
            Fields without ambiguous last-key wins.

        Raises
        ------
        TranscriptProcessingMalformed
            Member count or uniqueness is invalid.
        """
        if len(pairs) > _MAX_JSON_MEMBERS:
            raise TranscriptProcessingMalformed
        fields: dict[str, _JsonValue] = dict(pairs)
        if len(fields) != len(pairs):
            raise TranscriptProcessingMalformed
        return fields

    def _check_bounds(self, *, value: _JsonValue, depth: int) -> None:
        """Validate nested content before exercising text or model APIs.

        Parameters
        ----------
        value, depth
            Decoded JSON node and nesting depth from the outer object.

        Raises
        ------
        ValueError
            An oversized, nonfinite or unencodable value was encountered.
        """
        if depth > _MAX_JSON_DEPTH:
            raise TranscriptProcessingMalformed
        if isinstance(value, str):
            if len(value) > _MAX_JSON_TEXT:
                raise TranscriptProcessingMalformed
            # JSON escapes can introduce lone surrogates even in valid UTF-8.
            value.encode(encoding="utf-8")
        elif isinstance(value, float) and not math.isfinite(value):
            raise TranscriptProcessingMalformed
        elif isinstance(value, list):
            if len(value) > _MAX_JSON_MEMBERS:
                raise TranscriptProcessingMalformed
            for item in value:
                self._check_bounds(value=item, depth=depth + 1)
        elif isinstance(value, dict):
            for key, item in value.items():
                self._check_bounds(value=key, depth=depth + 1)
                self._check_bounds(value=item, depth=depth + 1)


class TranscriptProcessingRepository:
    """Read one explicitly configured page-resolution status projection."""

    def __init__(
        self,
        *,
        configuration: config.ReferencePageResolutionConfiguration,
    ) -> None:
        """Bind explicit roots without opening anything before a read.

        Parameters
        ----------
        configuration
            Page-resolution owner locations for this CONTROL runtime.
        """
        self._artifacts: _ProcessingArtifactReader = _ProcessingArtifactReader()
        self._configuration: config.ReferencePageResolutionConfiguration = (
            configuration
        )

    def active_run(self) -> models.TranscriptProcessingRunResponse:
        """Project counts and recent failures from one read transaction.

        Returns
        -------
        TranscriptProcessingRunResponse
            Current document queue and bounded failure summary.

        Raises
        ------
        TranscriptProcessingNotFound
            The requested selection does not exist.
        TranscriptProcessingUnavailable
            Required owner inputs are unavailable.
        TranscriptProcessingMalformed
            The selected owner records are inconsistent.
        """
        try:
            with self._connection() as connection:
                # Establish the whole selection before an inner join can hide
                # a missing document or MIN/MAX can hide an invalid update.
                self._validate_selected_pages(connection=connection)
                rows: list[sqlite3.Row] = connection.execute(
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
                    JOIN pages AS p
                      ON p.source_sha256 = q.source_sha256
                    GROUP BY q.priority, q.source_relative_path
                    ORDER BY q.priority
                    """
                ).fetchall()
                if not rows:
                    raise TranscriptProcessingNotFound
                current_rows: list[sqlite3.Row] = connection.execute(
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
                failure_rows: list[sqlite3.Row] = connection.execute(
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
            return self._run_response(
                rows=rows, current_rows=current_rows, failure_rows=failure_rows
            )
        except (
            KeyError,
            TypeError,
            ValueError,
            # Platform time conversion can have narrower limits than UTC.
            OverflowError,
            OSError,
        ) as error:
            raise TranscriptProcessingMalformed from error

    def source_path(self, *, document_id: str) -> pathlib.Path:
        """Resolve the selected PDF against queue and corpus metadata.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.

        Returns
        -------
        Path
            Source path verified at the time of lookup. For HTTP delivery,
            use the private snapshot, never reopen this mutable path.

        Raises
        ------
        TranscriptProcessingNotFound
            The requested selection does not exist.
        TranscriptProcessingUnavailable
            Required owner inputs are unavailable.
        TranscriptProcessingMalformed
            The selected owner records are inconsistent.
        """
        return self._verify_source(document_id=document_id, destination=None)

    @contextlib.contextmanager
    def verified_source(self, *, document_id: str) -> Iterator[pathlib.Path]:
        """Keep exactly the verified PDF bytes available through transmission.

        Parameters
        ----------
        document_id
            Short ID selected from the active queue.

        Yields
        ------
        Path
            Request-private copy for FileResponse, including range reads.

        Raises
        ------
        TranscriptProcessingNotFound, TranscriptProcessingUnavailable
            The selection is absent or cannot be read or spooled.
        TranscriptProcessingMalformed
            The complete copied bytes disagree with owner evidence.
        """
        with contextlib.ExitStack() as lifetime:
            try:
                folder: str = lifetime.enter_context(
                    tempfile.TemporaryDirectory()
                )
                snapshot: pathlib.Path = pathlib.Path(folder) / "verified.pdf"
                with snapshot.open(mode="xb") as output:
                    self._verify_source(
                        document_id=document_id, destination=output
                    )
            except OSError as error:
                raise TranscriptProcessingUnavailable from error
            yield snapshot

    def _verify_source(
        self, *, document_id: str, destination: BinaryIO | None
    ) -> pathlib.Path:
        """Check the selected corpus metadata and hash the exact byte stream.

        Parameters
        ----------
        document_id, destination
            Queue selection and optional request-private snapshot writer.

        Returns
        -------
        Path
            Original source location for compatibility with path-only callers.

        Raises
        ------
        TranscriptProcessingNotFound, TranscriptProcessingUnavailable
            The owner row or backing bytes cannot be read.
        TranscriptProcessingMalformed
            The evidence does not describe this exact PDF.
        """
        row: sqlite3.Row
        row, _ = self._document_snapshot(document_id=document_id)
        source_sha256: str = row["source_sha256"]
        corpus_root, _ = self._roots()
        metadata_path: pathlib.Path = self._regular_file(
            root=corpus_root,
            relative=pathlib.Path(source_sha256) / "source.json",
            maximum_bytes=_MAX_SOURCE_METADATA_BYTES,
        )
        metadata: dict[str, _JsonValue] = self._artifacts.read_json(
            path=metadata_path, maximum_bytes=_MAX_SOURCE_METADATA_BYTES
        )
        if (
            metadata.get("source_sha256") != source_sha256
            or type(metadata.get("source_byte_size")) is not int
            or metadata.get("source_byte_size") != row["source_byte_size"]
            or metadata.get("source_relative_path")
            != row["source_relative_path"]
        ):
            raise TranscriptProcessingMalformed
        source: pathlib.Path = self._regular_file(
            root=corpus_root,
            relative=pathlib.Path(source_sha256) / "document.pdf",
            maximum_bytes=_MAX_SOURCE_PDF_BYTES,
        )
        try:
            size: int = row["source_byte_size"]
            if type(size) is not int or not 5 <= size <= _MAX_SOURCE_PDF_BYTES:
                raise TranscriptProcessingMalformed
            digest = hashlib.sha256()
            remaining: int = size
            with source.open(mode="rb") as stream:
                while remaining:
                    chunk: bytes = stream.read(min(remaining, 1_048_576))
                    if not chunk or (
                        remaining == size and not chunk.startswith(b"%PDF-")
                    ):
                        raise TranscriptProcessingMalformed
                    digest.update(chunk)
                    if destination is not None and destination.write(
                        chunk
                    ) != len(chunk):
                        raise TranscriptProcessingUnavailable
                    remaining -= len(chunk)
                if stream.read(1) or digest.hexdigest() != source_sha256:
                    raise TranscriptProcessingMalformed
        except OSError as error:
            raise TranscriptProcessingUnavailable from error
        return source

    def page_evidence(
        self,
        *,
        document_id: str,
        physical_page: int,
    ) -> models.TranscriptProcessingPageEvidenceResponse:
        """Read native and resolved text only for a queued deficient page.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.
        physical_page
            One-based page number independent of printed labels.

        Returns
        -------
        TranscriptProcessingPageEvidenceResponse
            Native text and any verified resolved text.

        Raises
        ------
        TranscriptProcessingNotFound
            The requested selection does not exist.
        TranscriptProcessingUnavailable
            Required owner inputs are unavailable.
        TranscriptProcessingMalformed
            The selected owner records are inconsistent.
        """
        page_index: int = physical_page - 1
        if page_index < 0:
            raise TranscriptProcessingNotFound
        queue_position: int = self._queue_position(document_id=document_id)
        try:
            with self._connection() as connection:
                row: sqlite3.Row | None = connection.execute(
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
            self._validate_one_page_state(row=row)
            source_sha256: str = str(row["source_sha256"])
            native_text: str = self._native_text(
                source_sha256=source_sha256,
                physical_page=physical_page,
                status_row=row,
            )
            composed_text: str | None = self._composed_text(
                source_sha256=source_sha256,
                physical_page=physical_page,
                row=row,
            )
            return models.TranscriptProcessingPageEvidenceResponse(
                document_id=document_id,
                physical_page=physical_page,
                printed_page_label=row["printed_page_label"],
                status=self._page_status(value=str(row["status"])),
                chosen_source=row["chosen_source"],
                native_text=native_text,
                composed_text=composed_text,
            )
        except TranscriptProcessingUnavailable:
            raise
        except TranscriptProcessingNotFound:
            raise
        except (
            KeyError,
            TypeError,
            ValueError,
            pydantic.ValidationError,
        ) as error:
            raise TranscriptProcessingMalformed from error

    def transcript(
        self,
        *,
        document_id: str,
        offset: int,
        limit: int,
        query: str | None,
        chosen_source: str | None,
    ) -> models.TranscriptProcessingTranscriptResponse:
        """Filter a completed document before slicing the requested window.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.
        offset
            Number of matching records to skip.
        limit
            Maximum number of matching records to return.
        query
            Optional case-insensitive substring applied before paging.
        chosen_source
            Optional source label limiting the transcript window.

        Returns
        -------
        TranscriptProcessingTranscriptResponse
            Window of matching pages and counts before pagination.

        Raises
        ------
        TranscriptProcessingNotFound
            The requested selection does not exist.
        TranscriptProcessingUnavailable
            Required owner inputs are unavailable.
        TranscriptProcessingMalformed
            The selected owner records are inconsistent.
        """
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
        row: sqlite3.Row
        pages: tuple[_TranscriptPage, ...]
        row, pages = self._transcript_payload(document_id=document_id)
        enrichment: _EnrichmentProjection = self._enrichment_projection(
            document_id=document_id,
            row=row,
            transcript=pages,
        )
        query_folded: str | None = (
            query.casefold() if query is not None else None
        )
        matching: list[_TranscriptPage] = [
            page
            for page in pages
            if (query_folded is None or query_folded in page.text.casefold())
            and (chosen_source is None or page.chosen_source == chosen_source)
        ]
        window: list[_TranscriptPage] = matching[offset : offset + limit]
        try:
            return models.TranscriptProcessingTranscriptResponse(
                document_id=document_id,
                operator_label=pathlib.PurePosixPath(
                    row["source_relative_path"]
                ).name,
                status=models.TranscriptProcessingDocumentStatus.COMPLETE,
                total_pages=len(pages),
                matching_pages=len(matching),
                offset=offset,
                limit=limit,
                pages=tuple(
                    self._transcript_page_response(
                        document_id=document_id,
                        page=page,
                        enrichment=enrichment.pages[page.page_index].response,
                    )
                    for page in window
                ),
            )
        except pydantic.ValidationError as error:
            raise TranscriptProcessingMalformed from error

    def transcript_page(
        self,
        *,
        document_id: str,
        physical_page: int,
    ) -> models.TranscriptProcessingTranscriptPageResponse:
        """Select one physical page, independent of printed page labels.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.
        physical_page
            One-based page number independent of printed labels.

        Returns
        -------
        TranscriptProcessingTranscriptPageResponse
            Ordered text and page-local enrichment information.

        Raises
        ------
        TranscriptProcessingNotFound
            The requested selection does not exist.
        TranscriptProcessingUnavailable
            Required owner inputs are unavailable.
        TranscriptProcessingMalformed
            The selected owner records are inconsistent.
        """
        if physical_page < 1:
            raise TranscriptProcessingNotFound
        row: sqlite3.Row
        pages: tuple[_TranscriptPage, ...]
        row, pages = self._transcript_payload(document_id=document_id)
        if physical_page > len(pages):
            raise TranscriptProcessingNotFound
        enrichment: _EnrichmentProjection = self._enrichment_projection(
            document_id=document_id,
            row=row,
            transcript=pages,
        )
        return self._transcript_page_response(
            document_id=document_id,
            page=pages[physical_page - 1],
            enrichment=enrichment.pages[physical_page - 1].response,
        )

    def enrichment_image(
        self,
        *,
        document_id: str,
        physical_page: int,
        kind: str,
        asset_id: str,
    ) -> bytes:
        """Serve a page-scoped image after checking the current owner digest.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.
        physical_page
            One-based page number independent of printed labels.
        kind
            Page-local asset collection: equations or figures.
        asset_id
            Canonical page-local media identifier.

        Returns
        -------
        bytes
            Selected image with its byte identity checked.

        Raises
        ------
        TranscriptProcessingNotFound
            The requested selection does not exist.
        TranscriptProcessingUnavailable
            Required owner inputs are unavailable.
        TranscriptProcessingMalformed
            The selected owner records are inconsistent.
        """
        if physical_page < 1 or kind not in {"equations", "figures"}:
            raise TranscriptProcessingNotFound
        row: sqlite3.Row
        pages: tuple[_TranscriptPage, ...]
        row, pages = self._transcript_payload(document_id=document_id)
        if physical_page > len(pages):
            raise TranscriptProcessingNotFound
        projection: _EnrichmentProjection = self._enrichment_projection(
            document_id=document_id, row=row, transcript=pages
        )
        page: _EnrichmentPageProjection = projection.pages[physical_page - 1]
        prefix: str = "equation-" if kind == "equations" else "figure-"
        if not asset_id.startswith(prefix):
            raise TranscriptProcessingNotFound
        try:
            position: int = int(asset_id.removeprefix(prefix))
        except ValueError as error:
            raise TranscriptProcessingNotFound from error
        if asset_id != f"{prefix}{position:03d}" or position < 1:
            raise TranscriptProcessingNotFound
        assets: tuple[_EnrichmentImageAsset, ...] = (
            page.equation_assets if kind == "equations" else page.figure_assets
        )
        if position > len(assets):
            raise TranscriptProcessingNotFound
        document_root: pathlib.Path | None = self._multimodal_document_root(
            row=row
        )
        if document_root is None:
            raise TranscriptProcessingNotFound
        asset: _EnrichmentImageAsset = assets[position - 1]
        path: pathlib.Path = self._regular_file(
            root=document_root,
            relative=asset.relative_path,
            maximum_bytes=_MAX_ENRICHMENT_IMAGE_BYTES,
        )
        try:
            with path.open(mode="rb") as stream:
                content: bytes = stream.read(_MAX_ENRICHMENT_IMAGE_BYTES + 1)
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
        *,
        rows: list[sqlite3.Row],
        current_rows: list[sqlite3.Row],
        failure_rows: list[sqlite3.Row],
    ) -> models.TranscriptProcessingRunResponse:
        """Derive progress from one ordered snapshot and the worker lock.

        Parameters
        ----------
        rows
            Queue rows ordered by priority with per-state counts.
        current_rows
            At most one active page in the selected queue.
        failure_rows
            Recent failures, newest first.

        Returns
        -------
        TranscriptProcessingRunResponse
            Queue projection with elapsed time and optional ETA in
            seconds.
        """
        if len(rows) > 10_000 or len(current_rows) > 1:
            raise TranscriptProcessingMalformed
        positions: list[int] = [int(row["priority"]) for row in rows]
        if positions != list(range(1, len(rows) + 1)):
            raise TranscriptProcessingMalformed

        documents: list[models.TranscriptProcessingDocumentResponse] = []
        # This queue has only per-page last-update timestamps. The legacy
        # clock and label are estimates, not a persisted run identity.
        first_updated: int = min(row["first_updated"] for row in rows)
        last_updated: int = max(row["last_updated"] for row in rows)
        total_complete: int = 0
        total_pending: int = 0
        total_running: int = 0
        total_failed: int = 0
        for row in rows:
            complete: int = int(row["complete"])
            running: int = int(row["running"])
            failed: int = int(row["failed"])
            pending: int = int(row["pending"])
            total: int = int(row["total"])
            total_complete += complete
            total_running += running
            total_failed += failed
            total_pending += pending
            source_name: str = str(row["source_relative_path"])
            queue_position: int = int(row["priority"])
            document_id: str = self._document_id(queue_position=queue_position)
            document_status: models.TranscriptProcessingDocumentStatus = (
                self._document_status(
                    complete=complete,
                    running=running,
                    failed=failed,
                    pending=pending,
                )
            )
            documents.append(
                models.TranscriptProcessingDocumentResponse(
                    document_id=document_id,
                    operator_label=pathlib.PurePosixPath(source_name).name,
                    source_name=boundary.SafeRelativePosixPath(
                        value=source_name
                    ),
                    source_href=(
                        f"/transcript-processing/documents/{document_id}/source"
                    ),
                    transcript_href=(
                        "/transcript-processing/documents/"
                        f"{document_id}/transcript"
                        if document_status
                        is models.TranscriptProcessingDocumentStatus.COMPLETE
                        else None
                    ),
                    queue_position=queue_position,
                    status=document_status,
                    deficient_pages=models.DeficientPageCounts(
                        total=total,
                        complete=complete,
                        running=running,
                        failed=failed,
                        pending=pending,
                    ),
                    chosen_sources=models.ChosenSourceCounts(
                        native=int(row["native"]),
                        ocr=int(row["ocr"]),
                        ollama=int(row["ollama"]),
                    ),
                )
            )

        has_live_lock: bool = self._run_lock_is_held()
        if total_pending or total_running:
            run_status: models.TranscriptProcessingRunStatus = (
                models.TranscriptProcessingRunStatus.RUNNING
                if has_live_lock
                else models.TranscriptProcessingRunStatus.FAILED
            )
        elif total_failed:
            run_status = models.TranscriptProcessingRunStatus.FAILED
        else:
            run_status = models.TranscriptProcessingRunStatus.COMPLETE

        now: int = int(dt.datetime.now(tz=dt.UTC).timestamp())
        elapsed_end: int = (
            max(now, last_updated)
            if run_status is models.TranscriptProcessingRunStatus.RUNNING
            else last_updated
        )
        elapsed: int = max(0, elapsed_end - first_updated)
        remaining: int = total_pending + total_running
        estimated_remaining: int | None = None
        if (
            run_status is models.TranscriptProcessingRunStatus.RUNNING
            and total_complete > 0
        ):
            estimated_remaining = math.ceil(
                (elapsed / total_complete) * remaining
            )

        current: models.TranscriptProcessingCurrentResponse | None = None
        if current_rows:
            row = current_rows[0]
            current = models.TranscriptProcessingCurrentResponse(
                document_id=self._document_id(
                    queue_position=int(row["priority"])
                ),
                physical_page=int(row["page_index"]) + 1,
                deficient_page_position=int(row["deficient_page_position"]),
            )
        failures: tuple[models.TranscriptProcessingFailureResponse, ...] = (
            tuple(self._failure(row=row) for row in failure_rows)
        )
        return models.TranscriptProcessingRunResponse(
            run_id=self._run_id(started_unix_seconds=first_updated),
            status=run_status,
            started_at_utc=self._utc_timestamp(unix_seconds=first_updated),
            updated_at_utc=self._utc_timestamp(unix_seconds=last_updated),
            elapsed_seconds=elapsed,
            estimated_remaining_seconds=estimated_remaining,
            current=current,
            selected_documents=tuple(documents),
            recent_failures=failures,
        )

    def _failure(
        self, *, row: sqlite3.Row
    ) -> models.TranscriptProcessingFailureResponse:
        """Reduce a failure to a stable page ID and safe operator message.

        Parameters
        ----------
        row
            Selected owner row from the current queue snapshot.

        Returns
        -------
        TranscriptProcessingFailureResponse
            Operator-safe status for the selected physical page.
        """
        owner_error_code: str | None = row["error_code"]
        if not isinstance(owner_error_code, str) or not owner_error_code:
            raise TranscriptProcessingMalformed
        error_code: str = (
            "page-resolution-failed"
            if _SHA256_TEXT.search(string=owner_error_code) is not None
            else owner_error_code
        )
        queue_position: int = int(row["priority"])
        physical_page: int = int(row["page_index"]) + 1
        return models.TranscriptProcessingFailureResponse(
            failure_id=boundary.OpaqueId(
                value=f"failure-{queue_position:02d}-{physical_page:06d}"
            ),
            document_id=self._document_id(queue_position=queue_position),
            physical_page=physical_page,
            code=error_code,
            display_message=f"Page resolution failed ({error_code}).",
            occurred_at_utc=self._utc_timestamp(
                unix_seconds=row["updated_unix_seconds"]
            ),
        )

    def _document_snapshot(
        self, *, document_id: str
    ) -> tuple[sqlite3.Row, tuple[sqlite3.Row, ...]]:
        """Require queue membership before looking up any backing files.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.

        Returns
        -------
        tuple
            Selected document and all deficient pages from one read transaction.

        Raises
        ------
        TranscriptProcessingNotFound, TranscriptProcessingUnavailable
            The selection or its queue cannot be read.
        TranscriptProcessingMalformed
            Owner metadata is invalid or exceeds the physical page budget.
        """
        queue_position: int = self._queue_position(document_id=document_id)
        try:
            with self._connection() as connection:
                row: sqlite3.Row | None = connection.execute(
                    """
                    SELECT q.source_sha256, d.source_byte_size, d.page_count,
                           q.source_relative_path
                    FROM run_queue AS q
                    JOIN documents AS d ON d.source_sha256 = q.source_sha256
                    WHERE q.priority = ?
                    """,
                    (queue_position,),
                ).fetchone()
                if row is None:
                    raise TranscriptProcessingNotFound
                if (
                    type(row["source_sha256"]) is not str
                    or re.fullmatch(
                        pattern=r"[0-9a-f]{64}", string=row["source_sha256"]
                    )
                    is None
                    or type(row["page_count"]) is not int
                    or not 1 <= row["page_count"] <= _MAX_TRANSCRIPT_PAGES
                    or type(row["source_relative_path"]) is not str
                    or not 1
                    <= len(
                        pathlib.PurePosixPath(row["source_relative_path"]).name
                    )
                    <= 500
                ):
                    raise TranscriptProcessingMalformed
                queued: tuple[sqlite3.Row, ...] = tuple(
                    connection.execute(
                        """
                    SELECT page_index, page_id, printed_page_label, status,
                           chosen_source, composed_text_sha256,
                           output_relative_path, error_code
                    FROM pages WHERE source_sha256 = ?
                    ORDER BY page_index LIMIT ?
                    """,
                        (row["source_sha256"], row["page_count"] + 1),
                    )
                )
        except OSError as error:
            raise TranscriptProcessingUnavailable from error
        except sqlite3.DatabaseError as error:
            raise TranscriptProcessingMalformed from error
        if not queued or len(queued) > row["page_count"]:
            raise TranscriptProcessingMalformed
        return row, queued

    def _transcript_payload(
        self,
        *,
        document_id: str,
    ) -> tuple[sqlite3.Row, tuple[_TranscriptPage, ...]]:
        """Validate completion and page identity before serving any text.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.

        Returns
        -------
        tuple
            Queue metadata and validated physical pages, including ordinary
            pages that have no deficient-page row.

        Raises
        ------
        TranscriptProcessingNotFound, TranscriptProcessingUnavailable
            The selection is incomplete or required files are unavailable.
        TranscriptProcessingMalformed
            A completed artifact disagrees with the selected queue snapshot.
        """
        row: sqlite3.Row
        queued: tuple[sqlite3.Row, ...]
        row, queued = self._document_snapshot(document_id=document_id)
        for evidence in queued:
            self._validate_one_page_state(row=evidence)
            if evidence["status"] != "succeeded":
                raise TranscriptProcessingNotFound
        source_sha256: str = str(row["source_sha256"])
        _, resolution_root = self._roots()
        transcript_path: pathlib.Path = self._regular_file(
            root=resolution_root,
            relative=pathlib.Path(
                "objects",
                source_sha256[:2],
                source_sha256,
                "composed-transcript.json",
            ),
            maximum_bytes=_MAX_COMPOSED_TRANSCRIPT_BYTES,
        )
        payload: dict[str, _JsonValue] = self._artifacts.read_json(
            path=transcript_path, maximum_bytes=_MAX_COMPOSED_TRANSCRIPT_BYTES
        )
        # This baseline is consumed, not written, by the pinned workflows.
        # They use additional IDs (e.g. composition_id) beyond the HTTP
        # projection. Bound all fields; expose only the checked page record.
        pages: _JsonValue = payload.get("pages")
        if (
            type(payload.get("schema_version")) is not int
            or payload.get("schema_version") != 1
            or payload.get("complete") is not True
            or payload.get("source_sha256") != source_sha256
            or payload.get("review_status") != "automated_unreviewed"
            or type(payload.get("page_count")) is not int
            or payload["page_count"] != row["page_count"]
            or type(pages) is not list
            or len(pages) != row["page_count"]
        ):
            raise TranscriptProcessingMalformed
        total_text_characters: int = 0
        validated: list[_TranscriptPage] = []
        identities: set[str] = set()
        for page_index, page in enumerate(pages):
            if type(page) is not dict:
                raise TranscriptProcessingMalformed
            text: _JsonValue = page.get("text")
            label: _JsonValue = page.get("printed_page_label")
            page_id: _JsonValue = page.get("page_id")
            chosen: _JsonValue = page.get("chosen_source")
            if (
                not isinstance(page_id, str)
                or not page_id
                or page_id in identities
                or type(page.get("page_index")) is not int
                or page.get("page_index") != page_index
                or "printed_page_label" not in page
                or not isinstance(chosen, str)
                or chosen not in _ALLOWED_CHOSEN_SOURCES
                or not isinstance(text, str)
                or len(text) > 2_000_000
                or type(page.get("text_utf8_byte_length")) is not int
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
            identities.add(page_id)
            total_text_characters += len(text)
            if total_text_characters > _MAX_TRANSCRIPT_TOTAL_TEXT_CHARACTERS:
                raise TranscriptProcessingMalformed
            validated.append(
                _TranscriptPage(
                    page_index=page_index,
                    printed_page_label=label,
                    chosen_source=models.TranscriptProcessingChosenSource(
                        chosen
                    ),
                    text=text,
                )
            )
        # Validate every queued position before any query, offset or image
        # selection, including evidence outside the requested window.
        for evidence in queued:
            position: int = evidence["page_index"]
            if type(position) is not int or not 0 <= position < len(pages):
                raise TranscriptProcessingMalformed
            selected: _JsonValue = pages[position]
            if (
                type(selected) is not dict
                or selected["page_id"] != evidence["page_id"]
                or selected["printed_page_label"]
                != evidence["printed_page_label"]
                or selected["chosen_source"] != evidence["chosen_source"]
                or selected["text_sha256"] != evidence["composed_text_sha256"]
            ):
                raise TranscriptProcessingMalformed
        return row, tuple(validated)

    def _transcript_page_response(
        self,
        *,
        document_id: str,
        page: _TranscriptPage,
        enrichment: models.TranscriptProcessingPageEnrichmentResponse,
    ) -> models.TranscriptProcessingTranscriptPageResponse:
        """Convert the zero-based page index to a physical page and PDF link.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.
        page
            Validated page record in baseline order.
        enrichment
            Display proposals for this physical page only.

        Returns
        -------
        TranscriptProcessingTranscriptPageResponse
            Physical page with link, review state and selected enrichment.

        Raises
        ------
        TranscriptProcessingMalformed
            The owner projection violates a response invariant.
        """
        physical_page: int = page.page_index + 1
        try:
            return models.TranscriptProcessingTranscriptPageResponse(
                physical_page=physical_page,
                printed_page_label=page.printed_page_label,
                chosen_source=page.chosen_source,
                text=page.text,
                review_status=(
                    models.TranscriptProcessingReviewStatus.AUTOMATED_UNREVIEWED
                ),
                pdf_page_href=(
                    "/transcript-processing/documents/"
                    f"{document_id}/source#page={physical_page}"
                ),
                enrichment=enrichment,
            )
        except pydantic.ValidationError as error:
            raise TranscriptProcessingMalformed from error

    def _enrichment_projection(
        self,
        *,
        document_id: str,
        row: sqlite3.Row,
        transcript: tuple[_TranscriptPage, ...],
    ) -> _EnrichmentProjection:
        """Read optional enrichment without changing baseline text.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.
        row
            Selected owner row from the current queue snapshot.
        transcript
            Completed transcript used to check page ordering and text.

        Returns
        -------
        _EnrichmentProjection
            One aligned projection for each baseline page.

        Raises
        ------
        TranscriptProcessingUnavailable
            Configured owner storage cannot be read safely.
        TranscriptProcessingMalformed
            Progress is unknown or completed evidence fails validation.
        """
        page_count: int = len(transcript)
        document_root: pathlib.Path | None = self._multimodal_document_root(
            row=row
        )
        if document_root is None:
            return self._empty_enrichment_projection(
                availability=models.TranscriptProcessingEnrichmentAvailability.UNAVAILABLE,
                page_count=page_count,
            )
        progress_path: pathlib.Path | None = self._optional_regular_file(
            root=document_root,
            relative=pathlib.Path("progress.json"),
            maximum_bytes=_MAX_MULTIMODAL_PROGRESS_BYTES,
        )
        if progress_path is None:
            return self._empty_enrichment_projection(
                availability=models.TranscriptProcessingEnrichmentAvailability.UNAVAILABLE,
                page_count=page_count,
            )
        progress: dict[str, _JsonValue] = self._artifacts.read_json(
            path=progress_path, maximum_bytes=_MAX_MULTIMODAL_PROGRESS_BYTES
        )
        # The pinned 001 enrichment workflow also writes operator diagnostics.
        # Admit those names without projecting their private values.
        if progress.keys() - {
            "book",
            "phase",
            "pages_total",
            "pages_detected",
            "detector_chunks",
            "equation_chunks",
            "candidate_totals",
            "candidate_states",
            "updated",
            "artifacts",
        }:
            raise TranscriptProcessingMalformed
        pages_detected: _JsonValue = progress.get("pages_detected")
        artifacts: _JsonValue = progress.get("artifacts")
        if "artifacts" in progress and (
            type(artifacts) is not dict
            or artifacts.keys() - {"root", "database", "transcript"}
        ):
            raise TranscriptProcessingMalformed
        if (
            type(progress.get("pages_total")) is not int
            or progress.get("pages_total") != page_count
            or type(pages_detected) is not int
            or not 0 <= pages_detected <= page_count
            or not isinstance(progress.get("phase"), str)
        ):
            raise TranscriptProcessingMalformed
        phase: _JsonValue = progress["phase"]
        if phase in (
            "deterministic detection",
            "equation enrichment",
            "equation_enrichment",
            "deterministic figure artifacts retained",
        ):
            return self._empty_enrichment_projection(
                availability=models.TranscriptProcessingEnrichmentAvailability.PROCESSING,
                page_count=page_count,
            )
        if phase in (
            "detection failed",
            "equation enrichment failed",
            "detection complete",
            "smoke succeeded",
            "status",
        ):
            return self._empty_enrichment_projection(
                availability=models.TranscriptProcessingEnrichmentAvailability.UNAVAILABLE,
                page_count=page_count,
            )
        if phase != "complete" or pages_detected != page_count:
            raise TranscriptProcessingMalformed
        if (
            type(artifacts) is not dict
            or artifacts.get("transcript") != "enriched-transcript.json"
        ):
            raise TranscriptProcessingMalformed
        artifact_path: pathlib.Path = self._regular_file(
            root=document_root,
            relative=pathlib.Path("enriched-transcript.json"),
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
        *,
        document_id: str,
        document_root: pathlib.Path,
        artifact_path: pathlib.Path,
        transcript: tuple[_TranscriptPage, ...],
    ) -> _EnrichmentProjection:
        """Bind enrichment to the exact ordered baseline and chunk evidence.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.
        document_root
            Selected directory beneath the configured enrichment root.
        artifact_path
            Checked location of the completed enriched transcript.
        transcript
            Completed transcript used to check page ordering and text.

        Returns
        -------
        _EnrichmentProjection
            Checked page responses and private media locations.

        Raises
        ------
        TranscriptProcessingMalformed
            The selected records disagree or exceed an admitted bound.
        """
        artifact: dict[str, _JsonValue] = self._artifacts.read_json(
            path=artifact_path, maximum_bytes=_MAX_ENRICHED_TRANSCRIPT_BYTES
        )
        if artifact.keys() - {
            "schema_version",
            "book",
            "status",
            "page_count",
            "equation_counts",
            "figure_counts",
            "composition_policy",
            "limitations",
            "pages",
        }:
            raise TranscriptProcessingMalformed
        baseline_pages: tuple[_TranscriptPage, ...] = transcript
        pages: _JsonValue = artifact.get("pages")
        if (
            type(artifact.get("schema_version")) is not int
            or artifact.get("schema_version") != 1
            or artifact.get("status") != "automated_unreviewed"
            or artifact.get("composition_policy")
            != (
                "page_ordered_baseline_text_plus_owner_structured_items_"
                "primary_equations_and_deterministic_figure_artifacts"
            )
            or type(artifact.get("page_count")) is not int
            or artifact.get("page_count") != len(baseline_pages)
            or type(pages) is not list
            or len(pages) != len(baseline_pages)
        ):
            raise TranscriptProcessingMalformed
        evidence: _EquationEvidence = self._equation_metadata(
            document_root=document_root, page_count=len(baseline_pages)
        )
        equation_counts: _JsonValue = artifact.get("equation_counts")
        if (
            not isinstance(equation_counts, dict)
            or any(type(count) is not int for count in equation_counts.values())
            or equation_counts != evidence.totals
        ):
            raise TranscriptProcessingMalformed

        projected_pages: list[_EnrichmentPageProjection] = []
        aggregate_figure_count: int = 0
        aggregate_associated_figures: int = 0
        aggregate_captioned_figures: int = 0
        for page_offset, (page, baseline) in enumerate(
            zip(pages, baseline_pages, strict=True)
        ):
            if type(page) is not dict:
                raise TranscriptProcessingMalformed
            physical_page: int = page_offset + 1
            if (
                set(page)
                != {
                    "page_number",
                    "printed_page_label",
                    "composed_text",
                    "composed_text_source",
                    "structured_items",
                    "equations",
                    "figures",
                }
                or type(page.get("page_number")) is not int
                or page.get("page_number") != physical_page
                or page.get("composed_text") != baseline.text
                or page.get("composed_text_source") != baseline.chosen_source
                or page.get("printed_page_label") != baseline.printed_page_label
            ):
                raise TranscriptProcessingMalformed
            order_by_owner: dict[str, int] = self._structured_item_order(
                page=page, page_offset=page_offset
            )
            equations: tuple[models.TranscriptProcessingEquationResponse, ...]
            equation_assets: tuple[_EnrichmentImageAsset, ...]
            equations, equation_assets = self._project_equations(
                document_id=document_id,
                physical_page=physical_page,
                raw_equations=page.get("equations"),
                order_by_owner=order_by_owner,
                expected_assemblies=evidence.primary[page_offset],
            )
            figures: tuple[models.TranscriptProcessingFigureResponse, ...]
            figure_assets: tuple[_EnrichmentImageAsset, ...]
            figures, figure_assets = self._project_figures(
                document_id=document_id,
                physical_page=physical_page,
                raw_figures=page.get("figures"),
                order_by_owner=order_by_owner,
            )
            aggregate_figure_count += len(figures)
            aggregate_associated_figures += sum(
                bool(figure.associations) for figure in figures
            )
            aggregate_captioned_figures += sum(
                figure.caption is not None for figure in figures
            )
            projected_pages.append(
                _EnrichmentPageProjection(
                    response=models.TranscriptProcessingPageEnrichmentResponse(
                        availability=(
                            models.TranscriptProcessingEnrichmentAvailability.AVAILABLE
                        ),
                        equation_counts=evidence.page_counts[page_offset],
                        equations=equations,
                        figure_count=len(figures),
                        figures=figures,
                    ),
                    equation_assets=equation_assets,
                    figure_assets=figure_assets,
                )
            )
        figure_counts: _JsonValue = artifact.get("figure_counts")
        if not isinstance(figure_counts, dict) or any(
            type(count) is not int for count in figure_counts.values()
        ):
            raise TranscriptProcessingMalformed
        if figure_counts != {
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
        *,
        document_root: pathlib.Path,
        page_count: int,
    ) -> _EquationEvidence:
        """Reconcile assembly tiers with recognition outcomes across chunks.

        Parameters
        ----------
        document_root
            Selected directory beneath the configured enrichment root.
        page_count
            Number of physical pages in the baseline document.

        Returns
        -------
        _EquationEvidence
            Page counts, proposed primary records with ordinals and totals.

        Raises
        ------
        TranscriptProcessingMalformed
            The selected records disagree or exceed an admitted bound.
        """
        counts: list[dict[str, int]] = [
            {
                "primary": 0,
                "auxiliary": 0,
                "rejected": 0,
                "failed": 0,
                "not_requested": 0,
            }
            for _ in range(page_count)
        ]
        primary_assemblies: list[dict[str, _IndexedAssembly]] = [
            {} for _ in range(page_count)
        ]
        indexed_ids: set[str] = set()
        for chunk_number in range(1, math.ceil(page_count / 10) + 1):
            chunk: pathlib.Path = pathlib.Path(
                "chunks", f"chunk-{chunk_number:03d}"
            )
            index_path: pathlib.Path | None = self._optional_regular_file(
                root=document_root,
                relative=chunk / "equation-enrichment" / "index.json",
                maximum_bytes=_MAX_ENRICHMENT_CHUNK_BYTES,
            )
            if index_path is None:
                detection_path: pathlib.Path = self._regular_file(
                    root=document_root,
                    relative=chunk / "equation-detection.json",
                    maximum_bytes=_MAX_ENRICHMENT_CHUNK_BYTES,
                )
                detection: dict[str, _JsonValue] = self._artifacts.read_json(
                    path=detection_path,
                    maximum_bytes=_MAX_ENRICHMENT_CHUNK_BYTES,
                )
                if detection.get("candidates") != []:
                    raise TranscriptProcessingMalformed
                continue
            recognition_path: pathlib.Path = self._regular_file(
                root=document_root,
                relative=chunk / "equation-enrichment" / "recognition.json",
                maximum_bytes=_MAX_ENRICHMENT_CHUNK_BYTES,
            )
            index: dict[str, _JsonValue] = self._artifacts.read_json(
                path=index_path, maximum_bytes=_MAX_ENRICHMENT_CHUNK_BYTES
            )
            recognition: dict[str, _JsonValue] = self._artifacts.read_json(
                path=recognition_path, maximum_bytes=_MAX_ENRICHMENT_CHUNK_BYTES
            )
            records: _JsonValue = index.get("records")
            proposals: _JsonValue = recognition.get("proposals")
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
                assembly_id: _JsonValue = proposal.get("assembly_id")
                recognition_status: _JsonValue = proposal.get("status")
                if (
                    not isinstance(assembly_id, str)
                    or not 1 <= len(assembly_id) <= 500
                    or not isinstance(recognition_status, str)
                    or recognition_status
                    not in {"proposed", "failed", "not_requested"}
                    or assembly_id in chunk_statuses
                ):
                    raise TranscriptProcessingMalformed
                chunk_statuses[assembly_id] = recognition_status
            # The producer numbers ALL records before filtering by tier.
            for ordinal, record in enumerate(records, start=1):
                if type(record) is not dict:
                    raise TranscriptProcessingMalformed
                assembly_id = record.get("assembly_id")
                tier: _JsonValue = record.get("tier")
                local_page: _JsonValue = record.get("page_index")
                if (
                    not isinstance(assembly_id, str)
                    or assembly_id in indexed_ids
                    or assembly_id not in chunk_statuses
                    or not isinstance(tier, str)
                    or tier not in {"primary", "auxiliary", "rejected"}
                    or type(local_page) is not int
                    or not 0 <= local_page < 10
                ):
                    raise TranscriptProcessingMalformed
                page_offset: int = (chunk_number - 1) * 10 + local_page
                if page_offset >= page_count:
                    raise TranscriptProcessingMalformed
                counts[page_offset][tier] += 1
                recognition_status = chunk_statuses[assembly_id]
                if recognition_status in {"failed", "not_requested"}:
                    counts[page_offset][recognition_status] += 1
                if tier == "primary":
                    if recognition_status != "proposed":
                        raise TranscriptProcessingMalformed
                    # Compare complete JSON values, not Python dict equality
                    # which silently equates true, 1 and 1.0 in nested fields.
                    primary_assemblies[page_offset][assembly_id] = (
                        _IndexedAssembly(
                            ordinal=ordinal,
                            record_json=json.dumps(obj=record, sort_keys=True),
                        )
                    )
                indexed_ids.add(assembly_id)
        aggregate: dict[str, int] = {
            key: sum(page[key] for page in counts)
            for key in (
                "primary",
                "auxiliary",
                "rejected",
                "failed",
                "not_requested",
            )
        }
        return _EquationEvidence(
            page_counts=tuple(
                models.TranscriptProcessingEquationCounts(**page)
                for page in counts
            ),
            primary=tuple(
                MappingProxyType(page) for page in primary_assemblies
            ),
            totals=MappingProxyType(aggregate),
        )

    def _structured_item_order(
        self,
        *,
        page: dict[str, _JsonValue],
        page_offset: int,
    ) -> dict[str, int]:
        """Index the owner reading order within a ten-page chunk.

        Parameters
        ----------
        page
            Validated page record in baseline order.
        page_offset
            Zero-based index within the whole document.

        Returns
        -------
        dict[str, int]
            Order index keyed by unique owner identity.

        Raises
        ------
        TranscriptProcessingMalformed
            The selected records disagree or exceed an admitted bound.
        """
        items: _JsonValue = page.get("structured_items")
        if type(items) is not list or len(items) > 100_000:
            raise TranscriptProcessingMalformed
        order_by_owner: dict[str, int] = {}
        for item in items:
            if type(item) is not dict:
                raise TranscriptProcessingMalformed
            owner_id: _JsonValue = item.get("source_object_id")
            order_index: _JsonValue = item.get("order_index")
            if (
                not isinstance(owner_id, str)
                or not 1 <= len(owner_id) <= 500
                or type(order_index) is not int
                or not 0 <= order_index <= 1_000_000
                or owner_id in order_by_owner
                or type(item.get("page_index")) is not int
                or item.get("page_index") != page_offset % 10
            ):
                raise TranscriptProcessingMalformed
            order_by_owner[owner_id] = order_index
        return order_by_owner

    def _project_equations(
        self,
        *,
        document_id: str,
        physical_page: int,
        raw_equations: object,
        order_by_owner: dict[str, int],
        expected_assemblies: Mapping[str, _IndexedAssembly],
    ) -> tuple[
        tuple[models.TranscriptProcessingEquationResponse, ...],
        tuple[_EnrichmentImageAsset, ...],
    ]:
        """Retain proposed primary assemblies in stable reading order.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.
        physical_page
            One-based page number independent of printed labels.
        raw_equations
            Owner assembly records for the selected page.
        order_by_owner
            Candidate IDs mapped to the page reading order.
        expected_assemblies
            Proposed primary records with their original chunk ordinals.

        Returns
        -------
        tuple
            Display proposals and matching private assets in the same
            order.

        Raises
        ------
        TranscriptProcessingMalformed
            The selected records disagree or exceed an admitted bound.
        """
        if (
            type(raw_equations) is not list
            or len(raw_equations) > _MAX_ENRICHMENT_ITEMS_PER_PAGE
        ):
            raise TranscriptProcessingMalformed
        chunk_number: int = (physical_page - 1) // 10 + 1
        local_page: int = (physical_page - 1) % 10
        projected: list[tuple[int, str, str, pathlib.Path, str]] = []
        seen_assemblies: set[str] = set()
        for raw in raw_equations:
            if type(raw) is not dict or set(raw) != {
                "owner_index_record",
                "evidence_path",
            }:
                raise TranscriptProcessingMalformed
            record: _JsonValue = raw.get("owner_index_record")
            relative_raw: _JsonValue = raw.get("evidence_path")
            if type(record) is not dict or not isinstance(relative_raw, str):
                raise TranscriptProcessingMalformed
            assembly_id: _JsonValue = record.get("assembly_id")
            candidate_ids: _JsonValue = record.get("candidate_ids")
            latex: _JsonValue = record.get("latex_proposal")
            expected_hash: _JsonValue = record.get("rendered_region_sha256")
            if (
                not isinstance(assembly_id, str)
                or assembly_id not in expected_assemblies
                or assembly_id in seen_assemblies
                or json.dumps(obj=record, sort_keys=True)
                != expected_assemblies[assembly_id].record_json
                or record.get("tier") != "primary"
                or type(record.get("page_index")) is not int
                or record.get("page_index") != local_page
                or type(candidate_ids) is not list
                or not candidate_ids
                or not all(isinstance(item, str) for item in candidate_ids)
                or not isinstance(latex, str)
                or not 1 <= len(latex) <= 2_048
                or not isinstance(expected_hash, str)
                or re.fullmatch(pattern=r"[0-9a-f]{64}", string=expected_hash)
                is None
            ):
                raise TranscriptProcessingMalformed
            orders: list[int] = [
                order_by_owner[candidate_id]
                for candidate_id in candidate_ids
                if candidate_id in order_by_owner
            ]
            ordinal: int = expected_assemblies[assembly_id].ordinal
            expected_path: str = (
                f"chunks/chunk-{chunk_number:03d}/equation-enrichment/"
                f"assembly-{ordinal:03d}.png"
            )
            relative: pathlib.Path = pathlib.Path(expected_path)
            if not orders or relative_raw != expected_path:
                raise TranscriptProcessingMalformed
            seen_assemblies.add(assembly_id)
            projected.append(
                (min(orders), assembly_id, latex, relative, expected_hash)
            )
        if seen_assemblies != expected_assemblies.keys():
            raise TranscriptProcessingMalformed
        projected.sort(key=lambda item: (item[0], item[1]))
        equations: list[models.TranscriptProcessingEquationResponse] = []
        assets: list[_EnrichmentImageAsset] = []
        base: str = (
            f"/transcript-processing/documents/{document_id}"
            f"/transcript/pages/{physical_page}/equations"
        )
        for position, (
            order_index,
            _,
            latex,
            relative,
            expected_hash,
        ) in enumerate(projected, 1):
            equation_id: str = f"equation-{position:03d}"
            equations.append(
                models.TranscriptProcessingEquationResponse(
                    equation_id=equation_id,
                    role=models.TranscriptProcessingEquationRole.PRIMARY,
                    status=models.TranscriptProcessingEquationStatus.PROPOSED,
                    latex=latex,
                    display_mode=(
                        models.TranscriptProcessingEquationDisplayMode.DISPLAY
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
        *,
        document_id: str,
        physical_page: int,
        raw_figures: object,
        order_by_owner: dict[str, int],
    ) -> tuple[
        tuple[models.TranscriptProcessingFigureResponse, ...],
        tuple[_EnrichmentImageAsset, ...],
    ]:
        """Order admitted figures and separate captions from other labels.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.
        physical_page
            One-based page number independent of printed labels.
        raw_figures
            Owner figure proposals for the selected page.
        order_by_owner
            Candidate IDs mapped to the page reading order.

        Returns
        -------
        tuple
            Display figures and matching private assets in the same order.

        Raises
        ------
        TranscriptProcessingMalformed
            The selected records disagree or exceed an admitted bound.
        """
        if (
            type(raw_figures) is not list
            or len(raw_figures) > _MAX_ENRICHMENT_ITEMS_PER_PAGE
        ):
            raise TranscriptProcessingMalformed
        chunk_number: int = (physical_page - 1) // 10 + 1
        local_page: int = (physical_page - 1) % 10
        projected: list[
            tuple[
                int,
                str,
                str,
                str | None,
                str | None,
                tuple[
                    models.TranscriptProcessingFigureAssociationResponse, ...
                ],
                pathlib.Path,
                str,
            ]
        ] = []
        seen_candidates: set[str] = set()
        for raw in raw_figures:
            if type(raw) is not dict:
                raise TranscriptProcessingMalformed
            if raw.keys() - {
                "label",
                "png_path",
                "caption_status",
                "associations",
                "owner_candidate",
                "owner_rendered_region",
            }:
                raise TranscriptProcessingMalformed
            candidate: _JsonValue = raw.get("owner_candidate")
            rendered: _JsonValue = raw.get("owner_rendered_region")
            relative_raw: _JsonValue = raw.get("png_path")
            associations_raw: _JsonValue = raw.get("associations")
            if (
                type(candidate) is not dict
                or type(rendered) is not dict
                or not isinstance(relative_raw, str)
                or type(associations_raw) is not list
                or len(associations_raw) > _MAX_ENRICHMENT_ITEMS_PER_PAGE
            ):
                raise TranscriptProcessingMalformed
            candidate_id: _JsonValue = candidate.get("candidate_id")
            status: _JsonValue = candidate.get("evidence_status")
            expected_hash: _JsonValue = rendered.get("content_sha256")
            label: _JsonValue = candidate.get("source_label")
            if (
                not isinstance(candidate_id, str)
                or candidate_id in seen_candidates
                or candidate_id not in order_by_owner
                or type(candidate.get("page_index")) is not int
                or candidate.get("page_index") != local_page
                or type(rendered.get("page_index")) is not int
                or rendered.get("page_index") != local_page
                or not isinstance(status, str)
                or status not in {"proposed", "ambiguous"}
                or rendered.get("media_type") != "image/png"
                or not isinstance(expected_hash, str)
                or re.fullmatch(pattern=r"[0-9a-f]{64}", string=expected_hash)
                is None
                or (label is not None and not isinstance(label, str))
            ):
                raise TranscriptProcessingMalformed
            associations: list[
                models.TranscriptProcessingFigureAssociationResponse
            ] = []
            caption: str | None = None
            for association in associations_raw:
                if type(association) is not dict:
                    raise TranscriptProcessingMalformed
                role_raw: _JsonValue = association.get("role")
                text: _JsonValue = association.get("text")
                try:
                    role: models.TranscriptProcessingFigureAssociationRole = (
                        models.TranscriptProcessingFigureAssociationRole(
                            str(role_raw).upper()
                        )
                    )
                except ValueError as error:
                    raise TranscriptProcessingMalformed from error
                if not isinstance(text, str) or not 1 <= len(text) <= 65_536:
                    raise TranscriptProcessingMalformed
                if (
                    role
                    is models.TranscriptProcessingFigureAssociationRole.CAPTION
                ):
                    if caption is not None:
                        raise TranscriptProcessingMalformed
                    caption = text
                associations.append(
                    models.TranscriptProcessingFigureAssociationResponse(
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
            relative: pathlib.Path = pathlib.Path(relative_raw)
            if (
                relative.is_absolute()
                or relative.as_posix()
                != (
                    f"chunks/chunk-{chunk_number:03d}/figures/"
                    + relative.parent.name
                    + "/candidate.png"
                )
                or re.fullmatch(
                    pattern=r"figure-[0-9]{3}", string=relative.parent.name
                )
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
        figures: list[models.TranscriptProcessingFigureResponse] = []
        assets: list[_EnrichmentImageAsset] = []
        base: str = (
            f"/transcript-processing/documents/{document_id}"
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
            figure_id: str = f"figure-{position:03d}"
            figures.append(
                models.TranscriptProcessingFigureResponse(
                    figure_id=figure_id,
                    status=models.TranscriptProcessingFigureStatus(
                        status.upper()
                    ),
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
        *,
        row: sqlite3.Row,
    ) -> pathlib.Path | None:
        """Resolve an optional enrichment directory by selected source stem.

        Parameters
        ----------
        row
            Selected owner row from the current queue snapshot.

        Returns
        -------
        Path | None
            Checked directory or None when there is no enrichment source.
        """
        configured: pathlib.Path | None = self._configuration.multimodal_root
        if configured is None:
            return None
        try:
            root: pathlib.Path = configured.resolve(strict=True)
        except OSError as error:
            raise TranscriptProcessingUnavailable from error
        if not root.is_dir():
            raise TranscriptProcessingUnavailable
        source_name: str = pathlib.PurePosixPath(
            str(row["source_relative_path"])
        ).name
        directory_name: str = pathlib.PurePosixPath(source_name).stem
        if (
            _MULTIMODAL_DOCUMENT_DIRECTORY.fullmatch(string=directory_name)
            is None
        ):
            raise TranscriptProcessingMalformed
        candidate: pathlib.Path = root / directory_name
        try:
            if candidate.is_symlink():
                raise TranscriptProcessingUnavailable
            if not candidate.exists():
                return None
            resolved: pathlib.Path = candidate.resolve(strict=True)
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
        *,
        availability: models.TranscriptProcessingEnrichmentAvailability,
        page_count: int,
    ) -> _EnrichmentProjection:
        """Preserve page alignment when enrichment is not yet available.

        Parameters
        ----------
        availability
            Non-final availability state shared by all pages.
        page_count
            Number of physical pages in the baseline document.

        Returns
        -------
        _EnrichmentProjection
            Empty page projections preserving physical page order.
        """
        response: models.TranscriptProcessingPageEnrichmentResponse = (
            models.TranscriptProcessingPageEnrichmentResponse(
                availability=availability,
                equation_counts=None,
                equations=(),
                figure_count=None,
                figures=(),
            )
        )
        page: _EnrichmentPageProjection = _EnrichmentPageProjection(
            response=response,
            equation_assets=(),
            figure_assets=(),
        )
        return _EnrichmentProjection(pages=(page,) * page_count)

    def _optional_regular_file(
        self,
        *,
        root: pathlib.Path,
        relative: pathlib.Path,
        maximum_bytes: int,
    ) -> pathlib.Path | None:
        """Distinguish an absent optional artifact from an invalid file.

        Parameters
        ----------
        root
            Resolved directory authorized by the application.
        relative
            Owner-relative path below the selected root.
        maximum_bytes
            Inclusive upper bound on the regular file size in bytes.

        Returns
        -------
        Path | None
            Checked path, or None if the artifact has not been produced.

        Raises
        ------
        TranscriptProcessingUnavailable
            The configured input cannot be read safely.
        """
        if relative.is_absolute() or ".." in relative.parts:
            raise TranscriptProcessingMalformed
        candidate: pathlib.Path = root / relative
        if candidate.is_symlink():
            raise TranscriptProcessingUnavailable
        if not candidate.exists():
            return None
        return self._regular_file(
            root=root,
            relative=relative,
            maximum_bytes=maximum_bytes,
        )

    def _native_text(
        self,
        *,
        source_sha256: str,
        physical_page: int,
        status_row: sqlite3.Row,
    ) -> str:
        """Verify the selected native text against the queued evidence.

        Parameters
        ----------
        source_sha256
            Internal source key selected by the queue, not a URL
            parameter.
        physical_page
            One-based page number independent of printed labels.
        status_row
            Queue evidence including the expected native text digest.

        Returns
        -------
        str
            Native text with verified identity, label, digest and byte count.

        Raises
        ------
        TranscriptProcessingMalformed
            The selected records disagree or exceed an admitted bound.
        """
        corpus_root, _ = self._roots()
        transcript_path: pathlib.Path = self._regular_file(
            root=corpus_root,
            relative=pathlib.Path(source_sha256) / "transcript.json",
            maximum_bytes=_MAX_TRANSCRIPT_BYTES,
        )
        payload: dict[str, _JsonValue] = self._artifacts.read_json(
            path=transcript_path, maximum_bytes=_MAX_TRANSCRIPT_BYTES
        )
        pages: _JsonValue = payload.get("pages")
        if (
            payload.get("source_sha256") != source_sha256
            or type(pages) is not list
            or len(pages) < physical_page
        ):
            raise TranscriptProcessingMalformed
        page: _JsonValue = pages[physical_page - 1]
        if type(page) is not dict:
            raise TranscriptProcessingMalformed
        text: _JsonValue = page.get("text")
        if (
            type(page.get("physical_page_number")) is not int
            or page.get("physical_page_number") != physical_page
            or page.get("page_id") != status_row["page_id"]
            or page.get("printed_page_label")
            != status_row["printed_page_label"]
            or not isinstance(text, str)
            or hashlib.sha256(text.encode()).hexdigest()
            != status_row["native_text_sha256"]
            or len(text.encode()) != status_row["native_text_utf8_bytes"]
        ):
            raise TranscriptProcessingMalformed
        return text

    def _composed_text(
        self,
        *,
        source_sha256: str,
        physical_page: int,
        row: sqlite3.Row,
    ) -> str | None:
        """Check the page output against the recorded resolution result.

        Parameters
        ----------
        source_sha256
            Internal source key selected by the queue, not a URL
            parameter.
        physical_page
            One-based page number independent of printed labels.
        row
            Selected owner row from the current queue snapshot.

        Returns
        -------
        str | None
            Verified resolved text, or None for an unresolved page.

        Raises
        ------
        TranscriptProcessingMalformed
            The selected records disagree or exceed an admitted bound.
        """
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
        output_directory: pathlib.Path = pathlib.Path(
            "objects",
            source_sha256[:2],
            source_sha256,
            "pages",
            f"page-{physical_page:04d}",
        )
        if row["output_relative_path"] != output_directory.as_posix():
            raise TranscriptProcessingMalformed
        composed_path: pathlib.Path = self._regular_file(
            root=resolution_root,
            relative=output_directory / "composed.json",
            maximum_bytes=_MAX_COMPOSED_PAGE_BYTES,
        )
        payload: dict[str, _JsonValue] = self._artifacts.read_json(
            path=composed_path, maximum_bytes=_MAX_COMPOSED_PAGE_BYTES
        )
        text: object = payload.get("composed_text")
        if (
            not isinstance(text, str)
            or payload.get("source_sha256") != source_sha256
            or type(payload.get("page_index")) is not int
            or payload.get("page_index") != physical_page - 1
            or payload.get("page_id") != row["page_id"]
            or payload.get("chosen_source") != row["chosen_source"]
            or hashlib.sha256(text.encode()).hexdigest()
            != row["composed_text_sha256"]
        ):
            raise TranscriptProcessingMalformed
        return text

    def _validate_selected_pages(
        self, *, connection: sqlite3.Connection
    ) -> None:
        """Check each selection and raw page before deriving any summaries.

        Left joins retain an incomplete selection as a row with missing
        fields. Only an empty queue produces no rows. A document needs one
        or more deficient pages, not a row for every ordinary page.

        Parameters
        ----------
        connection
            Active read transaction for this snapshot.

        Raises
        ------
        TranscriptProcessingMalformed
            The selected records disagree or exceed an admitted bound.
        """
        rows: sqlite3.Cursor = connection.execute(
            """
            SELECT q.priority, d.page_count, p.page_index,
                   p.updated_unix_seconds, p.status, p.chosen_source,
                   p.composed_text_sha256,
                   p.output_relative_path, p.error_code
            FROM run_queue AS q
            LEFT JOIN documents AS d ON d.source_sha256 = q.source_sha256
            LEFT JOIN pages AS p ON p.source_sha256 = q.source_sha256
            """
        )
        for position, row in enumerate(rows, start=1):
            priority: _SqliteValue = row["priority"]
            page_count: _SqliteValue = row["page_count"]
            page_index: _SqliteValue = row["page_index"]
            updated: _SqliteValue = row["updated_unix_seconds"]
            if (
                position > 1_000_000
                or type(priority) is not int
                or not 1 <= priority <= 10_000
                or type(page_count) is not int
                or type(page_index) is not int
                or not 0 <= page_index < page_count
                or type(updated) is not int
                or not _MIN_UTC_SECOND <= updated <= _MAX_UTC_SECOND
            ):
                raise TranscriptProcessingMalformed
            self._validate_one_page_state(row=row)

    def _validate_one_page_state(self, *, row: sqlite3.Row) -> None:
        """Require source, output and failure fields appropriate to the state.

        Parameters
        ----------
        row
            Selected owner row from the current queue snapshot.

        Raises
        ------
        TranscriptProcessingMalformed
            The selected records disagree or exceed an admitted bound.
        """
        page_status: str = row["status"]
        chosen_source: str | None = row["chosen_source"]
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
        """Probe the existing worker lock without creating a lock file.

        Returns
        -------
        bool
            Whether another worker holds the exclusive run lock.

        Raises
        ------
        TranscriptProcessingUnavailable
            The configured input cannot be read safely.
        """
        _, resolution_root = self._roots()
        lock_path: pathlib.Path = resolution_root / "run.lock"
        if lock_path.is_symlink():
            raise TranscriptProcessingUnavailable
        try:
            with lock_path.open(mode="rb") as stream:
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

    @contextlib.contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        """Open a query-only transaction and close it on every exit path.

        Yields
        ------
        sqlite3.Connection
            Read-only status connection valid inside the context only.

        Raises
        ------
        TranscriptProcessingUnavailable
            The configured input cannot be read safely.
        """
        _, resolution_root = self._roots()
        database: pathlib.Path = self._regular_file(
            root=resolution_root,
            relative=pathlib.Path("status.sqlite3"),
            maximum_bytes=_MAX_DATABASE_BYTES,
        )
        try:
            connection: sqlite3.Connection = sqlite3.connect(
                database=f"{database.as_uri()}?mode=ro",
                uri=True,
                timeout=2,
            )
        except sqlite3.Error as error:
            raise TranscriptProcessingUnavailable from error
        with contextlib.closing(connection):
            try:
                connection.row_factory = sqlite3.Row
                connection.execute("PRAGMA query_only = ON")
                connection.execute("BEGIN")
            except sqlite3.Error as error:
                raise TranscriptProcessingUnavailable from error
            yield connection

    def _roots(self) -> tuple[pathlib.Path, pathlib.Path]:
        """Resolve only the two explicitly selected required directories.

        Returns
        -------
        tuple[Path, Path]
            Corpus directory followed by the resolution directory.

        Raises
        ------
        TranscriptProcessingUnavailable
            The configured input cannot be read safely.
        """
        corpus: pathlib.Path | None = self._configuration.corpus_root
        resolution: pathlib.Path | None = self._configuration.resolution_root
        if corpus is None or resolution is None:
            raise TranscriptProcessingUnavailable
        try:
            corpus_root: pathlib.Path = corpus.resolve(strict=True)
            resolution_root: pathlib.Path = resolution.resolve(strict=True)
        except OSError as error:
            raise TranscriptProcessingUnavailable from error
        if not corpus_root.is_dir() or not resolution_root.is_dir():
            raise TranscriptProcessingUnavailable
        return corpus_root, resolution_root

    def _regular_file(
        self,
        *,
        root: pathlib.Path,
        relative: pathlib.Path,
        maximum_bytes: int,
    ) -> pathlib.Path:
        """Check containment, file kind and size before opening an artifact.

        Parameters
        ----------
        root
            Resolved directory authorized by the application.
        relative
            Owner-relative path below the selected root.
        maximum_bytes
            Inclusive upper bound on the regular file size in bytes.

        Returns
        -------
        Path
            Regular file beneath the root with no symlink traversal.

        Raises
        ------
        TranscriptProcessingUnavailable
            The configured input cannot be read safely.
        """
        if relative.is_absolute() or ".." in relative.parts:
            raise TranscriptProcessingMalformed
        candidate: pathlib.Path = root / relative
        current: pathlib.Path = root
        try:
            for part in relative.parts:
                current = current / part
                if current.is_symlink():
                    raise TranscriptProcessingUnavailable
            resolved: pathlib.Path = candidate.resolve(strict=True)
            resolved.relative_to(root)
            stat: os.stat_result = resolved.stat()
        except (FileNotFoundError, ValueError) as error:
            raise TranscriptProcessingUnavailable from error
        except OSError as error:
            raise TranscriptProcessingUnavailable from error
        if not resolved.is_file() or not 0 < stat.st_size <= maximum_bytes:
            raise TranscriptProcessingUnavailable
        return resolved

    def _document_status(
        self,
        *,
        complete: int,
        running: int,
        failed: int,
        pending: int,
    ) -> models.TranscriptProcessingDocumentStatus:
        """Classify a document from the partition of deficient pages.

        Parameters
        ----------
        complete
            Number of successfully resolved pages.
        running
            Number of pages with work in progress.
        failed
            Number of failed pages.
        pending
            Number of pages awaiting resolution.

        Returns
        -------
        TranscriptProcessingDocumentStatus
            Completion, failure, pending or running state.
        """
        if not running and not failed and not pending:
            return models.TranscriptProcessingDocumentStatus.COMPLETE
        if failed and not running and not pending:
            return models.TranscriptProcessingDocumentStatus.FAILED
        if running or complete or failed:
            return models.TranscriptProcessingDocumentStatus.RUNNING
        return models.TranscriptProcessingDocumentStatus.PENDING

    def _page_status(
        self, *, value: str
    ) -> models.TranscriptProcessingDocumentStatus:
        """Translate a validated queue state to its display label.

        Parameters
        ----------
        value
            Validated status label stored by the processing owner.

        Returns
        -------
        TranscriptProcessingDocumentStatus
            Corresponding display state for this page.
        """
        return {
            "pending": models.TranscriptProcessingDocumentStatus.PENDING,
            "running": models.TranscriptProcessingDocumentStatus.RUNNING,
            "succeeded": models.TranscriptProcessingDocumentStatus.COMPLETE,
            "failed": models.TranscriptProcessingDocumentStatus.FAILED,
        }[value]

    def _document_id(self, *, queue_position: int) -> str:
        """Encode a one-based run position without exposing a content hash.

        Parameters
        ----------
        queue_position
            One-based position in the selected queue.

        Returns
        -------
        str
            Short canonical ID scoped to the selected run.

        Raises
        ------
        TranscriptProcessingMalformed
            The selected records disagree or exceed an admitted bound.
        """
        if not 1 <= queue_position <= 10_000:
            raise TranscriptProcessingMalformed
        return f"doc-{queue_position:02d}"

    def _queue_position(self, *, document_id: str) -> int:
        """Reject aliases so only canonical run IDs can select documents.

        Parameters
        ----------
        document_id
            Short document identity in the selected owner scope.

        Returns
        -------
        int
            Validated queue position, never a path or content digest.

        Raises
        ------
        TranscriptProcessingNotFound
            The ID is not a canonical queue position.
        """
        if not document_id.startswith("doc-"):
            raise TranscriptProcessingNotFound
        try:
            queue_position: int = int(document_id.removeprefix("doc-"))
        except ValueError as error:
            raise TranscriptProcessingNotFound from error
        if (
            not 1 <= queue_position <= 10_000
            or self._document_id(queue_position=queue_position) != document_id
        ):
            raise TranscriptProcessingNotFound
        return queue_position

    def _run_id(self, *, started_unix_seconds: int) -> boundary.OpaqueId:
        """Derive a display identity at UTC second precision.

        Parameters
        ----------
        started_unix_seconds
            Earliest current page update, in seconds since the Unix epoch.

        Returns
        -------
        OpaqueId
            Mutable display label, never a stable key for storing evidence.
        """
        started: dt.datetime = dt.datetime.fromtimestamp(
            timestamp=started_unix_seconds, tz=dt.UTC
        )
        return boundary.OpaqueId(value=started.strftime("run-%Y%m%dT%H%M%SZ"))

    def _utc_timestamp(self, *, unix_seconds: int) -> str:
        """Render a queue timestamp in UTC with a trailing Z.

        Parameters
        ----------
        unix_seconds
            Time in seconds since the Unix epoch.

        Returns
        -------
        str
            UTC timestamp at one-second precision.
        """
        return (
            dt.datetime.fromtimestamp(timestamp=unix_seconds, tz=dt.UTC)
            .isoformat()
            .replace("+00:00", "Z")
        )
