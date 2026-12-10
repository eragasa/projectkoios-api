from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
MOTHERSHIP_REVISION = "3ed348bb2dfd06ed5795ee2da836844007410035"
REFERENCES_REVISION = "b2892fb5347696ff24586456c19f4b17315fac49"


def test__package__pins_exact_semantic_model_and_renderer_owners() -> None:
    configuration: dict[str, Any] = tomllib.loads(
        (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )
    sources: dict[str, dict[str, str]] = configuration["tool"]["uv"]["sources"]
    lock = (ROOT / "uv.lock").read_text(encoding="utf-8")

    assert sources["projectkoios"]["rev"] == MOTHERSHIP_REVISION
    assert sources["projectkoios-rendering"]["rev"] == REFERENCES_REVISION
    assert MOTHERSHIP_REVISION in lock
    assert REFERENCES_REVISION in lock


def test__package__does_not_couple_legacy_or_scientific_producers() -> None:
    configuration: dict[str, Any] = tomllib.loads(
        (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )
    dependencies: list[str] = configuration["project"]["dependencies"]
    normalized = "\n".join(dependencies).lower()

    assert "projectkoios-applications" not in normalized
    assert "projectkoios-ingestion" not in normalized
    assert "projectkoios-search" not in normalized
    assert "projectkoios-simulations" not in normalized
    assert "projectkoios-references" not in normalized
