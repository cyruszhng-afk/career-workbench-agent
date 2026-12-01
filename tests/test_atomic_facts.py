import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.database import SCHEMA, Database
from app.main import create_app
from app.services import Store, UserError, experience_with_facts, extract_atomic_facts
from examples.seed import seed
from tests.conftest import experience, save_draft


def test_extract_sections_lists_paragraphs_and_source_text():
    markdown = """首个标题前的内容。\r

# 背景
普通段落第一行
普通段落第二行
---
## 任务 ##
1. 完成数据整理。
2) 编写说明。
### 行动
  - 使用 **Python、pandas** 清洗数据。
* 写单元测试。
+ 输出报告。
 -\u0020
#### 结果
交付可运行的工具。
* * *
___
##### 后续
保留待补充的描述。
###### 备注
数字 1.23 和 C++ 保持原样。
#
"""
    facts = extract_atomic_facts(7, markdown)
    assert facts == [
        {"fact_id": "EXP7_F01", "section": "通用", "topic": "通用", "text": "首个标题前的内容。"},
        {"fact_id": "EXP7_F02", "section": "背景", "topic": "背景", "text": "普通段落第一行"},
        {"fact_id": "EXP7_F03", "section": "背景", "topic": "背景", "text": "普通段落第二行"},
        {"fact_id": "EXP7_F04", "section": "任务", "topic": "任务", "text": "完成数据整理。"},
        {"fact_id": "EXP7_F05", "section": "任务", "topic": "任务", "text": "编写说明。"},
        {
            "fact_id": "EXP7_F06",
            "section": "行动",
            "topic": "行动",
            "text": "使用 **Python、pandas** 清洗数据。",
        },
        {"fact_id": "EXP7_F07", "section": "行动", "topic": "行动", "text": "写单元测试。"},
        {"fact_id": "EXP7_F08", "section": "行动", "topic": "行动", "text": "输出报告。"},
        {"fact_id": "EXP7_F09", "section": "结果", "topic": "结果", "text": "交付可运行的工具。"},
        {"fact_id": "EXP7_F10", "section": "后续", "topic": "后续", "text": "保留待补充的描述。"},
        {
            "fact_id": "EXP7_F11",
            "section": "备注",
            "topic": "备注",
            "text": "数字 1.23 和 C++ 保持原样。",
        },
    ]
    assert extract_atomic_facts(7, markdown) == facts


@pytest.mark.parametrize("content", ["", " \r\n\t", "# 行动\n---\n## 结果\n***\n___"])
def test_no_facts_for_empty_or_structural_markdown(content):
    assert extract_atomic_facts(1, content) == []


def test_list_topic_beats_subheading_and_resets_on_section_change():
    facts = extract_atomic_facts(
        4,
        "抬头下的说明。\n## 行动\n### 日报工具\n"
        "- **幂等校验**：核对重复提交。\n- 表格配置: 增加权限字段。\n"
        "- 为重试增加日志。\n- 这是一段很长的说明而不是用于标注主题名称的前缀：保留原文。\n"
        "## 结果\n交付工具。\n",
    )
    assert [fact["topic"] for fact in facts] == [
        "通用",
        "幂等校验",
        "表格配置",
        "日报工具",
        "日报工具",
        "结果",
    ]
    assert [fact["section"] for fact in facts] == ["通用", "行动", "行动", "行动", "行动", "结果"]
    assert facts[1]["text"] == "**幂等校验**：核对重复提交。"


def test_legacy_topic_fallback_does_not_reindex_saved_ids(store):
    exp = experience(store, text="## 行动\n- **日报工具**：增加权限字段。")
    old_facts = [{"fact_id": "EXP1_F05", "section": "行动", "text": exp["facts"][0]["text"]}]
    raw = json.dumps(old_facts, ensure_ascii=False)
    with store.db.transaction(write=True) as c:
        c.execute("UPDATE experiences SET facts_json=? WHERE id=?", (raw, exp["id"]))
    assert store.experiences()[0]["facts"] == [{**old_facts[0], "topic": "行动"}]
    assert experience_with_facts({"facts": [{"text": "无章节"}]})["facts"][0]["topic"] == "通用"
    with store.db.transaction() as c:
        assert c.execute("SELECT facts_json FROM experiences").fetchone()[0] == raw


