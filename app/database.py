"""SQLite schema and explicit transactions. No database is created on import."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from app.configuration import DEFAULT_WRITING_RULES
from app.credentials import SystemSecretStore, mask_api_key
from app.errors import UserError

SETTINGS_SCHEMA = """
CREATE TABLE IF NOT EXISTS user_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    llm_provider TEXT NOT NULL DEFAULT 'deepseek',
    llm_base_url TEXT NOT NULL DEFAULT 'https://api.deepseek.com/v1',
    llm_key_ref TEXT NOT NULL DEFAULT '',
    llm_key_masked TEXT NOT NULL DEFAULT '',
    llm_model TEXT NOT NULL DEFAULT 'deepseek-chat',
    profile_json TEXT NOT NULL DEFAULT '{}',
    writing_rules TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
"""

SCHEMA = (
    """
CREATE TABLE IF NOT EXISTS experiences (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL CHECK (length(trim(title)) > 0),
    category TEXT NOT NULL CHECK (category IN ('实习','项目','科研','比赛')),
    content_markdown TEXT NOT NULL CHECK (length(trim(content_markdown)) > 0),
    facts_json TEXT NOT NULL DEFAULT '[]',
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    updated_at TEXT NOT NULL,
    archived_at TEXT
);
"""
    + SETTINGS_SCHEMA
    + """
CREATE TABLE IF NOT EXISTS raw_materials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    experience_id INTEGER REFERENCES experiences(id) ON DELETE SET NULL,
    filename TEXT NOT NULL,
    file_type TEXT NOT NULL,
    content_text TEXT NOT NULL,
    char_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS materials_experience_idx ON raw_materials(experience_id);
