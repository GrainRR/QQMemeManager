from __future__ import annotations

import base64
import json
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThread, Signal

from .image_utils import detect_image_format
from .local_qq_scanner import (
    NicknameCache,
    detect_qq_accounts,
    get_userdata_save_path,
    read_local_qq_emoji_bytes,
    scan_local_qq_category,
)
from .models import ConnectionStatus, LocalQQAccount, QQFaceItem, UploadQueueItem
from .reorder_planner import compute_move_to_front_plan
from .snowluma_client import CustomFaceBackend, RawCustomFace, SnowLumaHttpBackend
from .snowluma_runtime import (
    SnowLumaProcessManager,
    detect_snowluma_dir,
    ensure_snowluma_onebot_config,
    install_snowluma_into_dir,
    parse_url_host_port,
    probe_webui_alive,
    read_snowluma_webui_port,
    resolve_default_snowluma_install_dir,
    resolve_snowluma_launch_cmd,
)
from .snowluma_webui import (
    detect_snowluma_webui_password_from_logs,
    gather_snowluma_account_candidates,
    generate_webui_password,
    switch_snowluma_account,
)
from .storage import ConfigStore, MediaCache, WorkspaceStore, build_export_filename, write_zip_archive


class PausableWorker(QThread):
    progress = Signal(int, int, str)  # completed, total, current_label
    log_message = Signal(str, str)  # level ('info'|'warn'|'error'), text
    finished_summary = Signal(bool, str, dict)  # ok, summary, meta

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._pause_event = threading.Event()
        self._pause_event.set()  # set = running, cleared = paused
        self._cancel_event = threading.Event()

    def pause(self) -> None:
        self._pause_event.clear()
        self.log_message.emit("info", "任务已暂停")

    def resume(self) -> None:
        self._pause_event.set()
        self.log_message.emit("info", "任务已恢复")

    def cancel(self) -> None:
        self._cancel_event.set()
        self._pause_event.set()
        self.log_message.emit("warn", "收到取消指令，正在停止...")

    @property
    def is_paused(self) -> bool:
        return not self._pause_event.is_set()

    @property
    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def _wait_if_paused(self) -> bool:
        while not self._pause_event.wait(timeout=0.1):
            if self._cancel_event.is_set():
                return False
        return not self._cancel_event.is_set()

    def _pace_delay(self, delay_ms: int) -> None:
        if delay_ms <= 0 or self._cancel_event.is_set():
            return
        self._cancel_event.wait(timeout=delay_ms / 1000.0)


