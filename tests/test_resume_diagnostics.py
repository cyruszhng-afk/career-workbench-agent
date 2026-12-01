import json

import pytest

from app.agent.evaluator import (
    evaluate_resume,
    sanitize_markdown_formatting,
    verify_tailoring_guardrails,
)
from app.agent.llm_client import LLMClient
from app.agent.schemas import DroppedFact, JdGapItem, TailoredExperienceSection
from tests.conftest import experience, save_draft
from tests.test_phase2b import facts, tailoring_output


@pytest.mark.parametrize(
    ("original", "expected"),
    [
        ("提出** SFDGM-SVR 混合预测框架**", "提出**SFDGM-SVR 混合预测框架**"),
        ("- * *幂等校验**；**日报工具 **", "- **幂等校验**；**日报工具**"),
        ("* 列表项\n* *斜体*\n* ** 加粗项**", "* 列表项\n* *斜体*\n* **加粗项**"),
        ("**正确加粗**、** 改写后加粗 **", "**正确加粗**、**改写后加粗**"),
        (
            "** 上一行\n下一行 **\n\n~~~md\n** 示例 **\n~~~",
            "** 上一行\n下一行 **\n\n~~~md\n** 示例 **\n~~~",
        ),
    ],
)
def test_bold_sanitizer_repairs_same_line_markers_and_preserves_lists(original, expected):
    assert sanitize_markdown_formatting(original) == expected
    assert sanitize_markdown_formatting(expected) == expected


def test_bold_sanitizer_does_not_change_inline_code():
    sample = "* 行内代码 " + chr(96) + "** 示例 **" + chr(96) + "；**正文 **"
    assert sanitize_markdown_formatting(sample) == sample.replace("**正文 **", "**正文**")


def updating_bullet(text, fact_ids):
    output = tailoring_output(full_resume_markdown=f"### 数据项目\n- {text}")
    bullet = output.tailored_experiences[0].bullets[0]
    bullet.bullet_text = text
    bullet.source_fact_ids = fact_ids
    return output


def test_guard_accepts_omission_and_checks_gap_and_dropped_references():
    output = tailoring_output()
    allowed = {
        **facts(),
        "EXP2_F01": {
            "experience_id": 2,
            "experience_title": "协助例会",
            "section": "行动",
            "text": "整理会议纪要。",
        },
    }
    omitted = TailoredExperienceSection(
        experience_id=2,
        experience_title="协助例会",
        section_heading="协助例会",
        relevance_tier="omit",
        priority_rank=2,
        bullets=[],
    )
    output.tailored_experiences.append(omitted)
    output.dropped_facts = [DroppedFact(fact_id="EXP2_F01", reason="与目标岗位弱相关")]
    output.jd_gap_matrix = [
        JdGapItem(requirement="Python", status="matched", evidence_fact_ids=["EXP1_F01"])
    ]
    assert verify_tailoring_guardrails(output, allowed) == []
    output.full_resume_markdown += "\n### **协助例会**\n- 整理会议纪要。"
    assert any("已略去" in error for error in verify_tailoring_guardrails(output, allowed))
    output.dropped_facts[0].fact_id = "EXP2_F98"
    output.jd_gap_matrix[0].evidence_fact_ids = ["EXP1_F99"]
    errors = verify_tailoring_guardrails(output, allowed)
    assert any("dropped_facts" in error and "不存在" in error for error in errors)
    assert any("jd_gap_matrix" in error and "不存在" in error for error in errors)


def test_guard_distinguishes_hard_topic_jumps_from_causal_chain():
    allowed = facts()
    allowed["EXP1_F01"]["topic"] = "日报工具"
    allowed["EXP1_F02"]["topic"] = "预测实验"
    ids = list(allowed)
    for invalid in (
        updating_bullet("编写会议纪要，使用幂等校验排查重复日报。", ids[:1]),
        updating_bullet("验证日报去重；同时调整预测参数。", ids),
    ):
        assert any("缝合" in error for error in verify_tailoring_guardrails(invalid, allowed))
        report = evaluate_resume("", invalid.full_resume_markdown, allowed, {}, invalid)
        assert any(
            "缝合" in issue.message and issue.severity == "warning" for issue in report.issues
        )
    valid = updating_bullet("验证日报幂等性，从而交付可运行脚本。", ids)
    assert verify_tailoring_guardrails(valid, facts()) == []


