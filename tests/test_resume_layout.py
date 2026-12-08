"""A4 density, historical compatibility and source-level writing quality."""

import json
from io import BytesIO

import pytest
from pypdf import PdfReader
from pypdf.generic import ContentStream

from app.agent.context_pipeline import convert_tailoring_to_llm, transform_tailoring_context
from app.agent.evaluator import evaluate_resume, resume_metrics, verify_tailoring_guardrails
from app.agent.llm_client import LLMClient
from app.agent.schemas import ResumeTailoringOutput
from app.agent.skills import ResumeTailoringSkill, SingleExperienceRewriteSkill
from app.layout import LAYOUT_PRESETS, page_budget
from app.pdf_export import TooLong, resume_pdf, split_trailing_date
from app.services import UserError
from tests.conftest import experience, save_draft
from tests.test_phase2b import facts, tailoring_output
from tests.test_photo_and_editor import image_bytes, upload


def workspace_update(workspace, **changes):
    return {
        "company": workspace["company"],
        "position": workspace["position"],
        "jd_text": workspace["jd_text"],
        "resume_markdown": "# 示例同学\n\n## 项目\n- 交付 **Python** 服务。",
        "experience_ids": [],
        "expected_updated_at": workspace["updated_at"],
        **changes,
    }


@pytest.mark.parametrize("density", LAYOUT_PRESETS)
def test_density_roundtrip_freeze_export_and_omitted_field(client, density):
    store = client.app.state.store
    workspace = store.create_workspace("示例公司", "后端开发")
    assert workspace["layout_density"] == "standard"
    saved = client.put(
        f"/api/workspaces/{workspace['id']}",
        json=workspace_update(workspace, layout_density=density),
    )
    assert saved.status_code == 200
    workspace = saved.json()
    assert workspace["layout_density"] == density
    # Older clients must not overwrite an existing choice with their omitted field.
    saved = client.put(f"/api/workspaces/{workspace['id']}", json=workspace_update(workspace))
    workspace = saved.json()
    assert workspace["layout_density"] == density
    frozen = store.submit(workspace["id"], workspace["updated_at"])
    assert frozen["snapshot"]["context"]["layout_density"] == density
    assert store.export_source(workspace["id"], with_photo=True)["layout_density"] == density
    assert client.get(f"/api/workspaces/{workspace['id']}/pdf").status_code == 200
    assert (
        client.put(
            f"/api/workspaces/{workspace['id']}",
            json=workspace_update(workspace, layout_density="relaxed"),
        ).status_code
        == 409
    )
    assert store.workspace(workspace["id"])["layout_density"] == density
    page = client.get(f"/workspaces/{workspace['id']}").text
    assert f'data-density="{density}" aria-pressed="true" disabled' in page
    assert page.count('class="density-tab') == 3
    assert page.count(" disabled>") == 3


def test_live_pdf_uses_unsaved_inputs_and_shows_the_line_that_wraps_to_page_two(client):
    store = client.app.state.store
    assert upload(client, image_bytes("gray")).status_code == 200
    created = store.create_workspace("公司", "岗位")
    workspace = store.workspace(created["id"])
    path = f"/api/workspaces/{workspace['id']}/pdf"
    start = "# 示例同学\n邮箱：demo@example.com\n\n## 项目经历\n\n"
    fitted = start + "- **Python** 项目开发记录。\n" * 35
    payload = {"text": fitted + "- 这是第二页唯一一条要点。\n", "show_photo": True}

    two = client.post(path, json=payload)
    assert two.status_code == 200
    assert two.headers["content-type"] == "application/pdf"
    pages = PdfReader(BytesIO(two.content)).pages
    assert len(pages) == 2
    assert len(pages[0].images) == 1
    assert "这是第二页唯一一条要点" in pages[1].extract_text()
    assert "这是第二页唯一一条要点" not in pages[0].extract_text()

    one = client.post(path, json={**payload, "text": fitted})
    assert len(PdfReader(BytesIO(one.content)).pages) == 1
    compact = client.post(path, json={**payload, "show_photo": False, "layout_density": "compact"})
    pages = PdfReader(BytesIO(compact.content)).pages
    assert len(pages) == 1
    assert len(pages[0].images) == 0
    assert "这是第二页唯一一条要点" in pages[0].extract_text()
    assert store.workspace(workspace["id"]) == workspace

    saved = save_draft(store, workspace, text=payload["text"])
    frozen = store.submit(saved["id"], saved["updated_at"])
    assert client.request("DELETE", "/api/settings/photo", json={}).status_code == 204
    readonly = client.get(path, params={"allow_multiple_pages": True})
    pages = PdfReader(BytesIO(readonly.content)).pages
    assert len(pages) == 2
    assert len(pages[0].images) == 1
    assert "这是第二页唯一一条要点" in pages[1].extract_text()
    assert client.post(path, json=payload).status_code == 409
    assert store.workspace(workspace["id"])["snapshot"] == frozen["snapshot"]


