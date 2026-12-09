from __future__ import annotations

import io
from collections.abc import Callable

from PIL import Image
from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from app.core.image_utils import detect_image_format, format_bytes
from app.core.local_qq_scanner import is_apng_bytes
from app.core.models import AppConfig, ConnectionStatus, LocalQQAccount
from app.core.snowluma_client import CustomFaceBackend, MockFaceBackend, SnowLumaHttpBackend
from app.core.snowluma_runtime import detect_snowluma_dir, resolve_default_snowluma_install_dir
from app.core.snowluma_webui import SnowLumaAccountCandidate, detect_snowluma_webui_password_from_logs
from app.core.storage import ConfigStore
from app.core.workers import (
    ConnectionCheckWorker,
    DiscoverSnowLumaAccountsWorker,
    PausableWorker,
    SwitchSnowLumaAccountWorker,
)
from app.ui.theme import get_palette


class SettingsDialog(QDialog):
    config_saved = Signal(object, object)  # AppConfig, ConnectionStatus

    def __init__(self, config: AppConfig, connection: ConnectionStatus | None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("SnowLuma 连接与工作台配置")
        self.setMinimumWidth(520)
        self._config = config
        self._connection = connection
        self._check_worker: ConnectionCheckWorker | None = None

        root = QVBoxLayout(self)
        root.setSpacing(12)
        root.setContentsMargins(20, 18, 20, 18)

        title = QLabel("连接模式与协议配置")
        title.setObjectName("ZoneTitle")
        root.addWidget(title)

        # Mode toggle buttons
        mode_row = QHBoxLayout()
        mode_row.setSpacing(10)
        self.btn_mode_snowluma = QPushButton("连接真实 QQNT (SnowLuma)")
        self.btn_mode_snowluma.setCheckable(True)
        self.btn_mode_snowluma.setProperty("variant", "chip")
        self.btn_mode_mock = QPushButton("本地演示模式 (Mock)")
        self.btn_mode_mock.setCheckable(True)
        self.btn_mode_mock.setProperty("variant", "chip")
        mode_row.addWidget(self.btn_mode_snowluma, 1)
        mode_row.addWidget(self.btn_mode_mock, 1)
        root.addLayout(mode_row)

        self.btn_mode_snowluma.clicked.connect(lambda: self._select_mode("snowluma"))
        self.btn_mode_mock.clicked.connect(lambda: self._select_mode("mock"))

        form = QFormLayout()
        form.setSpacing(10)

        self.url_edit = QLineEdit(config.snowluma_url)
        self.url_edit.setPlaceholderText("http://127.0.0.1:3000")
        form.addRow("SnowLuma HTTP 地址：", self.url_edit)

        self.token_edit = QLineEdit(config.access_token)
        self.token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.token_edit.setPlaceholderText("Bearer Token（未配置可留空）")
        form.addRow("Access Token：", self.token_edit)

        self.auto_start_chk = QCheckBox("启动时自动检测并后台启动 SnowLuma")
        self.auto_start_chk.setChecked(config.auto_start_snowluma)
        self.auto_install_chk = QCheckBox("本地缺少 SnowLuma 时自动下载安装到 EXE 运行目录")
        self.auto_install_chk.setChecked(config.auto_install_snowluma)
        form.addRow("自动启动：", self.auto_start_chk)
        form.addRow("自动安装：", self.auto_install_chk)

        sl_dir_row = QHBoxLayout()
        self.snowluma_dir_edit = QLineEdit(config.snowluma_dir)
        self.snowluma_dir_edit.setPlaceholderText(f"留空自动探测/安装至: {resolve_default_snowluma_install_dir()}")
        btn_sl_browse = QPushButton("浏览...")
        btn_sl_browse.clicked.connect(self._browse_snowluma_dir)
        sl_dir_row.addWidget(self.snowluma_dir_edit, 1)
        sl_dir_row.addWidget(btn_sl_browse)
        form.addRow("SnowLuma 目录：", sl_dir_row)

        self.count_spin = QSpinBox()
        self.count_spin.setRange(1, 2000)
        self.count_spin.setValue(config.default_fetch_count)
        form.addRow("默认拉取上限：", self.count_spin)

        self.delay_spin = QSpinBox()
        self.delay_spin.setRange(0, 5000)
        self.delay_spin.setSuffix(" ms")
        self.delay_spin.setValue(config.request_delay_ms)
        form.addRow("批量操作间隔：", self.delay_spin)

        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(1000, 120000)
        self.timeout_spin.setSingleStep(1000)
        self.timeout_spin.setSuffix(" ms")
        self.timeout_spin.setValue(config.timeout_ms)
        form.addRow("单次请求超时：", self.timeout_spin)

        export_row = QHBoxLayout()
        self.export_dir_edit = QLineEdit(config.default_export_dir)
        btn_browse = QPushButton("浏览...")
        btn_browse.clicked.connect(self._browse_export_dir)
        export_row.addWidget(self.export_dir_edit, 1)
        export_row.addWidget(btn_browse)
        form.addRow("默认导出目录：", export_row)

        root.addLayout(form)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet("padding: 8px 10px; border-radius: 8px; font-size: 11px;")
        root.addWidget(self.status_label)

        actions = QHBoxLayout()
        self.btn_test = QPushButton("测试连接")
        self.btn_test.clicked.connect(self._run_test)
        actions.addWidget(self.btn_test)
        actions.addStretch(1)

        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        self.btn_save = QPushButton("保存并应用")
        self.btn_save.setProperty("variant", "primary")
        self.btn_save.clicked.connect(self._save)
        actions.addWidget(btn_cancel)
        actions.addWidget(self.btn_save)
        root.addLayout(actions)

        self._select_mode(config.mode)
        if connection is not None:
            self._show_status(connection)
        else:
            self.status_label.hide()

    def _select_mode(self, mode: str) -> None:
        is_mock = mode == "mock"
        self.btn_mode_mock.setChecked(is_mock)
        self.btn_mode_snowluma.setChecked(not is_mock)
        self.url_edit.setEnabled(not is_mock)
        self.token_edit.setEnabled(not is_mock)
        self.auto_start_chk.setEnabled(not is_mock)
        self.auto_install_chk.setEnabled(not is_mock)
        self.snowluma_dir_edit.setEnabled(not is_mock)

    def _browse_export_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "选择默认导出目录", self.export_dir_edit.text())
        if chosen:
            self.export_dir_edit.setText(chosen)

    def _browse_snowluma_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            "选择 SnowLuma 安装目录（包含 index.mjs）",
            self.snowluma_dir_edit.text() or str(resolve_default_snowluma_install_dir()),
        )
        if chosen:
            self.snowluma_dir_edit.setText(chosen)

    def _draft_config(self) -> AppConfig:
        mode = "mock" if self.btn_mode_mock.isChecked() else "snowluma"
        return AppConfig(
            mode=mode,
            pull_source=self._config.pull_source,
            tencent_files_dir=self._config.tencent_files_dir,
            selected_qq_uin=self._config.selected_qq_uin,
            selected_qq_category=self._config.selected_qq_category,
            snowluma_url=self.url_edit.text().strip().rstrip("/") or "http://127.0.0.1:3000",
            access_token=self.token_edit.text(),
            auto_start_snowluma=self.auto_start_chk.isChecked(),
            auto_install_snowluma=self.auto_install_chk.isChecked(),
            snowluma_dir=self.snowluma_dir_edit.text().strip(),
            default_fetch_count=self.count_spin.value(),
            default_export_dir=self.export_dir_edit.text().strip(),
            request_delay_ms=self.delay_spin.value(),
            timeout_ms=self.timeout_spin.value(),
            theme=self._config.theme,
        )

    def _show_status(self, status: ConnectionStatus) -> None:
        self._connection = status
        self.status_label.show()
        if status.online:
            self.status_label.setText(f"✓ 已连接 · {status.nickname or 'QQ'} ({status.uin})\n{status.message}")
            self.status_label.setStyleSheet(
                "padding: 8px 10px; border-radius: 8px; font-size: 11px; "
                "background-color: rgba(16, 185, 129, 0.14); color: #10B981; "
                "border: 1px solid rgba(16, 185, 129, 0.35);"
            )
        else:
            self.status_label.setText(f"✕ 连接不可用\n{status.message}")
            self.status_label.setStyleSheet(
                "padding: 8px 10px; border-radius: 8px; font-size: 11px; "
                "background-color: rgba(244, 63, 94, 0.14); color: #FB7185; "
                "border: 1px solid rgba(244, 63, 94, 0.35);"
            )

    def _run_test(self) -> None:
        draft = self._draft_config()
        backend: CustomFaceBackend = (
            MockFaceBackend(seed_samples=True)
            if draft.mode == "mock"
            else SnowLumaHttpBackend(lambda: draft)
        )
        self.btn_test.setEnabled(False)
        self.btn_test.setText("检测中...")
        self._check_worker = ConnectionCheckWorker(backend, self)
        self._check_worker.result_ready.connect(self._on_test_done)
        self._check_worker.start()

    def _on_test_done(self, status: ConnectionStatus) -> None:
        self.btn_test.setEnabled(True)
        self.btn_test.setText("测试连接")
        self._show_status(status)

    def _save(self) -> None:
        draft = self._draft_config()
        backend: CustomFaceBackend = (
            MockFaceBackend(seed_samples=True)
            if draft.mode == "mock"
            else SnowLumaHttpBackend(lambda: draft)
        )
        self.btn_save.setEnabled(False)
        self._check_worker = ConnectionCheckWorker(backend, self)
        self._check_worker.result_ready.connect(lambda st: self._finish_save(draft, st))
        self._check_worker.start()

    def _finish_save(self, draft: AppConfig, status: ConnectionStatus) -> None:
        self.btn_save.setEnabled(True)
        self.config_saved.emit(draft, status)
        self.accept()


