from __future__ import annotations

import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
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
from app.core.models import StagedItem
from app.ui.meme_grid import GridCardEntry, MemeCardDelegate, MemeGridView


class WorkspaceZoneWidget(QFrame):
    items_changed = Signal(list)  # list[StagedItem]
    add_files_requested = Signal(list)  # list[str]
    scan_dir_requested = Signal(str)  # folder_path
    sync_order_requested = Signal()
    send_to_upload_requested = Signal(list, bool)  # list[StagedItem], only_local
    preview_requested = Signal(object)  # StagedItem
    card_size_changed = Signal(int)  # card width in px
    expand_toggled = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("ZonePanel")
        self._items: list[StagedItem] = []
        self._time_sort_next_desc = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Header
        header = QVBoxLayout()
        header.setContentsMargins(14, 10, 14, 8)
        header.setSpacing(3)
        top_title = QHBoxLayout()
        top_title.setSpacing(6)
        tag = QLabel("WORKSPACE")
        tag.setObjectName("TagWorkspace")
        title = QLabel("工作区 · 拖拽排序与编排")
        title.setObjectName("ZoneTitle")
        self.count_badge = QLabel("0")
        self.count_badge.setObjectName("CountBadge")

        btn_add = QPushButton("添加图片")
        btn_add.clicked.connect(self._pick_files)
        self.btn_expand = QPushButton("全屏")
        self.btn_expand.clicked.connect(self.expand_toggled.emit)

        top_title.addWidget(tag)
        top_title.addWidget(title)
        top_title.addWidget(self.count_badge)
        top_title.addStretch(1)
        top_title.addWidget(btn_add)
        top_title.addWidget(self.btn_expand)
        self.sub_label = QLabel("拖拽卡片排顺序 · 按住Ctrl进行多选 · QQ 0 / 本地 0")
        self.sub_label.setObjectName("MutedLabel")
        header.addLayout(top_title)
        header.addWidget(self.sub_label)
        root.addLayout(header)

        # SubBar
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
        btn_sort_desc = QPushButton("按备注排序")
        btn_sort_desc.setProperty("variant", "chip")
        btn_sort_desc.clicked.connect(self._sort_by_desc)
        self.btn_sort_name = QPushButton("按名称排序")
        self.btn_sort_name.setProperty("variant", "chip")
        self.btn_sort_name.clicked.connect(self._sort_by_name)
        self.btn_sort_time = QPushButton("按时间排序")
        self.btn_sort_time.setProperty("variant", "chip")
        self.btn_sort_time.setToolTip("按加入/文件时间正序排列（再次点击切换为逆序）")
        self.btn_sort_time.clicked.connect(self._sort_by_time)
        btn_rev = QPushButton("倒序反转")
        btn_rev.setProperty("variant", "chip")
        btn_rev.clicked.connect(self._reverse_order)
        btn_dedup = QPushButton("MD5去重")
        btn_dedup.setProperty("variant", "chip")
        btn_dedup.clicked.connect(self._deduplicate)

        self.btn_zoom_out = QPushButton("缩小")
        self.btn_zoom_out.setProperty("variant", "chip")
        self.btn_zoom_out.setToolTip(
            f"缩小缩略图（下限 {MemeCardDelegate.MIN_CARD_W}px；也可在网格按住 Ctrl + 滚轮缩放）"
        )
        self.btn_zoom_out.clicked.connect(lambda: self.step_card_size(-1))

        self.btn_zoom_reset = QPushButton("100%")
        self.btn_zoom_reset.setProperty("variant", "chip")
        self.btn_zoom_reset.setToolTip(f"点击恢复默认缩略图大小 ({MemeCardDelegate.DEFAULT_CARD_W}px)")
        self.btn_zoom_reset.clicked.connect(lambda: self.set_card_size(MemeCardDelegate.DEFAULT_CARD_W))

        self.btn_zoom_in = QPushButton("放大")
        self.btn_zoom_in.setProperty("variant", "chip")
        self.btn_zoom_in.setToolTip(
            f"放大缩略图（上限 {MemeCardDelegate.MAX_CARD_W}px；也可在网格按住 Ctrl + 滚轮缩放）"
        )
        self.btn_zoom_in.clicked.connect(lambda: self.step_card_size(1))

        sub_row1.addWidget(btn_scan)
        sub_row1.addWidget(btn_sort_desc)
        sub_row1.addWidget(self.btn_sort_name)
        sub_row1.addWidget(self.btn_sort_time)
        sub_row1.addStretch(1)
        sub_row1.addWidget(self.btn_zoom_out)
        sub_row1.addWidget(self.btn_zoom_reset)
        sub_row1.addWidget(self.btn_zoom_in)

        self.btn_top = QPushButton("置顶")
        self.btn_top.setProperty("variant", "chip")
        self.btn_top.clicked.connect(lambda: self._move_selected("top"))
        self.btn_bottom = QPushButton("置底")
        self.btn_bottom.setProperty("variant", "chip")
        self.btn_bottom.clicked.connect(lambda: self._move_selected("bottom"))
        self.btn_remove = QPushButton("移除")
        self.btn_remove.setProperty("variant", "chip")
        self.btn_remove.clicked.connect(self._remove_selected)
        btn_clear = QPushButton("清空")
        btn_clear.setProperty("variant", "chip")
        btn_clear.clicked.connect(self._clear_all)

        sub_row2.addWidget(btn_rev)
        sub_row2.addWidget(btn_dedup)
        sub_row2.addStretch(1)
        sub_row2.addWidget(self.btn_top)
        sub_row2.addWidget(self.btn_bottom)
        sub_row2.addWidget(self.btn_remove)
        sub_row2.addWidget(btn_clear)
        sub_layout.addLayout(sub_row1)
        sub_layout.addLayout(sub_row2)
        root.addWidget(subbar)

        # Reorderable Grid
        self.grid = MemeGridView(
            enable_reorder=True,
            empty_hint="工作区为空\n\n从左侧「导出区」送入 QQ 表情，\n或直接将本地图片 / 文件夹拖放到此处进行拖拽排序",
            parent=self,
        )
        self.grid.order_reordered.connect(self._handle_reordered)
        self.grid.files_dropped.connect(self.add_files_requested.emit)
        self.grid.card_double_clicked.connect(self._on_double_click)
        self.grid.zoom_step_requested.connect(self.step_card_size)
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._open_context_menu)
        self.grid.selectionModel().selectionChanged.connect(lambda *_: self._update_controls())
        root.addWidget(self.grid, 1)

        # Footer
        footer = QFrame()
        footer.setObjectName("ZoneFooter")
        f_layout = QVBoxLayout(footer)
        f_layout.setContentsMargins(12, 10, 12, 10)
        f_layout.setSpacing(8)

        row = QHBoxLayout()
        self.btn_sync_qq = QPushButton("同步排序到 QQ (0)")
        self.btn_sync_qq.setProperty("variant", "primary")
        self.btn_sync_qq.clicked.connect(self.sync_order_requested.emit)

        self.btn_send_local = QPushButton("仅送本地新图 (0)")
        self.btn_send_local.clicked.connect(lambda: self.send_to_upload_requested.emit(self._target_items(), True))

        self.btn_send_upload = QPushButton("按序送入上传区 →")
        self.btn_send_upload.setProperty("variant", "indigo")
        self.btn_send_upload.clicked.connect(lambda: self.send_to_upload_requested.emit(self._target_items(), False))

        row.addWidget(self.btn_sync_qq)
        row.addStretch(1)
        row.addWidget(self.btn_send_local)
        row.addWidget(self.btn_send_upload)
        f_layout.addLayout(row)
        root.addWidget(footer)

        self._update_controls()

    def set_expanded(self, expanded: bool) -> None:
        self.btn_expand.setText("还原" if expanded else "全屏")

    def card_size(self) -> int:
        return self.grid.card_size()

    def set_card_size(self, card_width: int, emit_signal: bool = True) -> int:
        prev = self.grid.card_size()
        actual = self.grid.set_card_size(card_width)
        pct = round(actual * 100 / MemeCardDelegate.DEFAULT_CARD_W)
        self.btn_zoom_reset.setText(f"{pct}%")
        self.btn_zoom_out.setEnabled(actual > MemeCardDelegate.MIN_CARD_W)
        self.btn_zoom_in.setEnabled(actual < MemeCardDelegate.MAX_CARD_W)
        if emit_signal and actual != prev:
            self.card_size_changed.emit(actual)
        return actual

    def step_card_size(self, steps: int) -> int:
        return self.set_card_size(self.grid.card_size() + steps * MemeCardDelegate.CARD_STEP)

    def items(self) -> list[StagedItem]:
        return list(self._items)

    def set_items(self, items: list[StagedItem]) -> None:
        self._items = list(items)
        self.count_badge.setText(str(len(self._items)))
        qq_count = sum(1 for x in self._items if x.source == "qq")
        local_count = len(self._items) - qq_count
        self.sub_label.setText(f"拖拽卡片排顺序 · 按住Ctrl进行多选 · QQ {qq_count} / 本地 {local_count}")

        entries = []
        for idx, item in enumerate(self._items):
            ts_line = (
                f"\n时间: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(item.added_at))}"
                if item.added_at > 0
                else ""
            )
            entries.append(
                GridCardEntry(
                    key=item.emoji_id if item.source == "qq" and item.emoji_id else item.local_file_id or item.id,
                    title=item.desc,
                    sub_badge="QQ云端" if item.source == "qq" else "本地新图",
                    sub_badge_color="#0284C7" if item.source == "qq" else "#7C3AED",
                    tooltip=f"#{idx + 1} {item.desc or item.file_name}\n名称: {item.file_name}\nMD5: {item.md5}{ts_line}",
                )
            )
        self.grid.grid_model().set_items(entries)
        self._update_controls()

    def set_image_bytes(self, key: str, data: bytes) -> None:
        self.grid.grid_model().set_pixmap_bytes(key, data)

    def _update_controls(self) -> None:
        sel = len(self.grid.selected_rows())
        qq_count = sum(1 for x in self._items if x.source == "qq")
        local_count = len(self._items) - qq_count
        self.btn_top.setEnabled(sel > 0)
        self.btn_bottom.setEnabled(sel > 0)
        self.btn_remove.setEnabled(sel > 0)
        self.btn_sync_qq.setEnabled(qq_count > 0)
        self.btn_sync_qq.setText(f"同步排序到 QQ ({qq_count})")
        self.btn_send_local.setVisible(local_count > 0)
        self.btn_send_local.setText(f"仅送本地新图 ({local_count})")
        self.btn_send_upload.setEnabled(len(self._items) > 0)
        self.btn_send_upload.setText(f"选中送上传区 ({sel}) →" if sel > 0 else "按序送入上传区 →")

    def _selected_items(self) -> list[StagedItem]:
        rows = self.grid.selected_rows()
        return [self._items[r] for r in rows if 0 <= r < len(self._items)]

    def _target_items(self) -> list[StagedItem]:
        sel = self._selected_items()
        return sel if sel else list(self._items)

    def _handle_reordered(self, dragged_rows: list[int], insert_row: int) -> None:
        drag_set = set(dragged_rows)
        moving = [self._items[r] for r in sorted(drag_set) if 0 <= r < len(self._items)]
        if not moving:
            return
        removed_before = sum(1 for r in drag_set if r < insert_row)
        adjusted_insert = max(0, insert_row - removed_before)
        remaining = [item for idx, item in enumerate(self._items) if idx not in drag_set]
        next_items = remaining[:adjusted_insert] + moving + remaining[adjusted_insert:]
        self._reset_time_sort_indicator()
        self.set_items(next_items)
        self.grid.select_rows(list(range(adjusted_insert, adjusted_insert + len(moving))))
        self.items_changed.emit(next_items)

    def _move_selected(self, edge: str) -> None:
        sel_set = set(self.grid.selected_rows())
        if not sel_set:
            return
        picked = [item for idx, item in enumerate(self._items) if idx in sel_set]
        rest = [item for idx, item in enumerate(self._items) if idx not in sel_set]
        next_items = picked + rest if edge == "top" else rest + picked
        self._reset_time_sort_indicator()
        self.set_items(next_items)
        new_rows = list(range(len(picked))) if edge == "top" else list(range(len(rest), len(next_items)))
        self.grid.select_rows(new_rows)
        self.items_changed.emit(next_items)

    def _remove_selected(self) -> None:
        sel_set = set(self.grid.selected_rows())
        if not sel_set:
            return
        next_items = [item for idx, item in enumerate(self._items) if idx not in sel_set]
        self.set_items(next_items)
        self.items_changed.emit(next_items)

    def _clear_all(self) -> None:
        self._reset_time_sort_indicator()
        if not self._items:
            return
        self.set_items([])
        self.items_changed.emit([])

    def _reset_time_sort_indicator(self) -> None:
        self._time_sort_next_desc = False
        self.btn_sort_time.setText("按时间排序")

    def _sort_by_desc(self) -> None:
        self._reset_time_sort_indicator()
        if len(self._items) < 2:
            return
        next_items = sorted(self._items, key=lambda x: (x.desc or x.file_name).lower())
        self.set_items(next_items)
        self.items_changed.emit(next_items)

    def _sort_by_name(self) -> None:
        self._reset_time_sort_indicator()
        if len(self._items) < 2:
            return
        next_items = sorted(self._items, key=lambda x: ((x.file_name or x.desc).lower(), x.desc.lower()))
        self.set_items(next_items)
        self.items_changed.emit(next_items)

    def _sort_by_time(self) -> None:
        if len(self._items) < 2:
            return
        descending = self._time_sort_next_desc
        next_items = sorted(
            self._items,
            key=lambda x: (float(x.added_at or 0.0), (x.file_name or x.desc).lower()),
            reverse=descending,
        )
        self._time_sort_next_desc = not descending
        self.btn_sort_time.setText("按时间排序 ↓" if descending else "按时间排序 ↑")
        self.set_items(next_items)
        self.items_changed.emit(next_items)

    def _reverse_order(self) -> None:
        self._reset_time_sort_indicator()
        if len(self._items) < 2:
            return
        next_items = list(reversed(self._items))
        self.set_items(next_items)
        self.items_changed.emit(next_items)

    def _deduplicate(self) -> None:
        seen: set[str] = set()
        next_items: list[StagedItem] = []
        for item in self._items:
            if item.md5 not in seen:
                seen.add(item.md5)
                next_items.append(item)
        if len(next_items) != len(self._items):
            self.set_items(next_items)
            self.items_changed.emit(next_items)

    def _pick_files(self) -> None:
        ext_filter = "图片文件 (" + " ".join(f"*{ext}" for ext in sorted(SUPPORTED_IMAGE_EXTS)) + ")"
        paths, _ = QFileDialog.getOpenFileNames(self, "添加本地图片到工作区", "", ext_filter)
        if paths:
            self.add_files_requested.emit(paths)

    def _pick_scan_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "扫描本地文件夹添加到工作区")
        if chosen:
            self.scan_dir_requested.emit(chosen)

    def _on_double_click(self, row: int) -> None:
        if 0 <= row < len(self._items):
            self.preview_requested.emit(self._items[row])

    def _edit_item_desc(self, row: int) -> None:
        if not (0 <= row < len(self._items)):
            return
        item = self._items[row]
        new_desc, ok = QInputDialog.getText(self, "修改备注", "输入表情备注：", text=item.desc)
        if ok:
            item.desc = new_desc.strip()
            self.set_items(self._items)
            self.items_changed.emit(self._items)

    def _open_context_menu(self, pos) -> None:
        idx = self.grid.indexAt(pos)
        if not idx.isValid() or not (0 <= idx.row() < len(self._items)):
            return
        row = idx.row()
        item = self._items[row]
        menu = QMenu(self)

        act_preview = QAction("查看大图 / 动图预览", self)
        act_preview.triggered.connect(lambda: self.preview_requested.emit(item))
        act_desc = QAction("修改备注", self)
        act_desc.triggered.connect(lambda: self._edit_item_desc(row))
        act_top = QAction("移至最前", self)
        act_top.triggered.connect(lambda: (self.grid.select_rows([row]), self._move_selected("top")))
        act_bot = QAction("移至最后", self)
        act_bot.triggered.connect(lambda: (self.grid.select_rows([row]), self._move_selected("bottom")))
        act_rem = QAction("从工作区移除", self)
        act_rem.triggered.connect(lambda: (self.grid.select_rows([row]), self._remove_selected()))

        menu.addAction(act_preview)
        menu.addAction(act_desc)
        menu.addSeparator()
        menu.addAction(act_top)
        menu.addAction(act_bot)
        menu.addAction(act_rem)
        menu.exec(self.grid.viewport().mapToGlobal(pos))
