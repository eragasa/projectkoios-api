"""Check ReferenceResourceAvailability.has_transcript with synthetic pairs.

Routine software checks do not establish actual completion or publication.
"""

from __future__ import annotations

import projectkoios.api.reference_library as library


class TestReferenceResourceAvailability:
    """Distinguish a transcript binding from a source-only selection."""

    def test__has_transcript__requires_separate_admission(self) -> None:
        """Only the first of two sources has a declared transcript.

        Neither the other source nor a swapped filename may select it.
        These assertions exercise lookup, not the transcript's contents.
        """
        resources: library.ReferenceResourceAvailability = (
            library.ReferenceResourceAvailability(
                source_documents=frozenset(
                    {("doc-01", "first.pdf"), ("doc-02", "second.pdf")}
                ),
                transcript_documents=frozenset({("doc-01", "first.pdf")}),
            )
        )
        assert resources.has_transcript(
            document_id="doc-01", filename="first.pdf"
        )
        assert not resources.has_transcript(
            document_id="doc-02", filename="second.pdf"
        )
        assert not resources.has_transcript(
            document_id="doc-01", filename="second.pdf"
        )
        assert not resources.has_transcript(
            document_id="doc-02", filename="first.pdf"
        )
