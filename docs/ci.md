# API GitHubTask sequence

`.github/workflows/ci.yml` expresses hosted software verification as an ordered
sequence of bounded `GitHubTask` steps. `GitHubTask` is a workflow naming and
review convention, not a new workflow engine, persisted task model, or
authorization record.

The root API sequence checks out the API candidate and the exact owner revisions
below, verifies each declared commit and tree, synchronizes `uv.lock`, validates
the public catalogs, checks formatting and Ruff, runs strict mypy, verifies the
committed deterministic OpenAPI document, runs the full API test suite, builds
sdist/wheel artifacts, and performs a fresh installed-wheel import smoke against
the same exact owner revisions.

A separate `semantic-document-api` job verifies the isolated package under
`python/` with its own lock, formatting, Ruff, mypy, pytest, and build steps.
That package remains independently packaged; it does not alter or inherit the
root API owner graph below.

## Immutable owner graph

| Source | Role | Exact commit | Exact tree |
|---|---|---|---|
| Applications | Configured equation/transcript owner | `c57124fc2063486bb846c4c2205235d63fb1bc57` | `9617d96e6baca5b53f71c10845d786a58119b6c0` |
| Project Koios | Core `0.2.1` compatibility revision and public catalogs | `44c809723a1e073970b9698a4d998e9c62901f6a` | `430c31529f6c84d4ba468c8bfabbc10f45b2c996` |
| References workspace | References, Ingestion, Search, Pybtex integration and Rendering owner | `5df27a6b7953f331c1c115fad1887cb889f425cd` | `ef747f2da0a3bcf5a761971e28f7447a557ce8be` |
| Agent | Organizer owner | `e531cff8f65422d9c0cfab5aaa903c1ebdd778c0` | `84b9182d5fffc594bae6520de49e77ee7e535cf8` |
| Obsidian | Obsidian integration owner | `21820e9fb06306960187cd5853c8b5da45bdcd55` | `8929f22f2753e027d2ca0af4c135b18edd8c7fe3` |
| Courses | Course-reference scope/order owner | `74174dc698a2a7c7d0ee09d80ea39a867d02fe62` | `83766ad879a26241d5b79a9dbd544f3dd4fdb6a3` |

The consolidated References workspace is one atomic source revision:

- `projectkoios-references` uses the repository root;
- `projectkoios-ingestion` uses `packages/ingestion`;
- `projectkoios-search` uses `packages/search`;
- `projectkoios-integration-pybtex` uses `python/distributions/pybtex`;
- the isolated semantic-document API uses `projectkoios-rendering` from
  `python/distributions/rendering`.

Both locks use the same core and References revisions. Neither selects the
historical standalone Ingestion or Search repository. The root wheel smoke
supplies Pybtex integration explicitly because source mappings do not propagate
through package dependencies.

Applications revision `c57124f` retires its unsupported citation-document
custody/processing stack while retaining the current equation and transcript
owner contracts. Its compact sorted UTF-8 artifact codec remains an
Applications-owned wire contract and is verified there with exact golden bytes
and SHA-256 evidence. The API therefore retains the owner-neutral
citation-document HTTP protocol but no longer carries the retired
Applications-specific adapter.

## Policy and claim boundaries

Materially changed Python code and tests follow the authoritative policies in:

- `projectkoios/specs/json/policy/python/code.json`; and
- `projectkoios/specs/json/policy/python/testing.json`.

Their Markdown renderings are generated documentation, not independent policy
sources. Policy adoption is incremental; CI does not require unrelated legacy
modules to be rewritten solely for naming or style taxonomy. GitHubTask 15
checks API source, the course-reference architecture tool and selected tests
for course authority, OpenAPI, owner pins, reference resources, deployment
profiles, CONTROL library admission and transcript processing. It is not a
repository-wide mypy pass. The CONTROL adapter tests use disposable SQLite
catalogs and generated PDF page projections through the pinned owner packages;
they do not require a private corpus or establish live admission.

The job has read-only repository permission, disables checkout credential
persistence, uploads no artifacts, and cancels obsolete runs for the same pull
request or branch. A failed task stops later tasks through normal GitHub Actions
behavior.

These tasks establish bounded software-verification evidence only. They do not
authorize or establish merge, deployment, authentication, live-scope
verification, v1 cutover, publication, scientific correctness, or human
acceptance.
