from __future__ import annotations

import base64
import io
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import httpx
from PIL import Image, ImageDraw

from .image_utils import compute_md5_hex, detect_image_format, ext_from_mime_type, md5_from_emoji_id
from .models import AppConfig, ConnectionStatus
from .reorder_planner import apply_move_to_front

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


@dataclass
class RawCustomFace:
    emoji_id: str
    md5: str
    desc: str
    url: str


class CustomFaceBackend(Protocol):
    def check_connection(self) -> ConnectionStatus: ...
    def fetch_custom_face_details(self, count: int) -> list[RawCustomFace]: ...
    def add_custom_face(self, file_source: str, desc: str = "") -> str: ...
    def delete_custom_face(self, emoji_id: str) -> None: ...
    def modify_custom_face(self, emoji_id: str, desc: str) -> None: ...
    def move_custom_face_to_front(self, emoji_id: str) -> None: ...
    def fetch_image_bytes(self, face: RawCustomFace) -> bytes: ...


class SnowLumaHttpBackend:
    def __init__(self, get_config: Callable[[], AppConfig]) -> None:
        self._get_config = get_config

    def _call_action(self, action: str, params: dict | None = None) -> object:
        cfg = self._get_config()
        base = cfg.snowluma_url.strip().rstrip("/")
        if not base:
            raise RuntimeError("SnowLuma 地址未配置")

        headers: dict[str, str] = {"Content-Type": "application/json"}
        if cfg.access_token.strip():
            headers["Authorization"] = f"Bearer {cfg.access_token.strip()}"

        timeout_sec = max(1.0, cfg.timeout_ms / 1000.0)
        with httpx.Client(timeout=timeout_sec) as client:
            resp = client.post(f"{base}/{action}", headers=headers, json=params or {})

        text = resp.text
        try:
            payload = resp.json()
        except Exception as exc:
            raise RuntimeError(
                f"SnowLuma 响应不是有效 JSON (HTTP {resp.status_code}): {text[:160]}"
            ) from exc

        if not resp.is_success:
            msg = payload.get("wording") or payload.get("message") or f"HTTP {resp.status_code}"
            raise RuntimeError(f"SnowLuma 请求失败: {msg}")

        if isinstance(payload, dict) and payload.get("status") and payload.get("status") != "ok":
            msg = (
                payload.get("wording")
                or payload.get("message")
                or f"retcode={payload.get('retcode', -1)}"
            )
            raise RuntimeError(f"SnowLuma 调用失败: {msg}")

        if isinstance(payload, dict) and "data" in payload:
            return payload["data"]
        return payload

    def check_connection(self) -> ConnectionStatus:
        try:
            login_info = self._call_action("get_login_info")
            uin = ""
            nickname = ""
            if isinstance(login_info, dict):
                uin = str(login_info.get("user_id") or "")
                nickname = str(login_info.get("nickname") or "")
            online = bool(uin)
            try:
                status_info = self._call_action("get_status")
                if isinstance(status_info, dict) and isinstance(status_info.get("online"), bool):
                    online = status_info["online"]
            except Exception:
                # Some adapters may omit get_status; rely on get_login_info success.
                pass

            return ConnectionStatus(
                mode="snowluma",
                online=online,
                uin=uin,
                nickname=nickname,
                message="已连接 SnowLuma" if online else "SnowLuma 已连接，但 QQ 账号未在线",
            )
        except Exception as exc:
            return ConnectionStatus(
                mode="snowluma",
                online=False,
                uin="",
                nickname="",
                message=str(exc),
            )

    def fetch_custom_face_details(self, count: int) -> list[RawCustomFace]:
        data = self._call_action("fetch_custom_face_detail", {"count": count})
        if not isinstance(data, list):
            return []

        items: list[RawCustomFace] = []
        for entry in data:
            if not isinstance(entry, dict):
                continue
            emoji_id = str(
                entry.get("emoji_id") or entry.get("emojiId") or entry.get("resId") or ""
            ).strip()
            if not emoji_id:
                continue
            md5 = str(entry.get("md5") or md5_from_emoji_id(emoji_id) or "").upper()
            items.append(
                RawCustomFace(
                    emoji_id=emoji_id,
                    md5=md5,
                    desc=str(entry.get("desc") or ""),
                    url=str(entry.get("url") or ""),
                )
            )
        return items

    def add_custom_face(self, file_source: str, desc: str = "") -> str:
        result = self._call_action("add_custom_face", {"file": file_source})
        emoji_id = ""
        if isinstance(result, dict):
            emoji_id = str(
                result.get("emoji_id") or result.get("emojiId") or result.get("resId") or ""
            ).strip()
        if not emoji_id:
            raise RuntimeError("SnowLuma add_custom_face 未返回 emoji_id")
        if desc.strip():
            self.modify_custom_face(emoji_id, desc.strip())
        return emoji_id

    def delete_custom_face(self, emoji_id: str) -> None:
        self._call_action("delete_custom_face", {"emoji_id": emoji_id})

    def modify_custom_face(self, emoji_id: str, desc: str) -> None:
        self._call_action("modify_custom_face", {"emoji_id": emoji_id, "desc": desc})

    def move_custom_face_to_front(self, emoji_id: str) -> None:
        self._call_action("move_custom_face_to_front", {"emoji_id": emoji_id})

    def fetch_image_bytes(self, face: RawCustomFace) -> bytes:
        if not face.url:
            raise RuntimeError(f"表情 {face.emoji_id} 缺少下载 URL")
        timeout_sec = max(1.0, self._get_config().timeout_ms / 1000.0)
        return download_remote_image(face.url, timeout_sec)


