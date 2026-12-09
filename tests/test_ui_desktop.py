import io
import json
import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtWidgets import QApplication

from app.core import local_qq_scanner as scanner
from app.ui.main_window import MainWindow
from tests.fake_backend import FakeFaceBackend, render_sample_png


def _make_stub_window(data_dir: Path, enable_network_lookup: bool = False) -> MainWindow:
    return MainWindow(
        data_dir=data_dir,
        enable_network_lookup=enable_network_lookup,
        enable_snowluma_autostart=False,
        backend_override=FakeFaceBackend(seed_samples=True),
        initial_pull_source="snowluma",
    )


def _pump_until(app: QApplication, predicate, timeout_sec: float = 5.0) -> None:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("Timed out waiting for Qt UI condition")


def test_desktop_ui_three_zones_and_workflows(tmp_path: Path):
    app = QApplication.instance() or QApplication([])
    win = _make_stub_window(tmp_path / "data")
    win.show()

    # 1. Wait for stub backend connection & 8 stickers loaded (and verify Mock demo option is removed)
    _pump_until(app, lambda: len(win._qq_faces) == 8)
    assert win.export_zone.count_badge.text() == "8"
    assert "2550419068" in win.conn_label.text()
    sources = [win.export_zone.source_combo.itemData(i) for i in range(win.export_zone.source_combo.count())]
    assert sources == ["local_qq", "snowluma"]

    # 2. Send all QQ faces to Workspace
    win._send_qq_to_workspace(win._qq_faces, replace=True)
    assert win.workspace_zone.count_badge.text() == "8"

    # 3. Simulate drag-and-drop reordering in Workspace (move row 7 -> row 0)
    before_first = win.workspace_zone.items()[0].emoji_id
    before_last = win.workspace_zone.items()[7].emoji_id
    win.workspace_zone._handle_reordered([7], 0)
    assert win.workspace_zone.items()[0].emoji_id == before_last
    assert win.workspace_zone.items()[1].emoji_id == before_first

    # 4. Reverse and verify Workspace order persists
    win.workspace_zone._reverse_order()
    assert win.workspace_zone.items()[-1].emoji_id == before_last
    assert len(win.workspace_store.workspace_items) == 8

    # 5. Add local PNG file to UploadZone and click the upload button
    img_path = tmp_path / "local_test.png"
    img_path.write_bytes(render_sample_png((80, 180, 250), (15, 23, 42), 1))
    win._add_files_to_upload([str(img_path)])
    assert win.upload_zone.count_badge.text() == "1"

    win.upload_zone.btn_start.click()
    _pump_until(app, lambda: win._active_worker is None and len(win._qq_faces) == 9)
    assert win.upload_zone.items()[0].status == "success"

    # 6. Wait for thumbnails & test ReorderSyncWorker directly
    from app.core.workers import ReorderSyncWorker

    target_ids = [x.emoji_id for x in win.workspace_zone.items() if x.emoji_id]
    reorder_worker = ReorderSyncWorker(win._backend(), win.config_store, target_ids, {}, win)
    win._run_batch_worker("同步排序", reorder_worker, refresh_qq_on_done=True)
    _pump_until(app, lambda: win._active_worker is None and win._qq_faces[0].emoji_id == target_ids[0])
    assert [f.emoji_id for f in win._qq_faces[:8]] == target_ids

    # 7. View mode switching & Light/Dark theme toggle
    win._set_view_mode("workspace")
    assert win.workspace_zone.isVisible()
    assert not win.export_zone.isVisible()
    win._set_view_mode("split")
    assert win.export_zone.isVisible() and win.workspace_zone.isVisible() and win.upload_zone.isVisible()

    win._toggle_theme()
    assert win.config_store.get().theme == "light"
    win._toggle_theme()
    assert win.config_store.get().theme == "dark"

    # Let thumbnails finish painting
    _pump_until(app, lambda: win.export_zone.grid.grid_model().get_pixmap(win._qq_faces[0].emoji_id) is not None)

    win.close()
    win.deleteLater()
    app.processEvents()


