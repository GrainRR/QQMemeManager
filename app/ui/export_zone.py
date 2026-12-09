from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QVBoxLayout,
)

from app.core.models import QQFaceItem
from app.ui.meme_grid import GridCardEntry, MemeGridView


class ExportZoneWidget(QFrame):
    refresh_requested = Signal()
    batch_delete_requested = Signal(list)  # list[QQFaceItem]
    export_zip_requested = Signal(list)  # list[QQFaceItem]
    export_dir_requested = Signal(list)  # list[QQFaceItem]
    import_exported_dir_requested = Signal(str)  # folder_path
    send_to_workspace_requested = Signal(list, bool)  # list[QQFaceItem], replace
    move_to_front_requested = Signal(str)  # emoji_id
    modify_desc_requested = Signal(str, str)  # emoji_id, desc
    preview_requested = Signal(object)  # QQFaceItem
    expand_toggled = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("ZonePanel")
        self._all_items: list[QQFaceItem] = []
        self._visible_items: list[QQFaceItem] = []
        self._filter_mode = "all"
        self._expanded = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Header
        header = QHBoxLayout()
        header.setContentsMargins(14, 12, 14, 10)
        header.setSpacing(8)
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        top_title = QHBoxLayout()
        top_title.setSpacing(6)
        tag = QLabel("EXPORT")
        tag.setObjectName("TagExport")
        title = QLabel("导出区 · QQ 收藏夹")
        title.setObjectName("ZoneTitle")
        self.count_badge = QLabel("0")
        self.count_badge.setObjectName("CountBadge")
        top_title.addWidget(tag)
        top_title.addWidget(title)
        top_title.addWidget(self.count_badge)
        top_title.addStretch(1)
        sub = QLabel("拉取 QQ 收藏、导出备份或批量删除")
        sub.setObjectName("MutedLabel")
        title_box.addLayout(top_title)
        title_box.addWidget(sub)

        self.btn_refresh = QPushButton("从 QQ 拉取")
        self.btn_refresh.setProperty("variant", "primary")
        self.btn_refresh.clicked.connect(self.refresh_requested.emit)
        self.btn_expand = QPushButton("全屏")
        self.btn_expand.clicked.connect(self.expand_toggled.emit)

        header.addLayout(title_box, 1)
        header.addWidget(self.btn_refresh)
        header.addWidget(self.btn_expand)
        root.addLayout(header)

        # SubBar (search + filters + selection helpers)
        subbar = QFrame()
        subbar.setObjectName("ZoneSubBar")
        sub_layout = QVBoxLayout(subbar)
        sub_layout.setContentsMargins(12, 8, 12, 8)
        sub_layout.setSpacing(6)

        search_row = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索备注 / MD5 / emoji_id...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._apply_filter)
        btn_recv_dir = QPushButton("接收本地导出目录")
        btn_recv_dir.clicked.connect(self._pick_import_dir)
        search_row.addWidget(self.search_edit, 1)
        search_row.addWidget(btn_recv_dir)
        sub_layout.addLayout(search_row)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(4)
        self.btn_filter_all = QPushButton("全部 (0)")
        self.btn_filter_no_desc = QPushButton("无备注")
        self.btn_filter_dup = QPushButton("重复MD5")
        for btn, mode in (
            (self.btn_filter_all, "all"),
            (self.btn_filter_no_desc, "no-desc"),
            (self.btn_filter_dup, "duplicate"),
        ):
            btn.setCheckable(True)
            btn.setProperty("variant", "chip")
            btn.clicked.connect(lambda _=False, m=mode: self._set_filter_mode(m))
            filter_row.addWidget(btn)
        self.btn_filter_all.setChecked(True)
        filter_row.addStretch(1)

        btn_sel_all = QPushButton("全选")
        btn_sel_all.setProperty("variant", "chip")
        btn_sel_all.clicked.connect(self.grid.selectAll if hasattr(self, "grid") else lambda: None)
        btn_inv = QPushButton("反选")
        btn_inv.setProperty("variant", "chip")
        btn_dup = QPushButton("选重复")
        btn_dup.setProperty("variant", "chip")
        btn_clr = QPushButton("清空选")
        btn_clr.setProperty("variant", "chip")
        filter_row.addWidget(btn_sel_all)
        filter_row.addWidget(btn_inv)
        filter_row.addWidget(btn_dup)
        filter_row.addWidget(btn_clr)
        sub_layout.addLayout(filter_row)
        root.addWidget(subbar)

        # Grid
        self.grid = MemeGridView(
            enable_reorder=False,
            empty_hint="暂无已加载的 QQ 表情\n\n点击右上角「从 QQ 拉取」同步云端收藏\n或点击「接收本地导出目录」读取备份",
            parent=self,
        )
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._open_context_menu)
        self.grid.card_double_clicked.connect(self._on_double_click)
        self.grid.selectionModel().selectionChanged.connect(lambda *_: self._update_action_counts())
        root.addWidget(self.grid, 1)

        # Wire selection helper buttons now that grid exists
        btn_sel_all.clicked.disconnect()
        btn_sel_all.clicked.connect(self.grid.selectAll)
        btn_inv.clicked.connect(self._invert_selection)
        btn_dup.clicked.connect(self._select_duplicate_extras)
        btn_clr.clicked.connect(self.grid.clearSelection)

        # Footer
        footer = QFrame()
        footer.setObjectName("ZoneFooter")
        f_layout = QVBoxLayout(footer)
        f_layout.setContentsMargins(12, 10, 12, 10)
        f_layout.setSpacing(8)

        row1 = QHBoxLayout()
        self.btn_zip = QPushButton("导出全部 ZIP")
        self.btn_zip.clicked.connect(lambda: self.export_zip_requested.emit(self._target_items()))
        self.btn_export_dir = QPushButton("导出到本地目录")
        self.btn_export_dir.clicked.connect(lambda: self.export_dir_requested.emit(self._target_items()))
        self.btn_delete = QPushButton("批量删除 (0)")
        self.btn_delete.setProperty("variant", "danger")
        self.btn_delete.setEnabled(False)
        self.btn_delete.clicked.connect(lambda: self.batch_delete_requested.emit(self._selected_items()))
        row1.addWidget(self.btn_zip)
        row1.addWidget(self.btn_export_dir)
        row1.addStretch(1)
        row1.addWidget(self.btn_delete)
        f_layout.addLayout(row1)

        row2 = QHBoxLayout()
        self.chk_replace_ws = QCheckBox("送入时覆盖工作区")
        self.btn_send_ws = QPushButton("全部送入工作区 →")
        self.btn_send_ws.setProperty("variant", "indigo")
        self.btn_send_ws.clicked.connect(
            lambda: self.send_to_workspace_requested.emit(self._target_items(), self.chk_replace_ws.isChecked())
        )
        row2.addWidget(self.chk_replace_ws)
        row2.addStretch(1)
        row2.addWidget(self.btn_send_ws)
        f_layout.addLayout(row2)
        root.addWidget(footer)

    def set_loading(self, loading: bool) -> None:
        self.btn_refresh.setEnabled(not loading)
        self.btn_refresh.setText("拉取中..." if loading else "从 QQ 拉取")

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = expanded
        self.btn_expand.setText("还原" if expanded else "全屏")

    def set_faces(self, items: list[QQFaceItem]) -> None:
        self._all_items = list(items)
        self.count_badge.setText(str(len(items)))
        self.btn_filter_all.setText(f"全部 ({len(items)})")
        dup_count = sum(1 for x in items if x.is_duplicate)
        self.btn_filter_dup.setText(f"重复MD5 ({dup_count})")
        self._apply_filter()

    def set_image_bytes(self, emoji_id: str, data: bytes) -> None:
        self.grid.grid_model().set_pixmap_bytes(emoji_id, data)

    def get_image_bytes_or_none(self, emoji_id: str):
        return self.grid.grid_model().get_pixmap(emoji_id)

    def _set_filter_mode(self, mode: str) -> None:
        self._filter_mode = mode
        self.btn_filter_all.setChecked(mode == "all")
        self.btn_filter_no_desc.setChecked(mode == "no-desc")
        self.btn_filter_dup.setChecked(mode == "duplicate")
        self._apply_filter()

    def _apply_filter(self) -> None:
        q = self.search_edit.text().strip().lower()
        filtered: list[QQFaceItem] = []
        for item in self._all_items:
            if self._filter_mode == "no-desc" and item.desc.strip():
                continue
            if self._filter_mode == "duplicate" and not item.is_duplicate:
                continue
            if q and q not in f"{item.desc} {item.md5} {item.emoji_id}".lower():
                continue
            filtered.append(item)

        self._visible_items = filtered
        entries = [
            GridCardEntry(
                key=f.emoji_id,
                title=f.desc,
                sub_badge="QQ云端",
                sub_badge_color="#0284C7",
                extra_badge="重复" if f.is_duplicate else "",
                extra_badge_color="#D97706",
                tooltip=f"#{f.order_index + 1} {f.desc or '(无备注)'}\nMD5: {f.md5}\nID: {f.emoji_id}",
            )
            for f in filtered
        ]
        self.grid.grid_model().set_items(entries)
        self._update_action_counts()

    def _selected_items(self) -> list[QQFaceItem]:
        rows = self.grid.selected_rows()
        return [self._visible_items[r] for r in rows if 0 <= r < len(self._visible_items)]

    def _target_items(self) -> list[QQFaceItem]:
        sel = self._selected_items()
        return sel if sel else list(self._visible_items)

    def _update_action_counts(self) -> None:
        sel_count = len(self.grid.selected_rows())
        has_any = len(self._visible_items) > 0
        self.btn_delete.setEnabled(sel_count > 0)
        self.btn_delete.setText(f"批量删除 ({sel_count})")
        self.btn_zip.setEnabled(has_any)
        self.btn_zip.setText(f"导出 ZIP ({sel_count})" if sel_count > 0 else "导出全部 ZIP")
        self.btn_export_dir.setEnabled(has_any)
        self.btn_send_ws.setEnabled(has_any)
        self.btn_send_ws.setText(f"送入工作区 ({sel_count}) →" if sel_count > 0 else "全部送入工作区 →")

    def _invert_selection(self) -> None:
        selected = set(self.grid.selected_rows())
        next_rows = [r for r in range(len(self._visible_items)) if r not in selected]
        self.grid.select_rows(next_rows)

    def _select_duplicate_extras(self) -> None:
        seen: set[str] = set()
        rows: list[int] = []
        for idx, item in enumerate(self._visible_items):
            if not item.md5:
                continue
            if item.md5 in seen:
                rows.append(idx)
            else:
                seen.add(item.md5)
        self.grid.select_rows(rows)

    def _pick_import_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "选择要接收的本地导出目录")
        if chosen:
            self.import_exported_dir_requested.emit(chosen)

    def _on_double_click(self, row: int) -> None:
        if 0 <= row < len(self._visible_items):
            self.preview_requested.emit(self._visible_items[row])

    def _open_context_menu(self, pos) -> None:
        idx = self.grid.indexAt(pos)
        if not idx.isValid() or not (0 <= idx.row() < len(self._visible_items)):
            return
        item = self._visible_items[idx.row()]
        menu = QMenu(self)

        act_preview = QAction("查看大图 / 修改备注", self)
        act_preview.triggered.connect(lambda: self.preview_requested.emit(item))
        act_front = QAction("在 QQ 收藏夹中置顶", self)
        act_front.triggered.connect(lambda: self.move_to_front_requested.emit(item.emoji_id))
        act_ws = QAction("送入工作区排序", self)
        act_ws.triggered.connect(lambda: self.send_to_workspace_requested.emit([item], False))
        act_del = QAction("从 QQ 收藏夹删除", self)
        act_del.triggered.connect(lambda: self.batch_delete_requested.emit([item]))

        menu.addAction(act_preview)
        menu.addAction(act_front)
        menu.addAction(act_ws)
        menu.addSeparator()
        menu.addAction(act_del)
        menu.exec(self.grid.viewport().mapToGlobal(pos))