def download_remote_image(url: str, timeout_sec: float = 15.0) -> bytes:
    with httpx.Client(timeout=timeout_sec, follow_redirects=True) as client:
        for extra in ({}, {"Referer": url}):
            try:
                headers = {"User-Agent": BROWSER_UA, "Accept": "*/*", **extra}
                resp = client.get(url, headers=headers)
                resp.raise_for_status()
                body = resp.content
                if not body:
                    raise RuntimeError(f"Empty image body returned by {url}")
                if detect_image_format(body).ext == "bin":
                    if not ext_from_mime_type(resp.headers.get("content-type")):
                        raise RuntimeError(f"Downloaded payload is not a supported image ({url})")
                return body
            except Exception:
                if extra:
                    raise
    raise RuntimeError(f"Failed to download {url}")


# ─────────────────────── Built-in Mock Backend (Demo & Tests) ───────────────────────


def _draw_sticker_frame(
    bg: tuple[int, int, int],
    fg: tuple[int, int, int],
    mood: int,
    bounce_y: int = 0,
    wink: bool = False,
) -> Image.Image:
    size = 128
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = 14
    top = pad + bounce_y
    bottom = size - pad + bounce_y
    draw.ellipse((pad, top, size - pad, bottom), fill=(*bg, 255), outline=(*fg, 60), width=3)

    # Highlight
    draw.arc((24, top + 8, size - 24, bottom - 28), start=205, end=335, fill=(255, 255, 255, 160), width=4)

    # Eyes
    eye_y = 52 + bounce_y
    draw.ellipse((38, eye_y - 7, 50, eye_y + 7), fill=(*fg, 255))
    if wink:
        draw.line((76, eye_y, 92, eye_y), fill=(*fg, 255), width=4)
    else:
        draw.ellipse((78, eye_y - 7, 90, eye_y + 7), fill=(*fg, 255))

    # Blush cheeks
    draw.ellipse((25, eye_y + 10, 39, eye_y + 20), fill=(251, 113, 133, 190))
    draw.ellipse((89, eye_y + 10, 103, eye_y + 20), fill=(251, 113, 133, 190))

    # Mouth variations
    mouth_y = 78 + bounce_y
    if mood % 4 == 0:
        draw.arc((44, mouth_y - 12, 84, mouth_y + 14), start=15, end=165, fill=(*fg, 255), width=4)
    elif mood % 4 == 1:
        draw.ellipse((55, mouth_y - 6, 73, mouth_y + 12), fill=(*fg, 255))
    elif mood % 4 == 2:
        draw.line((48, mouth_y + 2, 80, mouth_y + 2), fill=(*fg, 255), width=4)
    else:
        draw.polygon([(46, mouth_y - 2), (82, mouth_y - 2), (64, mouth_y + 14)], fill=(*fg, 255))

    return img


def _render_sample_png(bg: tuple[int, int, int], fg: tuple[int, int, int], mood: int) -> bytes:
    buf = io.BytesIO()
    _draw_sticker_frame(bg, fg, mood).save(buf, format="PNG")
    return buf.getvalue()


def _render_sample_gif(bg: tuple[int, int, int], fg: tuple[int, int, int], mood: int) -> bytes:
    frames = [
        _draw_sticker_frame(bg, fg, mood, bounce_y=-3, wink=False).convert("RGBA"),
        _draw_sticker_frame(bg, fg, mood, bounce_y=3, wink=True).convert("RGBA"),
    ]
    buf = io.BytesIO()
    frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=320,
        loop=0,
        disposal=2,
    )
    return buf.getvalue()


