from __future__ import annotations

import http.server
import json
import threading
from pathlib import Path

import pytest

from app.core import snowluma_webui as sw
from app.core.models import AppConfig, ConnectionStatus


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
                body = json.dumps(
                    {"status": "ok", "retcode": 0, "data": {"user_id": int(uin), "nickname": nickname}}
                ).encode("utf-8")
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
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, int(srv.server_address[1])


def test_webui_multi_account_discovery_and_switch(tmp_path: Path) -> None:
    srv_a, port_a = _start_mock_onebot_server("111000111", "QQ号A", token="tok-shared")
    extra_servers: list[http.server.ThreadingHTTPServer] = []
    state = {"loaded_b": False, "saved_ports": []}
    expected_pw = sw.generate_webui_password()
    assert len(expected_pw) >= 10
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

                class HandlerB(http.server.BaseHTTPRequestHandler):
                    def do_POST(hself):
                        if new_tok and hself.headers.get("Authorization") != f"Bearer {new_tok}":
                            hself.send_response(401)
                            hself.end_headers()
                            return
                        ln = int(hself.headers.get("Content-Length") or 0)
                        _ = hself.rfile.read(ln) if ln > 0 else b""
                        raw = json.dumps(
                            {"status": "ok", "retcode": 0, "data": {"user_id": 222000222, "nickname": "QQ号B"}}
                        ).encode("utf-8")
                        hself.send_response(200)
                        hself.send_header("Content-Type", "application/json")
                        hself.send_header("Content-Length", str(len(raw)))
                        hself.end_headers()
                        hself.wfile.write(raw)

                    def log_message(hself, fmt, *args):
                        pass

                srv_b2 = http.server.ThreadingHTTPServer(("127.0.0.1", new_port), HandlerB)
                threading.Thread(target=srv_b2.serve_forever, daemon=True).start()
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

        cands, auth_ok, _hint = sw.gather_snowluma_account_candidates(
            cfg=cfg,
            current_connection=cur_conn,
            webui_port=webui_port,
        )
        assert auth_ok is True
        by_uin = {c.uin: c for c in cands}
        assert by_uin["111000111"].is_current is True
        assert by_uin["222000222"].process_running is True
        assert by_uin["222000222"].process_pid == 202

        bad_cfg = AppConfig(mode="snowluma", snowluma_url=cfg.snowluma_url, access_token=cfg.access_token)
        with pytest.raises(sw.SnowLumaWebUIAuthError):
            sw.switch_snowluma_account(
                target_uin="222000222",
                cfg=bad_cfg,
                target_pid=202,
                webui_password="wrong",
                webui_port=webui_port,
            )

        next_url, next_tok, status, used_pw = sw.switch_snowluma_account(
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