CREATE TABLE IF NOT EXISTS job_workspaces (
    id INTEGER PRIMARY KEY,
    company TEXT NOT NULL CHECK (length(trim(company)) > 0),
    position TEXT NOT NULL CHECK (length(trim(position)) > 0),
    jd_text TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','submitted')),
    resume_markdown TEXT NOT NULL DEFAULT '',
    agent_state_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS workspace_experience_refs (
    id INTEGER PRIMARY KEY,
    workspace_id INTEGER NOT NULL REFERENCES job_workspaces(id) ON DELETE CASCADE,
    experience_id INTEGER NOT NULL,
    referenced_version INTEGER NOT NULL CHECK (referenced_version >= 1),
    referenced_experience_json TEXT NOT NULL CHECK (
        json_valid(referenced_experience_json)
        AND json_extract(referenced_experience_json, '$.id') IS experience_id
        AND json_extract(referenced_experience_json, '$.version') IS referenced_version
    ),
    UNIQUE (workspace_id, experience_id)
);
CREATE INDEX IF NOT EXISTS refs_experience_idx ON workspace_experience_refs(experience_id);
CREATE TABLE IF NOT EXISTS submitted_snapshots (
    id INTEGER PRIMARY KEY,
    workspace_id INTEGER NOT NULL UNIQUE REFERENCES job_workspaces(id) ON DELETE RESTRICT,
    frozen_markdown TEXT NOT NULL CHECK (length(trim(frozen_markdown)) > 0),
    frozen_context_json TEXT NOT NULL CHECK (json_valid(frozen_context_json)),
    submitted_at TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS snapshots_no_update BEFORE UPDATE ON submitted_snapshots
BEGIN SELECT RAISE(ABORT, 'Snapshot is immutable'); END;
CREATE TRIGGER IF NOT EXISTS snapshots_no_delete BEFORE DELETE ON submitted_snapshots
WHEN NOT (workspace_deletion_id() IS OLD.workspace_id AND EXISTS (
    SELECT 1 FROM workspace_tracking WHERE workspace_id=OLD.workspace_id
    AND archived_at IS NOT NULL
))
BEGIN SELECT RAISE(ABORT, 'Snapshot is immutable'); END;
CREATE TRIGGER IF NOT EXISTS submitted_no_update BEFORE UPDATE ON job_workspaces
WHEN OLD.status = 'submitted'
BEGIN SELECT RAISE(ABORT, 'Submitted workspace is read-only'); END;
CREATE TRIGGER IF NOT EXISTS submitted_no_delete BEFORE DELETE ON job_workspaces
WHEN OLD.status = 'submitted' AND NOT (workspace_deletion_id() IS OLD.id AND EXISTS (
    SELECT 1 FROM workspace_tracking WHERE workspace_id=OLD.id AND archived_at IS NOT NULL
))
BEGIN SELECT RAISE(ABORT, 'Submitted workspace is read-only'); END;
CREATE TRIGGER IF NOT EXISTS submitted_requires_snapshot BEFORE UPDATE OF status ON job_workspaces
WHEN NEW.status = 'submitted' AND NOT EXISTS (
    SELECT 1 FROM submitted_snapshots WHERE workspace_id = NEW.id
)
BEGIN SELECT RAISE(ABORT, 'Submission requires a snapshot'); END;
CREATE TRIGGER IF NOT EXISTS refs_no_insert_submitted BEFORE INSERT ON workspace_experience_refs
WHEN (SELECT status FROM job_workspaces WHERE id = NEW.workspace_id) = 'submitted'
BEGIN SELECT RAISE(ABORT, 'Submitted references are read-only'); END;
CREATE TRIGGER IF NOT EXISTS refs_no_update_submitted BEFORE UPDATE ON workspace_experience_refs
WHEN (SELECT status FROM job_workspaces WHERE id = OLD.workspace_id) = 'submitted'
 OR (SELECT status FROM job_workspaces WHERE id = NEW.workspace_id) = 'submitted'
BEGIN SELECT RAISE(ABORT, 'Submitted references are read-only'); END;
CREATE TRIGGER IF NOT EXISTS refs_no_delete_submitted BEFORE DELETE ON workspace_experience_refs
WHEN (SELECT status FROM job_workspaces WHERE id = OLD.workspace_id) = 'submitted'
AND NOT (workspace_deletion_id() IS OLD.workspace_id AND EXISTS (
    SELECT 1 FROM workspace_tracking WHERE workspace_id=OLD.workspace_id
    AND archived_at IS NOT NULL
))
BEGIN SELECT RAISE(ABORT, 'Submitted references are read-only'); END;
CREATE TRIGGER IF NOT EXISTS refs_require_source BEFORE INSERT ON workspace_experience_refs
WHEN NOT EXISTS (SELECT 1 FROM experiences WHERE id=NEW.experience_id)
BEGIN SELECT RAISE(ABORT, 'Experience source does not exist'); END;
CREATE TRIGGER IF NOT EXISTS refs_require_updated_source
BEFORE UPDATE OF experience_id ON workspace_experience_refs
WHEN NEW.experience_id != OLD.experience_id
AND NOT EXISTS (SELECT 1 FROM experiences WHERE id=NEW.experience_id)
BEGIN SELECT RAISE(ABORT, 'Experience source does not exist'); END;
CREATE TABLE IF NOT EXISTS workspace_tracking (
    workspace_id INTEGER PRIMARY KEY REFERENCES job_workspaces(id) ON DELETE CASCADE,
    archived_at TEXT,
    stage_name TEXT NOT NULL DEFAULT '待回复' CHECK (length(trim(stage_name)) BETWEEN 1 AND 30),
    stage_color TEXT NOT NULL DEFAULT 'slate'
        CHECK (stage_color IN ('slate','blue','teal','violet','amber','green','red','rose')),
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS entity_sequences (
    entity TEXT PRIMARY KEY CHECK (entity IN ('experiences','job_workspaces')),
    last_id INTEGER NOT NULL
);
"""
)


class Database:
    def __init__(self, path: str | Path, *, secret_store=None):
        self.path = Path(path)
        self.secrets = secret_store if secret_store is not None else SystemSecretStore()

    @contextmanager
    def transaction(self, *, write: bool = False, deleting_workspace_id: int | None = None):
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        # Only the explicit whole-record deletion transaction may remove frozen
        # children, and the triggers additionally require an archived parent.
        connection.create_function("workspace_deletion_id", 0, lambda: deleting_workspace_id)
        connection.execute("PRAGMA foreign_keys = ON")
        if write:
            connection.execute("PRAGMA secure_delete = ON")
        try:
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        created_reference = None
        cleanup_needed = False
        try:
            with self.transaction(write=True) as connection:
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                if version > 7:
                    raise UserError("数据库版本较新，请使用匹配的新版工作台。", 409)
                # executescript commits an existing transaction, so begin inside it.
                connection.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
                self._migrate_lifecycle(connection)
                columns = {
                    row["name"] for row in connection.execute("PRAGMA table_info(experiences)")
                }
                if "facts_json" not in columns:
                    connection.execute(
                        "ALTER TABLE experiences ADD COLUMN facts_json TEXT NOT NULL DEFAULT '[]'"
                    )
                workspace_columns = {
                    row["name"] for row in connection.execute("PRAGMA table_info(job_workspaces)")
                }
                if "agent_state_json" not in workspace_columns:
                    connection.execute(
                        "ALTER TABLE job_workspaces ADD COLUMN agent_state_json "
                        "TEXT NOT NULL DEFAULT '{}'"
                    )
                if "show_photo" not in workspace_columns:
                    connection.execute(
                        "ALTER TABLE job_workspaces ADD COLUMN show_photo INTEGER NOT NULL "
                        "DEFAULT 1 CHECK (show_photo IN (0,1))"
                    )
                if "layout_density" not in workspace_columns:
                    connection.execute(
                        "ALTER TABLE job_workspaces ADD COLUMN layout_density TEXT NOT NULL "
                        "DEFAULT 'standard' CHECK (layout_density IN ('relaxed','standard','compact'))"
                    )
                settings_columns = {
                    row["name"] for row in connection.execute("PRAGMA table_info(user_settings)")
                }
                if "llm_api_key" in settings_columns:
                    old = connection.execute("SELECT * FROM user_settings WHERE id=1").fetchone()
                    key = old["llm_api_key"] if old else ""
                    # The credential must be stored and read back before deleting
                    # any legacy plaintext. A vault failure rolls SQLite back.
                    if key:
                        created_reference = self.secrets.store(key)
                    connection.execute(
                        SETTINGS_SCHEMA.replace(
                            "IF NOT EXISTS user_settings", "user_settings_secure"
                        )
                    )
                    connection.execute(
                        """INSERT INTO user_settings_secure
                        (id,llm_provider,llm_base_url,llm_key_ref,llm_key_masked,llm_model,
                         profile_json,writing_rules,updated_at)
                        SELECT id,llm_provider,llm_base_url,?,?,llm_model,
                               profile_json,writing_rules,updated_at FROM user_settings""",
                        (created_reference or "", mask_api_key(key)),
                    )
                    connection.execute("DROP TABLE user_settings")
                    connection.execute("ALTER TABLE user_settings_secure RENAME TO user_settings")
                    cleanup_needed = True
                for name, definition in (
                    ("photo_blob", "BLOB DEFAULT NULL"),
                    ("photo_mime", "TEXT NOT NULL DEFAULT ''"),
                    ("photo_updated_at", "TEXT NOT NULL DEFAULT ''"),
                ):
                    if name not in settings_columns or "llm_api_key" in settings_columns:
                        connection.execute(
                            f"ALTER TABLE user_settings ADD COLUMN {name} {definition}"
                        )
                connection.execute(
                    """INSERT OR IGNORE INTO user_settings (id, writing_rules, updated_at)
                    VALUES (1, ?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))""",
                    (DEFAULT_WRITING_RULES,),
                )
                cleanup_needed = cleanup_needed or version < 4
                if not cleanup_needed:
                    connection.execute("PRAGMA user_version = 7")
        except Exception:
            if created_reference:
                self.secrets.discard(created_reference)
            raise
        if cleanup_needed:
            # Also clears free pages and the current WAL. Historical copies and
            # filesystem backups cannot be erased by a database migration.
            self._compact_migrated_database()
            with self.transaction(write=True) as connection:
                connection.execute("PRAGMA user_version = 7")

    def _migrate_lifecycle(self, connection):
        # A reference's experience_id identifies its saved source, which may be
        # deleted later. Its validated JSON copy is the historical source of truth.
        old_fk = any(
            row["table"] == "experiences"
            for row in connection.execute("PRAGMA foreign_key_list(workspace_experience_refs)")
        )
        if old_fk:
            start = SCHEMA.index("CREATE TABLE IF NOT EXISTS workspace_experience_refs")
            end = SCHEMA.index("CREATE INDEX IF NOT EXISTS refs_experience_idx", start)
            connection.execute(
                SCHEMA[start:end].replace(
                    "IF NOT EXISTS workspace_experience_refs", "workspace_experience_refs_v5"
                )
            )
            connection.execute(
                "INSERT INTO workspace_experience_refs_v5 SELECT * FROM workspace_experience_refs"
            )
            connection.execute("DROP TABLE workspace_experience_refs")
            connection.execute(
                "ALTER TABLE workspace_experience_refs_v5 RENAME TO workspace_experience_refs"
            )
            connection.execute(
                "CREATE INDEX refs_experience_idx ON workspace_experience_refs(experience_id)"
            )
        # Replace the three legacy deletion guards; all update guards remain.
        for name in (
            "snapshots_no_delete",
            "submitted_no_delete",
            "refs_no_delete_submitted",
        ):
            connection.execute(f"DROP TRIGGER IF EXISTS {name}")
        triggers = SCHEMA[
            SCHEMA.index("CREATE TRIGGER") : SCHEMA.index(
                "CREATE TABLE IF NOT EXISTS workspace_tracking"
            )
        ]
        for statement in triggers.split("END;"):
            if statement.strip():
                connection.execute(statement + "END;")
        connection.execute(
            """INSERT OR IGNORE INTO workspace_tracking (workspace_id,updated_at)
            SELECT id,updated_at FROM job_workspaces"""
        )
        for table in ("experiences", "job_workspaces"):
            connection.execute(
                f"INSERT OR IGNORE INTO entity_sequences VALUES (?, (SELECT coalesce(max(id),0) "
                f"FROM {table}))",
                (table,),
            )

    @staticmethod
    def next_id(connection, table):
        # Keep the high-water mark after physical deletion. Retrying an old DELETE
        # must never target a newly created record that reused the same integer ID.
        if table not in {"experiences", "job_workspaces"}:
            raise ValueError("Unsupported sequence")
        return connection.execute(
            f"UPDATE entity_sequences SET last_id=max(last_id, "
            f"(SELECT coalesce(max(id),0) FROM {table}))+1 WHERE entity=? RETURNING last_id",
            (table,),
        ).fetchone()[0]

    def _compact_migrated_database(self):
        connection = sqlite3.connect(self.path, timeout=10)
        try:
            connection.execute("PRAGMA secure_delete = ON")
            for vacuum in (True, False):
                busy, *_ = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                if busy:
                    raise sqlite3.OperationalError("checkpoint busy")
                if vacuum:
                    connection.execute("VACUUM")
        except sqlite3.Error:
            # The new reference has already committed. Do not delete its vault
            # entry; user_version remains <4 so the cleanup is retried on startup.
            raise UserError(
                "密钥已迁移，数据库旧页清理尚未完成。请关闭其他数据库连接后重新启动。", 503
            ) from None
        finally:
            connection.close()