class PillowAnimPlayer:
    """Safe animated GIF/APNG/WebP player backed by Pillow frames + QTimer."""

    def __init__(self, label: QLabel, target_size: QSize, parent=None) -> None:
        self._label = label
        self._target = target_size
        self._frames: list[tuple[QPixmap, int]] = []
        self._index = 0
        self._timer = QTimer(parent)
        self._timer.timeout.connect(self._next)

    def load(self, data: bytes) -> bool:
        self.stop()
        try:
            with Image.open(io.BytesIO(data)) as im:
                n_frames = int(getattr(im, "n_frames", 1))
                if n_frames <= 1:
                    return False
                frames: list[tuple[QPixmap, int]] = []
                for idx in range(n_frames):
                    im.seek(idx)
                    rgba = im.convert("RGBA")
                    raw = rgba.tobytes("raw", "RGBA")
                    qimg = QImage(
                        raw, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888
                    ).copy()
                    pix = QPixmap.fromImage(qimg).scaled(
                        self._target,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    dur = max(int(im.info.get("duration", 80) or 80), 20)
                    frames.append((pix, dur))
                self._frames = frames
                return bool(self._frames)
        except Exception:
            return False

    def start(self) -> None:
        if not self._frames:
            return
        self._index = 0
        self._label.setPixmap(self._frames[0][0])
        self._timer.start(self._frames[0][1])

    def stop(self) -> None:
        self._timer.stop()
        self._frames.clear()
        self._index = 0

    def _next(self) -> None:
        if not self._frames:
            return
        self._index = (self._index + 1) % len(self._frames)
        pix, dur = self._frames[self._index]
        self._label.setPixmap(pix)
        self._timer.start(dur)


class LightboxDialog(QDialog):
    def __init__(
        self,
        title: str,
        image_bytes: bytes | None,
        md5: str,
        desc: str,
        emoji_id: str = "",
        can_edit_desc: bool = True,
        on_save_desc: Callable[[str], None] | None = None,
        dark: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(460)
        self._on_save_desc = on_save_desc
        self._anim_player: PillowAnimPlayer | None = None

        palette = get_palette(dark)
        root = QVBoxLayout(self)
        root.setSpacing(12)
        root.setContentsMargins(18, 16, 18, 16)

        preview_frame = QFrame()
        preview_frame.setMinimumHeight(250)
        preview_frame.setStyleSheet(
            f"background-color: {palette.sub_bg}; border: 1px solid {palette.border}; border-radius: 12px;"
        )
        pf_layout = QVBoxLayout(preview_frame)
        self.image_label = QLabel("无法加载图片")
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pf_layout.addWidget(self.image_label)
        root.addWidget(preview_frame)

        if image_bytes:
            fmt = detect_image_format(image_bytes)
            apng = fmt.ext == "png" and is_apng_bytes(image_bytes)
            player = PillowAnimPlayer(self.image_label, QSize(260, 240), self)
            if (fmt.ext in ("gif", "webp") or apng) and player.load(image_bytes):
                self._anim_player = player
                self._anim_player.start()
            else:
                pix = QPixmap()
                if pix.loadFromData(image_bytes):
                    scaled = pix.scaled(
                        QSize(260, 240),
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    self.image_label.setPixmap(scaled)

            fmt_label = "APNG" if apng else fmt.ext.upper()
            meta_text = f"格式：{fmt_label}  |  大小：{format_bytes(len(image_bytes))}"
        else:
            meta_text = "图片尚未加载"

        meta_lbl = QLabel(meta_text)
        meta_lbl.setObjectName("MutedLabel")
        root.addWidget(meta_lbl)

        # Remark editor
        desc_row = QHBoxLayout()
        self.desc_edit = QLineEdit(desc)
        self.desc_edit.setPlaceholderText("输入表情备注（用于检索或分类）")
        self.desc_edit.setReadOnly(not can_edit_desc)
        desc_row.addWidget(self.desc_edit, 1)
        if can_edit_desc and on_save_desc is not None:
            btn_save = QPushButton("保存备注")
            btn_save.setProperty("variant", "primary")
            btn_save.clicked.connect(self._handle_save)
            desc_row.addWidget(btn_save)
        root.addLayout(desc_row)

        # ID / MD5 copy rows
        if md5:
            root.addLayout(self._make_copy_row("MD5", md5))
        if emoji_id:
            root.addLayout(self._make_copy_row("emoji_id", emoji_id))

        close_row = QHBoxLayout()
        close_row.addStretch(1)
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.accept)
        close_row.addWidget(btn_close)
        root.addLayout(close_row)

    def _make_copy_row(self, label: str, value: str) -> QHBoxLayout:
        row = QHBoxLayout()
        lbl = QLabel(f"{label}: {value}")
        lbl.setObjectName("MutedLabel")
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        btn = QPushButton("复制")
        btn.setFixedWidth(64)
        btn.clicked.connect(lambda: self._copy(btn, value))
        row.addWidget(lbl, 1)
        row.addWidget(btn)
        return row

    def _copy(self, btn: QPushButton, value: str) -> None:
        QApplication.clipboard().setText(value)
        btn.setText("已复制")

    def _handle_save(self) -> None:
        if self._on_save_desc:
            self._on_save_desc(self.desc_edit.text().strip())
            self.accept()


class ExportOptionsDialog(QDialog):
    def __init__(self, default_dir: str, count_label: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("导出到本地文件夹")
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(18, 16, 18, 16)

        info = QLabel(f"将导出 {count_label} 到本机目录，并自动生成 manifest.json 元数据清单。")
        info.setObjectName("MutedLabel")
        layout.addWidget(info)

        dir_row = QHBoxLayout()
        self.dir_edit = QLineEdit(default_dir)
        btn_browse = QPushButton("选择目录...")
        btn_browse.clicked.connect(self._browse)
        dir_row.addWidget(self.dir_edit, 1)
        dir_row.addWidget(btn_browse)
        layout.addLayout(dir_row)

        self.prefix_chk = QCheckBox("在文件名前添加序号前缀（如 001_备注_md5.gif）")
        self.prefix_chk.setChecked(True)
        layout.addWidget(self.prefix_chk)

        btns = QHBoxLayout()
        btns.addStretch(1)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QPushButton("开始导出")
        btn_ok.setProperty("variant", "primary")
        btn_ok.clicked.connect(self.accept)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_ok)
        layout.addLayout(btns)

    def _browse(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "选择导出目录", self.dir_edit.text())
        if chosen:
            self.dir_edit.setText(chosen)

    def selected_dir(self) -> str:
        return self.dir_edit.text().strip()

    def include_prefix(self) -> bool:
        return self.prefix_chk.isChecked()


class TaskDockPanel(QFrame):
    close_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("TaskDock")
        self._worker: PausableWorker | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        top = QHBoxLayout()
        self.title_label = QLabel("任务监控与执行日志")
        self.title_label.setObjectName("ZoneTitle")
        self.status_label = QLabel("空闲")
        self.status_label.setObjectName("MutedLabel")
        top.addWidget(self.title_label)
        top.addWidget(self.status_label, 1)

        self.btn_pause = QPushButton("暂停")
        self.btn_pause.setEnabled(False)
        self.btn_pause.clicked.connect(self._toggle_pause)
        self.btn_cancel = QPushButton("取消任务")
        self.btn_cancel.setProperty("variant", "danger")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self._cancel_worker)
        btn_hide = QPushButton("收起")
        btn_hide.clicked.connect(self.close_requested.emit)
        top.addWidget(self.btn_pause)
        top.addWidget(self.btn_cancel)
        top.addWidget(btn_hide)
        root.addLayout(top)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        root.addWidget(self.progress)

        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumHeight(130)
        self.log_box.setStyleSheet("font-family: Consolas, 'Microsoft YaHei UI'; font-size: 11px;")
        root.addWidget(self.log_box)

    def attach_worker(self, title: str, worker: PausableWorker) -> None:
        self._worker = worker
        self.title_label.setText(title)
        self.status_label.setText("准备中...")
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.btn_pause.setEnabled(True)
        self.btn_pause.setText("暂停")
        self.btn_cancel.setEnabled(True)
        worker.progress.connect(self._on_progress)
        worker.log_message.connect(self._on_log)
        worker.finished_summary.connect(self._on_finished)

    def append_log(self, level: str, text: str) -> None:
        tag = {"info": "[INFO]", "warn": "[WARN]", "error": "[ERR]"}.get(level, "[INFO]")
        self.log_box.appendPlainText(f"{tag} {text}")

    def _on_progress(self, completed: int, total: int, label: str) -> None:
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(completed)
        self.status_label.setText(f"{completed}/{total} · {label}")

    def _on_log(self, level: str, text: str) -> None:
        self.append_log(level, text)

    def _on_finished(self, ok: bool, summary: str, _meta: dict) -> None:
        self.btn_pause.setEnabled(False)
        self.btn_pause.setText("暂停")
        self.btn_cancel.setEnabled(False)
        self.status_label.setText(summary)
        self.append_log("info" if ok else "warn", summary)
        self._worker = None

    def _toggle_pause(self) -> None:
        if not self._worker:
            return
        if self._worker.is_paused:
            self._worker.resume()
            self.btn_pause.setText("暂停")
        else:
            self._worker.pause()
            self.btn_pause.setText("继续")

    def _cancel_worker(self) -> None:
        if self._worker:
            self._worker.cancel()


class SnowLumaAccountSwitchDialog(QDialog):
    # status, snowluma_url, access_token, used_webui_password
    account_switched = Signal(object, str, str, str)
    switch_to_mock_requested = Signal()

    def __init__(
        self,
        config_store: ConfigStore,
        connection: ConnectionStatus | None,
        local_accounts: list[LocalQQAccount] | None = None,
        webui_port: int = 5099,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("SnowLuma 换号 · 切换登录 QQ")
        self.setMinimumWidth(560)
        self._config_store = config_store
        self._connection = connection
        self._local_accounts = list(local_accounts or [])
        self._webui_port = webui_port or 5099
        self._discover_worker: DiscoverSnowLumaAccountsWorker | None = None
        self._switch_worker: SwitchSnowLumaAccountWorker | None = None
        self._candidates: list[SnowLumaAccountCandidate] = []

        cfg = self._config_store.get()
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(10)

        title = QLabel("切换 SnowLuma 登录 QQ 账号")
        title.setObjectName("ZoneTitle")
        root.addWidget(title)

        sub = QLabel(
            "切换后，顶部已登录账号及「上传区」默认导入目标将同步变更。\n"
            "• 若仅登录一个 QQ，可在桌面端换号后点击「重新检测当前连接」；\n"
            "• 若电脑同时多开了多个 QQ，可直接选中目标 QQ 一键注入并切换到其独立端口。"
        )
        sub.setObjectName("MutedLabel")
        sub.setWordWrap(True)
        root.addWidget(sub)

        cur_card = QFrame()
        cur_card.setObjectName("ZoneSubBar")
        cc_layout = QHBoxLayout(cur_card)
        cc_layout.setContentsMargins(12, 8, 12, 8)
        self.current_label = QLabel(self._format_current_summary(cfg, connection))
        self.current_label.setWordWrap(True)
        cc_layout.addWidget(self.current_label)
        root.addWidget(cur_card)

        list_header = QHBoxLayout()
        list_lbl = QLabel("可用 QQ 账号（已接入 / 运行中进程 / 本机历史账号）")
        list_lbl.setStyleSheet("font-weight: 600;")
        self.btn_refresh = QPushButton("刷新检测")
        self.btn_refresh.clicked.connect(self._start_discovery)
        list_header.addWidget(list_lbl, 1)
        list_header.addWidget(self.btn_refresh)
        root.addLayout(list_header)

        self.account_list = QListWidget()
        self.account_list.setMinimumHeight(180)
        self.account_list.currentItemChanged.connect(self._on_list_selection_changed)
        self.account_list.itemDoubleClicked.connect(lambda _item: self._trigger_switch_selected())
        root.addWidget(self.account_list)

        initial_pw = cfg.snowluma_webui_password.strip()
        if not initial_pw:
            initial_pw = detect_snowluma_webui_password_from_logs(
                data_dir=self._config_store.data_dir,
                snowluma_dir=detect_snowluma_dir(cfg.snowluma_dir),
            )
            if initial_pw:
                cfg = self._config_store.update(snowluma_webui_password=initial_pw)

        form = QFormLayout()
        form.setSpacing(8)
        self.edit_target_uin = QLineEdit()
        self.edit_target_uin.setPlaceholderText("从上方选择，或手动输入目标 QQ 号（留空则重新检测当前连接）")
        pw_row = QHBoxLayout()
        pw_row.setSpacing(6)
        self.edit_webui_pw = QLineEdit(initial_pw)
        self.edit_webui_pw.setEchoMode(QLineEdit.EchoMode.Password)
        self.edit_webui_pw.setPlaceholderText("已自动从托管配置或 SnowLuma 日志填充（也可手动修改）")
        self.btn_toggle_pw = QPushButton("显示")
        self.btn_toggle_pw.setCheckable(True)
        self.btn_toggle_pw.setProperty("variant", "chip")
        self.btn_toggle_pw.toggled.connect(
            lambda checked: (
                self.edit_webui_pw.setEchoMode(
                    QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
                ),
                self.btn_toggle_pw.setText("隐藏" if checked else "显示"),
            )
        )
        pw_row.addWidget(self.edit_webui_pw, 1)
        pw_row.addWidget(self.btn_toggle_pw)
        form.addRow("目标 QQ 号", self.edit_target_uin)
        form.addRow("WebUI 管理密码", pw_row)
        root.addLayout(form)

        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(6)
        self.progress_bar.hide()
        root.addWidget(self.progress_bar)

        self.status_label = QLabel("")
        self.status_label.setObjectName("MutedLabel")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.btn_recheck = QPushButton("重新检测当前连接")
        self.btn_recheck.clicked.connect(lambda: self._start_switch("", None))
        self.btn_open_webui = QPushButton("打开 WebUI 控制台")
        self.btn_open_webui.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(f"http://127.0.0.1:{self._webui_port}"))
        )
        btn_row.addWidget(self.btn_recheck)
        btn_row.addWidget(self.btn_open_webui)
        if cfg.mode != "mock":
            self.btn_mock = QPushButton("切换 Mock 演示")
            self.btn_mock.clicked.connect(self._switch_to_mock)
            btn_row.addWidget(self.btn_mock)
        btn_row.addStretch(1)

        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.reject)
        self.btn_switch = QPushButton("切换到选中 QQ")
        self.btn_switch.setProperty("variant", "primary")
        self.btn_switch.clicked.connect(self._trigger_switch_selected)
        btn_row.addWidget(btn_close)
        btn_row.addWidget(self.btn_switch)
        root.addLayout(btn_row)

        QTimer.singleShot(0, self._start_discovery)

    @staticmethod
    def _format_current_summary(cfg: AppConfig, conn: ConnectionStatus | None) -> str:
        if conn and conn.online:
            if conn.mode == "mock":
                return f"当前已登录账号：Mock 本地演示 ({conn.uin})"
            who = f"{conn.nickname} ({conn.uin})" if conn.nickname else conn.uin
            return f"当前已登录账号：{who} · 服务地址 {cfg.snowluma_url}"
        return f"当前未接入已登录 QQ（默认地址 {cfg.snowluma_url}）"

    def _set_busy(self, busy: bool, note: str = "") -> None:
        self.btn_refresh.setEnabled(not busy)
        self.btn_recheck.setEnabled(not busy)
        self.btn_switch.setEnabled(not busy)
        if busy:
            self.progress_bar.setRange(0, 0)
            self.progress_bar.show()
        else:
            self.progress_bar.hide()
        if note:
            self.status_label.setText(note)

    def _start_discovery(self) -> None:
        if self._discover_worker is not None and self._discover_worker.isRunning():
            return
        self._set_busy(True, "正在探测 SnowLuma 在线账号、QQ 进程与本机登录记录...")
        worker = DiscoverSnowLumaAccountsWorker(
            config_store=self._config_store,
            current_connection=self._connection,
            local_accounts=self._local_accounts,
            webui_port=self._webui_port,
            webui_password=self.edit_webui_pw.text().strip(),
            parent=self,
        )
        self._discover_worker = worker
        worker.accounts_ready.connect(self._on_discovery_ready)
        worker.start()

    def _on_discovery_ready(self, candidates: list, webui_auth: bool, hint: str, resolved_pw: str = "") -> None:
        self._discover_worker = None
        self._set_busy(False)
        if resolved_pw and resolved_pw != self.edit_webui_pw.text().strip():
            self.edit_webui_pw.setText(resolved_pw)
        self._candidates = list(candidates)
        self.account_list.clear()

        selected_row = 0
        for idx, cand in enumerate(self._candidates):
            tags: list[str] = []
            if cand.is_current:
                tags.append("当前已登录")
            if cand.snowluma_connected:
                tags.append("SnowLuma 已接入")
            elif cand.process_running:
                tags.append(f"QQ 运行中·待接入 PID={cand.process_pid or '?'}")
            if cand.has_onebot_config:
                tags.append("有 OneBot 配置")
            if cand.local_detected:
                tags.append("本机已登录")

            name_part = f"{cand.nickname} ({cand.uin})" if cand.nickname else cand.uin
            tag_part = " | ".join(tags)
            endpoint_part = f" · {cand.http_url}" if cand.http_url else ""
            item = QListWidgetItem(f"{name_part}   [{tag_part}]{endpoint_part}")
            item.setData(Qt.ItemDataRole.UserRole, cand)
            self.account_list.addItem(item)
            if not cand.is_current and selected_row == 0 and idx > 0:
                selected_row = idx

        if self._candidates:
            self.account_list.setCurrentRow(selected_row)
            if webui_auth:
                self.status_label.setText(
                    f"已自动登录 SnowLuma WebUI（管理密码已填充），共发现 {len(self._candidates)} 个可用账号。"
                )
            else:
                self.status_label.setText(hint or f"共发现 {len(self._candidates)} 个候选 QQ 账号。")
        else:
            self.status_label.setText(
                hint or "暂未探测到可切换的 QQ 账号。请先在电脑上登录 QQ，或直接输入目标 QQ 号切换。"
            )

    def _on_list_selection_changed(self, current: QListWidgetItem | None, _prev: QListWidgetItem | None) -> None:
        if current is None:
            return
        cand = current.data(Qt.ItemDataRole.UserRole)
        if isinstance(cand, SnowLumaAccountCandidate):
            self.edit_target_uin.setText(cand.uin)

    def _selected_pid_for_uin(self, uin: str) -> int | None:
        for cand in self._candidates:
            if cand.uin == uin and cand.process_pid is not None:
                return cand.process_pid
        return None

    def _trigger_switch_selected(self) -> None:
        target_uin = self.edit_target_uin.text().strip()
        if not target_uin and self.account_list.currentItem() is not None:
            cand = self.account_list.currentItem().data(Qt.ItemDataRole.UserRole)
            if isinstance(cand, SnowLumaAccountCandidate):
                target_uin = cand.uin
        self._start_switch(target_uin, self._selected_pid_for_uin(target_uin))

    def _start_switch(self, target_uin: str, target_pid: int | None) -> None:
        if self._switch_worker is not None and self._switch_worker.isRunning():
            return
        self._set_busy(
            True,
            f"正在切换到 QQ {target_uin}..." if target_uin else "正在重新检测当前 SnowLuma QQ 连接...",
        )
        worker = SwitchSnowLumaAccountWorker(
            config_store=self._config_store,
            target_uin=target_uin,
            target_pid=target_pid,
            webui_password=self.edit_webui_pw.text().strip(),
            webui_port=self._webui_port,
            parent=self,
        )
        self._switch_worker = worker
        worker.progress_note.connect(lambda msg: self.status_label.setText(msg))
        worker.switch_finished.connect(self._on_switch_finished)
        worker.start()

    def _on_switch_finished(
        self,
        ok: bool,
        message: str,
        next_url: str,
        next_token: str,
        status: ConnectionStatus,
        used_pw: str,
    ) -> None:
        self._switch_worker = None
        self._set_busy(False, message)
        if ok:
            self._connection = status
            self.current_label.setText(self._format_current_summary(self._config_store.get(), status))
            self.account_switched.emit(status, next_url, next_token, used_pw)
            self.accept()
        else:
            self.status_label.setStyleSheet("color: #F59E0B; font-size: 12px;")

    def _switch_to_mock(self) -> None:
        self.switch_to_mock_requested.emit()
        self.accept()

    def closeEvent(self, event) -> None:
        for w in (self._discover_worker, self._switch_worker):
            if w is not None and w.isRunning():
                w.requestInterruption()
                w.wait(2000)
        super().closeEvent(event)
