"""Verify the combined OpenAPI contract and profile composition.

Routine software verification compares the generated schema with independent
HTTP expectations and a committed byte snapshot. Import checks do not prove
live provider availability, authorization, or scientific correctness.
"""

from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import subprocess
import sys
from typing import Any

import fastapi
import fastapi.testclient as testclient
import httpx2
import projectkoios.api.app as application
import projectkoios.api.config as config
import projectkoios.api.openapi as openapi
import pytest

_EXPECTED_PATHS: frozenset[str] = frozenset(
    {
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
        (
            "/project-reference-intake/ksdft2effmass/missing-pdfs/{citekey}/document"
        ),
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
)


@pytest.mark.usefixtures("isolated_api_environment")
class TestCombinedOpenApi:
    """Check HTTP vocabulary and capability boundaries at schema generation."""

    def test__combined_openapi__has_exact_integrated_paths_and_methods(
        self,
    ) -> None:
        """Compare generated paths and verbs to the independent route list.

        GET is the default only for the inventory below; explicit overrides
        protect decision, intake and resolution methods. Exact equality catches
        accidental additions as well as dropped routes, not runtime behavior.
        """
        schema: dict[str, Any] = openapi.combined_openapi_schema()

        assert set(schema["paths"]) == _EXPECTED_PATHS
        expected_methods: dict[str, set[str]] = {
            path: {"get"} for path in _EXPECTED_PATHS
        }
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
        observed_methods: dict[str, set[str]] = {
            path: set(item) - {"parameters"}
            for path, item in schema["paths"].items()
        }
        assert observed_methods == expected_methods

    def test__combined_openapi__binds_library_and_processing_responses(
        self,
    ) -> None:
        """Check all ten reads against independent model and media choices.

        These are wire expectations, not values copied from a second call to
        the generator. A deterministic but incorrectly typed route must fail.
        """
        schema: dict[str, Any] = openapi.combined_openapi_schema()
        paths: dict[str, Any] = schema["paths"]
        document: str = "/transcript-processing/documents/{document_id}"
        page: str = f"{document}/transcript/pages/{{physical_page}}"
        expected: dict[str, str] = {
            "/api/references": "ReferenceLibraryResponse",
            "/api/references/{document_id}": (
                "ReferenceLibraryDocumentDetailResponse"
            ),
            "/reference-search": "ReferenceSearchResponse",
            "/transcript-processing/runs/active": (
                "TranscriptProcessingRunResponse"
            ),
            f"{document}/pages/{{physical_page}}/evidence": (
                "TranscriptProcessingPageEvidenceResponse"
            ),
            f"{document}/transcript": "TranscriptProcessingTranscriptResponse",
            page: "TranscriptProcessingTranscriptPageResponse",
        }
        for path, model in expected.items():
            responses: dict[str, Any] = paths[path]["get"]["responses"]
            assert responses["200"]["content"] == {
                "application/json": {
                    "schema": {"$ref": f"#/components/schemas/{model}"}
                }
            }
            assert (
                schema["components"]["schemas"][model]["additionalProperties"]
                is False
            )
        schemas: dict[str, Any] = schema["components"]["schemas"]
        assert schemas["ReferenceReviewStatus"]["enum"] == [
            "not-established",
            "recorded",
        ]
        for record in (
            "ReferenceLibraryDocumentResponse",
            "ReferenceLibraryDocumentDetailResponse",
        ):
            assert "review_status" in schemas[record]["required"]
            assert schemas[record]["properties"]["review_status"] == {
                "$ref": "#/components/schemas/ReferenceReviewStatus"
            }
        invalid: dict[str, Any] = paths["/reference-search"]["get"][
            "responses"
        ]["422"]
        assert invalid["content"]["application/json"]["schema"] == {
            "$ref": "#/components/schemas/HTTPValidationError"
        }
        for path, media_type, maximum in (
            (f"{document}/source", "application/pdf", 1_000_000_000),
            (
                f"{page}/equations/{{equation_id}}/image",
                "image/png",
                20_000_000,
            ),
            (f"{page}/figures/{{figure_id}}/image", "image/png", 20_000_000),
        ):
            ok: dict[str, Any] = paths[path]["get"]["responses"]["200"]
            assert ok["content"] == {
                media_type: {
                    "schema": {
                        "type": "string",
                        "format": "binary",
                        "minLength": 1,
                        "x-maximum-bytes": maximum,
                    }
                }
            }
            headers: dict[str, Any] = ok["headers"]
            assert headers["Content-Disposition"]["schema"]["const"] == "inline"
            assert (
                headers["X-Content-Type-Options"]["schema"]["const"]
                == "nosniff"
            )

    def test__combined_openapi__publishes_consumer_resolution_contract(
        self,
    ) -> None:
        """Check lookup types and errors without querying owners."""
        schema: dict[str, Any] = openapi.combined_openapi_schema()
        operation: dict[str, Any] = schema["paths"][
            "/api/control/reference-resolutions"
        ]["post"]
        models: dict[str, Any] = schema["components"]["schemas"]

        assert operation["requestBody"]["content"]["application/json"][
            "schema"
        ] == {
            "$ref": (
                "#/components/schemas/ConsumerReferenceResolutionRequestModel"
            )
        }
        assert operation["responses"]["200"]["content"]["application/json"][
            "schema"
        ] == {
            "$ref": "#/components/schemas/ConsumerReferenceResolutionResponse"
        }
        for code in ("409", "422", "500", "502", "503"):
            assert operation["responses"][code]["content"]["application/json"][
                "schema"
            ] == {"$ref": "#/components/schemas/ApiErrorResponse"}

        request: dict[str, Any] = models[
            "ConsumerReferenceResolutionRequestModel"
        ]
        assert request["additionalProperties"] is False
        assert request["properties"]["lookup_kind"]["enum"] == ["doi", "query"]
        assert set(request["required"]) == {
            "consumer_scope_id",
            "consumer_context_id",
            "lookup_kind",
            "lookup_value",
            "idempotency_key",
        }

        response: dict[str, Any] = models["ConsumerReferenceResolutionResponse"]
        assert response["additionalProperties"] is False
        assert response["properties"]["authority_status"]["const"] == (
            "not-reviewed"
        )
        assert response["properties"]["contract_id"]["const"] == (
            "projectkoios.references.consumer-reference-resolution"
        )
        candidates: dict[str, Any] = models[
            "ReferenceResolutionCandidatesTuple"
        ]
        assert candidates["properties"]["__projectkoios_type__"]["const"] == (
            "tuple"
        )
        assert candidates["properties"]["items"]["maxItems"] == 100
        authors: dict[str, Any] = models["ReferenceResolutionAuthorsTuple"]
        assert authors["properties"]["items"]["maxItems"] == 1_024
        reasons: dict[str, Any] = models["ReferenceResolutionReasonsTuple"]
        assert reasons["properties"]["items"]["maxItems"] == 2

    def test__combined_openapi__preserves_organizer_event_contracts(
        self,
    ) -> None:
        """Require event-list responses and exclude retired proposal models."""
        schema: dict[str, Any] = openapi.combined_openapi_schema()
        schemas: dict[str, Any] = schema["components"]["schemas"]

        event_response: dict[str, Any] = schema["paths"]["/organizer/events"][
            "get"
        ]["responses"]["200"]["content"]["application/json"]["schema"]
        assert event_response == {
            "$ref": "#/components/schemas/OrganizerEventListResponse"
        }
        assert {"OrganizerEventResponse", "OrganizerEventListResponse"} <= set(
            schemas
        )
        assert "OrganizerProposalResponse" not in schemas

    def test__combined_openapi__preserves_primary_public_catalog_models(
        self,
    ) -> None:
        """Check course code constraints without exposing domain types."""
        schemas: dict[str, Any] = openapi.combined_openapi_schema()[
            "components"
        ]["schemas"]
        code: dict[str, Any] = schemas["PublicCourseRecord"]["properties"][
            "code"
        ]

        assert code["type"] == "string"
        assert code["pattern"] == "^[A-Z0-9-]{2,32}$"
        assert "CourseCode" not in schemas

    def test__combined_openapi__documents_transcript_binary_errors_and_limits(
        self,
    ) -> None:
        """Check media caps and error envelopes, not file delivery."""
        schema: dict[str, Any] = openapi.combined_openapi_schema()
        source: dict[str, Any] = schema["paths"][
            "/transcript-reviews/{document_id}/source"
        ]["get"]
        preview: dict[str, Any] = schema["paths"][
            "/transcript-reviews/{document_id}/assets/{asset_id}"
        ]["get"]

        source_schema: dict[str, Any] = source["responses"]["200"]["content"][
            "application/pdf"
        ]["schema"]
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
            headers: dict[str, Any] = operation["responses"]["200"]["headers"]
            assert headers["Content-Disposition"]["schema"]["const"] == "inline"
            assert headers["X-Content-Type-Options"]["schema"]["const"] == (
                "nosniff"
            )
            for code in ("404", "500", "502", "503"):
                assert operation["responses"][code]["content"][
                    "application/json"
                ]["schema"] == {"$ref": "#/components/schemas/ApiErrorResponse"}

    def test__combined_openapi__publishes_transcript_display_contract(
        self,
    ) -> None:
        """Check page limits and the automated review label."""
        schema: dict[str, Any] = openapi.combined_openapi_schema()
        collection: dict[str, Any] = schema["paths"]["/transcripts"]["get"]
        detail: dict[str, Any] = schema["paths"]["/transcripts/{document_id}"][
            "get"
        ]
        models: dict[str, Any] = schema["components"]["schemas"]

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
        document: dict[str, Any] = models["TranscriptDocumentResponse"]
        assert document["properties"]["physical_page_count"] == {
            "maximum": 10_000.0,
            "minimum": 1,
            "title": "Physical Page Count",
            "type": "integer",
        }
        assert document["properties"]["pages"]["minItems"] == 1
        assert document["properties"]["pages"]["maxItems"] == 10_000
        page: dict[str, Any] = models["TranscriptPageResponse"]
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
                assert operation["responses"][code]["content"][
                    "application/json"
                ]["schema"] == {"$ref": "#/components/schemas/ApiErrorResponse"}

    def test__combined_openapi__publishes_citation_document_control_contract(
        self,
    ) -> None:
        """Check custody limits and exclude asynchronous workflow claims."""
        schema: dict[str, Any] = openapi.combined_openapi_schema()
        models: dict[str, Any] = schema["components"]["schemas"]
        catalog: dict[str, Any] = schema["paths"]["/citation-documents"]["get"]
        upload: dict[str, Any] = schema["paths"][
            "/citation-documents/{item_id}/source"
        ]["post"]
        process: dict[str, Any] = schema["paths"][
            "/citation-documents/{item_id}/process-private"
        ]["post"]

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
        projection: dict[str, Any] = models[
            "CitationDocumentProjectionResponse"
        ]
        assert "source_gaps" in projection["properties"]
        assert "source_documents" in projection["properties"]
        item: dict[str, Any] = models["CitationDocumentItemResponse"][
            "properties"
        ]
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
            item_id: dict[str, Any] = next(
                parameter
                for parameter in operation["parameters"]
                if parameter["name"] == "item_id"
            )["schema"]
            assert item_id["minLength"] == 1
            assert item_id["maxLength"] == 256
            assert item_id["pattern"] == (
                r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$"
            )
        upload_body: dict[str, Any] = upload["requestBody"]["content"][
            "application/pdf"
        ]["schema"]
        assert upload_body["format"] == "binary"
        assert upload_body["x-maximum-bytes"] == 50_000_000
        process_body: dict[str, Any] = process["requestBody"]["content"][
            "application/json"
        ]["schema"]
        assert process_body["type"] == "object"
        assert process_body["x-maximum-bytes"] == 64_000
        assert "$ref" not in json.dumps(obj=process_body)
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
                content: dict[str, Any] = response.get("content", {})
                if "application/json" in content:
                    assert content["application/json"]["schema"] != {
                        "$ref": "#/components/schemas/HTTPValidationError"
                    }
        encoded: str = json.dumps(
            obj={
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

    def test__combined_openapi__publishes_safe_equation_review_boundary(
        self,
    ) -> None:
        """Require review fields and errors, not private recording artifacts."""
        schema: dict[str, Any] = openapi.combined_openapi_schema()
        queue: dict[str, Any] = schema["paths"]["/equation-reviews"]["get"]
        region: dict[str, Any] = schema["paths"][
            "/equation-reviews/{candidate_id}/region"
        ]["get"]
        decision: dict[str, Any] = schema["paths"][
            "/equation-reviews/{candidate_id}/decision"
        ]["put"]

        document_id: dict[str, Any] = next(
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
        assert decision["requestBody"]["content"]["application/json"][
            "schema"
        ] == {"$ref": "#/components/schemas/EquationReviewDecisionRequest"}
        assert decision["responses"]["200"]["content"]["application/json"][
            "schema"
        ] == {"$ref": "#/components/schemas/EquationReviewDecisionResponse"}

        request: dict[str, Any] = schema["components"]["schemas"][
            "EquationReviewDecisionRequest"
        ]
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

        candidate: dict[str, Any] = schema["components"]["schemas"][
            "EquationReviewCandidateResponse"
        ]
        assert {
            "status",
            "current_revision",
            "expected_previous_revision",
            "display_mode",
        } <= set(candidate["required"])
        response: dict[str, Any] = schema["components"]["schemas"][
            "EquationReviewDecisionResponse"
        ]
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
        proposed: dict[str, Any] = schema["components"]["schemas"][
            "ProposedEquationAssistanceResponse"
        ]
        assert {
            "attempt_id",
            "method",
            "proposal_sha256",
            "proposed_latex",
        } <= set(proposed["required"])
        assert "model_provenance" not in proposed["properties"]
        unassisted: dict[str, Any] = schema["components"]["schemas"][
            "UnassistedEquationProposalResponse"
        ]
        assert unassisted["properties"]["status"]["const"] == "NOT_STARTED"
        failures: dict[str, Any] = schema["components"]["schemas"][
            "EquationReviewFailureCode"
        ]
        assert {
            "EQUATION_REVIEW_REVIEWER_LATEX_NONCANONICAL",
            "EQUATION_REVIEW_RENDER_STALE",
            "EQUATION_REVIEW_EDIT_AFTER_RENDER",
            "EQUATION_REVIEW_QUEUE_INCOMPLETE",
            "EQUATION_REVIEW_QUEUE_MALFORMED",
        } <= set(failures["enum"])
        queue_response: dict[str, Any] = schema["components"]["schemas"][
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

    def test__combined_openapi__publishes_course_reference_authority_contract(
        self,
    ) -> None:
        """Check preview bindings and prohibit internal storage fields."""
        schema: dict[str, Any] = openapi.combined_openapi_schema()
        models: dict[str, Any] = schema["components"]["schemas"]
        queue: dict[str, Any] = schema["paths"][
            "/courses/{course_id}/references"
        ]["get"]
        identity: dict[str, Any] = schema["paths"][
            "/courses/{course_id}/references/{item_id}/decision"
        ]["put"]
        identity_preview: dict[str, Any] = schema["paths"][
            "/courses/{course_id}/references/{item_id}/decision-preview"
        ]["post"]
        asset: dict[str, Any] = schema["paths"][
            "/courses/{course_id}/references/{item_id}/asset-decision"
        ]["put"]
        asset_preview: dict[str, Any] = schema["paths"][
            "/courses/{course_id}/references/{item_id}/asset-decision-preview"
        ]["post"]

        assert queue["responses"]["200"]["content"]["application/json"][
            "schema"
        ] == {"$ref": "#/components/schemas/CourseReferenceQueueResponse"}
        assert identity["requestBody"]["content"]["application/json"][
            "schema"
        ] == {"$ref": "#/components/schemas/IdentityDecisionRequest"}
        assert identity_preview["requestBody"]["content"]["application/json"][
            "schema"
        ] == {"$ref": "#/components/schemas/IdentityDecisionPreviewRequest"}
        assert identity_preview["responses"]["200"]["content"][
            "application/json"
        ]["schema"] == {
            "$ref": "#/components/schemas/IdentityDecisionPreviewResponse"
        }
        assert asset["requestBody"]["content"]["application/json"][
            "schema"
        ] == {"$ref": "#/components/schemas/AssetDecisionRequest"}
        assert asset_preview["requestBody"]["content"]["application/json"][
            "schema"
        ] == {"$ref": "#/components/schemas/AssetDecisionPreviewRequest"}
        assert asset_preview["responses"]["200"]["content"]["application/json"][
            "schema"
        ] == {"$ref": "#/components/schemas/AssetDecisionPreviewResponse"}
        for request_model in (
            "IdentityDecisionRequest",
            "AssetDecisionRequest",
        ):
            assert "idempotency_key" in models[request_model]["required"]
            assert "expected_preview_id" in models[request_model]["required"]
            assert (
                "expected_preview_result_id"
                in models[request_model]["required"]
            )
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
                assert operation["responses"][code]["content"][
                    "application/json"
                ]["schema"] == {
                    "$ref": (
                        "#/components/schemas/CourseReferenceFailureResponse"
                    )
                }
        encoded: str = json.dumps(
            obj={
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
        self, *, repository_root: pathlib.Path
    ) -> None:
        """Compare two renders to committed bytes, not live provider behavior.

        Parameters
        ----------
        repository_root
            API checkout containing the versioned CONTROL schema.
        """
        first: bytes = openapi.combined_openapi_bytes()
        second: bytes = openapi.combined_openapi_bytes()
        generated: bytes = (
            repository_root / "openapi" / "control.openapi.json"
        ).read_bytes()

        assert first == second
        assert generated == first
        assert json.loads(s=generated)["openapi"].startswith("3.")

    def test__combined_openapi__ignores_runtime_transcript_root(
        self,
        *,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Require stable bytes regardless of the runtime document root.

        Parameters
        ----------
        monkeypatch
            Restore the process setting after the byte comparison.
        """
        expected: bytes = openapi.combined_openapi_bytes()
        monkeypatch.setenv(
            name="KOIOS_TRANSCRIPT_DOCUMENT_ROOT",
            value="unavailable-runtime-only-document",
        )

        assert openapi.combined_openapi_bytes() == expected

    def test__combined_openapi__avoids_live_reference_inputs(
        self, *, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
    ) -> None:
        """Rendering the contract must not create a resolver store.

        Parameters
        ----------
        monkeypatch
            Install synthetic runtime settings for the duration of this test.
            An empty corpus setting would fail normal CONTROL initialization.
        tmp_path
            An empty database root. Both byte equality and absence of writes
            are required; this does not exercise the live resolver.
        """
        expected: bytes = openapi.combined_openapi_bytes()
        monkeypatch.setenv(
            name="KOIOS_REFERENCE_RESOLUTION_DATABASE_ROOT", value=str(tmp_path)
        )
        monkeypatch.setenv(name="KOIOS_REFERENCE_CORPUS_ROOT", value="")
        assert openapi.combined_openapi_bytes() == expected
        assert not list(tmp_path.iterdir())

    def test__control_app__preserves_organizer_and_port_defaults(
        self,
        *,
        tmp_path: pathlib.Path,
        isolated_control_configuration: config.ProjectKoiosAppConfiguration,
    ) -> None:
        """Check independent defaults for an empty CONTROL installation.

        Parameters
        ----------
        tmp_path
            Isolated empty organizer store; no live services are needed.
        isolated_control_configuration
            No resolver or other optional backing stores.
        """
        app: fastapi.FastAPI = application.ProjectKoiosApp.create_app(
            configuration=dataclasses.replace(
                isolated_control_configuration,
                organizer=config.OrganizerConfiguration(
                    catalog_path=tmp_path / "organizer.sqlite3"
                ),
            )
        )
        client: testclient.TestClient = testclient.TestClient(app=app)

        organizer: httpx2.Response = client.get(url="/organizer/status")
        transcript_reviews: httpx2.Response = client.get(
            url="/transcript-reviews"
        )
        transcripts: httpx2.Response = client.get(url="/transcripts")
        missing_transcript: httpx2.Response = client.get(
            url="/transcripts/not-configured"
        )
        equations: httpx2.Response = client.get(
            url="/equation-reviews",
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

    def test__public_openapi__keeps_control_contracts_absent(self) -> None:
        """Require exactly the public catalog and core routes.

        Build the PUBLIC app directly rather than subtracting operations from
        the combined snapshot. A newly registered private route fails the
        allowlist even if this test has never seen its name.
        """
        app: fastapi.FastAPI = application.ProjectKoiosApp.create_app(
            configuration=config.ProjectKoiosAppConfiguration(
                deployment_profile=config.DeploymentProfile.PUBLIC
            )
        )
        paths: set[str] = set(app.openapi()["paths"])

        assert paths == {
            "/",
            "/health",
            "/api/courses",
            "/api/projects",
            "/api/publications",
            "/api/references",
            "/api/references/{document_id}",
        }

    def test__configured_control__imports_pdf_corpus_without_simulations(
        self, *, repository_root: pathlib.Path
    ) -> None:
        """Check optional owner startup while blocking simulation imports.

        Parameters
        ----------
        repository_root
            Isolated import probe directory, not a real PDF store.
        """
        environment: dict[str, str] = dict(os.environ)
        script: str = """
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
    ConsumerReferenceResolutionConfiguration,
    DeploymentProfile,
    EquationReviewConfiguration,
    ReferencePageResolutionConfiguration,
    EquationReviewDocumentConfiguration,
    ProjectKoiosAppConfiguration,
    TranscriptConfiguration,
)
root = Path.cwd() / "deliberately-unavailable-test-root"
app = ProjectKoiosApp.create_app(
    configuration=ProjectKoiosAppConfiguration(
        deployment_profile=DeploymentProfile.CONTROL,
        consumer_reference_resolution=ConsumerReferenceResolutionConfiguration(
            database_root=None, database_name="resolver.sqlite3",
            crossref_mailto=None, openalex_api_key=None,
        ),
        reference_page_resolution=ReferencePageResolutionConfiguration(),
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

        completed: subprocess.CompletedProcess[str] = subprocess.run(
            args=[sys.executable, "-c", script],
            cwd=repository_root,
            env=environment,
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )

        assert completed.returncode == 0, completed.stderr

    def test__public_startup__does_not_import_applications_owner_chain(
        self, *, repository_root: pathlib.Path
    ) -> None:
        """Run PUBLIC startup with an import guard, without serving requests.

        Parameters
        ----------
        repository_root
            Source tree for the probe that must not load Applications.
        """
        source_root: pathlib.Path = repository_root / "src" / "python"
        environment: dict[str, str] = dict(os.environ)
        environment["PYTHONPATH"] = str(source_root)
        script: str = """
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

        completed: subprocess.CompletedProcess[str] = subprocess.run(
            args=[sys.executable, "-c", script],
            cwd=repository_root,
            env=environment,
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )

        assert completed.returncode == 0, completed.stderr

    def test__equation_and_transcript_boundaries_have_no_owner_imports(
        self, *, repository_root: pathlib.Path
    ) -> None:
        """Check listed boundary modules for direct owner dependencies.

        Parameters
        ----------
        repository_root
            Source checkout scanned for import text, not dynamic runtime calls.
        """
        source_root: pathlib.Path = (
            repository_root / "src" / "python" / "projectkoios" / "api"
        )
        boundary_paths: list[pathlib.Path] = [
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
        boundary_source: str = "\n".join(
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
