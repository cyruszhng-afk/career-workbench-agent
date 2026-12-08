import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ConfigDict, Field

from app.agent.context_pipeline import (
    convert_intake_to_llm,
    convert_tailoring_to_llm,
    tailoring_source,
    transform_intake_context,
    transform_tailoring_context,
)
from app.agent.evaluator import evaluate_resume
from app.agent.llm_client import LLMClient, test_connection, validate_base_url
from app.agent.schemas import IntakeMode, ResumeTailoringOutput, SupplementaryAnswer
from app.agent.skills import (
    ExperienceIntakeSkill,
    ResumeTailoringSkill,
    SingleExperienceRewriteSkill,
)
from app.configuration import SettingsInput
from app.database import Database
from app.layout import LayoutDensity
from app.lifecycle import STAGE_COLOR_NAMES, STAGE_COLORS
from app.materials import MAX_FILE_BYTES, parse_material
from app.pdf_export import resume_pdf
from app.photos import decode_photo
from app.rendering import render_markdown
from app.services import CATEGORIES, Store, UserError

BASE = Path(__file__).parent
ROOT = BASE.parent
templates = Jinja2Templates(directory=BASE / "templates")
templates.env.filters["markdown"] = render_markdown
MAX_REQUEST_BODY_BYTES = 8 * 1024 * 1024
MAX_MATERIAL_REQUEST_BODY_BYTES = ((MAX_FILE_BYTES + 2) // 3) * 4 + 1024 * 1024


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExperienceInput(Input):
    title: str = Field(min_length=1, max_length=200)
    category: str = Field(max_length=20)
    content_markdown: str = Field(min_length=1, max_length=50000)

    material_ids: list[int] = Field(default_factory=list, max_length=50)


class ExperienceUpdate(ExperienceInput):
    expected_version: int = Field(ge=1)


class ArchiveInput(Input):
    archived: bool


class TrackingRevision(Input):
    expected_tracking_updated_at: str = Field(min_length=1, max_length=50)


class WorkspaceArchiveInput(ArchiveInput, TrackingRevision):
    pass


class StageInput(TrackingRevision):
    stage_name: str = Field(min_length=1, max_length=30)
    stage_color: str = Field(max_length=20)


class DeleteInput(Input):
    confirmed: Literal[True]


class WorkspaceInput(Input):
    company: str = Field(min_length=1, max_length=200)
    position: str = Field(min_length=1, max_length=200)
    jd_text: str = Field(default="", max_length=50000)


class RevisionInput(Input):
    expected_updated_at: str = Field(min_length=1, max_length=50)


class WorkspaceUpdate(WorkspaceInput, RevisionInput):
    resume_markdown: str = Field(max_length=100000)
    experience_ids: list[int] = Field(max_length=200)
    show_photo: bool = True
    layout_density: LayoutDensity = "standard"


class PreviewInput(Input):
    text: str = Field(max_length=100000)


class ResumePdfInput(PreviewInput):
    show_photo: bool
    layout_density: LayoutDensity = "standard"


class LLMTestInput(Input):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    llm_base_url: str = Field(min_length=1, max_length=1000)
    llm_api_key: str = Field(default="", max_length=4096)
    llm_model: str = Field(min_length=1, max_length=200)


class PhotoInput(Input):
    filename: str = Field(min_length=1, max_length=255)
    mime_type: str = Field(min_length=1, max_length=100)
    data_base64: str = Field(min_length=1, max_length=6_000_000)


class MaterialInput(Input):
    filename: str = Field(min_length=1, max_length=1000)
    content_base64: str | None = Field(default=None, max_length=((MAX_FILE_BYTES + 2) // 3) * 4)
    content_text: str | None = Field(default=None, max_length=200000)
    experience_id: int | None = Field(default=None, ge=1)


class IntakeInput(Input):
    title: str = Field(default="", max_length=200)
    category: str = Field(default="项目", max_length=20)
    content_markdown: str = Field(default="", max_length=50000)
    narrative_text: str = Field(default="", max_length=30000)
    intake_mode: IntakeMode = "standard"
    material_ids: list[int] = Field(default_factory=list, max_length=50)
    supplementary_answers: list[SupplementaryAnswer] = Field(default_factory=list, max_length=3)
    user_instruction: str = Field(default="", max_length=1000)


class EvaluationInput(Input):
    jd_text: str = Field(max_length=50000)
    resume_markdown: str = Field(max_length=100000)
    experience_ids: list[int] = Field(max_length=200)
    layout_density: LayoutDensity = "standard"


class TailoringInput(EvaluationInput):
    company: str = Field(min_length=1, max_length=200)
    position: str = Field(min_length=1, max_length=200)
    user_instruction: str = Field(default="", max_length=1000)


class RewriteInput(Input):
    jd_text: str = Field(default="", max_length=50000)
    user_instruction: str = Field(default="", max_length=1000)
    layout_density: LayoutDensity = "standard"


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
            try:
                limit = (
                    MAX_MATERIAL_REQUEST_BODY_BYTES
                    if request.method == "POST" and request.url.path == "/api/materials"
                    else MAX_REQUEST_BODY_BYTES
                )
                if int(request.headers.get("content-length", "0")) > limit:
                    return JSONResponse({"detail": "请求过大，请拆分材料后上传。"}, status_code=413)
            except ValueError:
                return JSONResponse({"detail": "请求长度无效。"}, status_code=400)
            origin = request.headers.get("origin")
            if origin and origin != str(request.base_url).rstrip("/"):
                return JSONResponse({"detail": "请从工作台页面提交操作。"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self'; connect-src 'self'; worker-src 'self'; "
            "frame-ancestors 'none'; base-uri 'self'"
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
                "archived": False,
                "stages": store.stage_options(),
                "stage_colors": list(zip(STAGE_COLORS, STAGE_COLOR_NAMES, strict=True)),
                "active": "workspaces",
                "page_title": "岗位申请",
            },
        )

    @app.get("/workspaces/archived", response_class=HTMLResponse)
    def archived_workspaces_page(request: Request):
        return templates.TemplateResponse(
            request=request,
            name="workspaces.html",
            context={
                "workspaces": store.workspaces(archived=True),
                "archived": True,
                "active": "archived",
                "page_title": "已归档岗位",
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
                "categories": CATEGORIES,
                "active": "archived" if workspace["archived_at"] else "workspaces",
                "page_title": workspace["position"],
            },
        )

    @app.get("/api/settings")
    def settings_api():
        return store.get_settings()

    @app.put("/api/settings")
    def update_settings(data: SettingsInput):
        values = data.model_dump()
        values["llm_base_url"] = validate_base_url(values["llm_base_url"])
        return store.save_settings(values)

    @app.post("/api/settings/test-llm")
    def test_llm(data: LLMTestInput):
        key = data.llm_api_key.strip() or store.get_settings(mask_key=False)["llm_api_key"]
        return test_connection(data.llm_base_url, key, data.llm_model.strip())

    @app.post("/api/settings/photo")
    def upload_photo(data: PhotoInput):
        return store.save_photo(decode_photo(data.data_base64, data.mime_type), data.mime_type)

    @app.delete("/api/settings/photo", status_code=204)
    def remove_photo():
        store.delete_photo()
        return Response(status_code=204)

    @app.get("/api/settings/photo")
    def settings_photo():
        blob, mime = store.photo()
        return Response(content=blob, media_type=mime, headers={"Cache-Control": "no-store"})

    @app.post("/api/materials", status_code=201)
    def create_material(data: MaterialInput):
        filename, file_type, text = parse_material(
            data.filename, content_base64=data.content_base64, content_text=data.content_text
        )
        return store.add_material(filename, file_type, text, data.experience_id)

    @app.delete("/api/materials/{material_id}", status_code=204)
    def delete_material(material_id: int):
        store.delete_material(material_id)
        return Response(status_code=204)

    @app.post("/api/agent/experiences/intake")
    def intake_experience(data: IntakeInput):
        settings = store.get_settings(mask_key=False)
        llm = LLMClient(settings["llm_base_url"], settings["llm_api_key"], settings["llm_model"])
        ctx = transform_intake_context(
            store=store,
            title=data.title,
            category=data.category,
            draft_markdown=data.content_markdown,
            narrative_text=data.narrative_text,
            intake_mode=data.intake_mode,
            material_ids=data.material_ids,
            supplementary_answers=data.supplementary_answers,
            writing_rules=settings["writing_rules"],
            profile=settings["profile"],
            user_instruction=data.user_instruction,
        )
        result = llm.intake(convert_intake_to_llm(ctx, ExperienceIntakeSkill()))
        result = result.model_copy(update={"follow_up_questions": result.follow_up_questions[:2]})
        if data.supplementary_answers:
            result = result.model_copy(update={"is_sufficient": True, "follow_up_questions": []})
        return result

    def tailoring_context(workspace, selected, data, *, target_persona=""):
        return transform_tailoring_context(
            company=getattr(data, "company", workspace["company"]),
            position=getattr(data, "position", workspace["position"]),
            jd_text=data.jd_text,
            current_resume_markdown=getattr(data, "resume_markdown", ""),
            user_instruction=getattr(data, "user_instruction", ""),
            selected_experiences=selected,
            user_settings=store.get_settings(),
            layout_density=data.layout_density,
            target_persona=target_persona,
        )

    def run_writing_skill(ctx, skill):
        settings = store.get_settings(mask_key=False)
        llm = LLMClient(settings["llm_base_url"], settings["llm_api_key"], settings["llm_model"])
        return llm.generate_guarded(
            convert_tailoring_to_llm(ctx, skill), skill.output_model, ctx.valid_facts
        )

    def eval_input(ctx, markdown):
        return {
            "jd_text": ctx.jd_text,
            "resume_markdown": markdown,
            "experience_ids": [e["id"] for e in ctx.selected_experiences],
            "source_experiences": ctx.selected_experiences,
            "profile": ctx.profile,
            "layout_density": ctx.layout_density,
        }

    @app.post("/api/agent/workspaces/{item_id}/tailor")
    def tailor_workspace(item_id: int, data: TailoringInput):
        workspace, selected = store.workspace_agent_context(item_id, data.experience_ids)
        if not selected:
            raise UserError("请先在左侧勾选至少一段要引用的公共经历。", 400)
        ctx = tailoring_context(workspace, selected, data)
        output = run_writing_skill(ctx, ResumeTailoringSkill())
        report = evaluate_resume(
            ctx.jd_text,
            output.full_resume_markdown,
            ctx.valid_facts,
            ctx.profile,
            output,
            layout_density=ctx.layout_density,
        )
        trace = {
            **output.model_dump(),
            "source_experiences": ctx.selected_experiences,
            "jd_text": ctx.jd_text,
            "position": ctx.position,
        }
        state = store.save_workspace_agent_state(
            item_id,
            {
                "tailoring_trace": trace,
                "eval_report": report.model_dump(),
                "eval_input": eval_input(ctx, output.full_resume_markdown),
            },
            expected_updated_at=workspace["updated_at"],
        )
        return {"tailoring": output, "eval_report": report, "agent_state": state}

    @app.post("/api/agent/workspaces/{item_id}/refs/{experience_id}/rewrite")
    def rewrite_experience(item_id: int, experience_id: int, data: RewriteInput):
        workspace, _ = store.workspace_agent_context(item_id, [])
        ref = next((r for r in workspace["refs"] if r["experience_id"] == experience_id), None)
        if ref is None:
            raise UserError("该岗位没有引用这段经历，请先勾选并保存草稿。", 404)
        if "jd_text" not in data.model_fields_set:
            data.jd_text = workspace["jd_text"]
        if "layout_density" not in data.model_fields_set:
            data.layout_density = workspace["layout_density"]
        trace = workspace["agent_state"].get("tailoring_trace", {})
        persona = ""
        if trace.get("jd_text") == data.jd_text and trace.get("position") == workspace["position"]:
            persona = trace.get("target_persona") or ""
        ctx = tailoring_context(workspace, [ref["experience"]], data, target_persona=persona)
        output = run_writing_skill(ctx, SingleExperienceRewriteSkill())
        store.save_workspace_agent_state(
            item_id,
            {
                "section_rewrites": {
                    str(experience_id): {
                        **output.model_dump(),
                        "source_experience": ctx.selected_experiences[0],
                        "jd_text": ctx.jd_text,
                    }
                }
            },
            expected_updated_at=workspace["updated_at"],
        )
        return output

    @app.post("/api/agent/workspaces/{item_id}/evaluate")
    def evaluate_workspace(item_id: int, data: EvaluationInput):
        workspace, selected = store.workspace_agent_context(item_id, data.experience_ids)
        ctx = tailoring_context(workspace, selected, data)
        trace = workspace["agent_state"].get("tailoring_trace", {})
        output = None
        previous_sources = [
            tailoring_source(source) for source in (trace.get("source_experiences") or [])
        ]
        if (
            trace.get("full_resume_markdown") == data.resume_markdown
            and previous_sources == ctx.selected_experiences
            and trace.get("jd_text") == ctx.jd_text
        ):
            output = ResumeTailoringOutput.model_validate(
                {key: trace[key] for key in ResumeTailoringOutput.model_fields if key in trace}
            )
        report = evaluate_resume(
            ctx.jd_text,
            data.resume_markdown,
            ctx.valid_facts,
            ctx.profile,
            output,
            layout_density=ctx.layout_density,
        )
        store.save_workspace_agent_state(
            item_id,
            {
                "eval_report": report.model_dump(),
                "eval_input": eval_input(ctx, data.resume_markdown),
            },
            expected_updated_at=workspace["updated_at"],
        )
        return report

    @app.get("/api/experiences")
    def experiences_api():
        return store.experiences()

    @app.get("/api/experiences/{item_id}")
    def experience_api(item_id: int):
        return store.experience(item_id)

    @app.post("/api/experiences", status_code=201)
    def create_experience(data: ExperienceInput):
        return store.save_experience(data.model_dump(exclude_unset=True))

    @app.put("/api/experiences/{item_id}")
    def update_experience(item_id: int, data: ExperienceUpdate):
        return store.save_experience(data.model_dump(exclude_unset=True), item_id)

    @app.post("/api/experiences/{item_id}/archive")
    def archive_experience(item_id: int, data: ArchiveInput):
        return store.archive_experience(item_id, data.archived)

    @app.delete("/api/experiences/{item_id}", status_code=204)
    def delete_experience(item_id: int, data: DeleteInput):
        store.delete_experience(item_id)
        return Response(status_code=204)

    @app.get("/api/workspaces")
    def workspaces_api(archived: bool = False):
        return store.workspaces(archived=archived)

    @app.post("/api/workspaces", status_code=201)
    def create_workspace(data: WorkspaceInput):
        return store.create_workspace(**data.model_dump())

    @app.get("/api/workspaces/{item_id}")
    def workspace_api(item_id: int):
        return store.workspace(item_id)

    @app.put("/api/workspaces/{item_id}")
    def update_workspace(item_id: int, data: WorkspaceUpdate):
        return store.save_workspace(item_id, data.model_dump(exclude_unset=True))

    @app.post("/api/workspaces/{item_id}/archive")
    def archive_workspace(item_id: int, data: WorkspaceArchiveInput):
        return store.archive_workspace(item_id, **data.model_dump())

    @app.put("/api/workspaces/{item_id}/stage")
    def update_stage(item_id: int, data: StageInput):
        return store.update_stage(item_id, **data.model_dump())

    @app.delete("/api/workspaces/{item_id}", status_code=204)
    def delete_workspace(item_id: int, data: DeleteInput):
        store.delete_workspace(item_id)
        return Response(status_code=204)

    @app.post("/api/workspaces/{item_id}/refs/{experience_id}/sync")
    def sync_reference(item_id: int, experience_id: int, data: RevisionInput):
        return store.sync_reference(item_id, experience_id, data.expected_updated_at)

    @app.post("/api/workspaces/{item_id}/submit")
    def submit(item_id: int, data: RevisionInput):
        return store.submit(item_id, data.expected_updated_at)

    @app.post("/api/preview", response_class=HTMLResponse)
    def preview(data: PreviewInput):
        return HTMLResponse(render_markdown(data.text))

    def pdf_response(item_id: int, content: bytes):
        return Response(
            content,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="resume-{item_id}.pdf"',
            },
        )

    @app.get("/api/workspaces/{item_id}/pdf")
    def pdf(item_id: int, allow_multiple_pages: bool = False):
        source = store.export_source(item_id, with_photo=True)
        return pdf_response(
            item_id,
            resume_pdf(
                source["text"],
                photo_bytes=source["photo_bytes"],
                layout_density=source["layout_density"],
                allow_multiple_pages=allow_multiple_pages,
            ),
        )

    @app.post("/api/workspaces/{item_id}/pdf")
    def draft_pdf(item_id: int, data: ResumePdfInput):
        photo = store.draft_export_photo(item_id, data.show_photo)
        return pdf_response(
            item_id,
            resume_pdf(data.text, photo, data.layout_density, allow_multiple_pages=True),
        )

    @app.get("/api/workspaces/{item_id}/photo")
    def workspace_photo(item_id: int):
        blob, mime = store.photo(item_id)
        return Response(content=blob, media_type=mime, headers={"Cache-Control": "no-store"})

    return app


app = create_app()