def test_ids_are_unique_per_experience_and_support_more_than_99_lines():
    text = "\n".join("- 重复正文" for _ in range(101))
    first = extract_atomic_facts(1, text)
    second = extract_atomic_facts(2, text)
    ids = [fact["fact_id"] for fact in first + second]
    assert len(set(ids)) == 202
    assert first[0]["fact_id"] == "EXP1_F01"
    assert first[99]["fact_id"] == "EXP1_F100"
    assert first[100]["text"] == "重复正文"


def test_create_recompute_noop_and_archive_keep_version_rules(store):
    original = experience(store, text="## 行动\n- 编写脚本。\n- 添加测试。")
    expected = extract_atomic_facts(original["id"], original["content_markdown"])
    assert original["facts"] == expected
    with store.db.transaction() as c:
        assert json.loads(c.execute("SELECT facts_json FROM experiences").fetchone()[0]) == expected
    # Simulate a pre-upgrade empty cache. Re-saving repairs it without a new version.
    with store.db.transaction(write=True) as c:
        c.execute("UPDATE experiences SET facts_json='[]'")
    unchanged = store.save_experience({**original, "expected_version": 1}, original["id"])
    assert unchanged == original
    with store.db.transaction() as c:
        assert json.loads(c.execute("SELECT facts_json FROM experiences").fetchone()[0]) == expected
    updated = store.save_experience(
        {**original, "content_markdown": "## 结果\n- 交付工具。", "expected_version": 1},
        original["id"],
    )
    assert updated["version"] == 2
    assert updated["facts"] == [
        {
            "fact_id": f"EXP{original['id']}_F01",
            "section": "结果",
            "topic": "结果",
            "text": "交付工具。",
        }
    ]
    with pytest.raises(UserError, match="其他页面"):
        store.save_experience({**original, "expected_version": 1}, original["id"])
    assert store.experiences()[0]["facts"] == updated["facts"]
    archived = store.archive_experience(original["id"], True)
    assert archived["facts"] == updated["facts"]
    assert archived["version"] == 2


def test_references_sync_and_submission_preserve_their_own_facts(store):
    exp = experience(store, text="## 行动\n- 初版行动。")
    a = save_draft(store, store.create_workspace("甲", "岗位"), [exp["id"]], "# 甲的正文")
    b = save_draft(store, store.create_workspace("乙", "岗位"), [exp["id"]], "# 乙的正文")
    assert a["refs"][0]["experience"]["facts"] == exp["facts"]
    with store.db.transaction() as c:
        saved = json.loads(
            c.execute(
                "SELECT referenced_experience_json FROM workspace_experience_refs"
            ).fetchone()[0]
        )
        assert saved["facts"] == exp["facts"]
    updated = store.save_experience(
        {**exp, "expected_version": 1, "content_markdown": "## 结果\n- 新版结果。\n- 另一结果。"},
        exp["id"],
    )
    assert store.workspace(a["id"])["refs"][0]["experience"]["facts"] == exp["facts"]
    a = store.sync_reference(a["id"], exp["id"], a["updated_at"])
    assert a["refs"][0]["experience"]["facts"] == updated["facts"]
    assert a["resume_markdown"] == "# 甲的正文"
    assert store.workspace(b["id"])["refs"][0]["experience"]["facts"] == exp["facts"]
    # B freezes its v1 reference even though the public experience is already v2.
    frozen = store.submit(b["id"], b["updated_at"])
    frozen_exp = frozen["snapshot"]["context"]["experience_refs"][0]["experience"]
    assert frozen_exp["facts"] == exp["facts"]
    assert frozen_exp["version"] == 1
    persisted = frozen["snapshot"]["frozen_context_json"]
    assert json.loads(persisted)["experience_refs"][0]["experience"]["facts"] == exp["facts"]
    store.save_experience(
        {**updated, "expected_version": 2, "content_markdown": "## 行动\n第三版。"}, exp["id"]
    )
    assert store.workspace(b["id"])["snapshot"] == frozen["snapshot"]
    assert store.submit(b["id"], "retry")["snapshot"]["frozen_context_json"] == persisted


