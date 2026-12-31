"""Exercise CONTROL resolution across the API and References SQLite store.

This offline integration check uses a frozen observation. It establishes no
provider availability, scientific validity, or crash-recovery guarantee.
"""

from __future__ import annotations

import hashlib
import pathlib
import unittest.mock

import pytest
import starlette.testclient
from projectkoios.api import app, config
from projectkoios.references.resolution import model, service


@pytest.mark.integration
def test__control_resolution__replays_after_app_recreation(
    *,
    tmp_path: pathlib.Path,
    repository_root: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Require exact replay and conflicts without another lookup.

    Parameters
    ----------
    tmp_path
        Fresh local database directory shared by two CONTROL instances.
    repository_root
        Checkout holding the independently pinned canonical DOI observation.
    monkeypatch
        Replace only provider resolution with a single-use reply. An extra
        lookup at startup, on replay or on conflict fails the call-count check.

    Notes
    -----
    Both apps use the configured SQLite composition, not an injected resolver.
    Reopening does not simulate a power loss or concurrent writes.
    """
    expected = (
        repository_root
        / "tests/projectkoios/api/routers/resources"
        / "consumer-reference-resolution"
        / "lowdin-candidate.snapshot.json"
    ).read_bytes()
    assert hashlib.sha256(expected).hexdigest() == (
        "348270243093f7738ccbbcc09d7af8e7b62db0e50ba8fea55a519b08659572ae"
    )
    snapshot = model.ConsumerReferenceResolutionSnapshot.from_json_bytes(
        content=expected
    )
    lookup = unittest.mock.Mock(side_effect=[snapshot])
    monkeypatch.setattr(
        target=service.ProviderBackedConsumerReferenceResolver,
        name="resolve",
        value=lookup,
    )
    configuration = config.ProjectKoiosAppConfiguration(
        deployment_profile=config.DeploymentProfile.CONTROL,
        consumer_reference_resolution=config.ConsumerReferenceResolutionConfiguration(
            database_root=tmp_path / "resolution",
            database_name="offline.sqlite3",
            crossref_mailto=None,
            openalex_api_key=None,
        ),
    )
    body = {
        "consumer_scope_id": "projectkoios-formal",
        "consumer_context_id": "LOWDIN1950-LEM-003",
        "consumer_alias": "Lowdin1950",
        "consumer_relation_kind": "formal-claim-source",
        "lookup_kind": "doi",
        "lookup_value": "10.1063/1.1747632",
        "idempotency_key": "resolve-lowdin-1950",
    }
    route = "/api/control/reference-resolutions"
    first = app.ProjectKoiosApp.create_app(configuration=configuration)
    lookup.assert_not_called()
    with starlette.testclient.TestClient(app=first) as client:
        response = client.post(url=route, json=body)
        assert response.status_code == 200
        assert response.content == expected
    lookup.assert_called_once_with(request=snapshot.request)

    reopened = app.ProjectKoiosApp.create_app(configuration=configuration)
    with starlette.testclient.TestClient(app=reopened) as client:
        replay = client.post(url=route, json=body)
        assert replay.status_code == 200
        assert replay.content == expected
        conflict = client.post(
            url=route, json={**body, "consumer_context_id": "different-context"}
        )
        assert conflict.status_code == 409
        assert conflict.json() == {
            "detail": "idempotency key conflicts with a prior request"
        }
    lookup.assert_called_once_with(request=snapshot.request)