def test_pdf_photo_header_leaves_long_unsectioned_text_in_body():
    text = "# 示例同学\n邮箱：demo@example.com\n\n" + "一条项目记录。\n\n" * 65 + "最后一条记录。"
    document = resume_pdf(text, image_bytes("gray"), allow_multiple_pages=True)
    pages = PdfReader(BytesIO(document)).pages
    assert len(pages) == 2
    assert len(pages[0].images) == 1
    assert "邮箱：demo@example.com" in pages[0].extract_text()
    assert "最后一条记录" in pages[1].extract_text()


def test_invalid_density_is_rejected_without_saving(client):
    store = client.app.state.store
    workspace = store.create_workspace("公司", "岗位")
    update = workspace_update(workspace, layout_density="tiny")
    assert client.put(f"/api/workspaces/{workspace['id']}", json=update).status_code == 422
    with pytest.raises(UserError, match="排版密度"):
        store.save_workspace(workspace["id"], update)
    assert store.workspace(workspace["id"])["layout_density"] == "standard"
    for action in ("tailor", "evaluate", "refs/1/rewrite"):
        payload = (
            {"layout_density": "tiny"}
            if "rewrite" in action
            else {
                "jd_text": "Python",
                "resume_markdown": "正文",
                "experience_ids": [],
                "layout_density": "tiny",
                **({"company": "公司", "position": "岗位"} if action == "tailor" else {}),
            }
        )
        assert (
            client.post(
                f"/api/agent/workspaces/{workspace['id']}/{action}", json=payload
            ).status_code
            == 422
        )


def test_v6_migration_keeps_snapshot_bytes_and_defaults_to_standard(store):
    workspace = save_draft(store, store.create_workspace("旧公司", "旧岗位"))
    store.submit(workspace["id"], workspace["updated_at"])
    with store.db.transaction(write=True) as c:
        c.execute("DROP TRIGGER snapshots_no_update")
        row = c.execute("SELECT * FROM submitted_snapshots").fetchone()
        context = json.loads(row["frozen_context_json"])
        context.pop("layout_density")
        original = json.dumps(context, ensure_ascii=False)
        c.execute("UPDATE submitted_snapshots SET frozen_context_json=?", (original,))
        c.execute("ALTER TABLE job_workspaces DROP COLUMN layout_density")
        c.execute("PRAGMA user_version=6")
    store.db.initialize()
    store.db.initialize()
    with store.db.transaction() as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 7
        assert (
            c.execute("SELECT frozen_context_json FROM submitted_snapshots").fetchone()[0]
            == original
        )
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    frozen = store.workspace(workspace["id"])
    assert frozen["layout_density"] == "standard"
    assert "layout_density" not in frozen["snapshot"]["context"]
    assert store.export_source(workspace["id"], with_photo=True)["layout_density"] == "standard"


@pytest.mark.parametrize("density", LAYOUT_PRESETS)
def test_pdf_density_safe_type_and_photo(density):
    text = "# 示例同学\n电话：123 | 邮箱：demo@example.com\n\n## 项目经历\n### 数据服务\n- **接口开发**：使用 **Python** 交付服务。"
    reader = PdfReader(BytesIO(resume_pdf(text, image_bytes("gray"), layout_density=density)))
    assert len(reader.pages) == 1
    page = reader.pages[0]
    assert len(page.images) == 1
    assert "交付服务" in page.extract_text()
    assert float(page.mediabox.width) == pytest.approx(595.276, abs=0.01)
    sizes = [
        float(args[1])
        for args, op in ContentStream(page.get_contents(), reader).operations
        if op == b"Tf"
    ]
    assert min(sizes) >= 9
    assert any(size == pytest.approx(LAYOUT_PRESETS[density]["font_size"]) for size in sizes)
    with pytest.raises(TooLong):
        resume_pdf("# 示例\n" + "- 项目开发结果。\n" * 110, layout_density=density)


