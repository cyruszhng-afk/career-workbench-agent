import base64
from io import BytesIO

from PIL import Image
from pypdf import PdfReader

from app.pdf_export import resume_pdf


def image_bytes(color, fmt="PNG"):
    buffer = BytesIO()
    Image.new("RGB", (90, 120), color).save(buffer, format=fmt)
    return buffer.getvalue()


def upload(client, image, mime="image/png", name="portrait.png"):
    return client.post(
        "/api/settings/photo",
        json={
            "filename": name,
            "mime_type": mime,
            "data_base64": base64.b64encode(image).decode("ascii"),
        },
    )


def save(client, workspace, *, show_photo=True):
    result = client.put(
        f"/api/workspaces/{workspace['id']}",
        json={
            "company": workspace["company"],
            "position": workspace["position"],
            "jd_text": workspace["jd_text"],
            "resume_markdown": "# 林同学\n电话：123 | 邮箱：a@example.com\n\n## 教育背景\n示例大学",
            "experience_ids": [],
            "show_photo": show_photo,
            "expected_updated_at": workspace["updated_at"],
        },
    )
    assert result.status_code == 200
    return result.json()


def test_photo_upload_validation_and_same_origin_response(client):
    valid = image_bytes("red")
    response = upload(client, valid)
    assert response.status_code == 200
    assert response.json()["has_photo"] is True
    fetched = client.get("/api/settings/photo")
    assert fetched.status_code == 200
    assert fetched.headers["content-type"] == "image/png"
    assert fetched.content == valid
    assert "no-store" in fetched.headers["cache-control"]

    oversized = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"x" * (3 * 1024 * 1024)).decode("ascii")
    response = client.post(
        "/api/settings/photo",
        json={
            "filename": "large.png",
            "mime_type": "image/png",
            "data_base64": oversized,
        },
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "证件照大小不能超过 3MB，请压缩后上传。"
    assert upload(client, valid, "image/gif").status_code == 400
    assert upload(client, b"\x89PNG\r\n\x1a\nnot a png").status_code == 400
    assert upload(client, image_bytes("blue", "JPEG"), "image/png").status_code == 400
    assert client.get("/api/settings/photo").content == valid


def test_show_photo_and_frozen_snapshot_survive_global_replace_and_remove(client):
    first, second = image_bytes("red"), image_bytes("blue")
    assert upload(client, first).status_code == 200
    workspace = client.post("/api/workspaces", json={"company": "公司", "position": "岗位"}).json()
    workspace = save(client, workspace)
    assert workspace["show_photo"] == 1
    assert client.get(f"/api/workspaces/{workspace['id']}/photo").content == first
    assert "data_base64" not in client.get(f"/api/workspaces/{workspace['id']}").text
    frozen = client.post(
        f"/api/workspaces/{workspace['id']}/submit",
        json={"expected_updated_at": workspace["updated_at"]},
    ).json()
    assert frozen["snapshot"]["context"]["has_frozen_photo"] is True
    assert client.get(f"/api/workspaces/{workspace['id']}/photo").content == first

    replaced = upload(client, second)
    assert replaced.status_code == 200
    assert client.get("/api/settings/photo").content == second
    assert client.get(f"/api/workspaces/{workspace['id']}/photo").content == first
    pdf = client.get(f"/api/workspaces/{workspace['id']}/pdf")
    page = PdfReader(BytesIO(pdf.content)).pages[0]
    assert len(page.images) == 1
    assert "林同学" in page.extract_text()
    assert client.request("DELETE", "/api/settings/photo", json={}).status_code == 204
    assert client.get("/api/settings/photo").status_code == 404
    assert client.get(f"/api/workspaces/{workspace['id']}/photo").content == first

    hidden = client.post("/api/workspaces", json={"company": "公司乙", "position": "无照片"}).json()
    hidden = save(client, hidden, show_photo=False)
    assert hidden["show_photo"] == 0
    assert client.get(f"/api/workspaces/{hidden['id']}/photo").status_code == 404
    frozen_without_photo = client.post(
        f"/api/workspaces/{hidden['id']}/submit",
        json={"expected_updated_at": hidden["updated_at"]},
    )
    assert frozen_without_photo.status_code == 200
    assert frozen_without_photo.json()["snapshot"]["context"]["show_photo"] is False
    assert client.get(f"/api/workspaces/{hidden['id']}/photo").status_code == 404


def test_pdf_photo_header_keeps_name_and_contact_on_left():
    output = resume_pdf(
        "# 林同学\n电话：123 | 邮箱：a@example.com\n\n## 教育背景\n示例大学", image_bytes("green")
    )
    reader = PdfReader(BytesIO(output))
    assert len(reader.pages) == 1
    page = reader.pages[0]
    assert len(page.images) == 1
    text = page.extract_text()
    assert text.index("林同学") < text.index("示例大学")
    assert "电话：123" in text


def test_workspace_template_has_visual_modes_and_no_inline_code(client):
    workspace = client.post("/api/workspaces", json={"company": "公司", "position": "岗位"}).json()
    save(client, workspace)
    page = client.get(f"/workspaces/{workspace['id']}")
    assert page.status_code == 200
    for expected in (
        "visual-editor-pane",
        'data-editor-mode="visual"',
        "Markdown 源码",
        "toggle-bold-btn",
        "bold-colon-prefix-btn",
        "highlight-pills-bar",
        "show-photo-toggle",
    ):
        assert expected in page.text
    assert "<script>" not in page.text
    assert 'style="' not in page.text
