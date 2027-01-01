"""Resolve startup configuration separately from request data."""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

import projectkoios.base as base
from projectkoios.courses.reference_resolution import (
    CourseReferenceResolutionScope,
)
from projectkoios.obsidian.config import VaultConfiguration
from projectkoios.references.courses.runtime.configuration import (
    CourseReferenceAuthorityRuntimeConfiguration,
)

_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_DATABASE_LEAF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,199}\.sqlite3$")
_CONTENT_ID = re.compile(r"^[a-z][a-z0-9.-]*:sha256:[0-9a-f]{64}$")
_CROSSREF_MAILTO = re.compile(r"^[^@\s]+@[^@\s]+$")


class DeploymentProfile(StrEnum):
    PUBLIC = "public"
    CONTROL = "control"


@dataclass(frozen=True)
class DatabaseConfiguration:
    path: Path | None = None


@dataclass(frozen=True)
class CitationReviewConfiguration:
    bundle_path: Path = field(
        default_factory=lambda: (
            Path.home()
            / ".local/share/projectkoios/citation-review/bundle.json"
        )
    )
    decisions_path: Path = field(
        default_factory=lambda: (
            Path.home()
            / ".local/share/projectkoios/citation-review/decisions.sqlite3"
        )
    )
    sources_root: Path = field(
        default_factory=lambda: (
            Path.home() / "projectkoios/assets/references/ksdft2effmass"
        )
    )


@dataclass(frozen=True)
class LiteratureReviewConfiguration:
    run_path: Path | None = field(
        default_factory=lambda: _configured_literature_review_run()
    )


@dataclass(frozen=True)
class EquationReviewDocumentConfiguration:
    document_root: Path