@pytest.mark.parametrize(
    "n,limits", [(1, (4, 4, 2)), (2, (4, 4, 2)), (3, (3, 3, 2)), (4, (3, 2, 1, 0))]
)
def test_page_budget_by_selection_and_density(n, limits):
    for density, preset in LAYOUT_PRESETS.items():
        budget = page_budget(n, density)
        assert budget["resume_target_chars"] == list(preset["target_chars"])
        assert tuple(budget["max_bullets_by_tier"].values()) == limits
        assert budget["bullet_target_chars"] == [40, 80]


def test_tailoring_budget_is_trusted_and_applies_to_both_skills(store):
    exp = experience(store)
    ctx = transform_tailoring_context(
        company="公司",
        position="岗位",
        jd_text="Python",
        selected_experiences=[exp],
        user_settings=store.get_settings(),
        layout_density="compact",
    )
    assert ctx.layout_density == "compact"
    for skill in (ResumeTailoringSkill(), SingleExperienceRewriteSkill()):
        messages = convert_tailoring_to_llm(ctx, skill)
        assert "<page_budget>" in messages[0]["content"]
        assert '"resume_target_chars": [1050, 1300]' in messages[0]["content"]
        assert "成果前置" in messages[0]["content"]


@pytest.mark.parametrize("density", LAYOUT_PRESETS)
def test_evaluator_page_length_thresholds_and_markdown_metrics(density):
    assert resume_metrics(
        "## 标题\n\n- **动作**：[交付](https://example.com/ignored)\n* `Python`\n"
    ) == (13, 3)
    limit = LAYOUT_PRESETS[density]["warning_chars"]
    at_limit = evaluate_resume("", "文" * limit, {}, {}, layout_density=density)
    too_long = evaluate_resume("", "文" * (limit + 1), {}, {}, layout_density=density)
    assert not any("A4 单页" in issue.message for issue in at_limit.issues)
    assert any(
        "A4 单页" in issue.message and issue.severity == "warning" for issue in too_long.issues
    )
    many_lines = evaluate_resume("", "- 动作\n" * 65, {}, {}, layout_density=density)
    assert any("A4 单页" in issue.message for issue in many_lines.issues)


def test_evaluator_low_value_phrases_and_bold_ratio():
    bad = evaluate_resume(
        "Python", "- 体系化学习 Python，获得结课证书。\n* 口头反馈良好，上传下达。", {}, {}
    )
    assert bad.impact_score < 100
    assert any(
        all(word in issue.message for word in ("体系化学习", "结课证书", "口头反馈", "上传下达"))
        for issue in bad.issues
    )
    assert any("加粗锚点" in issue.message for issue in bad.issues)
    good = evaluate_resume("Python", "- **接口开发**：使用 **Python** 交付服务。", {}, {})
    assert not any("加粗锚点" in issue.message for issue in good.issues)


def test_legacy_agent_trace_can_be_loaded_and_reevaluated(client):
    store = client.app.state.store
    exp = experience(store, text="使用 Python 完成数据清洗，处理 2,000 条记录。", title="数据项目")
    legacy = tailoring_output().model_dump(exclude_defaults=True)
    assert not {"target_persona", "jd_gap_matrix", "dropped_facts"} & set(legacy)
    parsed = ResumeTailoringOutput.model_validate(legacy)
    assert parsed.target_persona == "" and parsed.jd_gap_matrix == parsed.dropped_facts == []
    section = parsed.tailored_experiences[0]
    assert (
        section.relevance_tier == "supporting"
        and section.priority_rank == 1
        and section.rationale == ""
    )
    workspace = save_draft(store, store.create_workspace("公司", "岗位", "Python"), [exp["id"]])
    _, selected = store.workspace_agent_context(workspace["id"], [exp["id"]])
    for source in selected:
        for fact in source["facts"]:
            fact.pop("topic")
    store.save_workspace_agent_state(
        workspace["id"],
        {"tailoring_trace": {**legacy, "source_experiences": selected, "jd_text": "Python"}},
    )
    response = client.post(
        f"/api/agent/workspaces/{workspace['id']}/evaluate",
        json={
            "jd_text": "Python",
            "resume_markdown": legacy["full_resume_markdown"],
            "experience_ids": [exp["id"]],
            "layout_density": "compact",
        },
    )
    assert response.status_code == 200
    assert response.json()["citation_check_passed"]
    assert (
        store.workspace(workspace["id"])["agent_state"]["eval_input"]["layout_density"] == "compact"
    )


