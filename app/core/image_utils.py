from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass

SUPPORTED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}

MIME_TO_EXT = {
    "image/png": "png",
    "image/gif": "gif",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "image/bmp": "bmp",
}


@dataclass(frozen=True)
class SniffedImageFormat:
    mime_type: str
    ext: str


def detect_image_format(data: bytes) -> SniffedImageFormat:
    if len(data) >= 8 and data[:4] == b"\x89PNG":
        return SniffedImageFormat("image/png", "png")
    if len(data) >= 6 and data[:6] in (b"GIF87a", b"GIF89a"):
        return SniffedImageFormat("image/gif", "gif")
    if len(data) >= 3 and data[:3] == b"\xff\xd8\xff":
        return SniffedImageFormat("image/jpeg", "jpg")
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return SniffedImageFormat("image/webp", "webp")
    if len(data) >= 2 and data[:2] == b"BM":
        return SniffedImageFormat("image/bmp", "bmp")
    return SniffedImageFormat("application/octet-stream", "bin")


def ext_from_mime_type(mime_type: str | None) -> str | None:
    if not mime_type:
        return None
    normalized = mime_type.split(";", 1)[0].strip().lower()
    return MIME_TO_EXT.get(normalized)


def compute_md5_hex(data: bytes) -> str:
    return hashlib.md5(data).hexdigest().upper()


def md5_from_emoji_id(emoji_id: str) -> str | None:
    parts = emoji_id.split("_")
    if len(parts) > 4 and re.fullmatch(r"[0-9a-fA-F]{32}", parts[4]):
        return parts[4].upper()
    return None


def fallback_url_for_emoji_id(emoji_id: str) -> str | None:
    parts = emoji_id.split("_")
    if parts and parts[0].isdigit() and md5_from_emoji_id(emoji_id):
        return f"https://p.qpic.cn/qq_expression/{parts[0]}/{emoji_id}/0"
    return None


def sanitize_filename_segment(raw: str, fallback: str = "meme") -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", raw)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().rstrip(". ")
    if not cleaned:
        return fallback
    return cleaned[:64]


def strip_file_extension(filename: str) -> str:
    base = os.path.basename(filename)
    stem, _ = os.path.splitext(base)
    return stem or base


def format_bytes(size_bytes: int) -> str:
    if size_bytes <= 0:
        return "未知"
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.2f} MB"
