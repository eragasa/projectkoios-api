# projectkoios-api

FastAPI HTTP interface for Project Koios.

Repository routing is documented in `projectkoios-bootstrap/maps/repositories.md`.

## Deployment profiles

The API has two explicit profiles selected with `KOIOS_DEPLOYMENT_PROFILE`:

- `public` is the fail-closed default. It exposes core health and the public
  course, project, publication and reference catalogs, but does not construct
  or register search, processing or control-review services.
- `control` exposes the public endpoints plus private operational endpoints. It is
  intended for one operator on loopback or a separately protected private network.

```bash
KOIOS_DEPLOYMENT_PROFILE=public uvicorn projectkoios.api.main:app
KOIOS_DEPLOYMENT_PROFILE=control uvicorn projectkoios.api.main:app --host 127.0.0.1
```

The profile boundary is an API capability boundary, not browser-side hiding. A public
runtime does not have control routes in its OpenAPI document. The initial control
profile has no remote-user authentication layer and must not be exposed directly to
the public internet.

## External semantic-document presentation

The independently locked service under `python/` retrieves the authoritative
`projectkoios.docs.semantic-document:v1` wire profile from a configured external owner
API and returns deterministic safe HTML at
`GET /api/semantic-documents/{document_id}/html`. Its Python implementation and tests
use the repository-standard `python/src` and `python/test` layout.

This service is isolated from the legacy API dependency environment. It does not install
Applications, Ingestion, Search, Simulations, or old References consumers, and it never
reconstructs semantic content from transcript page text. The route remains control-only;
public routing, publication, release, and deployment require separate authorization.

## Reference catalog, page search and transcript processing

`GET /api/references` and `GET /api/references/{document_id}` are registered
in both profiles. The application chooses the audience; a request cannot
select CONTROL. The public API requires explicit `eligible` publication status
for every returned record and never projects an index reason, page coverage
or private resource links from the provider. With no provider it returns an
empty collection and `404` for detail. `PublicReferenceCatalog(reader=...)`
adapts the pinned References `ReferenceDocumentReader` for injection through
`ProjectKoiosApp.create_app(reference_catalog=...)`. That reader currently
admits **no** public documents. No registry or store is discovered on disk.

Catalog and detail responses preserve `review_status`. References reports
`recorded` when the candidate has a current technical review record or human
decision, and `not-established` otherwise. The status identifies neither the
reviewer nor the outcome. It does not establish human approval, identity,
citation acceptance, publication eligibility, search coverage or resource access.

CONTROL can opt into one in-memory `projectkoios.search.reference_library.ControlReferenceLibrary`
snapshot for both catalog reads and `GET /reference-search`. Supply the inputs
at application startup, not through an HTTP request:

```python
from projectkoios.api.app import ProjectKoiosApp
from projectkoios.api.config import DeploymentProfile, ProjectKoiosAppConfiguration
from projectkoios.api.reference_library import ControlReferenceLibraryInputs

app = ProjectKoiosApp.create_app(
    configuration=ProjectKoiosAppConfiguration(
        deployment_profile=DeploymentProfile.CONTROL,
    ),
    control_reference_library=ControlReferenceLibraryInputs(
        reader=reader, crosswalk=trusted_crosswalk, index=indexed_projections,
    ),
)
```

`reader` is an authorized `ReferenceDocumentReader`. The independent, trusted
`LibraryCrosswalk` must bind its complete registry ID and every document ID
and filename to indexed, pending or excluded status. Only indexed rows have
unique projection result pins. Supply a tuple of `IndexedProjection` records
with matching keys and fresh `PageProjectionChunkingRequest` evidence for
exactly those pins. Never infer admission from the index, filenames or queue
order. `()` declares no indexed rows; `None` means missing evidence. Rebuild
the application to replace the snapshot. PUBLIC ignores these CONTROL inputs.

