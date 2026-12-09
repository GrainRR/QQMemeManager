import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.core.snowluma_client import _render_sample_png
from app.ui.main_window import MainWindow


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
    win = MainWindow(data_dir=tmp_path / "data", initial_mode="mock")
    win.show()

    # 1. Wait for Mock connection & 8 stickers loaded
    _pump_until(app, lambda: len(win._qq_faces) == 8)
    assert win.export_zone.count_badge.text() == "8"
    assert "Mock 演示" in win.conn_label.text()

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
    img_path.write_bytes(_render_sample_png((80, 180, 250), (15, 23, 42), 1))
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
