"""Sanitized provider-boundary failures."""

from __future__ import annotations


class SemanticDocumentNotFound(LookupError):
    """The configured owner has no document for the requested identity."""


class SemanticDocumentProviderUnavailable(RuntimeError):
    """The configured owner cannot currently supply its document."""


class InvalidSemanticDocumentProjection(ValueError):
    """The configured owner returned data outside the semantic contract."""
