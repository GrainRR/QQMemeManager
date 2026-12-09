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
    pw = sl.generate_webui_password()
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


def _start_mock_onebot_server(uin: str, nickname: str, token: str = "") -> tuple[http.server.ThreadingHTTPServer, int]:
    class OneBotHandler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            if token and self.headers.get("Authorization") != f"Bearer {token}":
                self.send_response(401)
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length") or 0)
            _ = self.rfile.read(length) if length > 0 else b""
            if self.path == "/get_login_info":
                body = json.dumps({"status": "ok", "retcode": 0, "data": {"user_id": int(uin), "nickname": nickname}}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, format, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), OneBotHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, int(srv.server_address[1])


def test_webui_multi_account_discovery_and_switch(tmp_path: Path) -> None:
    from app.core.models import AppConfig, ConnectionStatus

    srv_a, port_a = _start_mock_onebot_server("111000111", "QQ号A", token="tok-shared")
    extra_servers: list[http.server.ThreadingHTTPServer] = []
    state = {"loaded_b": False, "saved_ports": []}
    expected_pw = "SL!AdminPass99"
    webui_token = "webui-bearer-xyz"

    class WebUIHandler(http.server.BaseHTTPRequestHandler):
        def _send_json(self, code: int, payload: dict) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _check_auth(self) -> bool:
            if self.headers.get("Authorization") != f"Bearer {webui_token}":
                self._send_json(401, {"message": "unauthorized"})
                return False
            return True

        def do_GET(self):
            if self.path == "/api/auth/state":
                self._send_json(200, {"initialized": True, "mustChangePassword": False})
                return
            if not self._check_auth():
                return
            if self.path == "/api/qq-list":
                qlist = [{"uin": "111000111", "nickname": "QQ号A"}]
                if state["loaded_b"]:
                    qlist.append({"uin": "222000222", "nickname": "QQ号B"})
                self._send_json(200, {"list": qlist})
                return
            if self.path == "/api/processes":
                self._send_json(
                    200,
                    {
                        "list": [
                            {
                                "pid": 101,
                                "status": "online",
                                "injected": True,
                                "connected": True,
                                "loggedIn": True,
                                "uin": "111000111",
                                "account": {"uin": "111000111", "nickname": "QQ号A"},
                            },
                            {
                                "pid": 202,
                                "status": "online" if state["loaded_b"] else "available",
                                "injected": state["loaded_b"],
                                "connected": state["loaded_b"],
                                "loggedIn": True,
                                "uin": "222000222" if state["loaded_b"] else "",
                                "account": {"uin": "222000222", "nickname": "QQ号B"},
                            },
                        ]
                    },
                )
                return
            if self.path == "/api/config/222000222":
                self._send_json(
                    200,
                    {
                        "config": {
                            "networks": {
                                "httpServers": [
                                    {
                                        "name": "http-default",
                                        "enabled": True,
                                        "host": "127.0.0.1",
                                        "port": port_a,
                                        "accessToken": "tok-b",
                                    }
                                ]
                            }
                        }
                    },
                )
                return
            self._send_json(404, {"message": "not found"})

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
            if self.path == "/api/login":
                if body.get("password") == expected_pw:
                    self._send_json(200, {"success": True, "token": webui_token, "mustChangePassword": False})
                else:
                    self._send_json(401, {"success": False, "message": "wrong password"})
                return
            if not self._check_auth():
                return
            if self.path == "/api/processes/202/load":
                state["loaded_b"] = True
                self._send_json(200, {"ok": True})
                return
            if self.path == "/api/config/222000222":
                new_port = int(body["networks"]["httpServers"][0]["port"])
                new_tok = str(body["networks"]["httpServers"][0]["accessToken"])
                state["saved_ports"].append(new_port)

                # Spawn live OneBot HTTP server for QQ B on the assigned port
                class HandlerB(http.server.BaseHTTPRequestHandler):
                    def do_POST(hself):
                        if new_tok and hself.headers.get("Authorization") != f"Bearer {new_tok}":
                            hself.send_response(401)
                            hself.end_headers()
                            return
                        ln = int(hself.headers.get("Content-Length") or 0)
                        _ = hself.rfile.read(ln) if ln > 0 else b""
                        raw = json.dumps({"status": "ok", "retcode": 0, "data": {"user_id": 222000222, "nickname": "QQ号B"}}).encode("utf-8")
                        hself.send_response(200)
                        hself.send_header("Content-Type", "application/json")
                        hself.send_header("Content-Length", str(len(raw)))
                        hself.end_headers()
                        hself.wfile.write(raw)

                    def log_message(hself, fmt, *args):
                        pass

                srv_b2 = http.server.ThreadingHTTPServer(("127.0.0.1", new_port), HandlerB)
                th_b = threading.Thread(target=srv_b2.serve_forever, daemon=True)
                th_b.start()
                extra_servers.append(srv_b2)
                self._send_json(200, {"saved": True, "applied": True, "config": body})
                return
            self._send_json(404, {"message": "not found"})

        def log_message(self, format, *args):
            pass

    webui_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), WebUIHandler)
    webui_port = int(webui_srv.server_address[1])
    threading.Thread(target=webui_srv.serve_forever, daemon=True).start()

    try:
        cfg = AppConfig(
            mode="snowluma",
            snowluma_url=f"http://127.0.0.1:{port_a}",
            access_token="tok-shared",
            snowluma_dir=str(tmp_path / "empty_sl"),
            snowluma_webui_password=expected_pw,
        )
        cur_conn = ConnectionStatus(mode="snowluma", online=True, uin="111000111", nickname="QQ号A")

        cands, auth_ok, _hint = sl.gather_snowluma_account_candidates(
            cfg=cfg,
            current_connection=cur_conn,
            webui_port=webui_port,
        )
        assert auth_ok is True
        by_uin = {c.uin: c for c in cands}
        assert by_uin["111000111"].is_current is True
        assert by_uin["222000222"].process_running is True
        assert by_uin["222000222"].process_pid == 202

        # Wrong password raises explicit WebUI auth error
        bad_cfg = AppConfig(mode="snowluma", snowluma_url=cfg.snowluma_url, access_token=cfg.access_token)
        with pytest.raises(sl.SnowLumaWebUIAuthError):
            sl.switch_snowluma_account(
                target_uin="222000222",
                cfg=bad_cfg,
                target_pid=202,
                webui_password="wrong",
                webui_port=webui_port,
            )

        # Valid switch injects pid 202, resolves port conflict cleanly, and verifies QQ B online
        next_url, next_tok, status, used_pw = sl.switch_snowluma_account(
            target_uin="222000222",
            cfg=cfg,
            target_pid=202,
            webui_port=webui_port,
        )
        assert state["loaded_b"] is True
        assert len(state["saved_ports"]) == 1
        assert state["saved_ports"][0] != port_a
        assert next_url == f"http://127.0.0.1:{state['saved_ports'][0]}"
        assert next_tok == "tok-b"
        assert status.online is True
        assert status.uin == "222000222"
        assert status.nickname == "QQ号B"
        assert used_pw == expected_pw
    finally:
        webui_srv.shutdown()
        webui_srv.server_close()
        srv_a.shutdown()
        srv_a.server_close()
        for es in extra_servers:
            es.shutdown()
            es.server_close()
