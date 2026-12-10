"""Environment-configured ASGI application."""

from __future__ import annotations

import os

from .app import create_app
from .provider import HttpSemanticDocumentProvider, SemanticDocumentProvider


def _configured_provider() -> SemanticDocumentProvider | None:
    base_url = os.environ.get("KOIOS_SEMANTIC_DOCUMENT_PROVIDER_URL")
    if base_url is None:
        return None
    if not base_url:
        raise ValueError("KOIOS_SEMANTIC_DOCUMENT_PROVIDER_URL must not be empty")
    return HttpSemanticDocumentProvider(base_url=base_url)


app = create_app(provider=_configured_provider())
