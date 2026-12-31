"""Exercise the seven processing GETs through the application boundary.

Routine software verification only. The queue and artifacts are synthetic
inputs from API archive 134144e with fixed timestamps. PNG/PDF sentinels test
response selection and integrity, not rendering or scientific correctness.
"""

from __future__ import annotations

import contextlib
import json
import pathlib
import sqlite3

import fastapi.testclient as testclient
import httpx2
import projectkoios.api.app as application
import projectkoios.api.config as config
import pytest

_DOCUMENT: str = "/transcript-processing/documents/doc-01"
_FIGURE: str = (
    "multimodal/example/chunks/chunk-001/figures/figure-001/candidate.png"
)
_EQUATION: str = (
    "multimodal/example/chunks/chunk-001/equation-enrichment/assembly-001.png"
)


class TestTranscriptProcessing:
    """Verify scoped reads with a real temporary SQLite queue and files."""

    @pytest.fixture
    def client(
        self, *, tmp_path: pathlib.Path, repository_root: pathlib.Path
    ) -> testclient.TestClient:
        """Create a completed three-page run, isolated for each test.

        Parameters
        ----------
        tmp_path
            Disposable owner roots; mutation tests change only this copy.
        repository_root
            Active checkout containing the fixed input records.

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
        pdf: pathlib.Path = tmp_path / "corpus" / ("a" * 64) / "document.pdf"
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
                configuration=config.ProjectKoiosAppConfiguration(
                    deployment_profile=config.DeploymentProfile.CONTROL,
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
        assert "a" * 64 not in active.text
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
            / "resolution/objects/aa"
            / ("a" * 64)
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
