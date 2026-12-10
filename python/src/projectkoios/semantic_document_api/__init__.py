"""External semantic-document presentation boundary."""

from __future__ import annotations

from .app import create_app
from .errors import (
    InvalidSemanticDocumentProjection,
    SemanticDocumentNotFound,
    SemanticDocumentProviderUnavailable,
)
from .provider import (
    HttpSemanticDocumentProvider,
    ProviderHttpResponse,
    SemanticDocumentHttpTransport,
    SemanticDocumentProvider,
)

__all__ = [
    "HttpSemanticDocumentProvider",
    "InvalidSemanticDocumentProjection",
    "ProviderHttpResponse",
    "SemanticDocumentHttpTransport",
    "SemanticDocumentNotFound",
    "SemanticDocumentProvider",
    "SemanticDocumentProviderUnavailable",
    "create_app",
]