def test_tailoring_and_rewrite_receive_requested_density(client, monkeypatch):
    store = client.app.state.store
    exp = experience(store, title="数据项目")
    workspace = save_draft(store, store.create_workspace("公司", "岗位", "Python"), [exp["id"]])
    client.put("/api/settings", json={"llm_api_key": "sk-test-fake"})
    calls = []

    def generate(_self, messages, output_model, _facts):
        calls.append(messages)
        if output_model is ResumeTailoringOutput:
            return tailoring_output()
        return output_model(
            experience_id=1,
            experience_title="数据项目",
            rewrite_note="强调交付",
            bullets=tailoring_output().tailored_experiences[0].bullets,
            markdown_block=tailoring_output().full_resume_markdown,
        )

    monkeypatch.setattr(LLMClient, "generate_guarded", generate)
    response = client.post(
        f"/api/agent/workspaces/{workspace['id']}/tailor",
        json={
            **workspace_update(workspace, layout_density="relaxed"),
            "experience_ids": [exp["id"]],
            "user_instruction": "",
            "resume_markdown": "",
            "expected_updated_at": workspace["updated_at"],
        },
    )
    # Tailoring has a separate contract from saving a draft.
    assert response.status_code == 422
    payload = {
        "company": "公司",
        "position": "岗位",
        "jd_text": "Python",
        "resume_markdown": "",
        "experience_ids": [exp["id"]],
        "layout_density": "relaxed",
    }
    assert (
        client.post(f"/api/agent/workspaces/{workspace['id']}/tailor", json=payload).status_code
        == 200
    )
    assert '"layout_density": "relaxed"' in calls[0][0]["content"]
    assert (
        client.post(
            f"/api/agent/workspaces/{workspace['id']}/refs/{exp['id']}/rewrite",
            json={"layout_density": "compact"},
        ).status_code
        == 200
    )
    assert '"layout_density": "compact"' in calls[1][0]["content"]


def test_priority_order_is_checked_against_body():
    output = tailoring_output()
    second = output.tailored_experiences[0].model_copy(deep=True)
    second.experience_id, second.experience_title, second.section_heading, second.priority_rank = (
        2,
        "辅助项目",
        "辅助项目",
        2,
    )
    second.bullets[0].source_fact_ids = ["EXP2_F01"]
    second.bullets[0].bullet_text = "交付辅助工具。"
    output.tailored_experiences.append(second)
    allowed = {
        **facts(),
        "EXP2_F01": {**facts()["EXP1_F01"], "experience_id": 2, "experience_title": "辅助项目"},
    }
    output.full_resume_markdown += "\n### 辅助项目\n- 交付辅助工具。"
    assert verify_tailoring_guardrails(output, allowed) == []
    output.tailored_experiences.reverse()
    errors = verify_tailoring_guardrails(output, allowed)
    assert any("priority_rank" in error for error in errors)
    assert any("正文经历顺序" in error for error in errors)


