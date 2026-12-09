from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import httpx

from .image_utils import detect_image_format, ext_from_mime_type, md5_from_emoji_id
from .models import AppConfig, ConnectionStatus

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
