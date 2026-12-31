# Control review contracts

## Scope and provenance

This repository owns the HTTP DTOs, router contracts, and deterministic OpenAPI
for the combined public and control surface. The current compatibility graph is
bound atomically to:

- Applications commit `c57124fc2063486bb846c4c2205235d63fb1bc57`
  (tree `9617d96e6baca5b53f71c10845d786a58119b6c0`) for the retained
  equation-review and transcript owner contracts;
- Project Koios `0.2.1` compatibility revision
  `44c809723a1e073970b9698a4d998e9c62901f6a` (tree
  `430c31529f6c84d4ba468c8bfabbc10f45b2c996`); and
- consolidated References workspace
  `c67eff7b7daf73834c8a6bd03a0aa0e8269d8def` (tree
  `d56473de298cd2f61441a9c6f060aa844906754c`) as the single source for
  References, Ingestion, Search and the Pybtex integration.

Applications `c57124f` retires its unsupported citation-document
custody/processing stack rather than restoring historical contracts through
aliases or compatibility shims. Its compact sorted UTF-8 artifact codec remains
an Applications-owned wire contract with exact golden-byte and SHA-256 tests.
The API retains the owner-neutral citation-document HTTP protocol but removes
its historical Applications-specific adapter.

The primary course/project repositories and the working organizer owner
integration are retained unchanged in behavior. The equation-review and
transcript boundaries are integrated around them; no equation owner persistence
is copied into this repository.

## Ownership boundary

The API owns only:

- Pydantic request and response DTOs;
- HTTP paths, query limits, status codes, and safe error envelopes;
- narrow `Protocol` ports for owner-supplied projections;
- a bounded path-free display projection for explicitly configured and
  owner-verified parsed transcripts;
- the explicit, content-addressed `pizzi2020` equation read boundary;
- narrow adapters to the Applications-owned deterministic queue/schema `3`
  append seams, with read compatibility for legacy equation schema-2 revisions;
- an owner-neutral citation-document provider protocol with no built-in current
  owner adapter;
- the [CONTROL reference-resolution transport](consumer-reference-resolution.md),
  which delegates provider lookup and durable replay to References; and
- `openapi/control.openapi.json`.

It does not scan equation files, ingest transcripts, process PDFs, or
reimplement equation persistence. The applications package alone validates and
appends human equation revisions. An unconfigured transcript collection is
empty; a configured but unavailable provider returns `503`. Public course/project
catalogs retain their
product-owned JSON repositories. Organizer status, control, and events retain
the preserved `projectkoios-agent` SQLite catalog owner selected by
`KOIOS_ORGANIZER_CATALOG` or `KOIOS_DATA_ROOT`.

Existing publication, GitHub, citation-review, literature-review, search, and
core behavior from the selected primary remains in place. The transcript owner
boundary revalidates returned DTOs and maps unavailable, malformed, and
unexpected provider results to safe fixed envelopes. Missing transcript
identities remain fixed `404` responses. Cancellation and process-exit
exceptions are not intercepted by that boundary.

## Organizer surface

The preserved endpoints are:

```text
GET /organizer/status
PUT /organizer/control
GET /organizer/events?after=0
GET /organizer/events/stream?after=0
```

The API translates the agent-owned status and events to HTTP DTOs. Event reads
use a nonnegative monotonic sequence cursor. The streaming route emits SSE
`organizer` events with the owner sequence as the event id, sends keepalives
when no event is available, polls once per second, and ends after client
disconnection. Control accepts only `on`, `pause`, or `off` and delegates mode
and lifecycle behavior to the configured `OrganizerCatalog`. No organizer
proposal route is introduced by this integration.

## Parsed transcript display surface

The read-only control endpoints are:

```text
GET /transcripts
GET /transcripts/{document_id}
```

`KOIOS_TRANSCRIPT_DOCUMENT_ROOT` may bind one completed document package. It has
no default, and neither the API nor Applications scans for package roots. An
unconfigured collection is the valid empty response `{"documents": []}`; an
unconfigured or nonmatching opaque detail identity is a fixed `404`.

