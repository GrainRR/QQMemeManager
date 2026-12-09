from __future__ import annotations

import http.server
import io
import json
import sys
import threading
import zipfile
from pathlib import Path

import pytest

from app.core import snowluma_runtime as sl


def _build_fake_snowluma_zip(with_wrapper_dir: bool = True) -> bytes:
    buf = io.BytesIO()
    prefix = "SnowLuma-v2.4.2-win-x64/" if with_wrapper_dir else ""
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{prefix}index.mjs", "console.log('snowluma mock');\n")
        zf.writestr(f"{prefix}node.exe", "MZ-fake-node-binary")
        zf.writestr(f"{prefix}EULA.md", "# EULA\n")
    return buf.getvalue()


def test_node_version_compatibility_check() -> None:
    assert sl.is_supported_snowluma_node_version("v24.15.0") is False
    assert sl.is_supported_snowluma_node_version("24.22.0") is False
    assert sl.is_supported_snowluma_node_version("v24.22.1") is True
    assert sl.is_supported_snowluma_node_version("v24.25.0") is True
    assert sl.is_supported_snowluma_node_version("26.12.0") is False
    assert sl.is_supported_snowluma_node_version("26.12.1") is True
    assert sl.is_supported_snowluma_node_version("v27.0.0") is True
    assert sl.is_supported_snowluma_node_version("invalid") is False


