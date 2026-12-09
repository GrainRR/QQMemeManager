from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import uuid
import zipfile
from dataclasses import asdict
from pathlib import Path

from .image_utils import compute_md5_hex, detect_image_format, sanitize_filename_segment, strip_file_extension
from .models import AppConfig, StagedItem, UploadQueueItem


def resolve_default_data_dir() -> Path:
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidate = exe_dir / "MemeManagerData"
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / ".write_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return candidate
        except OSError:
            local_app = os.environ.get("LOCALAPPDATA")
            base = Path(local_app) if local_app else Path.home()
            fallback = base / "MemeManager"
            fallback.mkdir(parents=True, exist_ok=True)
            return fallback

    repo_root = Path(__file__).resolve().parents[2]
    data_dir = repo_root / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def resolve_default_export_dir(data_dir: Path) -> str:
    if getattr(sys, "frozen", False):
        return str((Path(sys.executable).resolve().parent / "exports").resolve())
    return str((data_dir.parent / "exports").resolve())


class ConfigStore:
    def __init__(self, data_dir: Path, initial: dict | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.file_path = self.data_dir / "config.json"
        self._lock = threading.Lock()
        self._current = self._normalize(
            AppConfig(default_export_dir=resolve_default_export_dir(self.data_dir), **(initial or {}))
        )
        self._load()

    def _load(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if self.file_path.exists():
            try:
                raw = json.loads(self.file_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    merged = asdict(self._current)
                    for key in merged:
                        if key in raw:
                            merged[key] = raw[key]
                    self._current = self._normalize(AppConfig(**merged))
                    return
            except Exception:
                pass
        self._save()

    def get(self) -> AppConfig:
        with self._lock:
            return AppConfig(**asdict(self._current))

    def update(self, **patch: object) -> AppConfig:
        with self._lock:
            merged = asdict(self._current)
            for key, val in patch.items():
                if key in merged:
                    merged[key] = val
            self._current = self._normalize(AppConfig(**merged))
            self._save()
            return AppConfig(**asdict(self._current))

    def _normalize(self, cfg: AppConfig) -> AppConfig:
        mode = "mock" if cfg.mode == "mock" else "snowluma"
        pull_source = cfg.pull_source if cfg.pull_source in ("local_qq", "snowluma", "mock") else "local_qq"
        url = str(cfg.snowluma_url or "http://127.0.0.1:3000").strip().rstrip("/")
        fetch_count = max(1, min(2000, int(cfg.default_fetch_count or 500)))
        delay_ms = max(0, min(5000, int(cfg.request_delay_ms if cfg.request_delay_ms is not None else 180)))
        timeout_ms = max(1000, min(120000, int(cfg.timeout_ms or 15000)))
        card_size = max(82, min(242, int(cfg.workspace_card_size or 122)))
        export_dir = str(cfg.default_export_dir or resolve_default_export_dir(self.data_dir)).strip()
        theme = "light" if cfg.theme == "light" else "dark"
        return AppConfig(
            mode=mode,
            pull_source=pull_source,
            tencent_files_dir=str(cfg.tencent_files_dir or "").strip(),
            selected_qq_uin=str(cfg.selected_qq_uin or "").strip(),
            selected_qq_category=str(cfg.selected_qq_category or "personal_emoji").strip(),
            snowluma_url=url,
            access_token=str(cfg.access_token or ""),
            auto_start_snowluma=bool(cfg.auto_start_snowluma),
            auto_install_snowluma=bool(cfg.auto_install_snowluma),
            snowluma_dir=str(cfg.snowluma_dir or "").strip(),
            snowluma_webui_password=str(cfg.snowluma_webui_password or ""),
            default_fetch_count=fetch_count,
            default_export_dir=export_dir,
            request_delay_ms=delay_ms,
            timeout_ms=timeout_ms,
            workspace_card_size=card_size,
            theme=theme,
        )

    def _save(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.file_path.write_text(json.dumps(asdict(self._current), indent=2, ensure_ascii=False), encoding="utf-8")


class MediaCache:
    def __init__(self, data_dir: Path) -> None:
        self.cache_dir = Path(data_dir) / "cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._locks_guard = threading.Lock()
        self._key_locks: dict[str, threading.Lock] = {}

    def _safe_name(self, key: str) -> str:
        return re.sub(r"[^a-zA-Z0-9._-]", "_", key)

    def _lock_for(self, safe_key: str) -> threading.Lock:
        with self._locks_guard:
            lock = self._key_locks.get(safe_key)
            if lock is None:
                lock = threading.Lock()
                self._key_locks[safe_key] = lock
            return lock

    def get_cached(self, key: str) -> bytes | None:
        path = self.cache_dir / self._safe_name(key)
        if path.is_file():
            try:
                data = path.read_bytes()
                if data:
                    return data
            except OSError:
                return None
        return None

    def get_or_fetch(self, key: str, fetcher) -> bytes:
        safe_key = self._safe_name(key)
        cached = self.get_cached(key)
        if cached is not None:
            return cached

        with self._lock_for(safe_key):
            cached = self.get_cached(key)
            if cached is not None:
                return cached
            data = fetcher()
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            (self.cache_dir / safe_key).write_bytes(data)
            return data

    def delete_key(self, key: str) -> None:
        path = self.cache_dir / self._safe_name(key)
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


class WorkspaceStore:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.state_path = self.data_dir / "workspace.json"
        self.staged_dir = self.data_dir / "staged"
        self.staged_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.workspace_items: list[StagedItem] = []
        self.upload_queue: list[UploadQueueItem] = []
        self._load()

    def _load(self) -> None:
        if self.state_path.exists():
            try:
                raw = json.loads(self.state_path.read_text(encoding="utf-8"))
                self.workspace_items = [StagedItem(**x) for x in raw.get("workspace_items", [])]
                self.upload_queue = [UploadQueueItem(**x) for x in raw.get("upload_queue", [])]
                return
            except Exception:
                pass
        self._save()

    def save_local_bytes(
        self,
        file_name: str,
        data: bytes,
        desc: str | None = None,
        added_at: float | None = None,
    ) -> StagedItem:
        fmt = detect_image_format(data)
        if fmt.ext == "bin":
            raise ValueError(f"不支持或无法识别的图片格式: {file_name}")

        disk_name = f"{uuid.uuid4()}.{fmt.ext}"
        self.staged_dir.mkdir(parents=True, exist_ok=True)
        (self.staged_dir / disk_name).write_bytes(data)

        clean_name = os.path.basename(file_name) or f"image.{fmt.ext}"
        return StagedItem(
            id=str(uuid.uuid4()),
            source="local",
            md5=compute_md5_hex(data),
            desc=(desc if desc is not None else strip_file_extension(clean_name)).strip(),
            file_name=clean_name,
            mime_type=fmt.mime_type,
            ext=fmt.ext,
            size_bytes=len(data),
            local_file_id=disk_name,
            added_at=float(added_at) if added_at is not None else time.time(),
        )

    def read_local_bytes(self, local_file_id: str) -> bytes:
        safe = os.path.basename(local_file_id)
        return (self.staged_dir / safe).read_bytes()

    def set_workspace_items(self, items: list[StagedItem]) -> None:
        with self._lock:
            self.workspace_items = [StagedItem(**asdict(x)) for x in items]
            self._save()
            self._prune_unused_staged_files()

    def set_upload_queue(self, items: list[UploadQueueItem]) -> None:
        with self._lock:
            self.upload_queue = [UploadQueueItem(**asdict(x)) for x in items]
            self._save()
            self._prune_unused_staged_files()

    def update_upload_item(self, item_id: str, **patch: object) -> None:
        with self._lock:
            for idx, item in enumerate(self.upload_queue):
                if item.id == item_id:
                    data = asdict(item)
                    data.update(patch)
                    self.upload_queue[idx] = UploadQueueItem(**data)
                    self._save()
                    return

    def _prune_unused_staged_files(self) -> None:
        referenced = {
            os.path.basename(item.local_file_id)
            for item in (*self.workspace_items, *self.upload_queue)
            if item.local_file_id
        }
        try:
            for entry in self.staged_dir.iterdir():
                if entry.is_file() and entry.name not in referenced:
                    entry.unlink(missing_ok=True)
        except OSError:
            pass

    def _save(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "workspace_items": [asdict(x) for x in self.workspace_items],
            "upload_queue": [asdict(x) for x in self.upload_queue],
            "updated_at": time.time(),
        }
        self.state_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def scan_local_directory(folder_path: str, workspace_store: WorkspaceStore) -> tuple[list[StagedItem], int]:
    root = Path(folder_path).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"文件夹不存在: {folder_path}")

    manifest_desc: dict[str, str] = {}
    manifest_order: dict[str, int] = {}
    manifest_path = root / "manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            for idx, entry in enumerate(manifest.get("items", [])):
                fname = entry.get("fileName") or entry.get("file_name")
                if fname:
                    if isinstance(entry.get("desc"), str):
                        manifest_desc[fname] = entry["desc"]
                    manifest_order[fname] = int(entry.get("orderIndex", entry.get("order_index", idx)))
        except Exception:
            pass

    files = [
        p
        for p in root.iterdir()
        if p.is_file() and p.name.lower() != "manifest.json"
    ]
    files.sort(key=lambda p: (0, manifest_order[p.name]) if p.name in manifest_order else (1, p.name.lower()))

    items: list[StagedItem] = []
    skipped = 0
    for file_path in files:
        try:
            raw = file_path.read_bytes()
            if detect_image_format(raw).ext == "bin":
                skipped += 1
                continue
            desc = manifest_desc.get(file_path.name, strip_file_extension(file_path.name))
            mtime = file_path.stat().st_mtime
            items.append(workspace_store.save_local_bytes(file_path.name, raw, desc=desc, added_at=mtime))
        except Exception:
            skipped += 1
    return items, skipped


def build_export_filename(index: int, total: int, desc: str, md5: str, ext: str, include_prefix: bool) -> str:
    width = max(3, len(str(total)))
    prefix = f"{index + 1:0{width}d}_" if include_prefix else ""
    desc_part = f"{sanitize_filename_segment(desc)}_" if desc.strip() else ""
    return f"{prefix}{desc_part}{md5[:8]}.{ext}"


def write_zip_archive(
    zip_path: str,
    records: list[tuple[int, str, str, str, bytes]],
    uin: str = "",
) -> int:
    """records: list of (order_index, emoji_id, md5, desc, image_bytes)"""
    manifest_items = []
    total = len(records)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for i, (order_idx, emoji_id, md5, desc, data) in enumerate(records):
            ext = detect_image_format(data).ext
            if ext == "bin":
                ext = "png"
            file_name = build_export_filename(i, total, desc, md5, ext, include_prefix=True)
            zf.writestr(file_name, data)
            manifest_items.append(
                {
                    "orderIndex": order_idx,
                    "emojiId": emoji_id,
                    "md5": md5,
                    "desc": desc,
                    "fileName": file_name,
                    "sizeBytes": len(data),
                }
            )
        zf.writestr(
            "manifest.json",
            json.dumps(
                {
                    "uin": uin,
                    "count": len(manifest_items),
                    "items": manifest_items,
                },
                indent=2,
                ensure_ascii=False,
            ),
        )
    return len(manifest_items)
