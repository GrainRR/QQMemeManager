from __future__ import annotations

import json
import re
import secrets
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from .models import AppConfig, ConnectionStatus, LocalQQAccount
from .snowluma_client import SnowLumaHttpBackend
from .snowluma_runtime import (
    DEFAULT_WEBUI_PORT,
    _extract_first_http_server,
    detect_snowluma_dir,
    parse_url_host_port,
    read_snowluma_webui_port,
    resolve_snowluma_launch_cmd,
)


def generate_webui_password() -> str:
    """Return a strong password satisfying SnowLuma WebUI policy (upper/lower/digit/symbol, >=10 chars)."""
    return f"SL!a{secrets.token_hex(6)}9Z"


_INITIAL_CREDS_RE = re.compile(r"initial credentials:\s*(?:user=\S+\s+)?password=([^\s\r\n]+)")


def extract_webui_password_from_log_text(text: str) -> str:
    """Extract the most recent SnowLuma WebUI initial password printed in log output."""
    matches = _INITIAL_CREDS_RE.findall(text or "")
    return matches[-1].strip() if matches else ""


def detect_snowluma_webui_password_from_logs(
    data_dir: str | Path | None = None,
    snowluma_dir: str | Path | None = None,
) -> str:
    """Inspect MemeManager child log and SnowLuma logs for an initial WebUI password."""
    candidates: list[Path] = []
    if data_dir:
        candidates.append(Path(data_dir) / "snowluma-child.log")
    if snowluma_dir:
        launch = resolve_snowluma_launch_cmd(snowluma_dir)
        work_dir = launch[1] if launch else Path(snowluma_dir)
        for root in (work_dir, Path(snowluma_dir)):
            logs_dir = root / "logs"
            if logs_dir.is_dir():
                log_files = sorted(
                    logs_dir.glob("*.log"),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )
                candidates.extend(log_files[:3])

    seen: set[Path] = set()
    for path in candidates:
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        try:
            # Read at most the trailing 512 KB to avoid scanning huge historical logs.
            with open(path, "rb") as fh:
                fh.seek(0, 2)
                size = fh.tell()
                if size > 524288:
                    fh.seek(-524288, 2)
                else:
                    fh.seek(0)
                text = fh.read().decode("utf-8", errors="replace")
        except OSError:
            continue
        pw = extract_webui_password_from_log_text(text)
        if pw:
            return pw
    return ""


class SnowLumaWebUIError(RuntimeError):
    """Base error talking to SnowLuma WebUI."""


class SnowLumaWebUIAuthError(SnowLumaWebUIError):
    """Raised when SnowLuma WebUI requires authentication or rejects the password."""


@dataclass
class SnowLumaAccountCandidate:
    uin: str
    nickname: str = ""
    is_current: bool = False
    snowluma_connected: bool = False
    process_running: bool = False
    process_pid: int | None = None
    has_onebot_config: bool = False
    local_detected: bool = False
    http_url: str = ""
    access_token: str = ""