def test_detect_snowluma_dir_priority_and_validation(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(sl, "find_compatible_system_node", lambda: None)

    base = tmp_path / "app_run"
    default_sl = base / "SnowLuma"
    default_sl.mkdir(parents=True)
    (default_sl / "index.mjs").write_text("// entry", encoding="utf-8")
    (default_sl / "node.exe").write_bytes(b"fake")

    custom_sl = tmp_path / "custom_sl"
    custom_sl.mkdir(parents=True)
    (custom_sl / "index.mjs").write_text("// custom", encoding="utf-8")
    (custom_sl / "node.exe").write_bytes(b"fake")

    # Lite folder without node.exe and without compatible system Node should be rejected
    lite_sl = tmp_path / "lite_sl"
    lite_sl.mkdir(parents=True)
    (lite_sl / "index.mjs").write_text("// lite", encoding="utf-8")
    assert sl.is_valid_snowluma_dir(lite_sl) is False

    assert sl.detect_snowluma_dir("", runtime_base_dir=base) == default_sl
    assert sl.detect_snowluma_dir(str(custom_sl), runtime_base_dir=base) == custom_sl


def test_onebot_config_creation_and_token_sync(tmp_path: Path) -> None:
    sl_dir = tmp_path / "SnowLuma"
    sl_dir.mkdir(parents=True)
    (sl_dir / "index.mjs").write_text("// entry", encoding="utf-8")
    (sl_dir / "node.exe").write_bytes(b"fake")

    # 1. Fresh install writes config/onebot.json with known port & generated token
    url, token = sl.ensure_snowluma_onebot_config(sl_dir, "http://127.0.0.1:3010", "", "")
    assert url == "http://127.0.0.1:3010"
    assert len(token) >= 16
    written = json.loads((sl_dir / "config" / "onebot.json").read_text(encoding="utf-8"))
    assert written["networks"]["httpServers"][0]["port"] == 3010
    assert written["networks"]["httpServers"][0]["accessToken"] == token

    # 2. Existing per-UIN file overrides global template cleanly
    per_uin = {
        "mode": "snapshot",
        "networks": {
            "httpServers": [
                {
                    "name": "http-default",
                    "enabled": True,
                    "host": "127.0.0.1",
                    "port": 3022,
                    "accessToken": "per-uin-secret-token",
                }
            ]
        },
    }
    (sl_dir / "config" / "onebot_2550419068.json").write_text(json.dumps(per_uin), encoding="utf-8")
    url2, token2 = sl.ensure_snowluma_onebot_config(
        sl_dir, "http://127.0.0.1:3010", "", target_uin="2550419068"
    )
    assert url2 == "http://127.0.0.1:3022"
    assert token2 == "per-uin-secret-token"


def test_extract_zip_rejects_path_traversal(tmp_path: Path) -> None:
    bad_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../escape.txt", "boom")

    with pytest.raises(ValueError, match="非法压缩包路径"):
        sl._extract_zip_safely(bad_zip, tmp_path / "out")


def test_install_snowluma_over_http_and_flatten(tmp_path: Path) -> None:
    zip_bytes = _build_fake_snowluma_zip(with_wrapper_dir=True)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(len(zip_bytes)))
            self.end_headers()
            self.wfile.write(zip_bytes)

        def log_message(self, format, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        release = sl.SnowLumaReleaseInfo(
            version="v2.4.2",
            asset_name="SnowLuma-v2.4.2-win-x64.zip",
            download_urls=[f"http://127.0.0.1:{port}/SnowLuma-v2.4.2-win-x64.zip"],
        )
        progress_events: list[tuple[int, int, str]] = []
        install_dir = tmp_path / "exe_dir" / "SnowLuma"
        result = sl.install_snowluma_into_dir(
            install_dir,
            progress_cb=lambda cur, tot, msg: progress_events.append((cur, tot, msg)),
            release_info=release,
        )
        assert result == install_dir
        assert (install_dir / "index.mjs").is_file()
        assert (install_dir / "node.exe").is_file()
        assert sl.is_valid_snowluma_dir(install_dir)
        assert any(tot == len(zip_bytes) for _, tot, _ in progress_events)
    finally:
        server.shutdown()
        server.server_close()


def test_process_manager_start_and_stop(tmp_path: Path, monkeypatch) -> None:
    sl_dir = tmp_path / "SnowLuma"
    sl_dir.mkdir(parents=True)
    (sl_dir / "index.mjs").write_text("// dummy", encoding="utf-8")

    env_dump = tmp_path / "spawn_env.json"
    helper_py = tmp_path / "dummy_child.py"
    helper_py.write_text(
        f"""
import json, os, time
from pathlib import Path
Path({str(env_dump)!r}).write_text(json.dumps({{
    "eula": os.environ.get("SNOWLUMA_ACCEPT_EULA"),
    "privacy": os.environ.get("SNOWLUMA_ACCEPT_PRIVACY"),
    "autoload": os.environ.get("SNOWLUMA_HOOK_AUTOLOAD"),
    "http_port": os.environ.get("SNOWLUMA_ONEBOT_HTTP_PORT"),
}}), encoding="utf-8")
print("dummy snowluma started", flush=True)
time.sleep(30)
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(sl, "resolve_snowluma_launch_cmd", lambda _d: ([sys.executable, str(helper_py)], sl_dir))

    mgr = sl.SnowLumaProcessManager()
    log_path = tmp_path / "logs" / "snowluma.log"
    mgr.start(sl_dir, http_port=3456, log_file=log_path)
    assert mgr.is_running() is True
    assert mgr.owned_by_us() is True

    # Wait briefly for child process to dump env
    import time

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and not env_dump.exists():
        time.sleep(0.05)
    assert env_dump.is_file()
    dumped = json.loads(env_dump.read_text(encoding="utf-8"))
    assert dumped == {"eula": "1", "privacy": "1", "autoload": "1", "http_port": "3456"}

    mgr.stop()
    assert mgr.is_running() is False
    assert "dummy snowluma started" in mgr.recent_log_tail()


def test_process_manager_sets_webui_bootstrap_password_env(tmp_path: Path, monkeypatch) -> None:
    from app.core.snowluma_webui import generate_webui_password

    sl_dir = tmp_path / "SnowLuma"
    sl_dir.mkdir(parents=True)
    (sl_dir / "index.mjs").write_text("// dummy", encoding="utf-8")

    env_dump = tmp_path / "pw_env.json"
    helper_py = tmp_path / "pw_child.py"
    helper_py.write_text(
        f"""
import json, os, time
from pathlib import Path
Path({str(env_dump)!r}).write_text(json.dumps({{
    "webui_pw": os.environ.get("SNOWLUMA_WEBUI_BOOTSTRAP_PASSWORD"),
}}), encoding="utf-8")
time.sleep(15)
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(sl, "resolve_snowluma_launch_cmd", lambda _d: ([sys.executable, str(helper_py)], sl_dir))
    pw = generate_webui_password()
    assert len(pw) >= 10

    mgr = sl.SnowLumaProcessManager()
    mgr.start(sl_dir, http_port=3456, webui_password=pw)
    import time

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and not env_dump.exists():
        time.sleep(0.05)
    assert env_dump.is_file()
    assert json.loads(env_dump.read_text(encoding="utf-8")) == {"webui_pw": pw}
    mgr.stop()
