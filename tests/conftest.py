from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.database import Database
from app.errors import UserError
from app.main import create_app
from app.services import Store


class MemorySecretStore:
    """Shared per test to simulate OS persistence without touching real credentials."""

    def __init__(self):
        self.values = {}

    def store(self, key):
        reference = uuid4().hex
        self.values[reference] = key
        return reference

    def read(self, reference):
        if reference not in self.values:
            raise UserError("系统安全存储中未找到该密钥，请重新填写。")
        return self.values[reference]

    def discard(self, reference):
        self.values.pop(reference, None)


@pytest.fixture(autouse=True)
def secret_store(monkeypatch):
    vault = MemorySecretStore()
    monkeypatch.setattr("app.database.SystemSecretStore", lambda: vault)
    return vault


@pytest.fixture
def store(tmp_path):
    database = Database(tmp_path / "test.sqlite3")
    database.initialize()
    return Store(database)


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "http.sqlite3")) as session:
        yield session


def experience(store, text="## 行动\n使用 Python 完成数据清洗。", title="数据分析项目"):
    return store.save_experience({"title": title, "category": "项目", "content_markdown": text})


def save_draft(
    store, workspace, exp_ids=(), text="# 林同学\n\n## 项目经历\n使用 Python 完成数据清洗。"
):
    return store.save_workspace(
        workspace["id"],
        {
            "company": workspace["company"],
            "position": workspace["position"],
            "jd_text": workspace["jd_text"],
            "resume_markdown": text,
            "experience_ids": list(exp_ids),
            "expected_updated_at": workspace["updated_at"],
        },
    )
