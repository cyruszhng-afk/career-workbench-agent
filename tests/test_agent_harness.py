"""Agentic retrieval, discovery interview circuit breaker, tool loop, Hard Gate, and Trace tests."""

import json

from app.agent.harness import ToolCallUnsupportedError
from app.agent.llm_client import LLMClient
from app.agent.schemas import JdDiscoveryOutput
from app.agent.tools import MaterialSearchIndex, build_tailoring_tools
from tests.conftest import experience, save_draft
from tests.test_phase2b import facts, tailoring_output

KEY = "sk-test-agent-harness-9999"


def parse_ndjson(response) -> list[dict]:
    assert "application/x-ndjson" in response.headers["content-type"]
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def test_material_search_index_retrieves_bilingual_hits_and_enforces_scope(store):
    selected = experience(store, text="## 行动\n设计 AI 破冰助手。", title="青藤之恋产品拆解")
    secret = experience(store, text="## 行动\n其他未勾选项目。", title="未勾选保密经历")
    m1 = store.add_material(
        "青藤报告.pdf",
        "pdf",
        "第一部分：产品定位分析。\n"
        + ("背景调研填充文本。" * 60)
        + "\n第四部分：评测闭环设计，搭建离线黄金集盲测与线上 24h 回复率、屏蔽率、客诉率护栏指标体系，并预埋 Feature Flag 支持秒级回滚。",
        selected["id"],
    )
    m_secret = store.add_material(
        "保密文档.md",
        "md",
        "秘密内容：离线黄金集与绝密指标 99.9%。",
        secret["id"],
    )

    ws = store.create_workspace("众合云科", "AI 产品实习生", "负责 AI 产品评测体系设计")
    materials, audit = store.scoped_materials_and_audit([selected["id"]], ws["id"])
    assert len(materials) == 1 and materials[0]["id"] == m1["id"]
    assert audit["selected_experience_count"] == 1
    assert audit["excluded_experience_count"] == 1
    assert audit["credentials_isolated"] is True

    index = MaterialSearchIndex(materials, {selected["id"]})
    res = index.search("离线黄金集 护栏 Feature Flag")
    assert res["hits"] and res["hits"][0]["material_id"] == m1["id"]
    assert "离线黄金集盲测" in res["hits"][0]["snippet"]
    assert "绝密指标" not in json.dumps(res, ensure_ascii=False)

    chunk = index.read_chunk(m1["id"], start_char=res["hits"][0]["start_char"], max_chars=400)
    assert "Feature Flag" in chunk["excerpt"]
    assert index.retrieved_chars > 0

    # Cross-scope access is strictly denied.
    denied_search = index.search("绝密", experience_id=secret["id"])
    assert "error" in denied_search and "拒绝" in denied_search["error"]
    denied_read = index.read_chunk(m_secret["id"])
    assert "error" in denied_read and "拒绝" in denied_read["error"]


