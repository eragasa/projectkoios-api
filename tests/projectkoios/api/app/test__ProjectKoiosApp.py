# dev/spike_fastapi_app_boundary/tests/app/test__ProjectKoiosApp.py

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from projectkoios.api.app import ProjectKoiosApp  # noqa: E402
from projectkoios.api.config import (  # noqa: E402
    ConsumerReferenceResolutionConfiguration,
    DeploymentProfile,
    ProjectKoiosAppConfiguration,
)
from projectkoios.api.course_reference_authority import (  # noqa: E402
    CourseReferenceAuthorityHttpActionsCreateActionizer,
    CourseReferenceAuthorityHttpActionsCreateRequest,
)


@dataclass(frozen=True)
class CreateAppCase:
    """
    Test case for ProjectKoiosApp.create_app().

    Each case supplies either no configuration or an explicit
    ProjectKoiosAppConfiguration.
    """

    configuration: ProjectKoiosAppConfiguration | None

    @property
    def expected(self) -> ProjectKoiosAppConfiguration:
        """
        Return the configuration that the created FastAPI app should use.

        If the test case provides a configuration, that configuration is the
        expected source of app metadata. If the test case provides None, the
        app should construct and use the default ProjectKoiosAppConfiguration.
        """

        return self.configuration or ProjectKoiosAppConfiguration()


CREATE_APP_CASES = [
    # Case 1:
    # No configuration is supplied. The app should fall back to the default
    # ProjectKoiosAppConfiguration.
    CreateAppCase(
        configuration=None,
    ),
    # Case 2:
    # A custom configuration is supplied. The created FastAPI app should use
    # these exact values.
    CreateAppCase(
        configuration=ProjectKoiosAppConfiguration(
            title="Custom Project Koios",
            version="1.2.3",
            debug=False,
        ),
    ),
]


def test__create_app__returns_fastapi_app() -> None:
    """
    ProjectKoiosApp.create_app() should return the ASGI application object.

    Uvicorn needs a FastAPI/ASGI app object. This test verifies that the
    class-level app factory produces that object.
    """

    app = ProjectKoiosApp.create_app()

    assert isinstance(app, FastAPI)


@pytest.mark.parametrize("case", CREATE_APP_CASES)
def test__create_app__uses_configuration(
    case: CreateAppCase,
) -> None:
    """
    ProjectKoiosApp.create_app() should configure the FastAPI app metadata.

    This test covers both construction paths:

    - configuration=None
    - configuration=ProjectKoiosAppConfiguration(...)

    The FastAPI app should receive its title, version, and debug flag from
    the expected ProjectKoiosAppConfiguration object.
    """

    app = ProjectKoiosApp.create_app(configuration=case.configuration)

    assert app.title == case.expected.title
    assert app.version == case.expected.version
    assert app.debug is case.expected.debug


def test__create_app__public_profile_excludes_control_routes() -> None:
    app = ProjectKoiosApp.create_app(
        configuration=ProjectKoiosAppConfiguration(
            deployment_profile=DeploymentProfile.PUBLIC
        )
    )
    paths = set(app.openapi()["paths"])

    assert "/api/courses" in paths
    assert "/api/projects" in paths
    assert "/api/publications" in paths
    assert "/search" not in paths
    assert "/github/tasks" not in paths
    assert "/citation-reviews" not in paths
    assert "/citation-documents" not in paths
    assert "/api/control/reference-resolutions" not in paths
    assert "/literature-review/progress" not in paths
    assert "/equation-reviews" not in paths
    assert "/transcripts" not in paths
    assert "/project-reference-intake/ksdft2effmass/missing-pdfs" not in paths
    assert "/courses/{course_id}/references" not in paths
    assert "/courses/{course_id}/references/{item_id}/decision" not in paths
    assert (
        "/courses/{course_id}/references/{item_id}/decision-preview"
        not in paths
    )
    assert (
        "/courses/{course_id}/references/{item_id}/asset-decision" not in paths
    )
    assert (
        "/courses/{course_id}/references/{item_id}/asset-decision-preview"
        not in paths
    )
    denied = TestClient(app).put(
        "/equation-reviews/pizzi2020:eq:001/decision",
        json={
            "disposition": "REJECT_CANDIDATE",
            "assistance_proposal_sha256": None,
            "note": "No public mutation.",
            "expected_previous_revision": 0,
        },
    )
    assert denied.status_code == 404
    assert app.state.deployment_profile == "public"


