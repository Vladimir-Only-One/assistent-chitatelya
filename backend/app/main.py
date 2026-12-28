from collections.abc import Callable
from contextlib import asynccontextmanager
import asyncio
from uuid import UUID

import psycopg
from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

from . import dialogs, jobs
from .config import Settings
from .contracts import Dialog, History, Job, NewDialog, NewJob, Operation, Profile, SendMessage
from .db import Database, schema_ready
from .dependencies import get_database, local_profile, owner_id
from .errors import Problem, problem_response
from .interests_api import router as interests_router
from .interview_api import router as interview_router
from .books_api import router as books_router
from .work_api import router as work_router
from .reading_api import router as reading_router
from .full_reading_api import router as full_reading_router
from .full_discussion_api import router as full_discussion_router
from .discussion_api import router as discussion_router
from .knowledge_api import router as knowledge_router
from .book_connections_api import router as book_connections_router
from .external_api import router as external_router
from .external_provider import FixtureExternalSearch
from .recommendations_api import router as recommendations_router
from .voice_api import router as voice_router
from .voice_provider import FixtureAudio
from . import voice
from .interview_model import FixtureInterview, InterviewModel, OpenAIInterview
from .interview_private import PrivateSessions
from .llm import LLM, OpenAIResponses, FixtureTechnical
from .portrait_api import router as portrait_router
from .portrait_retrospective_api import router as portrait_retrospective_router
from .intellectual_history_api import router as intellectual_history_router
from .quality_comparison_api import router as quality_comparison_router
from .essay_quality_api import router as essay_quality_router
from .reading_privacy_api import router as reading_privacy_router
from .real_reading_privacy_api import router as real_reading_privacy_router
from . import reading_privacy, real_reading_privacy
from . import full_reading
from .security import LocalRequests
from .cloud_access import router as auth_router
from .local_operations import OperationError


def get_llm(request: Request) -> LLM:
    return request.app.state.llm


@asynccontextmanager
async def lifespan(app: FastAPI):
    if app.state.db.settings.access_mode == "cloud":
        from .cloud_storage import check
        await asyncio.to_thread(check, app.state.db.settings, app.state.db)
    sessions = app.state.private_interviews

    async def expire():
        while True:
            with sessions.lock:
                sessions.sweep()
            try:
                await asyncio.to_thread(voice.purge, app.state.db)
                await asyncio.to_thread(reading_privacy.purge, app.state.db)
                await asyncio.to_thread(real_reading_privacy.purge, app.state.db)
                await asyncio.to_thread(full_reading.purge, app.state.db)
            except (psycopg.Error, Problem, OperationError):
                pass
            await asyncio.sleep(30)

    timer = asyncio.create_task(expire())
    try:
        yield
    finally:
        timer.cancel()
        await asyncio.gather(timer, return_exceptions=True)
        with sessions.lock:
            sessions.sessions.clear()
            sessions.budgets.clear()


