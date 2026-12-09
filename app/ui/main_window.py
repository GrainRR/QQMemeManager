from __future__ import annotations

import os
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, Qt, QThreadPool, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from app.core.local_qq_scanner import NicknameCache, read_local_qq_emoji_bytes
from app.core.models import (
    AppConfig,
    ConnectionStatus,
    LocalQQAccount,
    PullSource,
    QQFaceItem,
    StagedItem,
    UploadQueueItem,
)
from app.core.reorder_planner import compute_move_to_front_plan
from app.core.snowluma_client import CustomFaceBackend, MockFaceBackend, RawCustomFace, SnowLumaHttpBackend
from app.core.snowluma_runtime import SnowLumaProcessManager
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
    EnsureSnowLumaWorker,
    ExportDirWorker,
    ExportZipWorker,
    FetchLocalQQFacesWorker,
    FetchQQFacesWorker,
    ImageFetchRunnable,
    ImageFetchSignals,
    NicknameLookupWorker,
    PausableWorker,
    ReorderSyncWorker,
    ScanLocalAccountsWorker,
)
from app.ui.dialogs import (
    ExportOptionsDialog,
    LightboxDialog,
    SettingsDialog,
    SnowLumaAccountSwitchDialog,
    TaskDockPanel,
)
from app.ui.export_zone import ExportZoneWidget
from app.ui.theme import build_app_icon, build_stylesheet
from app.ui.upload_zone import UploadZoneWidget
from app.ui.workspace_zone import WorkspaceZoneWidget


