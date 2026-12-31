"""Check the CONTROL resolution router's HTTP wire and failure contracts.

Injected observations exercise transport only, not provider access, persistence,
identity acceptance or scientific review.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from projectkoios.api.routers.consumer_reference_resolution import (
    create_consumer_reference_resolution_router,
)
from projectkoios.references.resolution import (
    ConsumerReferenceResolutionRequest,
    ConsumerReferenceResolutionSnapshot,
    ReferenceResolutionAuthorityStatus,
    ReferenceResolutionCandidate,
    ReferenceResolutionIdempotencyConflict,
    ReferenceResolutionLookupKind,
    ReferenceResolutionPersistenceError,
    ReferenceResolutionProvenance,
    ReferenceResolutionProviderResponseError,
    ReferenceResolutionProviderUnavailable,
    ReferenceResolutionProviderUpstreamError,
    ReferenceResolutionStatus,
)

_SECRET = "/Users/operator/private/api-key=secret"
_RETRIEVED_AT = "2026-12-22T07:00:00+00:00"


class _Resolver:
    """Record calls and reply without network or storage."""

    def __init__(self, result: object | BaseException | None = None) -> None:
        self.result = result
        self.requests: list[ConsumerReferenceResolutionRequest] = []
        self.snapshots: list[ConsumerReferenceResolutionSnapshot] = []

    def resolve(
        self,
        *,
        request: ConsumerReferenceResolutionRequest,
    ) -> object:
        """Record the request before delivering the stub outcome."""
        self.requests.append(request)
        if isinstance(self.result, BaseException):
            raise self.result
        if self.result is not None:
            return self.result
        snapshot = _snapshot(request)
        self.snapshots.append(snapshot)
        return snapshot


def _snapshot(
    request: ConsumerReferenceResolutionRequest,
) -> ConsumerReferenceResolutionSnapshot:
    """Make a synthetic observation for routing tests, not a byte oracle."""
    body = b'{"synthetic":"provider-observation"}'
    observation_id = (
        "openalex-works-search:sha256:" + hashlib.sha256(body).hexdigest()
    )
    provenance = ReferenceResolutionProvenance(
        provider="openalex",
        observation_id=observation_id,
        retrieved_at=_RETRIEVED_AT,
        source_url=(
            "https://api.openalex.org/works?search=bounded&per-page=25"
        ),
        response_sha256=hashlib.sha256(body).hexdigest(),
        response_bytes=len(body),
        parser_version="openalex-works-v1",
        delivery_status="provider-response",
    )
    candidate = ReferenceResolutionCandidate(
        rank=0,
        provider="openalex",
        observation_id=observation_id,
        provider_record_id="https://openalex.org/W123456789",
        doi="10.1234/candidate",
        title="A bounded candidate",
        authors=("Ada Example",),
        publication_year=2020,
        work_type="article",
        primary_source_display_name="Example Journal",
        landing_url="https://doi.org/10.1234/candidate",
    )
    return ConsumerReferenceResolutionSnapshot(
        request=request,
        status=ReferenceResolutionStatus.CANDIDATE,
        authority_status=ReferenceResolutionAuthorityStatus.NOT_REVIEWED,
        candidates=(candidate,),
        provenance=provenance,
    )


def _request_body(**updates: object) -> dict[str, object]:
    """Supply a valid DOI request with explicit per-case field substitutions."""
    body: dict[str, object] = {
        "consumer_scope_id": "ksdft2effmass",
        "consumer_context_id": "citation-occurrence-123",
        "consumer_context_revision": (
            "ksdft2effmass-context:sha256:" + "a" * 64
        ),
        "consumer_alias": "higham1986",
        "consumer_relation_kind": "mathematical-claim-source",
        "lookup_kind": "doi",
        "lookup_value": "https://doi.org/10.1137/0907079",
        "idempotency_key": "resolve-higham-1986",
    }
    body.update(updates)
    return body


def _client(resolver: object | None) -> TestClient:
    """Mount only the router, including its request-error handler."""
    app = FastAPI()
    app.include_router(
        router=create_consumer_reference_resolution_router(resolver=resolver)
    )
    return TestClient(app)


def test__reference_resolution__returns_exact_owner_canonical_bytes(
    *,
    repository_root: Path,
) -> None:
    """POST the fixture request and require the exact pinned response bytes.

    Parameters
    ----------
    repository_root
        Checkout containing the independent owner snapshot. The injected
        resolver does not contact a provider or establish scientific validity.
    """
    fixture_path = (
        repository_root
        / "tests/projectkoios/api/routers/resources"
        / "consumer-reference-resolution"
        / "lowdin-candidate.snapshot.json"
    )
    expected = fixture_path.read_bytes()
    assert len(expected) == 2_370
    assert hashlib.sha256(expected).hexdigest() == (
        "348270243093f7738ccbbcc09d7af8e7b62db0e50ba8fea55a519b08659572ae"
    )
    snapshot = ConsumerReferenceResolutionSnapshot.from_json_bytes(
        content=expected
    )
    resolver = _Resolver(snapshot)

    response = _client(resolver).post(
        "/api/control/reference-resolutions",
        json={
            "consumer_scope_id": "projectkoios-formal",
            "consumer_context_id": "LOWDIN1950-LEM-003",
            "consumer_context_revision": None,
            "consumer_alias": "Lowdin1950",
            "consumer_relation_kind": "formal-claim-source",
            "lookup_kind": "doi",
            "lookup_value": "10.1063/1.1747632",
            "idempotency_key": "resolve-lowdin-1950",
        },
    )

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.headers["cache-control"] == "no-store"
    assert response.content == expected
    assert response.content.endswith(b"\n")
    assert not response.content.endswith(b"\n\n")
    assert b'"__projectkoios_type__": "tuple"' in response.content


def test__reference_resolution__preserves_idempotent_owner_identity() -> None:
    """Verify stable request identity, not durable replay."""
    resolver = _Resolver()
    client = _client(resolver)

    first = client.post(
        "/api/control/reference-resolutions",
        json=_request_body(),
    )
    second = client.post(
        "/api/control/reference-resolutions",
        json=_request_body(),
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.content == second.content
    assert resolver.requests[0].request_id == resolver.requests[1].request_id
    assert resolver.requests[0].idempotency_key == "resolve-higham-1986"


def test__reference_resolution__passes_opaque_consumer_context_and_query() -> (
    None
):
    """Keep caller context opaque while the owner trims query whitespace."""
    resolver = _Resolver()
    body = _request_body(
        lookup_kind="query",
        lookup_value="  Ohring Fig. 2.1  ",
        consumer_alias=None,
        consumer_relation_kind=None,
    )

    response = _client(resolver).post(
        "/api/control/reference-resolutions",
        json=body,
    )

    assert response.status_code == 200
    owner_request = resolver.requests[0]
    assert owner_request.consumer_scope_id == "ksdft2effmass"
    assert owner_request.consumer_context_id == "citation-occurrence-123"
    assert owner_request.lookup_value == "Ohring Fig. 2.1"
    assert owner_request.consumer_alias is None
    assert owner_request.consumer_relation_kind is None


@pytest.mark.parametrize(
    "body",
    (
        _request_body(lookup_kind="isbn"),
        _request_body(lookup_value="doi:"),
        _request_body(lookup_value="line\nbreak"),
        _request_body(consumer_scope_id="unsafe/scope"),
        _request_body(unexpected="private"),
        _request_body(idempotency_key=123),
    ),
    ids=(
        "kind",
        "doi",
        "control-character",
        "scope",
        "extra-field",
        "key-type",
    ),
)
def test__reference_resolution__sanitizes_invalid_requests(
    body: dict[str, object],
) -> None:
    """Reject malformed POSTs with the closed 422 envelope before resolution.

    Parameters
    ----------
    body
        One invalid field; the recording resolver must receive no requests.
    """
    resolver = _Resolver()

    response = _client(resolver).post(
        "/api/control/reference-resolutions",
        json=body,
    )

    assert response.status_code == 422
    assert response.json() == {
        "detail": "consumer reference resolution request is invalid"
    }
    assert "private" not in response.text
    assert resolver.requests == []


@pytest.mark.parametrize(
    ("failure", "expected_status", "expected_detail"),
    (
        (
            ReferenceResolutionIdempotencyConflict(_SECRET),
            409,
            "idempotency key conflicts with a prior request",
        ),
        (
            ReferenceResolutionPersistenceError(_SECRET),
            503,
            "consumer reference resolver is unavailable",
        ),
        (
            ReferenceResolutionProviderResponseError(_SECRET),
            502,
            "consumer reference resolver returned an invalid response",
        ),
        (
            ReferenceResolutionProviderUpstreamError(_SECRET),
            502,
            "consumer reference resolver returned an invalid response",
        ),
        (
            ReferenceResolutionProviderUnavailable(_SECRET),
            503,
            "consumer reference resolver is unavailable",
        ),
        (
            RuntimeError(_SECRET),
            500,
            "consumer reference resolution failed unexpectedly",
        ),
    ),
    ids=(
        "conflict",
        "storage",
        "response",
        "upstream",
        "unavailable",
        "unexpected",
    ),
)
def test__reference_resolution__sanitizes_resolver_failures(
    failure: BaseException,
    expected_status: int,
    expected_detail: str,
) -> None:
    """Map each injected exception to a fixed public response without its text.

    Parameters
    ----------
    failure
        Simulated failure carrying a private marker, not a live outage.
    expected_status
        HTTP status prescribed by the control contract.
    expected_detail
        Only allowed message in the response body.
    """
    response = _client(_Resolver(failure)).post(
        "/api/control/reference-resolutions",
        json=_request_body(),
    )

    assert response.status_code == expected_status
    assert response.json() == {"detail": expected_detail}
    assert _SECRET not in response.text


def test__reference_resolution__rejects_substituted_owner_snapshot() -> None:
    """A valid snapshot bound to another context must produce 502, not 200."""
    substituted_request = ConsumerReferenceResolutionRequest(
        consumer_scope_id="ksdft2effmass",
        consumer_context_id="different-context",
        lookup_kind=ReferenceResolutionLookupKind.DOI,
        lookup_value="10.1137/0907079",
        idempotency_key="resolve-higham-1986",
    )

    response = _client(_Resolver(_snapshot(substituted_request))).post(
        "/api/control/reference-resolutions",
        json=_request_body(),
    )

    assert response.status_code == 502
    assert response.json() == {
        "detail": "consumer reference resolver returned an invalid response"
    }


def test__reference_resolution__rejects_non_owner_projection() -> None:
    """Reject a mapping in place of a snapshot without echoing it."""
    response = _client(_Resolver({"snapshot_id": _SECRET})).post(
        "/api/control/reference-resolutions",
        json=_request_body(),
    )

    assert response.status_code == 502
    assert response.json() == {
        "detail": "consumer reference resolver returned an invalid response"
    }
    assert _SECRET not in response.text


def test__reference_resolution__validates_doi_before_availability() -> None:
    """An owner-invalid DOI must return 422 even with no resolver configured."""
    response = _client(None).post(
        url="/api/control/reference-resolutions",
        json=_request_body(lookup_value="doi:"),
    )
    assert response.status_code == 422
    assert response.json() == {
        "detail": "consumer reference resolution request is invalid"
    }


def test__reference_resolution__fails_closed_without_resolver() -> None:
    """A valid POST without an available resolver must return the fixed 503."""
    response = _client(None).post(
        "/api/control/reference-resolutions",
        json=_request_body(),
    )

    assert response.status_code == 503
    assert response.json() == {
        "detail": "consumer reference resolver is unavailable"
    }