def _encrypted_sample_gif() -> bytes:
    img = Image.new("RGBA", (18, 18), (220, 60, 140, 255))
    buf = io.BytesIO()
    img.save(buf, format="GIF")
    raw = bytearray(buf.getvalue())
    for offset in range(0, len(raw), 50):
        for i in range(offset, min(offset + 20, len(raw))):
            raw[i] ^= 0xFF
    return bytes(raw)


def test_local_qq_account_dropdown_pull_and_workspace_transfer(tmp_path: Path, monkeypatch):
    tc_root = tmp_path / "Tencent Files"

    # Offline older account 11111111 with 1 sticker
    acc1_db = tc_root / "11111111" / "nt_qq" / "nt_db"
    acc1_db.mkdir(parents=True)
    (acc1_db / "nt_msg.db").write_bytes(b"db1")
    acc1_pe = tc_root / "11111111" / "nt_qq" / "nt_data" / "Emoji" / "personal_emoji"
    acc1_pe.mkdir(parents=True)
    (acc1_pe / "alpha.png").write_bytes(render_sample_png((10, 120, 220), (250, 250, 250), 1))

    # Logged-in account 22222222 with 2 personal_emoji + 1 marketface
    acc2_db = tc_root / "22222222" / "nt_qq" / "nt_db"
    acc2_db.mkdir(parents=True)
    (acc2_db / "nt_msg.db").write_bytes(b"db2")
    acc2_pe = tc_root / "22222222" / "nt_qq" / "nt_data" / "Emoji" / "personal_emoji"
    acc2_pe.mkdir(parents=True)
    (acc2_pe / "beta1.png").write_bytes(render_sample_png((240, 90, 90), (20, 20, 20), 2))
    (acc2_pe / "beta2.png").write_bytes(render_sample_png((60, 200, 130), (20, 20, 20), 3))
    acc2_mf = tc_root / "22222222" / "nt_qq" / "nt_data" / "Emoji" / "marketface" / "setA"
    acc2_mf.mkdir(parents=True)
    (acc2_mf / "mf_sticker").write_bytes(_encrypted_sample_gif())

    monkeypatch.setattr(
        scanner,
        "find_locking_qq_pid",
        lambda p: 8888 if "22222222" in str(p) else None,
    )

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    (data_dir / "config.json").write_text(
        json.dumps(
            {
                "mode": "snowluma",
                "pull_source": "local_qq",
                "tencent_files_dir": str(tc_root),
                "snowluma_url": "http://127.0.0.1:1",
                "timeout_ms": 1000,
            }
        ),
        encoding="utf-8",
    )

    app = QApplication.instance() or QApplication([])
    win = MainWindow(data_dir=data_dir, enable_network_lookup=False, enable_snowluma_autostart=False)
    win.show()

    # Logged-in QQ account 22222222 should be auto-selected and its 2 personal stickers loaded
    _pump_until(app, lambda: win.export_zone.user_combo.count() == 2 and len(win._qq_faces) == 2)
    assert win.export_zone.user_combo.currentData() == "22222222"
    assert "[已登录]" in win.export_zone.user_combo.currentText()
    assert win.export_zone.category_combo.currentData() == "personal_emoji"
    assert not win.offline_banner.isVisible()

    # Switch dropdown to account 11111111 -> loads 1 sticker
    idx_111 = win.export_zone.user_combo.findData("11111111")
    assert idx_111 >= 0
    win.export_zone.user_combo.setCurrentIndex(idx_111)
    _pump_until(app, lambda: len(win._qq_faces) == 1 and win._qq_faces[0].desc == "alpha")

    # Switch back to 22222222 and change category to marketface
    idx_222 = win.export_zone.user_combo.findData("22222222")
    win.export_zone.user_combo.setCurrentIndex(idx_222)
    _pump_until(app, lambda: len(win._qq_faces) == 2)

    cat_mf = win.export_zone.category_combo.findData("marketface")
    assert cat_mf >= 0
    win.export_zone.category_combo.setCurrentIndex(cat_mf)
    _pump_until(app, lambda: len(win._qq_faces) == 1 and win._qq_faces[0].category == "marketface")
    _pump_until(app, lambda: win.export_zone.grid.grid_model().get_pixmap(win._qq_faces[0].emoji_id) is not None)

    # Send decrypted marketface sticker into Workspace -> becomes staged local GIF ready for upload
    win._send_qq_to_workspace(win._qq_faces, replace=True)
    ws_items = win.workspace_zone.items()
    assert len(ws_items) == 1
    assert ws_items[0].source == "local"
    assert ws_items[0].ext == "gif"

    # Once pull + thumbnails finish, pull progress bar should auto-hide
    _pump_until(app, lambda: not win.export_zone.pull_progress_box.isVisible())

    win.close()
    win.deleteLater()
    app.processEvents()