def legacy_database(path):
    """An actual v1 experience table and JSON copies lacking facts, including a freeze."""
    with sqlite3.connect(path) as c:
        c.executescript(
            """
            CREATE TABLE experiences (
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL CHECK (length(trim(title)) > 0),
                category TEXT NOT NULL CHECK (category IN ('实习','项目','科研','比赛')),
                content_markdown TEXT NOT NULL CHECK (length(trim(content_markdown)) > 0),
                version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
                updated_at TEXT NOT NULL,
                archived_at TEXT
            );
        """
            + SCHEMA
        )
        c.execute("PRAGMA user_version = 1")
        stamp = "2026-10-29T00:00:00+00:00"
        c.execute(
            "INSERT INTO experiences VALUES (1,?,?,?,?,?,NULL)",
            ("旧经历", "项目", "## 结果\n公共库第二版。", 2, stamp),
        )
        historical = {
            "id": 1,
            "title": "旧经历",
            "category": "项目",
            "version": 1,
            "content_markdown": "## 行动\n引用第一版。",
            "updated_at": stamp,
        }
        ref = {"experience_id": 1, "referenced_version": 1, "experience": historical}
        context = {
            "company": "历史公司",
            "position": "历史岗位",
            "jd_text": "历史 JD",
            "experience_refs": [ref],
        }
        for workspace_id in (1, 2):
            c.execute(
                "INSERT INTO job_workspaces (id,company,position,resume_markdown,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                (workspace_id, "历史公司", "历史岗位", "# 旧简历", stamp, stamp),
            )
            c.execute(
                "INSERT INTO workspace_experience_refs (workspace_id,experience_id,referenced_version,referenced_experience_json) VALUES (?,?,?,?)",
                (workspace_id, 1, 1, json.dumps(historical, ensure_ascii=False)),
            )
        c.execute(
            "INSERT INTO submitted_snapshots (workspace_id,frozen_markdown,frozen_context_json,submitted_at) VALUES (2,?,?,?)",
            ("# 旧简历", json.dumps(context, ensure_ascii=False), stamp),
        )
        c.execute("UPDATE job_workspaces SET status='submitted' WHERE id=2")


def raw_historical_rows(database):
    with database.transaction() as c:
        return {
            table: [dict(row) for row in c.execute(f"SELECT * FROM {table} ORDER BY id")]
            for table in ("job_workspaces", "workspace_experience_refs", "submitted_snapshots")
        }