Existing `reference_catalog` and `reference_search` ports remain available
instead of the snapshot; mixing them with it in CONTROL is a startup error.
No provider or missing storage/admission inputs return `503`. Inconsistent
evidence or unrepresentable owner statuses fail the whole snapshot with `502`;
unknown documents return `404` after admission. Invalid queries return `422`
(1–256 characters, 1–16 terms, limit 1–50, offset 0–1000). No store discovery
or generic search fallback runs. The snapshot adapter always withholds PDF,
transcript and reader links: search evidence does not independently verify
a selected processing run, matching ID and basename, or file availability.
The combined OpenAPI document describes HTTP contracts, not backend readiness.

Only CONTROL constructs the read-only `/transcript-processing` routes. Set
`KOIOS_REFERENCE_CORPUS_ROOT` and `KOIOS_REFERENCE_PAGE_RESOLUTION_ROOT` for
one selected corpus and queue. Missing required inputs return `503`. Read
`/runs/active` for short run-scoped document IDs. Under `/documents/{document_id}`,
`/source` serves the selected PDF, `/pages/{physical_page}/evidence` reads
queued page evidence, and `/transcript` and `/transcript/pages/{physical_page}`
read completed pages. `KOIOS_REFERENCE_MULTIMODAL_ROOT` optionally enables
page-scoped `/equations/{equation_id}/image` and `/figures/{figure_id}/image`
under the transcript page. Images require matching owner digests. These
routes neither start processing nor authorize publication.

The legacy queue records page updates, not a run ID or creation time. Its
`started_at_utc` is an estimate from the earliest remaining page update;
`run_id` is a display label derived from that estimate. Both can change
within the same selection, as can elapsed time. Do not persist or join on
this label. Stable run identity requires an authoritative owner contract.

The API verifies the complete PDF against the selected SHA-256 before serving
any range. Allow request-local temporary space for a verified copy (up to
1 GB per concurrent source request). Transcript reads reconcile the whole
page sequence against document size and queued evidence before filtering.
Optional enrichment is withheld on failed phases. A malformed projection
returns a fixed `502`, not a partial result or owner diagnostics.

## Public course catalog

`GET /api/courses` returns only public-safe course identity and migration-status
metadata. Configure its product-owned JSON source with `KOIOS_COURSE_CATALOG`. An unset
path produces an empty catalog; a configured missing, malformed, duplicate, or
contract-invalid catalog prevents application startup.

The contract distinguishes `inventory-only`, `review-candidate`, and `published`
materials. A review candidate is not publication approval. The catalog does not expose
course files, student records, grades, private feedback, or unreviewed third-party
material.

## Public project catalog

`GET /api/projects` returns only explicitly configured public project records. Configure
its product-owned JSON source with `KOIOS_PROJECT_CATALOG`. An unset path produces an
empty catalog; a configured missing, malformed, duplicate, or contract-invalid catalog
prevents application startup.

Each record separates purpose, principles, capability status, and explicit limitations.
The endpoint does not infer project status from private tasks, repositories, workflow
runs, or control-center state. Independent scientific applications retain authority
over their own claims and release lifecycles.

## Public publication catalog

`GET /api/publications` returns only explicitly published records. Configure its JSON
source with `KOIOS_PUBLICATION_CATALOG`. An unset path produces an empty public catalog;
a configured missing, malformed, duplicate, or schema-invalid catalog prevents
application startup.

The catalog uses schema version `1`:

```json
{
  "schema_version": "1",
  "publications": [
    {
      "id": "software.example-1",
      "slug": "example-1",
      "kind": "software",
      "title": "Example software",
      "summary": "A bounded public record.",
      "authors": ["Project Koios"],
      "published_on": "2026-09-22",
      "version": "1.0.0",
      "citation": "Project Koios (2026). Example software.",
      "topics": ["research software"],
      "claims": ["Declared software checks passed."],
      "limitations": ["No scientific validation is claimed."],
      "links": [
        {
          "label": "Repository",
          "url": "https://example.test/repository"
        }
      ]
    }
  ]
}
```

Catalog order is editorial order. Only records in this file are public; private tasks,
drafts, source paths, and review queues are not inferred or projected into it.

## Local citation review

The control profile exposes a human citation-review queue at `/citation-reviews`. It
reads a private review bundle and writes only explicit review decisions; it does not
edit manuscripts.

