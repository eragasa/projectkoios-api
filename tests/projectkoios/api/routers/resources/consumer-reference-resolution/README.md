# Consumer reference-resolution HTTP fixture

`lowdin-candidate.snapshot.json` is copied byte-for-byte from the References
owner fixture at revision `e09e121a5f54e01f3b31b11cfa4234774293a9ba`.
It is the independent passthrough oracle for the API's HTTP 200 response.

- bytes: `2370`
- SHA-256: `348270243093f7738ccbbcc09d7af8e7b62db0e50ba8fea55a519b08659572ae`
- owner snapshot ID:
  `consumer-reference-resolution:sha256:2a36af079bb6c90df4c1e0c6cd6aee8962193b9181a495349bd9a95bc593af08`

The fixture is synthetic and non-authoritative. It contains no provider response
body, credential, local path, PDF content, consumer claim text, or acceptance
decision. Tests verify its fixed digest before owner decoding and do not generate
expected response bytes from the API implementation.