The API calls the Applications-owned transcript projection and deliberately omits
its package, manifest, source, hash, and extraction evidence. The collection and
detail expose only opaque document/page identities, a bounded display name,
explicit `AUTOMATED_UNREVIEWED` status, physical page count, exact nullable
printed labels, and exact page text. Page IDs are owner-supplied operator-visible
opaque identities and are never client-derived. Empty text is valid and
preserved. Detail contains every physical page in the owner's authoritative
order: `page_index` is contiguous from zero, `physical_page` equals
`page_index + 1`, page identities
are unique, and the number of pages exactly equals `physical_page_count`.

A collection contains at most 10,001 distinct documents: the optional configured
package plus up to 10,000 owner-verified successful citation-document
transcript projections. A
document contains 1–10,000 pages, each page contains at most 1,000,000 text
characters, and total page text is limited to 10,000,000 characters. All DTOs
reject extra fields and all identities use the shared 256-character path-free
opaque-ID contract.
Provider unavailability maps to a fixed `503`, malformed owner projections to a
fixed `502`, and unexpected failures to a fixed `500`; private exception text is
never returned. This display surface does not mutate or claim human review and
is separate from the richer `/transcript-reviews` evidence surface below.

## Citation-document control surface

> **Local/private control warning:** these endpoints are for a single explicitly
> configured local operator. They are not an authenticated remote-user API and
> must not be exposed on an untrusted network. Custodied PDFs, extracted text,
> and processing evidence remain private owner data.

The bounded endpoints are:

```text
GET  /citation-documents
POST /citation-documents/{item_id}/source
POST /citation-documents/{item_id}/process-private
GET  /transcripts/{document_id}
```

The first route returns the exact References-owned catalog order and retains
bibliography membership, key resolution, identity projection, document
availability, source documents, and no-key source gaps as distinct fields.
Opaque owner identities are preserved verbatim. `not-observed` after completed
evaluation is the only missing-document state; `not-evaluated` is not treated as
missing. Responses expose neither filenames nor private paths.

Source receipt accepts exactly one raw `application/pdf` request body; there is
no multipart filename or extra-part surface. The API counts every received chunk
and spools only up to the exact **50,000,000-byte** transport limit before calling
an explicitly injected provider. That provider owns custody validation,
immutable storage, bounded reads, cleanup, authority, admission, and processing
semantics. Receipt creation does not imply citation linkage, admission, rights,
extraction, or processing.

`process-private` is a separate, explicit local-operator command against the
injected provider. The response is terminal: `SUCCEEDED`, `FAILED`, or
`INDETERMINATE`. There is no API-owned queue, background work, polling,
progress, workflow identity, Search lifecycle, automatic retry, overwrite, or
repair.
`INDETERMINATE` means publication may be partial or unknown and requires manual
reconciliation; it exposes no transcript projection.

The provider projection may preserve receipt/admission evidence,
`NOT_REQUESTED|SUCCEEDED|FAILED|INDETERMINATE` technical states,
`NOT_AVAILABLE|AUTOMATED_UNREVIEWED` transcript state, fixed `NOT_EVALUATED`
Search and human/scientific axes, and exact permitted actions. The API strictly
revalidates that bounded projection but does not infer or reconstruct owner
state.

Only one unambiguous owner-verified `SUCCEEDED` result receives a nullable
`transcript_document_id` and `OPEN_TRANSCRIPT` action through the existing
`GET /transcripts/{document_id}` projection. Citation routes do not create a
nested transcript route. The API owns only bounded transport, DTO translation, strict provider
revalidation, safe fixed error envelopes, and HTTP behavior. The injected
provider owns projection, custody, processing, persistence, and any
successful-transcript registry. The API no longer supplies the retired
Applications-specific citation-document adapter. Until another current owner is
explicitly injected, citation routes return fixed `503` owner-unavailable
responses.

## Transcript review surface

The read-only endpoints are:

```text
GET /transcript-reviews
GET /transcript-reviews/{document_id}
GET /transcript-reviews/{document_id}/source
GET /transcript-reviews/{document_id}/assets/{asset_id}
```

