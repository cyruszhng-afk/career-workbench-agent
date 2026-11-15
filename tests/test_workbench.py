import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.database import Database
from app.services import Store, UserError
from tests.conftest import experience, save_draft


def test_versions_and_noop_save(store):
    exp = experience(store)
    assert exp["version"] == 1
    unchanged = store.save_experience({**exp, "expected_version": 1}, exp["id"])
    assert unchanged == exp
    updated = store.save_experience({**exp, "title": "新标题", "expected_version": 1}, exp["id"])
    assert updated["version"] == 2
    with pytest.raises(UserError, match="其他页面"):
        store.save_experience({**exp, "expected_version": 1}, exp["id"])


def test_two_workspaces_stale_sync_isolated_and_frozen(store):
    exp = experience(store)
    a = save_draft(
        store,
        store.create_workspace("甲公司", "Python 实习", "JD A"),
        [exp["id"]],
        "# A 的专属简历",
    )
    b = save_draft(
        store, store.create_workspace("乙公司", "数据分析", "JD B"), [exp["id"]], "# B 的专属简历"
    )
    updated = store.save_experience(
        {**exp, "content_markdown": "已确认的新行动", "expected_version": 1}, exp["id"]
    )
    assert [w["stale_count"] for w in store.workspaces()] == [1, 1]
    assert store.workspace(a["id"])["refs"][0]["experience"] == {
        k: exp[k]
        for k in (
            "id",
            "title",
            "category",
            "content_markdown",
            "version",
            "updated_at",
            "facts",
            "materials",
        )
    }
    a = store.sync_reference(a["id"], exp["id"], a["updated_at"])
    assert a["resume_markdown"] == "# A 的专属简历"
    assert a["refs"][0]["referenced_version"] == 2
    assert not a["refs"][0]["stale"]
    assert store.workspace(b["id"])["refs"][0]["stale"]
    # Freeze B's older material copy, not the latest shared library content.
    frozen = store.submit(b["id"], b["updated_at"])
    snapshot = frozen["snapshot"]
    context = snapshot["context"]
    assert context["jd_text"] == "JD B"
    assert context["experience_refs"][0]["experience"]["version"] == 1
    store.save_experience({**updated, "title": "第三版标题", "expected_version": 2}, exp["id"])
    store.archive_experience(exp["id"], True)
    assert store.workspace(b["id"])["snapshot"] == snapshot
    assert store.export_source(b["id"]) == "# B 的专属简历"
    assert not store.workspace(b["id"])["refs"][0]["stale"]
    assert store.submit(b["id"], "old-retry-token")["snapshot"] == snapshot


def test_draft_fields_and_reference_selection_are_isolated(store):
    exp = experience(store)
    a = save_draft(store, store.create_workspace("甲", "岗位甲"), [exp["id"]])
    b = save_draft(store, store.create_workspace("乙", "岗位乙"), [exp["id"]], "# 乙")
    a = store.save_workspace(
        a["id"],
        {
            "company": "改名的甲",
            "position": "新岗位",
            "jd_text": "独立 JD",
            "resume_markdown": "# 甲的简历",
            "experience_ids": [],
            "expected_updated_at": a["updated_at"],
        },
    )
    assert a["refs"] == []
    assert store.workspace(b["id"]) == b
    assert store.experiences()[0]["version"] == 1
    assert store.experiences()[0]["content_markdown"] == exp["content_markdown"]


def test_reselect_existing_experience_does_not_silently_sync(store):
    exp = experience(store)
    w = save_draft(store, store.create_workspace("公司", "岗位"), [exp["id"]])
    store.save_experience({**exp, "title": "新版标题", "expected_version": 1}, exp["id"])
    w = save_draft(store, w, [exp["id"], exp["id"]])
    assert len(w["refs"]) == 1
    assert w["refs"][0]["referenced_version"] == 1


def test_archive_restore_and_delete_rules(store):
    exp = experience(store)
    store.archive_experience(exp["id"], True)
    assert store.experiences()[0]["version"] == 1
    w = store.create_workspace("公司", "岗位")
    with pytest.raises(UserError, match="归档"):
        save_draft(store, w, [exp["id"]])
    store.archive_experience(exp["id"], False)
    w = save_draft(store, w, [exp["id"]])
    with pytest.raises(UserError, match="先归档"):
        store.delete_experience(exp["id"])
    save_draft(store, w, [])
    store.archive_experience(exp["id"], True)
    store.delete_experience(exp["id"])
    assert store.experiences() == []