def test_discovery_enforces_retrieval_first_and_applies_circuit_breaker_writeback(
    client, monkeypatch
):
    store = client.app.state.store
    client.put("/api/settings", json={"llm_api_key": KEY})
    exp = experience(
        store,
        text="## 背景\n分析社交 App。\n## 任务\n设计 AI 破冰方案。\n## 行动\n- **交互设计**：设计官方第三方话题助手。\n## 结果\n输出产品方案文档。",
        title="青藤之恋产品拆解",
    )
    mat = store.add_material(
        "青藤报告.pdf",
        "pdf",
        "评测方案：设计离线黄金集盲测与线上 24h 回复率/屏蔽率护栏指标，预埋 Feature Flag 支持秒级回滚。",
        exp["id"],
    )
    exp = store.experience(exp["id"])
    ws_main = save_draft(
        store,
        store.create_workspace(
            "众合云科", "AI 产品实习生", "负责 AI 交互设计、评测指标体系与多模态视频生成"
        ),
        [exp["id"]],
        text="# 简历草稿\n保留的手写正文。",
    )
    ws_other = save_draft(
        store,
        store.create_workspace("另一公司", "产品实习生", "JD"),
        [exp["id"]],
        text="# 另一岗位草稿",
    )

    premature_discovery = JdDiscoveryOutput.model_validate(
        {
            "fit_summary": "具备 AI 交互方案设计基础。",
            "matched_points": ["AI 破冰交互设计"],
            "mined_facts": [],
            "mismatch_warnings": [
                {
                    "jd_requirement": "多模态视频生成经验",
                    "reason": "当前经历与档案未涉及视频生成模型或工作流。",
                    "mitigation_tip": "面试时可结合文本/Agent 评测方法谈跨模态迁移思路。",
                }
            ],
            "interview_questions": [
                {
                    "id": "Q1",
                    "experience_id": exp["id"],
                    "experience_title": exp["title"],
                    "jd_requirement": "AI 评测体系",
                    "question": "在《青藤之恋》方案中是否设计过离线或线上评测指标？",
                    "options": ["设计了离线测试集", "设计了线上回复率/客诉率护栏"],
                }
            ],
        }
    )
    final_discovery = JdDiscoveryOutput.model_validate(
        {
            "fit_summary": "与 AI 产品实习生核心职责高度契合，已在原始报告中挖出评测护栏细节。",
            "matched_points": ["AI 交互与边界设计", "评测护栏体系"],
            "mined_facts": [
                {
                    "experience_id": exp["id"],
                    "experience_title": exp["title"],
                    "material_id": mat["id"],
                    "material_filename": "青藤报告.pdf",
                    "jd_requirement": "AI 评测体系",
                    "proposed_fact": "搭建离线黄金集盲测与线上 24h 回复率/屏蔽率护栏指标，预埋 Feature Flag 支持秒级回滚。",
                    "evidence_quote": "设计离线黄金集盲测与线上 24h 回复率/屏蔽率护栏指标",
                }
            ],
            "mismatch_warnings": [
                {
                    "jd_requirement": "多模态视频生成经验",
                    "reason": "当前经历与档案均无视频生成相关项目。",
                    "mitigation_tip": "诚实说明差距，突出通用 AI 评测框架的可迁移性。",
                }
            ],
            "interview_questions": [
                {
                    "id": "Q1",
                    "experience_id": exp["id"],
                    "experience_title": exp["title"],
                    "jd_requirement": "方案报告体量与调研深度",
                    "question": "这份产品拆解报告的大致体量或调研样本范围是？",
                    "options": ["约万字完整方案文档", "对比分析 3～5 款竞品"],
                }
            ],
        }
    )

    # Turn 1: model lazily tries to ask user without searching materials -> Harness intercepts!
    # Turn 2: model calls search_raw_materials tool!
    # Turn 3: model returns grounded discovery with mined_facts + 1 targeted question.
    replies = iter(
        [
            {
                "role": "assistant",
                "content": premature_discovery.model_dump_json(),
                "tool_calls": [],
            },
            {
                "role": "assistant",
                "content": "我先去检索原始报告中是否有现成的评测体系细节。",
                "tool_calls": [
                    {
                        "id": "call_search_1",
                        "type": "function",
                        "function": {
                            "name": "search_raw_materials",
                            "arguments": json.dumps({"query": "评测 黄金集 护栏"}),
                        },
                    }
                ],
            },
            {"role": "assistant", "content": final_discovery.model_dump_json(), "tool_calls": []},
        ]
    )
    monkeypatch.setattr(LLMClient, "complete", lambda *_a, **_kw: next(replies))

    res = client.post(
        f"/api/agent/workspaces/{ws_main['id']}/discover?stream=1",
        json={
            "company": ws_main["company"],
            "position": ws_main["position"],
            "jd_text": ws_main["jd_text"],
            "experience_ids": [exp["id"]],
        },
    )
    assert res.status_code == 200
    events = parse_ndjson(res)
    phases = [e["trace_step"]["phase"] for e in events if e["type"] == "step"]
    assert "nudge" in phases and "tool_call" in phases and "hard_gate" in phases
    result_data = next(e["data"] for e in events if e["type"] == "result")
    discovery = result_data["discovery"]
    assert discovery["status"] == "pending"
    assert len(discovery["mined_facts"]) == 1
    assert any("未涉及" in opt for opt in discovery["interview_questions"][0]["options"])
    trace = result_data["trace"]
    assert trace["hard_gate"]["passed"] is True
    assert trace["tool_calls_count"] == 1
    assert trace["context_audit"]["retrieved_chars"] > 0

    # Apply confirmed mined fact + interview answer -> incremental merge + version bump + sync!
    merged_star = (
        "## 背景\n分析社交 App。\n"
        "## 任务\n设计 AI 破冰方案。\n"
        "## 行动\n"
        "- **交互设计**：设计官方第三方话题助手。\n"
        "- **评测闭环**：搭建离线黄金集盲测与线上 24h 回复率/屏蔽率护栏指标，预埋 Feature Flag 支持秒级回滚。\n"
        "## 结果\n输出约万字完整产品拆解与方案文档。"
    )
    monkeypatch.setattr(
        LLMClient,
        "complete",
        lambda *_a, **_kw: json.dumps(
            {
                "title_suggestion": exp["title"],
                "category_suggestion": "项目",
                "is_sufficient": True,
                "structured_star_markdown": merged_star,
                "completeness_note": "已无损合入确认事实。",
                "follow_up_questions": [],
            },
            ensure_ascii=False,
        ),
    )
    applied = client.post(
        f"/api/agent/workspaces/{ws_main['id']}/discovery/apply",
        json={
            "items": [
                {
                    "experience_id": exp["id"],
                    "source": "mined_fact",
                    "label": "AI 评测体系（青藤报告.pdf）",
                    "text": discovery["mined_facts"][0]["proposed_fact"],
                },
                {
                    "experience_id": exp["id"],
                    "source": "interview_answer",
                    "label": "方案报告体量",
                    "text": "约万字完整方案文档",
                },
            ]
        },
    )
    assert applied.status_code == 200
    body = applied.json()
    assert body["updated_experiences"][0]["version"] == exp["version"] + 1
    assert any("Feature Flag" in f["text"] for f in body["updated_experiences"][0]["facts"])
    assert body["agent_state"]["discovery_state"]["status"] == "completed"
    # Current workspace synced without overwriting manual resume draft; other workspace stays stale.
    ws_after = store.workspace(ws_main["id"])
    assert ws_after["resume_markdown"] == "# 简历草稿\n保留的手写正文。"
    assert ws_after["refs"][0]["referenced_version"] == exp["version"] + 1
    assert not ws_after["refs"][0]["stale"]
    assert store.workspace(ws_other["id"])["refs"][0]["stale"] is True


