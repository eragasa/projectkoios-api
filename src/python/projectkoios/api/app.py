from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import FastAPI
from projectkoios.agent.organizer import OrganizerCatalog
from projectkoios.api.citation_documents import (
    CitationDocumentProvider,
    CitationDocumentTranscriptProvider,
)
from projectkoios.api.citation_review import CitationReviewRepository
from projectkoios.api.config import (
    DeploymentProfile,
    ProjectKoiosAppConfiguration,
    ReferencePageResolutionConfiguration,
)
from projectkoios.api.course_reference_authority import (
    CourseReferenceAuthorityHttpActionsCreateActionizer,
    CourseReferenceAuthorityHttpActionsCreateRequest,
    CourseReferenceAuthorityHttpActionsCreateResult,
)
from projectkoios.api.courses import PublicCourseRepository
from projectkoios.api.equation_review import (
    EquationReviewOwner,
    EquationReviewRepository,
)
from projectkoios.api.github_tasks import GitHubTaskReader
from projectkoios.api.literature_review import LiteratureReviewRepository
from projectkoios.api.project_reference_intake import (
    ProjectReferenceIntakeProvider,
    UnavailableProjectReferenceIntakeProvider,
)
from projectkoios.api.projects import PublicProjectRepository
from projectkoios.api.publications import PublicationRepository
from projectkoios.api.reference_library import (
    ReferenceCatalogProvider,
    ReferenceCatalogScope,
    ReferenceSearchProvider,
    UnavailableReferenceLibraryProvider,
)
from projectkoios.api.routers.citation_documents import (
    create_citation_documents_router,
)
from projectkoios.api.routers.citation_review import (
    create_citation_review_router,
)
from projectkoios.api.routers.core import create_core_router
from projectkoios.api.routers.course_reference_authority import (
    create_course_reference_authority_router,
)
from projectkoios.api.routers.courses import create_courses_router
from projectkoios.api.routers.equation_review import (
    create_equation_review_router,
)
from projectkoios.api.routers.github_tasks import (
    GitHubTaskProvider,
    create_github_tasks_router,
)
from projectkoios.api.routers.literature_review import (
    create_literature_review_router,
)
from projectkoios.api.routers.organizer import (
    OrganizerProvider,
    create_organizer_router,
)
from projectkoios.api.routers.project_reference_intake import (
    create_project_reference_intake_router,
)
from projectkoios.api.routers.projects import create_projects_router
from projectkoios.api.routers.publications import create_publications_router
from projectkoios.api.routers.reference_library import (
    create_reference_catalog_router,
    create_reference_search_router,
)
from projectkoios.api.routers.search import create_search_router
from projectkoios.api.routers.transcript_review import (
    create_transcript_review_router,
)
from projectkoios.api.routers.transcripts import create_transcripts_router
from projectkoios.api.transcript_review import TranscriptReviewProvider
from projectkoios.api.transcripts import (
    CompositeTranscriptProvider,
    TranscriptOwner,
    TranscriptProvider,
    TranscriptRepository,
)
from projectkoios.runtime import ProjectKoiosServices, create_services

if TYPE_CHECKING:
    from projectkoios.references.resolution import ConsumerReferenceResolver