def test_stale_page_cannot_overwrite_or_submit(store):
    w = store.create_workspace("公司", "岗位")
    fresh = save_draft(store, w, text="# 最新正文")
    with pytest.raises(UserError, match="其他页面"):
        save_draft(store, w, text="# 旧页面的正文")
    with pytest.raises(UserError, match="其他页面"):
        store.submit(w["id"], w["updated_at"])
    assert store.workspace(w["id"]) == fresh


def test_invalid_reference_rolls_back_entire_save(store):
    exp = experience(store)
    w = store.create_workspace("公司", "岗位")
    with pytest.raises(UserError):
        save_draft(store, w, [exp["id"], 999999])
    assert store.workspace(w["id"])["refs"] == []
    assert store.workspace(w["id"])["updated_at"] == w["updated_at"]


def test_submission_failure_rolls_back_snapshot_and_status(store):
    w = save_draft(store, store.create_workspace("公司", "岗位"))
    with store.db.transaction(write=True) as c:
        c.execute("""CREATE TRIGGER simulate_failure BEFORE UPDATE OF status ON job_workspaces
            BEGIN SELECT RAISE(ABORT, 'simulated write failure'); END;""")
    with pytest.raises(sqlite3.IntegrityError, match="simulated"):
        store.submit(w["id"], w["updated_at"])
    restored = store.workspace(w["id"])
    assert restored["snapshot"] is None
    assert restored["status"] == "draft"


def test_empty_resume_cannot_freeze(store):
    w = store.create_workspace("公司", "岗位")
    with pytest.raises(UserError, match="简历正文"):
        store.submit(w["id"], w["updated_at"])
    assert store.workspace(w["id"])["snapshot"] is None


def test_submitted_workspace_rejects_mutations_and_database_guards(store):
    exp = experience(store)
    w = save_draft(store, store.create_workspace("公司", "岗位"), [exp["id"]])
    frozen = store.submit(w["id"], w["updated_at"])
    with pytest.raises(UserError, match="只读"):
        save_draft(store, frozen)
    with pytest.raises(UserError, match="只读"):
        store.sync_reference(w["id"], exp["id"], frozen["updated_at"])
    for sql in (
        "UPDATE submitted_snapshots SET frozen_markdown='changed'",
        "DELETE FROM submitted_snapshots",
        "UPDATE job_workspaces SET jd_text='changed'",
        "DELETE FROM job_workspaces",
        "DELETE FROM workspace_experience_refs",
        "UPDATE workspace_experience_refs SET referenced_version=8",
    ):
        with pytest.raises(sqlite3.IntegrityError), store.db.transaction(write=True) as c:
            c.execute(sql)


def test_foreign_keys_and_reference_copy_consistency(store):
    exp = experience(store)
    w = store.create_workspace("公司", "岗位")
    with store.db.transaction() as c:
        assert c.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    for item_id, version in ((9999, 1), (exp["id"], 9)):
        with pytest.raises(sqlite3.IntegrityError), store.db.transaction(write=True) as c:
            c.execute(
                """INSERT INTO workspace_experience_refs
                (workspace_id,experience_id,referenced_version,referenced_experience_json)
                VALUES (?,?,?,?)""",
                (w["id"], item_id, version, json.dumps(exp)),
            )


def test_reopening_database_preserves_content_and_initialization_is_idempotent(store):
    exp = experience(store)
    w = save_draft(store, store.create_workspace("公司", "岗位"), [exp["id"]])
    store.submit(w["id"], w["updated_at"])
    db = Database(store.db.path)
    db.initialize()
    assert Store(db).workspace(w["id"]) == store.workspace(w["id"])


def test_simultaneous_submission_creates_only_one_snapshot(store):
    w = save_draft(store, store.create_workspace("公司", "岗位"))
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(store.submit, w["id"], w["updated_at"]) for _ in range(2)]
        results = [future.result() for future in futures]
    assert results[0]["snapshot"]["id"] == results[1]["snapshot"]["id"]
    with store.db.transaction() as c:
        assert c.execute("SELECT count(*) FROM submitted_snapshots").fetchone()[0] == 1
