"""Business rules shared by HTTP routes, demo data and tests."""

import base64
import json
import re
from copy import deepcopy
from datetime import UTC, datetime

from app.configuration import Profile, SettingsInput
from app.credentials import mask_api_key
from app.database import Database
from app.errors import UserError
from app.layout import LAYOUT_PRESETS, normalize_density
from app.lifecycle import DEFAULT_STAGES, STAGE_COLORS

CATEGORIES = ("实习", "项目", "科研", "比赛")
STAR_SECTIONS = {"背景", "任务", "行动", "结果"}
FACT_LIST_PREFIX = re.compile(r"^(?:[-*+]\s+|\d+[.)]\s+)")
EXPERIENCE_FIELDS = (
    "id",
    "title",
    "category",
    "content_markdown",
    "version",
    "updated_at",
    "facts",
    "materials",
)


def extract_atomic_facts(experience_id: int, content_markdown: str) -> list[dict]:
    """Split nonempty Markdown lines in source order; IDs are scoped to a version.

    This is a deterministic indexing rule, not semantic extraction or verification.
    Preserve inline Markdown so no substantive source text is silently removed.
    """
    facts = []
    section = "通用"
    subtopic = ""
    for raw_line in content_markdown.splitlines():
        line = raw_line.strip()
        if not line or re.fullmatch(r"(?:-\s*){3,}|(?:\*\s*){3,}|(?:_\s*){3,}", line):
            continue
        heading = re.fullmatch(r"(#{1,6})(?!#)\s*(.*?)\s*", line)
        if heading:
            title = re.sub(r"\s+#+$", "", heading[2]).strip()
            if title:
                if heading[1] == "###" and title not in STAR_SECTIONS:
                    subtopic = title
                elif title in STAR_SECTIONS or len(heading[1]) <= 2 or not subtopic:
                    section, subtopic = title, ""
            continue
        source_line = raw_line.lstrip()
        prefix = FACT_LIST_PREFIX.match(source_line)
        text = source_line[prefix.end() :].strip() if prefix else line
        if text:
            topic = ""
            if prefix:
                label = re.match(r"^([^：:]+)[：:]", text)
                if label:
                    candidate = label[1].strip().strip("*").strip()
                    if 2 <= len(candidate) <= 18:
                        topic = candidate
            facts.append(
                {
                    "fact_id": f"EXP{experience_id}_F{len(facts) + 1:02d}",
                    "section": section,
                    "topic": topic or subtopic or section,
                    "text": text,
                }
            )
    return facts


def fact_with_topic(fact):
    return {**fact, "topic": fact.get("topic") or fact.get("section") or "通用"}


def experience_with_facts(experience):
    """Enrich legacy records using only their own saved Markdown, never the library.

    Old immutable snapshots are enriched in memory; their stored JSON is untouched.
    Nonempty saved fact arrays are authoritative, including in frozen snapshots.
    """
    result = dict(experience)
    serialized = result.pop("facts_json", "[]")
    facts = result.get("facts")
    if not facts:
        try:
            facts = json.loads(serialized)
        except (TypeError, ValueError):
            facts = None
    if not isinstance(facts, list) or not facts:
        facts = extract_atomic_facts(result["id"], result["content_markdown"])
    result["facts"] = [fact_with_topic(fact) for fact in facts]
    result.setdefault("materials", [])
    return result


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
    if workspace.get("archived_at"):
        raise UserError("岗位已归档，请先恢复后再编辑。", 409)
    if workspace["status"] != "draft":
        raise UserError("已投递版本为只读，无法修改。", 409)
    if workspace["updated_at"] != expected_updated_at:
        raise UserError("此岗位已在其他页面更新。请先复制未保存内容，再刷新页面。", 409)


def experience_copy(experience):
    experience = experience_with_facts(experience)
    return {key: experience[key] for key in EXPERIENCE_FIELDS}


