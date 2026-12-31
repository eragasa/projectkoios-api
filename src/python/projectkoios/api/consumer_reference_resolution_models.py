from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

MAX_REFERENCE_RESOLUTION_TEXT_BYTES = 65_536
MAX_REFERENCE_RESOLUTION_CANDIDATES = 100
MAX_REFERENCE_RESOLUTION_AUTHORS = 1_024

SafeComponent = Annotated[
    str,
    Field(
        min_length=1,
        max_length=128,
        pattern=r"^[a-z][a-z0-9._+-]{0,127}$",
    ),
]
SafeConsumerId = Annotated[
    str,
    Field(
        min_length=1,
        max_length=512,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:+-]{0,511}$",
    ),
]
ContentId = Annotated[
    str,
    Field(
        min_length=73,
        max_length=512,
        pattern=r"^[a-z][a-z0-9.-]*:sha256:[0-9a-f]{64}$",
    ),
]
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
ProviderText = Annotated[
    str,
    Field(min_length=1, max_length=MAX_REFERENCE_RESOLUTION_TEXT_BYTES),
]

_CONTROL_CHARACTER = re.compile(r"[\x00-\x1f\x7f]")
_CITEKEY = re.compile(r"^[A-Za-z][A-Za-z0-9._-]{0,199}$")
_WINDOWS_RESERVED = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{number}" for number in range(1, 10)),
        *(f"LPT{number}" for number in range(1, 10)),
    }
)


