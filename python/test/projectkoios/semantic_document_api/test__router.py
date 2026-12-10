from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from projectkoios.docs.semantic.blocks.paragraph import Paragraph
from projectkoios.docs.semantic.blocks.sections.section import DocumentSection
from projectkoios.docs.semantic.citation import Citation
from projectkoios.docs.semantic.citation_item import CitationItem
from projectkoios.docs.semantic.document import SemanticDocument
from projectkoios.docs.semantic.text import Text
from projectkoios.rendering import HtmlDocumentRenderer
from projectkoios.semantic_document_api.app import create_app
from projectkoios.semantic_document_api.errors import (
    InvalidSemanticDocumentProjection,
    SemanticDocumentNotFound,
    SemanticDocumentProviderUnavailable,
)
from projectkoios.semantic_document_api.router import HTML_SECURITY_HEADERS


def _document(*, document_id: str = "document-001") -> SemanticDocument:
    return SemanticDocument(
        id=document_id,
        title="Owner <document>",
        sections=(
            DocumentSection(
                id="section-001",
                title="Result & evidence",
                content=(Paragraph(content=(Text(value="Bound < 4"),)),),
            ),
        ),
    )


class _Provider:
    def __init__(self, value: object) -> None:
        self.value = value
        self.document_ids: list[str] = []

    def read_document(self, document_id: str) -> Any:
        self.document_ids.append(document_id)
        if isinstance(self.value, BaseException):
            raise self.value
        return self.value


def _client(provider: object | None) -> TestClient:
    return TestClient(create_app(provider=provider))  # type: ignore[arg-type]


def test__router__returns_exact_renderer_bytes_and_security_headers() -> None:
    document = _document()
    provider = _Provider(document)

    response = _client(provider).get("/api/semantic-documents/document-001/html")

    assert response.status_code == 200
    assert response.content == HtmlDocumentRenderer().render(document=document).encode(
        "utf-8"
    )
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    for name, value in HTML_SECURITY_HEADERS.items():
        assert response.headers[name] == value
    assert provider.document_ids == ["document-001"]
    assert b"Owner &lt;document&gt;" in response.content
    assert b"Owner <document>" not in response.content


def test__router__is_control_only_and_fail_closed_without_provider() -> None:
    app = create_app()
    openapi = app.openapi()
    paths = set(openapi["paths"])

    response = TestClient(app).get("/api/semantic-documents/document-001/html")

    assert paths == {"/api/semantic-documents/{document_id}/html"}
    operation = openapi["paths"]["/api/semantic-documents/{document_id}/html"]["get"]
    assert set(operation["responses"]["200"]["content"]) == {"text/html"}
    assert app.state.deployment_profile == "control"
    assert response.status_code == 503
    assert response.json() == {"detail": "semantic document provider is unavailable"}


def test__router__maps_sanitized_provider_failures() -> None:
    cases = (
        (
            SemanticDocumentNotFound("private owner detail"),
            404,
            "semantic document was not found",
        ),
        (
            InvalidSemanticDocumentProjection("private projection detail"),
            502,
            "semantic document provider returned an invalid projection",
        ),
        (
            SemanticDocumentProviderUnavailable("private network detail"),
            503,
            "semantic document provider is unavailable",
        ),
        (
            RuntimeError("private implementation detail"),
            500,
            "semantic document boundary failed unexpectedly",
        ),
    )

    responses = []
    for failure, expected_status, expected_detail in cases:
        response = _client(_Provider(failure)).get(
            "/api/semantic-documents/document-001/html"
        )
        responses.append(response)
        assert response.status_code == expected_status
        assert response.json() == {"detail": expected_detail}

    combined = " ".join(response.text for response in responses)
    assert "private" not in combined


def test__router__rejects_substituted_and_unrenderable_documents() -> None:
    substituted = _client(_Provider(_document(document_id="other"))).get(
        "/api/semantic-documents/document-001/html"
    )
    invalid_type = _client(_Provider({"id": "document-001"})).get(
        "/api/semantic-documents/document-001/html"
    )
    unresolved_citation = SemanticDocument(
        id="document-001",
        title="Unresolved citation",
        sections=(
            DocumentSection(
                id="section-001",
                title="Evidence",
                content=(
                    Paragraph(
                        content=(
                            Citation(
                                items=(
                                    CitationItem(
                                        reference_id="reference:sha256:" + "1" * 64
                                    ),
                                )
                            ),
                        )
                    ),
                ),
            ),
        ),
    )
    unrenderable = _client(_Provider(unresolved_citation)).get(
        "/api/semantic-documents/document-001/html"
    )

    assert substituted.status_code == 502
    assert invalid_type.status_code == 502
    assert unrenderable.status_code == 502


def test__router__rejects_path_syntax_before_calling_provider() -> None:
    provider = _Provider(_document())

    responses = [
        _client(provider).get(path)
        for path in (
            "/api/semantic-documents/a..b/html",
            "/api/semantic-documents/not%20allowed/html",
            "/api/semantic-documents/C:%5Cprivate/html",
        )
    ]

    assert all(response.status_code in {404, 422} for response in responses)
    assert provider.document_ids == []
