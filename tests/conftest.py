import pytest
from fastapi.testclient import TestClient

from app.database import Database
from app.main import create_app
from app.services import Store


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