Default local paths are:

- `~/.local/share/projectkoios/citation-review/bundle.json`
- `~/.local/share/projectkoios/citation-review/decisions.sqlite3`
- `~/projectkoios/assets/references/ksdft2effmass/` for whitelisted source PDFs

The decision database is created with `0600` permissions. Source requests are
restricted to filenames already present in the review bundle.

## Local equation review

The control profile exposes the bounded `pizzi2020` equation-review queue at
`GET /equation-reviews?document_id=pizzi2020`, content-addressed region PNGs at
`GET /equation-reviews/{candidate_id}/region`, and human decisions at
`PUT /equation-reviews/{candidate_id}/decision`. One completed document package
root must be configured explicitly; there is no default path or root scanning:

```bash
KOIOS_EQUATION_REVIEW_PIZZI2020_DOCUMENT_ROOT=/private/pizzi2020/document
```

The applications-owned `project_equation_review_queue` seam verifies the
completed package, deterministic candidate inventory, review trees, and latest
schema-2/schema-3 revisions. The API projects every eligible candidate in owner
order, including explicit `NOT_STARTED` assistance, immutable assisted proposal
identity, native evidence, accepted representation hashes and render provenance,
a stable projection identity, and total/decided/pending counts. Output remains
bounded and path-free. Region bytes are read through the same authorized root
and must match the projected content hash.

New decisions remain schema 3. Acceptance requires canonical NFC reviewer
math-body LaTeX without outer delimiters, deterministic display mode, renderer
identity/version, and exact rendered-input hashes. The browser supplies neither
Obsidian Markdown nor receipt time. After append, the API reprojects the owner
queue and returns the refreshed latest revision rather than trusting the earlier
read. Assisted text remains `automated_unreviewed` until that explicit human
revision exists.

The owner adapters are declared by the retained `equation-review-control`
optional extra and imported only for configured PDF-corpus control capabilities.
Applications commit `c57124fc2063486bb846c4c2205235d63fb1bc57` preserves
`[pdf-corpus]` isolation from simulations/Physkit and owns the canonical
unversioned transcript projection and deterministic equation queue. The API uses
Project Koios `0.2.1` revision `44c8097` and consolidated References workspace
`c67eff7` for References, Ingestion, Search and the Pybtex integration. The
historical Applications citation-document custody/processing stack is retired
rather than restored through a compatibility layer.

## Local citation-document control

> This is a local/private single-operator control surface without remote-user
> authentication. Do not expose it on an untrusted network.

An explicitly injected citation-document owner enables:

```text
GET  /citation-documents
POST /citation-documents/{item_id}/source
POST /citation-documents/{item_id}/process-private
GET  /transcripts/{document_id}
```

The protocol preserves owner order, opaque IDs, no-key source gaps, and separate
bibliography, key-resolution, identity, document, receipt,
processing-admission, technical-ingestion, transcript, Search, and human states.
Only `not-observed` after complete evaluation is missing. Upload accepts one raw
`application/pdf` body with no filename or multipart surface and applies an exact
50,000,000-byte transport limit before calling the injected owner. Receipt does
not start processing or grant rights.

`process-private` is a separate synchronous local-operator command and returns
only `SUCCEEDED`, `FAILED`, or `INDETERMINATE`. There is no API-owned queue,
polling, progress, Search lifecycle, or automatic retry/repair. An indeterminate
result exposes no transcript. Only owner-verified success can be read through
the existing transcript detail route. The API no longer supplies the retired
Applications-specific adapter; with no current owner injected, citation-document
routes return a sanitized `503`.

## Parsed transcript display

The control profile exposes a minimal read-only transcript display at
`GET /transcripts` and `GET /transcripts/{document_id}`. One base completed
document package may be configured explicitly; successful citation documents
from an injected provider may be composed through that provider's verified
projection. There is no default path or directory discovery:

```bash
KOIOS_TRANSCRIPT_DOCUMENT_ROOT=/private/document-package
```