Queue and detail responses are review projections only. They contain opaque
identities, source evidence, artifact identities, review categories, geometry,
flags, and typed links; there is no ingestion bundle or filesystem model in the
API.

An injected transcript owner adapter may return path-free binary resources.
The source limit is exactly **100,000,000 bytes** and the preview limit is
exactly **20,000,000 bytes**. Resources must be nonempty exact `bytes`, and the
declared media type must match its magic signature: PDF `%PDF-`, the complete
8-byte PNG signature, JPEG `ff d8 ff`, or WebP `RIFF....WEBP`. Unknown,
spoofed, mismatched, empty, or oversized provider resources are fixed `502`
errors. Binary responses set `X-Content-Type-Options: nosniff` and
`Content-Disposition: inline`; provider filenames are never accepted or
exposed. Missing opaque identities map to safe `404` errors and owner-declared
unavailability maps to a safe `503`.

The current owner contract returns complete `bytes`, so a resource is fully
buffered once by the single-operator API boundary before the response is
constructed. This accepted memory cost is bounded by the exact limits above.
This contract does **not** claim streaming behavior.

All transcript identities are bounded path-free opaque values. Absolute or
path-like values, traversal, backslashes, controls, and overlength values are
rejected. Text and collection members, counts, artifact generations, page
numbers, and geometry all have explicit maxima. Region coordinates must be
finite, nonnegative, no greater than 1,000,000, and define positive area.
Document/item/link identities and aggregate counts are checked for consistency.

## Equation review surface

The control-only endpoints are:

```text
GET /equation-reviews?document_id=pizzi2020
GET /equation-reviews/{candidate_id}/region
PUT /equation-reviews/{candidate_id}/decision
```

Only one explicit completed `pizzi2020` document package is configurable:

```text
KOIOS_EQUATION_REVIEW_PIZZI2020_DOCUMENT_ROOT
```

The variable has no default. The removed bundle and separate region-root
variables are not runtime inputs. The control adapter binds the supplied path as
one local `AuthorizedRoot`; neither the API nor applications searches for other
document roots.

Every GET queue response comes from applications-owned
`project_equation_review_queue`. That read-only seam verifies the completion
identity and inventory, all eligible deterministic display/proposed candidates,
every review-tree artifact, and the latest schema-2 or schema-3 human revision.
It admits at most 256 candidates and supplies deterministic page/geometry/ID
ordering. The API revalidates and bounds the owner projection into path-free
DTOs containing:

- contract, package, source, document, and stable projection identities;
- total, decided, and pending counts;
- page and PDF-point region evidence plus the content-addressed PNG hash;
- native deterministic text and processor evidence;
- explicit `NOT_STARTED` or `AUTOMATED_UNREVIEWED` assistance, with immutable
  attempt, method, proposal, and proposal-hash provenance; and
- the latest decision, canonical accepted sources and hashes, and complete
  renderer provenance when schema 3 provides them.

Legacy schema-2 acceptance is exposed as `LEGACY_ACCEPTANCE` without invented
accepted source. Rejection and revision-required records expose no accepted
representation. The stable projection ID and complete JSON replay unchanged
when package and review content are unchanged. Queue-incomplete evidence maps to
typed `EQUATION_REVIEW_QUEUE_INCOMPLETE` (`503`), malformed owner evidence maps
to typed `EQUATION_REVIEW_QUEUE_MALFORMED` (`502`), and an unavailable explicit
root maps to typed owner unavailable (`503`), without exception text.

Region GET first resolves the candidate from the current owner queue, derives
its deterministic package key without scanning, and reads
`content/equations/regions/<key>/source/image.png` through descriptor-confined
`AuthorizedRoot` access. The body must be nonempty PNG bytes, no larger than
20,000,000 bytes, and exactly match the projected SHA-256. Responses are
`inline` and `nosniff`; paths and filenames are never returned.

An `ACCEPT_TRANSCRIPTION` request must name the displayed proposal hash and
carry canonical reviewer LaTeX, deterministic display mode, renderer
identity/version, and SHA-256 values for the rendered reviewer-LaTeX and
canonical Obsidian inputs. Reviewer LaTeX is the exact NFC-normalized math body:
no outer delimiters, edge whitespace, or carriage returns. The browser supplies
neither Obsidian Markdown nor receipt time. The owner derives canonical Markdown,
validates all evidence bindings, and exclusively appends schema 3. Typed stale
proposal/evidence/revision/render and concurrent-winner outcomes remain `409`.