@dataclass(frozen=True)
class TranscriptConfiguration:
    document_root: Path | None = field(
        default_factory=lambda: _configured_transcript_document_root()
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class ReferencePageResolutionConfiguration(base.DataObjectModel):
    """Select the read-only processing inputs for one CONTROL runtime.

    Parameters
    ----------
    corpus_root, resolution_root
        Explicit corpus and page-resolution directories. Both are required
        for reads; neither is discovered by scanning the other.
    multimodal_root
        Optional page enrichment tree, independent of basic transcripts.
    """

    corpus_root: Path | None = None
    resolution_root: Path | None = None
    multimodal_root: Path | None = None


def configured_reference_page_resolution() -> (
    ReferencePageResolutionConfiguration
):
    """Read the selected processing roots at CONTROL startup only.

    Returns
    -------
    ReferencePageResolutionConfiguration
        Explicit immutable root values without attempting to open stores.

    Raises
    ------
    ValueError
        An environment setting was supplied but empty.
    """
    return ReferencePageResolutionConfiguration(
        corpus_root=_configured_optional_root(
            variable="KOIOS_REFERENCE_CORPUS_ROOT"
        ),
        resolution_root=_configured_optional_root(
            variable="KOIOS_REFERENCE_PAGE_RESOLUTION_ROOT"
        ),
        multimodal_root=_configured_optional_root(
            variable="KOIOS_REFERENCE_MULTIMODAL_ROOT"
        ),
    )


@dataclass(frozen=True)
class ProjectReferenceIntakeConfiguration:
    database_root: Path | None = None
    database_name: str = "document-reference.sqlite3"
    object_root: Path | None = None
    max_pdf_bytes: int = 100_000_000

    def __post_init__(self) -> None:
        if (self.database_root is None) != (self.object_root is None):
            raise ValueError(
                "project reference database and object roots must be set "
                "together"
            )
        if _DATABASE_LEAF.fullmatch(self.database_name) is None:
            raise ValueError(
                "project reference database name must be a bounded "
                ".sqlite3 leaf"
            )
        if not 1 <= self.max_pdf_bytes <= 100_000_000:
            raise ValueError(
                "project reference PDF cap must be between 1 and 100000000"
            )


@dataclass(frozen=True)
class EquationReviewConfiguration:
    pizzi2020: EquationReviewDocumentConfiguration | None = field(
        default_factory=lambda: _configured_pizzi2020_equation_review()
    )


@dataclass(frozen=True)
class OrganizerConfiguration:
    catalog_path: Path = field(
        default_factory=lambda: _configured_organizer_catalog()
    )


@dataclass(frozen=True)
class CourseConfiguration:
    catalog_path: Path | None = field(
        default_factory=lambda: _configured_course_catalog()
    )


@dataclass(frozen=True, slots=True)
class CourseReferenceAuthorityActorConfiguration:
    actor_id: str
    verification_record_id: str
    verification_method: str

    def __post_init__(self) -> None:
        for field_name in ("actor_id", "verification_method"):
            value = getattr(self, field_name)
            if (
                type(value) is not str
                or not value
                or len(value) > 4096
                or any(ord(character) < 32 for character in value)
            ):
                raise ValueError(
                    f"course reference authority {field_name} is invalid"
                )
        if (
            type(self.verification_record_id) is not str
            or len(self.verification_record_id) > 512
            or _CONTENT_ID.fullmatch(self.verification_record_id) is None
        ):
            raise ValueError(
                "course reference authority verification_record_id is invalid"
            )


@dataclass(frozen=True, slots=True)
class CourseReferenceAuthorityConfiguration:
    scope: CourseReferenceResolutionScope
    runtime: CourseReferenceAuthorityRuntimeConfiguration
    actor: CourseReferenceAuthorityActorConfiguration

    def __post_init__(self) -> None:
        if self.scope.course_id != self.runtime.course_id:
            raise ValueError(
                "course reference scope and runtime course identities differ"
            )


@dataclass(frozen=True)
class ConsumerReferenceResolutionConfiguration:
    database_root: Path | None = field(
        default_factory=lambda: _configured_optional_root(
            "KOIOS_REFERENCE_RESOLUTION_DATABASE_ROOT"
        )
    )
    database_name: str = field(
        default_factory=lambda: os.environ.get(
            "KOIOS_REFERENCE_RESOLUTION_DATABASE_NAME",
            "consumer-reference-resolution.sqlite3",
        )
    )
    crossref_mailto: str | None = field(
        default_factory=lambda: _configured_crossref_mailto(),
        repr=False,
        compare=False,
    )
    openalex_api_key: str | None = field(
        default_factory=lambda: _configured_openalex_api_key(),
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        if _DATABASE_LEAF.fullmatch(self.database_name) is None:
            raise ValueError(
                "consumer reference resolution database name must be a "
                "bounded .sqlite3 leaf"
            )
        _validate_crossref_mailto(self.crossref_mailto)
        _validate_openalex_api_key(self.openalex_api_key)


@dataclass(frozen=True)
class PublicationConfiguration:
    catalog_path: Path | None = field(
        default_factory=lambda: _configured_publication_catalog()
    )


@dataclass(frozen=True)
class ProjectConfiguration:
    catalog_path: Path | None = field(
        default_factory=lambda: _configured_project_catalog()
    )


@dataclass(frozen=True)
class GitHubConfiguration:
    repositories: tuple[str, ...] = field(
        default_factory=lambda: _configured_github_repositories()
    )
    executable: str = field(default_factory=lambda: _configured_github_cli())


@dataclass(frozen=True)
class ProjectKoiosAppConfiguration:
    """Group profile settings and explicit optional HTTP owner inputs.

    Notes
    -----
    Leaving ``reference_page_resolution`` unset defers private settings
    to the CONTROL composition root. Public startup does not read them.
    """

    title: str = "Project Koios"
    version: str = "0.0.0"
    debug: bool = False
    deployment_profile: DeploymentProfile = field(
        default_factory=lambda: _configured_deployment_profile()
    )

    vault: VaultConfiguration = field(default_factory=VaultConfiguration)
    database: DatabaseConfiguration = field(
        default_factory=DatabaseConfiguration
    )
    citation_review: CitationReviewConfiguration = field(
        default_factory=CitationReviewConfiguration
    )
    literature_review: LiteratureReviewConfiguration = field(
        default_factory=LiteratureReviewConfiguration
    )
    equation_review: EquationReviewConfiguration = field(
        default_factory=EquationReviewConfiguration
    )
    transcripts: TranscriptConfiguration = field(
        default_factory=TranscriptConfiguration
    )
    project_reference_intake: ProjectReferenceIntakeConfiguration = field(
        default_factory=lambda: _configured_project_reference_intake()
    )
    organizer: OrganizerConfiguration = field(
        default_factory=OrganizerConfiguration
    )
    courses: CourseConfiguration = field(default_factory=CourseConfiguration)
    course_reference_authority: CourseReferenceAuthorityConfiguration | None = (
        None
    )
    consumer_reference_resolution: ConsumerReferenceResolutionConfiguration = (
        field(default_factory=ConsumerReferenceResolutionConfiguration)
    )
    publications: PublicationConfiguration = field(
        default_factory=PublicationConfiguration
    )
    projects: ProjectConfiguration = field(default_factory=ProjectConfiguration)
    github: GitHubConfiguration = field(default_factory=GitHubConfiguration)
    # Defer reading private processing settings until CONTROL registration.
    reference_page_resolution: ReferencePageResolutionConfiguration | None = (
        None
    )


def _configured_deployment_profile() -> DeploymentProfile:
    raw_profile = os.environ.get("KOIOS_DEPLOYMENT_PROFILE", "public")
    try:
        return DeploymentProfile(raw_profile)
    except ValueError as error:
        choices = ", ".join(profile.value for profile in DeploymentProfile)
        raise ValueError(
            f"KOIOS_DEPLOYMENT_PROFILE must be one of: {choices}"
        ) from error


def _configured_crossref_mailto() -> str | None:
    mailto = os.environ.get("KOIOS_CROSSREF_MAILTO")
    if mailto is None:
        return None
    _validate_crossref_mailto(mailto)
    return mailto


def _validate_crossref_mailto(mailto: str | None) -> None:
    if mailto is None:
        return
    if (
        type(mailto) is not str
        or not 3 <= len(mailto) <= 320
        or not mailto.isascii()
        or mailto != mailto.strip()
        or _CROSSREF_MAILTO.fullmatch(mailto) is None
        or any(
            ord(character) < 33 or ord(character) == 127 for character in mailto
        )
    ):
        raise ValueError(
            "KOIOS_CROSSREF_MAILTO must be a bounded email address"
        )


def _configured_openalex_api_key() -> str | None:
    api_key = os.environ.get("KOIOS_OPENALEX_API_KEY")
    if api_key is None:
        return None
    _validate_openalex_api_key(api_key)
    return api_key


def _validate_openalex_api_key(api_key: str | None) -> None:
    if api_key is None:
        return
    if (
        type(api_key) is not str
        or not 1 <= len(api_key) <= 4_096
        or api_key != api_key.strip()
        or any(
            ord(character) < 33 or ord(character) == 127
            for character in api_key
        )
    ):
        raise ValueError(
            "KOIOS_OPENALEX_API_KEY must be a bounded non-whitespace value"
        )


def _configured_pizzi2020_equation_review() -> (
    EquationReviewDocumentConfiguration | None
):
    document_root = os.environ.get(
        "KOIOS_EQUATION_REVIEW_PIZZI2020_DOCUMENT_ROOT"
    )
    if document_root is None:
        return None
    if not document_root:
        raise ValueError(
            "KOIOS_EQUATION_REVIEW_PIZZI2020_DOCUMENT_ROOT must not be empty"
        )
    return EquationReviewDocumentConfiguration(
        document_root=Path(document_root).expanduser(),
    )


def _configured_transcript_document_root() -> Path | None:
    document_root = os.environ.get("KOIOS_TRANSCRIPT_DOCUMENT_ROOT")
    if document_root is None:
        return None
    if not document_root:
        raise ValueError("KOIOS_TRANSCRIPT_DOCUMENT_ROOT must not be empty")
    return Path(document_root).expanduser()


def _configured_optional_root(variable: str) -> Path | None:
    raw_path = os.environ.get(variable)
    if raw_path is None:
        return None
    if not raw_path:
        raise ValueError(f"{variable} must not be empty")
    return Path(raw_path).expanduser()


def _configured_project_reference_intake() -> (
    ProjectReferenceIntakeConfiguration
):
    database_root = _configured_optional_root(
        "KOIOS_PROJECT_REFERENCE_DATABASE_ROOT"
    )
    object_root = _configured_optional_root(
        "KOIOS_PROJECT_REFERENCE_OBJECT_ROOT"
    )
    database_name = os.environ.get(
        "KOIOS_PROJECT_REFERENCE_DATABASE_NAME",
        "document-reference.sqlite3",
    )
    raw_max_bytes = os.environ.get(
        "KOIOS_PROJECT_REFERENCE_MAX_PDF_BYTES",
        "100000000",
    )
    try:
        max_pdf_bytes = int(raw_max_bytes)
    except ValueError as error:
        raise ValueError(
            "KOIOS_PROJECT_REFERENCE_MAX_PDF_BYTES must be an integer"
        ) from error
    return ProjectReferenceIntakeConfiguration(
        database_root=database_root,
        database_name=database_name,
        object_root=object_root,
        max_pdf_bytes=max_pdf_bytes,
    )


def _configured_course_catalog() -> Path | None:
    catalog_path = os.environ.get("KOIOS_COURSE_CATALOG")
    if catalog_path is None:
        return None
    return Path(catalog_path).expanduser()


def _configured_publication_catalog() -> Path | None:
    catalog_path = os.environ.get("KOIOS_PUBLICATION_CATALOG")
    if catalog_path is None:
        return None
    return Path(catalog_path).expanduser()


def _configured_project_catalog() -> Path | None:
    catalog_path = os.environ.get("KOIOS_PROJECT_CATALOG")
    if catalog_path is None:
        return None
    return Path(catalog_path).expanduser()


def _configured_github_repositories() -> tuple[str, ...]:
    raw_repositories = os.environ.get("KOIOS_GITHUB_REPOSITORIES", "")
    if not raw_repositories:
        return ()
    repositories = tuple(
        repository.strip() for repository in raw_repositories.split(",")
    )
    if any(not repository for repository in repositories):
        raise ValueError("KOIOS_GITHUB_REPOSITORIES contains an empty identity")
    if len(repositories) > 20:
        raise ValueError(
            "KOIOS_GITHUB_REPOSITORIES is limited to 20 identities"
        )
    if len(repositories) != len(set(repositories)):
        raise ValueError("KOIOS_GITHUB_REPOSITORIES contains a duplicate")
    return repositories


def _configured_github_cli() -> str:
    executable = os.environ.get("KOIOS_GITHUB_CLI", "gh").strip()
    if not executable or len(executable) > 4096:
        raise ValueError("KOIOS_GITHUB_CLI must name one executable")
    return executable


def _configured_organizer_catalog() -> Path:
    explicit = os.environ.get("KOIOS_ORGANIZER_CATALOG")
    if explicit:
        return Path(explicit).expanduser()
    data_root = Path(
        os.environ.get(
            "KOIOS_DATA_ROOT",
            "~/projectkoios/.koios/store-v1",
        )
    ).expanduser()
    return data_root / "state" / "organizer" / "catalog.sqlite3"


def _configured_literature_review_run() -> Path | None:
    explicit_run = os.environ.get("KOIOS_LITERATURE_REVIEW_RUN")
    if explicit_run:
        return Path(explicit_run).expanduser()

    config_path = Path(
        os.environ.get(
            "KOIOS_CONFIG",
            "~/.config/projectkoios/config.toml",
        )
    ).expanduser()
    try:
        with config_path.open("rb") as stream:
            configuration = tomllib.load(stream)
    except OSError, tomllib.TOMLDecodeError:
        return None

    data_root_raw = os.environ.get("KOIOS_DATA_ROOT")
    if data_root_raw is None:
        configured_root = configuration.get("data_root")
        if not isinstance(configured_root, str) or not configured_root:
            return None
        data_root_raw = configured_root

    literature_review = configuration.get("literature_review")
    if not isinstance(literature_review, dict):
        return None
    run_id = literature_review.get("run_id")
    if not isinstance(run_id, str) or _RUN_ID.fullmatch(run_id) is None:
        return None
    return Path(data_root_raw).expanduser() / "state" / "runs" / run_id