def test_legacy_migration_and_read_backfill_do_not_rewrite_history(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    legacy_database(path)
    db = Database(path)
    before = raw_historical_rows(db)
    with db.transaction() as c:
        old_experience = dict(c.execute("SELECT * FROM experiences").fetchone())
        assert "facts_json" not in old_experience
    db.initialize()
    db.initialize()
    with db.transaction() as c:
        upgraded = dict(c.execute("SELECT * FROM experiences").fetchone())
        assert upgraded.pop("facts_json") == "[]"
        assert upgraded == old_experience
        assert c.execute("PRAGMA user_version").fetchone()[0] == 7
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    store = Store(db)
    public = store.experiences()[0]
    assert public["facts"][0]["text"] == "公共库第二版。"
    for workspace_id in (1, 2):
        w = store.workspace(workspace_id)
        assert w["refs"][0]["experience"]["facts"][0]["text"] == "引用第一版。"
        assert w["refs"][0]["experience"]["facts"][0]["fact_id"] == "EXP1_F01"
    snapshot = store.workspace(2)["snapshot"]
    assert (
        snapshot["context"]["experience_refs"][0]["experience"]["facts"][0]["text"]
        == "引用第一版。"
    )
    assert (
        "facts"
        not in json.loads(snapshot["frozen_context_json"])["experience_refs"][0]["experience"]
    )
    assert store.submit(2, "retry")["snapshot"] == snapshot
    after = raw_historical_rows(db)
    for row in after["job_workspaces"]:
        assert row.pop("show_photo") == 1
        assert row.pop("layout_density") == "standard"
    assert after == before
    # Submitting a legacy draft persists its own v1-derived facts, not the library v2.
    draft = store.workspace(1)
    frozen = store.submit(1, draft["updated_at"])
    encoded = json.loads(frozen["snapshot"]["frozen_context_json"])
    assert encoded["experience_refs"][0]["experience"]["facts"][0]["text"] == "引用第一版。"
    with pytest.raises(sqlite3.IntegrityError, match="immutable"), db.transaction(write=True) as c:
        c.execute("UPDATE submitted_snapshots SET frozen_context_json='{}' WHERE workspace_id=2")


def test_saved_snapshot_facts_are_not_recomputed_on_read(store, monkeypatch):
    exp = experience(store)
    w = save_draft(store, store.create_workspace("公司", "岗位"), [exp["id"]])
    frozen = store.submit(w["id"], w["updated_at"])

    def unexpected_recompute(*_args):
        pytest.fail("Persisted snapshot facts must be preserved verbatim")

    monkeypatch.setattr("app.services.extract_atomic_facts", unexpected_recompute)
    assert store.workspace(w["id"])["snapshot"] == frozen["snapshot"]


def test_demo_facts_are_available_without_resaving(tmp_path):
    path = tmp_path / "demo.sqlite3"
    seed(path)
    store = Store(Database(path))
    assert all(e["facts"] for e in store.experiences())
    for item in store.workspaces():
        w = store.workspace(item["id"])
        assert all(ref["experience"]["facts"] for ref in w["refs"])
        if w["snapshot"]:
            assert all(
                ref["experience"]["facts"] for ref in w["snapshot"]["context"]["experience_refs"]
            )


def test_api_and_html_escape_fact_content_and_keep_request_contract(client):
    payload = {
        "title": "事实测试",
        "category": "科研",
        "content_markdown": "## <img src=x onerror=alert(1)>\n- <script>alert(2)</script>",
    }
    response = client.post("/api/experiences", json=payload)
    assert response.status_code == 201
    exp = response.json()
    assert exp["facts"][0]["text"] == "<script>alert(2)</script>"
    assert client.get("/api/experiences").json()[0]["facts"] == exp["facts"]
    html = client.get("/experiences")
    assert 'class="fact-id"' in html.text
    assert 'class="fact-section"' in html.text
    assert 'class="fact-text"' in html.text
    assert "1 条事实" in html.text
    assert "&lt;script&gt;alert(2)&lt;/script&gt;" in html.text
    assert "<script>alert(2)</script>" not in html.text
    assert "<img src=x" not in html.text
    assert "script-src 'self'" in html.headers["content-security-policy"]
    w = client.post("/api/workspaces", json={"company": "公司", "position": "岗位"}).json()
    w = client.put(
        f"/api/workspaces/{w['id']}",
        json={
            "company": "公司",
            "position": "岗位",
            "jd_text": "",
            "resume_markdown": "# 简历",
            "experience_ids": [exp["id"]],
            "expected_updated_at": w["updated_at"],
        },
    ).json()
    assert w["refs"][0]["experience"]["facts"] == exp["facts"]
    frozen = client.post(
        f"/api/workspaces/{w['id']}/submit", json={"expected_updated_at": w["updated_at"]}
    ).json()
    assert (
        frozen["snapshot"]["context"]["experience_refs"][0]["experience"]["facts"] == exp["facts"]
    )


def test_legacy_database_is_migrated_by_application_startup(tmp_path):
    path = tmp_path / "startup.sqlite3"
    legacy_database(path)
    with TestClient(create_app(path)) as client:
        assert client.get("/api/experiences").json()[0]["facts"][0]["text"] == "公共库第二版。"
        w = client.get("/api/workspaces/2").json()
        assert (
            w["snapshot"]["context"]["experience_refs"][0]["experience"]["facts"][0]["text"]
            == "引用第一版。"
        )
