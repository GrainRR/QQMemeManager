from __future__ import annotations

import os
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, Qt, QThreadPool, QTimer
from PySide6.QtGui import QAction, QImage, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from app.core.models import AppConfig, ConnectionStatus, QQFaceItem, StagedItem, UploadQueueItem
from app.core.reorder_planner import compute_move_to_front_plan
from app.core.snowluma_client import CustomFaceBackend, MockFaceBackend, RawCustomFace, SnowLumaHttpBackend
from app.core.storage import (
    ConfigStore,
    MediaCache,
    WorkspaceStore,
    resolve_default_data_dir,
    scan_local_directory,
)
from app.core.workers import (
    BatchDeleteWorker,
    BatchUploadWorker,
    ConnectionCheckWorker,
    ExportDirWorker,
    ExportZipWorker,
    FetchQQFacesWorker,
    ImageFetchRunnable,
    ImageFetchSignals,
    PausableWorker,
    ReorderSyncWorker,
)
from app.ui.dialogs import ExportOptionsDialog, LightboxDialog, SettingsDialog, TaskDockPanel
from app.ui.export_zone import ExportZoneWidget
from app.ui.theme import build_app_icon, build_stylesheet
from app.ui.upload_zone import UploadZoneWidget
from app.ui.workspace_zone import WorkspaceZoneWidget


