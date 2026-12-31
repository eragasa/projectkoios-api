"""Adapt CONTROL HTTP requests to References-owned, unreviewed observations."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response
from fastapi.routing import APIRoute
from projectkoios.api.consumer_reference_resolution_models import (
    ConsumerReferenceResolutionRequestModel,
    ConsumerReferenceResolutionResponse,
)
from projectkoios.api.error_models import ApiErrorResponse
from projectkoios.api.provider_boundary import (
    MalformedProviderProjection,
    UnexpectedProviderFailure,
    invoke_provider,
)
from projectkoios.api.provider_errors import (
    ProviderRequestConflict,
    ProviderUnavailable,
)
from projectkoios.references.resolution import (
    ConsumerReferenceResolutionRequest,
    ConsumerReferenceResolutionSnapshot,
    ConsumerReferenceResolver,
    ReferenceResolutionError,
    ReferenceResolutionIdempotencyConflict,
    ReferenceResolutionLookupKind,
    ReferenceResolutionPersistenceError,
    ReferenceResolutionProviderResponseError,
    ReferenceResolutionProviderUnavailable,
    ReferenceResolutionProviderUpstreamError,
)
from pydantic import ValidationError

_ERROR_RESPONSE: dict[str, Any] = {"model": ApiErrorResponse}
_RESPONSES: dict[int | str, dict[str, Any]] = {
    status.HTTP_409_CONFLICT: {
        **_ERROR_RESPONSE,
        "description": "The scoped idempotency key names another request.",
    },
    status.HTTP_422_UNPROCESSABLE_CONTENT: {
        **_ERROR_RESPONSE,
        "description": "The bounded consumer resolution request is invalid.",
    },
    status.HTTP_500_INTERNAL_SERVER_ERROR: {
        **_ERROR_RESPONSE,
        "description": "The consumer reference resolver failed unexpectedly.",
    },
    status.HTTP_502_BAD_GATEWAY: {
        **_ERROR_RESPONSE,
        "description": "The resolver returned an invalid or failed response.",
    },
    status.HTTP_503_SERVICE_UNAVAILABLE: {
        **_ERROR_RESPONSE,
        "description": "The consumer reference resolver is unavailable.",
    },
}


class ConsumerReferenceResolutionRoute(APIRoute):
    """Replace framework validation details with one stable safe error."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        """Hide input values when FastAPI rejects the body before dispatch."""
        original = super().get_route_handler()

        async def sanitized(request: Request) -> Response:
            try:
                return await original(request)
            except RequestValidationError:
                pass
            raise _invalid_request()

        return sanitized


def create_consumer_reference_resolution_router(
    resolver: ConsumerReferenceResolver | None,
) -> APIRouter:
    """Create the CONTROL-only consumer reference-resolution boundary.

    Parameters
    ----------
    resolver
        References action or ``None`` when resolution is disabled.

    Returns
    -------
    APIRouter
        One POST operation. Valid requests require a resolver, but invalid
        requests are rejected before consulting that capability.
    """

    router = APIRouter(
        prefix="/api/control/reference-resolutions",
        tags=["consumer-reference-resolution"],
        route_class=ConsumerReferenceResolutionRoute,
    )

    @router.post(
        "",
        response_model=ConsumerReferenceResolutionResponse,
        responses=_RESPONSES,
        description=(
            "Resolve one DOI or text query for an opaque consumer context. "
            "The response is provider observation only: it grants no identity "
            "acceptance, content transfer, or consumer-domain authority. The "
            "References owner may durably replay the exact snapshot under the "
            "scoped idempotency key. The successful body is the exact "
            "canonical snapshot serialized by that owner."
        ),
    )
    def resolve_reference(
        request: ConsumerReferenceResolutionRequestModel,
    ) -> Response:
        """Validate a lookup, then forward the exact correlated owner bytes."""
        try:
            owner_request = ConsumerReferenceResolutionRequest(
                consumer_scope_id=request.consumer_scope_id,
                consumer_context_id=request.consumer_context_id,
                consumer_context_revision=request.consumer_context_revision,
                consumer_alias=request.consumer_alias,
                consumer_relation_kind=request.consumer_relation_kind,
                lookup_kind=ReferenceResolutionLookupKind.from_wire(
                    request.lookup_kind
                ),
                lookup_value=request.lookup_value,
                idempotency_key=request.idempotency_key,
            )
        except (ReferenceResolutionError, TypeError, ValueError) as error:
            raise _invalid_request() from error

        owner = _require_resolver(resolver=resolver)
        try:
            snapshot = invoke_provider(
                call=lambda: _resolve(resolver=owner, request=owner_request)
            )
        except ProviderRequestConflict as error:
            raise _idempotency_conflict() from error
        except ProviderUnavailable as error:
            raise _resolver_unavailable() from error
        except MalformedProviderProjection as error:
            raise _invalid_resolver_response() from error
        except UnexpectedProviderFailure as error:
            raise _unexpected_failure() from error

        try:
            content = _validated_snapshot_bytes(
                value=snapshot,
                request=owner_request,
            )
        except (
            MalformedProviderProjection,
            ReferenceResolutionError,
            ValidationError,
        ) as error:
            raise _invalid_resolver_response() from error
        except Exception as error:
            raise _unexpected_failure() from error
        return Response(
            content=content,
            media_type="application/json",
            headers={"Cache-Control": "no-store"},
        )

    return router


def _resolve(
    resolver: ConsumerReferenceResolver,
    *,
    request: ConsumerReferenceResolutionRequest,
) -> ConsumerReferenceResolutionSnapshot:
    """Invoke once and translate owner failures to API provider categories."""
    try:
        return resolver.resolve(request=request)
    except ReferenceResolutionIdempotencyConflict as error:
        raise ProviderRequestConflict from error
    except (
        ReferenceResolutionPersistenceError,
        ReferenceResolutionProviderUnavailable,
    ) as error:
        raise ProviderUnavailable from error
    except (
        ReferenceResolutionProviderResponseError,
        ReferenceResolutionProviderUpstreamError,
        ReferenceResolutionError,
    ) as error:
        raise MalformedProviderProjection from error


def _validated_snapshot_bytes(
    value: object,
    *,
    request: ConsumerReferenceResolutionRequest,
) -> bytes:
    """Reject substituted or noncanonical responses without reserialization."""
    if (
        not isinstance(value, ConsumerReferenceResolutionSnapshot)
        or type(value) is not ConsumerReferenceResolutionSnapshot
    ):
        raise MalformedProviderProjection
    content: object = value.to_json_bytes()
    if type(content) is not bytes:
        raise MalformedProviderProjection
    replay = ConsumerReferenceResolutionSnapshot.from_json_bytes(
        content=content
    )
    if replay != value or replay.request != request:
        raise MalformedProviderProjection
    ConsumerReferenceResolutionResponse.model_validate_json(
        content,
        strict=True,
    )
    return content


def _require_resolver(
    resolver: ConsumerReferenceResolver | None,
) -> ConsumerReferenceResolver:
    """Return the configured resolver or report a sanitized 503."""
    if resolver is None:
        raise _resolver_unavailable()
    return resolver


def _idempotency_conflict() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="idempotency key conflicts with a prior request",
    )


def _invalid_request() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail="consumer reference resolution request is invalid",
    )


def _invalid_resolver_response() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="consumer reference resolver returned an invalid response",
    )


def _resolver_unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="consumer reference resolver is unavailable",
    )


def _unexpected_failure() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="consumer reference resolution failed unexpectedly",
    )