def test_pull_progress_bar_visibility_and_worker_signals(tmp_path: Path):
    app = QApplication.instance() or QApplication([])
    win = _make_stub_window(tmp_path / "data")
    win.show()

    _pump_until(
        app,
        lambda: len(win._qq_faces) == 8
        and not win._pending_pull_ids
        and not win.export_zone.pull_progress_box.isVisible(),
    )

    # Busy (indeterminate) state
    win.export_zone.set_loading(True, "正在连接数据源...")
    assert win.export_zone.pull_progress_box.isVisibleTo(win)
    assert win.export_zone.pull_progress_bar.maximum() == 0
    assert win.export_zone.pull_progress_pct.text() == "进行中"

    # Determinate progress state
    win.export_zone.set_pull_progress(5, 10, "正在读取表情并计算 MD5...")
    assert win.export_zone.pull_progress_box.isVisibleTo(win)
    assert win.export_zone.pull_progress_bar.maximum() == 10
    assert win.export_zone.pull_progress_bar.value() == 5
    assert win.export_zone.pull_progress_pct.text() == "5 / 10 (50%)"

    # Clearing hides progress bar cleanly
    win.export_zone.set_loading(False)
    assert not win.export_zone.pull_progress_box.isVisible()

    # Clicking refresh triggers FetchQQFacesWorker progress & hides again on completion
    seen_progress: list[tuple[int, int, str]] = []
    orig_set_progress = win.export_zone.set_pull_progress

    def _spy(cur: int, tot: int, msg: str = "") -> None:
        seen_progress.append((cur, tot, msg))
        orig_set_progress(cur, tot, msg)

    win.export_zone.set_pull_progress = _spy  # type: ignore[method-assign]
    win.export_zone.btn_refresh.click()
    _pump_until(app, lambda: len(seen_progress) >= 2 and not win.export_zone.pull_progress_box.isVisible())
    assert seen_progress[0][0] == 0

    win.close()
    win.deleteLater()
    app.processEvents()