def test_tailoring_tools_self_correct_overflow_and_preserve_trace_in_frozen_snapshot(
    client, monkeypatch
):
    store = client.app.state.store
    client.put("/api/settings", json={"llm_api_key": KEY})
    exp = experience(
        store,
        text="## 行动\n使用 Python 完成数据清洗，处理 2,000 条记录。\n## 结果\n交付可运行脚本。",
        title="数据项目",
    )
    ws = save_draft(
        store,
        store.create_workspace("示例公司", "数据开发", "Python 数据清洗"),
        [exp["id"]],
        text="",
    )

    overflow_draft = (
        "# 林同学\n\n## 项目经历\n"
        + "- **数据清洗**：使用 Python 处理 2,000 条记录，形成闭环。\n" * 45
    )
    valid_output = tailoring_output(
        full_resume_markdown="# 林同学\n\n## 项目经历\n### 数据项目\n- **数据清洗**：使用 Python 完成数据清洗，处理 2,000 条记录。"
    )
    valid_output.tailored_experiences[0].bullets[
        0
    ].bullet_text = "**数据清洗**：使用 Python 完成数据清洗，处理 2,000 条记录。"

    # Turn 1: Agent calls check_page_layout & inspect_resume_quality on overflowing draft with cliche.
    # Turn 2: Agent reads tool observations, fixes both overflow & cliche, calls verify_fact_citations.
    # Turn 3: Agent outputs clean final JSON passing Server Hard Gate.
    replies = iter(
        [
            {
                "role": "assistant",
                "content": "先干跑 A4 排版与质量巡检。",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {
                            "name": "check_page_layout",
                            "arguments": json.dumps({"resume_markdown": overflow_draft}),
                        },
                    },
                    {
                        "id": "c2",
                        "type": "function",
                        "function": {
                            "name": "inspect_resume_quality",
                            "arguments": json.dumps({"resume_markdown": overflow_draft}),
                        },
                    },
                ],
            },
            {
                "role": "assistant",
                "content": "发现超页与套话，已精简并通过引用预检。",
                "tool_calls": [
                    {
                        "id": "c3",
                        "type": "function",
                        "function": {
                            "name": "verify_fact_citations",
                            "arguments": valid_output.model_dump_json(),
                        },
                    }
                ],
            },
            {"role": "assistant", "content": valid_output.model_dump_json(), "tool_calls": []},
        ]
    )
    monkeypatch.setattr(LLMClient, "complete", lambda *_a, **_kw: next(replies))

    res = client.post(
        f"/api/agent/workspaces/{ws['id']}/tailor?stream=1",
        json={
            "company": "示例公司",
            "position": "数据开发",
            "jd_text": "Python 数据清洗",
            "resume_markdown": "",
            "experience_ids": [exp["id"]],
        },
    )
    assert res.status_code == 200
    events = parse_ndjson(res)
    tool_steps = [
        e["trace_step"]
        for e in events
        if e["type"] == "step" and e["trace_step"]["phase"] == "tool_call"
    ]
    assert [s["tool_name"] for s in tool_steps] == [
        "check_page_layout",
        "inspect_resume_quality",
        "verify_fact_citations",
    ]
    assert tool_steps[0]["result_preview"]["fits_single_page"] is False
    assert "闭环" in tool_steps[1]["result_preview"]["cliches_found"]
    assert tool_steps[2]["result_preview"]["passed"] is True
    result_data = next(e["data"] for e in events if e["type"] == "result")
    assert result_data["trace"]["hard_gate"]["passed"] is True
    assert len(result_data["agent_state"]["agent_traces"]) == 1

    # Save draft and freeze snapshot -> trace must remain preserved in frozen snapshot & UI!
    ws_saved = save_draft(
        store, store.workspace(ws["id"]), [exp["id"]], text=valid_output.full_resume_markdown
    )
    frozen = store.submit(ws_saved["id"], ws_saved["updated_at"])
    assert len(frozen["agent_state"]["agent_traces"]) == 1
    assert frozen["agent_state"]["agent_traces"][0]["tool_calls_count"] == 3

    frozen_html = client.get(f"/workspaces/{ws['id']}")
    assert 'id="agent-trace-dock"' in frozen_html.text
    assert 'id="trace-drawer"' in frozen_html.text
    assert 'style="' not in frozen_html.text and "<script>" not in frozen_html.text


