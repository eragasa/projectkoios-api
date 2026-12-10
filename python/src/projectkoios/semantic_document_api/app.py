"""Application factory for the isolated semantic-document API."""

from __future__ import annotations

from fastapi import FastAPI

from projectkoios.rendering import HtmlDocumentRenderer

from .provider import SemanticDocumentProvider
from .router import create_semantic_document_router


def create_app(
    *,
    provider: SemanticDocumentProvider | None = None,
    renderer: HtmlDocumentRenderer | None = None,
) -> FastAPI:
    """Create the control-only application without discovering an owner."""

    app = FastAPI(
        title="Project Koios Semantic Document API",
        version="0.1.0",
        debug=False,
    )
    app.state.deployment_profile = "control"
    app.include_router(create_semantic_document_router(provider, renderer=renderer))
    return app
