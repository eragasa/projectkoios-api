"""Verify the isolated semantic-document service dependency boundary.

These routine software checks establish source selection, not rendering
correctness, installed-wheel provenance or deployment readiness.
"""

from __future__ import annotations

import pathlib
import tomllib
from typing import Any

import pytest

MOTHERSHIP_REVISION: str = "44c809723a1e073970b9698a4d998e9c62901f6a"
REFERENCES_REVISION: str = "5df27a6b7953f331c1c115fad1887cb889f425cd"


@pytest.fixture(scope="session")
def repository_root(*, pytestconfig: pytest.Config) -> pathlib.Path:
    """Locate the isolated service for both package boundary tests.

    Parameters
    ----------
    pytestconfig
        Active pytest invocation for the service, not the outer API.

    Returns
    -------
    pathlib.Path
        Session root containing the service manifest and lock.
    """
    return pytestconfig.rootpath


class TestPackageBoundary:
    """Compare declared sources and resolved dependencies with approved pins."""

    def test__package__pins_exact_semantic_model_and_renderer_owners(
        self, *, repository_root: pathlib.Path
    ) -> None:
        """Require the exact independent Git identities in both files.

        Parameters
        ----------
        repository_root
            Service checkout containing the manifest and independently resolved
            lock. A matching revision in the wrong subdirectory is not sufficient.
        """
        configuration: dict[str, Any] = tomllib.loads(
            (repository_root / "pyproject.toml").read_text(encoding="utf-8")
        )
        sources: dict[str, dict[str, str]] = configuration["tool"]["uv"]["sources"]
        lock: dict[str, Any] = tomllib.loads(
            (repository_root / "uv.lock").read_text(encoding="utf-8")
        )
        core: str = "https://github.com/eragasa/projectkoios.git"
        references: str = "https://github.com/eragasa/projectkoios-references.git"
        assert sources["projectkoios"] == {"git": core, "rev": MOTHERSHIP_REVISION}
        assert sources["projectkoios-rendering"] == {
            "git": references,
            "rev": REFERENCES_REVISION,
            "subdirectory": "python/distributions/rendering",
        }
        expected: dict[str, str] = {
            "projectkoios": f"{core}?rev={MOTHERSHIP_REVISION}#{MOTHERSHIP_REVISION}",
            "projectkoios-rendering": (
                f"{references}?subdirectory=python%2Fdistributions%2Frendering"
                f"&rev={REFERENCES_REVISION}#{REFERENCES_REVISION}"
            ),
        }
        for name, url in expected.items():
            assert [p["source"] for p in lock["package"] if p["name"] == name] == [
                {"git": url}
            ]

    def test__package__does_not_couple_legacy_or_scientific_producers(
        self, *, repository_root: pathlib.Path
    ) -> None:
        """Exclude producer packages from direct service requirements.

        Parameters
        ----------
        repository_root
            Isolated manifest to check against the prohibited package names.
            This does not constrain transitive runtime dependencies.
        """
        configuration: dict[str, Any] = tomllib.loads(
            (repository_root / "pyproject.toml").read_text(encoding="utf-8")
        )
        dependencies: list[str] = configuration["project"]["dependencies"]
        normalized: str = "\n".join(dependencies).lower()
        assert "projectkoios-applications" not in normalized
        assert "projectkoios-ingestion" not in normalized
        assert "projectkoios-search" not in normalized
        assert "projectkoios-simulations" not in normalized
        assert "projectkoios-references" not in normalized
