from __future__ import annotations

from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import ClassVar, cast

import pytest

from projectkoios.docs.semantic.blocks.paragraph import Paragraph
from projectkoios.docs.semantic.blocks.sections.section import DocumentSection
from projectkoios.docs.semantic.document import SemanticDocument
from projectkoios.docs.semantic.text import Text
from projectkoios.semantic_document_api.errors import (
    InvalidSemanticDocumentProjection,
    SemanticDocumentNotFound,
    SemanticDocumentProviderUnavailable,
)
from projectkoios.semantic_document_api.provider import (
    HttpSemanticDocumentProvider,
    ProviderHttpResponse,
)


def _document(*, document_id: str = "document-001") -> SemanticDocument:
    return SemanticDocument(
        id=document_id,
        title="Provider document",
        sections=(
            DocumentSection(
                id="section-001",
                title="Section",
                content=(Paragraph(content=(Text(value="Evidence"),)),),
            ),
        ),
    )


@dataclass
class _Transport:
    response: ProviderHttpResponse | BaseException
    requested_url: str | None = None
    timeout_seconds: float | None = None
    max_response_bytes: int | None = None

    def get(
        self,
        *,
        url: str,
        timeout_seconds: float,
        max_response_bytes: int,
    ) -> ProviderHttpResponse:
        self.requested_url = url
        self.timeout_seconds = timeout_seconds
        self.max_response_bytes = max_response_bytes
        if isinstance(self.response, BaseException):
            raise self.response
        return self.response


class _OwnerHandler(BaseHTTPRequestHandler):
    document: ClassVar[SemanticDocument] = _document()
    observed_accept: ClassVar[str | None] = None
    observed_path: ClassVar[str | None] = None

    def do_GET(self) -> None:
        type(self).observed_accept = self.headers.get("Accept")
        type(self).observed_path = self.path
        body = self.document.to_json()
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        del format, args


def test__http_provider__loads_exact_semantic_document_wire_profile() -> None:
    document = _document()
    transport = _Transport(
        ProviderHttpResponse(
            status_code=200,
            content_type="application/json; charset=utf-8",
            body=document.to_json(),
        )
    )
    provider = HttpSemanticDocumentProvider(
        base_url="https://owner.example.test/control/",
        timeout_seconds=2.5,
        transport=transport,
    )

    observed = provider.read_document("document-001")

    assert observed == document
    assert transport.requested_url == (
        "https://owner.example.test/control/semantic-documents/document-001"
    )
    assert transport.timeout_seconds == 2.5
    assert transport.max_response_bytes == 16_777_216


def test__http_provider__performs_external_owner_contract_smoke() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _OwnerHandler)
    host, port = cast(tuple[str, int], server.server_address)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        observed = HttpSemanticDocumentProvider(
            base_url=f"http://{host}:{port}/control"
        ).read_document("document-001")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert observed == _document()
    assert _OwnerHandler.observed_accept == "application/json"
    assert _OwnerHandler.observed_path == "/control/semantic-documents/document-001"


def test__http_provider__maps_status_and_transport_failures() -> None:
    with pytest.raises(SemanticDocumentNotFound):
        HttpSemanticDocumentProvider(
            base_url="https://owner.example.test",
            transport=_Transport(ProviderHttpResponse(404, "application/json", b"{}")),
        ).read_document("document-001")

    with pytest.raises(SemanticDocumentProviderUnavailable):
        HttpSemanticDocumentProvider(
            base_url="https://owner.example.test",
            transport=_Transport(OSError("private network failure")),
        ).read_document("document-001")

    with pytest.raises(SemanticDocumentProviderUnavailable):
        HttpSemanticDocumentProvider(
            base_url="https://owner.example.test",
            transport=_Transport(ProviderHttpResponse(503, "text/plain", b"private")),
        ).read_document("document-001")


@pytest.mark.parametrize(
    ("response", "document_id"),
    [
        (ProviderHttpResponse(200, "text/html", b"<html></html>"), "document-001"),
        (ProviderHttpResponse(200, "application/json", b"{}"), "document-001"),
        (
            ProviderHttpResponse(
                200,
                "application/json",
                _document()
                .to_json()
                .replace(
                    b"projectkoios.docs.semantic-document:v1",
                    b"projectkoios.docs.semantic-document:v2",
                ),
            ),
            "document-001",
        ),
        (
            ProviderHttpResponse(
                200,
                "application/json",
                _document(document_id="other").to_json(),
            ),
            "document-001",
        ),
        (ProviderHttpResponse(302, "application/json", b"{}"), "document-001"),
    ],
)
def test__http_provider__rejects_invalid_or_substituted_projection(
    response: ProviderHttpResponse,
    document_id: str,
) -> None:
    provider = HttpSemanticDocumentProvider(
        base_url="https://owner.example.test",
        transport=_Transport(response),
    )

    with pytest.raises(InvalidSemanticDocumentProjection):
        provider.read_document(document_id)


@pytest.mark.parametrize(
    "base_url",
    [
        "",
        "http://owner.example.test",
        "ftp://owner.example.test",
        "https://user:secret@owner.example.test",
        "https://owner.example.test:not-a-port",
        "https://owner.example.test/path?query=1",
        "https://owner.example.test/path#fragment",
    ],
)
def test__http_provider__rejects_unsafe_provider_urls(base_url: str) -> None:
    with pytest.raises(ValueError):
        HttpSemanticDocumentProvider(
            base_url=base_url,
            transport=_Transport(
                ProviderHttpResponse(200, "application/json", _document().to_json())
            ),
        )


def test__http_provider__allows_loopback_http_only() -> None:
    provider = HttpSemanticDocumentProvider(
        base_url="http://127.0.0.1:9000/",
        transport=_Transport(
            ProviderHttpResponse(200, "application/json", _document().to_json())
        ),
    )

    assert provider.read_document("document-001") == _document()
