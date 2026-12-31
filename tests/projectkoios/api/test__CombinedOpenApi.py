from __future__ import annotations

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from projectkoios.api.app import ProjectKoiosApp
from projectkoios.api.config import (
    DeploymentProfile,
    OrganizerConfiguration,
    ProjectKoiosAppConfiguration,
)
from projectkoios.api.openapi import (
    combined_openapi_bytes,
    combined_openapi_schema,
)

_EXPECTED_PATHS = {
    "/",
    "/health",
    "/api/courses",
    "/api/projects",
    "/api/publications",
    "/api/references",
    "/api/references/{document_id}",
    "/reference-search",
    "/api/control/reference-resolutions",
    "/search",
    "/project-reference-intake/ksdft2effmass/missing-pdfs",
    ("/project-reference-intake/ksdft2effmass/missing-pdfs/{citekey}/document"),
    "/courses/{course_id}/references",
    "/courses/{course_id}/references/{item_id}/decision",
    "/courses/{course_id}/references/{item_id}/decision-preview",
    "/courses/{course_id}/references/{item_id}/asset-decision",
    "/courses/{course_id}/references/{item_id}/asset-decision-preview",
    "/github/tasks",
    "/citation-reviews",
    "/citation-reviews/sources/{source_name}",
    "/citation-reviews/{claim_id}",
    "/citation-reviews/{claim_id}/decision",
    "/citation-documents",
    "/citation-documents/{item_id}/source",
    "/citation-documents/{item_id}/process-private",
    "/literature-review/progress",
    "/literature-review/references",
    "/equation-reviews",
    "/equation-reviews/{candidate_id}/decision",
    "/equation-reviews/{candidate_id}/region",
    "/organizer/status",
    "/organizer/control",
    "/organizer/events",
    "/organizer/events/stream",
    "/transcript-reviews",
    "/transcript-reviews/{document_id}",
    "/transcript-reviews/{document_id}/source",
    "/transcript-reviews/{document_id}/assets/{asset_id}",
    "/transcripts",
    "/transcripts/{document_id}",
    "/transcript-processing/runs/active",
    "/transcript-processing/documents/{document_id}/source",
    "/transcript-processing/documents/{document_id}/transcript",
    (
        "/transcript-processing/documents/{document_id}/pages/"
        "{physical_page}/evidence"
    ),
    (
        "/transcript-processing/documents/{document_id}/transcript/pages/"
        "{physical_page}"
    ),
    (
        "/transcript-processing/documents/{document_id}/transcript/pages/"
        "{physical_page}/equations/{equation_id}/image"
    ),
    (
        "/transcript-processing/documents/{document_id}/transcript/pages/"
        "{physical_page}/figures/{figure_id}/image"
    ),
}


def test__combined_openapi__has_exact_integrated_paths_and_methods() -> None:
    schema = combined_openapi_schema()

    assert set(schema["paths"]) == _EXPECTED_PATHS
    expected_methods = {path: {"get"} for path in _EXPECTED_PATHS}
    expected_methods.update(
        {
            "/citation-reviews/{claim_id}/decision": {"put"},
            "/citation-documents/{item_id}/source": {"post"},
            "/courses/{course_id}/references/{item_id}/decision": {"put"},
            "/courses/{course_id}/references/{item_id}/decision-preview": {
                "post"
            },
            ("/courses/{course_id}/references/{item_id}/asset-decision"): {
                "put"
            },
            (
                "/courses/{course_id}/references/{item_id}/"
                "asset-decision-preview"
            ): {"post"},
            "/citation-documents/{item_id}/process-private": {"post"},
            "/equation-reviews/{candidate_id}/decision": {"put"},
            "/literature-review/references": {"get", "post"},
            "/organizer/control": {"put"},
            (
                "/project-reference-intake/ksdft2effmass/missing-pdfs/"
                "{citekey}/document"
            ): {"post"},
            "/search": {"post"},
            "/api/control/reference-resolutions": {"post"},
        }
    )
    observed_methods = {
        path: set(item) - {"parameters"}
        for path, item in schema["paths"].items()
    }
    assert observed_methods == expected_methods