def test__create_app__control_authority_uses_server_actor_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configuration = ProjectKoiosAppConfiguration(
        deployment_profile=DeploymentProfile.CONTROL
    )
    authority_configuration = SimpleNamespace(
        scope=object(),
        runtime=object(),
        actor=object(),
    )
    object.__setattr__(
        configuration,
        "course_reference_authority",
        authority_configuration,
    )
    unavailable = CourseReferenceAuthorityHttpActionsCreateActionizer().action(
        request=CourseReferenceAuthorityHttpActionsCreateRequest(
            scope=None,
            configuration=None,
            actor=None,
        )
    )
    trusted_request = object()
    request_factory = Mock(return_value=trusted_request)
    action_factory = Mock()
    action_factory.return_value.action.return_value = unavailable
    monkeypatch.setattr(
        "projectkoios.api.app.CourseReferenceAuthorityHttpActionsCreateRequest",
        request_factory,
    )
    monkeypatch.setattr(
        "projectkoios.api.app.CourseReferenceAuthorityHttpActionsCreateActionizer",
        action_factory,
    )

    ProjectKoiosApp.create_app(configuration=configuration)

    request_factory.assert_called_once_with(
        scope=authority_configuration.scope,
        configuration=authority_configuration.runtime,
        actor=authority_configuration.actor,
    )
    action_factory.return_value.action.assert_called_once_with(
        request=trusted_request
    )