class ConsumerReferenceResolutionRequestModel(BaseModel):
    """Bounded HTTP transfer request for one owner resolution action."""

    model_config = ConfigDict(extra="forbid", strict=True)

    consumer_scope_id: SafeComponent
    consumer_context_id: SafeConsumerId
    lookup_kind: Literal["doi", "query"]
    lookup_value: str = Field(min_length=1, max_length=2_048)
    idempotency_key: SafeConsumerId
    consumer_context_revision: ContentId | None = None
    consumer_alias: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
        pattern=r"^[A-Za-z][A-Za-z0-9._-]{0,199}$",
    )
    consumer_relation_kind: SafeComponent | None = None

    @field_validator("consumer_alias")
    @classmethod
    def validate_alias(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if (
            _CITEKEY.fullmatch(value) is None
            or value.endswith(".")
            or value.split(".", 1)[0].upper() in _WINDOWS_RESERVED
        ):
            raise ValueError("consumer alias is invalid")
        return value

    @model_validator(mode="after")
    def validate_lookup(self) -> ConsumerReferenceResolutionRequestModel:
        if _CONTROL_CHARACTER.search(self.lookup_value) is not None:
            raise ValueError("lookup value contains control characters")
        if self.lookup_kind == "query":
            normalized = self.lookup_value.strip()
            if not normalized or len(normalized) > 500:
                raise ValueError("lookup query is empty or oversized")
        return self


class ConsumerReferenceResolutionRequestProjection(BaseModel):
    """The normalized request material embedded in an owner snapshot."""

    model_config = ConfigDict(extra="forbid", strict=True)

    consumer_alias: str | None = Field(
        min_length=1,
        max_length=200,
        pattern=r"^[A-Za-z][A-Za-z0-9._-]{0,199}$",
    )
    consumer_context_id: SafeConsumerId
    consumer_context_revision: ContentId | None
    consumer_relation_kind: SafeComponent | None
    consumer_scope_id: SafeComponent
    idempotency_key: SafeConsumerId
    lookup_kind: Literal["doi", "query"]
    lookup_value: str = Field(min_length=1, max_length=512)
    request_id: str = Field(
        min_length=64,
        max_length=512,
        pattern=(
            r"^consumer-reference-resolution-request:sha256:[0-9a-f]{64}$"
        ),
    )


class ReferenceResolutionAuthorsTuple(BaseModel):
    """Core typed-JSON tuple envelope for one candidate's authors."""

    model_config = ConfigDict(extra="forbid", strict=True)

    projectkoios_type: Literal["tuple"] = Field(alias="__projectkoios_type__")
    items: list[ProviderText] = Field(
        max_length=MAX_REFERENCE_RESOLUTION_AUTHORS
    )

    @field_validator("items")
    @classmethod
    def validate_items(cls, values: list[str]) -> list[str]:
        for value in values:
            _validate_bounded_text(value)
        return values


class ReferenceResolutionCandidateResponse(BaseModel):
    """One bounded provider-derived candidate with no acceptance authority."""

    model_config = ConfigDict(extra="forbid", strict=True)

    authors: ReferenceResolutionAuthorsTuple
    candidate_id: str = Field(
        min_length=64,
        max_length=512,
        pattern=r"^reference-resolution-candidate:sha256:[0-9a-f]{64}$",
    )
    doi: str | None = Field(min_length=1, max_length=512)
    landing_url: str | None = Field(
        min_length=1,
        max_length=16_384,
        pattern=r"^https?://",
    )
    observation_id: ContentId
    primary_source_display_name: str | None = Field(
        min_length=1,
        max_length=MAX_REFERENCE_RESOLUTION_TEXT_BYTES,
    )
    provider: SafeComponent
    provider_record_id: str | None = Field(
        min_length=1,
        max_length=MAX_REFERENCE_RESOLUTION_TEXT_BYTES,
    )
    publication_year: int | None = Field(ge=0, le=9_999)
    rank: int = Field(ge=0, lt=MAX_REFERENCE_RESOLUTION_CANDIDATES)
    title: str | None = Field(
        min_length=1,
        max_length=MAX_REFERENCE_RESOLUTION_TEXT_BYTES,
    )
    work_type: str | None = Field(
        min_length=1,
        max_length=MAX_REFERENCE_RESOLUTION_TEXT_BYTES,
    )

    @field_validator(
        "title",
        "work_type",
        "primary_source_display_name",
        "provider_record_id",
    )
    @classmethod
    def validate_optional_text(cls, value: str | None) -> str | None:
        if value is not None:
            _validate_bounded_text(value)
        return value

    @field_validator("landing_url")
    @classmethod
    def validate_landing_url(cls, value: str | None) -> str | None:
        if value is not None:
            _validate_http_url(value)
        return value


class ReferenceResolutionProvenanceResponse(BaseModel):
    """Credential-free evidence for the exact provider observation."""

    model_config = ConfigDict(extra="forbid", strict=True)

    delivery_status: SafeComponent
    observation_id: ContentId
    parser_version: SafeComponent
    provenance_id: str = Field(
        min_length=64,
        max_length=512,
        pattern=r"^reference-resolution-provenance:sha256:[0-9a-f]{64}$",
    )
    provider: SafeComponent
    response_bytes: int = Field(ge=0, le=2_000_000)
    response_sha256: Sha256
    retrieved_at: str = Field(min_length=1, max_length=64)
    source_url: str = Field(
        min_length=1,
        max_length=16_384,
        pattern=r"^https://",
    )

    @field_validator("retrieved_at")
    @classmethod
    def validate_retrieved_at(cls, value: str) -> str:
        try:
            observed = datetime.fromisoformat(value)
        except ValueError as error:
            raise ValueError("retrieval time is invalid") from error
        if observed.utcoffset() is None:
            raise ValueError("retrieval time must include a UTC offset")
        return value

    @field_validator("source_url")
    @classmethod
    def validate_source_url(cls, value: str) -> str:
        _validate_http_url(value, require_https=True)
        return value


class ReferenceResolutionCandidatesTuple(BaseModel):
    """Core typed-JSON tuple envelope for ordered candidates."""

    model_config = ConfigDict(extra="forbid", strict=True)

    projectkoios_type: Literal["tuple"] = Field(alias="__projectkoios_type__")
    items: list[ReferenceResolutionCandidateResponse] = Field(
        max_length=MAX_REFERENCE_RESOLUTION_CANDIDATES
    )


class ReferenceResolutionReasonsTuple(BaseModel):
    """Core typed-JSON tuple envelope for closed safe outcome reasons."""

    model_config = ConfigDict(extra="forbid", strict=True)

    projectkoios_type: Literal["tuple"] = Field(alias="__projectkoios_type__")
    items: list[
        Literal[
            "no-provider-match",
            "request-provider-identifier-conflict",
        ]
    ] = Field(max_length=2)


class ConsumerReferenceResolutionResponse(BaseModel):
    """Strict API schema for the exact References-owned snapshot mapping."""

    model_config = ConfigDict(extra="forbid", strict=True)

    authority_status: Literal["not-reviewed"]
    candidates: ReferenceResolutionCandidatesTuple
    contract_id: Literal[
        "projectkoios.references.consumer-reference-resolution"
    ]
    contract_version: Literal["0.1.0"]
    provenance: ReferenceResolutionProvenanceResponse
    reasons: ReferenceResolutionReasonsTuple
    request: ConsumerReferenceResolutionRequestProjection
    schema_version: Literal[1]
    snapshot_id: str = Field(
        min_length=64,
        max_length=512,
        pattern=r"^consumer-reference-resolution:sha256:[0-9a-f]{64}$",
    )
    status: Literal["candidate", "conflict", "unresolved"]

    @model_validator(mode="after")
    def validate_snapshot(self) -> ConsumerReferenceResolutionResponse:
        candidates = self.candidates.items
        reasons = self.reasons.items
        if tuple(candidate.rank for candidate in candidates) != tuple(
            range(len(candidates))
        ):
            raise ValueError("candidate ranks must preserve provider order")
        if len({candidate.candidate_id for candidate in candidates}) != len(
            candidates
        ):
            raise ValueError("candidate identities must be unique")
        if any(
            candidate.provider != self.provenance.provider
            or candidate.observation_id != self.provenance.observation_id
            for candidate in candidates
        ):
            raise ValueError("candidate provenance is inconsistent")
        if self.status == "candidate":
            valid = bool(candidates) and not reasons
        elif self.status == "conflict":
            valid = bool(candidates) and reasons == [
                "request-provider-identifier-conflict"
            ]
        else:
            valid = not candidates and reasons == ["no-provider-match"]
        if not valid:
            raise ValueError("resolution outcome is inconsistent")
        return self


def _validate_bounded_text(value: str) -> None:
    if (
        not value
        or _CONTROL_CHARACTER.search(value) is not None
        or len(value.encode("utf-8", errors="strict"))
        > MAX_REFERENCE_RESOLUTION_TEXT_BYTES
    ):
        raise ValueError("provider text is invalid or oversized")


def _validate_http_url(value: str, *, require_https: bool = False) -> None:
    if "\\" in value or any(character.isspace() for character in value):
        raise ValueError("provider URL is invalid")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as error:
        raise ValueError("provider URL is invalid") from error
    schemes = {"https"} if require_https else {"http", "https"}
    if (
        parsed.scheme not in schemes
        or parsed.hostname is None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or (port is not None and not 1 <= port <= 65_535)
    ):
        raise ValueError("provider URL is invalid")