def test_ui_autostart_installs_and_launches_snowluma(tmp_path: Path, monkeypatch):
    from app.core import workers as wk
    from app.core.models import ConnectionStatus

    install_target = tmp_path / "exe_runtime" / "SnowLuma"
    installed_called: list[Path] = []
    started_dirs: list[Path] = []
    stopped = []

    def _fake_detect(_configured: str = "", runtime_base_dir=None):
        if (install_target / "index.mjs").is_file():
            return install_target
        return None

    def _fake_install(target_dir, progress_cb=None, cancel_check=None, release_info=None):
        p = Path(target_dir)
        p.mkdir(parents=True, exist_ok=True)
        (p / "index.mjs").write_text("// fake", encoding="utf-8")
        (p / "node.exe").write_bytes(b"fake")
        if progress_cb:
            progress_cb(50, 100, "正在下载模拟安装包...")
            progress_cb(100, 100, "正在解压安装 SnowLuma...")
        installed_called.append(p)
        return p

    monkeypatch.setattr(wk, "resolve_default_snowluma_install_dir", lambda: install_target)
    monkeypatch.setattr(wk, "detect_snowluma_dir", _fake_detect)
    monkeypatch.setattr(wk, "install_snowluma_into_dir", _fake_install)
    monkeypatch.setattr(wk, "probe_webui_alive", lambda _port=5099, timeout_sec=1.5: len(started_dirs) > 0)

    # First check offline (before start), second check online (after start)
    from app.core.snowluma_client import SnowLumaHttpBackend

    def _fake_check(self):
        if started_dirs:
            return ConnectionStatus(mode="snowluma", online=True, uin="2550419068", nickname="LumaUser")
        return ConnectionStatus(mode="snowluma", online=False, message="offline")

    monkeypatch.setattr(SnowLumaHttpBackend, "check_connection", _fake_check)
    monkeypatch.setattr(SnowLumaHttpBackend, "fetch_custom_face_details", lambda self, count=500: [])

    from app.core.snowluma_runtime import SnowLumaProcessManager

    def _fake_start(self, sl_dir, http_port=3000, log_file=None, extra_env=None):
        started_dirs.append(Path(sl_dir))
        self._owned_by_us = True
        return None  # type: ignore[return-value]

    monkeypatch.setattr(SnowLumaProcessManager, "start", _fake_start)
    monkeypatch.setattr(SnowLumaProcessManager, "is_running", lambda self: len(started_dirs) > 0)
    monkeypatch.setattr(SnowLumaProcessManager, "exit_code", lambda self: None)
    monkeypatch.setattr(SnowLumaProcessManager, "stop", lambda self, timeout_sec=3.0: stopped.append(True))

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    (data_dir / "config.json").write_text(
        json.dumps(
            {
                "mode": "snowluma",
                "pull_source": "snowluma",
                "auto_start_snowluma": True,
                "auto_install_snowluma": True,
            }
        ),
        encoding="utf-8",
    )

    app = QApplication.instance() or QApplication([])
    win = MainWindow(data_dir=data_dir, enable_network_lookup=False, enable_snowluma_autostart=True)
    win.show()

    _pump_until(app, lambda: win._connection is not None and win._connection.online and win._ensure_worker is None)

    assert installed_called == [install_target]
    assert started_dirs == [install_target]
    assert win.config_store.get().snowluma_dir == str(install_target)
    assert win.config_store.get().access_token != ""
    assert (install_target / "config" / "onebot.json").is_file()
    assert not win.offline_banner.isVisible()

    win.close()
    win.deleteLater()
    app.processEvents()
    assert stopped == [True]


def test_default_maximized_and_splitter_proportions(tmp_path: Path):
    app = QApplication.instance() or QApplication([])
    win = _make_stub_window(tmp_path / "data")
    win.show()
    _pump_until(app, lambda: len(win._qq_faces) == 8)

    # Window starts maximized by default
    assert win.isMaximized() is True

    # Simulate a typical desktop viewport (1600x900) and verify Export/Upload sit at minimum
    # while Workspace occupies the majority of the screen
    win.showNormal()
    win.resize(1600, 900)
    app.processEvents()
    win._apply_default_splitter_sizes()
    app.processEvents()

    sizes = win.splitter.sizes()
    assert len(sizes) == 3
    left_w, center_w, right_w = sizes
    assert left_w == win.export_zone.minimumSizeHint().width()
    assert right_w == win.upload_zone.minimumSizeHint().width()
    assert center_w > left_w * 2
    assert center_w > right_w * 2

    win.close()
    win.deleteLater()
    app.processEvents()