class MainWindow(QMainWindow):
    def __init__(
        self,
        data_dir: Path | None = None,
        initial_mode: str | None = None,
        enable_network_lookup: bool = True,
        enable_snowluma_autostart: bool = True,
    ) -> None:
        super().__init__()
        self.data_dir = Path(data_dir) if data_dir else resolve_default_data_dir()
        initial_cfg = (
            {"mode": initial_mode, "pull_source": initial_mode}
            if initial_mode in ("mock", "snowluma")
            else None
        )
        self.config_store = ConfigStore(self.data_dir, initial_cfg)
        if initial_mode in ("mock", "snowluma"):
            self.config_store.update(mode=initial_mode, pull_source=initial_mode)
        self.workspace_store = WorkspaceStore(self.data_dir)
        self.media_cache = MediaCache(self.data_dir)
        self.nickname_cache = NicknameCache(self.data_dir)
        self.snowluma_manager = SnowLumaProcessManager()
        self._enable_network_lookup = enable_network_lookup
        self._enable_snowluma_autostart = enable_snowluma_autostart

        self._snowluma_backend = SnowLumaHttpBackend(self.config_store.get)
        self._mock_backend = MockFaceBackend(seed_samples=True)
        self._connection: ConnectionStatus | None = None
        self._snowluma_webui_port = 5099
        self._ensure_worker: EnsureSnowLumaWorker | None = None
        self._userdata_root: str = ""
        self._local_accounts: list[LocalQQAccount] = []
        self._qq_faces: list[QQFaceItem] = []
        self._fetch_generation = 0
        self._pending_pull_ids: set[str] = set()
        self._pull_total_thumbs = 0
        self._view_mode = "split"
        self._initial_splitter_applied = False
        self._closing = False
        self._active_worker: PausableWorker | None = None
        self._aux_workers: list[object] = []

        self._image_pool = QThreadPool(self)
        self._image_pool.setMaxThreadCount(6)
        self._image_signals = ImageFetchSignals(self)
        self._image_signals.image_ready.connect(self._on_remote_image_ready)
        self._image_signals.image_failed.connect(self._on_remote_image_failed)

        self.setWindowTitle("MemeManager · QQNT 表情包工坊")
        self.setWindowIcon(build_app_icon())
        self.resize(1460, 880)
        self.setMinimumSize(1024, 680)
        self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)

        self._build_ui()
        cfg = self.config_store.get()
        self.export_zone.set_pull_source(cfg.pull_source)
        self.workspace_zone.set_card_size(cfg.workspace_card_size, emit_signal=False)
        self._apply_theme(cfg.theme == "dark")
        self._restore_workspace_and_upload()
        self._setup_shortcuts()
        QTimer.singleShot(0, self._apply_default_splitter_sizes)

        QTimer.singleShot(50, self._startup_init)

    def _backend(self) -> CustomFaceBackend:
        return self._mock_backend if self.config_store.get().mode == "mock" else self._snowluma_backend

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_header_bar())

        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(12, 10, 12, 10)
        body_layout.setSpacing(10)
        body_layout.addWidget(self._build_offline_banner())

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.export_zone = ExportZoneWidget(self)
        self.workspace_zone = WorkspaceZoneWidget(self)
        self.upload_zone = UploadZoneWidget(self)

        self.splitter.addWidget(self.export_zone)
        self.splitter.addWidget(self.workspace_zone)
        self.splitter.addWidget(self.upload_zone)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 0)
        body_layout.addWidget(self.splitter, 1)

        self.task_dock = TaskDockPanel(self)
        self.task_dock.hide()
        self.task_dock.close_requested.connect(lambda: self._set_task_dock_visible(False))
        body_layout.addWidget(self.task_dock)
        root.addWidget(body, 1)

        self.status_bar = self.statusBar()
        self.status_bar.showMessage("就绪")
        self._wire_zone_signals()

    def _build_header_bar(self) -> QFrame:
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

        self.conn_dot = QLabel("●")
        self.conn_dot.setStyleSheet("color: #94A3B8; font-size: 12px;")
        self.conn_label = QLabel("检测连接中...")
        self.conn_label.setStyleSheet("font-size: 12px; font-weight: 600;")
        self.btn_switch_account = QPushButton("换号")
        self.btn_switch_account.setToolTip("切换 SnowLuma 当前登录的 QQ 账号")
        self.btn_switch_account.clicked.connect(self._open_snowluma_switch_dialog)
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
        h_layout.addWidget(self.btn_switch_account)
        h_layout.addWidget(conn_btn_refresh)
        h_layout.addWidget(self.btn_tasks)
        h_layout.addWidget(btn_settings)
        h_layout.addWidget(self.btn_theme)
        return header

    def _build_offline_banner(self) -> QFrame:
        self.offline_banner = QFrame()
        self.offline_banner.setObjectName("OfflineBanner")
        ob_wrap = QVBoxLayout(self.offline_banner)
        ob_wrap.setContentsMargins(12, 8, 12, 8)
        ob_wrap.setSpacing(6)
        ob_layout = QHBoxLayout()
        ob_layout.setSpacing(8)
        self.offline_label = QLabel(
            "未检测到本地 SnowLuma 服务。正在自动准备 SnowLuma，或可切换至 Mock 演示模式先行体验。"
        )
        self.offline_label.setObjectName("OfflineBannerLabel")
        self.offline_label.setWordWrap(True)
        self.btn_open_webui = QPushButton("打开 SnowLuma 控制台")
        self.btn_open_webui.clicked.connect(self._open_snowluma_webui)
        self.btn_open_webui.hide()
        btn_cfg = QPushButton("配置连接")
        btn_cfg.clicked.connect(self._open_settings)
        btn_mock = QPushButton("切换 Mock 演示模式")
        btn_mock.setProperty("variant", "primary")
        btn_mock.clicked.connect(self._switch_to_mock)
        ob_layout.addWidget(self.offline_label, 1)
        ob_layout.addWidget(self.btn_open_webui)
        ob_layout.addWidget(btn_cfg)
        ob_layout.addWidget(btn_mock)
        self.snowluma_progress_bar = QProgressBar()
        self.snowluma_progress_bar.setTextVisible(False)
        self.snowluma_progress_bar.setFixedHeight(8)
        self.snowluma_progress_bar.hide()
        ob_wrap.addLayout(ob_layout)
        ob_wrap.addWidget(self.snowluma_progress_bar)
        self.offline_banner.hide()
        return self.offline_banner

    def _wire_zone_signals(self) -> None:
        self.export_zone.refresh_requested.connect(self._fetch_qq_faces)
        self.export_zone.pull_source_changed.connect(self._on_pull_source_changed)
        self.export_zone.qq_account_changed.connect(self._on_qq_account_changed)
        self.export_zone.qq_category_changed.connect(self._on_qq_category_changed)
        self.export_zone.data_root_selected.connect(self._on_data_root_selected)
        self.export_zone.rescan_accounts_requested.connect(lambda: self._scan_local_qq_accounts(auto_fetch=True))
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
        self.workspace_zone.card_size_changed.connect(
            lambda sz: self.config_store.update(workspace_card_size=sz)
        )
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
            self._apply_default_splitter_sizes()

    def _apply_default_splitter_sizes(self) -> None:
        if self._view_mode != "split":
            return
        left_min = max(1, self.export_zone.minimumSizeHint().width())
        right_min = max(1, self.upload_zone.minimumSizeHint().width())
        avail = self.splitter.width()
        if avail <= 0:
            avail = max(self.width() - 24, left_min + right_min + 480)
        center_w = max(self.workspace_zone.minimumSizeHint().width(), avail - left_min - right_min)
        self.splitter.setSizes([left_min, center_w, right_min])

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._initial_splitter_applied:
            self._initial_splitter_applied = True
            QTimer.singleShot(0, self._apply_default_splitter_sizes)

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

    def _queue_face_image(self, face: QQFaceItem) -> None:
        cached = self.media_cache.get_cached(face.emoji_id)
        if cached is not None:
            self._on_remote_image_ready(face.emoji_id, cached)
            return
        raw = RawCustomFace(emoji_id=face.emoji_id, md5=face.md5, desc=face.desc, url=face.url)
        backend = self._mock_backend if face.source_kind == "mock" else self._snowluma_backend
        task = ImageFetchRunnable(
            raw,
            backend,
            self.media_cache,
            self._image_signals,
            local_path=face.local_path,
            category=face.category,
        )
        self._image_pool.start(task)

    def _on_remote_image_ready(self, emoji_id: str, data: bytes) -> None:
        self.export_zone.set_image_bytes(emoji_id, data)
        self.workspace_zone.set_image_bytes(emoji_id, data)
        self.upload_zone.set_image_bytes(emoji_id, data)
        self._mark_pull_thumb_done(emoji_id)

    def _on_remote_image_failed(self, emoji_id: str) -> None:
        self._mark_pull_thumb_done(emoji_id)

    def _mark_pull_thumb_done(self, emoji_id: str) -> None:
        if self._closing or emoji_id not in self._pending_pull_ids:
            return
        self._pending_pull_ids.discard(emoji_id)
        total = self._pull_total_thumbs
        if not self._pending_pull_ids:
            self._pull_total_thumbs = 0
            self.export_zone.clear_pull_progress()
        elif total > 0:
            done = max(0, total - len(self._pending_pull_ids))
            self.export_zone.set_pull_progress(done, total, "正在加载表情缩略图...")

    def _startup_init(self) -> None:
        if self._closing:
            return
        cfg = self.config_store.get()
        self._check_connection(auto_fetch=(cfg.pull_source != "local_qq"))
        if cfg.pull_source != "mock":
            self._scan_local_qq_accounts(auto_fetch=(cfg.pull_source == "local_qq"))

    def _check_connection_and_load(self) -> None:
        self._check_connection(auto_fetch=(self.config_store.get().pull_source != "local_qq"))

    def _check_connection(self, auto_fetch: bool = True) -> None:
        cfg = self.config_store.get()
        if cfg.mode != "mock" and cfg.auto_start_snowluma and self._enable_snowluma_autostart:
            if self._ensure_worker is not None and self._ensure_worker.isRunning():
                return
            self.conn_dot.setStyleSheet("color: #F59E0B; font-size: 13px;")
            self.conn_label.setText("准备 SnowLuma...")
            self.btn_open_webui.hide()
            self.offline_label.setText("正在检测本地 SnowLuma 服务，未运行将自动安装并后台启动...")
            self.snowluma_progress_bar.setRange(0, 0)
            self.snowluma_progress_bar.show()
            self.offline_banner.show()

            worker = EnsureSnowLumaWorker(
                self.config_store,
                self._snowluma_backend,
                self.snowluma_manager,
                self.data_dir,
                parent=self,
            )
            self._ensure_worker = worker
            self._aux_workers.append(worker)
            worker.progress.connect(self._on_snowluma_progress)
            worker.result_ready.connect(
                lambda st, webui_up, webui_port, inst_fail: self._on_snowluma_ready(
                    st, webui_up, webui_port, inst_fail, worker, auto_fetch=auto_fetch
                )
            )
            worker.start()
            return

        self.conn_label.setText("检测中...")
        worker = ConnectionCheckWorker(self._backend(), self)
        self._aux_workers.append(worker)
        worker.result_ready.connect(lambda st: self._on_connection_checked(st, worker, auto_fetch=auto_fetch))
        worker.start()

    def _on_snowluma_progress(self, current: int, total: int, message: str) -> None:
        if self._closing:
            return
        if message:
            self.offline_label.setText(message)
        self.snowluma_progress_bar.show()
        if total <= 0:
            self.snowluma_progress_bar.setRange(0, 0)
        else:
            self.snowluma_progress_bar.setRange(0, total)
            self.snowluma_progress_bar.setValue(max(0, min(current, total)))
        self.offline_banner.show()

    def _on_snowluma_ready(
        self,
        status: ConnectionStatus,
        webui_alive: bool,
        webui_port: int,
        install_failed: bool,
        worker: object,
        auto_fetch: bool = True,
    ) -> None:
        if self._ensure_worker is worker:
            self._ensure_worker = None
        self._snowluma_webui_port = webui_port or 5099
        self.snowluma_progress_bar.hide()
        self.snowluma_progress_bar.setRange(0, 100)
        self._on_connection_checked(
            status,
            worker,
            auto_fetch=auto_fetch,
            webui_alive=webui_alive,
            install_failed=install_failed,
        )

    def _open_snowluma_webui(self) -> None:
        QDesktopServices.openUrl(QUrl(f"http://127.0.0.1:{self._snowluma_webui_port}"))

    def _on_connection_checked(
        self,
        status: ConnectionStatus,
        worker: object,
        auto_fetch: bool = True,
        webui_alive: bool = False,
        install_failed: bool = False,
    ) -> None:
        if worker in self._aux_workers:
            self._aux_workers.remove(worker)
        if self._closing:
            return
        self._connection = status
        self.export_zone.set_snowluma_account(status)
        self.upload_zone.set_target_account(status)
        if status.online:
            self.btn_open_webui.hide()
            self.snowluma_progress_bar.hide()
            if status.mode == "mock":
                self.conn_dot.setStyleSheet("color: #F59E0B; font-size: 13px;")
                self.conn_label.setText(f"Mock 演示 ({status.uin})")
            else:
                self.conn_dot.setStyleSheet("color: #10B981; font-size: 13px;")
                self.conn_label.setText(f"{status.nickname or 'QQ'} ({status.uin})")
                if status.uin and status.nickname:
                    self.nickname_cache.put(status.uin, status.nickname)
                    self.export_zone.update_account_nickname(status.uin, status.nickname)
            self.offline_banner.hide()
            if auto_fetch:
                self._fetch_qq_faces()
        else:
            cfg = self.config_store.get()
            if webui_alive:
                self.conn_dot.setStyleSheet("color: #F59E0B; font-size: 13px;")
                self.conn_label.setText("SnowLuma 已启动 · 待连 QQ")
                self.btn_open_webui.show()
                if cfg.pull_source == "snowluma":
                    self.offline_label.setText(
                        f"{status.message}。请先登录桌面 QQ，或打开 SnowLuma 控制台确认 QQ 进程已接入，然后点击顶部「重连」。"
                    )
                    self.offline_banner.show()
                else:
                    self.offline_banner.hide()
            else:
                self.conn_dot.setStyleSheet("color: #F43F5E; font-size: 13px;")
                self.conn_label.setText("未连接 SnowLuma")
                self.btn_open_webui.hide()
                if cfg.pull_source == "snowluma" or install_failed:
                    self.offline_label.setText(
                        f"未能连接到 SnowLuma ({cfg.snowluma_url})：{status.message}。"
                    )
                    self.offline_banner.show()
                else:
                    self.offline_banner.hide()

    def _switch_to_mock(self) -> None:
        if self._ensure_worker is not None and self._ensure_worker.isRunning():
            self._ensure_worker.requestInterruption()
        self.snowluma_progress_bar.hide()
        self.config_store.update(mode="mock", pull_source="mock")
        self.export_zone.set_pull_source("mock")
        self._check_connection(auto_fetch=True)
        self._show_toast("已切换到 Mock 本地演示模式")

    def _open_snowluma_switch_dialog(self) -> None:
        dlg = SnowLumaAccountSwitchDialog(
            config_store=self.config_store,
            connection=self._connection,
            local_accounts=self._local_accounts,
            webui_port=self._snowluma_webui_port,
            parent=self,
        )
        dlg.account_switched.connect(self._on_snowluma_account_switched)
        dlg.switch_to_mock_requested.connect(self._switch_to_mock)
        dlg.exec()

    def _on_snowluma_account_switched(
        self,
        status: ConnectionStatus,
        next_url: str,
        next_token: str,
        used_pw: str,
    ) -> None:
        if self._closing:
            return
        if self._ensure_worker is not None and self._ensure_worker.isRunning():
            self._ensure_worker.requestInterruption()
        self.snowluma_progress_bar.hide()
        cfg = self.config_store.get()
        patch: dict[str, object] = {
            "mode": "snowluma",
            "snowluma_url": next_url or cfg.snowluma_url,
            "access_token": next_token,
        }
        if used_pw:
            patch["snowluma_webui_password"] = used_pw
        if cfg.pull_source == "mock":
            patch["pull_source"] = "snowluma"
        updated = self.config_store.update(**patch)
        if cfg.pull_source == "mock":
            self.export_zone.set_pull_source("snowluma")
        self._on_connection_checked(
            status,
            None,
            auto_fetch=(updated.pull_source == "snowluma"),
            webui_alive=True,
        )
        who = f"{status.nickname or 'QQ'} ({status.uin})" if status.uin else "SnowLuma QQ"
        self._show_toast(f"已切换 SnowLuma 登录账号：{who}")

    def _open_settings(self) -> None:
        dlg = SettingsDialog(self.config_store.get(), self._connection, self)
        dlg.config_saved.connect(self._on_settings_saved)
        dlg.exec()

    def _on_settings_saved(self, new_cfg: AppConfig, status: ConnectionStatus) -> None:
        cur_pull = self.config_store.get().pull_source
        next_pull = "mock" if new_cfg.mode == "mock" and cur_pull == "snowluma" else cur_pull
        updated = self.config_store.update(
            mode=new_cfg.mode,
            pull_source=next_pull,
            snowluma_url=new_cfg.snowluma_url,
            access_token=new_cfg.access_token,
            auto_start_snowluma=new_cfg.auto_start_snowluma,
            auto_install_snowluma=new_cfg.auto_install_snowluma,
            snowluma_dir=new_cfg.snowluma_dir,
            default_fetch_count=new_cfg.default_fetch_count,
            default_export_dir=new_cfg.default_export_dir,
            request_delay_ms=new_cfg.request_delay_ms,
            timeout_ms=new_cfg.timeout_ms,
        )
        if next_pull != cur_pull:
            self.export_zone.set_pull_source(next_pull)
        self._on_connection_checked(status, None, auto_fetch=(next_pull != "local_qq"))
        if (
            updated.mode == "snowluma"
            and not status.online
            and updated.auto_start_snowluma
            and self._enable_snowluma_autostart
        ):
            self._check_connection(auto_fetch=(next_pull != "local_qq"))
        self._show_toast("配置已保存")

    def _scan_local_qq_accounts(self, auto_fetch: bool = False) -> None:
        if auto_fetch and self.config_store.get().pull_source == "local_qq":
            self.export_zone.set_loading(True, "正在检测已登录的 QQ 账号与本地目录...")
        cfg = self.config_store.get()
        worker = ScanLocalAccountsWorker(cfg.tencent_files_dir, self.nickname_cache, self)
        self._aux_workers.append(worker)
        worker.accounts_ready.connect(
            lambda root, accs: self._on_local_accounts_ready(root, accs, worker, auto_fetch=auto_fetch)
        )
        worker.start()

    def _on_local_accounts_ready(
        self,
        userdata_root: str,
        accounts: list[LocalQQAccount],
        worker: object,
        auto_fetch: bool = False,
    ) -> None:
        if worker in self._aux_workers:
            self._aux_workers.remove(worker)
        if self._closing:
            return
        self._userdata_root = userdata_root
        self._local_accounts = list(accounts)

        if self._connection and self._connection.online and self._connection.mode != "mock":
            for acc in self._local_accounts:
                if acc.uin == self._connection.uin and self._connection.nickname:
                    acc.nickname = self._connection.nickname
                    self.nickname_cache.put(acc.uin, self._connection.nickname)

        cfg = self.config_store.get()
        available_uins = {a.uin for a in self._local_accounts}
        selected_uin = cfg.selected_qq_uin if cfg.selected_qq_uin in available_uins else (
            self._local_accounts[0].uin if self._local_accounts else ""
        )
        selected_cat = cfg.selected_qq_category or "personal_emoji"

        self.export_zone.set_local_accounts(
            userdata_root,
            self._local_accounts,
            selected_uin=selected_uin,
            selected_category=selected_cat,
        )
        actual_cat = self.export_zone.current_qq_category() or selected_cat
        if selected_uin != cfg.selected_qq_uin or actual_cat != cfg.selected_qq_category:
            self.config_store.update(selected_qq_uin=selected_uin, selected_qq_category=actual_cat)

        if self._enable_network_lookup and self._local_accounts:
            missing_uins = [a.uin for a in self._local_accounts if not a.nickname][:12]
            if missing_uins:
                nick_worker = NicknameLookupWorker(missing_uins, self.nickname_cache, self)
                self._aux_workers.append(nick_worker)
                nick_worker.nickname_ready.connect(self._on_nickname_ready)
                nick_worker.finished.connect(
                    lambda: self._aux_workers.remove(nick_worker) if nick_worker in self._aux_workers else None
                )
                nick_worker.start()

        if auto_fetch and self.config_store.get().pull_source == "local_qq":
            if userdata_root and selected_uin and actual_cat:
                self._fetch_qq_faces()
            else:
                self.export_zone.set_loading(False)
                self._qq_faces = []
                self.export_zone.set_faces([])
                self._show_toast("未检测到本地 QQNT 数据目录，可点击「目录...」手动选择 Tencent Files")

    def _on_nickname_ready(self, uin: str, nickname: str) -> None:
        for acc in self._local_accounts:
            if acc.uin == uin:
                acc.nickname = nickname
                break
        self.export_zone.update_account_nickname(uin, nickname)

    def _on_pull_source_changed(self, source: str) -> None:
        pull_source: PullSource = source if source in ("local_qq", "snowluma", "mock") else "local_qq"  # type: ignore[assignment]
        if pull_source == "mock":
            self.config_store.update(pull_source="mock", mode="mock")
            self.offline_banner.hide()
            self._check_connection(auto_fetch=True)
            self._show_toast("拉取来源已切换为 Mock 演示")
        elif pull_source == "snowluma":
            self.config_store.update(pull_source="snowluma", mode="snowluma")
            self._check_connection(auto_fetch=True)
            self._show_toast("拉取来源已切换为 SnowLuma 云端")
        else:
            self.config_store.update(pull_source="local_qq")
            self.offline_banner.hide()
            if self._local_accounts and self._userdata_root:
                cfg = self.config_store.get()
                self.export_zone.set_local_accounts(
                    self._userdata_root,
                    self._local_accounts,
                    selected_uin=cfg.selected_qq_uin,
                    selected_category=cfg.selected_qq_category,
                )
                self._fetch_qq_faces()
            else:
                self._scan_local_qq_accounts(auto_fetch=True)

    def _on_qq_account_changed(self, uin: str) -> None:
        cat = self.export_zone.current_qq_category() or "personal_emoji"
        self.config_store.update(selected_qq_uin=uin, selected_qq_category=cat)
        if self.config_store.get().pull_source == "local_qq":
            self._fetch_qq_faces()

    def _on_qq_category_changed(self, category: str) -> None:
        self.config_store.update(selected_qq_category=category)
        if self.config_store.get().pull_source == "local_qq":
            self._fetch_qq_faces()

    def _on_data_root_selected(self, chosen_dir: str) -> None:
        self.config_store.update(tencent_files_dir=chosen_dir, selected_qq_uin="")
        self._show_toast(f"已切换 QQ 数据目录: {chosen_dir}")
        self._scan_local_qq_accounts(auto_fetch=(self.config_store.get().pull_source == "local_qq"))

    def _fetch_qq_faces(self) -> None:
        cfg = self.config_store.get()
        if cfg.pull_source == "local_qq":
            uin = self.export_zone.current_qq_uin() or cfg.selected_qq_uin
            cat = self.export_zone.current_qq_category() or cfg.selected_qq_category or "personal_emoji"
            root = self._userdata_root or cfg.tencent_files_dir
            if not root or not uin or not cat:
                self._scan_local_qq_accounts(auto_fetch=True)
                return
            self._fetch_generation += 1
            gen = self._fetch_generation
            self._pending_pull_ids.clear()
            self._pull_total_thumbs = 0
            self.export_zone.set_loading(True, f"正在从 QQ {uin} 读取本地表情...")
            worker = FetchLocalQQFacesWorker(root, uin, cat, self)
            self._aux_workers.append(worker)
            worker.progress.connect(lambda cur, tot, msg, g=gen: self._on_pull_worker_progress(cur, tot, msg, g))
            worker.faces_loaded.connect(lambda items, w=worker, g=gen: self._on_qq_faces_loaded(items, w, g))
            worker.fetch_failed.connect(lambda err, w=worker, g=gen: self._on_qq_fetch_failed(err, w, g))
            worker.start()
            return

        self._fetch_generation += 1
        gen = self._fetch_generation
        self._pending_pull_ids.clear()
        self._pull_total_thumbs = 0
        backend = self._mock_backend if cfg.pull_source == "mock" else self._snowluma_backend
        msg = "正在加载 Mock 演示表情..." if cfg.pull_source == "mock" else "正在从 SnowLuma 拉取 QQ 收藏表情..."
        self.export_zone.set_loading(True, msg)
        worker = FetchQQFacesWorker(backend, cfg.default_fetch_count, self)
        self._aux_workers.append(worker)
        worker.progress.connect(lambda cur, tot, m, g=gen: self._on_pull_worker_progress(cur, tot, m, g))
        worker.faces_loaded.connect(lambda items, w=worker, g=gen: self._on_qq_faces_loaded(items, w, g))
        worker.fetch_failed.connect(lambda err, w=worker, g=gen: self._on_qq_fetch_failed(err, w, g))
        worker.start()

    def _on_pull_worker_progress(self, current: int, total: int, message: str, generation: int) -> None:
        if self._closing or generation != self._fetch_generation:
            return
        self.export_zone.set_pull_progress(current, total, message)

    def _on_qq_faces_loaded(
        self,
        items: list[QQFaceItem],
        worker: object,
        generation: int | None = None,
    ) -> None:
        if worker in self._aux_workers:
            self._aux_workers.remove(worker)
        if self._closing:
            return
        if generation is not None and generation != self._fetch_generation:
            return
        self.export_zone.set_loading(False)
        self._qq_faces = items
        self.export_zone.set_faces(items)
        self.upload_zone.set_qq_md5s({f.md5 for f in items if f.md5})
        if self.config_store.get().pull_source == "local_qq":
            uin = self.export_zone.current_qq_uin() or self.config_store.get().selected_qq_uin
            self._show_toast(f"已从本地 QQ 账号 {uin} 读取 {len(items)} 个表情")
        else:
            self._show_toast(f"已拉取 {len(items)} 个 QQ 收藏表情")

        self._pending_pull_ids = {
            f.emoji_id for f in items if self.media_cache.get_cached(f.emoji_id) is None
        }
        self._pull_total_thumbs = len(self._pending_pull_ids)
        if self._pull_total_thumbs > 0:
            self.export_zone.set_pull_progress(0, self._pull_total_thumbs, "正在加载表情缩略图...")
        else:
            self.export_zone.clear_pull_progress()

        for face in items:
            self._queue_face_image(face)

    def _on_qq_fetch_failed(
        self,
        err: str,
        worker: object,
        generation: int | None = None,
    ) -> None:
        if worker in self._aux_workers:
            self._aux_workers.remove(worker)
        if self._closing:
            return
        if generation is not None and generation != self._fetch_generation:
            return
        self._pending_pull_ids.clear()
        self._pull_total_thumbs = 0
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

        local_faces = [f for f in faces if f.source_kind == "local_qq"]
        cloud_faces = [f for f in faces if f.source_kind != "local_qq"]
        target_faces = list(cloud_faces)
        refresh_on_done = True

        if local_faces:
            selected_uin = self.export_zone.current_qq_uin() or self.config_store.get().selected_qq_uin
            if (
                self._connection
                and self._connection.online
                and self._connection.mode == "snowluma"
                and self._connection.uin == selected_uin
            ):
                try:
                    raw_cloud = self._snowluma_backend.fetch_custom_face_details(
                        count=self.config_store.get().default_fetch_count
                    )
                    by_md5 = {r.md5.lower(): r for r in raw_cloud if r.md5}
                    for lf in local_faces:
                        matched = by_md5.get(lf.md5.lower()) if lf.md5 else None
                        if matched:
                            target_faces.append(
                                QQFaceItem(
                                    emoji_id=matched.emoji_id,
                                    md5=matched.md5,
                                    desc=matched.desc or lf.desc,
                                    url=matched.url,
                                    order_index=lf.order_index,
                                    source_kind="snowluma",
                                )
                            )
                    refresh_on_done = False
                except Exception as exc:
                    QMessageBox.warning(self, "查询云端收藏失败", f"无法从 SnowLuma 匹配云端表情 ID: {exc}")
                    return

            if not target_faces:
                QMessageBox.information(
                    self,
                    "本地 QQ 目录不支持直接云端删除",
                    f"本地 QQ 账号目录当前为只读读取模式（选中 {len(local_faces)} 项）。\n\n"
                    "如需从 QQ 收藏夹中批量删除这些表情：\n"
                    "1. 确保该 QQ 号已登录并启动 SnowLuma（当前需匹配 QQ 号 "
                    f"{selected_uin or '—'}）；\n"
                    "2. 或将来源切换为「SnowLuma 云端」后选择对应表情执行删除。",
                )
                return

        reply = QMessageBox.warning(
            self,
            "确认批量删除 QQ 收藏表情",
            f"即将从当前 QQ 账号收藏夹删除选中的 {len(target_faces)} 个表情（调用 delete_custom_face）。\n"
            "建议先使用「导出 ZIP」备份后再继续，确认执行删除吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        worker = BatchDeleteWorker(
            self._backend(), self.media_cache, self.config_store, target_faces, self
        )
        self._run_batch_worker("批量删除 QQ 收藏", worker, refresh_qq_on_done=refresh_on_done)

    def _current_export_uin(self) -> str:
        if self.config_store.get().pull_source == "local_qq":
            return self.export_zone.current_qq_uin() or self.config_store.get().selected_qq_uin
        return self._connection.uin if self._connection else ""

    def _handle_export_zip(self, faces: list[QQFaceItem]) -> None:
        if not faces or not self._ensure_no_active_job():
            return
        default_name = f"qq-memes-{time.strftime('%Y-%m-%d')}.zip"
        default_path = str(Path(self.config_store.get().default_export_dir) / default_name)
        zip_path, _ = QFileDialog.getSaveFileName(self, "保存导出 ZIP 压缩包", default_path, "ZIP 压缩包 (*.zip)")
        if not zip_path:
            return
        uin = self._current_export_uin()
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
        uin = self._current_export_uin()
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
        staged: list[StagedItem] = []
        failed_local = 0
        base_ts = time.time()
        for idx, f in enumerate(faces):
            if f.source_kind == "local_qq" and f.local_path:
                try:
                    raw = read_local_qq_emoji_bytes(f.local_path, category=f.category, convert_apng=True)
                    base_name = os.path.basename(f.local_path) or f"{f.md5[:8]}.png"
                    added_ts = (
                        os.path.getmtime(f.local_path)
                        if os.path.exists(f.local_path)
                        else base_ts + idx * 1e-3
                    )
                    staged_item = self.workspace_store.save_local_bytes(
                        file_name=base_name,
                        data=raw,
                        desc=f.desc,
                        added_at=added_ts,
                    )
                    staged.append(staged_item)
                except Exception:
                    failed_local += 1
            else:
                staged.append(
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
                        added_at=base_ts + idx * 1e-3,
                    )
                )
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
        suffix = f"（读取失败 {failed_local}）" if failed_local else ""
        self._show_toast(f"已送入 {len(staged)} 个表情到工作区{suffix}")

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

    def _ingest_files_to_staged(self, file_paths: list[str]) -> tuple[list[StagedItem], int]:
        items: list[StagedItem] = []
        failed = 0
        for p in file_paths:
            try:
                path_obj = Path(p)
                raw = path_obj.read_bytes()
                mtime = path_obj.stat().st_mtime
                items.append(self.workspace_store.save_local_bytes(os.path.basename(p), raw, added_at=mtime))
            except Exception:
                failed += 1
        return items, failed

    def _hydrate_batch_thumbnails(self, items: list[StagedItem] | list[UploadQueueItem], *, to_workspace: bool) -> None:
        for item in items:
            self._hydrate_staged_thumbnail(item, to_workspace=to_workspace)

    def _add_files_to_workspace(self, file_paths: list[str]) -> None:
        current = self.workspace_zone.items()
        existing_md5s = {x.md5 for x in current}
        staged, failed = self._ingest_files_to_staged(file_paths)
        added: list[StagedItem] = []
        for item in staged:
            if item.md5 not in existing_md5s:
                existing_md5s.add(item.md5)
                added.append(item)
        next_items = current + added
        self.workspace_zone.set_items(next_items)
        self._persist_workspace(next_items)
        self._hydrate_batch_thumbnails(added, to_workspace=True)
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
        self._hydrate_batch_thumbnails(added, to_workspace=True)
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
        staged, failed = self._ingest_files_to_staged(file_paths)
        added = [UploadQueueItem.from_staged(s, f"up:{s.id}") for s in staged]
        next_queue = self.upload_zone.items() + added
        self.upload_zone.set_items(next_queue)
        self._persist_upload_queue(next_queue)
        self._hydrate_batch_thumbnails(added, to_workspace=False)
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
        self._hydrate_batch_thumbnails(added, to_workspace=False)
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
            if face.local_path:
                try:
                    data = read_local_qq_emoji_bytes(face.local_path, category=face.category, convert_apng=False)
                except Exception:
                    data = None
            else:
                try:
                    data = self._backend().fetch_image_bytes(
                        RawCustomFace(emoji_id=face.emoji_id, md5=face.md5, desc=face.desc, url=face.url)
                    )
                except Exception:
                    data = None
        is_local = face.source_kind == "local_qq"
        title_prefix = "本地 QQ 表情" if is_local else "QQ 收藏"
        dlg = LightboxDialog(
            title=f"{title_prefix} #{face.order_index + 1}",
            image_bytes=data,
            md5=face.md5,
            desc=face.desc,
            emoji_id=face.emoji_id,
            can_edit_desc=not is_local,
            on_save_desc=(lambda new_desc: self._modify_qq_desc(face.emoji_id, new_desc)) if not is_local else None,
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
        self._closing = True
        if self._active_worker is not None and self._active_worker.isRunning():
            self._active_worker.cancel()
            self._active_worker.wait(5000)
        for worker in list(self._aux_workers):
            if hasattr(worker, "requestInterruption"):
                worker.requestInterruption()
            if hasattr(worker, "isRunning") and worker.isRunning():
                if not worker.wait(5000) and hasattr(worker, "setParent"):
                    worker.setParent(None)
        self._aux_workers.clear()
        self._image_pool.waitForDone(3000)
        self.snowluma_manager.stop()
        super().closeEvent(event)
