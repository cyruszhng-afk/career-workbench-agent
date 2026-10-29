from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from app.main import create_app
from app.pdf_export import TooLong, resume_pdf
from app.services import UserError
from tests.conftest import save_draft


def test_pages_and_validation(client):
    for path in ("/", "/experiences", "/workspaces"):
        response = client.get(path)
        assert response.status_code == 200
        assert "Career" in response.text
    assert client.post("/api/experiences", json={}).status_code == 422
    assert (
        client.post("/api/workspaces", json={"company": " ", "position": "岗"}).status_code == 400
    )
    assert client.get("/api/workspaces/9999").status_code == 404
    assert client.get("/workspaces/9999").status_code == 404


def test_full_http_flow_and_readonly_endpoints(client):
    exp = client.post(
        "/api/experiences",
        json={
            "title": "示例项目",
            "category": "项目",
            "content_markdown": "Python 行动",
        },
    ).json()
    w = client.post(
        "/api/workspaces", json={"company": "公司", "position": "岗位", "jd_text": "JD"}
    ).json()
    update = {
        "company": "公司",
        "position": "岗位",
        "jd_text": "JD",
        "resume_markdown": "# 林同学\n\n## 项目经历\n- 使用 Python 实现数据清洗。",
        "experience_ids": [exp["id"]],
        "expected_updated_at": w["updated_at"],
    }
    result = client.put(f"/api/workspaces/{w['id']}", json=update)
    assert result.status_code == 200
    w = result.json()
    assert client.get(f"/workspaces/{w['id']}").status_code == 200
    draft_pdf = client.get(f"/api/workspaces/{w['id']}/pdf")
    assert draft_pdf.status_code == 200
    freeze = client.post(
        f"/api/workspaces/{w['id']}/submit", json={"expected_updated_at": w["updated_at"]}
    )
    assert freeze.status_code == 200
    assert client.put(f"/api/workspaces/{w['id']}", json=update).status_code == 409
    frozen_pdf = client.get(f"/api/workspaces/{w['id']}/pdf")
    assert frozen_pdf.headers["content-type"] == "application/pdf"
    assert "林同学" in PdfReader(BytesIO(frozen_pdf.content)).pages[0].extract_text()
    assert "已冻结" in client.get(f"/workspaces/{w['id']}").text


def test_preview_escapes_html_and_rejects_active_links(client):
    response = client.post(
        "/api/preview",
        json={
            "text": "<script>alert(1)</script>\n\n[x](javascript:alert(1))\n\n![x](https://example.com/track.png)"
        },
    )
    assert response.status_code == 200
    assert "<script>" not in response.text
    assert "&lt;script&gt;" in response.text
    assert "<img" not in response.text
    assert 'href="javascript:' not in response.text


def test_cross_origin_or_form_mutation_rejected(client):
    assert client.post("/api/workspaces", data={"company": "X", "position": "Y"}).status_code == 415
    response = client.post(
        "/api/workspaces",
        json={"company": "X", "position": "Y"},
        headers={"Origin": "https://other.example"},
    )
    assert response.status_code == 403
    assert (
        client.post(
            "/api/workspaces",
            json={"company": "X", "position": "Y"},
            headers={"Origin": "http://testserver"},
        ).status_code
        == 201
    )


def test_page_data_cannot_inject_html(client):
    title = "<img src=x onerror=alert(1)>"
    client.post(
        "/api/experiences",
        json={
            "title": title,
            "category": "科研",
            "content_markdown": "</div><script>alert(1)</script>",
        },
    )
    response = client.get("/experiences")
    assert "<img src=x" not in response.text
    assert "<script>alert" not in response.text
    assert "&lt;img" in response.text


def test_http_server_restart_keeps_saved_draft(tmp_path):
    path = tmp_path / "restart.sqlite3"
    with TestClient(create_app(path)) as client:
        w = client.post("/api/workspaces", json={"company": "公司", "position": "岗位"}).json()
        saved = save_draft(client.app.state.store, w, text="# 重启后仍在")
    with TestClient(create_app(path)) as client:
        assert client.get(f"/api/workspaces/{w['id']}").json() == saved


def test_pdf_chinese_basic_formatting_and_one_page():
    document = resume_pdf(
        "# 林同学\n邮箱：demo@example.com\n\n## 教育背景\n示例大学 · 计算机硕士\n\n## 项目经历\n### 校园数据项目\n- 使用 **Python** 清洗数据。\n- 实现接口与自动化测试。\n\n## 技能\nPython、SQLite、Git"
    )
    pdf = PdfReader(BytesIO(document))
    assert len(pdf.pages) == 1
    text = pdf.pages[0].extract_text()
    assert all(value in text for value in ("林同学", "计算机硕士", "Python", "SQLite"))
    assert pdf.pages[0].mediabox.width == pytest.approx(595.276, abs=0.01)
    fonts = [font.get_object() for font in pdf.pages[0]["/Resources"]["/Font"].values()]
    assert any("/FontFile2" in font.get("/FontDescriptor", {}) for font in fonts)


def test_pdf_overflow_is_explicit_and_never_truncated():
    with pytest.raises(TooLong, match="超出一页"):
        resume_pdf("# 简历\n\n" + "- 一条明确的项目行动和结果。\n" * 100)


def test_pdf_escapes_markup_in_content():
    document = resume_pdf(
        "# 示例\n\n1. 第一项\n2. <b>普通文本</b> & SQL < 5\n\n```\n<script>字面内容</script>\n```"
    )
    text = PdfReader(BytesIO(document)).pages[0].extract_text()
    assert "普通文本" in text and "<script>" in text


def test_pdf_unsupported_characters_have_actionable_error():
    with pytest.raises(UserError, match="暂不支持"):
        resume_pdf("# 示例\n\U0001f916")


def test_pdf_overflow_returns_readable_http_error(client):
    w = client.post("/api/workspaces", json={"company": "公司", "position": "岗位"}).json()
    save_draft(client.app.state.store, w, text="项目行动\n\n" * 100)
    result = client.get(f"/api/workspaces/{w['id']}/pdf")
    assert result.status_code == 422
    assert "超出一页" in result.json()["detail"]