def test_workspace_sort_by_name_and_time_toggle(tmp_path: Path):
    from PySide6.QtWidgets import QPushButton

    from app.core.models import StagedItem

    app = QApplication.instance() or QApplication([])
    win = _make_stub_window(tmp_path / "data")
    win.show()
    _pump_until(app, lambda: len(win._qq_faces) == 8)

    # Check button ordering in Workspace subbar: 按备注排序 -> 按名称排序 -> 按时间排序
    chips = [b.text() for b in win.workspace_zone.findChildren(QPushButton) if b.property("variant") == "chip"]
    idx_desc = chips.index("按备注排序")
    assert chips[idx_desc + 1] == "按名称排序"
    assert chips[idx_desc + 2] == "按时间排序"

    # Stage 3 items with distinct desc, file_name, and added_at timestamps
    items = [
        StagedItem(
            id="s-mid",
            source="local",
            md5="m2",
            desc="B_备注",
            file_name="charlie.png",
            mime_type="image/png",
            ext="png",
            size_bytes=10,
            added_at=2000.0,
        ),
        StagedItem(
            id="s-new",
            source="local",
            md5="m3",
            desc="C_备注",
            file_name="alpha.png",
            mime_type="image/png",
            ext="png",
            size_bytes=10,
            added_at=3000.0,
        ),
        StagedItem(
            id="s-old",
            source="local",
            md5="m1",
            desc="A_备注",
            file_name="bravo.png",
            mime_type="image/png",
            ext="png",
            size_bytes=10,
            added_at=1000.0,
        ),
    ]
    win.workspace_zone.set_items(items)

    # Sort by name -> alpha, bravo, charlie
    win.workspace_zone.btn_sort_name.click()
    assert [x.file_name for x in win.workspace_zone.items()] == ["alpha.png", "bravo.png", "charlie.png"]

    # First click on 按时间排序 -> ascending (oldest first)
    win.workspace_zone.btn_sort_time.click()
    assert [x.id for x in win.workspace_zone.items()] == ["s-old", "s-mid", "s-new"]
    assert "↑" in win.workspace_zone.btn_sort_time.text()

    # Second click on 按时间排序 -> descending (newest first)
    win.workspace_zone.btn_sort_time.click()
    assert [x.id for x in win.workspace_zone.items()] == ["s-new", "s-mid", "s-old"]
    assert "↓" in win.workspace_zone.btn_sort_time.text()

    # Third click toggles back to ascending
    win.workspace_zone.btn_sort_time.click()
    assert [x.id for x in win.workspace_zone.items()] == ["s-old", "s-mid", "s-new"]
    assert "↑" in win.workspace_zone.btn_sort_time.text()

    # Switching back to 按备注排序 resets time sort direction so next time click is ascending again
    btn_desc = next(b for b in win.workspace_zone.findChildren(QPushButton) if b.text() == "按备注排序")
    btn_desc.click()
    assert [x.desc for x in win.workspace_zone.items()] == ["A_备注", "B_备注", "C_备注"]
    assert win.workspace_zone.btn_sort_time.text() == "按时间排序"

    win.workspace_zone.btn_sort_time.click()
    assert [x.id for x in win.workspace_zone.items()] == ["s-old", "s-mid", "s-new"]

    # Also verify scan_local_directory preserves source file modification times
    scan_dir = tmp_path / "scan_times"
    scan_dir.mkdir()
    f_old = scan_dir / "z_older.png"
    f_new = scan_dir / "a_newer.png"
    f_old.write_bytes(render_sample_png((10, 20, 30), (240, 240, 240), 1))
    f_new.write_bytes(render_sample_png((50, 120, 200), (240, 240, 240), 2))
    os.utime(f_old, (1700000100, 1700000100))
    os.utime(f_new, (1700000900, 1700000900))
    win.workspace_zone._clear_all()
    win._scan_dir_to_workspace(str(scan_dir))
    win.workspace_zone.btn_sort_time.click()
    assert [x.file_name for x in win.workspace_zone.items()] == ["z_older.png", "a_newer.png"]

    win.close()
    win.deleteLater()
    app.processEvents()


