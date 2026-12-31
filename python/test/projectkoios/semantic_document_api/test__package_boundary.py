from __future__ import annotations

import pathlib
import tomllib
from typing import Any

import pytest

MOTHERSHIP_REVISION = "44c809723a1e073970b9698a4d998e9c62901f6a"
REFERENCES_REVISION = "c67eff7b7daf73834c8a6bd03a0aa0e8269d8def"


@pytest.fixture(scope="session")
def repository_root(pytestconfig: pytest.Config) -> pathlib.Path:
    """Resolve the isolated service package rather than the outer API root."""
    return pytestconfig.rootpath


def test__package__pins_exact_semantic_model_and_renderer_owners(
    *,
    repository_root: pathlib.Path,
) -> None:
    """Require the exact upstream Git paths and resolved revisions in both files.

    Parameters
    ----------
    repository_root
        Service checkout containing the manifest and independently resolved lock.
        This verifies source selection, not semantic equivalence of rendering.
    """
    configuration: dict[str, Any] = tomllib.loads(
        (repository_root / "pyproject.toml").read_text(encoding="utf-8")
    )
    sources: dict[str, dict[str, str]] = configuration["tool"]["uv"]["sources"]
    lock = tomllib.loads((repository_root / "uv.lock").read_text(encoding="utf-8"))
    core = "https://github.com/eragasa/projectkoios.git"
    references = "https://github.com/eragasa/projectkoios-references.git"
    assert sources["projectkoios"] == {"git": core, "rev": MOTHERSHIP_REVISION}
    assert sources["projectkoios-rendering"] == {
        "git": references,
        "rev": REFERENCES_REVISION,
        "subdirectory": "python/distributions/rendering",
    }
    expected = {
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
    *,
    repository_root: pathlib.Path,
) -> None:
    """Check direct package requirements, not the transitive runtime graph.

    Parameters
    ----------
    repository_root
        Isolated service root whose manifest must exclude producer packages.
    """
    configuration: dict[str, Any] = tomllib.loads(
        (repository_root / "pyproject.toml").read_text(encoding="utf-8")
    )
    dependencies: list[str] = configuration["project"]["dependencies"]
    normalized = "\n".join(dependencies).lower()

    assert "projectkoios-applications" not in normalized
    assert "projectkoios-ingestion" not in normalized
    assert "projectkoios-search" not in normalized
    assert "projectkoios-simulations" not in normalized
    assert "projectkoios-references" not in normalized