def test_evaluator_flags_visible_mixed_items_and_source_details_lost():
    allowed = facts()
    allowed["EXP1_F01"]["text"] = "用 Python、飞书多维表格与幂等校验处理日报。"
    output = updating_bullet("优化流程，提升系统可靠性。", ["EXP1_F01"])
    report = evaluate_resume("日报工具", output.full_resume_markdown, allowed, {}, output)
    issue = next(issue for issue in report.issues if "流失" in issue.message)
    assert issue.dimension == "表达含金量" and issue.severity == "info"
    assert all(term in issue.suggestion for term in ("Python", "飞书多维表格", "幂等"))
    edited = "1. 补全会议纪要；同时\n   排查接口重复提交。\n2. 使用 Python 实现日报校验。"
    report = evaluate_resume("日报工具", edited, allowed, {}, output)
    assert not any("流失" in issue.message for issue in report.issues)
    issue = next(issue for issue in report.issues if "缝合" in issue.message)
    assert issue.dimension == "表达含金量" and issue.severity == "warning"
    assert "排查接口" in issue.message


def test_generation_reflects_on_mixed_topic_and_saves_repaired_diagnostics(client, monkeypatch):
    store = client.app.state.store
    exp = experience(
        store,
        title="数据项目",
        text="## 行动\n- **日报工具**：用 Python 和飞书多维表格排查重复提交。\n- **会议协调**：整理例会纪要。",
    )
    jd = "Python、权限治理、分布式"
    workspace = save_draft(store, store.create_workspace("示例公司", "数据岗位", jd), [exp["id"]])
    client.put("/api/settings", json={"llm_api_key": "sk-test-only-fake"})
    good = updating_bullet(
        "排查** 日报工具**的重复提交，使用 Python 和飞书多维表格。", ["EXP1_F01"]
    )
    good.target_persona = "用数据工具解决流程问题的开发者"
    good.tailored_experiences[0].bullets[0].topic = "日报工具"
    good.dropped_facts = [DroppedFact(fact_id="EXP1_F02", reason="例会与数据岗位弱相关")]
    good.jd_gap_matrix = [
        JdGapItem(requirement="Python", status="matched", evidence_fact_ids=["EXP1_F01"]),
        JdGapItem(
            requirement="权限治理",
            status="expression_gap",
            evidence_fact_ids=["EXP1_F01"],
            action_hint="补充实际配置过的权限范围。",
        ),
        JdGapItem(requirement="分布式", status="true_gap", action_hint="从已有排障经验谈迁移。"),
    ]
    bad = updating_bullet("写例会纪要；同时排查接口。", ["EXP1_F01", "EXP1_F02"])
    rewrite = {
        "experience_id": 1,
        "experience_title": "数据项目",
        "rewrite_note": "保留工具名。",
        "bullets": [good.tailored_experiences[0].bullets[0].model_dump()],
        "markdown_block": good.full_resume_markdown,
    }
    calls = []
    replies = iter([bad.model_dump_json(), good.model_dump_json(), json.dumps(rewrite)])

    def complete(_self, messages, **_kwargs):
        calls.append(messages.copy())
        return next(replies)

    monkeypatch.setattr(LLMClient, "complete", complete)
    path = f"/api/agent/workspaces/{workspace['id']}"
    result = client.post(
        path + "/tailor",
        json={
            "company": "示例公司",
            "position": "数据岗位",
            "jd_text": jd,
            "resume_markdown": "",
            "experience_ids": [exp["id"]],
        },
    )
    assert result.status_code == 200
    trace = result.json()["agent_state"]["tailoring_trace"]
    assert "排查**日报工具**" in trace["full_resume_markdown"]
    assert trace["target_persona"] == good.target_persona
    assert trace["skill_gaps"][0]["missing_skill"] == "分布式"
    assert "主题: 日报工具" in calls[0][1]["content"]
    assert "缝合" in calls[1][-1]["content"]

    rewritten = client.post(path + "/refs/1/rewrite", json={})
    assert rewritten.status_code == 200
    assert "排查**日报工具**" in rewritten.json()["markdown_block"]
    assert good.target_persona in calls[2][1]["content"]
    assert (
        "排查**日报工具**"
        in store.workspace(workspace["id"])["agent_state"]["section_rewrites"]["1"]["bullets"][0][
            "bullet_text"
        ]
    )

    draft = save_draft(store, workspace, [exp["id"]], text=trace["full_resume_markdown"])
    frozen = store.submit(draft["id"], draft["updated_at"])
    assert frozen["agent_state"]["tailoring_trace"] == trace
    page = client.get(f"/workspaces/{draft['id']}")
    assert 'style="' not in page.text and "<script>" not in page.text
    csp = page.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "style-src 'self'" in csp and "unsafe-inline" not in csp
