"""Verify ReferenceResourceAvailability.has_source with synthetic bindings.

Routine software checks do not prove PDF existence or publication rights.
"""

from __future__ import annotations

import projectkoios.api.reference_library as library


class TestReferenceResourceAvailability:
    """Check source permissions against two selected run positions."""

    def test__has_source__requires_exact_binding(self) -> None:
        """A reordered selection cannot reuse a previous source link.

        Cross the declared filenames while retaining the same IDs. Only
        the two original pairs should resolve, without accessing any files.
        """
        resources: library.ReferenceResourceAvailability = (
            library.ReferenceResourceAvailability(
                source_documents=frozenset(
                    {("doc-01", "first.pdf"), ("doc-02", "second.pdf")}
                ),
            )
        )
        assert resources.has_source(document_id="doc-01", filename="first.pdf")
        assert resources.has_source(document_id="doc-02", filename="second.pdf")
        assert not resources.has_source(
            document_id="doc-01", filename="second.pdf"
        )
        assert not resources.has_source(
            document_id="doc-02", filename="first.pdf"
        )
