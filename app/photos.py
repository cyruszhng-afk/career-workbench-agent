"""Validate local ID photos before they reach the database or PDF renderer."""

import base64
import binascii
import warnings
from io import BytesIO

from PIL import Image

from app.errors import UserError

MAX_PHOTO_BYTES = 3 * 1024 * 1024
PHOTO_FORMATS = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}


def decode_photo(data_base64: str, mime_type: str) -> bytes:
    try:
        blob = base64.b64decode(data_base64, validate=True)
    except (ValueError, binascii.Error):
        raise UserError("图片编码无效，请重新选择照片上传。") from None
    if len(blob) > MAX_PHOTO_BYTES:
        raise UserError("证件照大小不能超过 3MB，请压缩后上传。", status=400)
    if mime_type not in PHOTO_FORMATS:
        raise UserError("仅支持 JPG、PNG、WebP 格式的证件照。")
    valid_header = (
        (mime_type == "image/jpeg" and blob.startswith(b"\xff\xd8\xff"))
        or (mime_type == "image/png" and blob.startswith(b"\x89PNG\r\n\x1a\n"))
        or (mime_type == "image/webp" and blob[:4] == b"RIFF" and blob[8:12] == b"WEBP")
    )
    try:
        if not valid_header:
            raise ValueError
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(blob)) as image:
                if image.format != PHOTO_FORMATS[mime_type]:
                    raise ValueError
                if image.width * image.height > 20_000_000:
                    raise ValueError
                image.verify()
            with Image.open(BytesIO(blob)) as image:
                image.load()  # Reject truncated image data as well as fake headers.
    except (
        OSError,
        ValueError,
        SyntaxError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        raise UserError(
            "照片文件无效或像素过大，请使用可正常打开的 JPG、PNG、WebP 图片。"
        ) from None
    return blob
