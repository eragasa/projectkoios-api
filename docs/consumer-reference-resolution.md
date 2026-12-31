# Consumer reference-resolution control contract

The CONTROL deployment profile exposes one provider-observation action:

```text
POST /api/control/reference-resolutions
Content-Type: application/json
```

The request carries only an opaque consumer scope and context, one DOI or text
query, an idempotency key, and optional alias/relation metadata. The API invokes
the References-owned `ConsumerReferenceResolver`; it does not interpret the
consumer context or grant reference identity acceptance.

A successful response is `application/json` containing the exact canonical
bytes produced by the owner snapshot's `to_json_bytes()` method, including its
single terminal newline. The API validates the owner snapshot and its strict
HTTP transfer schema before returning those unchanged bytes. Consumers that
need offline replay must retain the response bytes rather than reserializing the
parsed JSON.

This route implements no PDF or content transfer, bibliography acceptance, alias
acceptance, relation acceptance, or consumer-specific domain operation.
Candidate order remains provider order, and authority remains `not-reviewed`.
When configured, the References owner stores only the exact snapshot for durable
idempotency and process-restart offline replay; persistence schema and behavior
remain owner-owned rather than duplicated by the API.

Invalid request fields, including malformed DOIs, return a sanitized `422`
before the API checks whether a resolver is available. Reuse of one scoped
`(consumer_scope_id, idempotency_key)` for a different request returns a
sanitized `409`. Invalid or failed provider output returns `502`, unexpected
boundary failures return `500`, and unavailable provider or snapshot storage
returns `503`. Provider exceptions, credentials, local paths, and upstream
response bodies are never copied into the HTTP error envelope.

The PUBLIC profile neither registers this route nor constructs its resolver or
filesystem capability. To enable the default CONTROL resolver, configure
`KOIOS_REFERENCE_RESOLUTION_DATABASE_ROOT` as a local directory path without
symlink components. The optional
`KOIOS_REFERENCE_RESOLUTION_DATABASE_NAME` defaults to
`consumer-reference-resolution.sqlite3`. CONTROL then composes the
References-owned SQLite snapshot store, Crossref client, OpenAlex client, and
persisted resolver. Without a database root, the route remains registered but
fails closed with `503` unless a resolver is injected.

`KOIOS_CROSSREF_MAILTO` optionally configures the Crossref contact address, and
`KOIOS_OPENALEX_API_KEY` optionally supplies an OpenAlex credential. All paths
and credentials remain server-side. Construction initializes only the local
snapshot store and performs no startup network request; provider network access
occurs only when an uncached POST request is invoked.