def test_max_steps_prevents_infinite_tool_loop_and_handles_tool_fallback(monkeypatch):
    valid_output = tailoring_output()
    tools = build_tailoring_tools(
        jd_text="Python",
        valid_facts=facts(),
        profile={},
        layout_density="standard",
        single_mode=False,
    )
    seen_tools_flag = []

    def endless_tool_model(_self, messages, *, tools=None, **_kwargs):
        seen_tools_flag.append(bool(tools))
        if tools:
            return {
                "role": "assistant",
                "content": "继续检查。",
                "tool_calls": [
                    {
                        "id": f"loop_{len(seen_tools_flag)}",
                        "type": "function",
                        "function": {
                            "name": "inspect_resume_quality",
                            "arguments": json.dumps(
                                {"resume_markdown": "- 使用 Python 清洗数据。"}
                            ),
                        },
                    }
                ],
            }
        return {"role": "assistant", "content": valid_output.model_dump_json(), "tool_calls": []}

    monkeypatch.setattr(LLMClient, "complete", endless_tool_model)
    llm = LLMClient("https://example.com/v1", KEY, "mock")
    llm.configure_agent(tools=tools, max_steps=3, kind="tailor")
    out = llm.generate_guarded(
        [{"role": "system", "content": "sys"}, {"role": "user", "content": "usr"}],
        type(valid_output),
        facts(),
    )
    assert out == valid_output
    # With max_steps=3: turns 1 & 2 allow tools, turn 3 forces tool_choice off & closes loop.
    assert seen_tools_flag == [True, True, False]
    assert llm.last_trace["steps_used"] == 3
    assert any(s["phase"] == "nudge" for s in llm.last_trace["steps"])
    assert llm.last_trace["hard_gate"]["passed"] is True

    # Provider returning HTTP 400 on `tools` gracefully falls back to JSON mode + Hard Gate.
    def unsupported_tools_model(_self, _messages, *, tools=None, **_kwargs):
        if tools:
            raise ToolCallUnsupportedError("不支持 tools", 502)
        return {"role": "assistant", "content": valid_output.model_dump_json(), "tool_calls": []}

    monkeypatch.setattr(LLMClient, "complete", unsupported_tools_model)
    llm_fb = LLMClient("https://example.com/v1", KEY, "mock-no-tools")
    llm_fb.configure_agent(tools=tools, max_steps=4, kind="tailor")
    out_fb = llm_fb.generate_guarded(
        [{"role": "system", "content": "sys"}, {"role": "user", "content": "usr"}],
        type(valid_output),
        facts(),
    )
    assert out_fb == valid_output
    assert llm_fb.last_trace["tool_protocol_fallback"] is True
    assert llm_fb.last_trace["hard_gate"]["passed"] is True


def test_discovery_skip_and_draft_workspace_csp_contracts(client):
    store = client.app.state.store
    exp = experience(store, text="## 行动\n开发工具。", title="工具项目")
    ws = save_draft(store, store.create_workspace("公司", "岗位", "JD"), [exp["id"]])
    store.save_workspace_agent_state(
        ws["id"],
        {
            "discovery_state": {
                "fit_summary": "匹配度良好。",
                "matched_points": [],
                "mined_facts": [],
                "mismatch_warnings": [],
                "interview_questions": [],
                "status": "pending",
            }
        },
    )
    skipped = client.post(f"/api/agent/workspaces/{ws['id']}/discovery/apply", json={"skip": True})
    assert skipped.status_code == 200
    assert skipped.json()["agent_state"]["discovery_state"]["status"] == "skipped"

    html = client.get(f"/workspaces/{ws['id']}")
    assert html.status_code == 200
    for dom_id in (
        "run-discover-btn",
        "discovery-panel",
        "agent-trace-dock",
        "trace-pill-btn",
        "trace-drawer",
    ):
        assert f'id="{dom_id}"' in html.text
    assert 'style="' not in html.text and "<script>" not in html.text