class ConnectionCheckWorker(QThread):
    result_ready = Signal(object)  # ConnectionStatus

    def __init__(self, backend: CustomFaceBackend, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._backend = backend

    def run(self) -> None:
        status: ConnectionStatus = self._backend.check_connection()
        self.result_ready.emit(status)


class EnsureSnowLumaWorker(QThread):
    """Ensure local SnowLuma is installed (if missing) and running before checking connection."""

    progress = Signal(int, int, str)  # current_bytes, total_bytes, status_message
    runtime_updated = Signal(str, str, str)  # snowluma_dir, snowluma_url, access_token
    result_ready = Signal(object, bool, int, bool)  # ConnectionStatus, webui_alive, webui_port, install_failed

    def __init__(
        self,
        config_store: ConfigStore,
        snowluma_backend: SnowLumaHttpBackend,
        process_manager: SnowLumaProcessManager,
        data_dir: Path,
        install_dir: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._config_store = config_store
        self._snowluma_backend = snowluma_backend
        self._process_manager = process_manager
        self._data_dir = Path(data_dir)
        self._install_dir = install_dir

    def _sleep_interruptible(self, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self.isInterruptionRequested():
                return False
            time.sleep(min(0.25, max(0.0, deadline - time.monotonic())))
        return not self.isInterruptionRequested()

    def _sync_webui_password_from_logs(self, local_dir: Path | None) -> None:
        if self._config_store.get().snowluma_webui_password:
            return
        log_pw = detect_snowluma_webui_password_from_logs(self._data_dir, local_dir)
        if log_pw:
            self._config_store.update(snowluma_webui_password=log_pw)

    def run(self) -> None:
        cfg = self._config_store.get()
        host, http_port = parse_url_host_port(cfg.snowluma_url, default_port=3000)
        local_dir = detect_snowluma_dir(cfg.snowluma_dir)
        webui_port = read_snowluma_webui_port(local_dir)

        # Sync existing local OneBot access_token/dir before probing
        if local_dir is not None:
            suggested_url, synced_token = ensure_snowluma_onebot_config(
                local_dir,
                snowluma_url=cfg.snowluma_url,
                preferred_token=cfg.access_token,
                target_uin=cfg.selected_qq_uin,
            )
            patch: dict[str, object] = {}
            if str(local_dir) != cfg.snowluma_dir:
                patch["snowluma_dir"] = str(local_dir)
            if synced_token and synced_token != cfg.access_token and not cfg.access_token:
                patch["access_token"] = synced_token
            if not cfg.snowluma_url:
                patch["snowluma_url"] = suggested_url
            if patch:
                cfg = self._config_store.update(**patch)
                self.runtime_updated.emit(cfg.snowluma_dir, cfg.snowluma_url, cfg.access_token)

        # 1. Check if OneBot HTTP is already online
        status = self._snowluma_backend.check_connection()
        if status.online:
            self._sync_webui_password_from_logs(local_dir)
            self.result_ready.emit(status, True, webui_port, False)
            return

        if self.isInterruptionRequested():
            return

        # 2. Check if SnowLuma WebUI is already alive (running externally or by us, waiting QQ login)
        if probe_webui_alive(webui_port) or self._process_manager.is_running():
            self._sync_webui_password_from_logs(local_dir)
            self.result_ready.emit(status, True, webui_port, False)
            return

        if not cfg.auto_start_snowluma:
            self.result_ready.emit(status, False, webui_port, False)
            return

        # 3. Install SnowLuma into EXE runtime dir if missing locally
        if local_dir is None:
            if not cfg.auto_install_snowluma:
                self.result_ready.emit(
                    ConnectionStatus(
                        mode="snowluma",
                        online=False,
                        message="未在本机找到 SnowLuma，请在设置中指定目录或启用自动安装",
                    ),
                    False,
                    webui_port,
                    False,
                )
                return

            target_install = self._install_dir or resolve_default_snowluma_install_dir()
            self.progress.emit(0, 0, f"未检测到本地 SnowLuma，准备安装到 {target_install} ...")
            try:
                installed = install_snowluma_into_dir(
                    target_install,
                    progress_cb=lambda cur, tot, msg: self.progress.emit(cur, tot, msg),
                    cancel_check=self.isInterruptionRequested,
                )
            except InterruptedError:
                return
            except Exception as exc:
                self.result_ready.emit(
                    ConnectionStatus(
                        mode="snowluma",
                        online=False,
                        message=f"自动安装 SnowLuma 到 {target_install} 失败: {exc}",
                    ),
                    False,
                    webui_port,
                    True,
                )
                return

            local_dir = installed
            webui_port = read_snowluma_webui_port(local_dir)
            suggested_url, synced_token = ensure_snowluma_onebot_config(
                local_dir,
                snowluma_url=cfg.snowluma_url,
                preferred_token=cfg.access_token,
                target_uin=cfg.selected_qq_uin,
            )
            cfg = self._config_store.update(
                snowluma_dir=str(local_dir),
                snowluma_url=cfg.snowluma_url or suggested_url,
                access_token=cfg.access_token or synced_token,
            )
            self.runtime_updated.emit(cfg.snowluma_dir, cfg.snowluma_url, cfg.access_token)

        if self.isInterruptionRequested():
            return

        # 4. Launch SnowLuma in background (seed headless WebUI bootstrap password if uninitialized)
        launch = resolve_snowluma_launch_cmd(local_dir)
        work_dir = launch[1] if launch else local_dir
        if not cfg.snowluma_webui_password and not (work_dir / "config" / "webui.json").is_file():
            cfg = self._config_store.update(snowluma_webui_password=generate_webui_password())

        self.progress.emit(0, 0, "正在自动启动 SnowLuma 并接入 QQ...")
        try:
            extra_env = (
                {"SNOWLUMA_WEBUI_BOOTSTRAP_PASSWORD": cfg.snowluma_webui_password}
                if cfg.snowluma_webui_password
                else None
            )
            self._process_manager.start(
                local_dir,
                http_port=http_port,
                log_file=self._data_dir / "snowluma-child.log",
                extra_env=extra_env,
            )
        except Exception as exc:
            self.result_ready.emit(
                ConnectionStatus(
                    mode="snowluma",
                    online=False,
                    message=f"自动启动 SnowLuma 失败: {exc}",
                ),
                False,
                webui_port,
                True,
            )
            return

        # 5. Wait for SnowLuma WebUI & OneBot HTTP readiness
        webui_up = False
        webui_seen_at: float | None = None
        deadline = time.monotonic() + 18.0
        while time.monotonic() < deadline:
            if not self._sleep_interruptible(0.5):
                return
            exit_code = self._process_manager.exit_code()
            if exit_code is not None:
                tail = self._process_manager.recent_log_tail(6)
                detail = f"SnowLuma 启动后提前退出 (code={exit_code})" + (f": {tail}" if tail else "")
                self.result_ready.emit(
                    ConnectionStatus(mode="snowluma", online=False, message=detail),
                    False,
                    webui_port,
                    True,
                )
                return

            st = self._snowluma_backend.check_connection()
            if st.online:
                self._sync_webui_password_from_logs(local_dir)
                self.result_ready.emit(st, True, webui_port, False)
                return

            if not webui_up and probe_webui_alive(webui_port, timeout_sec=1.0):
                webui_up = True
                webui_seen_at = time.monotonic()
                self._sync_webui_password_from_logs(local_dir)
                self.progress.emit(0, 0, "SnowLuma 已启动，正在等待 QQ 登录接入...")

            # Once WebUI is up, allow up to ~6s for auto-hook to bring OneBot online before settling
            if webui_up and webui_seen_at is not None and (time.monotonic() - webui_seen_at) >= 6.0:
                break

        if webui_up:
            self._sync_webui_password_from_logs(local_dir)
            self.result_ready.emit(
                ConnectionStatus(
                    mode="snowluma",
                    online=False,
                    message=f"SnowLuma 已在后台启动（WebUI: http://127.0.0.1:{webui_port}），等待 QQ 登录接入",
                ),
                True,
                webui_port,
                False,
            )
        else:
            self.result_ready.emit(
                ConnectionStatus(
                    mode="snowluma",
                    online=False,
                    message="SnowLuma 启动超时，请检查端口占用或查看运行日志",
                ),
                False,
                webui_port,
                True,
            )


class FetchQQFacesWorker(QThread):
    faces_loaded = Signal(list)  # list[QQFaceItem]
    fetch_failed = Signal(str)
    progress = Signal(int, int, str)  # current, total, message

    def __init__(self, backend: CustomFaceBackend, count: int, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._backend = backend
        self._count = count

    def run(self) -> None:
        try:
            self.progress.emit(0, 0, "正在从 QQ 拉取收藏列表...")
            raw_list = self._backend.fetch_custom_face_details(self._count)
            total = len(raw_list)
            self.progress.emit(total, max(total, 1), f"已获取 {total} 条表情信息，正在整理...")
            md5_counts: dict[str, int] = {}
            for r in raw_list:
                if r.md5:
                    md5_counts[r.md5] = md5_counts.get(r.md5, 0) + 1
            items = [
                QQFaceItem(
                    emoji_id=r.emoji_id,
                    md5=r.md5,
                    desc=r.desc,
                    url=r.url,
                    order_index=idx,
                    is_duplicate=bool(r.md5 and md5_counts.get(r.md5, 0) > 1),
                    source_kind="snowluma",
                )
                for idx, r in enumerate(raw_list)
            ]
            self.faces_loaded.emit(items)
        except Exception as exc:
            self.fetch_failed.emit(str(exc))


class ScanLocalAccountsWorker(QThread):
    accounts_ready = Signal(str, list)  # userdata_root, list[LocalQQAccount]

    def __init__(self, custom_root: str, nickname_cache: NicknameCache, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._custom_root = custom_root
        self._nickname_cache = nickname_cache

    def run(self) -> None:
        root = get_userdata_save_path(self._custom_root) or ""
        accounts: list[LocalQQAccount] = []
        if root:
            accounts = detect_qq_accounts(root)
            for acc in accounts:
                acc.nickname = self._nickname_cache.get(acc.uin)
        self.accounts_ready.emit(root, accounts)


class NicknameLookupWorker(QThread):
    nickname_ready = Signal(str, str)  # uin, nickname

    def __init__(self, uins: list[str], nickname_cache: NicknameCache, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._uins = uins
        self._nickname_cache = nickname_cache

    def run(self) -> None:
        for uin in self._uins:
            if self.isInterruptionRequested():
                break
            nick = self._nickname_cache.fetch_remote_nickname(uin, timeout_sec=2.5)
            if nick:
                self.nickname_ready.emit(uin, nick)


class FetchLocalQQFacesWorker(QThread):
    faces_loaded = Signal(list)  # list[QQFaceItem]
    fetch_failed = Signal(str)
    progress = Signal(int, int, str)  # current, total, message

    def __init__(
        self,
        userdata_root: str,
        uin: str,
        category: str,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._root = userdata_root
        self._uin = uin
        self._category = category

    def run(self) -> None:
        try:
            last_emit_ts = 0.0
            last_stage = ""

            def _on_stage(current: int, total: int, message: str) -> None:
                nonlocal last_emit_ts, last_stage
                now = time.monotonic()
                if message != last_stage or current == total or (now - last_emit_ts) >= 0.04:
                    last_emit_ts = now
                    last_stage = message
                    self.progress.emit(current, total, message)

            items = scan_local_qq_category(
                self._root,
                self._uin,
                self._category,
                stage_cb=_on_stage,
            )
            self.faces_loaded.emit(items)
        except Exception as exc:
            self.fetch_failed.emit(str(exc))


class ImageFetchSignals(QObject):
    image_ready = Signal(str, bytes)  # cache_key, raw_bytes
    image_failed = Signal(str)  # cache_key


class ImageFetchRunnable(QRunnable):
    def __init__(
        self,
        face: RawCustomFace,
        backend: CustomFaceBackend,
        cache: MediaCache,
        signals: ImageFetchSignals,
        local_path: str = "",
        category: str = "",
    ) -> None:
        super().__init__()
        self._face = face
        self._backend = backend
        self._cache = cache
        self._signals = signals
        self._local_path = local_path
        self._category = category

    def run(self) -> None:
        try:
            if self._local_path:
                data = self._cache.get_or_fetch(
                    self._face.emoji_id,
                    lambda: read_local_qq_emoji_bytes(self._local_path, self._category, convert_apng=False),
                )
            else:
                data = self._cache.get_or_fetch(
                    self._face.emoji_id,
                    lambda: self._backend.fetch_image_bytes(self._face),
                )
            self._signals.image_ready.emit(self._face.emoji_id, data)
        except Exception:
            self._signals.image_failed.emit(self._face.emoji_id)


class BatchDeleteWorker(PausableWorker):
    def __init__(
        self,
        backend: CustomFaceBackend,
        media_cache: MediaCache,
        config_store: ConfigStore,
        faces: list[QQFaceItem],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._backend = backend
        self._media_cache = media_cache
        self._config_store = config_store
        self._faces = faces

    def run(self) -> None:
        total = len(self._faces)
        succeeded = 0
        failed = 0
        delay_ms = self._config_store.get().request_delay_ms
        self.log_message.emit("info", f"开始批量删除 {total} 个 QQ 收藏表情")

        for idx, face in enumerate(self._faces):
            if not self._wait_if_paused():
                break
            label = face.desc or face.emoji_id[-12:]
            self.progress.emit(idx, total, f"删除: {label}")
            try:
                self._backend.delete_custom_face(face.emoji_id)
                self._media_cache.delete_key(face.emoji_id)
                succeeded += 1
                self.log_message.emit("info", f"已删除：{label}")
            except Exception as exc:
                failed += 1
                self.log_message.emit("error", f"删除失败 {label}: {exc}")
            self.progress.emit(idx + 1, total, label)
            if idx + 1 < total:
                self._pace_delay(delay_ms)

        summary = f"批量删除完成：成功 {succeeded}，失败 {failed}" + ("（已取消）" if self.is_cancelled else "")
        self.finished_summary.emit(failed == 0 and not self.is_cancelled, summary, {"succeeded": succeeded, "failed": failed})


class BatchUploadWorker(PausableWorker):
    item_updated = Signal(str, str, str, str)  # item_id, status, uploaded_emoji_id, error

    def __init__(
        self,
        backend: CustomFaceBackend,
        media_cache: MediaCache,
        workspace_store: WorkspaceStore,
        config_store: ConfigStore,
        items: list[UploadQueueItem],
        skip_duplicates: bool = True,
        preserve_order: bool = True,
        verify_after_upload: bool = True,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._backend = backend
        self._media_cache = media_cache
        self._workspace_store = workspace_store
        self._config_store = config_store
        self._items = items
        self._skip_duplicates = skip_duplicates
        self._preserve_order = preserve_order
        self._verify_after_upload = verify_after_upload

    def run(self) -> None:
        cfg = self._config_store.get()
        execution = list(reversed(self._items)) if self._preserve_order else list(self._items)
        total = len(execution)
        succeeded = 0
        skipped = 0
        failed = 0
        existing_md5s: set[str] = set()

        self.log_message.emit(
            "info",
            f"准备批量导入 {total} 个表情（{'自动倒序上传以保持界面顺序' if self._preserve_order else '正序上传'}）",
        )

        if self._skip_duplicates:
            try:
                current = self._backend.fetch_custom_face_details(max(cfg.default_fetch_count, 1000))
                existing_md5s = {f.md5.upper() for f in current if f.md5}
                self.log_message.emit("info", f"已拉取当前 QQ 收藏 {len(current)} 项用于 MD5 查重")
            except Exception as exc:
                self.log_message.emit("warn", f"查重拉取失败，将继续上传: {exc}")

        uploaded_check: list[tuple[UploadQueueItem, str]] = []

        for idx, item in enumerate(execution):
            if not self._wait_if_paused():
                break
            label = item.desc or item.file_name or item.md5
            self.progress.emit(idx, total, f"导入: {label}")

            if self._skip_duplicates and item.md5.upper() in existing_md5s:
                skipped += 1
                msg = "QQ 收藏夹中已存在相同 MD5 的表情"
                self._workspace_store.update_upload_item(item.id, status="skipped", error=msg)
                self.item_updated.emit(item.id, "skipped", "", msg)
                self.log_message.emit("warn", f"跳过重复表情：{label}")
                self.progress.emit(idx + 1, total, label)
                continue

            self._workspace_store.update_upload_item(item.id, status="uploading", error="")
            self.item_updated.emit(item.id, "uploading", "", "")

            try:
                if item.local_file_id:
                    data = self._workspace_store.read_local_bytes(item.local_file_id)
                elif item.emoji_id or item.qq_url:
                    data = self._media_cache.get_or_fetch(
                        item.emoji_id or item.md5,
                        lambda i=item: self._backend.fetch_image_bytes(
                            RawCustomFace(emoji_id=i.emoji_id, md5=i.md5, desc=i.desc, url=i.qq_url)
                        ),
                    )
                else:
                    raise RuntimeError("找不到本地图片或远程表情来源")

                source = "base64://" + base64.b64encode(data).decode("ascii")
                new_id = self._backend.add_custom_face(source, item.desc)
                existing_md5s.add(item.md5.upper())
                uploaded_check.append((item, new_id))
                succeeded += 1
                self._workspace_store.update_upload_item(
                    item.id, status="success", uploaded_emoji_id=new_id, error=""
                )
                self.item_updated.emit(item.id, "success", new_id, "")
                self.log_message.emit("info", f"导入成功：{label} -> {new_id}")
            except Exception as exc:
                failed += 1
                err_msg = str(exc)
                self._workspace_store.update_upload_item(item.id, status="failed", error=err_msg)
                self.item_updated.emit(item.id, "failed", "", err_msg)
                self.log_message.emit("error", f"导入失败 {label}: {err_msg}")

            self.progress.emit(idx + 1, total, label)
            if idx + 1 < total:
                self._pace_delay(cfg.request_delay_ms)

        if self._verify_after_upload and uploaded_check and not self.is_cancelled:
            try:
                latest = self._backend.fetch_custom_face_details(max(cfg.default_fetch_count, 1000))
                server_md5s = {f.md5.upper() for f in latest}
                missing = 0
                for item, _ in uploaded_check:
                    if item.md5.upper() not in server_md5s:
                        missing += 1
                        succeeded = max(0, succeeded - 1)
                        failed += 1
                        msg = "二次拉取列表未找到该表情（可能超过收藏上限或被服务端拦截）"
                        self._workspace_store.update_upload_item(item.id, status="failed", error=msg)
                        self.item_updated.emit(item.id, "failed", "", msg)
                if missing:
                    self.log_message.emit("warn", f"二次校验发现 {missing} 项未确认入库")
                else:
                    self.log_message.emit("info", f"二次校验通过：{len(uploaded_check)} 项均已在 QQ 收藏夹生效")
            except Exception as exc:
                self.log_message.emit("warn", f"上传后二次校验拉取失败: {exc}")

        summary = f"批量导入完成：成功 {succeeded}，跳过 {skipped}，失败 {failed}" + (
            "（已取消）" if self.is_cancelled else ""
        )
        self.finished_summary.emit(
            failed == 0 and not self.is_cancelled,
            summary,
            {"succeeded": succeeded, "skipped": skipped, "failed": failed},
        )


class ReorderSyncWorker(PausableWorker):
    def __init__(
        self,
        backend: CustomFaceBackend,
        config_store: ConfigStore,
        target_emoji_ids: list[str],
        desc_updates: dict[str, str],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._backend = backend
        self._config_store = config_store
        self._target_ids = target_emoji_ids
        self._desc_updates = desc_updates

    def run(self) -> None:
        cfg = self._config_store.get()
        succeeded = 0
        failed = 0
        try:
            current = self._backend.fetch_custom_face_details(max(cfg.default_fetch_count, 2000))
            cur_map = {f.emoji_id: f for f in current}
            changed_descs = [
                (eid, new_desc)
                for eid, new_desc in self._desc_updates.items()
                if eid in cur_map and cur_map[eid].desc != new_desc
            ]
            plan = compute_move_to_front_plan([f.emoji_id for f in current], self._target_ids)
            total = len(changed_descs) + len(plan.moves)
            self.log_message.emit(
                "info",
                f"排序规划：保留尾部 {plan.preserved_suffix_count} 项，需置顶 {len(plan.moves)} 次，改备注 {len(changed_descs)} 条",
            )
            if total == 0:
                self.finished_summary.emit(True, "当前顺序与备注已与 QQ 云端一致", {"succeeded": 0, "failed": 0})
                return

            done = 0
            for eid, desc in changed_descs:
                if not self._wait_if_paused():
                    break
                self.progress.emit(done, total, f"更新备注: {desc or '(清空)'}")
                try:
                    self._backend.modify_custom_face(eid, desc)
                    succeeded += 1
                    self.log_message.emit("info", f"已更新备注 {eid[-10:]} -> 「{desc}」")
                except Exception as exc:
                    failed += 1
                    self.log_message.emit("error", f"更新备注失败 {eid[-10:]}: {exc}")
                done += 1
                self.progress.emit(done, total, desc or eid)
                self._pace_delay(cfg.request_delay_ms)

            for eid in plan.moves:
                if not self._wait_if_paused():
                    break
                face = cur_map.get(eid)
                label = face.desc if face and face.desc else eid[-12:]
                self.progress.emit(done, total, f"置顶移动: {label}")
                try:
                    self._backend.move_custom_face_to_front(eid)
                    succeeded += 1
                    self.log_message.emit("info", f"已移至最前：{label}")
                except Exception as exc:
                    failed += 1
                    self.log_message.emit("error", f"置顶移动失败 {label}: {exc}")
                done += 1
                self.progress.emit(done, total, label)
                if done < total:
                    self._pace_delay(cfg.request_delay_ms)
        except Exception as exc:
            failed += 1
            self.log_message.emit("error", f"排序同步异常: {exc}")

        summary = f"排序同步结束：成功 {succeeded}，失败 {failed}" + ("（已取消）" if self.is_cancelled else "")
        self.finished_summary.emit(failed == 0 and not self.is_cancelled, summary, {"succeeded": succeeded, "failed": failed})


class ExportDirWorker(PausableWorker):
    def __init__(
        self,
        backend: CustomFaceBackend,
        media_cache: MediaCache,
        faces: list[QQFaceItem],
        target_dir: str,
        include_prefix: bool = True,
        uin: str = "",
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._backend = backend
        self._media_cache = media_cache
        self._faces = faces
        self._target_dir = Path(target_dir)
        self._include_prefix = include_prefix
        self._uin = uin

    def run(self) -> None:
        total = len(self._faces)
        succeeded = 0
        failed = 0
        manifest_items = []
        self._target_dir.mkdir(parents=True, exist_ok=True)
        self.log_message.emit("info", f"开始导出 {total} 个表情到 {self._target_dir}")

        for idx, face in enumerate(self._faces):
            if not self._wait_if_paused():
                break
            label = face.desc or face.md5[:8]
            self.progress.emit(idx, total, f"导出: {label}")
            try:
                if face.local_path:
                    data = read_local_qq_emoji_bytes(face.local_path, face.category, convert_apng=True)
                else:
                    data = self._media_cache.get_or_fetch(
                        face.emoji_id,
                        lambda f=face: self._backend.fetch_image_bytes(
                            RawCustomFace(emoji_id=f.emoji_id, md5=f.md5, desc=f.desc, url=f.url)
                        ),
                    )
                ext = detect_image_format(data).ext
                if ext == "bin":
                    ext = "png"
                file_name = build_export_filename(idx, total, face.desc, face.md5, ext, self._include_prefix)
                (self._target_dir / file_name).write_bytes(data)
                manifest_items.append(
                    {
                        "orderIndex": face.order_index,
                        "emojiId": face.emoji_id,
                        "md5": face.md5,
                        "desc": face.desc,
                        "fileName": file_name,
                        "sizeBytes": len(data),
                    }
                )
                succeeded += 1
                self.log_message.emit("info", f"已导出：{file_name}")
            except Exception as exc:
                failed += 1
                self.log_message.emit("error", f"导出失败 {label}: {exc}")
            self.progress.emit(idx + 1, total, label)

        if not self.is_cancelled:
            (self._target_dir / "manifest.json").write_text(
                json.dumps(
                    {
                        "exportedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
                        "uin": self._uin,
                        "count": len(manifest_items),
                        "items": manifest_items,
                    },
                    indent=2,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            self.log_message.emit("info", "已生成 manifest.json 元数据清单")

        summary = f"导出目录完成：成功 {succeeded}，失败 {failed}"
        self.finished_summary.emit(failed == 0 and not self.is_cancelled, summary, {"target_dir": str(self._target_dir)})


class ExportZipWorker(PausableWorker):
    def __init__(
        self,
        backend: CustomFaceBackend,
        media_cache: MediaCache,
        faces: list[QQFaceItem],
        zip_path: str,
        uin: str = "",
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._backend = backend
        self._media_cache = media_cache
        self._faces = faces
        self._zip_path = zip_path
        self._uin = uin

    def run(self) -> None:
        total = len(self._faces)
        records: list[tuple[int, str, str, str, bytes]] = []
        failed = 0
        self.log_message.emit("info", f"开始打包 {total} 个表情为 ZIP：{self._zip_path}")

        for idx, face in enumerate(self._faces):
            if not self._wait_if_paused():
                break
            label = face.desc or face.md5[:8]
            self.progress.emit(idx, total, f"下载打包: {label}")
            try:
                if face.local_path:
                    data = read_local_qq_emoji_bytes(face.local_path, face.category, convert_apng=True)
                else:
                    data = self._media_cache.get_or_fetch(
                        face.emoji_id,
                        lambda f=face: self._backend.fetch_image_bytes(
                            RawCustomFace(emoji_id=f.emoji_id, md5=f.md5, desc=f.desc, url=f.url)
                        ),
                    )
                records.append((face.order_index, face.emoji_id, face.md5, face.desc, data))
            except Exception as exc:
                failed += 1
                self.log_message.emit("error", f"下载失败 {label}: {exc}")
            self.progress.emit(idx + 1, total, label)

        count = 0
        if records and not self.is_cancelled:
            count = write_zip_archive(self._zip_path, records, uin=self._uin)
            self.log_message.emit("info", f"ZIP 打包完成（共 {count} 张）")

        summary = f"ZIP 导出完成：成功 {count}，失败 {failed}"
        self.finished_summary.emit(failed == 0 and not self.is_cancelled, summary, {"zip_path": self._zip_path})


class DiscoverSnowLumaAccountsWorker(QThread):
    accounts_ready = Signal(list, bool, str, str)  # candidates, webui_authenticated, hint, resolved_webui_password

    def __init__(
        self,
        config_store: ConfigStore,
        current_connection: ConnectionStatus | None = None,
        local_accounts: list[LocalQQAccount] | None = None,
        webui_port: int | None = None,
        webui_password: str = "",
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._config_store = config_store
        self._current_connection = current_connection
        self._local_accounts = list(local_accounts or [])
        self._webui_port = webui_port
        self._webui_password = webui_password

    def run(self) -> None:
        cfg = self._config_store.get()
        local_accounts = self._local_accounts
        if not local_accounts:
            try:
                _root, local_accounts = detect_qq_accounts(cfg.tencent_files_dir, NicknameCache(self._config_store.data_dir))
            except Exception:
                local_accounts = []
        raw_result = gather_snowluma_account_candidates(
            cfg=cfg,
            current_connection=self._current_connection,
            local_accounts=local_accounts,
            data_dir=self._config_store.data_dir,
            webui_port=self._webui_port,
            webui_password=self._webui_password,
        )
        if len(raw_result) == 4:
            candidates, auth_ok, hint, resolved_pw = raw_result
        else:
            candidates, auth_ok, hint = raw_result  # type: ignore[misc]
            resolved_pw = self._webui_password or cfg.snowluma_webui_password

        if resolved_pw and resolved_pw != cfg.snowluma_webui_password:
            self._config_store.update(snowluma_webui_password=resolved_pw)
        if not self.isInterruptionRequested():
            self.accounts_ready.emit(candidates, auth_ok, hint, resolved_pw)


class SwitchSnowLumaAccountWorker(QThread):
    progress_note = Signal(str)
    # ok, message, snowluma_url, access_token, status, used_webui_password
    switch_finished = Signal(bool, str, str, str, object, str)

    def __init__(
        self,
        config_store: ConfigStore,
        target_uin: str,
        target_pid: int | None = None,
        webui_password: str = "",
        webui_port: int | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._config_store = config_store
        self._target_uin = target_uin
        self._target_pid = target_pid
        self._webui_password = webui_password
        self._webui_port = webui_port

    def run(self) -> None:
        cfg = self._config_store.get()
        try:
            next_url, next_token, status, used_pw = switch_snowluma_account(
                target_uin=self._target_uin,
                cfg=cfg,
                target_pid=self._target_pid,
                webui_password=self._webui_password,
                data_dir=self._config_store.data_dir,
                webui_port=self._webui_port,
                progress_cb=lambda msg: self.progress_note.emit(msg),
            )
            if self.isInterruptionRequested():
                return
            if not status.online:
                self.switch_finished.emit(
                    False,
                    status.message or "未能连接到 SnowLuma QQ 服务",
                    next_url,
                    next_token,
                    status,
                    used_pw,
                )
                return
            patch: dict[str, object] = {
                "mode": "snowluma",
                "snowluma_url": next_url,
                "access_token": next_token,
            }
            if used_pw:
                patch["snowluma_webui_password"] = used_pw
            self._config_store.update(**patch)
            who = f"{status.nickname or 'QQ'} ({status.uin})"
            self.switch_finished.emit(
                True,
                f"已切换 SnowLuma 登录账号为 {who}",
                next_url,
                next_token,
                status,
                used_pw,
            )
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.switch_finished.emit(
                    False,
                    str(exc),
                    cfg.snowluma_url,
                    cfg.access_token,
                    ConnectionStatus(mode="snowluma", online=False, message=str(exc)),
                    self._webui_password or cfg.snowluma_webui_password,
                )


class CheckAppUpdateWorker(QThread):
    check_finished = Signal(bool, object)  # ok, AppUpdateInfo | error_str

    def run(self) -> None:
        from .app_updater import check_latest_app_release

        try:
            info = check_latest_app_release()
            if not self.isInterruptionRequested():
                self.check_finished.emit(True, info)
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.check_finished.emit(False, str(exc))


class DownloadAppUpdateWorker(QThread):
    progress = Signal(int, int, str)
    download_finished = Signal(bool, str, bool)  # ok, downloaded_path_or_err, self_replace

    def __init__(self, info, data_dir: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._info = info
        self._data_dir = Path(data_dir)

    def run(self) -> None:
        from .app_updater import download_app_update, resolve_update_target_path

        try:
            target_path, self_replace = resolve_update_target_path(self._info.asset_name, self._data_dir)
            result = download_app_update(
                self._info,
                target_path,
                progress_cb=lambda cur, tot, msg: self.progress.emit(cur, tot, msg),
                cancel_check=self.isInterruptionRequested,
            )
            if not self.isInterruptionRequested():
                self.download_finished.emit(True, str(result), self_replace)
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.download_finished.emit(False, str(exc), False)