The applications-owned transcript projection verifies the configured completed
package before the API returns it. Responses contain only opaque document/page
identities, a display name, explicit `AUTOMATED_UNREVIEWED` status, exact ordered
page identity, exact nullable printed labels, and exact page text. Empty page text
is preserved. Paths, extraction configuration, manifests, hashes, and artifact
semantics are not exposed. An unconfigured collection is empty; a missing opaque
document identity is `404`, while unavailable or invalid owner projections use
sanitized provider errors.

## Consumer reference resolution

The CONTROL profile exposes `POST /api/control/reference-resolutions` for one
bounded DOI or text-query lookup tied to an opaque consumer scope/context and
idempotency key. The API delegates to the References-owned resolver and returns
its exact canonical snapshot bytes; candidates remain provider observations with
`not-reviewed` authority. This route performs no acceptance, PDF/content
transfer, or consumer-specific domain operation. A configured References-owned SQLite
store supplies scoped idempotency and exact process-restart replay without
moving persistence semantics into the API. PUBLIC omits the route and constructs
neither resolver nor filesystem capability.

Set `KOIOS_REFERENCE_RESOLUTION_DATABASE_ROOT` to enable the default CONTROL
composition; `KOIOS_REFERENCE_RESOLUTION_DATABASE_NAME` optionally changes its
bounded SQLite leaf name. CONTROL then composes server-owned Crossref and
OpenAlex clients without a startup network request. Optional
`KOIOS_CROSSREF_MAILTO` and `KOIOS_OPENALEX_API_KEY` configuration remains
server-side. The exact wire and sanitized failure contract is documented in
[`docs/consumer-reference-resolution.md`](docs/consumer-reference-resolution.md).

## ksdft2effmass missing-PDF intake

The CONTROL profile exposes a bounded missing-PDF list and raw PDF receipt route
for the `ksdft2effmass` reference collection. API composes References-owned
collection, receipt, and binding operations; it does not parse BibTeX, open
SQLite directly, or expose document hashes and private paths. The PUBLIC profile
contains neither route.

Configuration and exact behavior are documented in
[`docs/project-reference-intake-contract.md`](docs/project-reference-intake-contract.md).

## Live GitHubTask projection

The control profile exposes `GET /github/tasks`. Configure its explicit repository
allowlist with comma-separated canonical identities:

```bash
KOIOS_GITHUB_REPOSITORIES=eragasa/projectkoios-api,eragasa/projectkoios-web
```

The server invokes the authenticated `gh api` client without a shell and reads bounded
repository metadata, at most 20 open pull requests, the latest workflow run, and its
first 20 jobs. Only workflow steps whose names begin with `GitHubTask ` become ordered
tasks. GitHub URLs are reconstructed from validated repository and numeric identities.

The endpoint stores no cache or task state and exposes no mutation operation. Each
repository reports a bounded error kind instead of raw CLI output, credentials, or
private paths. An empty allowlist produces an empty projection. The public profile does
not construct the reader or expose the route.

## Organizer and transcript review

The control profile preserves the agent-backed organizer routes:
`GET /organizer/status`, `PUT /organizer/control`,
`GET /organizer/events`, and `GET /organizer/events/stream`. The configured
SQLite catalog remains owned by `projectkoios-agent`; the API does not duplicate
its state or lifecycle logic. `KOIOS_ORGANIZER_CATALOG` selects the catalog, or
it is derived from `KOIOS_DATA_ROOT`.

The transcript-review routes are bounded owner ports. Without an injected
transcript owner they return a safe `503`. Source PDFs and PNG/JPEG/WebP previews
are path-free, signature-checked exact bytes with explicit size limits. The
combined control contract and provenance are documented in
[`docs/control-review-contracts.md`](docs/control-review-contracts.md), and the
authoritative generated document is
[`openapi/control.openapi.json`](openapi/control.openapi.json).

## Continuous integration

Hosted verification is an ordered, read-only GitHubTask sequence documented in
[`docs/ci.md`](docs/ci.md). It checks out the exact published owner revisions,
verifies immutable owner identity where declared, and then runs the locked API
validation sequence.
