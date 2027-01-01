"""Exercise the seven processing GETs through the application boundary.

Routine software verification only. The queue and artifacts are synthetic
inputs from API archive 134144e with fixed timestamps. PNG/PDF sentinels test
response selection and integrity, not rendering or scientific correctness.
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import pathlib
import sqlite3
from collections.abc import Callable

import fastapi.testclient as testclient
import httpx2
import projectkoios.api.app as application
import projectkoios.api.config as config
import projectkoios.ingestion.json.canonical as canonical
import projectkoios.ingestion.json.value as values
import projectkoios.ingestion.models as ingestion
import projectkoios.ingestion.pdf.adapters.pymupdf.rendering as rendering
import projectkoios.ingestion.pdf.models as pdf_models
import pymupdf
import pytest
import starlette.responses as responses
import starlette.types as asgi

_PDF_DIGEST: str = (
    "14bcd090baf31edba64e9cbd8cdfc15f943344aa72cb3675ad8e91bfcbce03ad"
)
_ACTIVE_RUN: str = "/transcript-processing/runs/active"
_DOCUMENT: str = "/transcript-processing/documents/doc-01"
_FIGURE: str = (
    "multimodal/example/chunks/chunk-001/figures/figure-001/candidate.png"
)
_EQUATION: str = (
    "multimodal/example/chunks/chunk-001/equation-enrichment/assembly-002.png"
)


@pytest.mark.usefixtures("isolated_api_environment")
class TestTranscriptProcessing:
    """Verify scoped reads with a real temporary SQLite queue and files."""

    @pytest.fixture
    def client(
        self,
        *,
        tmp_path: pathlib.Path,
        repository_root: pathlib.Path,
        isolated_control_configuration: config.ProjectKoiosAppConfiguration,
    ) -> testclient.TestClient:
        """Create a completed three-page run, isolated for each test.

        Parameters
        ----------
        tmp_path
            Disposable owner roots; mutation tests change only this copy.
        repository_root
            Active checkout containing the fixed input records.
        isolated_control_configuration
            No unrelated databases, secrets or ambient document roots.

        Returns
        -------
        TestClient
            CONTROL application reading real files, without a running worker.
        """
        resources: pathlib.Path = (
            repository_root
            / "tests/projectkoios/api/routers/resources/transcript-processing"
        )
        records: dict[str, object] = json.loads(
            s=(resources / "artifacts.json").read_text(encoding="utf-8")
        )
        for relative, record in records.items():
            target: pathlib.Path = tmp_path / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(data=json.dumps(obj=record), encoding="utf-8")
        # Only pages 1 and 3 were deficient. Page 2 belongs in the transcript
        # but must not be selectable through the evidence endpoint.
        with contextlib.closing(
            sqlite3.connect(database=tmp_path / "resolution/status.sqlite3")
        ) as connection:
            connection.executescript(
                (resources / "queue.sql").read_text(encoding="utf-8")
            )
        pdf: pathlib.Path = tmp_path / "corpus" / _PDF_DIGEST / "document.pdf"
        pdf.write_bytes(data=b"%PDF-1.4\n%%EOF\n")
        (tmp_path / _FIGURE).parent.mkdir(parents=True)
        (tmp_path / _FIGURE).write_bytes(
            data=b"\x89PNG\r\n\x1a\nsynthetic-figure"
        )
        (tmp_path / _EQUATION).write_bytes(
            data=b"\x89PNG\r\n\x1a\nsynthetic-equation"
        )
        return testclient.TestClient(
            app=application.ProjectKoiosApp.create_app(
                configuration=dataclasses.replace(
                    isolated_control_configuration,
                    reference_page_resolution=config.ReferencePageResolutionConfiguration(
                        corpus_root=tmp_path / "corpus",
                        resolution_root=tmp_path / "resolution",
                        multimodal_root=tmp_path / "multimodal",
                    ),
                )
            )
        )

    def test__processing__queue_and_page_evidence(
        self, *, client: testclient.TestClient
    ) -> None:
        """Check selected run identity and native versus composed page text.

        Parameters
        ----------
        client
            Completed queue with deliberately different native and composed
            first-page content. An ordinary page has no evidence row.
        """
        active: httpx2.Response = client.get(
            url="/transcript-processing/runs/active"
        )
        assert active.status_code == 200
        assert active.json()["selected_documents"][0]["transcript_href"] == (
            f"{_DOCUMENT}/transcript"
        )
        assert _PDF_DIGEST not in active.text
        evidence: httpx2.Response = client.get(
            url=f"{_DOCUMENT}/pages/1/evidence"
        )
        assert evidence.status_code == 200
        assert evidence.json() == {
            "document_id": "doc-01",
            "physical_page": 1,
            "printed_page_label": "i",
            "status": "COMPLETE",
            "chosen_source": "native",
            "native_text": "native first page",
            "composed_text": "composed first page",
        }
        assert (
            client.get(url=f"{_DOCUMENT}/pages/2/evidence").status_code == 404
        )

    @pytest.fixture
    def selected_pair(
        self, *, client: testclient.TestClient, tmp_path: pathlib.Path
    ) -> testclient.TestClient:
        """Add a second selected document with one failure and one active page.

        Parameters
        ----------
        client, tmp_path
            Real application over the synthetic first selection. Page indices
            0 and 2 distinguish physical position from deficient-page rank.

        Returns
        -------
        TestClient
            The same client, reading the committed two-document queue.
        """
        with contextlib.closing(
            sqlite3.connect(database=tmp_path / "resolution/status.sqlite3")
        ) as connection:
            connection.executescript(
                """
                INSERT INTO documents VALUES (
                    lower(hex(zeroblob(32))), 15, 'source-2', 'transcript-2', 3
                );
                INSERT INTO run_queue VALUES (
                    lower(hex(zeroblob(32))), 2, 'books/second.pdf'
                );
                INSERT INTO pages
                SELECT lower(hex(zeroblob(32))), page_index, page_id,
                       printed_page_label, native_text_sha256,
                       native_text_utf8_bytes, native_text_characters,
                       CASE page_index WHEN 0 THEN 'failed' ELSE 'running' END,
                       1, NULL, NULL, NULL,
                       CASE page_index WHEN 0 THEN 'ocr-failed' END,
                       updated_unix_seconds + 10
                FROM pages WHERE source_sha256 != lower(hex(zeroblob(32)));
                """
            )
        return client

    def test__active_run__selection_controls_every_summary(
        self, *, selected_pair: testclient.TestClient, tmp_path: pathlib.Path
    ) -> None:
        """Reconcile ordered counts, current position and recent failures.

        Parameters
        ----------
        selected_pair, tmp_path
            Only the second document contributes running and failed work.
            Deselecting it leaves its raw records in place, but no contribution
            to totals, timestamps or worker details. No worker is launched.
        """
        active: httpx2.Response = selected_pair.get(url=_ACTIVE_RUN)
        assert active.status_code == 200
        assert [
            (row["document_id"], row["deficient_pages"])
            for row in active.json()["selected_documents"]
        ] == [
            (
                "doc-01",
                {
                    "total": 2,
                    "complete": 2,
                    "running": 0,
                    "failed": 0,
                    "pending": 0,
                },
            ),
            (
                "doc-02",
                {
                    "total": 2,
                    "complete": 0,
                    "running": 1,
                    "failed": 1,
                    "pending": 0,
                },
            ),
        ]
        assert active.json()["current"] == {
            "document_id": "doc-02",
            "physical_page": 3,
            "deficient_page_position": 2,
        }
        assert active.json()["recent_failures"] == [
            {
                "failure_id": "failure-02-000001",
                "document_id": "doc-02",
                "physical_page": 1,
                "code": "ocr-failed",
                "display_message": "Page resolution failed (ocr-failed).",
                "occurred_at_utc": "2023-11-14T22:13:30Z",
            }
        ]
        assert active.json()["updated_at_utc"] == "2023-11-14T22:13:32Z"
        with contextlib.closing(
            sqlite3.connect(database=tmp_path / "resolution/status.sqlite3")
        ) as connection:
            connection.execute("DELETE FROM run_queue WHERE priority=2")
            connection.commit()
        remaining: httpx2.Response = selected_pair.get(url=_ACTIVE_RUN)
        assert remaining.status_code == 200
        assert (
            remaining.json()["selected_documents"]
            == active.json()["selected_documents"][:1]
        )
        assert remaining.json()["current"] is None
        assert remaining.json()["recent_failures"] == []
        assert remaining.json()["updated_at_utc"] == "2023-11-14T22:13:22Z"

    @pytest.mark.parametrize(
        "mutation",
        [
            pytest.param("DELETE FROM documents", id="no-document-rows"),
            pytest.param("DELETE FROM pages", id="no-page-rows"),
            pytest.param(
                "DELETE FROM pages "
                "WHERE source_sha256=lower(hex(zeroblob(32)))",
                id="missing-trailing-pages",
            ),
            pytest.param(
                "DELETE FROM documents "
                "WHERE source_sha256=lower(hex(zeroblob(32)));"
                "DELETE FROM pages WHERE status='running'",
                id="failure-outside-aggregate",
            ),
            pytest.param(
                "UPDATE pages SET page_index=3 WHERE status='running'",
                id="current-outside-document",
            ),
        ],
    )
    def test__active_run__rejects_incomplete_selection(
        self,
        *,
        selected_pair: testclient.TestClient,
        tmp_path: pathlib.Path,
        mutation: str,
    ) -> None:
        """Never omit a broken selection, even at the end of the queue.

        Parameters
        ----------
        selected_pair, tmp_path
            Independently populated document, selection and page tables.
        mutation
            Remove required evidence or invalidate a physical position while
            leaving both selections intact. Neither 404 nor partial 200 is safe.
        """
        with contextlib.closing(
            sqlite3.connect(database=tmp_path / "resolution/status.sqlite3")
        ) as connection:
            connection.executescript(mutation)
        self._assert_malformed(response=selected_pair.get(url=_ACTIVE_RUN))

    def test__active_run__empty_queue_is_not_malformed(
        self, *, client: testclient.TestClient, tmp_path: pathlib.Path
    ) -> None:
        """Return not found only when no document was selected.

        Parameters
        ----------
        client, tmp_path
            Leave unselected documents and pages in the backing database.
        """
        with contextlib.closing(
            sqlite3.connect(database=tmp_path / "resolution/status.sqlite3")
        ) as connection:
            connection.execute("DELETE FROM run_queue")
            connection.commit()
        response: httpx2.Response = client.get(url=_ACTIVE_RUN)
        assert response.status_code == 404
        assert response.json() == {
            "detail": "active transcript processing run was not found"
        }

    @pytest.mark.parametrize(
        "seconds",
        [
            pytest.param(9_223_372_036_854_775_807, id="sqlite-maximum"),
            pytest.param(-9_223_372_036_854_775_808, id="sqlite-minimum"),
            pytest.param(253_402_300_800, id="after-year-9999"),
            pytest.param(-62_135_596_801, id="before-year-0001"),
            pytest.param(1_700_000_001.5, id="fractional-interior-update"),
            pytest.param(float("inf"), id="nonfinite-real"),
            pytest.param(b"1700000001", id="integer-looking-blob"),
        ],
    )
    def test__active_run__validates_every_raw_update(
        self,
        *,
        client: testclient.TestClient,
        tmp_path: pathlib.Path,
        seconds: int | float | bytes,
    ) -> None:
        """Reject unrepresentable or non-integer times before SQL aggregation.

        Parameters
        ----------
        client, tmp_path
            Insert a third deficient page between the two existing positions.
            Its fractional time lies strictly between the valid MIN and MAX,
            so checking only those endpoints cannot catch the substitution.
        seconds
            SQLite values that must not be cast, truncated or leaked in a 500.
        """
        with contextlib.closing(
            sqlite3.connect(database=tmp_path / "resolution/status.sqlite3")
        ) as connection:
            connection.execute(
                """
                INSERT INTO pages
                SELECT source_sha256, 1, 'page-2', 'ii', native_text_sha256,
                       native_text_utf8_bytes, native_text_characters,
                       'pending', 0, NULL, NULL, NULL, NULL, ?
                FROM pages WHERE page_index=0
                """,
                (seconds,),
            )
            connection.commit()
        self._assert_malformed(response=client.get(url=_ACTIVE_RUN))

    @pytest.mark.parametrize(
        "seconds, expected",
        [
            pytest.param(
                -62_135_596_800, "0001-01-01T00:00:00Z", id="first-second"
            ),
            pytest.param(0, "1970-01-01T00:00:00Z", id="epoch"),
            pytest.param(
                253_402_300_799, "9999-12-31T23:59:59Z", id="last-second"
            ),
        ],
    )
    def test__active_run__accepts_representable_updates(
        self,
        *,
        client: testclient.TestClient,
        tmp_path: pathlib.Path,
        seconds: int,
        expected: str,
    ) -> None:
        """Keep exact integer UTC seconds including both calendar endpoints.

        Parameters
        ----------
        client, tmp_path
            Equal updates on a completed queue keep duration independent of
            wall-clock time and within the response's separate duration cap.
        seconds, expected
            Fixed Unix seconds and independent Gregorian UTC expectations.
        """
        with contextlib.closing(
            sqlite3.connect(database=tmp_path / "resolution/status.sqlite3")
        ) as connection:
            connection.execute(
                "UPDATE pages SET updated_unix_seconds=?", (seconds,)
            )
            connection.commit()
        response: httpx2.Response = client.get(url=_ACTIVE_RUN)
        assert response.status_code == 200
        assert response.json()["started_at_utc"] == expected
        assert response.json()["updated_at_utc"] == expected
        assert response.json()["elapsed_seconds"] == 0

    def test__processing__legacy_clock_tracks_earliest_remaining_update(
        self, *, client: testclient.TestClient, tmp_path: pathlib.Path
    ) -> None:
        """Characterize, not guarantee, the legacy queue's mutable run label.

        Parameters
        ----------
        client, tmp_path
            The two rows start at Unix seconds 1700000000 and 1700000002.
            Move only the oldest update past the other, without changing the
            selection. There is no run identifier or creation timestamp in
            this schema. Consumers must not cache by the display label.
        """
        url: str = "/transcript-processing/runs/active"
        before: httpx2.Response = client.get(url=url)
        with contextlib.closing(
            sqlite3.connect(database=tmp_path / "resolution/status.sqlite3")
        ) as connection:
            connection.execute(
                "UPDATE pages SET updated_unix_seconds=1700000005 "
                "WHERE page_index=0"
            )
            connection.commit()
        after: httpx2.Response = client.get(url=url)
        assert before.status_code == after.status_code == 200
        assert before.json()["run_id"] == "run-20231114T221320Z"
        assert after.json()["run_id"] == "run-20231114T221322Z"
        assert before.json()["started_at_utc"] == "2023-11-14T22:13:20Z"
        assert after.json()["started_at_utc"] == "2023-11-14T22:13:22Z"
        assert before.json()["elapsed_seconds"] == 2
        assert after.json()["elapsed_seconds"] == 3
        for response in (before, after):
            assert (
                response.json()["selected_documents"][0]["document_id"]
                == "doc-01"
            )

    def test__processing__owner_metadata_stays_private(
        self,
        *,
        client: testclient.TestClient,
        tmp_path: pathlib.Path,
    ) -> None:
        """Allow real optional workflow fields without exposing their values.

        Parameters
        ----------
        client, tmp_path
            The pinned reading workflows consume composition IDs in addition
            to the simplified queue fixture. The enrichment writer also emits
            book, limitations and progress diagnostics that are not HTTP data.
        """
        baseline: pathlib.Path = (
            tmp_path
            / "resolution/objects/14"
            / _PDF_DIGEST
            / "composed-transcript.json"
        )
        composed = json.loads(s=baseline.read_text(encoding="utf-8"))
        composed["composed_transcript_id"] = "private-transcript"
        composed["pages"][2]["composition_id"] = "private-composition"
        baseline.write_text(data=json.dumps(obj=composed), encoding="utf-8")
        root: pathlib.Path = tmp_path / "multimodal/example"
        enriched: pathlib.Path = root / "enriched-transcript.json"
        artifact = json.loads(s=enriched.read_text(encoding="utf-8"))
        artifact.update(
            book="private-title", limitations=["private-limitation"]
        )
        artifact["pages"][0]["figures"][0]["label"] = "private-label"
        enriched.write_text(data=json.dumps(obj=artifact), encoding="utf-8")
        progress: pathlib.Path = root / "progress.json"
        metadata = json.loads(s=progress.read_text(encoding="utf-8"))
        metadata.update(
            book="private-title",
            detector_chunks={},
            equation_chunks={},
            candidate_totals={},
            candidate_states={},
            updated="private-time",
        )
        metadata["artifacts"].update(
            root="private-root", database="status.sqlite3"
        )
        progress.write_text(data=json.dumps(obj=metadata), encoding="utf-8")
        response: httpx2.Response = client.get(url=f"{_DOCUMENT}/transcript")
        assert response.status_code == 200
        assert (
            response.json()["pages"][2]["enrichment"]["availability"]
            == "AVAILABLE"
        )
        assert "private-" not in response.text

    def test__processing__page_selection(
        self, *, client: testclient.TestClient
    ) -> None:
        """Require physical ordering and page-scoped primary proposals.

        Parameters
        ----------
        client
            Synthetic transcript with ordinary page 2 and enriched page 3.
            Neither a query match nor an equation denotes human acceptance.
        """
        window: httpx2.Response = client.get(
            url=f"{_DOCUMENT}/transcript?query=ORDINARY&limit=1"
        )
        assert window.status_code == 200
        assert window.json()["matching_pages"] == 1
        assert window.json()["pages"][0]["physical_page"] == 2
        page: httpx2.Response = client.get(
            url=f"{_DOCUMENT}/transcript/pages/3"
        )
        assert page.status_code == 200
        assert page.json()["review_status"] == "AUTOMATED_UNREVIEWED"
        assert page.json()["enrichment"]["equations"] == [
            {
                "equation_id": "equation-001",
                "role": "PRIMARY",
                "status": "PROPOSED",
                "latex": "E = mc^2",
                "display_mode": "DISPLAY",
                "order_index": 7,
                "image_href": (
                    f"{_DOCUMENT}/transcript/pages/3/equations/equation-001/image"
                ),
            }
        ]
        assert "auxiliary-owner" not in page.text
        assert "rejected-owner" not in page.text

    @pytest.mark.parametrize(
        ("suffix", "media", "expected"),
        [
            pytest.param(
                "source", "application/pdf", b"%PDF-1.4\n%%EOF\n", id="pdf"
            ),
            pytest.param(
                "transcript/pages/1/figures/figure-001/image",
                "image/png",
                b"\x89PNG\r\n\x1a\nsynthetic-figure",
                id="figure",
            ),
            pytest.param(
                "transcript/pages/3/equations/equation-001/image",
                "image/png",
                b"\x89PNG\r\n\x1a\nsynthetic-equation",
                id="equation",
            ),
        ],
    )
    def test__processing__inline_media(
        self,
        *,
        client: testclient.TestClient,
        suffix: str,
        media: str,
        expected: bytes,
    ) -> None:
        """Require the selected bytes and inline non-sniffable response.

        Parameters
        ----------
        client, suffix
            Completed run and opaque route beneath the selected document.
        media, expected
            Contract media type and distinct synthetic sentinel bytes.
        """
        response: httpx2.Response = client.get(url=f"{_DOCUMENT}/{suffix}")
        assert response.status_code == 200
        assert response.content == expected
        assert response.headers["content-type"] == media
        assert response.headers["content-disposition"] == "inline"
        assert response.headers["x-content-type-options"] == "nosniff"

    def _assert_malformed(self, *, response: httpx2.Response) -> None:
        """Require the fixed owner error, not private diagnostics.

        Parameters
        ----------
        response
            Result of one request against a deliberately inconsistent run.
        """
        assert response.status_code == 502
        assert response.json() == {
            "detail": (
                "transcript processing owner returned an invalid projection"
            )
        }

    def test__source__enforces_metadata_budget_at_read(
        self,
        *,
        client: testclient.TestClient,
        tmp_path: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Keep the 100,000 byte source metadata cap after path selection.

        Parameters
        ----------
        client, tmp_path
            Real reader and temporary artifact. JSON whitespace preserves
            every semantic field, leaving only the size over budget.
        monkeypatch
            Grow the file after checking its kind, before decoding.
        """
        metadata: pathlib.Path = (
            tmp_path / "corpus" / _PDF_DIGEST / "source.json"
        )
        is_file = pathlib.Path.is_file

        def grow_after_check(
            path: pathlib.Path, *, follow_symlinks: bool = True
        ) -> bool:
            """Interleave one write after the real regular-file check.

            Parameters
            ----------
            path, follow_symlinks
                Original pathlib arguments; change only the synthetic metadata.

            Returns
            -------
            bool
                File type observed before the growth.
            """
            regular: bool = is_file(path, follow_symlinks=follow_symlinks)
            if path == metadata:
                metadata.write_bytes(data=metadata.read_bytes().ljust(100_001))
            return regular

        monkeypatch.setattr(
            target=pathlib.Path, name="is_file", value=grow_after_check
        )
        response: httpx2.Response = client.get(url=f"{_DOCUMENT}/source")
        assert metadata.stat().st_size == 100_001
        self._assert_malformed(response=response)

    def test__source__rejects_same_size_replacement(
        self, *, client: testclient.TestClient, tmp_path: pathlib.Path
    ) -> None:
        """Withhold a changed PDF even for a range outside the changed byte.

        Parameters
        ----------
        client, tmp_path
            Replace the sentinel version digit, retaining the signature and
            byte count. Neither the full file nor an unchanged prefix is safe.
        """
        pdf: pathlib.Path = tmp_path / "corpus" / _PDF_DIGEST / "document.pdf"
        pdf.write_bytes(data=b"%PDF-1.7\n%%EOF\n")
        for headers in ({}, {"Range": "bytes=0-4"}):
            self._assert_malformed(
                response=client.get(url=f"{_DOCUMENT}/source", headers=headers)
            )

    def test__source__range_streams_only_verified_snapshot(
        self,
        *,
        client: testclient.TestClient,
        tmp_path: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Replacing the source after verification cannot change served bytes.

        Parameters
        ----------
        client, tmp_path
            Valid PDF and real byte-range transport for the selected run.
        monkeypatch
            Mutate the original immediately before Starlette transmits the
            response. The real sender must still return the original digit.
        """
        original: pathlib.Path = (
            tmp_path / "corpus" / _PDF_DIGEST / "document.pdf"
        )
        sender = responses.FileResponse.__call__

        async def replace_before_send(
            response: responses.FileResponse,
            scope: asgi.Scope,
            receive: asgi.Receive,
            send: asgi.Send,
        ) -> None:
            """Interpose only a filesystem change before normal ASGI delivery.

            Parameters
            ----------
            response, scope, receive, send
                Unmodified Starlette response and ASGI transport arguments.
            """
            original.write_bytes(data=b"%PDF-1.7\n%%EOF\n")
            await sender(response, scope=scope, receive=receive, send=send)

        monkeypatch.setattr(
            target=responses.FileResponse,
            name="__call__",
            value=replace_before_send,
        )
        response: httpx2.Response = client.get(
            url=f"{_DOCUMENT}/source", headers={"Range": "bytes=5-7"}
        )
        assert original.read_bytes() == b"%PDF-1.7\n%%EOF\n"
        assert response.status_code == 206
        assert response.headers["content-range"] == "bytes 5-7/15"
        assert response.content == b"1.4"

    @pytest.mark.parametrize(
        "statement",
        [
            pytest.param(
                "UPDATE documents SET page_count=4", id="document-size"
            ),
            pytest.param(
                "UPDATE pages SET page_index=3 WHERE page_index=2",
                id="page-out-of-bounds",
            ),
            pytest.param(
                "UPDATE pages SET page_id='stale' WHERE page_index=2",
                id="page-identity",
            ),
            pytest.param(
                "UPDATE pages SET printed_page_label='ii' WHERE page_index=2",
                id="page-label",
            ),
            pytest.param(
                "UPDATE pages SET chosen_source='ocr' WHERE page_index=2",
                id="chosen-source",
            ),
            pytest.param(
                "UPDATE pages SET composed_text_sha256=lower(hex(zeroblob(32)))"
                " WHERE page_index=2",
                id="composed-digest",
            ),
        ],
    )
    def test__transcript__binds_whole_document_before_selection(
        self,
        *,
        client: testclient.TestClient,
        tmp_path: pathlib.Path,
        statement: str,
    ) -> None:
        """Reject disagreements outside the requested first page.

        Parameters
        ----------
        client, tmp_path
            The known-good artifact still agrees with itself; only the
            independently queried SQLite evidence changes.
        statement
            One conflicting fact about document size or a deficient page.
        """
        with contextlib.closing(
            sqlite3.connect(database=tmp_path / "resolution/status.sqlite3")
        ) as connection:
            connection.execute(statement)
            connection.commit()
        for suffix in (
            "transcript?limit=1",
            "transcript/pages/1",
            "transcript/pages/1/figures/figure-001/image",
        ):
            self._assert_malformed(
                response=client.get(url=f"{_DOCUMENT}/{suffix}")
            )

    @pytest.mark.parametrize(
        "change",
        [
            pytest.param("latex", id="unindexed-proposal"),
            pytest.param("ordinal", id="wrong-assembly-ordinal"),
            pytest.param("candidate", id="changed-candidate-list"),
            pytest.param("digest", id="replaced-image-and-digest"),
        ],
    )
    def test__equations__match_full_index_and_ordinal(
        self,
        *,
        client: testclient.TestClient,
        tmp_path: pathlib.Path,
        change: str,
    ) -> None:
        """Reject substitutions even with unchanged assembly identity.

        Parameters
        ----------
        client, tmp_path
            The primary assembly is second in the index but first on its
            page. Leave that authority intact while altering the projection.
        change
            One plausible replacement that must not authorize text or media.
        """
        path: pathlib.Path = (
            tmp_path / "multimodal/example/enriched-transcript.json"
        )
        payload = json.loads(s=path.read_text(encoding="utf-8"))
        equation = payload["pages"][2]["equations"][0]
        record = equation["owner_index_record"]
        if change == "latex":
            record["latex_proposal"] = "altered"
        elif change == "candidate":
            record["candidate_ids"].append("invented")
        elif change == "digest":
            record["rendered_region_sha256"] = (
                "27fbd607b7c7bbd35ee7950463d03add058618162de5e28611b62f2cf56d4296"
            )
            (tmp_path / _EQUATION).write_bytes(
                data=(tmp_path / _FIGURE).read_bytes()
            )
        else:
            equation["evidence_path"] = equation["evidence_path"].replace(
                "002.png", "001.png"
            )
            (tmp_path / _EQUATION).rename(
                target=(tmp_path / _EQUATION).with_name("assembly-001.png")
            )
        path.write_text(data=json.dumps(obj=payload), encoding="utf-8")
        for suffix in ("", "/equations/equation-001/image"):
            self._assert_malformed(
                response=client.get(
                    url=f"{_DOCUMENT}/transcript/pages/3{suffix}"
                )
            )

    @pytest.mark.parametrize(
        "fault",
        [
            pytest.param("surrogate", id="unencodable-transcript"),
            pytest.param("label", id="invalid-display-label"),
            pytest.param("progress", id="unknown-progress-member"),
            pytest.param("enrichment", id="unknown-enrichment-member"),
            pytest.param("page", id="unknown-enriched-page-member"),
            pytest.param("phase", id="unknown-phase"),
        ],
    )
    def test__transcript__sanitizes_invalid_owner_projection(
        self,
        *,
        client: testclient.TestClient,
        tmp_path: pathlib.Path,
        fault: str,
    ) -> None:
        """Invalid owner data must not escape through an error or partial read.

        Parameters
        ----------
        client, tmp_path
            Temporary application and valid source files before mutation.
        fault
            A malformed text, label, phase or extra field in a closed record.
        """
        root: pathlib.Path = tmp_path / "multimodal/example"
        if fault == "label":
            with contextlib.closing(
                sqlite3.connect(database=tmp_path / "resolution/status.sqlite3")
            ) as connection:
                connection.execute(
                    "UPDATE run_queue SET source_relative_path=?",
                    ("example." + "x" * 501,),
                )
                connection.commit()
        else:
            path: pathlib.Path = root / "enriched-transcript.json"
            if fault == "surrogate":
                path = (
                    tmp_path
                    / "resolution/objects/14"
                    / _PDF_DIGEST
                    / "composed-transcript.json"
                )
            elif fault in {"progress", "phase"}:
                path = root / "progress.json"
            payload = json.loads(s=path.read_text(encoding="utf-8"))
            if fault == "surrogate":
                payload["pages"][0]["text"] = "\ud800"
            elif fault == "phase":
                payload["phase"] = "unknown-phase"
            elif fault == "page":
                payload["pages"][0]["unexpected"] = 1
            else:
                payload["unexpected"] = 1
            path.write_text(data=json.dumps(obj=payload), encoding="utf-8")
        self._assert_malformed(
            response=client.get(url=f"{_DOCUMENT}/transcript")
        )

    @pytest.mark.parametrize(
        "phase,availability",
        [
            pytest.param(
                "equation enrichment", "PROCESSING", id="owner-active"
            ),
            pytest.param(
                "equation_enrichment", "PROCESSING", id="archived-active"
            ),
            pytest.param(
                "equation enrichment failed",
                "UNAVAILABLE",
                id="equations-failed",
            ),
            pytest.param(
                "detection failed", "UNAVAILABLE", id="detection-failed"
            ),
        ],
    )
    def test__enrichment__distinguishes_failure_from_activity(
        self,
        *,
        client: testclient.TestClient,
        tmp_path: pathlib.Path,
        phase: str,
        availability: str,
    ) -> None:
        """Keep baseline text without attaching unfinished proposals.

        Parameters
        ----------
        client, tmp_path
            A valid completed transcript with optional enrichment progress.
        phase, availability
            Actual producer phase and independently expected display state.
        """
        path: pathlib.Path = tmp_path / "multimodal/example/progress.json"
        path.write_text(
            data=json.dumps(
                obj={"phase": phase, "pages_total": 3, "pages_detected": 2}
            ),
            encoding="utf-8",
        )
        response: httpx2.Response = client.get(
            url=f"{_DOCUMENT}/transcript/pages/3"
        )
        assert response.status_code == 200
        assert response.json()["text"] == "composed third page"
        assert response.json()["enrichment"]["availability"] == availability
        assert response.json()["enrichment"]["equations"] == []

    def _first_figure(
        self, *, artifact: dict[str, values.JsonValue]
    ) -> dict[str, values.JsonValue]:
        """Select the known page-one fixture without invoking the API reader.

        Parameters
        ----------
        artifact
            Temporary copy of the synthetic enriched transcript.

        Returns
        -------
        dict
            The mutable figure record to which the test binds new evidence.
        """
        pages: values.JsonValue = artifact["pages"]
        assert isinstance(pages, list) and isinstance(pages[0], dict)
        figures: values.JsonValue = pages[0]["figures"]
        assert isinstance(figures, list) and isinstance(figures[0], dict)
        return figures[0]

    @pytest.mark.parametrize(
        "index",
        [
            pytest.param(None, id="missing"),
            pytest.param(False, id="boolean-zero"),
            pytest.param(0.0, id="fractional-type-zero"),
            pytest.param("0", id="text-zero"),
        ],
    )
    def test__figures__require_integer_rendered_page(
        self,
        *,
        client: testclient.TestClient,
        tmp_path: pathlib.Path,
        index: bool | float | str | None,
    ) -> None:
        """Require an exact page index before publishing a figure link.

        Parameters
        ----------
        client, tmp_path
            The original candidate is on local page zero with verified bytes.
        index
            Remove the rendered position or replace zero with a lookalike.
        """
        path: pathlib.Path = (
            tmp_path / "multimodal/example/enriched-transcript.json"
        )
        artifact: dict[str, values.JsonValue] = json.loads(
            s=path.read_text(encoding="utf-8")
        )
        region: values.JsonValue = self._first_figure(artifact=artifact)[
            "owner_rendered_region"
        ]
        assert isinstance(region, dict)
        if index is None:
            del region["page_index"]
        else:
            region["page_index"] = index
        path.write_text(data=json.dumps(obj=artifact), encoding="utf-8")
        self._assert_malformed(
            response=client.get(url=f"{_DOCUMENT}/transcript/pages/1")
        )

    def test__figures__rejects_same_chunk_rendered_region_swap(
        self, *, client: testclient.TestClient, tmp_path: pathlib.Path
    ) -> None:
        """Bind both the rendered PNG and its metadata to the candidate page.

        Parameters
        ----------
        client, tmp_path
            Render two different regions at the same coordinates in one
            synthetic chunk. Both have correct digests. The first belongs to
            the selected figure; swapping in the second cannot authorize a
            link or media read. This tests identity, not visual fidelity.
        """
        new_pdf: Callable[[], pymupdf.Document] = pymupdf.open
        with new_pdf() as pdf:
            for text in ("A", "B", "C"):
                page: pymupdf.Page = pdf.new_page()
                page.insert_text(point=(72, 72), text=text)
            content: bytes = pdf.tobytes(no_new_id=True)
        source: ingestion.SourceDocument = ingestion.SourceDocument.from_bytes(
            content=content,
            source_id="synthetic",
            media_type="application/pdf",
            locator="example.pdf",
        )
        renderer: rendering.PyMuPdfRegionRenderer = (
            rendering.PyMuPdfRegionRenderer(
                max_total_pixels=25_000_000, max_total_raster_bytes=100_000_000
            )
        )
        regions: tuple[pdf_models.RenderedRegion, ...] = renderer.render(
            source=source,
            content=io.BytesIO(content),
            selections=tuple(
                pdf_models.PageRegionSelection.for_bounding_box(
                    source=source,
                    page_index=position,
                    bounding_box=(65.0, 55.0, 95.0, 82.0),
                )
                for position in (0, 1)
            ),
        )
        assert [region.page_index for region in regions] == [0, 1]
        assert regions[0].content != regions[1].content
        path: pathlib.Path = (
            tmp_path / "multimodal/example/enriched-transcript.json"
        )
        artifact: dict[str, values.JsonValue] = json.loads(
            s=path.read_text(encoding="utf-8")
        )
        figure: dict[str, values.JsonValue] = self._first_figure(
            artifact=artifact
        )
        image: str = f"{_DOCUMENT}/transcript/pages/1/figures/figure-001/image"
        for region in regions:
            # Workflow 001 stores all RenderedRegion fields except the bytes,
            # which live at candidate.png. Keep candidate and path unchanged.
            metadata: dict[str, values.JsonValue] = (
                canonical.CanonicalJsonSerializer.project_object(value=region)
            )
            del metadata["content"]
            figure["owner_rendered_region"] = metadata
            path.write_text(data=json.dumps(obj=artifact), encoding="utf-8")
            (tmp_path / _FIGURE).write_bytes(data=region.content)
            response: httpx2.Response = client.get(url=image)
            if region.page_index == 0:
                assert response.status_code == 200
                assert response.content == regions[0].content
            else:
                self._assert_malformed(response=response)
                for suffix in ("transcript", "transcript/pages/1"):
                    self._assert_malformed(
                        response=client.get(url=f"{_DOCUMENT}/{suffix}")
                    )

    def test__processing__wrong_page(
        self, *, client: testclient.TestClient
    ) -> None:
        """Prevent lookup of an existing figure on a different page.

        Parameters
        ----------
        client
            Only page 1 owns this figure, so page 2 must return not found.
        """
        assert (
            client.get(
                url=f"{_DOCUMENT}/transcript/pages/2/figures/figure-001/image"
            ).status_code
            == 404
        )

    def test__processing__changed_image(
        self, *, client: testclient.TestClient, tmp_path: pathlib.Path
    ) -> None:
        """Require a sanitized failure if the figure bytes change.

        Parameters
        ----------
        client, tmp_path
            Isolated application and its artifact tree. The modified file
            retains the PNG signature but no longer matches the owner digest.
        """
        (tmp_path / _FIGURE).write_bytes(data=b"\x89PNG\r\n\x1a\nchanged")
        response: httpx2.Response = client.get(
            url=f"{_DOCUMENT}/transcript/pages/1/figures/figure-001/image"
        )
        assert response.status_code == 502
        assert response.json() == {
            "detail": (
                "transcript processing owner returned an invalid projection"
            )
        }

    @pytest.mark.parametrize(
        "member",
        [
            pytest.param('"schema_version": true', id="boolean-version"),
            pytest.param('"schema_version": 2', id="unknown-version"),
            # These members lie outside the page fields used to build the
            # response. Resource checks must still cover the entire input.
            pytest.param(
                '"schema_version": 1, "metadata": 1e999', id="nonfinite-number"
            ),
            pytest.param(
                '"schema_version": 1, "metadata": ' + "[" * 40 + "]" * 40,
                id="excessive-nesting",
            ),
            pytest.param(
                '"schema_version": 1, "metadata": [' + "0," * 100_000 + "0]",
                id="excessive-array",
            ),
            pytest.param(
                '"schema_version": 2, "schema_version": 1',
                id="duplicate-version",
            ),
        ],
    )
    def test__processing__ambiguous_transcript(
        self,
        *,
        client: testclient.TestClient,
        tmp_path: pathlib.Path,
        member: str,
    ) -> None:
        """Reject malformed owner input before returning any page content.

        Parameters
        ----------
        client, tmp_path
            Isolated queue and local artifacts for an otherwise valid run.
        member
            Invalid version or out-of-bounds JSON in a completed transcript.
            An exact 502 envelope must not include the offending data.
        """
        path: pathlib.Path = (
            tmp_path
            / "resolution/objects/14"
            / _PDF_DIGEST
            / "composed-transcript.json"
        )
        text: str = path.read_text(encoding="utf-8")
        assert text.count('"schema_version": 1') == 1
        path.write_text(
            data=text.replace('"schema_version": 1', member), encoding="utf-8"
        )
        response: httpx2.Response = client.get(url=f"{_DOCUMENT}/transcript")
        assert response.status_code == 502
        assert response.json() == {
            "detail": (
                "transcript processing owner returned an invalid projection"
            )
        }