def create_app(settings: Settings | None = None, provider: LLM | None = None,
               interview_provider: InterviewModel | None = None) -> FastAPI:
    settings = settings or Settings()
    app = FastAPI(title="Ассистент читателя", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.db = Database(settings, runtime=True)
    app.state.llm = (provider if provider is not None else
                     OpenAIResponses(settings) if settings.chat_provider == "openai" else FixtureTechnical())
    app.state.interview_model = (interview_provider if interview_provider is not None else
        OpenAIInterview(OpenAIResponses(settings)) if settings.interview_provider == "openai" else FixtureInterview())
    app.state.private_interviews = PrivateSessions()
    app.state.external_search_provider = FixtureExternalSearch() if settings.external_provider == "fixture" else None
    app.state.voice_provider = FixtureAudio() if settings.voice_provider == "fixture" else None
    app.add_middleware(LocalRequests, origin=settings.app_origin, book_max_bytes=settings.book_max_bytes,
                       voice_max_bytes=settings.voice_max_bytes, cloud=settings.access_mode == "cloud", db=app.state.db)

    def handle_problem(code: str) -> Callable:
        async def handler(request: Request, _error: Exception):
            return problem_response(code, request.state.correlation_id)
        return handler

    @app.exception_handler(Problem)
    async def application_error(request: Request, error: Problem):
        return problem_response(error.code, request.state.correlation_id, **error.details)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException):
        if error.status_code == 405:
            return JSONResponse(
                {"error": {"code": "method_not_allowed", "message": "Метод недоступен.",
                           "correlation_id": str(request.state.correlation_id)}}, status_code=405,
                headers=error.headers,
            )
        return problem_response("not_found" if error.status_code == 404 else "invalid_request", request.state.correlation_id)

    app.add_exception_handler(RequestValidationError, handle_problem("invalid_request"))
    app.add_exception_handler(psycopg.Error, handle_problem("database_unavailable"))
    app.include_router(auth_router)
    app.include_router(interests_router)
    app.include_router(portrait_router)
    app.include_router(portrait_retrospective_router)
    app.include_router(intellectual_history_router)
    app.include_router(quality_comparison_router)
    app.include_router(essay_quality_router)
    app.include_router(interview_router)
    app.include_router(books_router)
    app.include_router(work_router)
    app.include_router(reading_router)
    app.include_router(full_reading_router)
    app.include_router(full_discussion_router)
    app.include_router(reading_privacy_router)
    app.include_router(real_reading_privacy_router)
    app.include_router(discussion_router)
    app.include_router(knowledge_router)
    app.include_router(book_connections_router)
    app.include_router(external_router)
    app.include_router(recommendations_router)
    app.include_router(voice_router)

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/ready")
    def ready(db: Database = Depends(get_database)):
        database, schema, worker = False, False, False
        try:
            with db.connect() as conn:
                database = True
                schema = schema_ready(conn)
                if schema:
                    worker = jobs.worker_available(conn, settings.worker_stale_seconds)
        except psycopg.OperationalError:
            database, schema, worker = False, False, False
        except psycopg.Error:
            schema, worker = False, False
        return JSONResponse(
            {"ready": database and schema, "database": database, "schema": schema,
             "worker": worker, "llm_configured": settings.llm_configured},
            status_code=200 if database and schema else 503,
        )

    @app.get("/api/profile", response_model=Profile)
    def profile(current: dict = Depends(local_profile)):
        return current

    @app.get("/api/dialogs", response_model=list[Dialog])
    def list_dialogs(owner: UUID = Depends(owner_id), db: Database = Depends(get_database)):
        return dialogs.list_dialogs(db, owner)

    @app.post("/api/dialogs", response_model=Dialog, status_code=201)
    def create_dialog(fields: NewDialog, owner: UUID = Depends(owner_id), db: Database = Depends(get_database)):
        return dialogs.create_dialog(db, owner, fields.title)

    @app.get("/api/dialogs/{dialog_id}/messages", response_model=History)
    def get_history(dialog_id: UUID, owner: UUID = Depends(owner_id), db: Database = Depends(get_database)):
        return dialogs.read_history(db, owner, dialog_id)

    @app.post("/api/dialogs/{dialog_id}/messages", response_model=History)
    def send_message(
        dialog_id: UUID, fields: SendMessage, request: Request, response: Response,
        owner: UUID = Depends(owner_id), db: Database = Depends(get_database), llm: LLM = Depends(get_llm),
    ):
        operation, history = dialogs.send_message(db, llm, owner, dialog_id, fields, request.state.correlation_id)
        if operation["status"] == "failed":
            return problem_response(
                operation["error_code"], request.state.correlation_id,
                operation=Operation.model_validate(operation).model_dump(mode="json"),
            )
        if operation["status"] == "pending":
            response.status_code = 202
        return history

    @app.delete("/api/dialogs/{dialog_id}", status_code=204)
    def delete_dialog(dialog_id: UUID, owner: UUID = Depends(owner_id), db: Database = Depends(get_database)):
        dialogs.delete_dialog(db, owner, dialog_id)
        return Response(status_code=204)

    @app.post("/api/jobs", response_model=Job, status_code=202)
    def create_job(fields: NewJob, owner: UUID = Depends(owner_id), db: Database = Depends(get_database)):
        return jobs.create_job(db, owner, fields)

    @app.get("/api/jobs", response_model=list[Job])
    def list_jobs(owner: UUID = Depends(owner_id), db: Database = Depends(get_database)):
        return jobs.list_jobs(db, owner)

    @app.get("/api/jobs/{job_id}", response_model=Job)
    def get_job(job_id: UUID, owner: UUID = Depends(owner_id), db: Database = Depends(get_database)):
        return jobs.get_job(db, owner, job_id)

    @app.post("/api/jobs/{job_id}/retry", response_model=Job)
    def retry_job(job_id: UUID, owner: UUID = Depends(owner_id), db: Database = Depends(get_database)):
        return jobs.retry_job(db, owner, job_id)

    @app.post("/api/jobs/{job_id}/cancel", response_model=Job)
    def cancel_job(job_id: UUID, owner: UUID = Depends(owner_id), db: Database = Depends(get_database)):
        return jobs.cancel_job(db, owner, job_id)

    return app
