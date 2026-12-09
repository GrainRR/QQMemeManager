import base64
import http.server
import json
import threading
import zipfile
from pathlib import Path

from app.core.models import AppConfig
from app.core.reorder_planner import compute_move_to_front_plan
from app.core.snowluma_client import SnowLumaHttpBackend
from app.core.storage import ConfigStore, MediaCache, WorkspaceStore, scan_local_directory, write_zip_archive
from tests.fake_backend import FakeFaceBackend, render_sample_png


def test_fake_backend_and_storage_roundtrip(tmp_path: Path):
    data_dir = tmp_path / "data"
    # Legacy mock mode/pull_source values cleanly normalize to supported snowluma / local_qq
    cfg_store = ConfigStore(data_dir, {"mode": "mock", "pull_source": "mock"})
    assert cfg_store.get().mode == "snowluma"
    assert cfg_store.get().pull_source == "local_qq"

    ws_store = WorkspaceStore(data_dir)
    cache = MediaCache(data_dir)
    backend = FakeFaceBackend(seed_samples=True)

    faces = backend.fetch_custom_face_details(100)
    assert len(faces) == 8

    # Cache and export ZIP
    records = []
    for idx, f in enumerate(faces[:3]):
        raw = cache.get_or_fetch(f.emoji_id, lambda face=f: backend.fetch_image_bytes(face))
        records.append((idx, f.emoji_id, f.md5, f.desc, raw))

    zip_path = tmp_path / "export.zip"
    count = write_zip_archive(str(zip_path), records, uin=backend.uin)
    assert count == 3

    extract_dir = tmp_path / "extracted"
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(extract_dir)

    scanned, skipped = scan_local_directory(str(extract_dir), ws_store)
    assert skipped == 0
    assert len(scanned) == 3
    assert [s.desc for s in scanned] == [f.desc for f in faces[:3]]

    # Reorder sync via plan
    reversed_ids = [f.emoji_id for f in reversed(faces)]
    plan = compute_move_to_front_plan([f.emoji_id for f in faces], reversed_ids)
    for eid in plan.moves:
        backend.move_custom_face_to_front(eid)
    after_reorder = backend.fetch_custom_face_details(100)
    assert [f.emoji_id for f in after_reorder] == reversed_ids

    # Upload new sticker
    new_png = render_sample_png((10, 200, 100), (20, 20, 20), 2)
    b64 = "base64://" + base64.b64encode(new_png).decode("ascii")
    new_id = backend.add_custom_face(b64, "测试新增")
    after_upload = backend.fetch_custom_face_details(100)
    assert after_upload[0].emoji_id == new_id
    assert after_upload[0].desc == "测试新增"

    # Delete it
    backend.delete_custom_face(new_id)
    assert len(backend.fetch_custom_face_details(100)) == 8


def test_snowluma_http_backend_protocol(tmp_path: Path):
    recorded: list[tuple[str, str | None, dict]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            recorded.append((self.path, self.headers.get("Authorization"), body))
            data = None
            if self.path == "/get_login_info":
                data = {"user_id": 2550419068, "nickname": "Tester"}
            elif self.path == "/get_status":
                data = {"online": True}
            elif self.path == "/fetch_custom_face_detail":
                data = [
                    {
                        "emoji_id": "2550419068_0_0_0_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA_0_0",
                        "url": "https://p.qpic.cn/qq_expression/2550419068/2550419068_0_0_0_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA_0_0/0",
                        "md5": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
                        "desc": "测试",
                    }
                ]
            elif self.path == "/add_custom_face":
                data = {"emoji_id": "2550419068_0_0_0_BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB_0_0"}

            payload = json.dumps({"status": "ok", "retcode": 0, "data": data}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        cfg = AppConfig(
            mode="snowluma",
            snowluma_url=f"http://127.0.0.1:{port}",
            access_token="token-xyz",
            timeout_ms=5000,
        )
        backend = SnowLumaHttpBackend(lambda: cfg)
        status = backend.check_connection()
        assert status.online is True
        assert status.uin == "2550419068"

        faces = backend.fetch_custom_face_details(200)
        assert len(faces) == 1 and faces[0].desc == "测试"

        new_id = backend.add_custom_face("base64://AAAA", "新备注")
        assert new_id == "2550419068_0_0_0_BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB_0_0"

        backend.move_custom_face_to_front(new_id)
        backend.delete_custom_face(new_id)

        assert all(auth == "Bearer token-xyz" for _, auth, _ in recorded)
        assert [p for p, _, _ in recorded] == [
            "/get_login_info",
            "/get_status",
            "/fetch_custom_face_detail",
            "/add_custom_face",
            "/modify_custom_face",
            "/move_custom_face_to_front",
            "/delete_custom_face",
        ]
    finally:
        server.shutdown()
        server.server_close()


def test_snowluma_offline_status():
    cfg = AppConfig(mode="snowluma", snowluma_url="http://127.0.0.1:1", timeout_ms=1000)
    status = SnowLumaHttpBackend(lambda: cfg).check_connection()
    assert status.online is False
