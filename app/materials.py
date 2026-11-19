"""Extract bounded plain text; never store or execute uploaded source files."""

import base64
import binascii
import importlib
import re
import zipfile
from io import BytesIO
from pathlib import PurePosixPath
from xml.etree import ElementTree

from app.services import UserError

MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_FILE_MB = MAX_FILE_BYTES // (1024 * 1024)
MAX_TEXT_CHARS = 200000
TEXT_TYPES = {
    ".md",
    ".txt",
    ".py",
    ".js",
    ".ts",
    ".sql",
    ".json",
    ".csv",
    ".tex",
    ".yaml",
    ".yml",
    ".html",
}


def extract_docx(data):
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > 10 * 1024 * 1024:
                raise UserError("Word 正文解压后过大，请拆分后上传。")
            xml = archive.read(info)
        if b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper():
            raise UserError("Word 文档含不支持的 XML 声明，请另存后上传。")
        root = ElementTree.fromstring(xml)
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        return clean_extracted_text(
            "\n".join(
                "".join(t.text or "" for t in p.findall(".//w:t", ns))
                for p in root.findall(".//w:p", ns)
            )
        )
    except (
        zipfile.BadZipFile,
        KeyError,
        ElementTree.ParseError,
        RuntimeError,
        OSError,
        ValueError,
    ):
        raise UserError("无法解析 Word 文档，请确认文件为有效的 .docx。") from None


def extract_pdf(data):
    try:
        pdf = importlib.import_module("pypdf")
    except ImportError:
        try:
            fitz = importlib.import_module("fitz")
        except ImportError:
            raise UserError(
                "当前环境未安装 pypdf，建议直接上传 .md / .docx / .tex / 代码文件，或直接粘贴文本片段。"
            ) from None
        try:
            with fitz.open(stream=data, filetype="pdf") as doc:
                parts = []
                for page in doc:
                    parts.append(page.get_text())
                    if sum(map(len, parts)) > MAX_TEXT_CHARS:
                        raise UserError("PDF 提取文本过长，请拆分后上传。")
                text = clean_extracted_text("\n".join(parts))
                if not text:
                    raise UserError(
                        "该 PDF 未检测到可提取的文字层（可能是纯图片扫描件），请上传文字版 PDF 或直接粘贴文本。"
                    )
                return text
        except UserError:
            raise
        except Exception:
            raise UserError("无法解析 PDF，请确认文件有效且未加密。") from None
    try:
        reader = pdf.PdfReader(BytesIO(data))
        if reader.is_encrypted:
            raise UserError("PDF 已加密，请先解密或粘贴文本。")
        parts = []
        for page in reader.pages:
            parts.append(page.extract_text() or "")
            if sum(map(len, parts)) > MAX_TEXT_CHARS:
                raise UserError("PDF 提取文本过长，请拆分后上传。")
        text = clean_extracted_text("\n".join(parts))
        if not text:
            raise UserError(
                "该 PDF 未检测到可提取的文字层（可能是纯图片扫描件），请上传文字版 PDF 或直接粘贴文本。"
            )
        return text
    except UserError:
        raise
    except Exception:
        raise UserError("无法解析 PDF，请确认文件有效且未加密。") from None


def clean_extracted_text(text):
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
    text = re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", text)
    return text.strip()


def parse_material(filename, *, content_base64=None, content_text=None):
    filename = PurePosixPath(filename.replace("\\", "/")).name.strip()
    if not filename or len(filename) > 255 or any(ord(c) < 32 for c in filename):
        raise UserError("请提供有效的材料名称（最多 255 字符）。")
    if (content_base64 is None) == (content_text is None):
        raise UserError("请选择上传文件或粘贴文本中的一种方式。")
    suffix = PurePosixPath(filename).suffix.lower()
    if content_text is not None:
        text, file_type = content_text, "text"
    else:
        if suffix not in TEXT_TYPES | {".docx", ".pdf"}:
            raise UserError("暂不支持这种文件格式，请上传文本、代码、.docx 或可提取文字的 PDF。")
        if len(content_base64) > ((MAX_FILE_BYTES + 2) // 3) * 4:
            raise UserError(f"单个材料文件不能超过 {MAX_FILE_MB} MB。", 413)
        try:
            data = base64.b64decode(content_base64, validate=True)
        except (ValueError, binascii.Error):
            raise UserError("文件编码无效，请重新选择文件。") from None
        if len(data) > MAX_FILE_BYTES:
            raise UserError(f"单个材料文件不能超过 {MAX_FILE_MB} MB。", 413)
        file_type = suffix.lstrip(".")
        if suffix == ".docx":
            text = extract_docx(data)
        elif suffix == ".pdf":
            text = extract_pdf(data)
        else:
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                try:
                    text = data.decode("gb18030")
                except UnicodeDecodeError:
                    raise UserError("文本编码无法识别，请另存为 UTF-8 后上传。") from None
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if "\x00" in text:
        raise UserError("材料含二进制内容，请上传纯文本文件。")
    if not text.strip():
        raise UserError("没有提取到文字；扫描版 PDF 请先转为文字或直接粘贴内容。")
    if len(text) > MAX_TEXT_CHARS:
        raise UserError("单份材料最多 200,000 字符，请拆分后上传。", 413)
    return filename, file_type, text
