from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
)

from app.core.image_utils import SUPPORTED_IMAGE_EXTS
from app.core.models import ConnectionStatus, UploadQueueItem
from app.ui.meme_grid import GridCardEntry, MemeGridView

STATUS_META: dict[str, tuple[str, str]] = {
    "pending": ("待导入", "#475569"),
    "uploading": ("上传中", "#0284C7"),
    "success": ("已收藏", "#10B981"),
    "skipped": ("已跳过", "#D97706"),
    "failed": ("失败", "#E11D48"),
}


class UploadZoneWidget(QFrame):
    items_changed = Signal(list)  # list[UploadQueueItem]
    add_files_requested = Signal(list)  # list[str]
    scan_dir_requested = Signal(str)  # folder_path
    start_upload_requested = Signal(bool, bool, bool)  # skip_dup, preserve_order, verify
    preview_requested = Signal(object)  # UploadQueueItem
    expand_toggled = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("ZonePanel")
        self._items: list[UploadQueueItem] = []
        self._qq_md5s: set[str] = set()

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Header
        header = QVBoxLayout()
        header.setContentsMargins(12, 10, 12, 8)
        header.setSpacing(3)
        top_title = QHBoxLayout()
        top_title.setSpacing(6)
        tag = QLabel("UPLOAD")
        tag.setObjectName("TagUpload")
        title = QLabel("上传区")
        title.setObjectName("ZoneTitle")
        self.count_badge = QLabel("0")
        self.count_badge.setObjectName("CountBadge")

        btn_pick = QPushButton("选图")
        btn_pick.setToolTip("选择本地图片加入上传队列")
        btn_pick.clicked.connect(self._pick_files)
        self.btn_expand = QPushButton("全屏")
        self.btn_expand.clicked.connect(self.expand_toggled.emit)

        top_title.addWidget(tag)
        top_title.addWidget(title)
        top_title.addWidget(self.count_badge)
        top_title.addStretch(1)
        top_title.addWidget(btn_pick)
        top_title.addWidget(self.btn_expand)
        self.sub_label = QLabel("拖入、粘贴或从工作区送入 · 按住Ctrl进行多选")
        self.sub_label.setObjectName("MutedLabel")
        self.sub_label.setWordWrap(True)
        header.addLayout(top_title)
        header.addWidget(self.sub_label)
        root.addLayout(header)

        # SubBar (compact 2-row controls so UploadZone stays narrow in split view)
        subbar = QFrame()
        subbar.setObjectName("ZoneSubBar")
        sub_layout = QVBoxLayout(subbar)
        sub_layout.setContentsMargins(10, 6, 10, 6)
        sub_layout.setSpacing(4)

        sub_row1 = QHBoxLayout()
        sub_row1.setSpacing(4)
        sub_row2 = QHBoxLayout()
        sub_row2.setSpacing(4)

        btn_scan = QPushButton("扫描目录")
        btn_scan.setProperty("variant", "chip")
        btn_scan.clicked.connect(self._pick_scan_dir)
        self.btn_dedup = QPushButton("移除重复")
        self.btn_dedup.setProperty("variant", "chip")
        self.btn_dedup.clicked.connect(self._remove_duplicates)
        self.btn_retry = QPushButton("重置失败")
        self.btn_retry.setProperty("variant", "chip")
        self.btn_retry.clicked.connect(self._reset_failed)
        btn_clr_desc = QPushButton("清空备注")
        btn_clr_desc.setProperty("variant", "chip")
        btn_clr_desc.clicked.connect(self._clear_descs)
        btn_clr_done = QPushButton("清已完成")
        btn_clr_done.setProperty("variant", "chip")
        btn_clr_done.clicked.connect(self._clear_completed)
        btn_clr_all = QPushButton("清空")
        btn_clr_all.setProperty("variant", "chip")
        btn_clr_all.clicked.connect(self._clear_all)

        sub_row1.addWidget(btn_scan)
        sub_row1.addWidget(self.btn_dedup)
        sub_row1.addWidget(self.btn_retry)
        sub_row1.addStretch(1)
        sub_row2.addWidget(btn_clr_desc)
        sub_row2.addWidget(btn_clr_done)
        sub_row2.addWidget(btn_clr_all)
        sub_row2.addStretch(1)
        sub_layout.addLayout(sub_row1)
        sub_layout.addLayout(sub_row2)
        root.addWidget(subbar)

        # Grid
        self.grid = MemeGridView(
            enable_reorder=False,
            empty_hint="上传队列为空\n\n拖拽本地图片 / 文件夹到此处、点击「选择图片」、\nCtrl+V 粘贴剪贴板图片，或从「工作区」按序送入",
            parent=self,
        )
        self.grid.files_dropped.connect(self.add_files_requested.emit)
        self.grid.card_double_clicked.connect(self._on_double_click)
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._open_context_menu)
        root.addWidget(self.grid, 1)

        # Footer
        footer = QFrame()
        footer.setObjectName("ZoneFooter")
        f_layout = QVBoxLayout(footer)
        f_layout.setContentsMargins(12, 10, 12, 10)
        f_layout.setSpacing(6)

        self.chk_skip_dup = QCheckBox("跳过 QQ 已存表情（MD5 查重）")
        self.chk_skip_dup.setToolTip("自动跳过 QQ 收藏夹中已存在的表情（MD5 查重）")
        self.chk_skip_dup.setChecked(True)
        self.chk_preserve_order = QCheckBox("保持队列顺序（倒序上传保序）")
        self.chk_preserve_order.setToolTip("自动倒序上传，使 #1 最终位于 QQ 收藏夹最前")
        self.chk_preserve_order.setChecked(True)
        self.chk_verify = QCheckBox("导入完成后二次拉取核验")
        self.chk_verify.setToolTip("整批导入完成后二次拉取列表核验落库情况")
        self.chk_verify.setChecked(True)

        f_layout.addWidget(self.chk_skip_dup)
        f_layout.addWidget(self.chk_preserve_order)
        f_layout.addWidget(self.chk_verify)

        self.target_banner = QFrame()
        self.target_banner.setObjectName("UploadTargetBanner")
        tb_layout = QVBoxLayout(self.target_banner)
        tb_layout.setContentsMargins(8, 6, 8, 6)
        tb_layout.setSpacing(2)
        self.target_label = QLabel("将导入已登录账号的 QQ 收藏（检测连接中...）")
        self.target_label.setObjectName("UploadTargetLabel")
        self.target_label.setWordWrap(True)
        tb_layout.addWidget(self.target_label)
        f_layout.addWidget(self.target_banner)

        self.btn_start = QPushButton("批量导入 QQ (0 待执行)")
        self.btn_start.setProperty("variant", "violet")
        self.btn_start.clicked.connect(
            lambda: self.start_upload_requested.emit(
                self.chk_skip_dup.isChecked(),
                self.chk_preserve_order.isChecked(),
                self.chk_verify.isChecked(),
            )
        )
        f_layout.addWidget(self.btn_start)
        root.addWidget(footer)

    def set_expanded(self, expanded: bool) -> None:
        self.btn_expand.setText("还原" if expanded else "全屏")

    def set_target_account(self, status: ConnectionStatus | None) -> None:
        if status and status.online:
            if status.mode == "mock":
                who = f"Mock 演示 ({status.uin})" if status.uin else "Mock 演示"
                self.target_label.setText(f"将导入已登录账号「{who}」的模拟 QQ 收藏")
            else:
                who = f"{status.nickname} ({status.uin})" if status.nickname else (status.uin or "当前 QQ")
                self.target_label.setText(f"将导入已登录账号「{who}」的 QQ 收藏")
        else:
            self.target_label.setText(
                "将导入已登录账号的 QQ 收藏（当前未连接，可点击右上角「换号」或「重连」）"
            )

    def items(self) -> list[UploadQueueItem]:
        return list(self._items)

    def set_qq_md5s(self, md5s: set[str]) -> None:
        self._qq_md5s = {m.upper() for m in md5s if m}
        self._refresh_grid()

    def set_items(self, items: list[UploadQueueItem]) -> None:
        self._items = list(items)
        self._refresh_grid()

    def update_item_status(self, item_id: str, status: str, uploaded_emoji_id: str, error: str) -> None:
        for item in self._items:
            if item.id == item_id:
                item.status = status  # type: ignore[assignment]
                if uploaded_emoji_id:
                    item.uploaded_emoji_id = uploaded_emoji_id
                item.error = error
                break
        self._refresh_grid()

    def set_image_bytes(self, key: str, data: bytes) -> None:
        self.grid.grid_model().set_pixmap_bytes(key, data)

    def _refresh_grid(self) -> None:
        self.count_badge.setText(str(len(self._items)))
        entries: list[GridCardEntry] = []
        dup_count = 0
        failed_count = 0
        actionable = 0

        for idx, item in enumerate(self._items):
            st_label, st_color = STATUS_META.get(item.status, ("待导入", "#475569"))
            in_qq = item.md5.upper() in self._qq_md5s
            if in_qq:
                dup_count += 1
            if item.status == "failed":
                failed_count += 1
            if item.status in ("pending", "failed"):
                actionable += 1

            extra = "QQ已有" if (in_qq and item.status == "pending") else ""
            tip = f"#{idx + 1} {item.file_name}\n备注: {item.desc or '(无)'}\n状态: {st_label}"
            if item.error:
                tip += f"\n原因: {item.error}"
            entries.append(
                GridCardEntry(
                    key=item.local_file_id or item.emoji_id or item.id,
                    title=item.desc or item.file_name,
                    sub_badge=st_label,
                    sub_badge_color=st_color,
                    extra_badge=extra,
                    extra_badge_color="#D97706",
                    tooltip=tip,
                )
            )

        self.grid.grid_model().set_items(entries)
        self.btn_dedup.setVisible(dup_count > 0)
        self.btn_dedup.setText(f"去重 ({dup_count})")
        self.btn_retry.setVisible(failed_count > 0)
        self.btn_retry.setText(f"重置失败 ({failed_count})")
        self.btn_start.setEnabled(actionable > 0)
        self.btn_start.setText(f"批量导入 QQ ({actionable} 待执行)")

    def _remove_duplicates(self) -> None:
        seen: set[str] = set()
        next_items: list[UploadQueueItem] = []
        for item in self._items:
            md5 = item.md5.upper()
            if md5 in self._qq_md5s or md5 in seen:
                continue
            seen.add(md5)
            next_items.append(item)
        self.set_items(next_items)
        self.items_changed.emit(next_items)

    def _reset_failed(self) -> None:
        for item in self._items:
            if item.status == "failed":
                item.status = "pending"
                item.error = ""
        self._refresh_grid()
        self.items_changed.emit(self._items)

    def _clear_descs(self) -> None:
        for item in self._items:
            item.desc = ""
        self._refresh_grid()
        self.items_changed.emit(self._items)

    def _clear_completed(self) -> None:
        next_items = [x for x in self._items if x.status not in ("success", "skipped")]
        self.set_items(next_items)
        self.items_changed.emit(next_items)

    def _clear_all(self) -> None:
        if not self._items:
            return
        self.set_items([])
        self.items_changed.emit([])

    def _pick_files(self) -> None:
        ext_filter = "图片文件 (" + " ".join(f"*{ext}" for ext in sorted(SUPPORTED_IMAGE_EXTS)) + ")"
        paths, _ = QFileDialog.getOpenFileNames(self, "选择要导入 QQ 的图片", "", ext_filter)
        if paths:
            self.add_files_requested.emit(paths)

    def _pick_scan_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "扫描文件夹加入上传队列")
        if chosen:
            self.scan_dir_requested.emit(chosen)

    def _on_double_click(self, row: int) -> None:
        if 0 <= row < len(self._items):
            self.preview_requested.emit(self._items[row])

    def _edit_desc(self, row: int) -> None:
        if not (0 <= row < len(self._items)):
            return
        item = self._items[row]
        new_desc, ok = QInputDialog.getText(self, "修改上传备注", "导入后将作为 QQ 收藏备注：", text=item.desc)
        if ok:
            item.desc = new_desc.strip()
            self._refresh_grid()
            self.items_changed.emit(self._items)

    def _open_context_menu(self, pos) -> None:
        idx = self.grid.indexAt(pos)
        if not idx.isValid() or not (0 <= idx.row() < len(self._items)):
            return
        row = idx.row()
        item = self._items[row]
        menu = QMenu(self)

        act_preview = QAction("查看大图 / 编辑备注", self)
        act_preview.triggered.connect(lambda: self.preview_requested.emit(item))
        act_edit = QAction("修改备注", self)
        act_edit.triggered.connect(lambda: self._edit_desc(row))
        act_remove = QAction("从上传队列移除", self)
        act_remove.triggered.connect(lambda: self._remove_row(row))

        menu.addAction(act_preview)
        menu.addAction(act_edit)
        menu.addSeparator()
        menu.addAction(act_remove)
        menu.exec(self.grid.viewport().mapToGlobal(pos))

    def _remove_row(self, row: int) -> None:
        if 0 <= row < len(self._items):
            next_items = [x for i, x in enumerate(self._items) if i != row]
            self.set_items(next_items)
            self.items_changed.emit(next_items)
