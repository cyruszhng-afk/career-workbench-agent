"""Business rules shared by HTTP routes, demo data and tests."""

import json
from datetime import UTC, datetime

from app.database import Database

CATEGORIES = ("实习", "项目", "科研", "比赛")
EXPERIENCE_FIELDS = ("id", "title", "category", "content_markdown", "version", "updated_at")


class UserError(Exception):
    def __init__(self, message: str, status: int = 400):
        self.message = message
        self.status = status
        super().__init__(message)


def now():
    return datetime.now(UTC).isoformat(timespec="microseconds")


def required(value: str, label: str):
    if not value.strip():
        raise UserError(f"请填写{label}。")


def row_or_404(connection, table: str, item_id: int):
    # Table names are internal constants, never request input.
    row = connection.execute(f"SELECT * FROM {table} WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        raise UserError("这条记录不存在。", 404)
    return dict(row)


def check_editable(workspace, expected_updated_at):
    if workspace["status"] != "draft":
        raise UserError("已投递版本为只读，无法修改。", 409)
    if workspace["updated_at"] != expected_updated_at:
        raise UserError("此岗位已在其他页面更新。请先复制未保存内容，再刷新页面。", 409)


def experience_copy(experience):
    return {key: experience[key] for key in EXPERIENCE_FIELDS}


class Store:
    def __init__(self, database: Database):
        self.db = database

    def experiences(self):
        with self.db.transaction() as c:
            return [
                dict(r)
                for r in c.execute("""
                SELECT e.*, (SELECT count(*) FROM workspace_experience_refs r
                WHERE r.experience_id=e.id) AS reference_count
                FROM experiences e ORDER BY archived_at IS NOT NULL, updated_at DESC, id DESC
            """)
            ]

    def save_experience(self, data: dict, item_id: int | None = None):
        title = data["title"].strip()
        category = data["category"]
        content = data["content_markdown"].replace("\r\n", "\n")
        required(title, "经历名称")
        required(content, "经历正文")
        if category not in CATEGORIES:
            raise UserError("请选择有效的经历分类。")
        with self.db.transaction(write=True) as c:
            if item_id is None:
                cursor = c.execute(
                    """INSERT INTO experiences
                    (title,category,content_markdown,updated_at) VALUES (?,?,?,?)""",
                    (title, category, content, now()),
                )
                item_id = cursor.lastrowid
            else:
                old = row_or_404(c, "experiences", item_id)
                if old["version"] != data["expected_version"]:
                    raise UserError("经历已在其他页面更新。请先复制未保存内容，再刷新页面。", 409)
                if (old["title"], old["category"], old["content_markdown"]) != (
                    title,
                    category,
                    content,
                ):
                    c.execute(
                        """UPDATE experiences SET title=?,category=?,content_markdown=?,
                        version=version+1,updated_at=? WHERE id=?""",
                        (title, category, content, now(), item_id),
                    )
            return row_or_404(c, "experiences", item_id)

    def archive_experience(self, item_id, archived: bool):
        with self.db.transaction(write=True) as c:
            old = row_or_404(c, "experiences", item_id)
            if bool(old["archived_at"]) != archived:
                stamp = now()
                c.execute(
                    "UPDATE experiences SET archived_at=?,updated_at=? WHERE id=?",
                    (stamp if archived else None, stamp, item_id),
                )
            return row_or_404(c, "experiences", item_id)

    def delete_experience(self, item_id):
        with self.db.transaction(write=True) as c:
            row_or_404(c, "experiences", item_id)
            if c.execute(
                "SELECT 1 FROM workspace_experience_refs WHERE experience_id=?", (item_id,)
            ).fetchone():
                raise UserError("这段经历已被岗位引用，请使用归档保留已有资料。", 409)
            c.execute("DELETE FROM experiences WHERE id=?", (item_id,))

    def workspaces(self):
        with self.db.transaction() as c:
            return [
                dict(r)
                for r in c.execute("""
                SELECT w.*, (SELECT count(*) FROM workspace_experience_refs r
                WHERE r.workspace_id=w.id) AS reference_count,
                (SELECT count(*) FROM workspace_experience_refs r
                JOIN experiences e ON e.id=r.experience_id
                WHERE r.workspace_id=w.id AND e.version>r.referenced_version
                AND w.status='draft') AS stale_count
                FROM job_workspaces w ORDER BY w.updated_at DESC, w.id DESC
            """)
            ]

    def create_workspace(self, company, position, jd_text=""):
        required(company, "公司名称")
        required(position, "岗位名称")
        with self.db.transaction(write=True) as c:
            stamp = now()
            cursor = c.execute(
                """INSERT INTO job_workspaces
                (company,position,jd_text,created_at,updated_at) VALUES (?,?,?,?,?)""",
                (company.strip(), position.strip(), jd_text, stamp, stamp),
            )
            return row_or_404(c, "job_workspaces", cursor.lastrowid)

    def _detail(self, c, item_id):
        workspace = row_or_404(c, "job_workspaces", item_id)
        refs = []
        for row in c.execute(
            """SELECT r.*, e.version AS current_version,
            e.archived_at FROM workspace_experience_refs r JOIN experiences e
            ON e.id=r.experience_id WHERE r.workspace_id=? ORDER BY r.id""",
            (item_id,),
        ):
            ref = dict(row)
            ref["experience"] = json.loads(ref.pop("referenced_experience_json"))
            ref["stale"] = (
                workspace["status"] == "draft"
                and ref["current_version"] > ref["referenced_version"]
            )
            refs.append(ref)
        workspace["refs"] = refs
        snapshot = c.execute(
            "SELECT * FROM submitted_snapshots WHERE workspace_id=?", (item_id,)
        ).fetchone()
        workspace["snapshot"] = dict(snapshot) if snapshot else None
        if snapshot:
            workspace["snapshot"]["context"] = json.loads(snapshot["frozen_context_json"])
        return workspace

    def workspace(self, item_id):
        with self.db.transaction() as c:
            return self._detail(c, item_id)

    def save_workspace(self, item_id, data):
        required(data["company"], "公司名称")
        required(data["position"], "岗位名称")
        with self.db.transaction(write=True) as c:
            old = row_or_404(c, "job_workspaces", item_id)
            check_editable(old, data["expected_updated_at"])
            selected = set(data["experience_ids"])
            existing = {
                r[0]
                for r in c.execute(
                    "SELECT experience_id FROM workspace_experience_refs WHERE workspace_id=?",
                    (item_id,),
                )
            }
            for exp_id in sorted(selected - existing):
                experience = row_or_404(c, "experiences", exp_id)
                if experience["archived_at"]:
                    raise UserError("归档经历不能新增引用，请先恢复该经历。", 409)
                c.execute(
                    """INSERT INTO workspace_experience_refs
                    (workspace_id,experience_id,referenced_version,referenced_experience_json)
                    VALUES (?,?,?,?)""",
                    (
                        item_id,
                        exp_id,
                        experience["version"],
                        json.dumps(experience_copy(experience), ensure_ascii=False),
                    ),
                )
            for exp_id in existing - selected:
                c.execute(
                    "DELETE FROM workspace_experience_refs WHERE workspace_id=? AND experience_id=?",
                    (item_id, exp_id),
                )
            c.execute(
                """UPDATE job_workspaces SET company=?,position=?,jd_text=?,
                resume_markdown=?,updated_at=? WHERE id=?""",
                (
                    data["company"].strip(),
                    data["position"].strip(),
                    data["jd_text"],
                    data["resume_markdown"].replace("\r\n", "\n"),
                    now(),
                    item_id,
                ),
            )
            return self._detail(c, item_id)

    def sync_reference(self, item_id, experience_id, expected_updated_at):
        with self.db.transaction(write=True) as c:
            workspace = row_or_404(c, "job_workspaces", item_id)
            check_editable(workspace, expected_updated_at)
            if not c.execute(
                """SELECT 1 FROM workspace_experience_refs
                WHERE workspace_id=? AND experience_id=?""",
                (item_id, experience_id),
            ).fetchone():
                raise UserError("该岗位没有引用这段经历。", 404)
            experience = row_or_404(c, "experiences", experience_id)
            c.execute(
                """UPDATE workspace_experience_refs SET referenced_version=?,
                referenced_experience_json=? WHERE workspace_id=? AND experience_id=?""",
                (
                    experience["version"],
                    json.dumps(experience_copy(experience), ensure_ascii=False),
                    item_id,
                    experience_id,
                ),
            )
            c.execute("UPDATE job_workspaces SET updated_at=? WHERE id=?", (now(), item_id))
            return self._detail(c, item_id)

    def submit(self, item_id, expected_updated_at):
        with self.db.transaction(write=True) as c:
            workspace = self._detail(c, item_id)
            if workspace["status"] == "submitted":
                return workspace  # Idempotent retry; never overwrites a snapshot.
            check_editable(workspace, expected_updated_at)
            required(workspace["resume_markdown"], "简历正文后再标记投递")
            context = {key: workspace[key] for key in ("company", "position", "jd_text")}
            context["experience_refs"] = [
                {key: ref[key] for key in ("experience_id", "referenced_version", "experience")}
                for ref in workspace["refs"]
            ]
            stamp = now()
            c.execute(
                """INSERT INTO submitted_snapshots
                (workspace_id,frozen_markdown,frozen_context_json,submitted_at) VALUES (?,?,?,?)""",
                (
                    item_id,
                    workspace["resume_markdown"],
                    json.dumps(context, ensure_ascii=False),
                    stamp,
                ),
            )
            c.execute(
                "UPDATE job_workspaces SET status='submitted',updated_at=? WHERE id=?",
                (stamp, item_id),
            )
            return self._detail(c, item_id)

    def export_source(self, item_id):
        workspace = self.workspace(item_id)
        if workspace["snapshot"]:
            return workspace["snapshot"]["frozen_markdown"]
        return workspace["resume_markdown"]