class Store:
    def __init__(self, database: Database):
        self.db = database

    def get_settings(self, mask_key=True):
        with self.db.transaction() as c:
            result = row_or_404(c, "user_settings", 1)
            result["has_photo"] = result.pop("photo_blob") is not None
            reference = result.pop("llm_key_ref")
            result["api_key_masked"] = result.pop("llm_key_masked")
            result["has_api_key"] = bool(reference)
            result["api_key_storage"] = "system_keyring"
            if not mask_key:
                result["llm_api_key"] = self.db.secrets.read(reference) if reference else ""
        result["profile"] = Profile.model_validate(
            json.loads(result.pop("profile_json"))
        ).model_dump()
        return result

    def save_settings(self, data):
        values = SettingsInput.model_validate(data).model_dump()
        created_reference = None
        old_reference = ""
        try:
            with self.db.transaction(write=True) as c:
                old = row_or_404(c, "user_settings", 1)
                old_reference = old["llm_key_ref"]
                reference = old_reference
                masked = old["llm_key_masked"]
                if values["llm_api_key"]:
                    created_reference = self.db.secrets.store(values["llm_api_key"])
                    reference = created_reference
                    masked = mask_api_key(values["llm_api_key"])
                c.execute(
                    """UPDATE user_settings SET llm_provider=?,llm_base_url=?,llm_key_ref=?,
                    llm_key_masked=?,llm_model=?,profile_json=?,writing_rules=?,updated_at=? WHERE id=1""",
                    (
                        values["llm_provider"],
                        values["llm_base_url"].rstrip("/"),
                        reference,
                        masked,
                        values["llm_model"],
                        json.dumps(values["profile"], ensure_ascii=False),
                        values["writing_rules"],
                        now(),
                    ),
                )
        except Exception:
            if created_reference:
                self.db.secrets.discard(created_reference)
            raise
        if created_reference and old_reference:
            self.db.secrets.discard(old_reference)
        return self.get_settings()

    def save_photo(self, blob, mime):
        with self.db.transaction(write=True) as c:
            stamp = now()
            c.execute(
                "UPDATE user_settings SET photo_blob=?,photo_mime=?,photo_updated_at=? WHERE id=1",
                (blob, mime, stamp),
            )
        return {"has_photo": True, "photo_updated_at": stamp}

    def delete_photo(self):
        with self.db.transaction(write=True) as c:
            c.execute(
                "UPDATE user_settings SET photo_blob=NULL,photo_mime='',photo_updated_at=? "
                "WHERE id=1 AND photo_blob IS NOT NULL",
                (now(),),
            )

    def photo(self, item_id=None):
        with self.db.transaction() as c:
            if item_id is None:
                photo = self._photo(c)
            else:
                workspace = row_or_404(c, "job_workspaces", item_id)
                photo = self._photo(c, workspace)
            if photo is None:
                raise UserError("尚未上传证件照，或当前岗位未启用照片。", 404)
            return photo

    @staticmethod
    def _photo(c, workspace=None):
        if workspace is not None:
            if workspace["status"] == "submitted":
                # Legacy snapshots without a photo must never pick up a later one.
                row = c.execute(
                    "SELECT frozen_context_json FROM submitted_snapshots WHERE workspace_id=?",
                    (workspace["id"],),
                ).fetchone()
                context = json.loads(row["frozen_context_json"])
                frozen = context.get("frozen_photo")
                if not context.get("show_photo") or not frozen:
                    return None
                return base64.b64decode(frozen["data_base64"], validate=True), frozen["mime"]
            if not workspace["show_photo"]:
                return None
        row = c.execute("SELECT photo_blob,photo_mime FROM user_settings WHERE id=1").fetchone()
        return (row["photo_blob"], row["photo_mime"]) if row["photo_blob"] else None

    @staticmethod
    def _material_summary(row, preview=False):
        fields = ("id", "filename", "file_type", "char_count", "created_at")
        result = {key: row[key] for key in fields}
        if preview:
            result["preview_snippet"] = row["content_text"][:200]
        return result

    def _experience(self, c, row):
        result = experience_with_facts(row)
        result["materials"] = [
            self._material_summary(m)
            for m in c.execute(
                "SELECT * FROM raw_materials WHERE experience_id=? ORDER BY id", (result["id"],)
            )
        ]
        return result

    def get_material(self, material_id):
        with self.db.transaction() as c:
            return row_or_404(c, "raw_materials", material_id)

    def add_material(self, filename, file_type, content_text, experience_id=None):
        required(content_text, "可提取文字的材料")
        with self.db.transaction(write=True) as c:
            if experience_id is not None:
                row_or_404(c, "experiences", experience_id)
            cursor = c.execute(
                """INSERT INTO raw_materials
                (experience_id,filename,file_type,content_text,char_count,created_at)
                VALUES (?,?,?,?,?,?)""",
                (experience_id, filename, file_type, content_text, len(content_text), now()),
            )
            if experience_id is not None:
                c.execute(
                    "UPDATE experiences SET version=version+1,updated_at=? WHERE id=?",
                    (now(), experience_id),
                )
            return self._material_summary(row_or_404(c, "raw_materials", cursor.lastrowid), True)

    def delete_material(self, material_id):
        with self.db.transaction(write=True) as c:
            old = row_or_404(c, "raw_materials", material_id)
            c.execute("DELETE FROM raw_materials WHERE id=?", (material_id,))
            if old["experience_id"] is not None:
                c.execute(
                    "UPDATE experiences SET version=version+1,updated_at=? WHERE id=?",
                    (now(), old["experience_id"]),
                )

    def experiences(self):
        with self.db.transaction() as c:
            return [
                self._experience(c, r)
                for r in c.execute("""
                SELECT e.*, (SELECT count(*) FROM workspace_experience_refs r
                WHERE r.experience_id=e.id) AS reference_count
                FROM experiences e ORDER BY archived_at IS NOT NULL, updated_at DESC, id DESC
            """)
            ]

    def experience(self, item_id: int):
        with self.db.transaction() as c:
            row = c.execute(
                """
                SELECT e.*, (SELECT count(*) FROM workspace_experience_refs r
                WHERE r.experience_id=e.id) AS reference_count
                FROM experiences e WHERE e.id=?
                """,
                (item_id,),
            ).fetchone()
            if row is None:
                raise UserError("这条记录不存在。", 404)
            return self._experience(c, dict(row))

    def save_experience(self, data: dict, item_id: int | None = None):
        title = data["title"].strip()
        category = data["category"]
        content = data["content_markdown"].replace("\r\n", "\n")
        required(title, "经历名称")
        required(content, "经历正文")
        if category not in CATEGORIES:
            raise UserError("请选择有效的经历分类。")
        with self.db.transaction(write=True) as c:
            material_ids = data.get("material_ids")
            selected = set(material_ids or [])
            for material_id in selected:
                material = row_or_404(c, "raw_materials", material_id)
                if material["experience_id"] is not None and material["experience_id"] != item_id:
                    raise UserError("材料已属于其他经历，不能重复绑定。", 409)
            old_materials = (
                {
                    r[0]
                    for r in c.execute(
                        "SELECT id FROM raw_materials WHERE experience_id=?", (item_id,)
                    )
                }
                if item_id
                else set()
            )
            materials_changed = material_ids is not None and selected != old_materials
            if item_id is None:
                item_id = self.db.next_id(c, "experiences")
                c.execute(
                    """INSERT INTO experiences
                    (id,title,category,content_markdown,updated_at) VALUES (?,?,?,?,?)""",
                    (item_id, title, category, content, now()),
                )
            else:
                old = row_or_404(c, "experiences", item_id)
                if old["version"] != data["expected_version"]:
                    raise UserError("经历已在其他页面更新。请先复制未保存内容，再刷新页面。", 409)
                if (old["title"], old["category"], old["content_markdown"]) != (
                    title,
                    category,
                    content,
                ) or materials_changed:
                    c.execute(
                        """UPDATE experiences SET title=?,category=?,content_markdown=?,
                        version=version+1,updated_at=? WHERE id=?""",
                        (title, category, content, now(), item_id),
                    )
            facts = extract_atomic_facts(item_id, content)
            c.execute(
                "UPDATE experiences SET facts_json=? WHERE id=?",
                (json.dumps(facts, ensure_ascii=False), item_id),
            )
            if material_ids is not None:
                for material_id in old_materials - selected:
                    c.execute(
                        "UPDATE raw_materials SET experience_id=NULL WHERE id=?", (material_id,)
                    )
                for material_id in selected - old_materials:
                    c.execute(
                        "UPDATE raw_materials SET experience_id=? WHERE id=?",
                        (item_id, material_id),
                    )
            return self._experience(c, row_or_404(c, "experiences", item_id))

    def archive_experience(self, item_id, archived: bool):
        with self.db.transaction(write=True) as c:
            old = row_or_404(c, "experiences", item_id)
            if bool(old["archived_at"]) != archived:
                stamp = now()
                c.execute(
                    "UPDATE experiences SET archived_at=?,updated_at=? WHERE id=?",
                    (stamp if archived else None, stamp, item_id),
                )
            return self._experience(c, row_or_404(c, "experiences", item_id))

    def delete_experience(self, item_id):
        with self.db.transaction(write=True) as c:
            old = c.execute("SELECT * FROM experiences WHERE id=?", (item_id,)).fetchone()
            if old is None:
                return  # Repeated and concurrent deletion are successful no-ops.
            if not old["archived_at"]:
                raise UserError("请先归档这段经历，再永久删除。", 409)
            c.execute("DELETE FROM raw_materials WHERE experience_id=?", (item_id,))
            c.execute("DELETE FROM experiences WHERE id=?", (item_id,))

    def workspaces(self, *, archived=False):
        with self.db.transaction() as c:
            return [
                dict(r)
                for r in c.execute(
                    """
                SELECT w.*, t.archived_at, t.stage_name, t.stage_color,
                t.updated_at AS tracking_updated_at,
                (SELECT count(*) FROM workspace_experience_refs r
                WHERE r.workspace_id=w.id) AS reference_count,
                (SELECT count(*) FROM workspace_experience_refs r
                JOIN experiences e ON e.id=r.experience_id
                WHERE r.workspace_id=w.id AND e.version>r.referenced_version
                AND w.status='draft') AS stale_count
                FROM job_workspaces w JOIN workspace_tracking t ON t.workspace_id=w.id
                WHERE (t.archived_at IS NOT NULL) = ?
                ORDER BY max(w.updated_at,t.updated_at) DESC, w.id DESC
            """,
                    (archived,),
                )
            ]

    def stage_options(self):
        with self.db.transaction() as c:
            stages = dict(DEFAULT_STAGES)
            for row in c.execute(
                "SELECT stage_name,stage_color FROM workspace_tracking ORDER BY updated_at"
            ):
                stages[row["stage_name"]] = row["stage_color"]
            return [{"name": name, "color": color} for name, color in stages.items()]

    @staticmethod
    def _tracking(c, item_id):
        return dict(
            c.execute(
                """SELECT archived_at,stage_name,stage_color,updated_at AS tracking_updated_at
            FROM workspace_tracking WHERE workspace_id=?""",
                (item_id,),
            ).fetchone()
        )

    def archive_workspace(self, item_id, archived, expected_tracking_updated_at):
        with self.db.transaction(write=True) as c:
            row_or_404(c, "job_workspaces", item_id)
            tracking = self._tracking(c, item_id)
            if bool(tracking["archived_at"]) == archived:
                return tracking
            self._check_tracking(tracking, expected_tracking_updated_at)
            stamp = now()
            c.execute(
                "UPDATE workspace_tracking SET archived_at=?,updated_at=? WHERE workspace_id=?",
                (stamp if archived else None, stamp, item_id),
            )
            return self._tracking(c, item_id)

    @staticmethod
    def _check_tracking(tracking, expected_updated_at):
        if tracking["tracking_updated_at"] != expected_updated_at:
            raise UserError("岗位进度或归档状态已在其他页面更新，请刷新后重试。", 409)

    def update_stage(self, item_id, stage_name, stage_color, expected_tracking_updated_at):
        stage_name = stage_name.strip()
        if not 1 <= len(stage_name) <= 30 or any(ord(char) < 32 for char in stage_name):
            raise UserError("请填写 1～30 字的进度标签。")
        if stage_color not in STAGE_COLORS:
            raise UserError("请选择提供的标签颜色。")
        with self.db.transaction(write=True) as c:
            workspace = row_or_404(c, "job_workspaces", item_id)
            tracking = self._tracking(c, item_id)
            if tracking["archived_at"]:
                raise UserError("岗位已归档，请先恢复后再修改进度。", 409)
            if workspace["status"] != "submitted":
                raise UserError("请先标记已投递，再管理后续进度。", 409)
            self._check_tracking(tracking, expected_tracking_updated_at)
            if (tracking["stage_name"], tracking["stage_color"]) != (stage_name, stage_color):
                c.execute(
                    """UPDATE workspace_tracking SET stage_name=?,stage_color=?,updated_at=?
                    WHERE workspace_id=?""",
                    (stage_name, stage_color, now(), item_id),
                )
            return self._tracking(c, item_id)

    def delete_workspace(self, item_id):
        with self.db.transaction(write=True, deleting_workspace_id=item_id) as c:
            if not c.execute("SELECT 1 FROM job_workspaces WHERE id=?", (item_id,)).fetchone():
                return
            if not self._tracking(c, item_id)["archived_at"]:
                raise UserError("请先归档该岗位，再永久删除。", 409)
            c.execute("DELETE FROM submitted_snapshots WHERE workspace_id=?", (item_id,))
            c.execute("DELETE FROM workspace_experience_refs WHERE workspace_id=?", (item_id,))
            c.execute("DELETE FROM job_workspaces WHERE id=?", (item_id,))

    def create_workspace(self, company, position, jd_text=""):
        required(company, "公司名称")
        required(position, "岗位名称")
        with self.db.transaction(write=True) as c:
            stamp = now()
            item_id = self.db.next_id(c, "job_workspaces")
            c.execute(
                """INSERT INTO job_workspaces
                (id,company,position,jd_text,created_at,updated_at) VALUES (?,?,?,?,?,?)""",
                (item_id, company.strip(), position.strip(), jd_text, stamp, stamp),
            )
            c.execute(
                "INSERT INTO workspace_tracking (workspace_id,updated_at) VALUES (?,?)",
                (item_id, stamp),
            )
            return {**row_or_404(c, "job_workspaces", item_id), **self._tracking(c, item_id)}

    def _detail(self, c, item_id):
        workspace = row_or_404(c, "job_workspaces", item_id)
        workspace.update(self._tracking(c, item_id))
        workspace["agent_state"] = json.loads(workspace.pop("agent_state_json"))
        if not isinstance(workspace["agent_state"], dict):
            workspace["agent_state"] = {}
        refs = []
        for row in c.execute(
            """SELECT r.*, e.version AS current_version,
            e.archived_at FROM workspace_experience_refs r LEFT JOIN experiences e
            ON e.id=r.experience_id WHERE r.workspace_id=? ORDER BY r.id""",
            (item_id,),
        ):
            ref = dict(row)
            ref["experience"] = experience_with_facts(
                json.loads(ref.pop("referenced_experience_json"))
            )
            ref["stale"] = (
                workspace["status"] == "draft"
                and ref["current_version"] is not None
                and ref["current_version"] > ref["referenced_version"]
            )
            ref["source_deleted"] = ref["current_version"] is None
            refs.append(ref)
        workspace["refs"] = refs
        snapshot = c.execute(
            "SELECT * FROM submitted_snapshots WHERE workspace_id=?", (item_id,)
        ).fetchone()
        workspace["snapshot"] = dict(snapshot) if snapshot else None
        if snapshot:
            workspace["snapshot"]["context"] = json.loads(snapshot["frozen_context_json"])
            workspace["layout_density"] = normalize_density(
                workspace["snapshot"]["context"].get("layout_density", "standard")
            )
            workspace["agent_state"] = deepcopy(
                workspace["snapshot"]["context"].get("agent_state", {})
            )
            for ref in workspace["snapshot"]["context"]["experience_refs"]:
                ref["experience"] = experience_with_facts(ref["experience"])
        workspace["photo_available"] = bool(self._photo(c, workspace))
        if snapshot:
            context = workspace["snapshot"]["context"]
            context["has_frozen_photo"] = bool(context.get("frozen_photo"))
            context.pop("frozen_photo", None)
            workspace["photo_version"] = snapshot["submitted_at"]
        else:
            workspace["photo_version"] = c.execute(
                "SELECT photo_updated_at FROM user_settings WHERE id=1"
            ).fetchone()[0]
        return workspace

    def workspace(self, item_id):
        with self.db.transaction() as c:
            return self._detail(c, item_id)

    def workspace_agent_context(self, item_id, experience_ids):
        """Read one workspace and only selected source versions in one transaction.

        Existing references retain their version until explicitly synced. Newly
        checked experiences use the public version; no other workspace is queried.
        """
        with self.db.transaction() as c:
            workspace = self._detail(c, item_id)
            if workspace["archived_at"]:
                raise UserError("岗位已归档，请先恢复后再编辑。", 409)
            if workspace["status"] != "draft":
                raise UserError("已投递的岗位已冻结，无法重新生成简历。", 400)
            refs = {ref["experience_id"]: ref["experience"] for ref in workspace["refs"]}
            selected = []
            for experience_id in dict.fromkeys(experience_ids):
                if experience_id in refs:
                    selected.append(refs[experience_id])
                else:
                    row = row_or_404(c, "experiences", experience_id)
                    if row["archived_at"]:
                        raise UserError("归档经历不能新增引用，请先恢复该经历。", 409)
                    selected.append(self._experience(c, row))
            return workspace, selected

    def scoped_materials_and_audit(self, experience_ids: list[int], workspace_id: int):
        """Return only raw materials belonging to selected experiences plus scope audit metrics."""
        unique_ids = list(dict.fromkeys(int(eid) for eid in experience_ids))
        with self.db.transaction() as c:
            active_total = c.execute(
                "SELECT count(*) FROM experiences WHERE archived_at IS NULL"
            ).fetchone()[0]
            if not unique_ids:
                return [], {
                    "workspace_id": workspace_id,
                    "selected_experience_count": 0,
                    "excluded_experience_count": active_total,
                    "available_material_count": 0,
                    "total_raw_material_chars": 0,
                    "credentials_isolated": True,
                }
            placeholders = ",".join("?" for _ in unique_ids)
            selected_active = c.execute(
                f"SELECT count(*) FROM experiences WHERE archived_at IS NULL AND id IN ({placeholders})",
                unique_ids,
            ).fetchone()[0]
            rows = c.execute(
                f"""SELECT m.id, m.experience_id, e.title AS experience_title,
                m.filename, m.file_type, m.content_text, m.char_count
                FROM raw_materials m
                JOIN experiences e ON e.id = m.experience_id
                WHERE m.experience_id IN ({placeholders})
                ORDER BY m.experience_id, m.id""",
                unique_ids,
            ).fetchall()
            materials = [dict(r) for r in rows]
            return materials, {
                "workspace_id": workspace_id,
                "selected_experience_count": len(unique_ids),
                "excluded_experience_count": max(0, active_total - selected_active),
                "available_material_count": len(materials),
                "total_raw_material_chars": sum(m["char_count"] for m in materials),
                "credentials_isolated": True,
            }

    def save_workspace_agent_state(
        self, item_id: int, agent_state: dict, *, expected_updated_at=None
    ):
        """Merge internal state without advancing the draft's optimistic lock."""
        with self.db.transaction(write=True) as c:
            workspace = self._detail(c, item_id)
            check_editable(workspace, expected_updated_at or workspace["updated_at"])
            merged = workspace["agent_state"]
            patch = deepcopy(agent_state)
            if "section_rewrites" in patch:
                patch["section_rewrites"] = {
                    **merged.get("section_rewrites", {}),
                    **patch["section_rewrites"],
                }
            append_trace = patch.pop("append_trace", None)
            if append_trace is not None:
                existing_traces = merged.get("agent_traces")
                traces = list(existing_traces) if isinstance(existing_traces, list) else []
                traces.insert(0, append_trace)
                patch["agent_traces"] = traces[:5]
            merged.update(patch)
            c.execute(
                "UPDATE job_workspaces SET agent_state_json=? WHERE id=?",
                (json.dumps(merged, ensure_ascii=False), item_id),
            )
            return merged

    def save_workspace(self, item_id, data):
        required(data["company"], "公司名称")
        required(data["position"], "岗位名称")
        if "layout_density" in data and data["layout_density"] not in LAYOUT_PRESETS:
            raise UserError("请选择宽松、标准或紧凑排版密度。", 422)
        with self.db.transaction(write=True) as c:
            old = row_or_404(c, "job_workspaces", item_id)
            old.update(self._tracking(c, item_id))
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
                        json.dumps(
                            experience_copy(self._experience(c, experience)), ensure_ascii=False
                        ),
                    ),
                )
            for exp_id in existing - selected:
                c.execute(
                    "DELETE FROM workspace_experience_refs WHERE workspace_id=? AND experience_id=?",
                    (item_id, exp_id),
                )
            c.execute(
                """UPDATE job_workspaces SET company=?,position=?,jd_text=?,
                resume_markdown=?,show_photo=?,layout_density=?,updated_at=? WHERE id=?""",
                (
                    data["company"].strip(),
                    data["position"].strip(),
                    data["jd_text"],
                    data["resume_markdown"].replace("\r\n", "\n"),
                    data.get("show_photo", old["show_photo"]),
                    data.get("layout_density", old["layout_density"]),
                    now(),
                    item_id,
                ),
            )
            return self._detail(c, item_id)

    def sync_reference(self, item_id, experience_id, expected_updated_at):
        with self.db.transaction(write=True) as c:
            workspace = row_or_404(c, "job_workspaces", item_id)
            workspace.update(self._tracking(c, item_id))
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
                    json.dumps(
                        experience_copy(self._experience(c, experience)), ensure_ascii=False
                    ),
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
            context["agent_state"] = deepcopy(workspace["agent_state"])
            context["show_photo"] = bool(workspace["show_photo"])
            context["layout_density"] = workspace["layout_density"]
            photo = self._photo(c, workspace)
            if photo:
                context["frozen_photo"] = {
                    "mime": photo[1],
                    "data_base64": base64.b64encode(photo[0]).decode("ascii"),
                }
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

    def draft_export_photo(self, item_id, show_photo):
        with self.db.transaction() as c:
            workspace = row_or_404(c, "job_workspaces", item_id)
            check_editable(workspace, workspace["updated_at"])
            photo = self._photo(c) if show_photo else None
            return photo[0] if photo else None

    def export_source(self, item_id, *, with_photo=False):
        # Keep the text-only contract for existing callers. Exporters can request
        # the text and photo from one consistent SQLite read transaction.
        with self.db.transaction() as c:
            workspace = self._detail(c, item_id)
            text = (
                workspace["snapshot"]["frozen_markdown"]
                if workspace["snapshot"]
                else workspace["resume_markdown"]
            )
            if not with_photo:
                return text
            photo = self._photo(c, workspace)
            return {
                "text": text,
                "photo_bytes": photo[0] if photo else None,
                "photo_mime": photo[1] if photo else "",
                "layout_density": workspace["layout_density"],
            }
