"""Generate or verify the deterministic combined HTTP schema offline."""

from __future__ import annotations

import argparse
import json
import pathlib
from collections.abc import Sequence
from typing import Any

import fastapi
import projectkoios.api.app as application
import projectkoios.api.config as config

_DEFAULT_OUTPUT: pathlib.Path = pathlib.Path("openapi/control.openapi.json")


def combined_openapi_schema() -> dict[str, Any]:
    """Describe the combined profile without opening transcript artifacts.

    Returns
    -------
    dict
        FastAPI schema, not evidence of configured providers or deployment.
    """
    app: fastapi.FastAPI = application.ProjectKoiosApp.create_app(
        configuration=config.ProjectKoiosAppConfiguration(
            title="Project Koios",
            version="0.0.0",
            debug=False,
            deployment_profile=config.DeploymentProfile.CONTROL,
            # Generating a schema must not initialize the configured resolver
            # database or open a private transcript owner.
            consumer_reference_resolution=(
                config.ConsumerReferenceResolutionConfiguration(
                    database_root=None,
                    database_name="consumer-reference-resolution.sqlite3",
                    crossref_mailto=None,
                    openalex_api_key=None,
                )
            ),
            transcripts=config.TranscriptConfiguration(document_root=None),
            reference_page_resolution=config.ReferencePageResolutionConfiguration(
                corpus_root=None, resolution_root=None, multimodal_root=None
            ),
        )
    )
    return app.openapi()


def combined_openapi_bytes() -> bytes:
    """Encode a stable snapshot for repository and consumer comparison.

    Returns
    -------
    bytes
        Sorted UTF-8 JSON with two-space indentation and one final newline.
    """
    document: str = json.dumps(
        obj=combined_openapi_schema(),
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    )
    return f"{document}\n".encode()


def main(arguments: Sequence[str] | None = None) -> int:
    """Write or compare the generated contract.

    Parameters
    ----------
    arguments
        Explicit options for callers, or process arguments by default.

    Returns
    -------
    int
        Zero on success, one for an unreadable or divergent check target.

    Raises
    ------
    OSError
        The selected output cannot be created or written.
    """
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        description="Generate the deterministic combined API contract."
    )
    parser.add_argument("--output", type=pathlib.Path, default=_DEFAULT_OUTPUT)
    parser.add_argument("--check", action="store_true")
    options: argparse.Namespace = parser.parse_args(args=arguments)
    expected: bytes = combined_openapi_bytes()

    if options.check:
        try:
            observed: bytes = options.output.read_bytes()
        except OSError:
            return 1
        return 0 if observed == expected else 1

    options.output.parent.mkdir(parents=True, exist_ok=True)
    options.output.write_bytes(data=expected)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