def test_upload_zone_target_banner_and_account_switch(tmp_path: Path, monkeypatch):
    from app.core.models import ConnectionStatus
    from app.core.snowluma_client import SnowLumaHttpBackend
    from app.core.snowluma_webui import SnowLumaAccountCandidate
    from app.ui.dialogs import SnowLumaAccountSwitchDialog

    monkeypatch.setattr(SnowLumaHttpBackend, "fetch_custom_face_details", lambda self, count=500: [])

    app = QApplication.instance() or QApplication([])
    win = _make_stub_window(tmp_path / "data")
    win.show()
    _pump_until(app, lambda: win._connection is not None and win._connection.online)

    # Connected account explicitly indicates upload goes to the logged-in account
    assert "已登录账号" in win.upload_zone.target_label.text()
    assert "按住Ctrl进行多选" in win.export_zone.sel_hint_label.text()
    assert "按住Ctrl进行多选" in win.workspace_zone.sub_label.text()
    assert "按住Ctrl进行多选" in win.upload_zone.sub_label.text()
    assert "2550419068" in win.upload_zone.target_label.text()
    assert win.upload_zone.minimumSizeHint().width() <= 325
    assert win.export_zone.minimumSizeHint().width() <= 325
    assert win.btn_switch_account.text() == "换号"

    # Switching SnowLuma account updates top-right badge, Upload Zone notice, and config_store
    status_b = ConnectionStatus(mode="snowluma", online=True, uin="888777666", nickname="测试小号B")
    win._on_snowluma_account_switched(status_b, "http://127.0.0.1:3015", "tok-b", "SL!Pw123456")
    _pump_until(app, lambda: "888777666" in win.conn_label.text())

    assert "测试小号B (888777666)" in win.conn_label.text()
    target_txt = win.upload_zone.target_label.text()
    assert "将导入已登录账号" in target_txt
    assert "测试小号B (888777666)" in target_txt
    assert "QQ 收藏" in target_txt
    saved = win.config_store.get()
    assert saved.snowluma_url == "http://127.0.0.1:3015"
    assert saved.access_token == "tok-b"
    assert saved.snowluma_webui_password == "SL!Pw123456"

    # Verify SnowLumaAccountSwitchDialog lists candidates and triggers switch cleanly
    from app.core import workers as wk

    cands = [
        SnowLumaAccountCandidate(uin="888777666", nickname="测试小号B", is_current=True, snowluma_connected=True),
        SnowLumaAccountCandidate(uin="999000111", nickname="小号C", process_running=True, process_pid=303),
    ]
    # Clear saved password & write SnowLuma child log to verify automatic password pre-fill & toggle
    from PySide6.QtWidgets import QLineEdit

    win.config_store.update(snowluma_webui_password="")
    (win.data_dir / "snowluma-child.log").write_text(
        "22:34:32 INFO [WebUI] initial credentials: user=admin password=80683cbff925ba8a\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(
        wk,
        "gather_snowluma_account_candidates",
        lambda **kwargs: (cands, True, "", "SL!Upgraded99"),
    )
    monkeypatch.setattr(
        wk,
        "switch_snowluma_account",
        lambda **kwargs: (
            "http://127.0.0.1:3018",
            "tok-c",
            ConnectionStatus(mode="snowluma", online=True, uin="999000111", nickname="小号C"),
            "SL!Upgraded99",
        ),
    )

    dlg = SnowLumaAccountSwitchDialog(win.config_store, win._connection, parent=win)
    dlg.account_switched.connect(win._on_snowluma_account_switched)
    # Pre-filled from log immediately upon opening dialog
    assert dlg.edit_webui_pw.text() == "80683cbff925ba8a"
    assert dlg.edit_webui_pw.echoMode() == QLineEdit.EchoMode.Password
    dlg.btn_toggle_pw.click()
    assert dlg.edit_webui_pw.echoMode() == QLineEdit.EchoMode.Normal
    dlg.btn_toggle_pw.click()
    assert dlg.edit_webui_pw.echoMode() == QLineEdit.EchoMode.Password

    dlg.show()
    _pump_until(app, lambda: dlg.account_list.count() == 2 and dlg._discover_worker is None)

    # Upgraded permanent password automatically syncs into box and config_store
    assert dlg.edit_webui_pw.text() == "SL!Upgraded99"
    assert win.config_store.get().snowluma_webui_password == "SL!Upgraded99"

    assert "888777666" in dlg.account_list.item(0).text()
    assert "999000111" in dlg.account_list.item(1).text()
    dlg.account_list.setCurrentRow(1)
    assert dlg.edit_target_uin.text() == "999000111"

    dlg.btn_switch.click()
    _pump_until(app, lambda: not dlg.isVisible() and "999000111" in win.conn_label.text())

    assert "小号C (999000111)" in win.upload_zone.target_label.text()
    assert win.config_store.get().snowluma_url == "http://127.0.0.1:3018"

    dlg.deleteLater()
    win.close()
    win.deleteLater()
    app.processEvents()


