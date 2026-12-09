from __future__ import annotations

import http.server
import json
import threading
from pathlib import Path

from app.core import app_updater as upd


def test_is_newer_version_semver() -> None:
    assert upd.is_newer_version("v0.4.0", "0.3.0") is True
    assert upd.is_newer_version("v0.3.1", "0.3.0") is True
    assert upd.is_newer_version("0.3.0", "0.3.0") is False
    assert upd.is_newer_version("v0.2.9", "0.3.0") is False


def test_check_and_download_app_update_over_http(tmp_path: Path) -> None:
    fake_exe = b"MZ" + b"\x90" * 2048

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/releases/latest":
                port = self.server.server_address[1]
                payload = json.dumps(
                    {
                        "tag_name": "v0.9.5",
                        "name": "QQMemeManager v0.9.5",
                        "body": "- 新增功能测试\n- 修复若干问题",
                        "html_url": "https://github.com/GrainRR/QQMemeManager/releases/tag/v0.9.5",
                        "assets": [
                            {
                                "name": "MemeManager.exe",
                                "size": len(fake_exe),
                                "browser_download_url": f"http://127.0.0.1:{port}/download/MemeManager.exe",
                            }
                        ],
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            if self.path == "/download/MemeManager.exe":
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(fake_exe)))
                self.end_headers()
                self.wfile.write(fake_exe)
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, format, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        info = upd.check_latest_app_release(
            current_version="0.3.0",
            api_url=f"http://127.0.0.1:{port}/releases/latest",
        )
        assert info.has_update is True
        assert info.latest_version == "0.9.5"
        assert info.asset_name == "MemeManager.exe"
        assert info.asset_size == len(fake_exe)

        info_direct = upd.AppUpdateInfo(
            current_version=info.current_version,
            latest_version=info.latest_version,
            has_update=True,
            release_name=info.release_name,
            release_notes=info.release_notes,
            html_url=info.html_url,
            asset_name="MemeManager.exe",
            asset_size=len(fake_exe),
            download_urls=[f"http://127.0.0.1:{port}/download/MemeManager.exe"],
        )
        progress_log: list[tuple[int, int]] = []
        dest = upd.download_app_update(
            info_direct,
            tmp_path / "MemeManager.exe",
            progress_cb=lambda cur, tot, _msg: progress_log.append((cur, tot)),
        )
        assert dest.is_file()
        assert dest.read_bytes() == fake_exe
        assert any(cur == len(fake_exe) for cur, _ in progress_log)
    finally:
        srv.shutdown()
        srv.server_close()