def test__create_app__public_profile_does_not_construct_reference_resolver(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    crossref_factory = Mock(side_effect=AssertionError("must not construct"))
    openalex_factory = Mock(side_effect=AssertionError("must not construct"))
    resolver_factory = Mock(side_effect=AssertionError("must not construct"))
    root_factory = Mock(side_effect=AssertionError("must not construct"))
    store_factory = Mock(side_effect=AssertionError("must not construct"))
    persisted_factory = Mock(side_effect=AssertionError("must not construct"))
    monkeypatch.setattr(
        "projectkoios.references.enrichment.CrossrefClient",
        crossref_factory,
    )
    monkeypatch.setattr(
        "projectkoios.references.openalex.create_openalex_works_provider",
        openalex_factory,
    )
    monkeypatch.setattr(
        "projectkoios.references.resolution."
        "ProviderBackedConsumerReferenceResolver",
        resolver_factory,
    )
    monkeypatch.setattr(
        "projectkoios.references.filesystem.root.capability."
        "AuthorizedRoot.create",
        root_factory,
    )
    monkeypatch.setattr(
        "projectkoios.references.adapters.sql.sqlite."
        "reference_resolution_snapshot_store."
        "SqliteConsumerReferenceResolutionSnapshotStore",
        store_factory,
    )
    monkeypatch.setattr(
        "projectkoios.references.resolution.PersistedConsumerReferenceResolver",
        persisted_factory,
    )

    app = ProjectKoiosApp.create_app(
        configuration=ProjectKoiosAppConfiguration(
            deployment_profile=DeploymentProfile.PUBLIC
        )
    )

    assert "/api/control/reference-resolutions" not in app.openapi()["paths"]
    crossref_factory.assert_not_called()
    openalex_factory.assert_not_called()
    resolver_factory.assert_not_called()
    root_factory.assert_not_called()
    store_factory.assert_not_called()
    persisted_factory.assert_not_called()


def test__create_app__control_constructs_server_owned_reference_resolver(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    crossref_provider = object()
    openalex_provider = object()
    provider_resolver = object()
    database_capability = object()
    snapshot_store = Mock()
    resolver = Mock()
    crossref_factory = Mock(return_value=crossref_provider)
    openalex_factory = Mock(return_value=openalex_provider)
    resolver_factory = Mock(return_value=provider_resolver)
    root_factory = Mock(return_value=database_capability)
    store_factory = Mock(return_value=snapshot_store)
    persisted_factory = Mock(return_value=resolver)
    monkeypatch.setattr(
        "projectkoios.references.enrichment.CrossrefClient",
        crossref_factory,
    )
    monkeypatch.setattr(
        "projectkoios.references.openalex.create_openalex_works_provider",
        openalex_factory,
    )
    monkeypatch.setattr(
        "projectkoios.references.resolution."
        "ProviderBackedConsumerReferenceResolver",
        resolver_factory,
    )
    monkeypatch.setattr(
        "projectkoios.references.filesystem.root.capability."
        "AuthorizedRoot.create",
        root_factory,
    )
    monkeypatch.setattr(
        "projectkoios.references.adapters.sql.sqlite."
        "reference_resolution_snapshot_store."
        "SqliteConsumerReferenceResolutionSnapshotStore",
        store_factory,
    )
    monkeypatch.setattr(
        "projectkoios.references.resolution.PersistedConsumerReferenceResolver",
        persisted_factory,
    )

    app = ProjectKoiosApp.create_app(
        configuration=ProjectKoiosAppConfiguration(
            deployment_profile=DeploymentProfile.CONTROL,
            consumer_reference_resolution=(
                ConsumerReferenceResolutionConfiguration(
                    database_root=tmp_path / "resolution-database",
                    database_name="resolution.sqlite3",
                    crossref_mailto="operator@example.test",
                    openalex_api_key="server-owned-key",
                )
            ),
        )
    )

    crossref_factory.assert_called_once_with(mailto="operator@example.test")
    openalex_factory.assert_called_once_with(api_key="server-owned-key")
    resolver_factory.assert_called_once_with(
        metadata_provider=crossref_provider,
        openalex_provider=openalex_provider,
    )
    root_factory.assert_called_once()
    root_arguments = root_factory.call_args.kwargs
    assert root_arguments["path"] == tmp_path / "resolution-database"
    assert root_arguments["root_alias"] == (
        "consumer-reference-resolution-database"
    )
    store_factory.assert_called_once_with(
        database_root=database_capability,
        database_name="resolution.sqlite3",
    )
    snapshot_store.initialize.assert_called_once_with()
    persisted_factory.assert_called_once_with(
        resolver=provider_resolver,
        repository=snapshot_store,
    )
    assert "/api/control/reference-resolutions" in app.openapi()["paths"]


def test__create_app__control_profile_includes_control_routes() -> None:
    app = ProjectKoiosApp.create_app(
        configuration=ProjectKoiosAppConfiguration(
            deployment_profile=DeploymentProfile.CONTROL
        )
    )
    paths = set(app.openapi()["paths"])

    assert "/api/courses" in paths
    assert "/api/projects" in paths
    assert "/api/publications" in paths
    assert "/search" in paths
    assert "/github/tasks" in paths
    assert "/citation-reviews" in paths
    assert "/citation-documents" in paths
    assert "/citation-documents/{item_id}/source" in paths
    assert "/citation-documents/{item_id}/process-private" in paths
    assert "/api/control/reference-resolutions" in paths
    assert "/literature-review/progress" in paths
    assert "/equation-reviews" in paths
    assert "/transcripts" in paths
    assert "/transcripts/{document_id}" in paths
    assert "/project-reference-intake/ksdft2effmass/missing-pdfs" in paths
    assert (
        "/project-reference-intake/ksdft2effmass/missing-pdfs/"
        "{citekey}/document"
    ) in paths
    assert "/courses/{course_id}/references" in paths
    assert "/courses/{course_id}/references/{item_id}/decision" in paths
    assert "/courses/{course_id}/references/{item_id}/decision-preview" in paths
    assert "/courses/{course_id}/references/{item_id}/asset-decision" in paths
    assert (
        "/courses/{course_id}/references/{item_id}/asset-decision-preview"
        in paths
    )
    client = TestClient(app)
    unavailable = client.get(
        "/project-reference-intake/ksdft2effmass/missing-pdfs"
    )
    assert unavailable.status_code == 503
    assert unavailable.json() == {"detail": "reference owner is unavailable"}
    authority_unavailable = client.get("/courses/dlsu.phy627m.gs1/references")
    assert authority_unavailable.status_code == 503
    assert authority_unavailable.json() == {
        "code": "OWNER_UNAVAILABLE",
        "detail": "reference owner is unavailable",
    }
    resolution_unavailable = client.post(
        "/api/control/reference-resolutions",
        json={
            "consumer_scope_id": "formal",
            "consumer_context_id": "LOWDIN1950-LEM-003",
            "lookup_kind": "doi",
            "lookup_value": "10.1063/1.1747632",
            "idempotency_key": "resolve-lowdin-1950",
        },
    )
    assert resolution_unavailable.status_code == 503
    assert resolution_unavailable.json() == {
        "detail": "consumer reference resolver is unavailable"
    }
    assert app.state.deployment_profile == "control"
