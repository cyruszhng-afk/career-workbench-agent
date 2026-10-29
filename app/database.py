"""SQLite schema and explicit transactions. No database is created on import."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS experiences (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL CHECK (length(trim(title)) > 0),
    category TEXT NOT NULL CHECK (category IN ('实习','项目','科研','比赛')),
    content_markdown TEXT NOT NULL CHECK (length(trim(content_markdown)) > 0),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    updated_at TEXT NOT NULL,
    archived_at TEXT
);
CREATE TABLE IF NOT EXISTS job_workspaces (
    id INTEGER PRIMARY KEY,
    company TEXT NOT NULL CHECK (length(trim(company)) > 0),
    position TEXT NOT NULL CHECK (length(trim(position)) > 0),
    jd_text TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','submitted')),
    resume_markdown TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS workspace_experience_refs (
    id INTEGER PRIMARY KEY,
    workspace_id INTEGER NOT NULL REFERENCES job_workspaces(id) ON DELETE CASCADE,
    experience_id INTEGER NOT NULL REFERENCES experiences(id) ON DELETE RESTRICT,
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
BEGIN SELECT RAISE(ABORT, 'Snapshot is immutable'); END;
CREATE TRIGGER IF NOT EXISTS submitted_no_update BEFORE UPDATE ON job_workspaces
WHEN OLD.status = 'submitted'
BEGIN SELECT RAISE(ABORT, 'Submitted workspace is read-only'); END;
CREATE TRIGGER IF NOT EXISTS submitted_no_delete BEFORE DELETE ON job_workspaces
WHEN OLD.status = 'submitted'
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
BEGIN SELECT RAISE(ABORT, 'Submitted references are read-only'); END;
PRAGMA user_version = 1;
"""


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    @contextmanager
    def transaction(self, *, write: bool = False):
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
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
        with self.transaction(write=True) as connection:
            connection.executescript(SCHEMA)
