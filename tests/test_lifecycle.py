import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.database import SCHEMA, Database
from app.services import Store, UserError
from tests.conftest import experience, save_draft


def archive_job(store, workspace, archived=True):
    return store.archive_workspace(workspace["id"], archived, workspace["tracking_updated_at"])


@pytest.mark.parametrize("submitted", [False, True])
def test_archive_restore_is_independent_of_frozen_content(store, submitted):
    exp = experience(store)
    job = save_draft(store, store.create_workspace("公司", "岗位"), [exp["id"]])
    if submitted:
        job = store.submit(job["id"], job["updated_at"])
    archived = archive_job(store, job)
    assert store.workspaces() == []
    assert store.workspaces(archived=True)[0]["id"] == job["id"]
    # Archive retries do not advance the metadata revision.
    assert archive_job(store, job) == archived
    frozen = store.workspace(job["id"])
    for key in ("snapshot", "resume_markdown", "jd_text", "updated_at", "status", "refs"):
        assert frozen[key] == job[key]
    assert store.export_source(job["id"]) == job["resume_markdown"]
    with pytest.raises(UserError, match="归档"):
        save_draft(store, frozen, [exp["id"]])
    with pytest.raises(UserError, match="归档"):
        store.workspace_agent_context(job["id"], [exp["id"]])
    with pytest.raises(UserError, match="归档"):
        store.save_workspace_agent_state(job["id"], {"late_result": True})
    with pytest.raises(UserError, match="归档"):
        store.sync_reference(job["id"], exp["id"], job["updated_at"])
    restored = archive_job(store, {**job, **archived}, False)
    assert restored["archived_at"] is None
    assert store.workspaces(archived=True) == []
    assert store.workspaces()[0]["status"] == job["status"]


def test_custom_stage_persists_without_thawing_snapshot(store):
    job = save_draft(store, store.create_workspace("公司", "岗位"))
    frozen = store.submit(job["id"], job["updated_at"])
    tracking = store.update_stage(
        job["id"], "  业务负责人加面  ", "teal", job["tracking_updated_at"]
    )
    assert tracking["stage_name"] == "业务负责人加面"
    assert tracking["stage_color"] == "teal"
    current = store.workspace(job["id"])
    assert current["snapshot"] == frozen["snapshot"]
    assert current["updated_at"] == frozen["updated_at"]
    assert (
        store.update_stage(job["id"], "业务负责人加面", "teal", tracking["tracking_updated_at"])
        == tracking
    )
    with pytest.raises(UserError, match="其他页面"):
        store.update_stage(job["id"], "一面", "blue", job["tracking_updated_at"])
    with pytest.raises(UserError, match="其他页面"):
        archive_job(store, job)
    reopened = Database(store.db.path)
    reopened.initialize()
    assert Store(reopened).workspace(job["id"]) == current
    assert {"name": "业务负责人加面", "color": "teal"} in Store(reopened).stage_options()
    # Ordinary connections still cannot delete or modify frozen records, even
    # after the user has archived the workspace.
    archive_job(store, current)
    for sql in (
        "DELETE FROM submitted_snapshots",
        "DELETE FROM job_workspaces",
        "UPDATE submitted_snapshots SET frozen_markdown='changed'",
        "UPDATE job_workspaces SET status='draft'",
    ):
        with pytest.raises(sqlite3.IntegrityError), store.db.transaction(write=True) as c:
            c.execute(sql)


def test_stage_validation_and_archived_lock(store):
    job = store.create_workspace("公司", "岗位")
    with pytest.raises(UserError, match="先标记已投递"):
        store.update_stage(job["id"], "一面", "blue", job["tracking_updated_at"])
    for name, color in ((" ", "teal"), ("a" * 31, "blue"), ("一\n面", "blue"), ("一面", "#abc")):
        with pytest.raises(UserError):
            store.update_stage(job["id"], name, color, job["tracking_updated_at"])
    job = save_draft(store, job)
    job = store.submit(job["id"], job["updated_at"])
    tracking = archive_job(store, job)
    with pytest.raises(UserError, match="归档"):
        store.update_stage(job["id"], "一面", "blue", tracking["tracking_updated_at"])


