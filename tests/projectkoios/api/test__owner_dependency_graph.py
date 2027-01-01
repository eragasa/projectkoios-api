"""Check locked API dependency provenance, not runtime or release approval.

These routine software checks compare independent Git identities with the
manifest, CI, lockfile and owner documentation in the tested checkout.
"""

from __future__ import annotations

import pathlib
import tomllib
from typing import Any


class TestOwnerDependencyGraph:
    """Own exact dependency-graph provenance assertions."""

    def test__dependency_graph__uses_atomic_current_owner_revisions(
        self, *, repository_root: pathlib.Path
    ) -> None:
        """Check the manifest, lock, CI and docs against exact owner pins.

        Parameters
        ----------
        repository_root
            Active API checkout containing the four consumer artifacts.

        Notes
        -----
        This is repository provenance and software-verification evidence. It
        does not establish deployment, authentication, live scope, scientific
        correctness, or human acceptance.
        """

        project: dict[str, Any] = tomllib.loads(
            (repository_root / "pyproject.toml").read_text(encoding="utf-8")
        )
        lock: dict[str, Any] = tomllib.loads(
            (repository_root / "uv.lock").read_text(encoding="utf-8")
        )
        dependencies: list[str] = project["project"]["dependencies"]
        extra: list[str] = project["project"]["optional-dependencies"][
            "equation-review-control"
        ]
        development: list[str] = project["project"]["optional-dependencies"][
            "dev"
        ]
        sources: dict[str, dict[str, Any]] = project["tool"]["uv"]["sources"]
        locked_names: set[str] = {
            package["name"] for package in lock["package"]
        }
        workflow: str = (
            repository_root / ".github/workflows/ci.yml"
        ).read_text(encoding="utf-8")
        ci_document: str = (repository_root / "docs/ci.md").read_text(
            encoding="utf-8"
        )

        assert "projectkoios==0.2.1" in dependencies
        assert "projectkoios-agent==0.0.0" in dependencies
        assert "projectkoios-integration-pybtex==0.0.0" in dependencies
        assert "projectkoios-integration-pybtex" in locked_names
        assert not any(
            dependency.startswith("projectkoios-simulations")
            for dependency in dependencies
        )
        assert extra == [
            "projectkoios-applications[pdf-corpus]==0.1.0.dev0",
        ]
        assert "projectkoios-ingestion[pdf]==0.0.0" in development
        assert "projectkoios-simulations" not in sources
        assert sources["projectkoios"] == {
            "git": "https://github.com/eragasa/projectkoios.git",
            "rev": "44c809723a1e073970b9698a4d998e9c62901f6a",
        }
        assert sources["projectkoios-applications"] == {
            "git": ("https://github.com/eragasa/projectkoios-applications.git"),
            "rev": "c57124fc2063486bb846c4c2205235d63fb1bc57",
        }
        assert sources["projectkoios-ingestion"] == {
            "git": "https://github.com/eragasa/projectkoios-references.git",
            "rev": "5df27a6b7953f331c1c115fad1887cb889f425cd",
            "subdirectory": "packages/ingestion",
        }
        assert sources["projectkoios-references"] == {
            "git": "https://github.com/eragasa/projectkoios-references.git",
            "rev": "5df27a6b7953f331c1c115fad1887cb889f425cd",
        }
        assert sources["projectkoios-integration-pybtex"] == {
            "git": "https://github.com/eragasa/projectkoios-references.git",
            "rev": "5df27a6b7953f331c1c115fad1887cb889f425cd",
            "subdirectory": "python/distributions/pybtex",
        }
        assert sources["projectkoios-search"] == {
            "git": "https://github.com/eragasa/projectkoios-references.git",
            "rev": "5df27a6b7953f331c1c115fad1887cb889f425cd",
            "subdirectory": "packages/search",
        }
        assert sources["projectkoios-courses"] == {
            "git": "https://github.com/eragasa/projectkoios-courses.git",
            "rev": "74174dc698a2a7c7d0ee09d80ea39a867d02fe62",
        }
        for name in (
            "projectkoios",
            "projectkoios-applications",
            "projectkoios-courses",
            "projectkoios-references",
            "projectkoios-integration-pybtex",
            "projectkoios-ingestion",
            "projectkoios-search",
        ):
            source: dict[str, Any] = sources[name]
            revision: str = source["rev"]
            subdirectory: str | None = source.get("subdirectory")
            prefix: str = (
                "subdirectory=" + subdirectory.replace("/", "%2F") + "&"
                if subdirectory
                else ""
            )
            assert [
                package["source"]
                for package in lock["package"]
                if package["name"] == name
            ] == [{"git": f"{source['git']}?{prefix}rev={revision}#{revision}"}]
        assert not {"projectkoios-simulations", "physkit"} & locked_names
        assert "Check out published applications owner" in workflow
        assert 'root = Path("../projectkoios/public")' in workflow
        assert "projectkoios-public-catalogs" not in workflow
        assert "projectkoios-ingestion.git" not in workflow
        assert "repository: eragasa/projectkoios-search" not in workflow

        identities: tuple[str, ...] = (
            "c57124fc2063486bb846c4c2205235d63fb1bc57",
            "9617d96e6baca5b53f71c10845d786a58119b6c0",
            "44c809723a1e073970b9698a4d998e9c62901f6a",
            "430c31529f6c84d4ba468c8bfabbc10f45b2c996",
            "5df27a6b7953f331c1c115fad1887cb889f425cd",
            "ef747f2da0a3bcf5a761971e28f7447a557ce8be",
            "e531cff8f65422d9c0cfab5aaa903c1ebdd778c0",
            "84b9182d5fffc594bae6520de49e77ee7e535cf8",
            "21820e9fb06306960187cd5853c8b5da45bdcd55",
            "8929f22f2753e027d2ca0af4c135b18edd8c7fe3",
            "74174dc698a2a7c7d0ee09d80ea39a867d02fe62",
            "83766ad879a26241d5b79a9dbd544f3dd4fdb6a3",
        )
        for identity in identities:
            assert identity in workflow
            assert identity in ci_document

        retired_identities: tuple[str, ...] = (
            "c67eff7b7daf73834c8a6bd03a0aa0e8269d8def",
            "d56473de298cd2f61441a9c6f060aa844906754c",
            "781bdb58ce8ce7a4860edc66abaf190b42c91236",
            "30db4756049b762ec6ea9962d205424a66d699e3",
            "233f36900b9b44c943ecc5e27f2968ad4bee97ad",
            "1a7a0066b0116661c8bb688d494865d6e8797e0f",
        )
        for identity in retired_identities:
            assert identity not in workflow
            assert identity not in ci_document

        assert workflow.index("Check out published applications owner") < (
            workflow.index("Verify locked applications owner")
        )
        assert "projectkoios-simulations" not in workflow