def test__combined_openapi__publishes_consumer_resolution_contract() -> None:
    schema = combined_openapi_schema()
    operation = schema["paths"]["/api/control/reference-resolutions"]["post"]
    models = schema["components"]["schemas"]

    assert operation["requestBody"]["content"]["application/json"][
        "schema"
    ] == {
        "$ref": ("#/components/schemas/ConsumerReferenceResolutionRequestModel")
    }
    assert operation["responses"]["200"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/ConsumerReferenceResolutionResponse"}
    for code in ("409", "422", "500", "502", "503"):
        assert operation["responses"][code]["content"]["application/json"][
            "schema"
        ] == {"$ref": "#/components/schemas/ApiErrorResponse"}

    request = models["ConsumerReferenceResolutionRequestModel"]
    assert request["additionalProperties"] is False
    assert request["properties"]["lookup_kind"]["enum"] == ["doi", "query"]
    assert set(request["required"]) == {
        "consumer_scope_id",
        "consumer_context_id",
        "lookup_kind",
        "lookup_value",
        "idempotency_key",
    }

    response = models["ConsumerReferenceResolutionResponse"]
    assert response["additionalProperties"] is False
    assert response["properties"]["authority_status"]["const"] == (
        "not-reviewed"
    )
    assert response["properties"]["contract_id"]["const"] == (
        "projectkoios.references.consumer-reference-resolution"
    )
    candidates = models["ReferenceResolutionCandidatesTuple"]
    assert candidates["properties"]["__projectkoios_type__"]["const"] == (
        "tuple"
    )
    assert candidates["properties"]["items"]["maxItems"] == 100
    authors = models["ReferenceResolutionAuthorsTuple"]
    assert authors["properties"]["items"]["maxItems"] == 1_024
    reasons = models["ReferenceResolutionReasonsTuple"]
    assert reasons["properties"]["items"]["maxItems"] == 2


def test__combined_openapi__preserves_organizer_event_contracts() -> None:
    schema = combined_openapi_schema()
    schemas = schema["components"]["schemas"]

    event_response = schema["paths"]["/organizer/events"]["get"]["responses"][
        "200"
    ]["content"]["application/json"]["schema"]
    assert event_response == {
        "$ref": "#/components/schemas/OrganizerEventListResponse"
    }
    assert {"OrganizerEventResponse", "OrganizerEventListResponse"} <= set(
        schemas
    )
    assert "OrganizerProposalResponse" not in schemas


def test__combined_openapi__preserves_primary_public_catalog_models() -> None:
    schemas = combined_openapi_schema()["components"]["schemas"]
    code = schemas["PublicCourseRecord"]["properties"]["code"]

    assert code["type"] == "string"
    assert code["pattern"] == "^[A-Z0-9-]{2,32}$"
    assert "CourseCode" not in schemas


def test__combined_openapi__documents_transcript_binary_errors_and_limits() -> (
    None
):
    schema = combined_openapi_schema()
    source = schema["paths"]["/transcript-reviews/{document_id}/source"]["get"]
    preview = schema["paths"][
        "/transcript-reviews/{document_id}/assets/{asset_id}"
    ]["get"]

    source_schema = source["responses"]["200"]["content"]["application/pdf"][
        "schema"
    ]
    assert source_schema == {
        "format": "binary",
        "minLength": 1,
        "type": "string",
        "x-maximum-bytes": 100_000_000,
    }
    for media_type in ("image/jpeg", "image/png", "image/webp"):
        assert (
            preview["responses"]["200"]["content"][media_type]["schema"][
                "x-maximum-bytes"
            ]
            == 20_000_000
        )
    for operation in (source, preview):
        assert (
            "fully buffered in memory"
            in operation["responses"]["200"]["description"]
        )
        headers = operation["responses"]["200"]["headers"]
        assert headers["Content-Disposition"]["schema"]["const"] == "inline"
        assert headers["X-Content-Type-Options"]["schema"]["const"] == (
            "nosniff"
        )
        for code in ("404", "500", "502", "503"):
            assert operation["responses"][code]["content"]["application/json"][
                "schema"
            ] == {"$ref": "#/components/schemas/ApiErrorResponse"}


def test__combined_openapi__publishes_transcript_display_contract() -> None:
    schema = combined_openapi_schema()
    collection = schema["paths"]["/transcripts"]["get"]
    detail = schema["paths"]["/transcripts/{document_id}"]["get"]
    models = schema["components"]["schemas"]

    assert collection["responses"]["200"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/TranscriptCollectionResponse"}
    assert detail["responses"]["200"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/TranscriptDocumentResponse"}
    assert models["TranscriptStatus"]["enum"] == ["AUTOMATED_UNREVIEWED"]
    assert (
        models["TranscriptCollectionResponse"]["properties"]["documents"][
            "maxItems"
        ]
        == 10_001
    )
    document = models["TranscriptDocumentResponse"]
    assert document["properties"]["physical_page_count"] == {
        "maximum": 10_000.0,
        "minimum": 1,
        "title": "Physical Page Count",
        "type": "integer",
    }
    assert document["properties"]["pages"]["minItems"] == 1
    assert document["properties"]["pages"]["maxItems"] == 10_000
    page = models["TranscriptPageResponse"]
    assert set(page["required"]) == {
        "page_id",
        "page_index",
        "physical_page",
        "printed_page_label",
        "text",
    }
    assert page["properties"]["text"]["maxLength"] == 1_000_000
    for operation, codes in (
        (collection, ("500", "502", "503")),
        (detail, ("404", "500", "502", "503")),
    ):
        for code in codes:
            assert operation["responses"][code]["content"]["application/json"][
                "schema"
            ] == {"$ref": "#/components/schemas/ApiErrorResponse"}


def test__combined_openapi__publishes_citation_document_control_contract() -> (
    None
):
    schema = combined_openapi_schema()
    models = schema["components"]["schemas"]
    catalog = schema["paths"]["/citation-documents"]["get"]
    upload = schema["paths"]["/citation-documents/{item_id}/source"]["post"]
    process = schema["paths"]["/citation-documents/{item_id}/process-private"][
        "post"
    ]

    assert "Local/private" in catalog["description"]
    assert "Local/private" in upload["description"]
    assert "synchronous" in process["description"]
    assert models["CitationBibliographyMembershipStatus"]["enum"] == [
        "defined",
        "undefined",
        "not-evaluated",
    ]
    assert models["CitationKeyResolutionStatus"]["enum"] == [
        "resolved",
        "ambiguous",
        "unresolved",
    ]
    assert models["CitationDocumentAvailabilityStatus"]["enum"] == [
        "not-evaluated",
        "not-observed",
        "available-unverified-linkage",
        "available-linked",
        "ambiguous",
        "inaccessible",
    ]
    assert models["CitationDocumentTerminalStatus"]["enum"] == [
        "SUCCEEDED",
        "FAILED",
        "INDETERMINATE",
    ]
    assert models["CitationDocumentTechnicalIngestionStatus"]["enum"] == [
        "NOT_REQUESTED",
        "SUCCEEDED",
        "FAILED",
        "INDETERMINATE",
    ]
    assert models["CitationDocumentTranscriptStatus"]["enum"] == [
        "NOT_AVAILABLE",
        "AUTOMATED_UNREVIEWED",
    ]
    projection = models["CitationDocumentProjectionResponse"]
    assert "source_gaps" in projection["properties"]
    assert "source_documents" in projection["properties"]
    item = models["CitationDocumentItemResponse"]["properties"]
    assert {
        "private_receipt_status",
        "private_processing_admission_status",
        "technical_ingestion_status",
        "technical_ingestion_statuses",
        "processing_results",
        "transcript_status",
        "transcript_document_id",
        "search_indexing_status",
        "human_scientific_acceptance_status",
        "allowed_actions",
    } <= set(item)
    for operation in (upload, process):
        item_id = next(
            parameter
            for parameter in operation["parameters"]
            if parameter["name"] == "item_id"
        )["schema"]
        assert item_id["minLength"] == 1
        assert item_id["maxLength"] == 256
        assert item_id["pattern"] == (r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$")
    upload_body = upload["requestBody"]["content"]["application/pdf"]["schema"]
    assert upload_body["format"] == "binary"
    assert upload_body["x-maximum-bytes"] == 50_000_000
    process_body = process["requestBody"]["content"]["application/json"][
        "schema"
    ]
    assert process_body["type"] == "object"
    assert process_body["x-maximum-bytes"] == 64_000
    assert "$ref" not in json.dumps(process_body)
    assert set(upload["responses"]) >= {
        "200",
        "404",
        "409",
        "413",
        "415",
        "422",
        "500",
        "502",
        "503",
    }
    assert set(process["responses"]) >= {
        "200",
        "400",
        "404",
        "409",
        "413",
        "415",
        "422",
        "500",
        "502",
        "503",
    }
    for operation in (catalog, upload, process):
        for code, response in operation["responses"].items():
            if code == "200":
                continue
            content = response.get("content", {})
            if "application/json" in content:
                assert content["application/json"]["schema"] != {
                    "$ref": "#/components/schemas/HTTPValidationError"
                }
    encoded = json.dumps(
        {
            "paths": {
                key: value
                for key, value in schema["paths"].items()
                if key.startswith("/citation-documents")
            },
            "terminal": models["CitationDocumentTerminalStatus"],
        },
        sort_keys=True,
    )
    assert "QUEUED" not in encoded
    assert "RUNNING" not in encoded
    assert "workflow_id" not in encoded


def test__combined_openapi__publishes_safe_equation_review_boundary() -> None:
    schema = combined_openapi_schema()
    queue = schema["paths"]["/equation-reviews"]["get"]
    region = schema["paths"]["/equation-reviews/{candidate_id}/region"]["get"]
    decision = schema["paths"]["/equation-reviews/{candidate_id}/decision"][
        "put"
    ]

    document_id = next(
        parameter
        for parameter in queue["parameters"]
        if parameter["name"] == "document_id"
    )
    assert document_id["required"] is True
    assert queue["responses"]["200"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/EquationReviewQueueResponse"}
    assert set(region["responses"]["200"]["content"]) == {"image/png"}
    for media in region["responses"]["200"]["content"].values():
        assert media["schema"]["x-maximum-bytes"] == 20_000_000
    assert decision["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/EquationReviewDecisionRequest"
    }
    assert decision["responses"]["200"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/EquationReviewDecisionResponse"}

    request = schema["components"]["schemas"]["EquationReviewDecisionRequest"]
    assert "recorded_at_utc" not in request["properties"]
    assert "obsidian_markdown" not in request["properties"]
    assert (
        request["properties"]["reviewer_latex"]["anyOf"][0]["maxLength"]
        == 100_000
    )
    assert request["properties"]["display_mode"]["anyOf"][0] == {
        "$ref": "#/components/schemas/EquationDisplayMode"
    }
    assert request["properties"]["render_confirmation"]["anyOf"][0] == {
        "$ref": "#/components/schemas/EquationRenderConfirmation"
    }
    assert request["properties"]["expected_previous_revision"] == {
        "exclusiveMaximum": 9_999.0,
        "minimum": 0,
        "title": "Expected Previous Revision",
        "type": "integer",
    }
    assert {
        "expected_previous_revision",
        "reviewer_latex",
        "display_mode",
        "render_confirmation",
    } <= set(request["required"])

    candidate = schema["components"]["schemas"][
        "EquationReviewCandidateResponse"
    ]
    assert {
        "status",
        "current_revision",
        "expected_previous_revision",
        "display_mode",
    } <= set(candidate["required"])
    response = schema["components"]["schemas"]["EquationReviewDecisionResponse"]
    assert {
        "schema_version",
        "revision_id",
        "recorded_at_utc",
        "reviewer_latex",
        "reviewer_latex_sha256",
        "obsidian_markdown",
        "obsidian_markdown_sha256",
        "render_confirmation",
    } <= set(response["required"])
    proposed = schema["components"]["schemas"][
        "ProposedEquationAssistanceResponse"
    ]
    assert {
        "attempt_id",
        "method",
        "proposal_sha256",
        "proposed_latex",
    } <= set(proposed["required"])
    assert "model_provenance" not in proposed["properties"]
    unassisted = schema["components"]["schemas"][
        "UnassistedEquationProposalResponse"
    ]
    assert unassisted["properties"]["status"]["const"] == "NOT_STARTED"
    failures = schema["components"]["schemas"]["EquationReviewFailureCode"]
    assert {
        "EQUATION_REVIEW_REVIEWER_LATEX_NONCANONICAL",
        "EQUATION_REVIEW_RENDER_STALE",
        "EQUATION_REVIEW_EDIT_AFTER_RENDER",
        "EQUATION_REVIEW_QUEUE_INCOMPLETE",
        "EQUATION_REVIEW_QUEUE_MALFORMED",
    } <= set(failures["enum"])
    queue_response = schema["components"]["schemas"][
        "EquationReviewQueueResponse"
    ]
    assert queue_response["properties"]["items"]["maxItems"] == 256
    assert {
        "contract_id",
        "schema_version",
        "projection_id",
        "package_id",
        "source_sha256",
        "total",
        "decided",
        "pending",
    } <= set(queue_response["required"])
    for code in ("409", "502", "503"):
        assert decision["responses"][code]["content"]["application/json"][
            "schema"
        ] == {"$ref": "#/components/schemas/EquationReviewFailureResponse"}


def test__combined_openapi__publishes_course_reference_authority_contract() -> (
    None
):
    schema = combined_openapi_schema()
    models = schema["components"]["schemas"]
    queue = schema["paths"]["/courses/{course_id}/references"]["get"]
    identity = schema["paths"][
        "/courses/{course_id}/references/{item_id}/decision"
    ]["put"]
    identity_preview = schema["paths"][
        "/courses/{course_id}/references/{item_id}/decision-preview"
    ]["post"]
    asset = schema["paths"][
        "/courses/{course_id}/references/{item_id}/asset-decision"
    ]["put"]
    asset_preview = schema["paths"][
        "/courses/{course_id}/references/{item_id}/asset-decision-preview"
    ]["post"]

    assert queue["responses"]["200"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/CourseReferenceQueueResponse"}
    assert identity["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/IdentityDecisionRequest"
    }
    assert identity_preview["requestBody"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/IdentityDecisionPreviewRequest"}
    assert identity_preview["responses"]["200"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/IdentityDecisionPreviewResponse"}
    assert asset["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/AssetDecisionRequest"
    }
    assert asset_preview["requestBody"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/AssetDecisionPreviewRequest"}
    assert asset_preview["responses"]["200"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/AssetDecisionPreviewResponse"}
    for request_model in ("IdentityDecisionRequest", "AssetDecisionRequest"):
        assert "idempotency_key" in models[request_model]["required"]
        assert "expected_preview_id" in models[request_model]["required"]
        assert "expected_preview_result_id" in models[request_model]["required"]
        assert "actor" not in models[request_model]["properties"]
        assert models[request_model]["properties"]["idempotency_key"] == {
            "maxLength": 1024,
            "minLength": 1,
            "title": "Idempotency Key",
            "type": "string",
        }
    assert "ReviewActorRequest" not in models
    assert {
        "request_id",
        "result_id",
        "preview_id",
        "selection_id",
        "disposition",
        "target_state_projection_id",
        "canonical_citekey",
        "alias_citekeys",
        "selected_record_match_ids",
        "expected_current_decision_id",
        "queue_id",
        "item_revision_id",
    } == set(models["IdentityDecisionPreviewResponse"]["required"])
    assert {
        "request_id",
        "result_id",
        "preview_id",
        "plan_id",
        "selection_id",
        "disposition",
        "identity_state_projection_id",
        "competitors",
        "selected_asset_observation_id",
        "expected_current_decision_id",
        "queue_id",
        "item_revision_id",
    } == set(models["AssetDecisionPreviewResponse"]["required"])
    assert models["IdentityDisposition"]["enum"] == [
        "ACCEPT_EXISTING",
        "ACCEPT_NEW",
        "MERGE",
        "REJECT",
        "DEFER",
    ]
    assert models["AssetDisposition"]["enum"] == [
        "AUTHORIZE",
        "REJECT",
        "DEFER",
    ]
    assert set(models["CourseReferenceFailureCode"]["enum"]) == {
        "COURSE_NOT_FOUND",
        "ITEM_NOT_FOUND",
        "EVIDENCE_STALE",
        "REVISION_STALE",
        "TARGET_STALE",
        "CONCURRENT_DECISION",
        "IDEMPOTENCY_CONFLICT",
        "INVALID_DISPOSITION",
        "OWNER_MALFORMED",
        "OWNER_UNAVAILABLE",
    }
    for operation in (
        queue,
        identity_preview,
        asset_preview,
        identity,
        asset,
    ):
        for code in ("404", "409", "502", "503"):
            assert operation["responses"][code]["content"]["application/json"][
                "schema"
            ] == {"$ref": "#/components/schemas/CourseReferenceFailureResponse"}
    encoded = json.dumps(
        {
            "queue": models["CourseReferenceQueueResponse"],
            "item": models["CourseReferenceQueueItemResponse"],
            "asset": models["ReferenceAssetResponse"],
        },
        sort_keys=True,
    )
    for private_name in (
        "bibliography_path",
        "catalog_path",
        "relative_path",
        "root_alias",
        "verbatim_entry",
        "rendered_bytes",
    ):
        assert private_name not in encoded


def test__combined_openapi__is_deterministic_and_committed(
    *, repository_root: Path
) -> None:
    """Compare two renders to committed bytes, not live provider behavior.

    Parameters
    ----------
    repository_root
        API checkout containing the versioned CONTROL schema.
    """
    first = combined_openapi_bytes()
    second = combined_openapi_bytes()
    generated = (
        repository_root / "openapi" / "control.openapi.json"
    ).read_bytes()

    assert first == second
    assert generated == first
    assert json.loads(generated)["openapi"].startswith("3.")


def test__combined_openapi__ignores_runtime_transcript_root(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = combined_openapi_bytes()
    monkeypatch.setenv(
        "KOIOS_TRANSCRIPT_DOCUMENT_ROOT",
        "/private/runtime-only-document",
    )

    assert combined_openapi_bytes() == expected


def test__control_app__preserves_organizer_and_defaults_new_ports_unavailable(
    tmp_path: Path,
) -> None:
    app = ProjectKoiosApp.create_app(
        configuration=ProjectKoiosAppConfiguration(
            deployment_profile=DeploymentProfile.CONTROL,
            organizer=OrganizerConfiguration(
                catalog_path=tmp_path / "organizer.sqlite3"
            ),
        )
    )
    client = TestClient(app)

    organizer = client.get("/organizer/status")
    transcript_reviews = client.get("/transcript-reviews")
    transcripts = client.get("/transcripts")
    missing_transcript = client.get("/transcripts/not-configured")
    equations = client.get(
        "/equation-reviews",
        params={"document_id": "pizzi2020"},
    )

    assert organizer.status_code == 200
    assert organizer.json()["desired_mode"] == "off"
    assert transcript_reviews.status_code == 503
    assert transcript_reviews.json() == {
        "detail": "transcript review provider is unavailable"
    }
    assert transcripts.status_code == 200
    assert transcripts.json() == {"documents": []}
    assert missing_transcript.status_code == 404
    assert missing_transcript.json() == {
        "detail": "transcript document was not found"
    }
    assert equations.status_code == 503
    assert equations.json() == {
        "code": "EQUATION_REVIEW_OWNER_UNAVAILABLE",
        "detail": "equation review owner is unavailable",
    }


def test__public_openapi__keeps_control_contracts_absent() -> None:
    app = ProjectKoiosApp.create_app(
        configuration=ProjectKoiosAppConfiguration(
            deployment_profile=DeploymentProfile.PUBLIC
        )
    )
    paths = set(app.openapi()["paths"])

    assert paths == {
        "/",
        "/health",
        "/api/courses",
        "/api/projects",
        "/api/publications",
        "/api/references",
        "/api/references/{document_id}",
    }


class TestOwnerDependencyGraph:
    """Own exact dependency-graph provenance assertions."""

    def test__dependency_graph__uses_atomic_current_owner_revisions(
        self, *, repository_root: Path
    ) -> None:
        """Check the manifest, lock, CI and docs against exact owner pins.

        Parameters
        ----------
        repository_root
            Active API checkout containing the four consumer artifacts.

        Notes
        -----
        This is repository provenance and software-verification evidence. It
        does not establish deployment, authentication, live scope, scientific
        correctness, or human acceptance.
        """

        project: dict[str, Any] = tomllib.loads(
            (repository_root / "pyproject.toml").read_text(encoding="utf-8")
        )
        lock: dict[str, Any] = tomllib.loads(
            (repository_root / "uv.lock").read_text(encoding="utf-8")
        )
        dependencies: list[str] = project["project"]["dependencies"]
        extra: list[str] = project["project"]["optional-dependencies"][
            "equation-review-control"
        ]
        development: list[str] = project["project"]["optional-dependencies"][
            "dev"
        ]
        sources: dict[str, dict[str, Any]] = project["tool"]["uv"]["sources"]
        locked_names: set[str] = {
            package["name"] for package in lock["package"]
        }
        workflow: str = (
            repository_root / ".github/workflows/ci.yml"
        ).read_text(encoding="utf-8")
        ci_document: str = (repository_root / "docs/ci.md").read_text(
            encoding="utf-8"
        )

        assert "projectkoios==0.2.1" in dependencies
        assert "projectkoios-agent==0.0.0" in dependencies
        assert "projectkoios-integration-pybtex==0.0.0" in dependencies
        assert "projectkoios-integration-pybtex" in locked_names
        assert not any(
            dependency.startswith("projectkoios-simulations")
            for dependency in dependencies
        )
        assert extra == [
            "projectkoios-applications[pdf-corpus]==0.1.0.dev0",
        ]
        assert "projectkoios-ingestion[pdf]==0.0.0" in development
        assert "projectkoios-simulations" not in sources
        assert sources["projectkoios"] == {
            "git": "https://github.com/eragasa/projectkoios.git",
            "rev": "44c809723a1e073970b9698a4d998e9c62901f6a",
        }
        assert sources["projectkoios-applications"] == {
            "git": ("https://github.com/eragasa/projectkoios-applications.git"),
            "rev": "c57124fc2063486bb846c4c2205235d63fb1bc57",
        }
        assert sources["projectkoios-ingestion"] == {
            "git": "https://github.com/eragasa/projectkoios-references.git",
            "rev": "c67eff7b7daf73834c8a6bd03a0aa0e8269d8def",
            "subdirectory": "packages/ingestion",
        }
        assert sources["projectkoios-references"] == {
            "git": "https://github.com/eragasa/projectkoios-references.git",
            "rev": "c67eff7b7daf73834c8a6bd03a0aa0e8269d8def",
        }
        assert sources["projectkoios-integration-pybtex"] == {
            "git": "https://github.com/eragasa/projectkoios-references.git",
            "rev": "c67eff7b7daf73834c8a6bd03a0aa0e8269d8def",
            "subdirectory": "python/distributions/pybtex",
        }
        assert sources["projectkoios-search"] == {
            "git": "https://github.com/eragasa/projectkoios-references.git",
            "rev": "c67eff7b7daf73834c8a6bd03a0aa0e8269d8def",
            "subdirectory": "packages/search",
        }
        assert sources["projectkoios-courses"] == {
            "git": "https://github.com/eragasa/projectkoios-courses.git",
            "rev": "74174dc698a2a7c7d0ee09d80ea39a867d02fe62",
        }
        for name in (
            "projectkoios",
            "projectkoios-applications",
            "projectkoios-courses",
            "projectkoios-references",
            "projectkoios-integration-pybtex",
            "projectkoios-ingestion",
            "projectkoios-search",
        ):
            source = sources[name]
            revision = source["rev"]
            subdirectory = source.get("subdirectory")
            prefix = (
                "subdirectory=" + subdirectory.replace("/", "%2F") + "&"
                if subdirectory
                else ""
            )
            assert [
                package["source"]
                for package in lock["package"]
                if package["name"] == name
            ] == [{"git": f"{source['git']}?{prefix}rev={revision}#{revision}"}]
        assert not {"projectkoios-simulations", "physkit"} & locked_names
        assert "Check out published applications owner" in workflow
        assert 'root = Path("../projectkoios/public")' in workflow
        assert "projectkoios-public-catalogs" not in workflow
        assert "projectkoios-ingestion.git" not in workflow
        assert "repository: eragasa/projectkoios-search" not in workflow

        identities: tuple[str, ...] = (
            "c57124fc2063486bb846c4c2205235d63fb1bc57",
            "9617d96e6baca5b53f71c10845d786a58119b6c0",
            "44c809723a1e073970b9698a4d998e9c62901f6a",
            "430c31529f6c84d4ba468c8bfabbc10f45b2c996",
            "c67eff7b7daf73834c8a6bd03a0aa0e8269d8def",
            "d56473de298cd2f61441a9c6f060aa844906754c",
            "e531cff8f65422d9c0cfab5aaa903c1ebdd778c0",
            "84b9182d5fffc594bae6520de49e77ee7e535cf8",
            "21820e9fb06306960187cd5853c8b5da45bdcd55",
            "8929f22f2753e027d2ca0af4c135b18edd8c7fe3",
            "74174dc698a2a7c7d0ee09d80ea39a867d02fe62",
            "83766ad879a26241d5b79a9dbd544f3dd4fdb6a3",
        )
        for identity in identities:
            assert identity in workflow
            assert identity in ci_document

        retired_identities: tuple[str, ...] = (
            "781bdb58ce8ce7a4860edc66abaf190b42c91236",
            "30db4756049b762ec6ea9962d205424a66d699e3",
            "233f36900b9b44c943ecc5e27f2968ad4bee97ad",
            "1a7a0066b0116661c8bb688d494865d6e8797e0f",
        )
        for identity in retired_identities:
            assert identity not in workflow
            assert identity not in ci_document

        assert workflow.index("Check out published applications owner") < (
            workflow.index("Verify locked applications owner")
        )
        assert "projectkoios-simulations" not in workflow


def test__configured_control__imports_pdf_corpus_without_simulations(
    *, repository_root: Path
) -> None:
    """Check optional owner startup while blocking simulation imports.

    Parameters
    ----------
    repository_root
        Working directory for the isolated import probe, not a real PDF store.
    """
    environment = dict(os.environ)
    script = """
import sys
from importlib.abc import MetaPathFinder
from pathlib import Path

class RejectSimulationImports(MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "physkit" or fullname.startswith(
            "projectkoios.simulations"
        ):
            raise RuntimeError(f"forbidden capability import: {fullname}")
        return None

sys.meta_path.insert(0, RejectSimulationImports())
from projectkoios.api.app import ProjectKoiosApp
from projectkoios.api.config import (
    DeploymentProfile,
    EquationReviewConfiguration,
    EquationReviewDocumentConfiguration,
    ProjectKoiosAppConfiguration,
    TranscriptConfiguration,
)
root = Path.cwd() / "deliberately-unavailable-test-root"
app = ProjectKoiosApp.create_app(
    configuration=ProjectKoiosAppConfiguration(
        deployment_profile=DeploymentProfile.CONTROL,
        equation_review=EquationReviewConfiguration(
            pizzi2020=EquationReviewDocumentConfiguration(
                document_root=root / "document",
            )
        ),
        transcripts=TranscriptConfiguration(
            document_root=root / "document",
        ),
    )
)
assert app.state.deployment_profile == "control"
assert "projectkoios.api.equation_review.owner" in sys.modules
assert "projectkoios.api.transcript_owner" in sys.modules
assert "projectkoios.applications.pdf_corpus_ingestion" in sys.modules
assert "physkit" not in sys.modules
assert not any(
    name == "projectkoios.simulations"
    or name.startswith("projectkoios.simulations.")
    for name in sys.modules
)
"""

    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=repository_root,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert completed.returncode == 0, completed.stderr


def test__public_startup__does_not_import_applications_owner_chain(
    *, repository_root: Path
) -> None:
    """Run PUBLIC startup with an import guard, without serving requests.

    Parameters
    ----------
    repository_root
        Source tree for the probe that must not load Applications.
    """
    source_root = repository_root / "src" / "python"
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(source_root)
    script = """
import sys
from importlib.abc import MetaPathFinder

class RejectApplicationsImports(MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "projectkoios.applications" or fullname.startswith(
            "projectkoios.applications."
        ):
            raise RuntimeError(f"private extra import attempted: {fullname}")
        return None

sys.meta_path.insert(0, RejectApplicationsImports())
from projectkoios.api.app import ProjectKoiosApp
from projectkoios.api.config import (
    DeploymentProfile,
    ProjectKoiosAppConfiguration,
)
app = ProjectKoiosApp.create_app(
    configuration=ProjectKoiosAppConfiguration(
        deployment_profile=DeploymentProfile.PUBLIC,
    )
)
assert app.state.deployment_profile == "public"
assert not any(
    name == "projectkoios.applications"
    or name.startswith("projectkoios.applications.")
    for name in sys.modules
)
"""

    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=repository_root,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert completed.returncode == 0, completed.stderr


def test__equation_and_transcript_boundaries_have_no_owner_imports(
    *, repository_root: Path
) -> None:
    """Check listed boundary modules for direct owner dependencies.

    Parameters
    ----------
    repository_root
        Source checkout scanned for import text, not dynamic runtime calls.
    """
    source_root = repository_root / "src" / "python" / "projectkoios" / "api"
    boundary_paths = [
        source_root / "boundary_models.py",
        source_root / "equation_review" / "boundary.py",
        source_root / "equation_review" / "models.py",
        source_root / "equation_review" / "repository.py",
        source_root / "equation_review" / "router.py",
        source_root / "transcript_review.py",
        source_root / "transcript_review_models.py",
        source_root / "transcript_models.py",
        source_root / "transcripts.py",
        source_root / "routers" / "equation_review.py",
        source_root / "routers" / "transcript_review.py",
        source_root / "routers" / "transcripts.py",
    ]
    boundary_source = "\n".join(
        path.read_text(encoding="utf-8") for path in boundary_paths
    )

    assert "projectkoios.agent" not in boundary_source
    assert "projectkoios.applications" not in boundary_source
    for forbidden in (
        "from pathlib import",
        "import os",
        "import sqlite3",
        "import subprocess",
        "import threading",
    ):
        assert forbidden not in boundary_source