def _decode_base64_source(file_source: str) -> bytes:
    if file_source.startswith("base64://"):
        return base64.b64decode(file_source[9:])
    match = re.match(r"^data:[^;,]*;base64,(.*)$", file_source, flags=re.IGNORECASE | re.DOTALL)
    if match:
        return base64.b64decode(match.group(1))
    raise ValueError("Mock 模式仅支持 base64:// 或 data:;base64, 来源")


@dataclass
class _MockFaceRecord:
    emoji_id: str
    md5: str
    desc: str
    url: str
    data: bytes


class MockFaceBackend:
    uin = "10001"

    def __init__(self, seed_samples: bool = True) -> None:
        self._faces: list[_MockFaceRecord] = []
        if seed_samples:
            specs: list[tuple[str, tuple[int, int, int], tuple[int, int, int], bool]] = [
                ("开心摸鱼", (253, 224, 71), (30, 41, 59), True),
                ("震撼我妈", (125, 211, 252), (15, 23, 42), False),
                ("冷静吃瓜", (134, 239, 172), (20, 83, 45), False),
                ("打工人叹气", (253, 186, 116), (67, 20, 7), False),
                ("猫猫暗中观察", (196, 181, 253), (46, 16, 101), True),
                ("确实如此", (249, 168, 212), (80, 7, 36), False),
                ("收到老板", (147, 197, 253), (23, 37, 84), False),
                ("无语凝噎", (203, 213, 225), (15, 23, 42), False),
            ]
            for idx, (desc, bg, fg, animated) in enumerate(specs):
                data = _render_sample_gif(bg, fg, idx) if animated else _render_sample_png(bg, fg, idx)
                md5 = compute_md5_hex(data)
                emoji_id = f"{self.uin}_0_0_0_{md5}_0_0"
                self._faces.append(
                    _MockFaceRecord(
                        emoji_id=emoji_id,
                        md5=md5,
                        desc=desc,
                        url=f"https://p.qpic.cn/qq_expression/{self.uin}/{emoji_id}/0",
                        data=data,
                    )
                )

    def check_connection(self) -> ConnectionStatus:
        return ConnectionStatus(
            mode="mock",
            online=True,
            uin=self.uin,
            nickname="本地演示账号 (Mock)",
            message="Mock 演示模式已就绪，可完整测试导出、拖拽排序、批量删除与导入",
        )

    def fetch_custom_face_details(self, count: int) -> list[RawCustomFace]:
        return [
            RawCustomFace(emoji_id=f.emoji_id, md5=f.md5, desc=f.desc, url=f.url)
            for f in self._faces[:count]
        ]

    def add_custom_face(self, file_source: str, desc: str = "") -> str:
        data = _decode_base64_source(file_source)
        md5 = compute_md5_hex(data)
        emoji_id = f"{self.uin}_0_0_0_{md5}_0_0"
        self._faces = [f for f in self._faces if f.emoji_id != emoji_id]
        self._faces.insert(
            0,
            _MockFaceRecord(
                emoji_id=emoji_id,
                md5=md5,
                desc=desc.strip(),
                url=f"https://p.qpic.cn/qq_expression/{self.uin}/{emoji_id}/0",
                data=data,
            ),
        )
        return emoji_id

    def delete_custom_face(self, emoji_id: str) -> None:
        before = len(self._faces)
        self._faces = [f for f in self._faces if f.emoji_id != emoji_id]
        if len(self._faces) == before:
            raise RuntimeError(f"Mock 收藏夹不存在 emoji_id: {emoji_id}")

    def modify_custom_face(self, emoji_id: str, desc: str) -> None:
        for f in self._faces:
            if f.emoji_id == emoji_id:
                f.desc = desc
                return
        raise RuntimeError(f"Mock 收藏夹不存在 emoji_id: {emoji_id}")

    def move_custom_face_to_front(self, emoji_id: str) -> None:
        reordered = apply_move_to_front([f.emoji_id for f in self._faces], emoji_id)
        by_id = {f.emoji_id: f for f in self._faces}
        self._faces = [by_id[eid] for eid in reordered]

    def fetch_image_bytes(self, face: RawCustomFace) -> bytes:
        for f in self._faces:
            if f.emoji_id == face.emoji_id:
                return f.data
        raise RuntimeError(f"Mock 图片不存在: {face.emoji_id}")