def test_workspace_thumbnail_zoom_bounds_and_persistence(tmp_path: Path):
    from app.ui.meme_grid import MemeCardDelegate

    app = QApplication.instance() or QApplication([])
    data_dir = tmp_path / "data"
    win = _make_stub_window(data_dir)
    win.show()
    _pump_until(app, lambda: len(win._qq_faces) == 8)

    wz = win.workspace_zone
    assert wz.card_size() == MemeCardDelegate.DEFAULT_CARD_W == 122
    assert wz.btn_zoom_reset.text() == "100%"
    assert wz.btn_zoom_out.isEnabled() is True
    assert wz.btn_zoom_in.isEnabled() is True

    # Enlarge step by step up to upper limit
    for _ in range(10):
        wz.btn_zoom_in.click()
    assert wz.card_size() == MemeCardDelegate.MAX_CARD_W == 242
    assert wz.btn_zoom_in.isEnabled() is False
    assert wz.btn_zoom_out.isEnabled() is True
    assert win.config_store.get().workspace_card_size == 242

    # Reset button restores default 122px (100%)
    wz.btn_zoom_reset.click()
    assert wz.card_size() == 122
    assert wz.btn_zoom_reset.text() == "100%"

    # Shrink step by step down to lower limit
    for _ in range(10):
        wz.btn_zoom_out.click()
    assert wz.card_size() == MemeCardDelegate.MIN_CARD_W == 82
    assert wz.btn_zoom_out.isEnabled() is False
    assert wz.btn_zoom_in.isEnabled() is True
    assert win.config_store.get().workspace_card_size == 82

    # Ctrl+wheel signal also steps thumbnail size cleanly
    wz.grid.zoom_step_requested.emit(1)
    assert wz.card_size() == 82 + MemeCardDelegate.CARD_STEP == 102
    assert win.config_store.get().workspace_card_size == 102

    win.close()
    win.deleteLater()
    app.processEvents()

    # Re-opening MainWindow restores persisted card size
    win2 = _make_stub_window(data_dir)
    assert win2.workspace_zone.card_size() == 102
    assert win2.workspace_zone.btn_zoom_reset.text() == f"{round(102 * 100 / 122)}%"
    win2.close()
    win2.deleteLater()
    app.processEvents()


def test_about_page_navigation_links_and_update_flow(tmp_path: Path, monkeypatch):
    from PySide6.QtWidgets import QFrame

    from app.core import app_updater as upd

    monkeypatch.setattr(
        upd,
        "check_latest_app_release",
        lambda **kwargs: upd.AppUpdateInfo(
            current_version=upd.APP_VERSION,
            latest_version="0.9.9",
            has_update=True,
            release_name="QQMemeManager v0.9.9",
            release_notes="更新内容：新增特性与修复",
            html_url=upd.GITHUB_RELEASES_URL,
            asset_name="MemeManager.exe",
            asset_size=1024 * 1024,
            download_urls=["http://127.0.0.1:9/MemeManager.exe"],
        ),
    )

    fake_downloaded = tmp_path / "MemeManager.exe"
    fake_downloaded.write_bytes(b"MZ" + b"\x00" * 2048)
    monkeypatch.setattr(upd, "download_app_update", lambda info, dest, progress_cb=None, cancel_check=None: fake_downloaded)

    app = QApplication.instance() or QApplication([])
    win = _make_stub_window(tmp_path / "data")
    win.show()
    _pump_until(app, lambda: len(win._qq_faces) == 8)

    # Top segmented header includes "关于本项目" right after "上传区"
    seg_keys = list(win.view_buttons.keys())
    assert seg_keys == ["split", "export", "workspace", "upload", "about"]
    assert win.view_buttons["about"].text() == "关于本项目"

    # Clicking "关于本项目" switches stacked widget & triggers initial update check
    win.view_buttons["about"].click()
    _pump_until(
        app,
        lambda: win.main_stack.currentWidget() is win.about_page and "0.9.9" in win.about_page.update_state_badge.text(),
    )

    # Verify update card sits at the top of the About page and shows GrainRR links
    upd_card = win.about_page.findChild(QFrame, "UpdateHeroCard")
    assert upd_card is not None
    assert upd_card.y() <= 40
    assert win.about_page.btn_download_update.isEnabled() is True
    assert "发现新版本 v0.9.9" in win.about_page.update_state_badge.text()

    all_text = " ".join(lbl.text() for lbl in win.about_page.findChildren(type(win.conn_label)))
    assert "https://github.com/GrainRR" in all_text
    assert "https://github.com/GrainRR/QQMemeManager" in all_text

    # Switching back to "三区工作台" restores main splitter cleanly
    win.view_buttons["split"].click()
    assert win.main_stack.currentWidget() is win.splitter

    win.close()
    win.deleteLater()
    app.processEvents()
