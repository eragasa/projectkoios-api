"""External provider adapter for authoritative semantic documents."""

from __future__ import annotations

import http.client
import ipaddress
from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import SplitResult, quote, urlsplit, urlunsplit

from projectkoios.docs.semantic.document import SemanticDocument

from .errors import (
    InvalidSemanticDocumentProjection,
    SemanticDocumentNotFound,
    SemanticDocumentProviderUnavailable,
)
from .identifiers import validate_document_id

MAX_SEMANTIC_DOCUMENT_BYTES = 16_777_216
_PROVIDER_MEDIA_TYPE = "application/json"


@dataclass(frozen=True, slots=True)
class ProviderHttpResponse:
    """Bounded response returned by the injected HTTP transport."""

    status_code: int
    content_type: str
    body: bytes


class SemanticDocumentHttpTransport(Protocol):
    """Perform one bounded GET without redirect or retry policy."""

    def get(
        self,
        *,
        url: str,
        timeout_seconds: float,
        max_response_bytes: int,
    ) -> ProviderHttpResponse: ...


class SemanticDocumentProvider(Protocol):
    """Supply one authoritative semantic document by opaque identity."""

    def read_document(self, document_id: str) -> SemanticDocument: ...


@dataclass(frozen=True, slots=True)
class StdlibSemanticDocumentHttpTransport:
    """Use the standard library for one bounded non-redirecting request."""

    chunk_bytes: int = 65_536

    def get(
        self,
        *,
        url: str,
        timeout_seconds: float,
        max_response_bytes: int,
    ) -> ProviderHttpResponse:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        if hostname is None:
            raise OSError("provider URL has no host")
        connection_type: type[http.client.HTTPConnection]
        if parsed.scheme == "https":
            connection_type = http.client.HTTPSConnection
        elif parsed.scheme == "http":
            connection_type = http.client.HTTPConnection
        else:
            raise OSError("provider URL scheme is unsupported")
        connection = connection_type(
            hostname,
            port=parsed.port,
            timeout=timeout_seconds,
        )
        target = urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
        try:
            connection.request(
                "GET",
                target,
                headers={"Accept": _PROVIDER_MEDIA_TYPE},
            )
            response = connection.getresponse()
            declared_length = response.getheader("Content-Length")
            if declared_length is not None:
                try:
                    length = int(declared_length)
                except ValueError as error:
                    raise OSError("provider Content-Length is invalid") from error
                if length < 0 or length > max_response_bytes:
                    raise OSError("provider response exceeds its byte bound")
            body = bytearray()
            while True:
                block = response.read(self.chunk_bytes)
                if not block:
                    break
                body.extend(block)
                if len(body) > max_response_bytes:
                    raise OSError("provider response exceeds its byte bound")
            return ProviderHttpResponse(
                status_code=response.status,
                content_type=response.getheader("Content-Type", ""),
                body=bytes(body),
            )
        finally:
            connection.close()


@dataclass(frozen=True, slots=True)
class HttpSemanticDocumentProvider:
    """Retrieve and validate the exact semantic-document v1 wire profile."""

    base_url: str
    timeout_seconds: float = 10.0
    max_response_bytes: int = MAX_SEMANTIC_DOCUMENT_BYTES
    transport: SemanticDocumentHttpTransport = field(
        default_factory=StdlibSemanticDocumentHttpTransport
    )

    def __post_init__(self) -> None:
        object.__setattr__(self, "base_url", _validate_base_url(self.base_url))
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, int | float)
            or not 0 < float(self.timeout_seconds) <= 60.0
        ):
            raise ValueError("provider timeout must be between 0 and 60 seconds")
        if (
            type(self.max_response_bytes) is not int
            or not 1 <= self.max_response_bytes <= MAX_SEMANTIC_DOCUMENT_BYTES
        ):
            raise ValueError("provider response byte bound is invalid")
        if not callable(getattr(self.transport, "get", None)):
            raise TypeError("transport must implement get")

    def read_document(self, document_id: str) -> SemanticDocument:
        identity = validate_document_id(document_id)
        url = f"{self.base_url}/semantic-documents/{quote(identity, safe='')}"
        try:
            response = self.transport.get(
                url=url,
                timeout_seconds=float(self.timeout_seconds),
                max_response_bytes=self.max_response_bytes,
            )
        except (OSError, http.client.HTTPException) as error:
            raise SemanticDocumentProviderUnavailable from error
        if response.status_code == 404:
            raise SemanticDocumentNotFound
        if response.status_code in {408, 429} or 500 <= response.status_code <= 599:
            raise SemanticDocumentProviderUnavailable
        if response.status_code != 200:
            raise InvalidSemanticDocumentProjection
        media_type = response.content_type.split(";", 1)[0].strip().lower()
        if media_type != _PROVIDER_MEDIA_TYPE:
            raise InvalidSemanticDocumentProjection
        if not response.body or len(response.body) > self.max_response_bytes:
            raise InvalidSemanticDocumentProjection
        try:
            document = SemanticDocument.from_json(response.body)
        except (TypeError, ValueError, UnicodeError) as error:
            raise InvalidSemanticDocumentProjection from error
        if type(document) is not SemanticDocument or document.id != identity:
            raise InvalidSemanticDocumentProjection
        return document


def _validate_base_url(value: str) -> str:
    if type(value) is not str or not value:
        raise ValueError("provider URL must be nonempty text")
    parsed: SplitResult = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.hostname is None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("provider URL must be a credential-free HTTP origin")
    try:
        _ = parsed.port
    except ValueError as error:
        raise ValueError("provider URL port is invalid") from error
    if parsed.scheme == "http" and not _is_loopback(parsed.hostname):
        raise ValueError("plain HTTP provider URLs must use a loopback host")
    path = parsed.path.rstrip("/")
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def _is_loopback(hostname: str) -> bool:
    if hostname.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False
