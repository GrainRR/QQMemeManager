from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

BackendMode = Literal["snowluma", "mock"]
PullSource = Literal["local_qq", "snowluma", "mock"]
ItemSource = Literal["qq", "local"]
UploadStatus = Literal["pending", "uploading", "success", "skipped", "failed"]


@dataclass
class AppConfig:
    mode: BackendMode = "snowluma"
    pull_source: PullSource = "local_qq"
    tencent_files_dir: str = ""
    selected_qq_uin: str = ""
    selected_qq_category: str = "personal_emoji"
    snowluma_url: str = "http://127.0.0.1:3000"
    access_token: str = ""
    auto_start_snowluma: bool = True
    auto_install_snowluma: bool = True
    snowluma_dir: str = ""
    snowluma_webui_password: str = ""
    default_fetch_count: int = 500
    default_export_dir: str = ""
    request_delay_ms: int = 180
    timeout_ms: int = 15000
    workspace_card_size: int = 122
    theme: Literal["dark", "light"] = "dark"


@dataclass
class LocalQQAccount:
    uin: str
    nickname: str = ""
    is_logged_in: bool = False
    pid: int | None = None
    data_root: str = ""
    categories: list[str] = field(default_factory=list)
    last_active_ts: float = 0.0


@dataclass
class ConnectionStatus:
    mode: BackendMode
    online: bool
    uin: str = ""
    nickname: str = ""
    message: str = ""


@dataclass
class QQFaceItem:
    emoji_id: str
    md5: str
    desc: str
    url: str
    order_index: int = 0
    is_duplicate: bool = False
    source_kind: PullSource = "snowluma"
    local_path: str = ""
    category: str = ""


@dataclass
class StagedItem:
    id: str
    source: ItemSource
    md5: str
    desc: str
    file_name: str
    mime_type: str
    ext: str
    size_bytes: int
    emoji_id: str = ""
    local_file_id: str = ""
    qq_url: str = ""
    added_at: float = 0.0


@dataclass
class UploadQueueItem:
    id: str
    source: ItemSource
    md5: str
    desc: str
    file_name: str
    mime_type: str
    ext: str
    size_bytes: int
    emoji_id: str = ""
    local_file_id: str = ""
    qq_url: str = ""
    added_at: float = 0.0
    status: UploadStatus = "pending"
    error: str = ""
    uploaded_emoji_id: str = ""

    @classmethod
    def from_staged(cls, item: StagedItem, new_id: str) -> UploadQueueItem:
        return cls(
            id=new_id,
            source=item.source,
            md5=item.md5,
            desc=item.desc,
            file_name=item.file_name,
            mime_type=item.mime_type,
            ext=item.ext,
            size_bytes=item.size_bytes,
            emoji_id=item.emoji_id,
            local_file_id=item.local_file_id,
            qq_url=item.qq_url,
            added_at=item.added_at,
            status="pending",
        )


@dataclass
class ReorderPlan:
    final_order: list[str] = field(default_factory=list)
    moves: list[str] = field(default_factory=list)
    preserved_suffix_count: int = 0