@pytest.mark.parametrize("submitted", [False, True])
def test_delete_job_requires_archive_is_atomic_and_idempotent(store, submitted):
    exp = experience(store)
    job = save_draft(store, store.create_workspace("公司", "岗位"), [exp["id"]])
    if submitted:
        job = store.submit(job["id"], job["updated_at"])
    with pytest.raises(UserError, match="先归档"):
        store.delete_workspace(job["id"])
    archive_job(store, job)
    # A failure after deleting children must restore the entire application.
    with store.db.transaction(write=True) as c:
        c.execute("""CREATE TRIGGER deletion_failure BEFORE DELETE ON job_workspaces
        BEGIN SELECT RAISE(ABORT, 'delete failure'); END""")
    before = store.workspace(job["id"])
    with pytest.raises(sqlite3.IntegrityError, match="delete failure"):
        store.delete_workspace(job["id"])
    assert store.workspace(job["id"]) == before
    with store.db.transaction(write=True) as c:
        c.execute("DROP TRIGGER deletion_failure")
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert list(pool.map(store.delete_workspace, [job["id"]] * 3)) == [None] * 3
    store.db.initialize()
    replacement = store.create_workspace("新公司", "新岗位")
    assert replacement["id"] > job["id"]
    store.delete_workspace(job["id"])
    assert store.workspace(replacement["id"])["company"] == "新公司"
    assert store.experiences()[0]["reference_count"] == 0
    with store.db.transaction() as c:
        for table in ("workspace_tracking", "workspace_experience_refs", "submitted_snapshots"):
            assert (
                c.execute(
                    f"SELECT count(*) FROM {table} WHERE workspace_id=?", (job["id"],)
                ).fetchone()[0]
                == 0
            )
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []


