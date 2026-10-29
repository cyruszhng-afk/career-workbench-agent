import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ConfigDict, Field

from app.database import Database
from app.pdf_export import resume_pdf
from app.rendering import render_markdown
from app.services import CATEGORIES, Store, UserError

BASE = Path(__file__).parent
ROOT = BASE.parent
templates = Jinja2Templates(directory=BASE / "templates")
templates.env.filters["markdown"] = render_markdown


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExperienceInput(Input):
    title: str = Field(min_length=1, max_length=200)
    category: str = Field(max_length=20)
    content_markdown: str = Field(min_length=1, max_length=50000)


class ExperienceUpdate(ExperienceInput):
    expected_version: int = Field(ge=1)


class ArchiveInput(Input):
    archived: bool


class WorkspaceInput(Input):
    company: str = Field(min_length=1, max_length=200)
    position: str = Field(min_length=1, max_length=200)
    jd_text: str = Field(default="", max_length=50000)


class RevisionInput(Input):
    expected_updated_at: str = Field(min_length=1, max_length=50)


class WorkspaceUpdate(WorkspaceInput, RevisionInput):
    resume_markdown: str = Field(max_length=100000)
    experience_ids: list[int] = Field(max_length=200)


class PreviewInput(Input):
    text: str = Field(max_length=100000)


def create_app(db_path: str | Path | None = None):
    database = Database(
        db_path or os.environ.get("CAREER_WORKBENCH_DB", ROOT / "data/workbench.sqlite3")
    )
    store = Store(database)

    @asynccontextmanager
    async def lifespan(_app):
        database.initialize()
        yield

    app = FastAPI(title="Career Workbench", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.store = store
    app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")

    @app.middleware("http")
    async def local_requests(request: Request, call_next):
        if request.method in {"POST", "PUT", "DELETE", "PATCH"}:
            # JSON-only mutations prevent cross-site form submissions to the local app.
            if request.headers.get("content-type", "").split(";")[0] != "application/json":
                return JSONResponse({"detail": "请求需要使用 JSON 格式。"}, status_code=415)
            origin = request.headers.get("origin")
            if origin and origin != str(request.base_url).rstrip("/"):
                return JSONResponse({"detail": "请从工作台页面提交操作。"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'"
        )
        return response

    @app.exception_handler(UserError)
    async def user_error(request: Request, exc: UserError):
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": exc.message}, status_code=exc.status)
        return templates.TemplateResponse(
            request=request,
            name="error.html",
            context={
                "message": exc.message,
                "active": "",
                "page_title": "操作提示",
            },
            status_code=exc.status,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request, _exc):
        return JSONResponse(
            {"detail": "请检查必填内容、文本长度和版本信息后再试。"}, status_code=422
        )

    @app.get("/")
    def index():
        return RedirectResponse("/workspaces", status_code=303)

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    @app.get("/experiences", response_class=HTMLResponse)
    def experiences_page(request: Request):
        return templates.TemplateResponse(
            request=request,
            name="experiences.html",
            context={
                "experiences": store.experiences(),
                "categories": CATEGORIES,
                "active": "experiences",
                "page_title": "公共经历库",
            },
        )

    @app.get("/workspaces", response_class=HTMLResponse)
    def workspaces_page(request: Request):
        return templates.TemplateResponse(
            request=request,
            name="workspaces.html",
            context={
                "workspaces": store.workspaces(),
                "active": "workspaces",
                "page_title": "岗位申请",
            },
        )

    @app.get("/workspaces/{item_id}", response_class=HTMLResponse)
    def workspace_page(request: Request, item_id: int):
        workspace = store.workspace(item_id)
        return templates.TemplateResponse(
            request=request,
            name="workspace.html",
            context={
                "workspace": workspace,
                "experiences": store.experiences(),
                "active": "workspaces",
                "page_title": workspace["position"],
            },
        )

    @app.get("/api/experiences")
    def experiences_api():
        return store.experiences()

    @app.post("/api/experiences", status_code=201)
    def create_experience(data: ExperienceInput):
        return store.save_experience(data.model_dump())

    @app.put("/api/experiences/{item_id}")
    def update_experience(item_id: int, data: ExperienceUpdate):
        return store.save_experience(data.model_dump(), item_id)

    @app.post("/api/experiences/{item_id}/archive")
    def archive_experience(item_id: int, data: ArchiveInput):
        return store.archive_experience(item_id, data.archived)

    @app.delete("/api/experiences/{item_id}", status_code=204)
    def delete_experience(item_id: int):
        store.delete_experience(item_id)
        return Response(status_code=204)

    @app.get("/api/workspaces")
    def workspaces_api():
        return store.workspaces()

    @app.post("/api/workspaces", status_code=201)
    def create_workspace(data: WorkspaceInput):
        return store.create_workspace(**data.model_dump())

    @app.get("/api/workspaces/{item_id}")
    def workspace_api(item_id: int):
        return store.workspace(item_id)

    @app.put("/api/workspaces/{item_id}")
    def update_workspace(item_id: int, data: WorkspaceUpdate):
        return store.save_workspace(item_id, data.model_dump())

    @app.post("/api/workspaces/{item_id}/refs/{experience_id}/sync")
    def sync_reference(item_id: int, experience_id: int, data: RevisionInput):
        return store.sync_reference(item_id, experience_id, data.expected_updated_at)

    @app.post("/api/workspaces/{item_id}/submit")
    def submit(item_id: int, data: RevisionInput):
        return store.submit(item_id, data.expected_updated_at)

    @app.post("/api/preview", response_class=HTMLResponse)
    def preview(data: PreviewInput):
        return HTMLResponse(render_markdown(data.text))

    @app.get("/api/workspaces/{item_id}/pdf")
    def pdf(item_id: int):
        content = resume_pdf(store.export_source(item_id))
        return Response(
            content,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="resume-{item_id}.pdf"',
            },
        )

    return app


app = create_app()
