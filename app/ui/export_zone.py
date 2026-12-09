from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from app.core.local_qq_scanner import get_category_display_name, list_qq_categories
from app.core.models import ConnectionStatus, LocalQQAccount, PullSource, QQFaceItem
from app.ui.meme_grid import GridCardEntry, MemeGridView


class ExportZoneWidget(QFrame):
    refresh_requested = Signal()
    pull_source_changed = Signal(str)  # PullSource
    qq_account_changed = Signal(str)  # uin
    qq_category_changed = Signal(str)  # category folder key
    data_root_selected = Signal(str)  # custom Tencent Files dir
    rescan_accounts_requested = Signal()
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
        self._pull_source: PullSource = "local_qq"
        self._userdata_root: str = ""
        self._local_accounts: list[LocalQQAccount] = []
        self._snowluma_status: ConnectionStatus | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Header
        header = QVBoxLayout()
        header.setContentsMargins(12, 10, 12, 8)
        header.setSpacing(3)
        top_title = QHBoxLayout()
        top_title.setSpacing(6)
        tag = QLabel("EXPORT")
        tag.setObjectName("TagExport")
        title = QLabel("导出区")
        title.setObjectName("ZoneTitle")
        self.count_badge = QLabel("0")
        self.count_badge.setObjectName("CountBadge")

        self.btn_refresh = QPushButton("拉取")
        self.btn_refresh.setToolTip("从当前选择的 QQ 账号/来源拉取表情")
        self.btn_refresh.setProperty("variant", "primary")
        self.btn_refresh.clicked.connect(self.refresh_requested.emit)
        self.btn_expand = QPushButton("全屏")
        self.btn_expand.clicked.connect(self.expand_toggled.emit)

        top_title.addWidget(tag)
        top_title.addWidget(title)
        top_title.addWidget(self.count_badge)
        top_title.addStretch(1)
        top_title.addWidget(self.btn_refresh)
        top_title.addWidget(self.btn_expand)
        sub = QLabel("QQ 收藏拉取 / 导出备份 / 批量删除")
        sub.setObjectName("MutedLabel")
        header.addLayout(top_title)
        header.addWidget(sub)
        root.addLayout(header)

        # SubBar (QQ source/account/category + search + filters + selection helpers)
        subbar = QFrame()
        subbar.setObjectName("ZoneSubBar")
        sub_layout = QVBoxLayout(subbar)
        sub_layout.setContentsMargins(12, 8, 12, 8)
        sub_layout.setSpacing(6)

        source_row = QHBoxLayout()
        source_row.setSpacing(6)
        lbl_source = QLabel("来源")
        lbl_source.setObjectName("MutedLabel")
        self.source_combo = QComboBox()
        self.source_combo.addItem("本地 QQNT 账号", "local_qq")
        self.source_combo.addItem("SnowLuma 云端", "snowluma")
        self.source_combo.addItem("Mock 演示", "mock")
        self.source_combo.currentIndexChanged.connect(self._on_source_combo_changed)

        self.btn_rescan_accounts = QPushButton("扫描账号")
        self.btn_rescan_accounts.setProperty("variant", "chip")
        self.btn_rescan_accounts.setToolTip("重新扫描本地 QQ 登录进程与 Tencent Files 账号")
        self.btn_rescan_accounts.clicked.connect(self.rescan_accounts_requested.emit)

        self.btn_browse_root = QPushButton("目录...")
        self.btn_browse_root.setProperty("variant", "chip")
        self.btn_browse_root.setToolTip("手动指定 QQ Tencent Files 数据目录")
        self.btn_browse_root.clicked.connect(self._pick_data_root)

        source_row.addWidget(lbl_source)
        source_row.addWidget(self.source_combo, 1)
        source_row.addWidget(self.btn_rescan_accounts)
        source_row.addWidget(self.btn_browse_root)
        sub_layout.addLayout(source_row)

        account_row = QHBoxLayout()
        account_row.setSpacing(6)
        lbl_account = QLabel("账号")
        lbl_account.setObjectName("MutedLabel")
        self.user_combo = QComboBox()
        self.user_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.user_combo.setMinimumContentsLength(6)
        self.user_combo.currentIndexChanged.connect(self._on_user_combo_changed)

        self.category_combo = QComboBox()
        self.category_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.category_combo.setMinimumContentsLength(4)
        self.category_combo.currentIndexChanged.connect(self._on_category_combo_changed)

        account_row.addWidget(lbl_account)
        account_row.addWidget(self.user_combo, 3)
        account_row.addWidget(self.category_combo, 2)
        sub_layout.addLayout(account_row)

        search_row = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索备注 / MD5...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._apply_filter)
        btn_recv_dir = QPushButton("接收导出")
        btn_recv_dir.setToolTip("接收本地导出的表情目录到工作区")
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
        sub_layout.addLayout(filter_row)

        sel_row = QHBoxLayout()
        sel_row.setSpacing(4)
        btn_sel_all = QPushButton("全选")
        btn_sel_all.setProperty("variant", "chip")
        btn_sel_all.clicked.connect(self.grid.selectAll if hasattr(self, "grid") else lambda: None)
        btn_inv = QPushButton("反选")
        btn_inv.setProperty("variant", "chip")
        btn_dup = QPushButton("选重复")
        btn_dup.setProperty("variant", "chip")
        btn_clr = QPushButton("清空选")
        btn_clr.setProperty("variant", "chip")
        sel_row.addWidget(btn_sel_all)
        sel_row.addWidget(btn_inv)
        sel_row.addWidget(btn_dup)
        sel_row.addWidget(btn_clr)
        sel_row.addStretch(1)
        sub_layout.addLayout(sel_row)
        root.addWidget(subbar)

        # Pull Progress Bar (visible only while scanning / fetching / hydrating thumbnails)
        self.pull_progress_box = QFrame()
        self.pull_progress_box.setObjectName("PullProgressBox")
        p_layout = QVBoxLayout(self.pull_progress_box)
        p_layout.setContentsMargins(12, 6, 12, 8)
        p_layout.setSpacing(4)
        p_top = QHBoxLayout()
        p_top.setSpacing(8)
        self.pull_progress_label = QLabel("正在拉取 QQ 表情...")
        self.pull_progress_label.setObjectName("MutedLabel")
        self.pull_progress_pct = QLabel("")
        self.pull_progress_pct.setObjectName("MutedLabel")
        p_top.addWidget(self.pull_progress_label, 1)
        p_top.addWidget(self.pull_progress_pct)
        self.pull_progress_bar = QProgressBar()
        self.pull_progress_bar.setTextVisible(False)
        self.pull_progress_bar.setFixedHeight(8)
        p_layout.addLayout(p_top)
        p_layout.addWidget(self.pull_progress_bar)
        self.pull_progress_box.hide()
        root.addWidget(self.pull_progress_box)

        # Grid
        self.grid = MemeGridView(
            enable_reorder=False,
            empty_hint="暂无已加载的 QQ 表情\n\n可在上方下拉栏选择已登录 QQ 号与分类\n或点击「从 QQ 拉取」/「接收本地导出目录」",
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
        self.btn_zip = QPushButton("导出 ZIP")
        self.btn_zip.clicked.connect(lambda: self.export_zip_requested.emit(self._target_items()))
        self.btn_export_dir = QPushButton("导出目录")
        self.btn_export_dir.clicked.connect(lambda: self.export_dir_requested.emit(self._target_items()))
        self.btn_delete = QPushButton("删除 (0)")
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

    def set_loading(self, loading: bool, message: str = "") -> None:
        self.btn_refresh.setEnabled(not loading)
        self.btn_refresh.setText("拉取中" if loading else "拉取")
        if loading:
            self.set_pull_progress(0, 0, message or "正在准备拉取 QQ 表情...")
        else:
            self.clear_pull_progress()

    def set_pull_progress(self, current: int, total: int, message: str = "") -> None:
        self.pull_progress_box.show()
        if message:
            self.pull_progress_label.setText(message)
        if total <= 0:
            self.pull_progress_bar.setRange(0, 0)
            self.pull_progress_pct.setText("进行中")
        else:
            clamped = max(0, min(current, total))
            self.pull_progress_bar.setRange(0, total)
            self.pull_progress_bar.setValue(clamped)
            pct = int(clamped * 100 / total)
            self.pull_progress_pct.setText(f"{clamped} / {total} ({pct}%)")

    def clear_pull_progress(self) -> None:
        self.pull_progress_bar.setRange(0, 100)
        self.pull_progress_bar.setValue(0)
        self.pull_progress_pct.setText("")
        self.pull_progress_box.hide()

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = expanded
        self.btn_expand.setText("还原" if expanded else "全屏")

    def current_pull_source(self) -> str:
        return str(self.source_combo.currentData() or self._pull_source)

    def current_qq_uin(self) -> str:
        if self._pull_source != "local_qq":
            return ""
        return str(self.user_combo.currentData() or "")

    def current_qq_category(self) -> str:
        if self._pull_source != "local_qq":
            return ""
        return str(self.category_combo.currentData() or "")

    def set_pull_source(self, source: PullSource) -> None:
        self._pull_source = source
        with QSignalBlocker(self.source_combo):
            idx = self.source_combo.findData(source)
            if idx >= 0:
                self.source_combo.setCurrentIndex(idx)
        self._sync_source_controls()

    def set_local_accounts(
        self,
        userdata_root: str,
        accounts: list[LocalQQAccount],
        selected_uin: str = "",
        selected_category: str = "personal_emoji",
    ) -> None:
        self._userdata_root = userdata_root
        self._local_accounts = list(accounts)
        if self._userdata_root:
            self.btn_browse_root.setToolTip(f"当前目录: {self._userdata_root}\n点击更换 Tencent Files 目录")
        if self._pull_source == "local_qq":
            self._populate_local_combos(selected_uin=selected_uin, selected_category=selected_category)

    def update_account_nickname(self, uin: str, nickname: str) -> None:
        if not nickname:
            return
        updated_acc: LocalQQAccount | None = None
        for acc in self._local_accounts:
            if acc.uin == uin:
                acc.nickname = nickname
                updated_acc = acc
                break
        if updated_acc is None or self._pull_source != "local_qq":
            return
        with QSignalBlocker(self.user_combo):
            idx = self.user_combo.findData(uin)
            if idx >= 0:
                self.user_combo.setItemText(idx, self._format_account_label(updated_acc))

    def set_snowluma_account(self, status: ConnectionStatus) -> None:
        self._snowluma_status = status
        if self._pull_source == "snowluma":
            self._populate_non_local_combo()

    def _format_account_label(self, acc: LocalQQAccount) -> str:
        prefix = "● " if acc.is_logged_in else ""
        suffix = " [已登录]" if acc.is_logged_in else ""
        if acc.nickname and acc.nickname != acc.uin:
            body = f"{acc.nickname} ({acc.uin})"
        else:
            body = acc.uin
        return f"{prefix}{body}{suffix}"

    def _format_account_tooltip(self, acc: LocalQQAccount) -> str:
        parts = [f"QQ 号: {acc.uin}"]
        if acc.nickname and acc.nickname != acc.uin:
            parts.append(f"昵称: {acc.nickname}")
        if acc.is_logged_in:
            pid_note = f" (PID {acc.pid})" if acc.pid else ""
            parts.append(f"状态: 当前已在本地 QQNT 登录{pid_note}")
        else:
            parts.append("状态: 本地历史账号")
        if acc.data_root:
            parts.append(f"目录: {acc.data_root}")
        return "\n".join(parts)

    def _sync_source_controls(self) -> None:
        is_local = self._pull_source == "local_qq"
        self.category_combo.setVisible(is_local)
        self.btn_rescan_accounts.setVisible(is_local)
        self.btn_browse_root.setVisible(is_local)
        if is_local:
            cur_uin = str(self.user_combo.currentData() or "")
            cur_cat = str(self.category_combo.currentData() or "personal_emoji")
            self._populate_local_combos(selected_uin=cur_uin, selected_category=cur_cat)
        else:
            self._populate_non_local_combo()

    def _populate_local_combos(self, selected_uin: str = "", selected_category: str = "personal_emoji") -> None:
        with QSignalBlocker(self.user_combo):
            self.user_combo.clear()
            if not self._local_accounts:
                self.user_combo.addItem("未检测到本地 QQ 账号（可点“目录...”选择）", "")
                self.user_combo.setEnabled(False)
                self.user_combo.setToolTip(self._userdata_root or "未找到 Tencent Files 目录")
            else:
                self.user_combo.setEnabled(True)
                for idx, acc in enumerate(self._local_accounts):
                    self.user_combo.addItem(self._format_account_label(acc), acc.uin)
                    self.user_combo.setItemData(idx, self._format_account_tooltip(acc), Qt.ItemDataRole.ToolTipRole)
                target_idx = self.user_combo.findData(selected_uin) if selected_uin else -1
                if target_idx < 0:
                    target_idx = 0
                self.user_combo.setCurrentIndex(target_idx)
                cur_acc = self._local_accounts[target_idx]
                self.user_combo.setToolTip(self._format_account_tooltip(cur_acc))
        self._populate_category_combo(selected_category=selected_category)

    def _populate_category_combo(self, selected_category: str = "personal_emoji") -> None:
        uin = str(self.user_combo.currentData() or "")
        categories: list[str] = []
        for acc in self._local_accounts:
            if acc.uin == uin:
                categories = list(acc.categories)
                break
        if uin and not categories and self._userdata_root:
            categories = list_qq_categories(self._userdata_root, uin)

        with QSignalBlocker(self.category_combo):
            self.category_combo.clear()
            if not categories:
                self.category_combo.addItem("无表情分类", "")
                self.category_combo.setEnabled(False)
                return
            self.category_combo.setEnabled(True)
            for cat in categories:
                self.category_combo.addItem(get_category_display_name(cat), cat)
            idx = self.category_combo.findData(selected_category) if selected_category else -1
            if idx < 0:
                idx = self.category_combo.findData("personal_emoji")
            if idx < 0:
                idx = 0
            self.category_combo.setCurrentIndex(idx)

    def _populate_non_local_combo(self) -> None:
        with QSignalBlocker(self.user_combo):
            self.user_combo.clear()
            if self._pull_source == "mock":
                self.user_combo.addItem("● Mock 演示账号 (10001) [演示模式]", "10001")
                self.user_combo.setToolTip("离线演示账号，不依赖本地 QQ 或 SnowLuma 服务")
            else:
                st = self._snowluma_status
                if st and st.online:
                    label = f"● {st.nickname} ({st.uin}) [SnowLuma 云端]" if st.nickname else f"● {st.uin} [SnowLuma 云端]"
                    self.user_combo.addItem(label, st.uin)
                    self.user_combo.setToolTip(f"已连接 SnowLuma: {label}")
                else:
                    self.user_combo.addItem("SnowLuma 未连接（仅可浏览或启动服务后拉取）", "")
                    self.user_combo.setToolTip(st.message if st else "SnowLuma 服务尚未连接")
            self.user_combo.setEnabled(False)

    def _on_source_combo_changed(self) -> None:
        src = str(self.source_combo.currentData() or "local_qq")
        if src == self._pull_source:
            return
        self._pull_source = src  # type: ignore[assignment]
        self._sync_source_controls()
        self.pull_source_changed.emit(src)

    def _on_user_combo_changed(self) -> None:
        if self._pull_source != "local_qq":
            return
        uin = str(self.user_combo.currentData() or "")
        for acc in self._local_accounts:
            if acc.uin == uin:
                self.user_combo.setToolTip(self._format_account_tooltip(acc))
                break
        prev_cat = str(self.category_combo.currentData() or "personal_emoji")
        self._populate_category_combo(selected_category=prev_cat)
        if uin:
            self.qq_account_changed.emit(uin)

    def _on_category_combo_changed(self) -> None:
        if self._pull_source != "local_qq":
            return
        cat = str(self.category_combo.currentData() or "")
        if cat:
            self.qq_category_changed.emit(cat)

    def _pick_data_root(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            "选择 QQ Tencent Files 数据目录",
            self._userdata_root or "",
        )
        if chosen:
            self.data_root_selected.emit(chosen)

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
        entries: list[GridCardEntry] = []
        for f in filtered:
            if f.source_kind == "local_qq":
                sub_badge = "本地QQ"
                sub_badge_color = "#0D9488"
            elif f.source_kind == "mock":
                sub_badge = "Mock演示"
                sub_badge_color = "#D97706"
            else:
                sub_badge = "QQ云端"
                sub_badge_color = "#0284C7"
            extra_info = f"路径: {f.local_path}" if f.local_path else f"ID: {f.emoji_id}"
            entries.append(
                GridCardEntry(
                    key=f.emoji_id,
                    title=f.desc,
                    sub_badge=sub_badge,
                    sub_badge_color=sub_badge_color,
                    extra_badge="重复" if f.is_duplicate else "",
                    extra_badge_color="#D97706",
                    tooltip=f"#{f.order_index + 1} {f.desc or '(无备注)'}\nMD5: {f.md5}\n{extra_info}",
                )
            )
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
        self.btn_delete.setText(f"删除 ({sel_count})")
        self.btn_zip.setEnabled(has_any)
        self.btn_zip.setText(f"导出 ZIP ({sel_count})" if sel_count > 0 else "导出 ZIP")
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
        if item.source_kind == "local_qq":
            act_front = QAction("在 QQ 收藏夹中置顶（仅云端）", self)
            act_front.setEnabled(False)
        else:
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