def test_dual_source_skills_role_perspective_and_overbold_evaluation(store):
    exp = experience(
        store,
        text="## 行动\n- **工作台设计**：2026.09 至今使用 Python、FastAPI 与 SQLite 落地产品原型。",
        title="求职工作台",
    )
    ctx = transform_tailoring_context(
        company="示例公司",
        position="AI 产品实习生",
        jd_text="负责 AI 产品需求分析、交互设计与评测指标制定，熟悉 Python。",
        selected_experiences=[exp],
        user_settings=store.get_settings(),
    )
    system_prompt = convert_tailoring_to_llm(ctx, ResumeTailoringSkill())[0]["content"]
    assert "专业技能章节可从 user_profile 与 allowed_facts" in system_prompt
    assert "岗位视角自适应" in system_prompt
    assert "严禁猜测或编造日期" in system_prompt

    heading = "求职工作台 | 独立产品设计与开发 | 2026.09 — 至今"
    bullet = "**产品定义与交互设计**：使用 Python、FastAPI 与 SQLite 落地产品原型。"
    body = (
        "# 林知行\n\n"
        "## 核心 AI 产品项目与作品\n"
        f"### {heading}\n"
        "技术栈：Python、FastAPI、SQLite\n"
        f"- {bullet}\n\n"
        "## 专业技能\n"
        "- **产品与技术栈**：Python、FastAPI、SQLite"
    )
    output = ResumeTailoringOutput.model_validate(
        {
            "target_persona": "兼具产品交互设计与工程落地能力的 AI 产品实习生",
            "strategy_summary": "核心 AI 产品项目前置，联合提炼真实技能。",
            "tailored_experiences": [
                {
                    "experience_id": exp["id"],
                    "experience_title": "求职工作台",
                    "section_heading": heading,
                    "relevance_tier": "core",
                    "priority_rank": 1,
                    "bullets": [
                        {
                            "topic": "工作台设计",
                            "bullet_text": bullet,
                            "source_fact_ids": [exp["facts"][0]["fact_id"]],
                            "matched_jd_keywords": ["Python"],
                        }
                    ],
                }
            ],
            "full_resume_markdown": body,
        }
    )
    assert verify_tailoring_guardrails(output, ctx.valid_facts) == []
    clean_report = evaluate_resume(ctx.jd_text, body, ctx.valid_facts, ctx.profile, output)
    assert clean_report.citation_check_passed and clean_report.faithfulness_score == 100
    assert not any("加粗" in issue.message for issue in clean_report.issues)

    overbold = "- **标题**：使用 **Python**、**FastAPI**、**SQLite** 完成 **原型**。"
    overbold_report = evaluate_resume("Python", overbold, ctx.valid_facts, ctx.profile)
    assert any("超过 3 处" in issue.message for issue in overbold_report.issues)


@pytest.mark.parametrize("density", LAYOUT_PRESETS)
def test_pdf_section_dividers_right_aligned_dates_and_subtitles(density):
    assert split_trailing_date("<b>示例大学</b> | 工学硕士 | 2025.09 — 至今") == (
        "<b>示例大学</b> | 工学硕士",
        "2025.09 — 至今",
    )
    assert split_trailing_date("求职工作台 | 独立开发 | 2026.06-2026.09") == (
        "求职工作台 | 独立开发",
        "2026.06-2026.09",
    )
    assert split_trailing_date("求职工作台 | 独立项目") is None
    assert split_trailing_date("电话：123 | 邮箱：demo@example.com") is None
    assert split_trailing_date("<b>跨列加粗 | 2026.09</b>") is None

    markdown_text = (
        "# 林知行\n电话：13800000000 | 邮箱：demo@example.com\n\n"
        "## 教育背景\n"
        "**示例理工大学** | 管理科学与工程（工学硕士） | 2025.09 — 至今\n"
        "研究方向：数据挖掘、智能体工程 | 核心课程：决策理论与方法\n\n"
        "## 核心 AI 产品项目与作品\n"
        "### 求职工作台 | 独立产品设计与开发 | 2026.09 — 至今\n"
        "技术栈：Python、FastAPI、SQLite\n"
        "- **产品定义与交互设计**：落地分块编辑与三档密度 A4 预览。"
    )
    pdf_bytes = resume_pdf(markdown_text, image_bytes("gray"), layout_density=density)
    reader = PdfReader(BytesIO(pdf_bytes))
    assert len(reader.pages) == 1
    page = reader.pages[0]
    extracted = page.extract_text()
    for expected in (
        "示例理工大学",
        "2025.09 — 至今",
        "研究方向：数据挖掘",
        "技术栈：Python、FastAPI、SQLite",
        "产品定义与交互设计",
    ):
        assert expected in extracted
    ops = list(ContentStream(page.get_contents(), reader).operations)
    font_sizes = [float(args[1]) for args, op in ops if op == b"Tf"]
    assert min(font_sizes) >= 9.0
    assert sum(op == b"l" for _, op in ops) >= 2
