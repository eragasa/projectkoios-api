"""Check the built-in library fixture; opt into serving it with --serve."""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile

import tools.library_pilot.loopback as loopback
import tools.library_pilot.readiness as readiness
import tools.library_pilot.synthetic as synthetic


def main(*, arguments: tuple[str, ...]) -> int:
    """Run the isolated rehearsal without receiving any paths or documents.

    Parameters
    ----------
    arguments
        No arguments or ``--check`` for offline probes; ``--serve`` also
        offers the verified snapshot on loopback after removing scratch.

    Returns
    -------
    int
        Zero on success, one on refusal or failure, two for invalid usage.
        Neither input values nor backend diagnostics enter the report.
    """
    if arguments not in ((), ("--check",), ("--serve",)):
        print(
            "usage: python -m tools.library_pilot [--check | --serve]",
            file=sys.stderr,
        )
        return 2
    try:
        with tempfile.TemporaryDirectory(
            prefix="synthetic-library-"
        ) as scratch:
            result: readiness.VerifiedLibrary | readiness.Refusal = (
                readiness.ReadinessCheck().check(
                    evidence=synthetic.SyntheticBooks().prepare(
                        root=pathlib.Path(scratch).resolve()
                    )
                )
            )
        if isinstance(result, readiness.Refusal):
            print(
                json.dumps(
                    {"synthetic": True, "ready": False, "reason": result.value}
                )
            )
            return 1
        print(
            json.dumps(
                {
                    "synthetic": True,
                    "ready": True,
                    "indexed": 1,
                    "pending": 1,
                    "excluded": 1,
                    "indexed_pages": result.indexed_pages,
                    "searchable_pages": result.searchable_pages,
                }
            ),
            flush=True,
        )
        if arguments == ("--serve",):
            loopback.serve(library=result)
    except Exception:
        # Terminate at this command boundary, never retry or dump a traceback.
        print("synthetic pilot failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(arguments=tuple(sys.argv[1:])))