After append, the API invokes the queue seam again and returns only the refreshed
latest revision when it exactly agrees with the immutable append receipt. It does
not construct a response from the stale pre-append projection. Assisted text
remains `automated_unreviewed`; human acceptance is a distinct append-only
revision.

## Deterministic OpenAPI

The combined document is generated from the control-profile FastAPI source:

```bash
python -m projectkoios.api.openapi \
  --output openapi/control.openapi.json
python -m projectkoios.api.openapi \
  --output openapi/control.openapi.json --check
```

Generation sorts all JSON keys and appends one newline. Tests assert
byte-for-byte repeatability, equality with the committed artifact, preservation
of public course/project and organizer status/control/event paths, and inclusion
of the transcript/equation contracts.

## Downstream Web migration requirement

This API change deliberately does not modify the Web repository. Before the Web
consumer moves to this contract, it must:

1. regenerate its schema/client from `openapi/control.openapi.json`;
2. preserve organizer status/control/event and SSE consumption against the
   generated organizer DTOs;
3. add transcript-review and equation-review proxy prefixes;
4. replace the provisional equation projection with the generated API types;
5. send required `expected_previous_revision` from the queue projection;
6. render and submit current reviewer LaTeX, display mode, renderer identity and
   version, and both rendered-input hashes, but never submit Obsidian Markdown;
7. never send `recorded_at_utc`;
8. expose only the path-free equation provenance projection in Debug &
   Provenance; and
9. handle typed `409` proposal/evidence/revision/render/concurrency outcomes,
   typed `502` malformed-queue outcomes, and typed `503`
   incomplete/unavailable outcomes.

## Declared dependency seam and hosted availability

The organizer runtime remains the primary dependency
`projectkoios-agent==0.0.0`, pinned in CI to commit
`e531cff8f65422d9c0cfab5aaa903c1ebdd778c0` (tree
`84b9182d5fffc594bae6520de49e77ee7e535cf8`). The private PDF-corpus owner
adapters are declared behind the retained API `equation-review-control` optional
extra. Public startup and an unconfigured control profile do not import
`projectkoios.applications`; only construction of a configured equation-review
or transcript control owner imports the owner chain. The only Applications
capability selected by that runtime extra is
`projectkoios-applications[pdf-corpus]==0.1.0.dev0` at exact commit
`c57124fc2063486bb846c4c2205235d63fb1bc57` (tree
`9617d96e6baca5b53f71c10845d786a58119b6c0`).

Dependency sources are declared directly because `uv` does not inherit source
mappings from another package. Project Koios is pinned to `0.2.1` at exact
compatibility revision `44c809723a1e073970b9698a4d998e9c62901f6a`.
References, Ingestion, Search and Pybtex integration resolve from consolidated
workspace revision `c67eff7b7daf73834c8a6bd03a0aa0e8269d8def`, at the root,
`packages/ingestion`, `packages/search` and `python/distributions/pybtex`,
respectively. There is no mixed
standalone Ingestion/Search graph, compatibility override, API dependency, or
source mapping for `projectkoios-simulations` or Physkit.

Applications `c57124f` owns the canonical unversioned transcript projection,
deterministic equation queue, canonical schema-3 reviewer math bodies, and its
compact artifact codec. It no longer owns the retired citation-document stack.
A guarded import/startup test proves that configured equation-review and
transcript control owners load through `[pdf-corpus]` while imports of
simulations and Physkit are rejected. The API contains no copied owner
persistence, PDF extraction, or artifact parsing code.

Hosted verification checks the exact Applications, Project Koios, References,
Agent, Obsidian, and Courses commits and trees before the locked API checks.
Source availability is fail-closed at checkout. These checks produce bounded
software-verification evidence only; they do not establish deployment,
authentication, live scope, v1 cutover, scientific correctness, or human
acceptance.