def _is_local_port_in_use(port: int) -> bool:
    """Return True if `127.0.0.1:port` already has an active listener or bound socket."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe_sock:
        probe_sock.settimeout(0.15)
        if probe_sock.connect_ex(("127.0.0.1", port)) == 0:
            return True

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as bind_sock:
        exclusive_opt = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if exclusive_opt is not None:
            try:
                bind_sock.setsockopt(socket.SOL_SOCKET, exclusive_opt, 1)
            except OSError:
                pass
        try:
            bind_sock.bind(("127.0.0.1", port))
            return False
        except OSError:
            return True


def find_free_local_port(
    preferred_ports: tuple[int, ...] = (3000,),
    start_port: int = 3010,
    end_port: int = 3080,
    exclude: set[int] | None = None,
) -> int:
    excluded = exclude or set()
    candidates = [p for p in preferred_ports if p not in excluded]
    candidates.extend(p for p in range(start_port, end_port + 1) if p not in excluded)
    for port in candidates:
        if not _is_local_port_in_use(port):
            return port
    raise RuntimeError("未找到可用的本地 OneBot HTTP 端口")


def list_snowluma_onebot_configs(snowluma_dir: str | Path | None) -> dict[str, tuple[str, int, str]]:
    """Return mapping `uin -> (url, port, token)` parsed from `config/onebot_<uin>.json`."""
    if not snowluma_dir:
        return {}
    launch = resolve_snowluma_launch_cmd(snowluma_dir)
    work_dir = launch[1] if launch else Path(snowluma_dir)
    cfg_dir = work_dir / "config"
    if not cfg_dir.is_dir():
        return {}

    result: dict[str, tuple[str, int, str]] = {}
    for path in sorted(cfg_dir.glob("onebot_*.json")):
        suffix = path.stem.removeprefix("onebot_").strip()
        if not suffix.isdigit():
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(raw, dict):
            parsed = _extract_first_http_server(raw)
            if parsed is not None:
                result[suffix] = parsed
    return result


class SnowLumaWebUIClient:
    """Thin authenticated client for SnowLuma WebUI management routes."""

    def __init__(self, base_url_or_port: str | int = DEFAULT_WEBUI_PORT, timeout_sec: float = 6.0) -> None:
        if isinstance(base_url_or_port, int):
            self.base_url = f"http://127.0.0.1:{base_url_or_port}"
        else:
            raw = str(base_url_or_port).strip()
            self.base_url = raw.rstrip("/") if raw else f"http://127.0.0.1:{DEFAULT_WEBUI_PORT}"
        self._timeout = timeout_sec
        self._token = ""
        self.must_change_password = False

    def _headers(self) -> dict[str, str]:
        if self._token:
            return {"Authorization": f"Bearer {self._token}"}
        return {}

    def _request_json(self, method: str, path: str, json_body: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        try:
            with httpx.Client(timeout=self._timeout) as client:
                resp = client.request(method, url, headers=self._headers(), json=json_body)
        except httpx.RequestError as exc:
            raise SnowLumaWebUIError(f"无法连接 SnowLuma WebUI ({self.base_url}): {exc}") from exc

        if resp.status_code == 401:
            raise SnowLumaWebUIAuthError("SnowLuma WebUI 鉴权失败，请检查管理密码")
        try:
            payload = resp.json()
        except Exception as exc:
            raise SnowLumaWebUIError(f"WebUI 响应格式异常 (HTTP {resp.status_code})") from exc
        if not isinstance(payload, dict):
            raise SnowLumaWebUIError(f"WebUI 返回非对象数据 (HTTP {resp.status_code})")
        if resp.status_code == 403 and payload.get("mustChangePassword"):
            raise SnowLumaWebUIAuthError(str(payload.get("message") or "请先修改 WebUI 初始密码"))
        if not resp.is_success:
            msg = str(payload.get("message") or payload.get("error") or f"HTTP {resp.status_code}")
            raise SnowLumaWebUIError(msg)
        return payload

    def auth_state(self) -> dict[str, Any]:
        return self._request_json("GET", "/api/auth/state")

    def login(self, password: str) -> str:
        url = f"{self.base_url}/api/login"
        try:
            with httpx.Client(timeout=self._timeout) as client:
                resp = client.post(url, json={"password": password})
        except httpx.RequestError as exc:
            raise SnowLumaWebUIError(f"无法连接 SnowLuma WebUI ({self.base_url}): {exc}") from exc

        if resp.status_code == 401:
            raise SnowLumaWebUIAuthError("SnowLuma WebUI 管理密码错误")
        try:
            data = resp.json()
        except Exception as exc:
            raise SnowLumaWebUIError(f"登录响应异常 (HTTP {resp.status_code})") from exc
        token = str(data.get("token") or "").strip() if isinstance(data, dict) else ""
        if not resp.is_success or not token:
            msg = str((data or {}).get("message") or "SnowLuma WebUI 登录失败") if isinstance(data, dict) else "登录失败"
            raise SnowLumaWebUIAuthError(msg)
        self._token = token
        self.must_change_password = bool(data.get("mustChangePassword"))
        return token

    def change_password(self, old_password: str, new_password: str) -> dict[str, Any]:
        res = self._request_json(
            "POST",
            "/api/auth/change-password",
            json_body={"oldPassword": old_password, "newPassword": new_password},
        )
        self._token = ""
        self.must_change_password = False
        return res

    def get_qq_list(self) -> list[dict[str, Any]]:
        data = self._request_json("GET", "/api/qq-list")
        items = data.get("list")
        return items if isinstance(items, list) else []

    def get_processes(self) -> list[dict[str, Any]]:
        data = self._request_json("GET", "/api/processes")
        items = data.get("list")
        return items if isinstance(items, list) else []

    def load_process(self, pid: int) -> dict[str, Any]:
        return self._request_json("POST", f"/api/processes/{pid}/load")

    def get_onebot_config(self, uin: str) -> dict[str, Any]:
        data = self._request_json("GET", f"/api/config/{uin}")
        inner = data.get("config")
        return dict(inner) if isinstance(inner, dict) else dict(data)

    def save_onebot_config(self, uin: str, config: dict[str, Any]) -> dict[str, Any]:
        return self._request_json("POST", f"/api/config/{uin}", json_body=config)


def _probe_onebot_endpoint(url: str, token: str, timeout_ms: int = 3000) -> ConnectionStatus:
    probe_cfg = AppConfig(
        mode="snowluma",
        snowluma_url=url,
        access_token=token,
        timeout_ms=timeout_ms,
    )
    return SnowLumaHttpBackend(lambda: probe_cfg).check_connection()


def _build_password_candidates(
    cfg: AppConfig,
    webui_password: str = "",
    data_dir: str | Path | None = None,
    snowluma_dir: Path | None = None,
) -> list[str]:
    """Build ordered, deduplicated WebUI password candidates from explicit input, config, and logs."""
    raw = [
        webui_password.strip(),
        cfg.snowluma_webui_password.strip(),
        detect_snowluma_webui_password_from_logs(data_dir=data_dir, snowluma_dir=snowluma_dir),
    ]
    out: list[str] = []
    for item in raw:
        if item and item not in out:
            out.append(item)
    return out


def _login_and_ensure_permanent_password(
    client: SnowLumaWebUIClient,
    candidates: list[str],
) -> str:
    """
    Log into SnowLuma WebUI with known candidates and upgrade `mustChangePassword` sessions automatically.
    """
    if not candidates:
        raise SnowLumaWebUIAuthError("未找到可用的 SnowLuma WebUI 管理密码")

    last_err: SnowLumaWebUIAuthError | None = None
    logged_pw = ""
    for pw in candidates:
        try:
            client.login(pw)
            logged_pw = pw
            break
        except SnowLumaWebUIAuthError as exc:
            last_err = exc

    if not logged_pw:
        assert last_err is not None
        raise last_err

    if client.must_change_password:
        permanent_pw = generate_webui_password()
        client.change_password(logged_pw, permanent_pw)
        client.login(permanent_pw)
        return permanent_pw
    return logged_pw


def gather_snowluma_account_candidates(
    cfg: AppConfig,
    current_connection: ConnectionStatus | None = None,
    local_accounts: list[LocalQQAccount] | None = None,
    snowluma_dir: str | Path | None = None,
    data_dir: str | Path | None = None,
    webui_port: int | None = None,
    webui_base_url: str | None = None,
    webui_password: str = "",
) -> tuple[list[SnowLumaAccountCandidate], bool, str, str]:
    """
    Collect and merge QQ account candidates from SnowLuma WebUI, saved configs, and local QQ files.

    Returns `(candidates, webui_authenticated, hint, resolved_webui_password)`.
    """
    local_dir = Path(snowluma_dir) if snowluma_dir else detect_snowluma_dir(cfg.snowluma_dir)
    resolved_port = webui_port or read_snowluma_webui_port(local_dir)
    webui_target = webui_base_url or resolved_port

    by_uin: dict[str, SnowLumaAccountCandidate] = {}

    def _get(uin: str) -> SnowLumaAccountCandidate:
        cand = by_uin.get(uin)
        if cand is None:
            cand = SnowLumaAccountCandidate(uin=uin)
            by_uin[uin] = cand
        return cand

    for uin, (url, _port, token) in list_snowluma_onebot_configs(local_dir).items():
        c = _get(uin)
        c.has_onebot_config = True
        c.http_url = url
        c.access_token = token

    for acc in local_accounts or []:
        uin = str(acc.uin or "").strip()
        if not uin:
            continue
        c = _get(uin)
        c.local_detected = True
        if acc.nickname and not c.nickname:
            c.nickname = acc.nickname

    if current_connection and current_connection.online and current_connection.mode == "snowluma":
        cur_uin = str(current_connection.uin or "").strip()
        if cur_uin:
            c = _get(cur_uin)
            c.is_current = True
            c.snowluma_connected = True
            c.nickname = current_connection.nickname or c.nickname
            c.http_url = cfg.snowluma_url
            c.access_token = cfg.access_token

    webui_authenticated = False
    hint = ""
    pw_candidates = _build_password_candidates(
        cfg,
        webui_password=webui_password,
        data_dir=data_dir,
        snowluma_dir=local_dir,
    )
    resolved_pw = pw_candidates[0] if pw_candidates else ""
    client = SnowLumaWebUIClient(webui_target, timeout_sec=3.0)
    try:
        client.auth_state()
        if not pw_candidates:
            hint = "WebUI 运行中；若需自动扫描未接入的 QQ 进程或自动换号配置端口，请输入 WebUI 管理密码"
        else:
            resolved_pw = _login_and_ensure_permanent_password(client, pw_candidates)
            webui_authenticated = True
            for item in client.get_qq_list():
                if not isinstance(item, dict):
                    continue
                uin = str(item.get("uin") or "").strip()
                if not uin:
                    continue
                c = _get(uin)
                c.snowluma_connected = True
                nick = str(item.get("nickname") or "").strip()
                if nick:
                    c.nickname = nick
            for proc in client.get_processes():
                if not isinstance(proc, dict):
                    continue
                acc_obj = proc.get("account") if isinstance(proc.get("account"), dict) else {}
                uin = str(proc.get("uin") or acc_obj.get("uin") or "").strip()
                if not uin:
                    continue
                c = _get(uin)
                c.process_running = True
                pid = proc.get("pid")
                if isinstance(pid, int):
                    c.process_pid = pid
                if proc.get("connected") or proc.get("loggedIn") or proc.get("status") == "online":
                    c.snowluma_connected = True
                nick = str(acc_obj.get("nickname") or "").strip()
                if nick and not c.nickname:
                    c.nickname = nick
    except SnowLumaWebUIAuthError as exc:
        hint = str(exc)
    except SnowLumaWebUIError:
        hint = "SnowLuma WebUI 未运行或暂不可达，仅展示本地与历史配置账号"

    sorted_list = sorted(
        by_uin.values(),
        key=lambda c: (
            0 if c.is_current else 1,
            0 if c.snowluma_connected else 1,
            0 if c.process_running else 1,
            0 if c.has_onebot_config else 1,
            c.uin,
        ),
    )
    return sorted_list, webui_authenticated, hint, resolved_pw


def _upsert_http_server_config(
    onebot_cfg: dict[str, Any],
    port: int,
    access_token: str,
) -> dict[str, Any]:
    """Return updated OneBot config dict with an enabled local httpServer on `port`."""
    next_cfg = dict(onebot_cfg)
    networks = dict(next_cfg.get("networks") or {}) if isinstance(next_cfg.get("networks"), dict) else {}
    servers_raw = networks.get("httpServers")
    servers = [dict(s) for s in servers_raw if isinstance(s, dict)] if isinstance(servers_raw, list) else []

    updated_existing = False
    for srv in servers:
        if srv.get("enabled", True) is not False or srv.get("name") == "http-default":
            srv["name"] = str(srv.get("name") or "http-default")
            srv["enabled"] = True
            srv["host"] = "127.0.0.1"
            srv["port"] = port
            srv["path"] = str(srv.get("path") or "/")
            srv["accessToken"] = access_token
            srv.setdefault("messageFormat", "array")
            srv.setdefault("reportSelfMessage", False)
            updated_existing = True
            break

    if not updated_existing:
        servers.insert(
            0,
            {
                "name": "http-default",
                "enabled": True,
                "host": "127.0.0.1",
                "port": port,
                "path": "/",
                "enableWebSocket": False,
                "enableSse": False,
                "accessToken": access_token,
                "messageFormat": "array",
                "reportSelfMessage": False,
            },
        )

    networks["httpServers"] = servers
    next_cfg["networks"] = networks
    return next_cfg


def _try_direct_endpoints_for_uin(
    target_uin: str,
    cfg: AppConfig,
    saved_configs: dict[str, tuple[str, int, str]],
) -> tuple[str, str, ConnectionStatus] | None:
    """Try probing already-known OneBot HTTP endpoints directly for `target_uin`."""
    endpoints: list[tuple[str, str]] = []
    if cfg.snowluma_url.strip():
        endpoints.append((cfg.snowluma_url.strip(), cfg.access_token))
    if target_uin in saved_configs:
        saved_url, _port, saved_token = saved_configs[target_uin]
        endpoints.append((saved_url, saved_token or cfg.access_token))

    seen: set[tuple[str, str]] = set()
    for url, tok in endpoints:
        key = (url.rstrip("/"), tok)
        if key in seen:
            continue
        seen.add(key)
        st = _probe_onebot_endpoint(url, tok, timeout_ms=min(cfg.timeout_ms, 3500))
        if st.online and (not target_uin or st.uin == target_uin):
            return url, tok, st
    return None


def switch_snowluma_account(
    target_uin: str,
    cfg: AppConfig,
    target_pid: int | None = None,
    webui_password: str = "",
    snowluma_dir: str | Path | None = None,
    data_dir: str | Path | None = None,
    webui_port: int | None = None,
    webui_base_url: str | None = None,
    progress_cb: Callable[[str], None] | None = None,
    timeout_sec: float = 12.0,
) -> tuple[str, str, ConnectionStatus, str]:
    """
    Switch MemeManager's active SnowLuma OneBot endpoint to `target_uin`.

    Reuses any already-online matching endpoint directly; otherwise authenticates
    with SnowLuma WebUI to hook any uninjected QQ process, resolves port conflicts,
    hot-reloads OneBot config, and verifies `/get_login_info` matches `target_uin`.

    Returns `(snowluma_url, access_token, connection_status, used_webui_password)`.
    """
    clean_uin = target_uin.strip()
    local_dir = Path(snowluma_dir) if snowluma_dir else detect_snowluma_dir(cfg.snowluma_dir)
    saved_configs = list_snowluma_onebot_configs(local_dir)
    pw_candidates = _build_password_candidates(
        cfg,
        webui_password=webui_password,
        data_dir=data_dir,
        snowluma_dir=local_dir,
    )
    effective_pw = pw_candidates[0] if pw_candidates else ""

    if progress_cb:
        progress_cb(
            f"正在检测目标账号 {clean_uin} 的 OneBot 服务..."
            if clean_uin
            else "正在重新检测当前 SnowLuma QQ 连接..."
        )

    direct = _try_direct_endpoints_for_uin(clean_uin, cfg, saved_configs)
    if direct is not None:
        return direct[0], direct[1], direct[2], effective_pw

    if not clean_uin:
        st = _probe_onebot_endpoint(cfg.snowluma_url, cfg.access_token, timeout_ms=min(cfg.timeout_ms, 4000))
        return cfg.snowluma_url, cfg.access_token, st, effective_pw

    resolved_port = webui_port or read_snowluma_webui_port(local_dir)
    client = SnowLumaWebUIClient(webui_base_url or resolved_port, timeout_sec=6.0)
    if not pw_candidates:
        raise SnowLumaWebUIAuthError(
            "目标 QQ 尚未开放独立 OneBot HTTP 端口，请输入 SnowLuma WebUI 管理密码以自动注入并切换账号"
        )
    effective_pw = _login_and_ensure_permanent_password(client, pw_candidates)

    qq_list = client.get_qq_list()
    connected_uins = {str(x.get("uin") or "").strip() for x in qq_list if isinstance(x, dict)}
    if clean_uin not in connected_uins:
        procs = client.get_processes()
        matched_proc: dict[str, Any] | None = None
        for proc in procs:
            if not isinstance(proc, dict):
                continue
            acc_obj = proc.get("account") if isinstance(proc.get("account"), dict) else {}
            p_uin = str(proc.get("uin") or acc_obj.get("uin") or "").strip()
            p_pid = proc.get("pid")
            if (target_pid is not None and p_pid == target_pid) or p_uin == clean_uin:
                matched_proc = proc
                break

        if matched_proc is None:
            raise RuntimeError(
                f"未在运行中的桌面 QQ 检测到账号 {clean_uin}。请先在电脑上登录该 QQ（或在当前 QQ 中切换账号），再点击刷新检测。"
            )

        pid = matched_proc.get("pid")
        status_str = str(matched_proc.get("status") or "")
        if isinstance(pid, int) and status_str in ("available", "disconnected", "error", ""):
            if progress_cb:
                progress_cb(f"正在通过 SnowLuma 注入 QQ 进程 (PID={pid})...")
            client.load_process(pid)

        deadline = time.monotonic() + min(timeout_sec, 10.0)
        while time.monotonic() < deadline:
            time.sleep(0.5)
            qq_list = client.get_qq_list()
            connected_uins = {str(x.get("uin") or "").strip() for x in qq_list if isinstance(x, dict)}
            if clean_uin in connected_uins:
                break

        if clean_uin not in connected_uins:
            raise RuntimeError(f"已请求 SnowLuma 接入 QQ {clean_uin}，但等待账号上线超时，请稍后重试")

    if progress_cb:
        progress_cb(f"正在为 QQ {clean_uin} 配置并热重载 OneBot HTTP 端口...")

    onebot_cfg = client.get_onebot_config(clean_uin)
    parsed_srv = _extract_first_http_server(onebot_cfg)
    needs_reload = False
    chosen_token = cfg.access_token.strip() or secrets.token_urlsafe(24)

    if parsed_srv is not None:
        candidate_url, candidate_port, candidate_token = parsed_srv
        tok = candidate_token or chosen_token
        probe = _probe_onebot_endpoint(candidate_url, tok, timeout_ms=2500)
        if probe.online and probe.uin == clean_uin:
            return candidate_url, tok, probe, effective_pw
        if (probe.online and probe.uin != clean_uin) or _is_local_port_in_use(candidate_port):
            chosen_port = find_free_local_port(preferred_ports=(3000,), exclude={candidate_port})
            chosen_token = tok
            needs_reload = True
        else:
            chosen_port = candidate_port
            chosen_token = tok
            needs_reload = not bool(candidate_token)
    else:
        _, cfg_port = parse_url_host_port(cfg.snowluma_url, default_port=3000)
        cur_probe = _probe_onebot_endpoint(cfg.snowluma_url, cfg.access_token, timeout_ms=1500)
        exclude_ports = {cfg_port} if (cur_probe.online and cur_probe.uin != clean_uin) else set()
        chosen_port = find_free_local_port(preferred_ports=(3000,), exclude=exclude_ports)
        needs_reload = True

    next_url = f"http://127.0.0.1:{chosen_port}"
    if needs_reload:
        updated_cfg = _upsert_http_server_config(onebot_cfg, port=chosen_port, access_token=chosen_token)
        client.save_onebot_config(clean_uin, updated_cfg)

    deadline = time.monotonic() + max(5.0, timeout_sec)
    last_status = ConnectionStatus(mode="snowluma", online=False, message="等待目标账号 OneBot 服务就绪...")
    while time.monotonic() < deadline:
        st = _probe_onebot_endpoint(next_url, chosen_token, timeout_ms=2500)
        last_status = st
        if st.online and st.uin == clean_uin:
            return next_url, chosen_token, st, effective_pw
        time.sleep(0.4)

    if last_status.online and last_status.uin != clean_uin:
        raise RuntimeError(
            f"端口 {next_url} 当前响应的是 QQ {last_status.uin} 而非 {clean_uin}"
        )
    raise RuntimeError(f"切换 QQ {clean_uin} 超时：{last_status.message}")