def test_delete_archived_source_preserves_draft_frozen_copies_and_material_summaries(store):
    exp = experience(store)
    material = store.add_material("原始材料.md", "md", "本人负责清洗", exp["id"])
    draft = save_draft(store, store.create_workspace("草稿公司", "岗位"), [exp["id"]])
    submitted = save_draft(store, store.create_workspace("投递公司", "岗位"), [exp["id"]])
    frozen = store.submit(submitted["id"], submitted["updated_at"])
    saved_copy = draft["refs"][0]["experience"]
    with pytest.raises(UserError, match="先归档"):
        store.delete_experience(exp["id"])
    store.archive_experience(exp["id"], True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert list(pool.map(store.delete_experience, [exp["id"]] * 3)) == [None] * 3
    assert store.experiences() == []
    with pytest.raises(UserError):
        store.get_material(material["id"])
    draft = store.workspace(draft["id"])
    assert draft["refs"][0]["source_deleted"]
    assert not draft["refs"][0]["stale"]
    assert draft["refs"][0]["experience"] == saved_copy
    assert store.workspace(frozen["id"])["snapshot"] == frozen["snapshot"]
    assert store.workspaces()[0]["stale_count"] == 0
    # A kept historical source remains usable without fetching a missing original.
    assert store.workspace_agent_context(draft["id"], [exp["id"]])[1] == [saved_copy]
    draft = save_draft(store, draft, [exp["id"]])
    assert (
        store.submit(draft["id"], draft["updated_at"])["snapshot"]["context"]["experience_refs"][0][
            "experience"
        ]
        == saved_copy
    )
    store.db.initialize()
    new_exp = experience(store, title="新经历")
    assert new_exp["id"] > exp["id"]
    store.delete_experience(exp["id"])
    assert store.experiences()[0]["id"] == new_exp["id"]
    with store.db.transaction() as c:
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []


def test_exp_deletion_rollback_restores_its_materials(store):
    exp = experience(store)
    material = store.add_material("材料.txt", "txt", "内容", exp["id"])
    store.archive_experience(exp["id"], True)
    with store.db.transaction(write=True) as c:
        c.execute("""CREATE TRIGGER deletion_failure BEFORE DELETE ON experiences
        BEGIN SELECT RAISE(ABORT, 'delete failure'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        store.delete_experience(exp["id"])
    assert store.get_material(material["id"])["experience_id"] == exp["id"]
    assert store.experiences()[0]["id"] == exp["id"]


def test_v4_foreign_key_migration_preserves_original_bytes_and_guards(tmp_path):
    path = tmp_path / "v4.sqlite3"
    old_schema = SCHEMA.replace(
        "experience_id INTEGER NOT NULL,",
        "experience_id INTEGER NOT NULL REFERENCES experiences(id) ON DELETE RESTRICT,",
    )
    with sqlite3.connect(path) as c:
        c.executescript(old_schema)
        c.execute("PRAGMA user_version=4")
    database = Database(path)
    # Seed with the old restrictive FK, then remove lifecycle metadata to emulate v4.
    database.initialize()
    store = Store(database)
    exp = experience(store)
    job = save_draft(store, store.create_workspace("历史公司", "历史岗位"), [exp["id"]])
    store.submit(job["id"], job["updated_at"])
    with database.transaction(write=True) as c:
        # Rebuild only the reference table to the actual pre-v5 definition.
        sql = c.execute(
            "SELECT sql FROM sqlite_master WHERE name='workspace_experience_refs'"
        ).fetchone()[0]
        c.execute(
            sql.replace('"workspace_experience_refs"', "refs_old").replace(
                "experience_id INTEGER NOT NULL,",
                "experience_id INTEGER NOT NULL REFERENCES experiences(id) ON DELETE RESTRICT,",
            )
        )
        c.execute("INSERT INTO refs_old SELECT * FROM workspace_experience_refs")
        c.execute("DROP TABLE workspace_experience_refs")
        c.execute("ALTER TABLE refs_old RENAME TO workspace_experience_refs")
        c.execute("DROP TABLE workspace_tracking")
        c.execute("DROP TABLE entity_sequences")
        for trigger in ("snapshots_no_delete", "submitted_no_delete"):
            c.execute(f"DROP TRIGGER {trigger}")
        c.execute("""CREATE TRIGGER snapshots_no_delete BEFORE DELETE ON submitted_snapshots
        BEGIN SELECT RAISE(ABORT, 'Snapshot is immutable'); END""")
        c.execute("""CREATE TRIGGER submitted_no_delete BEFORE DELETE ON job_workspaces
        WHEN OLD.status='submitted' BEGIN SELECT RAISE(ABORT, 'Submitted workspace is read-only'); END""")
        c.execute("PRAGMA user_version=4")
        before = {
            table: [tuple(row) for row in c.execute(f"SELECT * FROM {table}")]
            for table in (
                "experiences",
                "job_workspaces",
                "workspace_experience_refs",
                "submitted_snapshots",
            )
        }
    database.initialize()
    database.initialize()
    with database.transaction() as c:
        for table, rows in before.items():
            assert [tuple(row) for row in c.execute(f"SELECT * FROM {table}")] == rows
        assert c.execute("PRAGMA user_version").fetchone()[0] == 7
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    store.archive_experience(exp["id"], True)
    store.delete_experience(exp["id"])
    job = store.workspace(job["id"])
    assert job["refs"][0]["source_deleted"]
    archive_job(store, job)
    store.delete_workspace(job["id"])


@pytest.mark.parametrize("kind", ["workspaces", "experiences"])
def test_http_deletion_confirmation_archive_and_retry_contract(client, kind):
    store = client.app.state.store
    record = store.create_workspace("公司", "岗位") if kind == "workspaces" else experience(store)
    url = f"/api/{kind}/{record['id']}"
    assert client.request("DELETE", url, json={}).status_code == 422
    assert client.request("DELETE", url, json={"confirmed": False}).status_code == 422
    assert client.request("DELETE", url, json={"confirmed": True}).status_code == 409
    if kind == "workspaces":
        archive_job(store, record)
    else:
        store.archive_experience(record["id"], True)
    for _ in range(2):
        assert client.request("DELETE", url, json={"confirmed": True}).status_code == 204


def test_http_tracking_and_archive_pages(client):
    store = client.app.state.store
    exp = experience(store)
    draft = save_draft(store, store.create_workspace("草稿公司", "草稿岗位"), [exp["id"]])
    job = save_draft(store, store.create_workspace("公司", "已投递岗位"))
    job = store.submit(job["id"], job["updated_at"])
    response = client.put(
        f"/api/workspaces/{job['id']}/stage",
        json={
            "stage_name": "<img src=x onerror=alert(1)>",
            "stage_color": "teal",
            "expected_tracking_updated_at": job["tracking_updated_at"],
        },
    )
    assert response.status_code == 200
    assert "&lt;img" in client.get("/workspaces").text
    assert "<img src=x" not in client.get("/workspaces").text
    assert "data-edit-stage" in client.get("/workspaces").text
    archive_job(store, draft)
    assert draft["id"] not in [w["id"] for w in client.get("/api/workspaces").json()]
    assert draft["id"] in [w["id"] for w in client.get("/api/workspaces?archived=true").json()]
    archived_page = client.get("/workspaces/archived")
    assert archived_page.status_code == 200
    assert "data-delete-workspace" in archived_page.text
    detail = client.get(f"/workspaces/{draft['id']}")
    assert detail.status_code == 200 and "归档只读" in detail.text
    assert 'id="save-workspace"' not in detail.text
    store.archive_experience(exp["id"], True)
    store.delete_experience(exp["id"])
    # Restored draft offers the historical copy as a checked source, so saving
    # the draft cannot silently drop references whose originals were deleted.
    draft = store.workspace(draft["id"])
    archive_job(store, draft, False)
    assert "保留的引用" in client.get(f"/workspaces/{draft['id']}").text
