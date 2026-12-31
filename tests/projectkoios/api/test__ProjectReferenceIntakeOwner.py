from __future__ import annotations

import io
import sqlite3
from pathlib import Path

from projectkoios.api.project_reference_intake import (
    ProjectPdfBindingDisposition,
    ProjectPdfProvisionStatus,
    ProjectPdfReceiptDisposition,
)
from projectkoios.api.project_reference_intake_owner import (
    ConfiguredProjectReferenceIntakeOwner,
)
from projectkoios.references.adapters.sql.sqlite import (
    document_reference_store,
)
from projectkoios.references.document.reference.bibliography.metadata import (
    bibtex,
)
from projectkoios.references.document.reference.bibliography.record import (
    ReferenceRecord,
)
from projectkoios.references.document.reference.collections.collection import (
    ReferenceCollection,
)
from projectkoios.references.document.reference.collections.membership import (
    ReferenceCollectionMembership,
)
from projectkoios.references.document.reference.collections.pdf.requirement import (  # noqa: E501
    PdfRequirement,
)
from projectkoios.references.filesystem.root.capability import AuthorizedRoot
from projectkoios.references.filesystem.root.preflight.storage import (
    RootStorageClass,
)


def _root(*, path: Path, alias: str) -> AuthorizedRoot:
    return AuthorizedRoot.create(
        path=path,
        label=alias,
        root_alias=alias,
        storage_class=RootStorageClass.LOCAL,
    )


def test__configured_project_reference_intake_owner__lists_receives_and_binds(
    tmp_path: Path,
) -> None:
    """Verify missing metadata and an explicit binding for a synthetic entry.

    Parameters
    ----------
    tmp_path
        Isolated store roots. The supplied BibTeX fields and byte count are
        the expected projection; no actual project document is transferred.
    """
    database_root = tmp_path / "database"
    object_root = tmp_path / "objects"
    store = document_reference_store.SqliteDocumentReferenceStore(
        database_root=_root(path=database_root, alias="database"),
        database_name="references.sqlite3",
        metadata_builder=bibtex.BibtexReferenceDisplayMetadataBuilder(),
    )
    store.initialize()
    store.record_reference(
        reference=ReferenceRecord(
            citekey="example2026",
            bibtex_entry=(
                "@article{example2026, title={Example title}, "
                "author={Example, Alice}, year={2026}}"
            ),
        )
    )
    store.record_collection(
        collection=ReferenceCollection(
            collection_id="ksdft2effmass",
            source_id="sanitized-manuscript",
            source_revision="revision-1",
        )
    )
    store.record_membership(
        membership=ReferenceCollectionMembership(
            collection_id="ksdft2effmass",
            citekey="example2026",
            pdf_requirement=PdfRequirement.REQUIRED,
        )
    )
    owner = ConfiguredProjectReferenceIntakeOwner(
        database_root=database_root,
        database_name="references.sqlite3",
        object_root=object_root,
        max_pdf_bytes=1_000,
    )

    missing = owner.missing_pdfs()
    content = b"%PDF-1.7\nsanitized fixture\n%%EOF\n"
    provided = owner.provide_pdf(
        citekey="example2026",
        stream=io.BytesIO(content),
        declared_byte_size=len(content),
    )
    after = owner.missing_pdfs()

    assert missing.required_count == 1
    assert missing.bound_count == 0
    assert missing.missing[0].citekey == "example2026"
    assert missing.missing[0].title == "Example title"
    assert missing.missing[0].authors == ("Example, Alice",)
    assert missing.missing[0].year == "2026"
    assert provided.citekey == "example2026"
    assert provided.byte_size == len(content)
    assert provided.receipt_disposition is ProjectPdfReceiptDisposition.RECEIVED
    assert provided.provision_status is ProjectPdfProvisionStatus.BOUND
    assert provided.binding_disposition is ProjectPdfBindingDisposition.BOUND
    assert after.bound_count == 1
    assert after.missing == ()


def test__configured_project_reference_intake_owner__reports_received_unbound(
    tmp_path: Path,
) -> None:
    """Require two receipts but only one binding for conflicting PDF bytes.

    Parameters
    ----------
    tmp_path
        Synthetic local roots. Independent row counts check the receipt and
        binding distinction, not the scientific content of either object.
    """
    database_root = tmp_path / "database"
    object_root = tmp_path / "objects"
    store = document_reference_store.SqliteDocumentReferenceStore(
        database_root=_root(path=database_root, alias="database"),
        database_name="references.sqlite3",
        metadata_builder=bibtex.BibtexReferenceDisplayMetadataBuilder(),
    )
    store.initialize()
    store.record_reference(
        reference=ReferenceRecord(
            citekey="example2026",
            bibtex_entry="@article{example2026, title={Example title}}",
        )
    )
    store.record_collection(
        collection=ReferenceCollection(
            collection_id="ksdft2effmass",
            source_id="sanitized-manuscript",
            source_revision="revision-1",
        )
    )
    store.record_membership(
        membership=ReferenceCollectionMembership(
            collection_id="ksdft2effmass",
            citekey="example2026",
            pdf_requirement=PdfRequirement.REQUIRED,
        )
    )
    owner = ConfiguredProjectReferenceIntakeOwner(
        database_root=database_root,
        database_name="references.sqlite3",
        object_root=object_root,
        max_pdf_bytes=1_000,
    )
    first_content = b"%PDF-1.7\nfirst sanitized fixture\n%%EOF\n"
    second_content = b"%PDF-1.7\nsecond sanitized fixture\n%%EOF\n"

    first = owner.provide_pdf(
        citekey="example2026",
        stream=io.BytesIO(first_content),
        declared_byte_size=len(first_content),
    )
    conflict = owner.provide_pdf(
        citekey="example2026",
        stream=io.BytesIO(second_content),
        declared_byte_size=len(second_content),
    )

    assert first.provision_status is ProjectPdfProvisionStatus.BOUND
    assert (
        conflict.provision_status is ProjectPdfProvisionStatus.RECEIVED_UNBOUND
    )
    assert conflict.receipt_disposition is ProjectPdfReceiptDisposition.RECEIVED
    assert conflict.binding_disposition is None
    assert conflict.byte_size == len(second_content)
    assert len(tuple(object_root.iterdir())) == 2
    connection = sqlite3.connect(database_root / "references.sqlite3")
    try:
        assert connection.execute(
            "SELECT COUNT(*) FROM documents"
        ).fetchone() == (2,)
        assert connection.execute(
            "SELECT COUNT(*) FROM document_receipts"
        ).fetchone() == (2,)
        assert connection.execute(
            "SELECT COUNT(*) FROM reference_document_bindings"
        ).fetchone() == (1,)
    finally:
        connection.close()
