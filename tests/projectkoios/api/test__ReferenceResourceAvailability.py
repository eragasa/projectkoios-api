"""Check ReferenceResourceAvailability against synthetic run bindings.

These routine software checks establish identity matching, not the existence
of files, correctness of a transcript, or permission to publish a resource.
"""

from __future__ import annotations

import projectkoios.api.reference_library as library
import pytest


class TestReferenceResourceAvailability:
    """Exercise link eligibility using declared source and transcript pairs."""

    def test__availability__requires_both_identity_components(self) -> None:
        """Bind a transcript to exactly one of two selected source files.

        Cross the two known pairs to simulate a changed run order. Neither
        the old position nor the old filename alone may recover either link.
        """
        resources: library.ReferenceResourceAvailability = (
            library.ReferenceResourceAvailability(
                source_documents=frozenset(
                    {("doc-01", "first.pdf"), ("doc-02", "second.pdf")}
                ),
                transcript_documents=frozenset({("doc-01", "first.pdf")}),
            )
        )
        assert resources.has_source(document_id="doc-01", filename="first.pdf")
        assert resources.has_transcript(
            document_id="doc-01", filename="first.pdf"
        )
        assert resources.has_source(document_id="doc-02", filename="second.pdf")
        assert not resources.has_transcript(
            document_id="doc-02", filename="second.pdf"
        )
        for document_id, filename in (
            ("doc-01", "second.pdf"),
            ("doc-02", "first.pdf"),
        ):
            assert not resources.has_source(
                document_id=document_id, filename=filename
            )
            assert not resources.has_transcript(
                document_id=document_id, filename=filename
            )

    @pytest.mark.parametrize(
        "document_id,filename",
        [
            pytest.param("doc-1", "first.pdf", id="short-identity"),
            pytest.param("doc-123456", "first.pdf", id="long-identity"),
            pytest.param("doc-٠١", "first.pdf", id="non-ascii-digits"),
            pytest.param("doc-01", "../first.pdf", id="parent-path"),
            pytest.param("doc-01", "sub\\first.pdf", id="windows-path"),
            pytest.param("doc-01", "first\x00.pdf", id="nul-in-name"),
        ],
    )
    def test__construction__rejects_invalid_resource_names(
        self, *, document_id: str, filename: str
    ) -> None:
        """Reject source keys outside the catalog's HTTP identity domain.

        Parameters
        ----------
        document_id, filename
            A single malformed ID or unsafe basename in an otherwise unique
            source set. Invalid keys must fail before any link lookup.
        """
        with pytest.raises(ValueError):
            library.ReferenceResourceAvailability(
                source_documents=frozenset({(document_id, filename)})
            )

    def test__construction__rejects_ambiguous_source_id(self) -> None:
        """Disallow two distinct files claiming the same run position.

        Both pairs are legal in isolation, but together they would make the
        document-only source URL ambiguous even for an exact filename match.
        """
        with pytest.raises(ValueError, match="unique"):
            library.ReferenceResourceAvailability(
                source_documents=frozenset(
                    {("doc-01", "first.pdf"), ("doc-01", "second.pdf")}
                )
            )

    def test__construction__rejects_orphan_transcript(self) -> None:
        """A matching ID does not authorize a different PDF's transcript.

        The candidate transcript has no matching source pair. Reject the
        binding rather than allowing it to point at the selected source.
        """
        with pytest.raises(ValueError, match="matching sources"):
            library.ReferenceResourceAvailability(
                source_documents=frozenset({("doc-01", "first.pdf")}),
                transcript_documents=frozenset({("doc-01", "second.pdf")}),
            )
