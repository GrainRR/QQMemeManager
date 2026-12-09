from __future__ import annotations

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QLinearGradient, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.core.app_updater import (
    APP_DESCRIPTION,
    APP_NAME,
    APP_VERSION,
    AUTHOR_NAME,
    GITHUB_HOME_URL,
    GITHUB_ISSUES_URL,
    GITHUB_RELEASES_URL,
    GITHUB_REPO_URL,
    AppUpdateInfo,
    is_frozen_executable,
    schedule_exe_self_replace_and_restart,
)
from app.core.workers import CheckAppUpdateWorker, DownloadAppUpdateWorker
from app.ui.theme import build_app_icon


def _build_author_badge(initials: str = "GR", size: int = 56) -> QPixmap:
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor("#38BDF8"))
    grad.setColorAt(0.55, QColor("#6366F1"))
    grad.setColorAt(1.0, QColor("#8B5CF6"))

    path = QPainterPath()
    path.addEllipse(2, 2, size - 4, size - 4)
    painter.fillPath(path, grad)

    painter.setPen(QColor("#FFFFFF"))
    font = QFont("Segoe UI", int(size * 0.34), QFont.Weight.Bold)
    painter.setFont(font)
    painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, initials)
    painter.end()
    return pix


class AboutPageWidget(QScrollArea):
    """「关于本项目」页面：顶部突出版本检查与更新，下方展示程序与作者 GrainRR 信息。"""

    restart_for_update_requested = Signal()

    def __init__(self, data_dir, parent=None) -> None:
        super().__init__(parent)
        self._data_dir = data_dir
        self._auto_checked = False
        self._latest_info: AppUpdateInfo | None = None
        self._check_worker: CheckAppUpdateWorker | None = None
        self._download_worker: DownloadAppUpdateWorker | None = None

        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)

        container = QWidget()
        outer = QVBoxLayout(container)
        outer.setContentsMargins(24, 20, 24, 24)
        outer.setSpacing(16)
        outer.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)

        wrap = QWidget()
        wrap.setMaximumWidth(860)
        wrap.setMinimumWidth(620)
        col = QVBoxLayout(wrap)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(16)

        # ── 1. Topmost Prominent Update Card ──────────────────────────────────
        update_card = QFrame()
        update_card.setObjectName("UpdateHeroCard")
        u_layout = QVBoxLayout(update_card)
        u_layout.setContentsMargins(20, 16, 20, 16)
        u_layout.setSpacing(10)

        u_top = QHBoxLayout()
        u_top.setSpacing(10)
        upd_title = QLabel("软件更新与版本检测")
        upd_title.setObjectName("AboutCardTitle")
        self.cur_ver_pill = QLabel(f"当前版本 v{APP_VERSION}")
        self.cur_ver_pill.setObjectName("VersionPill")
        self.update_state_badge = QLabel("未检查")
        self.update_state_badge.setObjectName("VersionPill")

        self.btn_check_update = QPushButton("立即检查更新")
        self.btn_check_update.setProperty("variant", "primary")
        self.btn_check_update.clicked.connect(self.check_for_updates)

        self.btn_download_update = QPushButton("下载并更新")
        self.btn_download_update.setProperty("variant", "indigo")
        self.btn_download_update.setEnabled(False)
        self.btn_download_update.clicked.connect(self._start_download_update)

        btn_open_rel = QPushButton("查看 Releases")
        btn_open_rel.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(GITHUB_RELEASES_URL)))

        u_top.addWidget(upd_title)
        u_top.addWidget(self.cur_ver_pill)
        u_top.addWidget(self.update_state_badge)
        u_top.addStretch(1)
        u_top.addWidget(self.btn_check_update)
        u_top.addWidget(self.btn_download_update)
        u_top.addWidget(btn_open_rel)
        u_layout.addLayout(u_top)

        self.update_status_label = QLabel(
            "建议保持最新版本，以获取最新的 QQNT 协议兼容与功能修复。点击「立即检查更新」即可连接 GitHub 检测。"
        )
        self.update_status_label.setObjectName("MutedLabel")
        self.update_status_label.setWordWrap(True)
        u_layout.addWidget(self.update_status_label)

        self.update_progress_bar = QProgressBar()
        self.update_progress_bar.setTextVisible(False)
        self.update_progress_bar.setFixedHeight(8)
        self.update_progress_bar.hide()
        u_layout.addWidget(self.update_progress_bar)

        self.release_notes_view = QPlainTextEdit()
        self.release_notes_view.setReadOnly(True)
        self.release_notes_view.setMaximumHeight(110)
        self.release_notes_view.hide()
        u_layout.addWidget(self.release_notes_view)

        col.addWidget(update_card)

        # ── 2. About Program Card (inspired by reference card style) ─────────
        about_sec = QLabel("关于本程序")
        about_sec.setObjectName("AboutSectionLabel")
        col.addWidget(about_sec)

        app_card = QFrame()
        app_card.setObjectName("ZonePanel")
        app_card_layout = QHBoxLayout(app_card)
        app_card_layout.setContentsMargins(20, 18, 20, 18)
        app_card_layout.setSpacing(18)

        app_icon = QLabel()
        app_icon.setPixmap(build_app_icon().pixmap(68, 68))
        app_icon.setFixedSize(68, 68)
        app_card_layout.addWidget(app_icon, 0, Qt.AlignmentFlag.AlignTop)

        app_info_col = QVBoxLayout()
        app_info_col.setSpacing(6)
        app_heading = QLabel(f"{APP_NAME} · QQNT 表情包管理工具")
        app_heading.setObjectName("AboutHeroTitle")
        app_meta = QLabel(
            f"版本 v{APP_VERSION}  |  技术栈：Python + PySide6 (Qt 6) + SnowLuma OneBot v11"
        )
        app_meta.setObjectName("MutedLabel")
        app_desc = QLabel(APP_DESCRIPTION)
        app_desc.setWordWrap(True)

        app_links = QHBoxLayout()
        app_links.setSpacing(8)
        btn_repo = QPushButton("开源地址 · GitHub")
        btn_repo.setProperty("variant", "primary")
        btn_repo.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(GITHUB_REPO_URL)))
        btn_releases = QPushButton("历史发行版")
        btn_releases.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(GITHUB_RELEASES_URL)))
        btn_issues = QPushButton("反馈 Bug / 建议")
        btn_issues.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(GITHUB_ISSUES_URL)))
        app_links.addWidget(btn_repo)
        app_links.addWidget(btn_releases)
        app_links.addWidget(btn_issues)
        app_links.addStretch(1)

        app_info_col.addWidget(app_heading)
        app_info_col.addWidget(app_meta)
        app_info_col.addWidget(app_desc)
        app_info_col.addLayout(app_links)
        app_card_layout.addLayout(app_info_col, 1)
        col.addWidget(app_card)

        # ── 3. Author Info Card ──────────────────────────────────────────────
        author_sec = QLabel("作者信息")
        author_sec.setObjectName("AboutSectionLabel")
        col.addWidget(author_sec)

        author_card = QFrame()
        author_card.setObjectName("ZonePanel")
        author_layout = QHBoxLayout(author_card)
        author_layout.setContentsMargins(20, 18, 20, 18)
        author_layout.setSpacing(18)

        avatar_lbl = QLabel()
        avatar_lbl.setPixmap(_build_author_badge("GR", 58))
        avatar_lbl.setFixedSize(58, 58)
        author_layout.addWidget(avatar_lbl, 0, Qt.AlignmentFlag.AlignTop)

        author_col = QVBoxLayout()
        author_col.setSpacing(6)
        author_name = QLabel(AUTHOR_NAME)
        author_name.setObjectName("AboutAuthorTitle")
        author_bio = QLabel(
            f"GitHub 主页：{GITHUB_HOME_URL}\n"
            f"项目仓库：{GITHUB_REPO_URL}\n"
            "致谢：SnowLuma（OneBot / WebUI 桥接） · QQFavoriteExtract（本地目录解析思路）"
        )
        author_bio.setWordWrap(True)
        author_bio.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        author_btns = QHBoxLayout()
        author_btns.setSpacing(8)
        btn_gh_home = QPushButton("GitHub 主页")
        btn_gh_home.setProperty("variant", "chip")
        btn_gh_home.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(GITHUB_HOME_URL)))
        btn_gh_repo = QPushButton("项目仓库")
        btn_gh_repo.setProperty("variant", "chip")
        btn_gh_repo.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(GITHUB_REPO_URL)))
        btn_snowluma = QPushButton("SnowLuma")
        btn_snowluma.setProperty("variant", "chip")
        btn_snowluma.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://github.com/TomyJan/SnowLuma")))
        btn_qqfe = QPushButton("QQFavoriteExtract")
        btn_qqfe.setProperty("variant", "chip")
        btn_qqfe.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://github.com/VanillaNahida/QQFavoriteExtract"))
        )
        author_btns.addWidget(btn_gh_home)
        author_btns.addWidget(btn_gh_repo)
        author_btns.addWidget(btn_snowluma)
        author_btns.addWidget(btn_qqfe)
        author_btns.addStretch(1)

        author_col.addWidget(author_name)
        author_col.addWidget(author_bio)
        author_col.addLayout(author_btns)
        author_layout.addLayout(author_col, 1)
        col.addWidget(author_card)

        outer.addWidget(wrap)
        self.setWidget(container)

    def trigger_auto_check_once(self) -> None:
        if self._auto_checked:
            return
        self._auto_checked = True
        self.check_for_updates()

    def check_for_updates(self) -> None:
        if (self._check_worker is not None and self._check_worker.isRunning()) or (
            self._download_worker is not None and self._download_worker.isRunning()
        ):
            return
        self.btn_check_update.setEnabled(False)
        self.btn_download_update.setEnabled(False)
        self.update_state_badge.setText("检查中...")
        self.update_status_label.setText("正在连接 GitHub 查询最新发行版，请稍候...")
        self.update_progress_bar.setRange(0, 0)
        self.update_progress_bar.show()

        worker = CheckAppUpdateWorker(self)
        self._check_worker = worker
        worker.check_finished.connect(self._on_check_finished)
        worker.start()

    def _on_check_finished(self, ok: bool, info_or_err: object) -> None:
        self._check_worker = None
        self.btn_check_update.setEnabled(True)
        self.update_progress_bar.hide()
        self.update_progress_bar.setRange(0, 100)

        if not ok or not isinstance(info_or_err, AppUpdateInfo):
            self.update_state_badge.setObjectName("VersionPill")
            self.update_state_badge.setText("检查失败")
            self._refresh_style(self.update_state_badge)
            self.update_status_label.setText(f"检查更新失败：{info_or_err}（可点击重试或直接前往 Releases 页面）")
            return

        self._latest_info = info_or_err
        if info_or_err.release_notes:
            self.release_notes_view.setPlainText(info_or_err.release_notes)
            self.release_notes_view.show()
        else:
            self.release_notes_view.hide()

        if info_or_err.has_update:
            self.update_state_badge.setObjectName("UpdateBadgeNew")
            self.update_state_badge.setText(f"发现新版本 v{info_or_err.latest_version}")
            self._refresh_style(self.update_state_badge)
            size_mb = info_or_err.asset_size / (1024 * 1024) if info_or_err.asset_size else 0.0
            size_note = f"（{size_mb:.1f} MB）" if size_mb > 0 else ""
            self.update_status_label.setText(
                f"检测到新版本 v{info_or_err.latest_version}（{info_or_err.release_name}）{size_note}，可直接点击「下载并更新」。"
            )
            self.btn_download_update.setEnabled(bool(info_or_err.download_urls))
        else:
            self.update_state_badge.setObjectName("UpdateBadgeOk")
            self.update_state_badge.setText(f"已是最新 v{info_or_err.current_version}")
            self._refresh_style(self.update_state_badge)
            self.update_status_label.setText(
                f"当前版本 v{info_or_err.current_version} 已是最新正式版（GitHub 最新版本：v{info_or_err.latest_version}）。"
            )
            self.btn_download_update.setEnabled(False)

    def _start_download_update(self) -> None:
        if self._latest_info is None:
            return
        if self._download_worker is not None and self._download_worker.isRunning():
            return
        self.btn_check_update.setEnabled(False)
        self.btn_download_update.setEnabled(False)
        self.update_progress_bar.setRange(0, 0)
        self.update_progress_bar.show()
        self.update_status_label.setText("正在从 GitHub / 加速镜像下载新版本安装包...")

        worker = DownloadAppUpdateWorker(self._latest_info, self._data_dir, self)
        self._download_worker = worker
        worker.progress.connect(self._on_download_progress)
        worker.download_finished.connect(self._on_download_finished)
        worker.start()

    def _on_download_progress(self, current: int, total: int, message: str) -> None:
        if message:
            self.update_status_label.setText(message)
        if total > 0:
            self.update_progress_bar.setRange(0, total)
            self.update_progress_bar.setValue(max(0, min(current, total)))
        else:
            self.update_progress_bar.setRange(0, 0)

    def _on_download_finished(self, ok: bool, payload: str, self_replace: bool) -> None:
        self._download_worker = None
        self.btn_check_update.setEnabled(True)
        self.update_progress_bar.hide()
        self.update_progress_bar.setRange(0, 100)

        if not ok:
            self.btn_download_update.setEnabled(bool(self._latest_info and self._latest_info.has_update))
            self.update_status_label.setText(f"更新下载失败：{payload}")
            return

        from pathlib import Path

        downloaded = Path(payload)
        if self_replace and is_frozen_executable():
            reply = QMessageBox.question(
                self,
                "更新包下载完成",
                f"新版本已下载至：\n{downloaded}\n\n是否立即退出并自动替换为最新版本？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if reply == QMessageBox.StandardButton.Yes:
                schedule_exe_self_replace_and_restart(downloaded)
                self.restart_for_update_requested.emit()
                return
            self.update_status_label.setText(f"新版本已就绪：{downloaded}（再次点击「下载并更新」或手动替换即可）")
            self.btn_download_update.setEnabled(True)
        else:
            self.update_status_label.setText(f"新版本 EXE 已下载到：{downloaded}")
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(downloaded.parent)))

    @staticmethod
    def _refresh_style(widget: QWidget) -> None:
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)

    def shutdown_workers(self) -> None:
        for w in (self._check_worker, self._download_worker):
            if w is not None and w.isRunning():
                w.requestInterruption()
                w.wait(2000)