class MainWindow(QMainWindow):
    def __init__(self, data_dir: Path | None = None, initial_mode: str | None = None) -> None:
        super().__init__()
        self.data_dir = Path(data_dir) if data_dir else resolve_default_data_dir()
        initial_cfg = {"mode": initial_mode} if initial_mode in ("mock", "snowluma") else None
        self.config_store = ConfigStore(self.data_dir, initial_cfg)
        self.workspace_store = WorkspaceStore(self.data_dir)
        self.media_cache = MediaCache(self.data_dir)

        self._snowluma_backend = SnowLumaHttpBackend(self.config_store.get)
        self._mock_backend = MockFaceBackend(seed_samples=True)
        self._connection: ConnectionStatus | None = None
        self._qq_faces: list[QQFaceItem] = []
        self._view_mode = "split"
        self._active_worker: PausableWorker | None = None
        self._aux_workers: list[object] = []

        self._image_pool = QThreadPool(self)
        self._image_pool.setMaxThreadCount(6)
        self._image_signals = ImageFetchSignals(self)
        self._image_signals.image_ready.connect(self._on_remote_image_ready)

        self.setWindowTitle("MemeManager · QQNT 表情包工坊")
        self.setWindowIcon(build_app_icon())
        self.resize(1460, 880)
        self.setMinimumSize(1024, 680)

        self._build_ui()
        self._apply_theme(self.config_store.get().theme == "dark")
        self._restore_workspace_and_upload()
        self._setup_shortcuts()

        QTimer.singleShot(50, self._check_connection_and_load)

    def _backend(self) -> CustomFaceBackend:
        return self._mock_backend if self.config_store.get().mode == "mock" else self._snowluma_backend

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Header Bar
        header = QFrame()
        header.setObjectName("HeaderBar")
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(16, 10, 16, 10)
        h_layout.setSpacing(12)

        icon_lbl = QLabel()
        icon_lbl.setPixmap(build_app_icon().pixmap(32, 32))
        brand_box = QVBoxLayout()
        brand_box.setSpacing(1)
        brand_title = QLabel("MemeManager · QQNT 表情包工坊")
        brand_title.setStyleSheet("font-size: 14px; font-weight: 700;")
        brand_sub = QLabel("原生桌面版 · 导出 / 拖拽排序 / 批量导入与清理")
        brand_sub.setObjectName("MutedLabel")
        brand_box.addWidget(brand_title)
        brand_box.addWidget(brand_sub)
        h_layout.addWidget(icon_lbl)
        h_layout.addLayout(brand_box)
        h_layout.addStretch(1)

        # View Mode Switcher
        seg_box = QFrame()
        seg_box.setObjectName("SegmentedBox")
        seg_layout = QHBoxLayout(seg_box)
        seg_layout.setContentsMargins(3, 3, 3, 3)
        seg_layout.setSpacing(2)
        self.view_buttons: dict[str, QPushButton] = {}
        for mode, label in (
            ("split", "三区工作台"),
            ("export", "导出区"),
            ("workspace", "工作区"),
            ("upload", "上传区"),
        ):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setProperty("variant", "seg")
            btn.clicked.connect(lambda _=False, m=mode: self._set_view_mode(m))
            seg_layout.addWidget(btn)
            self.view_buttons[mode] = btn
        self.view_buttons["split"].setChecked(True)
        h_layout.addWidget(seg_box)
        h_layout.addStretch(1)

        # Connection Pill + Tools
        self.conn_dot = QLabel("●")
        self.conn_dot.setStyleSheet("color: #94A3B8; font-size: 12px;")
        self.conn_label = QLabel("检测连接中...")
        self.conn_label.setStyleSheet("font-size: 12px; font-weight: 600;")
        conn_btn_refresh = QPushButton("重连")
        conn_btn_refresh.clicked.connect(self._check_connection_and_load)

        self.btn_tasks = QPushButton("任务日志")
        self.btn_tasks.setCheckable(True)
        self.btn_tasks.clicked.connect(self._toggle_task_dock)

        btn_settings = QPushButton("设置")
        btn_settings.clicked.connect(self._open_settings)

        self.btn_theme = QPushButton("浅色模式")
        self.btn_theme.clicked.connect(self._toggle_theme)

        h_layout.addWidget(self.conn_dot)
        h_layout.addWidget(self.conn_label)
        h_layout.addWidget(conn_btn_refresh)
        h_layout.addWidget(self.btn_tasks)
        h_layout.addWidget(btn_settings)
        h_layout.addWidget(self.btn_theme)
        root.addWidget(header)

        # Body Wrapper
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(12, 10, 12, 10)
        body_layout.setSpacing(10)

        # Offline Helper Banner
        self.offline_banner = QFrame()
        self.offline_banner.setObjectName("OfflineBanner")
        ob_layout = QHBoxLayout(self.offline_banner)
        ob_layout.setContentsMargins(12, 8, 12, 8)
        self.offline_label = QLabel(
            "未检测到本地 SnowLuma 服务。请启动 SnowLuma 并登录 QQNT，或切换至 Mock 演示模式先行体验。"
        )
        self.offline_label.setObjectName("OfflineBannerLabel")
        btn_cfg = QPushButton("配置连接")
        btn_cfg.clicked.connect(self._open_settings)
        btn_mock = QPushButton("切换 Mock 演示模式")
        btn_mock.setProperty("variant", "primary")
        btn_mock.clicked.connect(self._switch_to_mock)
        ob_layout.addWidget(self.offline_label, 1)
        ob_layout.addWidget(btn_cfg)
        ob_layout.addWidget(btn_mock)
        self.offline_banner.hide()
        body_layout.addWidget(self.offline_banner)

        # Three-Zone Splitter
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.export_zone = ExportZoneWidget(self)
        self.workspace_zone = WorkspaceZoneWidget(self)
        self.upload_zone = UploadZoneWidget(self)

        self.splitter.addWidget(self.export_zone)
        self.splitter.addWidget(self.workspace_zone)
        self.splitter.addWidget(self.upload_zone)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 1)
        body_layout.addWidget(self.splitter, 1)

        # Collapsible Bottom Task Monitor
        self.task_dock = TaskDockPanel(self)
        self.task_dock.hide()
        self.task_dock.close_requested.connect(lambda: self._set_task_dock_visible(False))
        body_layout.addWidget(self.task_dock)

        root.addWidget(body, 1)

        # Status Bar Toast
        self.status_bar = self.statusBar()
        self.status_bar.showMessage("就绪")

        # Wire Zone Signals
        self.export_zone.refresh_requested.connect(self._fetch_qq_faces)
        self.export_zone.batch_delete_requested.connect(self._handle_batch_delete)
        self.export_zone.export_zip_requested.connect(self._handle_export_zip)
        self.export_zone.export_dir_requested.connect(self._handle_export_dir)
        self.export_zone.import_exported_dir_requested.connect(self._scan_dir_to_workspace)
        self.export_zone.send_to_workspace_requested.connect(self._send_qq_to_workspace)
        self.export_zone.move_to_front_requested.connect(self._move_qq_to_front)
        self.export_zone.modify_desc_requested.connect(self._modify_qq_desc)
        self.export_zone.preview_requested.connect(self._preview_qq_face)
        self.export_zone.expand_toggled.connect(
            lambda: self._set_view_mode("split" if self._view_mode == "export" else "export")
        )

        self.workspace_zone.items_changed.connect(self._persist_workspace)
        self.workspace_zone.add_files_requested.connect(self._add_files_to_workspace)
        self.workspace_zone.scan_dir_requested.connect(self._scan_dir_to_workspace)
        self.workspace_zone.sync_order_requested.connect(self._handle_sync_order_to_qq)
        self.workspace_zone.send_to_upload_requested.connect(self._send_workspace_to_upload)
        self.workspace_zone.preview_requested.connect(self._preview_staged_item)
        self.workspace_zone.expand_toggled.connect(
            lambda: self._set_view_mode("split" if self._view_mode == "workspace" else "workspace")
        )

        self.upload_zone.items_changed.connect(self._persist_upload_queue)
        self.upload_zone.add_files_requested.connect(self._add_files_to_upload)
        self.upload_zone.scan_dir_requested.connect(self._scan_dir_to_upload)
        self.upload_zone.start_upload_requested.connect(self._handle_start_upload)
        self.upload_zone.preview_requested.connect(self._preview_upload_item)
        self.upload_zone.expand_toggled.connect(
            lambda: self._set_view_mode("split" if self._view_mode == "upload" else "upload")
        )

    def _setup_shortcuts(self) -> None:
        paste_sc = QShortcut(QKeySequence.StandardKey.Paste, self)
        paste_sc.activated.connect(self._handle_clipboard_paste)

    def _apply_theme(self, dark: bool) -> None:
        self.setStyleSheet(build_stylesheet(dark))
        self.export_zone.grid.apply_theme(dark)
        self.workspace_zone.grid.apply_theme(dark)
        self.upload_zone.grid.apply_theme(dark)
        self.btn_theme.setText("浅色模式" if dark else "深色模式")

    def _toggle_theme(self) -> None:
        dark = self.config_store.get().theme != "dark"
        self.config_store.update(theme="dark" if dark else "light")
        self._apply_theme(dark)

    def _set_view_mode(self, mode: str) -> None:
        self._view_mode = mode
        for key, btn in self.view_buttons.items():
            btn.setChecked(key == mode)

        self.export_zone.setVisible(mode in ("split", "export"))
        self.workspace_zone.setVisible(mode in ("split", "workspace"))
        self.upload_zone.setVisible(mode in ("split", "upload"))

        self.export_zone.set_expanded(mode == "export")
        self.workspace_zone.set_expanded(mode == "workspace")
        self.upload_zone.set_expanded(mode == "upload")
        if mode == "split":
            self.splitter.setSizes([1, 1, 1])

    def _toggle_task_dock(self) -> None:
        self._set_task_dock_visible(not self.task_dock.isVisible())

    def _set_task_dock_visible(self, visible: bool) -> None:
        self.task_dock.setVisible(visible)
        self.btn_tasks.setChecked(visible)

    def _show_toast(self, message: str) -> None:
        self.status_bar.showMessage(message, 5000)

    def _restore_workspace_and_upload(self) -> None:
        ws_items = self.workspace_store.workspace_items
        up_items = self.workspace_store.upload_queue
        self.workspace_zone.set_items(ws_items)
        self.upload_zone.set_items(up_items)
        for item in ws_items:
            self._hydrate_staged_thumbnail(item, to_workspace=True)
        for item in up_items:
            self._hydrate_staged_thumbnail(item, to_workspace=False)

    def _hydrate_staged_thumbnail(self, item: StagedItem | UploadQueueItem, to_workspace: bool) -> None:
        key = item.emoji_id if item.source == "qq" and item.emoji_id else item.local_file_id or item.id
        data: bytes | None = None
        if item.local_file_id:
            try:
                data = self.workspace_store.read_local_bytes(item.local_file_id)
            except OSError:
                data = None
        elif item.emoji_id:
            data = self.media_cache.get_cached(item.emoji_id)
            if data is None and item.qq_url:
                self._queue_remote_image(
                    RawCustomFace(emoji_id=item.emoji_id, md5=item.md5, desc=item.desc, url=item.qq_url)
                )
        if data:
            if to_workspace:
                self.workspace_zone.set_image_bytes(key, data)
            else:
                self.upload_zone.set_image_bytes(key, data)

    def _queue_remote_image(self, face: RawCustomFace) -> None:
        cached = self.media_cache.get_cached(face.emoji_id)
        if cached is not None:
            self._on_remote_image_ready(face.emoji_id, cached)
            return
        task = ImageFetchRunnable(face, self._backend(), self.media_cache, self._image_signals)
        self._image_pool.start(task)

    def _on_remote_image_ready(self, emoji_id: str, data: bytes) -> None:
        self.export_zone.set_image_bytes(emoji_id, data)
        self.workspace_zone.set_image_bytes(emoji_id, data)
        self.upload_zone.set_image_bytes(emoji_id, data)

    def _check_connection_and_load(self) -> None:
        self.conn_label.setText("检测中...")
        worker = ConnectionCheckWorker(self._backend(), self)
        self._aux_workers.append(worker)
        worker.result_ready.connect(lambda st: self._on_connection_checked(st, worker))
        worker.start()

    def _on_connection_checked(self, status: ConnectionStatus, worker: object) -> None:
        if worker in self._aux_workers:
            self._aux_workers.remove(worker)
        self._connection = status
        if status.online:
            if status.mode == "mock":
                self.conn_dot.setStyleSheet("color: #F59E0B; font-size: 13px;")
                self.conn_label.setText(f"Mock 演示 ({status.uin})")
            else:
                self.conn_dot.setStyleSheet("color: #10B981; font-size: 13px;")
                self.conn_label.setText(f"{status.nickname or 'QQ'} ({status.uin})")
            self.offline_banner.hide()
            self._fetch_qq_faces()
        else:
            self.conn_dot.setStyleSheet("color: #F43F5E; font-size: 13px;")
            self.conn_label.setText("未连接 SnowLuma")
            cfg = self.config_store.get()
            self.offline_label.setText(
                f"未能连接到 SnowLuma ({cfg.snowluma_url})：{status.message}。请先运行 SnowLuma 或切换至 Mock 演示模式。"
            )
            self.offline_banner.show()

    def _switch_to_mock(self) -> None:
        self.config_store.update(mode="mock")
        self._check_connection_and_load()
        self._show_toast("已切换到 Mock 本地演示模式")

    def _open_settings(self) -> None:
        dlg = SettingsDialog(self.config_store.get(), self._connection, self)
        dlg.config_saved.connect(self._on_settings_saved)
        dlg.exec()

    def _on_settings_saved(self, new_cfg: AppConfig, status: ConnectionStatus) -> None:
        self.config_store.update(
            mode=new_cfg.mode,
            snowluma_url=new_cfg.snowluma_url,
            access_token=new_cfg.access_token,
            default_fetch_count=new_cfg.default_fetch_count,
            default_export_dir=new_cfg.default_export_dir,
            request_delay_ms=new_cfg.request_delay_ms,
            timeout_ms=new_cfg.timeout_ms,
        )
        self._on_connection_checked(status, None)
        self._show_toast("配置已保存")

    def _fetch_qq_faces(self) -> None:
        self.export_zone.set_loading(True)
        count = self.config_store.get().default_fetch_count
        worker = FetchQQFacesWorker(self._backend(), count, self)
        self._aux_workers.append(worker)
        worker.faces_loaded.connect(lambda items: self._on_qq_faces_loaded(items, worker))
        worker.fetch_failed.connect(lambda err: self._on_qq_fetch_failed(err, worker))
        worker.start()

    def _on_qq_faces_loaded(self, items: list[QQFaceItem], worker: object) -> None:
        if worker in self._aux_workers:
            self._aux_workers.remove(worker)
        self.export_zone.set_loading(False)
        self._qq_faces = items
        self.export_zone.set_faces(items)
        self.upload_zone.set_qq_md5s({f.md5 for f in items if f.md5})
        self._show_toast(f"已拉取 {len(items)} 个 QQ 收藏表情")
        for face in items:
            self._queue_remote_image(
                RawCustomFace(emoji_id=face.emoji_id, md5=face.md5, desc=face.desc, url=face.url)
            )

    def _on_qq_fetch_failed(self, err: str, worker: object) -> None:
        if worker in self._aux_workers:
            self._aux_workers.remove(worker)
        self.export_zone.set_loading(False)
        self._show_toast(f"拉取失败: {err}")
        QMessageBox.warning(self, "拉取 QQ 收藏失败", err)

    # ─── Batch Worker Lifecycle ───

    def _ensure_no_active_job(self) -> bool:
        if self._active_worker is not None and self._active_worker.isRunning():
            QMessageBox.information(self, "任务执行中", "当前已有批量任务正在运行，请等待完成或先在底部任务栏暂停/取消。")
            self._set_task_dock_visible(True)
            return False
        return True

    def _run_batch_worker(self, title: str, worker: PausableWorker, refresh_qq_on_done: bool = True) -> None:
        self._active_worker = worker
        self._set_task_dock_visible(True)
        self.task_dock.attach_worker(title, worker)
        worker.finished_summary.connect(
            lambda ok, summary, _meta: self._on_batch_worker_done(ok, summary, refresh_qq_on_done)
        )
        worker.start()

    def _on_batch_worker_done(self, _ok: bool, summary: str, refresh_qq: bool) -> None:
        self._active_worker = None
        self._show_toast(summary)
        if refresh_qq:
            self._fetch_qq_faces()

    # ─── Export Zone Handlers ───

    def _handle_batch_delete(self, faces: list[QQFaceItem]) -> None:
        if not faces or not self._ensure_no_active_job():
            return
        reply = QMessageBox.warning(
            self,
            "确认批量删除 QQ 收藏表情",
            f"即将从当前 QQ 账号收藏夹删除选中的 {len(faces)} 个表情（调用 delete_custom_face）。\n"
            "建议先使用「导出 ZIP」备份后再继续，确认执行删除吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        worker = BatchDeleteWorker(
            self._backend(), self.media_cache, self.config_store, faces, self
        )
        self._run_batch_worker("批量删除 QQ 收藏", worker, refresh_qq_on_done=True)

    def _handle_export_zip(self, faces: list[QQFaceItem]) -> None:
        if not faces or not self._ensure_no_active_job():
            return
        default_name = f"qq-memes-{time.strftime('%Y-%m-%d')}.zip"
        default_path = str(Path(self.config_store.get().default_export_dir) / default_name)
        zip_path, _ = QFileDialog.getSaveFileName(self, "保存导出 ZIP 压缩包", default_path, "ZIP 压缩包 (*.zip)")
        if not zip_path:
            return
        uin = self._connection.uin if self._connection else ""
        worker = ExportZipWorker(self._backend(), self.media_cache, faces, zip_path, uin=uin, parent=self)
        self._run_batch_worker("打包导出 ZIP", worker, refresh_qq_on_done=False)

    def _handle_export_dir(self, faces: list[QQFaceItem]) -> None:
        if not faces or not self._ensure_no_active_job():
            return
        dlg = ExportOptionsDialog(
            self.config_store.get().default_export_dir,
            f"{len(faces)} 个收藏表情",
            self,
        )
        if dlg.exec() != dlg.DialogCode.Accepted:
            return
        target_dir = dlg.selected_dir()
        if not target_dir:
            return
        uin = self._connection.uin if self._connection else ""
        worker = ExportDirWorker(
            self._backend(),
            self.media_cache,
            faces,
            target_dir,
            include_prefix=dlg.include_prefix(),
            uin=uin,
            parent=self,
        )
        self._run_batch_worker("导出到本地目录", worker, refresh_qq_on_done=False)

    def _send_qq_to_workspace(self, faces: list[QQFaceItem], replace: bool) -> None:
        staged = [
            StagedItem(
                id=f"qq:{f.emoji_id}",
                source="qq",
                emoji_id=f.emoji_id,
                md5=f.md5,
                desc=f.desc,
                file_name=f"{f.desc or f.md5[:8]}.png",
                mime_type="image/unknown",
                ext="png",
                size_bytes=0,
                qq_url=f.url,
                added_at=time.time(),
            )
            for f in faces
        ]
        if replace:
            next_items = staged
        else:
            existing = self.workspace_zone.items()
            seen = {x.emoji_id or x.md5 for x in existing}
            next_items = existing + [x for x in staged if (x.emoji_id or x.md5) not in seen]

        self.workspace_zone.set_items(next_items)
        self._persist_workspace(next_items)
        for item in next_items:
            self._hydrate_staged_thumbnail(item, to_workspace=True)
        self._show_toast(f"已送入 {len(staged)} 个表情到工作区")

    def _move_qq_to_front(self, emoji_id: str) -> None:
        try:
            self._backend().move_custom_face_to_front(emoji_id)
            self._fetch_qq_faces()
            self._show_toast("已在 QQ 收藏夹中置顶")
        except Exception as exc:
            QMessageBox.warning(self, "置顶失败", str(exc))

    def _modify_qq_desc(self, emoji_id: str, desc: str) -> None:
        try:
            self._backend().modify_custom_face(emoji_id, desc)
            self._fetch_qq_faces()
            self._show_toast("备注已更新")
        except Exception as exc:
            QMessageBox.warning(self, "修改备注失败", str(exc))

    # ─── Workspace Zone Handlers ───

    def _persist_workspace(self, items: list[StagedItem]) -> None:
        self.workspace_store.set_workspace_items(items)

    def _add_files_to_workspace(self, file_paths: list[str]) -> None:
        current = self.workspace_zone.items()
        existing_md5s = {x.md5 for x in current}
        added: list[StagedItem] = []
        failed = 0
        for p in file_paths:
            try:
                raw = Path(p).read_bytes()
                item = self.workspace_store.save_local_bytes(os.path.basename(p), raw)
                if item.md5 not in existing_md5s:
                    existing_md5s.add(item.md5)
                    added.append(item)
            except Exception:
                failed += 1
        next_items = current + added
        self.workspace_zone.set_items(next_items)
        self._persist_workspace(next_items)
        for item in added:
            self._hydrate_staged_thumbnail(item, to_workspace=True)
        self._show_toast(f"已添加 {len(added)} 张图片到工作区" + (f"（跳过/失败 {failed}）" if failed else ""))

    def _scan_dir_to_workspace(self, folder_path: str) -> None:
        try:
            scanned, skipped = scan_local_directory(folder_path, self.workspace_store)
        except Exception as exc:
            QMessageBox.warning(self, "扫描目录失败", str(exc))
            return
        current = self.workspace_zone.items()
        existing = {x.emoji_id or x.md5 for x in current}
        added = [x for x in scanned if x.md5 not in existing]
        next_items = current + added
        self.workspace_zone.set_items(next_items)
        self._persist_workspace(next_items)
        for item in added:
            self._hydrate_staged_thumbnail(item, to_workspace=True)
        self._show_toast(f"已从目录加载 {len(added)} 张图片到工作区（跳过非图片 {skipped} 项）")

    def _handle_sync_order_to_qq(self) -> None:
        if not self._ensure_no_active_job():
            return
        ws_items = self.workspace_zone.items()
        target_ids = [x.emoji_id for x in ws_items if x.source == "qq" and x.emoji_id]
        if not target_ids:
            return

        qq_desc_map = {f.emoji_id: f.desc for f in self._qq_faces}
        desc_updates = {
            x.emoji_id: x.desc
            for x in ws_items
            if x.source == "qq" and x.emoji_id and x.emoji_id in qq_desc_map and qq_desc_map[x.emoji_id] != x.desc
        }
        plan = compute_move_to_front_plan([f.emoji_id for f in self._qq_faces], target_ids)
        if not plan.moves and not desc_updates:
            QMessageBox.information(self, "无需同步", "工作区中的 QQ 表情顺序与备注已和云端完全一致。")
            return

        local_count = sum(1 for x in ws_items if x.source == "local")
        extra = (
            f"\n\n提示：工作区中还有 {local_count} 张本地新图尚未上传，本次仅同步已有的 {len(target_ids)} 张 QQ 表情顺序。"
            if local_count
            else ""
        )
        reply = QMessageBox.question(
            self,
            "确认同步工作区排序到 QQ 收藏夹",
            f"最短同步方案规划完成：\n"
            f"• 保留尾部已有序表情：{plan.preserved_suffix_count} 项（无需移动）\n"
            f"• 需执行置顶操作 (move_custom_face_to_front)：{len(plan.moves)} 次\n"
            f"• 需更新备注 (modify_custom_face)：{len(desc_updates)} 条{extra}\n\n"
            "是否立即开始同步？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Yes,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        worker = ReorderSyncWorker(
            self._backend(), self.config_store, target_ids, desc_updates, self
        )
        self._run_batch_worker("同步排序到 QQ 收藏夹", worker, refresh_qq_on_done=True)

    def _send_workspace_to_upload(self, items: list[StagedItem], only_local: bool) -> None:
        filtered = [x for x in items if (x.source == "local" or not only_local)]
        if not filtered:
            self._show_toast("没有可送入上传区的表情")
            return
        queued = [UploadQueueItem.from_staged(x, f"up:{x.id}:{uuid.uuid4().hex[:8]}") for x in filtered]
        next_queue = self.upload_zone.items() + queued
        self.upload_zone.set_items(next_queue)
        self._persist_upload_queue(next_queue)
        for item in queued:
            self._hydrate_staged_thumbnail(item, to_workspace=False)
        self._show_toast(f"已按顺序送入 {len(queued)} 项到上传区")

    # ─── Upload Zone Handlers ───

    def _persist_upload_queue(self, items: list[UploadQueueItem]) -> None:
        self.workspace_store.set_upload_queue(items)

    def _add_files_to_upload(self, file_paths: list[str]) -> None:
        added: list[UploadQueueItem] = []
        failed = 0
        for p in file_paths:
            try:
                raw = Path(p).read_bytes()
                staged = self.workspace_store.save_local_bytes(os.path.basename(p), raw)
                added.append(UploadQueueItem.from_staged(staged, f"up:{staged.id}"))
            except Exception:
                failed += 1
        next_queue = self.upload_zone.items() + added
        self.upload_zone.set_items(next_queue)
        self._persist_upload_queue(next_queue)
        for item in added:
            self._hydrate_staged_thumbnail(item, to_workspace=False)
        self._show_toast(f"已加入 {len(added)} 张图片到上传队列" + (f"（失败 {failed}）" if failed else ""))

    def _scan_dir_to_upload(self, folder_path: str) -> None:
        try:
            scanned, skipped = scan_local_directory(folder_path, self.workspace_store)
        except Exception as exc:
            QMessageBox.warning(self, "扫描目录失败", str(exc))
            return
        added = [UploadQueueItem.from_staged(s, f"up:{s.id}") for s in scanned]
        next_queue = self.upload_zone.items() + added
        self.upload_zone.set_items(next_queue)
        self._persist_upload_queue(next_queue)
        for item in added:
            self._hydrate_staged_thumbnail(item, to_workspace=False)
        self._show_toast(f"已从目录加载 {len(added)} 张图片到上传队列（跳过非图片 {skipped} 项）")

    def _handle_start_upload(self, skip_dup: bool, preserve_order: bool, verify: bool) -> None:
        if not self._ensure_no_active_job():
            return
        candidates = [x for x in self.upload_zone.items() if x.status in ("pending", "failed")]
        if not candidates:
            return
        worker = BatchUploadWorker(
            self._backend(),
            self.media_cache,
            self.workspace_store,
            self.config_store,
            candidates,
            skip_duplicates=skip_dup,
            preserve_order=preserve_order,
            verify_after_upload=verify,
            parent=self,
        )
        worker.item_updated.connect(self.upload_zone.update_item_status)
        self._run_batch_worker("批量导入 QQ 收藏", worker, refresh_qq_on_done=True)

    # ─── Clipboard & Lightbox Preview ───

    def _handle_clipboard_paste(self) -> None:
        focus = QApplication.focusWidget()
        if focus is not None and focus.inherits("QLineEdit"):
            return
        cb = QApplication.clipboard()
        mime = cb.mimeData()
        if mime.hasUrls():
            paths = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]
            if paths:
                if self._view_mode == "workspace":
                    self._add_files_to_workspace(paths)
                else:
                    self._add_files_to_upload(paths)
                return
        if mime.hasImage():
            img = cb.image()
            if not img.isNull():
                buf = QBuffer()
                buf.open(QIODevice.OpenModeFlag.WriteOnly)
                img.save(buf, "PNG")
                raw = bytes(buf.data())
                staged = self.workspace_store.save_local_bytes(f"paste-{int(time.time())}.png", raw, desc="剪贴板图片")
                if self._view_mode == "workspace":
                    next_ws = self.workspace_zone.items() + [staged]
                    self.workspace_zone.set_items(next_ws)
                    self._persist_workspace(next_ws)
                    self._hydrate_staged_thumbnail(staged, to_workspace=True)
                    self._show_toast("已粘贴剪贴板图片到工作区")
                else:
                    up = UploadQueueItem.from_staged(staged, f"up:{staged.id}")
                    next_up = self.upload_zone.items() + [up]
                    self.upload_zone.set_items(next_up)
                    self._persist_upload_queue(next_up)
                    self._hydrate_staged_thumbnail(up, to_workspace=False)
                    self._show_toast("已粘贴剪贴板图片到上传区")

    def _preview_qq_face(self, face: QQFaceItem) -> None:
        data = self.media_cache.get_cached(face.emoji_id)
        if data is None:
            try:
                data = self._backend().fetch_image_bytes(
                    RawCustomFace(emoji_id=face.emoji_id, md5=face.md5, desc=face.desc, url=face.url)
                )
            except Exception:
                data = None
        dlg = LightboxDialog(
            title=f"QQ 收藏 #{face.order_index + 1}",
            image_bytes=data,
            md5=face.md5,
            desc=face.desc,
            emoji_id=face.emoji_id,
            can_edit_desc=True,
            on_save_desc=lambda new_desc: self._modify_qq_desc(face.emoji_id, new_desc),
            dark=self.config_store.get().theme == "dark",
            parent=self,
        )
        dlg.exec()

    def _preview_staged_item(self, item: StagedItem) -> None:
        data = self._read_item_bytes(item)
        def _save(next_desc: str) -> None:
            item.desc = next_desc
            items = self.workspace_zone.items()
            self.workspace_zone.set_items(items)
            self._persist_workspace(items)
        dlg = LightboxDialog(
            title=item.file_name,
            image_bytes=data,
            md5=item.md5,
            desc=item.desc,
            emoji_id=item.emoji_id,
            can_edit_desc=True,
            on_save_desc=_save,
            dark=self.config_store.get().theme == "dark",
            parent=self,
        )
        dlg.exec()

    def _preview_upload_item(self, item: UploadQueueItem) -> None:
        data = self._read_item_bytes(item)
        editable = item.status in ("pending", "failed")
        def _save(next_desc: str) -> None:
            item.desc = next_desc
            items = self.upload_zone.items()
            self.upload_zone.set_items(items)
            self._persist_upload_queue(items)
        dlg = LightboxDialog(
            title=item.file_name,
            image_bytes=data,
            md5=item.md5,
            desc=item.desc,
            emoji_id=item.uploaded_emoji_id or item.emoji_id,
            can_edit_desc=editable,
            on_save_desc=_save if editable else None,
            dark=self.config_store.get().theme == "dark",
            parent=self,
        )
        dlg.exec()

    def _read_item_bytes(self, item: StagedItem | UploadQueueItem) -> bytes | None:
        if item.local_file_id:
            try:
                return self.workspace_store.read_local_bytes(item.local_file_id)
            except OSError:
                return None
        if item.emoji_id:
            cached = self.media_cache.get_cached(item.emoji_id)
            if cached is not None:
                return cached
            try:
                return self._backend().fetch_image_bytes(
                    RawCustomFace(emoji_id=item.emoji_id, md5=item.md5, desc=item.desc, url=item.qq_url)
                )
            except Exception:
                return None
        return None

    def closeEvent(self, event) -> None:
        if self._active_worker is not None and self._active_worker.isRunning():
            self._active_worker.cancel()
            self._active_worker.wait(2000)
        for worker in list(self._aux_workers):
            if hasattr(worker, "isRunning") and worker.isRunning():
                worker.wait(1000)
        self._image_pool.waitForDone(1000)
        super().closeEvent(event)