class ProjectKoiosApp:
    def __init__(
        self,
        configuration: ProjectKoiosAppConfiguration | None = None,
        services: ProjectKoiosServices | None = None,
        github_tasks: GitHubTaskProvider | None = None,
        organizer: OrganizerProvider | None = None,
        transcript_reviews: TranscriptReviewProvider | None = None,
        transcripts: TranscriptProvider | None = None,
        citation_documents: CitationDocumentProvider | None = None,
        project_reference_intake: ProjectReferenceIntakeProvider | None = None,
        course_reference_authority: (
            CourseReferenceAuthorityHttpActionsCreateResult | None
        ) = None,
        consumer_reference_resolver: ConsumerReferenceResolver | None = None,
        *,
        reference_catalog: ReferenceCatalogProvider | None = None,
        reference_search: ReferenceSearchProvider | None = None,
    ) -> None:
        self.configuration = configuration or ProjectKoiosAppConfiguration()
        self.courses = PublicCourseRepository(
            self.configuration.courses.catalog_path
        )
        self.publications = PublicationRepository(
            self.configuration.publications.catalog_path
        )
        self.projects = PublicProjectRepository(
            self.configuration.projects.catalog_path
        )
        control_profile = (
            self.configuration.deployment_profile is DeploymentProfile.CONTROL
        )
        project_reference_intake_provider = project_reference_intake
        if control_profile and project_reference_intake_provider is None:
            intake = self.configuration.project_reference_intake
            if (
                intake.database_root is not None
                and intake.object_root is not None
            ):
                from projectkoios.api.project_reference_intake_owner import (
                    ConfiguredProjectReferenceIntakeOwner,
                )

                project_reference_intake_provider = (
                    ConfiguredProjectReferenceIntakeOwner(
                        database_root=intake.database_root,
                        database_name=intake.database_name,
                        object_root=intake.object_root,
                        max_pdf_bytes=intake.max_pdf_bytes,
                    )
                )
            else:
                project_reference_intake_provider = (
                    UnavailableProjectReferenceIntakeProvider()
                )

        self.app = FastAPI(
            title=self.configuration.title,
            version=self.configuration.version,
            debug=self.configuration.debug,
        )
        self.app.state.deployment_profile = (
            self.configuration.deployment_profile.value
        )

        self.app.include_router(create_core_router())
        self.app.include_router(create_courses_router(self.courses))
        self.app.include_router(create_projects_router(self.projects))
        self.app.include_router(create_publications_router(self.publications))

        if reference_catalog is None:
            reference_catalog = UnavailableReferenceLibraryProvider()
        self.app.include_router(
            create_reference_catalog_router(
                provider=reference_catalog,
                scope=(
                    ReferenceCatalogScope.CONTROL
                    if control_profile
                    else ReferenceCatalogScope.PUBLIC
                ),
            )
        )

        if control_profile:
            self._register_reference_control_routes(search=reference_search)
            authority_actions = course_reference_authority
            authority_configuration = (
                self.configuration.course_reference_authority
            )
            if authority_actions is None:
                authority_factory = (
                    CourseReferenceAuthorityHttpActionsCreateActionizer()
                )
                authority_actions = authority_factory.action(
                    request=CourseReferenceAuthorityHttpActionsCreateRequest(
                        scope=(
                            None
                            if authority_configuration is None
                            else authority_configuration.scope
                        ),
                        configuration=(
                            None
                            if authority_configuration is None
                            else authority_configuration.runtime
                        ),
                        actor=(
                            None
                            if authority_configuration is None
                            else authority_configuration.actor
                        ),
                    )
                )
            reference_resolver = consumer_reference_resolver
            resolution_configuration = (
                self.configuration.consumer_reference_resolution
            )
            if (
                reference_resolver is None
                and resolution_configuration.database_root is not None
            ):
                from projectkoios.references.adapters.sql.sqlite.reference_resolution_snapshot_store import (  # noqa: E501
                    SqliteConsumerReferenceResolutionSnapshotStore,
                )
                from projectkoios.references.enrichment import CrossrefClient
                from projectkoios.references.filesystem.root.capability import (
                    AuthorizedRoot,
                )
                from projectkoios.references.filesystem.root.preflight.storage import (  # noqa: E501
                    RootStorageClass,
                )
                from projectkoios.references.openalex import (
                    create_openalex_works_provider,
                )
                from projectkoios.references.resolution import (
                    PersistedConsumerReferenceResolver,
                    ProviderBackedConsumerReferenceResolver,
                )

                provider_resolver = ProviderBackedConsumerReferenceResolver(
                    metadata_provider=CrossrefClient(
                        mailto=resolution_configuration.crossref_mailto
                    ),
                    openalex_provider=create_openalex_works_provider(
                        api_key=resolution_configuration.openalex_api_key
                    ),
                )
                database_root = AuthorizedRoot.create(
                    path=resolution_configuration.database_root.expanduser(),
                    label="consumer reference resolution database root",
                    root_alias="consumer-reference-resolution-database",
                    storage_class=RootStorageClass.LOCAL,
                )
                snapshot_store = SqliteConsumerReferenceResolutionSnapshotStore(
                    database_root=database_root,
                    database_name=resolution_configuration.database_name,
                )
                snapshot_store.initialize()
                reference_resolver = PersistedConsumerReferenceResolver(
                    resolver=provider_resolver,
                    repository=snapshot_store,
                )
            self._register_control_routes(
                services,
                github_tasks,
                organizer,
                transcript_reviews,
                transcripts,
                citation_documents,
                project_reference_intake_provider,
                authority_actions,
                reference_resolver,
            )

    def _register_reference_control_routes(
        self, *, search: ReferenceSearchProvider | None
    ) -> None:
        """Keep page search and processing resources out of public builds.

        Parameters
        ----------
        search
            Owner-backed page search, not the general search service. The
            pinned Search package has no compatible page-index constructor.
        """
        from projectkoios.api.routers.transcript_processing import (
            create_transcript_processing_router,
        )
        from projectkoios.api.transcript_processing import (
            TranscriptProcessingRepository,
        )

        if search is None:
            search = UnavailableReferenceLibraryProvider()
        self.app.include_router(create_reference_search_router(provider=search))
        self.app.include_router(
            create_transcript_processing_router(
                repository=TranscriptProcessingRepository(
                    configuration=self.configuration.reference_page_resolution
                    or ReferencePageResolutionConfiguration()
                )
            )
        )

    def _register_control_routes(
        self,
        services: ProjectKoiosServices | None,
        github_tasks: GitHubTaskProvider | None,
        organizer: OrganizerProvider | None,
        transcript_reviews: TranscriptReviewProvider | None,
        transcripts: TranscriptProvider | None,
        citation_documents: CitationDocumentProvider | None,
        project_reference_intake: ProjectReferenceIntakeProvider | None,
        course_reference_authority: (
            CourseReferenceAuthorityHttpActionsCreateResult
        ),
        consumer_reference_resolver: ConsumerReferenceResolver | None,
    ) -> None:
        control_services = services or create_services(self.configuration)
        citation_review = self.configuration.citation_review
        citation_reviews = CitationReviewRepository(
            citation_review.bundle_path,
            citation_review.decisions_path,
            citation_review.sources_root,
        )
        literature_reviews = LiteratureReviewRepository(
            self.configuration.literature_review.run_path
        )
        equation_review = self.configuration.equation_review
        equation_owner: EquationReviewOwner | None = None
        if equation_review.pizzi2020 is not None:
            from projectkoios.api.equation_review.owner import (
                ApplicationsEquationReviewOwner,
            )

            equation_owner = ApplicationsEquationReviewOwner(
                equation_review.pizzi2020.document_root
            )
        equation_reviews = EquationReviewRepository(
            equation_review,
            owner=equation_owner,
        )

        github_task_provider = github_tasks or GitHubTaskReader(
            self.configuration.github.repositories,
            executable=self.configuration.github.executable,
        )
        organizer_provider = organizer or OrganizerCatalog(
            self.configuration.organizer.catalog_path
        )
        transcript_provider = transcripts
        if transcript_provider is None:
            transcript_owner: TranscriptOwner | None = None
            transcript_root = self.configuration.transcripts.document_root
            if transcript_root is not None:
                from projectkoios.api.transcript_owner import (
                    ApplicationsTranscriptOwner,
                )

                transcript_owner = ApplicationsTranscriptOwner(transcript_root)
            transcript_provider = TranscriptRepository(
                self.configuration.transcripts,
                owner=transcript_owner,
            )

        self.app.include_router(create_search_router(control_services.search))
        self.app.include_router(
            create_github_tasks_router(github_task_provider)
        )
        self.app.include_router(create_citation_review_router(citation_reviews))
        self.app.include_router(
            create_citation_documents_router(citation_documents)
        )
        self.app.include_router(
            create_literature_review_router(literature_reviews)
        )
        self.app.include_router(create_equation_review_router(equation_reviews))
        self.app.include_router(create_organizer_router(organizer_provider))
        if citation_documents is not None:
            transcript_provider = CompositeTranscriptProvider(
                (
                    transcript_provider,
                    CitationDocumentTranscriptProvider(citation_documents),
                )
            )
        self.app.include_router(create_transcripts_router(transcript_provider))
        self.app.include_router(
            create_transcript_review_router(transcript_reviews)
        )
        if project_reference_intake is None:
            raise RuntimeError(
                "control project reference intake was not constructed"
            )
        self.app.include_router(
            create_project_reference_intake_router(project_reference_intake)
        )
        self.app.include_router(
            create_course_reference_authority_router(course_reference_authority)
        )
        from projectkoios.api.routers.consumer_reference_resolution import (
            create_consumer_reference_resolution_router,
        )

        self.app.include_router(
            create_consumer_reference_resolution_router(
                consumer_reference_resolver
            )
        )

    @classmethod
    def create_app(
        cls,
        configuration: ProjectKoiosAppConfiguration | None = None,
        services: ProjectKoiosServices | None = None,
        github_tasks: GitHubTaskProvider | None = None,
        organizer: OrganizerProvider | None = None,
        transcript_reviews: TranscriptReviewProvider | None = None,
        transcripts: TranscriptProvider | None = None,
        citation_documents: CitationDocumentProvider | None = None,
        project_reference_intake: ProjectReferenceIntakeProvider | None = None,
        course_reference_authority: (
            CourseReferenceAuthorityHttpActionsCreateResult | None
        ) = None,
        consumer_reference_resolver: ConsumerReferenceResolver | None = None,
        *,
        reference_catalog: ReferenceCatalogProvider | None = None,
        reference_search: ReferenceSearchProvider | None = None,
    ) -> FastAPI:
        projectkoios_app = cls(
            configuration=configuration,
            services=services,
            github_tasks=github_tasks,
            organizer=organizer,
            transcript_reviews=transcript_reviews,
            transcripts=transcripts,
            citation_documents=citation_documents,
            project_reference_intake=project_reference_intake,
            course_reference_authority=course_reference_authority,
            consumer_reference_resolver=consumer_reference_resolver,
            reference_catalog=reference_catalog,
            reference_search=reference_search,
        )
        return projectkoios_app.app
