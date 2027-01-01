"""Compose the public and operator applications without starting a server."""

from __future__ import annotations

from typing import TYPE_CHECKING

import projectkoios.api.config as config
import projectkoios.api.reference_library as library
import projectkoios.api.routers.reference_library as library_routes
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
    """Bind one deployment profile and its explicit HTTP providers.

    Attributes
    ----------
    app
        FastAPI application. A public instance never registers CONTROL routes.
    configuration
        Startup choices, not request-controlled authorization.
    """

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
        reference_catalog: library.ReferenceCatalogProvider | None = None,
        reference_search: library.ReferenceSearchProvider | None = None,
        control_reference_library: library.ControlReferenceLibraryInputs
        | None = None,
    ) -> None:
        """Construct the profile once, before accepting any request.

        Parameters
        ----------
        configuration
            Deployment settings; the default profile is PUBLIC.
        services, github_tasks, organizer
            Runtime, task and organizer ports for CONTROL only.
        transcript_reviews, transcripts, citation_documents
            Optional document and review owners.
        project_reference_intake, course_reference_authority
            Separate receipt and course action ports.
        consumer_reference_resolver
            CONTROL-only candidate resolver, not a publication decision.
        reference_catalog, reference_search
            Audience-aware library and private page index. Missing providers
            must not trigger backend discovery or expose unreviewed records.
        control_reference_library
            Optional CONTROL snapshot instead of separate library ports.
            PUBLIC neither constructs the provider nor inspects its inputs.

        Raises
        ------
        ValueError
            CONTROL requested both a snapshot and separate library ports.
        """
        self.configuration: ProjectKoiosAppConfiguration = (
            configuration or ProjectKoiosAppConfiguration()
        )
        self.courses = PublicCourseRepository(
            self.configuration.courses.catalog_path
        )
        self.publications = PublicationRepository(
            self.configuration.publications.catalog_path
        )
        self.projects = PublicProjectRepository(
            self.configuration.projects.catalog_path
        )
        control_profile: bool = (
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

        if control_profile and control_reference_library is not None:
            if reference_catalog is not None or reference_search is not None:
                raise ValueError("choose one CONTROL reference library source")
            import projectkoios.api.control_reference_library as control_library

            # Never mix one registry's catalog with another snapshot's hits.
            adapter: control_library.ControlReferenceLibraryAdapter = (
                control_library.ControlReferenceLibraryAdapter(
                    inputs=control_reference_library
                )
            )
            reference_catalog = adapter
            reference_search = adapter
        if reference_catalog is None:
            reference_catalog = library.UnavailableReferenceLibraryProvider()
        self.app.include_router(
            router=library_routes.create_reference_catalog_router(
                provider=reference_catalog,
                scope=(
                    library.ReferenceCatalogScope.CONTROL
                    if control_profile
                    else library.ReferenceCatalogScope.PUBLIC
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
                services=services,
                github_tasks=github_tasks,
                organizer=organizer,
                transcript_reviews=transcript_reviews,
                transcripts=transcripts,
                citation_documents=citation_documents,
                project_reference_intake=project_reference_intake_provider,
                course_reference_authority=authority_actions,
                consumer_reference_resolver=reference_resolver,
            )

    def _register_reference_control_routes(
        self, *, search: library.ReferenceSearchProvider | None
    ) -> None:
        """Keep page search and processing resources out of public builds.

        Parameters
        ----------
        search
            Owner-backed page search, not the general search service.
            Missing configuration must never trigger discovery.
        """
        import projectkoios.api.routers.transcript_processing as routes
        import projectkoios.api.transcript_processing as processing

        if search is None:
            search = library.UnavailableReferenceLibraryProvider()
        self.app.include_router(
            router=library_routes.create_reference_search_router(
                provider=search
            )
        )
        self.app.include_router(
            router=routes.create_transcript_processing_router(
                repository=processing.TranscriptProcessingRepository(
                    configuration=self.configuration.reference_page_resolution
                    or config.configured_reference_page_resolution()
                )
            )
        )

    def _register_control_routes(
        self,
        *,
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
        """Install operator capabilities only after selecting CONTROL.

        Parameters
        ----------
        services, github_tasks, organizer
            Runtime services and optional task and organizer providers.
        transcript_reviews, transcripts, citation_documents
            Review and reading ports, independent of live processing.
        project_reference_intake, course_reference_authority
            Owner-backed receipt and authority actions.
        consumer_reference_resolver
            Optional lookup interface without publication authority.
        """
        control_services: ProjectKoiosServices = services or create_services(
            self.configuration
        )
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
        reference_catalog: library.ReferenceCatalogProvider | None = None,
        reference_search: library.ReferenceSearchProvider | None = None,
        control_reference_library: library.ControlReferenceLibraryInputs
        | None = None,
    ) -> FastAPI:
        """Build an ASGI application with the same ports as the constructor.

        Parameters
        ----------
        configuration
            Fixed deployment profile and owner settings.
        services, github_tasks, organizer
            Optional operational services for CONTROL.
        transcript_reviews, transcripts, citation_documents
            Optional document and review providers.
        project_reference_intake, course_reference_authority
            Receipt and decision capabilities for CONTROL.
        consumer_reference_resolver
            Optional candidate lookup service.
        reference_catalog, reference_search
            Catalog for the deployment audience and CONTROL-only page search.
        control_reference_library
            Explicit CONTROL-only reader, crosswalk and projection inventory.
            Do not combine with separate CONTROL library ports.

        Returns
        -------
        FastAPI
            Configured application without network listeners.
        """
        projectkoios_app: ProjectKoiosApp = cls(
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
            control_reference_library=control_reference_library,
        )
        return projectkoios_app.app
