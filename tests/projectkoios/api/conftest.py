"""Isolate opt-in API composition tests from operator startup settings."""

from __future__ import annotations

import os

import projectkoios.api.config as config
import pytest


@pytest.fixture
def isolated_api_environment(
    *, monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """Disable configured stores before constructing any test applications.

    Parameters
    ----------
    monkeypatch
        Remove all ambient Koios settings, including optional resolver,
        intake and credential inputs, until this test finishes. Individual
        tests can then supply only the inputs whose behavior they exercise.
    tmp_path_factory
        Disposable home for defaults such as the organizer database. Do not
        put those files under a synthetic corpus or resolver directory.
    """
    for name in tuple(os.environ):
        if name.startswith("KOIOS_"):
            monkeypatch.delenv(name=name)
    monkeypatch.setenv(
        name="HOME", value=str(tmp_path_factory.mktemp(basename="api-home"))
    )


@pytest.fixture
def isolated_control_configuration(
    *,
    isolated_api_environment: None,
) -> config.ProjectKoiosAppConfiguration:
    """Disable all unrelated resolver and transcript storage explicitly.

    Parameters
    ----------
    isolated_api_environment
        Clear ambient credentials and other owner defaults before composition.

    Returns
    -------
    ProjectKoiosAppConfiguration
        CONTROL with no backing database, external credentials or documents.
        Processing tests replace only the three synthetic roots.
    """
    return config.ProjectKoiosAppConfiguration(
        deployment_profile=config.DeploymentProfile.CONTROL,
        consumer_reference_resolution=config.ConsumerReferenceResolutionConfiguration(
            database_root=None,
            database_name="consumer-reference-resolution.sqlite3",
            crossref_mailto=None,
            openalex_api_key=None,
        ),
        project_reference_intake=config.ProjectReferenceIntakeConfiguration(),
        transcripts=config.TranscriptConfiguration(document_root=None),
        reference_page_resolution=config.ReferencePageResolutionConfiguration(),
    )
