# Project Koios semantic-document API

This independent Python service is the control-only external HTTP boundary for
semantic-document presentation. It retrieves an authoritative
`projectkoios.docs.semantic-document:v1` value from a configured provider API,
validates the exact wire contract with Mothership, and derives deterministic HTML
with `projectkoios-rendering`.

It is intentionally isolated from the legacy API environment. It does not install
Applications, Ingestion, Search, Simulations, or legacy References consumers, and
it does not reconstruct semantic documents from transcript page text.

## Runtime

Set `KOIOS_SEMANTIC_DOCUMENT_PROVIDER_URL` to an HTTPS origin or a loopback HTTP
origin. The provider contract is:

```text
GET {provider}/semantic-documents/{document_id}
Accept: application/json
200 Content-Type: application/json
body: projectkoios.docs.semantic-document:v1 JSON
```

An unset provider leaves the control endpoint registered but fail-closed with
HTTP 503.

```bash
cd python
uv sync --locked --extra dev
KOIOS_SEMANTIC_DOCUMENT_PROVIDER_URL=http://127.0.0.1:9000 \
  .venv/bin/uvicorn projectkoios.semantic_document_api.main:app \
  --host 127.0.0.1
```

The HTML endpoint is:

```text
GET /api/semantic-documents/{document_id}/html
```

Responses use deterministic UTF-8 HTML, restrictive CSP, `nosniff`, same-origin
resource policy, no-referrer policy, and `no-store`. Browser consumers must use direct
navigation or a sandboxed iframe; they must not inject the response with
`dangerouslySetInnerHTML`. This service grants no publication, public-routing, release,
or deployment authority.
