from contextlib import ExitStack, asynccontextmanager, closing
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import FastAPI

from citong.api.annotations import install_annotations
from citong.api.announcements import install_announcements
from citong.api.assets import install_assets
from citong.api.audit import router as audit_router
from citong.api.authentication import install_authentication
from citong.api.business import install_business
from citong.api.conditions import install_conditions
from citong.api.followups import install_followups
from citong.api.health import router as health_router
from citong.api.inspections import install_inspections
from citong.api.jobs import install_jobs
from citong.api.knowledge import install_knowledge
from citong.api.observations import install_observations
from citong.api.openapi import configure_openapi
from citong.api.personal import install_personal
from citong.api.projects import router as projects_router
from citong.api.reports import install_reports
from citong.api.reviews import install_reviews
from citong.api.sop_instances import install_sop_instances
from citong.api.sop_templates import install_sop_templates
from citong.api.spatial import router as spatial_router
from citong.api.storage import install_storage
from citong.api.tracing import TraceBoundary
from citong.api.videos import install_videos
from citong.api.vision import install_vision
from citong.infrastructure.health import object_client
from citong.modules.assets.service import AssetService
from citong.modules.authorization.service import Authorization
from citong.modules.conditions.service import ConditionService
from citong.modules.followups.service import FollowupService
from citong.modules.identity.authentication import Authentication
from citong.modules.inspections.service import InspectionService
from citong.modules.jobs.service import JobService
from citong.modules.knowledge.service import KnowledgeService
from citong.modules.observations.service import ObservationService
from citong.modules.reports.service import Reports
from citong.modules.reviews.service import ReviewService
from citong.modules.sop.runtime import SopRuntimeService
from citong.modules.sop.service import SopService
from citong.modules.storage.core import ObjectStore
from citong.modules.storage.downloads import DownloadResources
from citong.modules.video.service import VideoService
from citong.modules.vision.service import VisionService
from citong.settings import Settings


@asynccontextmanager
async def lifespan(application: FastAPI):
    settings = getattr(application.state, "settings", None) or Settings()
    application.state.settings = settings
    application.state.authentication = Authentication(settings) if settings.auth_enabled else None
    application.state.authorization = (
        Authorization(application.state.authentication) if settings.auth_enabled else None
    )
    application.state.jobs = (
        JobService(application.state.authorization) if settings.auth_enabled else None
    )
    application.state.vision = (
        VisionService(application.state.authorization, application.state.jobs)
        if settings.auth_enabled
        else None
    )
    application.state.sop_templates = (
        SopService(application.state.authorization) if settings.auth_enabled else None
    )
    application.state.sop_runtime = (
        SopRuntimeService(
            application.state.authorization,
            sop_service=application.state.sop_templates,
            job_service=application.state.jobs,
        )
        if settings.auth_enabled
        else None
    )
    application.state.assets = (
        AssetService(application.state.authorization) if settings.auth_enabled else None
    )
    application.state.inspections = (
        InspectionService(application.state.authorization) if settings.auth_enabled else None
    )
    application.state.observations = (
        ObservationService(application.state.inspections) if settings.auth_enabled else None
    )
    application.state.conditions = (
        ConditionService(application.state.observations) if settings.auth_enabled else None
    )
    application.state.reviews = (
        ReviewService(application.state.conditions) if settings.auth_enabled else None
    )
    application.state.reports = (
        Reports(application.state.reviews) if settings.auth_enabled else None
    )
    application.state.followups = (
        FollowupService(application.state.reviews) if settings.auth_enabled else None
    )
    application.state.knowledge = (
        KnowledgeService(application.state.authorization) if settings.auth_enabled else None
    )
    application.state.videos = (
        VideoService(application.state.authorization, job_service=application.state.jobs)
        if settings.auth_enabled
        else None
    )
    try:
        downloads = getattr(application.state, "download_resources", None)
        if downloads is not None:
            if application.state.authorization is None:
                raise ValueError("Download resources require authentication")
            application.state.storage_downloads = downloads.create(application.state.authorization)
        with ExitStack() as resources:
            inspections = application.state.inspections
            if inspections is not None and getattr(inspections, "object_store", None) is None:
                if downloads is not None:
                    inspections.object_store = downloads.object_store
                elif all(
                    (
                        settings.s3_endpoint,
                        settings.s3_bucket,
                        settings.s3_access_key,
                        settings.s3_secret_key,
                    )
                ):
                    spool = resources.enter_context(TemporaryDirectory(prefix="citong-evidence-"))
                    client = resources.enter_context(closing(object_client(settings)))
                    inspections.object_store = ObjectStore(client, settings.s3_bucket, Path(spool))
            yield
    finally:
        if getattr(application.state, "download_resources", None) is not None:
            application.state.storage_downloads = None
        if application.state.authentication:
            application.state.authentication.engine.dispose()


def create_app(
    settings: Settings | None = None, *, download_resources: DownloadResources | None = None
) -> FastAPI:
    application = FastAPI(
        title="刺桐智护 API", version="0.2.0", openapi_url="/api/openapi.json", lifespan=lifespan
    )
    application.include_router(health_router, prefix="/api")
    if settings is not None:
        application.state.settings = settings
    application.state.download_resources = download_resources
    install_authentication(application)
    application.include_router(projects_router, prefix="/api")
    install_personal(application)
    install_announcements(application)
    application.include_router(audit_router, prefix="/api")
    install_storage(application)
    install_jobs(application)
    install_assets(application)
    application.include_router(spatial_router, prefix="/api")
    install_inspections(application)
    install_observations(application)
    install_conditions(application)
    install_reviews(application)
    install_sop_templates(application)
    install_sop_instances(application)
    install_annotations(application)
    install_reports(application)
    install_followups(application)
    install_knowledge(application)
    install_videos(application)
    install_vision(application)
    install_business(application)
    application.add_middleware(TraceBoundary)
    configure_openapi(application)
    return application


app = create_app()
