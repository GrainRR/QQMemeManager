from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any
from urllib.parse import urlparse

import httpx

from .models import AppConfig, ConnectionStatus, LocalQQAccount

SNOWLUMA_REPOS = ("TomyJan/SnowLuma", "SnowLuma/SnowLuma")
GITHUB_MIRRORS = (
    "",
    "https://ghfast.top",
    "https://gh-proxy.org",
    "https://ghproxy.net",
    "https://gh-proxy.com",
    "https://github.chenc.dev",
)
DEFAULT_WEBUI_PORT = 5099


@dataclass
class SnowLumaReleaseInfo:
    version: str
    asset_name: str
    download_urls: list[str]


def resolve_runtime_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def resolve_default_snowluma_install_dir(runtime_base_dir: Path | None = None) -> Path:
    base = Path(runtime_base_dir) if runtime_base_dir else resolve_runtime_base_dir()
    return base / "SnowLuma"


def parse_semver_tuple(version_str: str) -> tuple[int, int, int] | None:
    match = re.match(r"^v?(\d+)\.(\d+)\.(\d+)(?:[+-].*)?$", version_str.strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def is_supported_snowluma_node_version(version_str: str) -> bool:
    """Mirror SnowLuma's `check-node-version.cjs`: `^24.22.1 || >=26.12.1`."""
    parsed = parse_semver_tuple(version_str)
    if parsed is None:
        return False
    major, minor, patch = parsed
    if major == 24:
        return minor > 22 or (minor == 22 and patch >= 1)
    if major == 26:
        return minor > 12 or (minor == 12 and patch >= 1)
    return major > 26


def find_compatible_system_node() -> str | None:
    node_bin = shutil.which("node")
    if not node_bin:
        return None
    kwargs: dict[str, object] = {"capture_output": True, "text": True, "timeout": 3}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    try:
        proc = subprocess.run([node_bin, "--version"], **kwargs)  # type: ignore[arg-type]
        if proc.returncode == 0 and is_supported_snowluma_node_version(proc.stdout.strip()):
            return node_bin
    except Exception:
        pass
    return None


def resolve_snowluma_launch_cmd(snowluma_dir: str | Path) -> tuple[list[str], Path] | None:
    root = Path(snowluma_dir)
    if not root.is_dir():
        return None

    work_dir: Path | None = None
    if (root / "index.mjs").is_file():
        work_dir = root
    elif (root / "dist" / "index.mjs").is_file():
        work_dir = root / "dist"

    if work_dir is None:
        return None

    entry = work_dir / "index.mjs"
    bundled_node = work_dir / ("node.exe" if sys.platform == "win32" else "node")
    if bundled_node.is_file():
        return [str(bundled_node), str(entry)], work_dir

    parent_node = root / ("node.exe" if sys.platform == "win32" else "node")
    if parent_node.is_file():
        return [str(parent_node), str(entry)], work_dir

    sys_node = find_compatible_system_node()
    if sys_node:
        return [sys_node, str(entry)], work_dir
    return None


def is_valid_snowluma_dir(snowluma_dir: str | Path) -> bool:
    return resolve_snowluma_launch_cmd(snowluma_dir) is not None


def detect_snowluma_dir(
    configured_dir: str = "",
    runtime_base_dir: Path | None = None,
) -> Path | None:
    base = Path(runtime_base_dir) if runtime_base_dir else resolve_runtime_base_dir()
    candidates: list[Path] = []
    if configured_dir.strip():
        candidates.append(Path(configured_dir.strip()))

    candidates.extend([base / "SnowLuma", base, base.parent / "SnowLuma"])

    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        candidates.append(Path(local_app) / "SnowLuma")
    home = Path.home()
    candidates.extend([home / "SnowLuma", home / "Desktop" / "SnowLuma"])

    seen: set[str] = set()
    for cand in candidates:
        try:
            key = os.path.normcase(str(cand.resolve()))
        except OSError:
            key = os.path.normcase(str(cand))
        if key in seen:
            continue
        seen.add(key)
        if is_valid_snowluma_dir(cand):
            return cand
    return None


def parse_url_host_port(url: str, default_port: int = 3000) -> tuple[str, int]:
    try:
        parsed = urlparse(url.strip() or f"http://127.0.0.1:{default_port}")
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else default_port)
        return host, port
    except Exception:
        return "127.0.0.1", default_port


def read_snowluma_webui_port(snowluma_dir: str | Path | None) -> int:
    if not snowluma_dir:
        return DEFAULT_WEBUI_PORT
    launch = resolve_snowluma_launch_cmd(snowluma_dir)
    work_dir = launch[1] if launch else Path(snowluma_dir)
    cfg_file = work_dir / "config" / "runtime.json"
    if cfg_file.is_file():
        try:
            raw = json.loads(cfg_file.read_text(encoding="utf-8"))
            port = int(raw.get("webuiPort") or DEFAULT_WEBUI_PORT)
            if 1 <= port <= 65535:
                return port
        except Exception:
            pass
    return DEFAULT_WEBUI_PORT


def _extract_first_http_server(raw_cfg: dict) -> tuple[str, int, str] | None:
    networks = raw_cfg.get("networks") if isinstance(raw_cfg.get("networks"), dict) else {}
    servers = networks.get("httpServers") if isinstance(networks, dict) else None
    if not isinstance(servers, list):
        servers = raw_cfg.get("httpServers")
    if not isinstance(servers, list):
        return None

    for srv in servers:
        if not isinstance(srv, dict):
            continue
        if srv.get("enabled") is False:
            continue
        try:
            port = int(srv.get("port") or 0)
        except (TypeError, ValueError):
            continue
        if port <= 0:
            continue
        host = str(srv.get("host") or "127.0.0.1").strip()
        if host in ("", "0.0.0.0", "::", "[::]"):
            host = "127.0.0.1"
        token = str(srv.get("accessToken") or "")
        return f"http://{host}:{port}", port, token
    return None


def ensure_snowluma_onebot_config(
    snowluma_dir: str | Path,
    snowluma_url: str = "http://127.0.0.1:3000",
    preferred_token: str = "",
    target_uin: str = "",
) -> tuple[str, str]:
    """
    Ensure SnowLuma's OneBot HTTP config exists and align URL/access_token.

    - If existing `config/onebot_<uin>.json` or `config/onebot.json` already
      defines an active HTTP server, return its `(url, token)` (keeping an
      existing non-empty `preferred_token` only if no local token is stored).
    - On a fresh SnowLuma installation with no OneBot config files yet, create
      `config/onebot.json` listening on `127.0.0.1:<port>` with a known
      `accessToken` so SnowLuma never surprises MemeManager with an unknown
      random token.
    """
    launch = resolve_snowluma_launch_cmd(snowluma_dir)
    work_dir = launch[1] if launch else Path(snowluma_dir)
    cfg_dir = work_dir / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)

    candidates: list[Path] = []
    if target_uin.strip():
        candidates.append(cfg_dir / f"onebot_{target_uin.strip()}.json")
    candidates.extend(sorted(cfg_dir.glob("onebot_*.json")))
    candidates.append(cfg_dir / "onebot.json")

    found_any_file = False
    for path in candidates:
        if not path.is_file():
            continue
        found_any_file = True
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(raw, dict):
            parsed = _extract_first_http_server(raw)
            if parsed is not None:
                url, _port, token = parsed
                return url, token or preferred_token

    host, port = parse_url_host_port(snowluma_url, default_port=3000)
    token = preferred_token.strip() or secrets.token_urlsafe(24)
    if not found_any_file:
        default_onebot = {
            "networks": {
                "httpServers": [
                    {
                        "name": "http-default",
                        "enabled": True,
                        "host": "127.0.0.1" if host in ("0.0.0.0", "") else host,
                        "port": port,
                        "path": "/",
                        "enableWebSocket": False,
                        "enableSse": False,
                        "accessToken": token,
                        "messageFormat": "array",
                        "reportSelfMessage": False,
                    }
                ],
                "httpClients": [],
                "wsServers": [
                    {
                        "name": "ws-default",
                        "enabled": False,
                        "host": "127.0.0.1",
                        "port": 3001,
                        "path": "/",
                        "role": "Universal",
                        "accessToken": token,
                        "messageFormat": "array",
                        "reportSelfMessage": False,
                    }
                ],
                "wsClients": [],
            }
        }
        (cfg_dir / "onebot.json").write_text(
            json.dumps(default_onebot, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    return f"http://{host}:{port}", token


def _mirrored_urls(direct_url: str) -> list[str]:
    urls: list[str] = []
    for mirror in GITHUB_MIRRORS:
        if not mirror:
            urls.append(direct_url)
        else:
            urls.append(f"{mirror.rstrip('/')}/{direct_url}")
    return urls


def _pick_win_full_asset_name(assets: list[dict], version_tag: str) -> tuple[str, str] | None:
    best_url = ""
    best_name = ""
    for item in assets:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        url = str(item.get("browser_download_url") or "")
        lower = name.lower()
        if lower.endswith("win-x64.zip") and "-lite" not in lower:
            best_name = name
            best_url = url
            break
    if best_name and best_url:
        return best_name, best_url
    if version_tag:
        tag = version_tag if version_tag.startswith("v") else f"v{version_tag}"
        fallback_name = f"SnowLuma-{tag}-win-x64.zip"
        return fallback_name, ""
    return None


def resolve_latest_snowluma_release(
    timeout_sec: float = 8.0,
    repos: tuple[str, ...] = SNOWLUMA_REPOS,
) -> SnowLumaReleaseInfo:
    last_err = ""
    with httpx.Client(timeout=timeout_sec, follow_redirects=True) as client:
        for repo in repos:
            api_url = f"https://api.github.com/repos/{repo}/releases/latest"
            try:
                resp = client.get(
                    api_url,
                    headers={"Accept": "application/vnd.github+json", "User-Agent": "MemeManager"},
                )
                if resp.is_success:
                    data = resp.json()
                    if isinstance(data, dict) and data.get("tag_name"):
                        tag = str(data["tag_name"]).strip()
                        picked = _pick_win_full_asset_name(data.get("assets") or [], tag)
                        if picked:
                            asset_name, direct_url = picked
                            if not direct_url:
                                direct_url = (
                                    f"https://github.com/{repo}/releases/download/{tag}/{asset_name}"
                                )
                            return SnowLumaReleaseInfo(
                                version=tag,
                                asset_name=asset_name,
                                download_urls=_mirrored_urls(direct_url),
                            )
            except Exception as exc:
                last_err = str(exc)

            # Fallback: scrape canonical/redirect release tag via direct or mirror
            release_latest = f"https://github.com/{repo}/releases/latest"
            for candidate_url in _mirrored_urls(release_latest):
                try:
                    resp = client.get(candidate_url, headers={"User-Agent": "MemeManager"})
                    if not resp.is_success:
                        continue
                    final_path = str(resp.url)
                    tag_match = re.search(r"/releases/tag/([^/?#]+)", final_path)
                    if not tag_match:
                        html_match = re.search(
                            r"/releases/tag/(v\d+\.\d+\.\d+[^\"'<>\\s]*)", resp.text
                        )
                        tag = html_match.group(1) if html_match else ""
                    else:
                        tag = tag_match.group(1)
                    if tag:
                        asset_name = f"SnowLuma-{tag}-win-x64.zip"
                        direct_url = (
                            f"https://github.com/{repo}/releases/download/{tag}/{asset_name}"
                        )
                        return SnowLumaReleaseInfo(
                            version=tag,
                            asset_name=asset_name,
                            download_urls=_mirrored_urls(direct_url),
                        )
                except Exception as exc:
                    last_err = str(exc)

    raise RuntimeError(f"无法获取 SnowLuma 最新发布版本信息: {last_err or '网络不可达'}")


def _extract_zip_safely(zip_path: Path, dest_dir: Path, cancel_check: Callable[[], bool] | None = None) -> None:
    resolved_dest = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        members = zf.infolist()
        for info in members:
            if cancel_check and cancel_check():
                raise InterruptedError("已取消安装 SnowLuma")
            target = (resolved_dest / info.filename).resolve()
            if target != resolved_dest and not str(target).startswith(str(resolved_dest) + os.sep):
                raise ValueError(f"检测到非法压缩包路径: {info.filename}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)


def _flatten_single_wrapper_dir(staging_dir: Path) -> None:
    if (staging_dir / "index.mjs").is_file():
        return
    subdirs = [p for p in staging_dir.iterdir() if p.is_dir()]
    files = [p for p in staging_dir.iterdir() if p.is_file()]
    if len(subdirs) == 1 and not files:
        inner = subdirs[0]
        if (inner / "index.mjs").is_file():
            for child in list(inner.iterdir()):
                shutil.move(str(child), str(staging_dir / child.name))
            inner.rmdir()


def install_snowluma_into_dir(
    install_dir: str | Path,
    progress_cb: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    release_info: SnowLumaReleaseInfo | None = None,
) -> Path:
    target_dir = Path(install_dir)
    target_dir.parent.mkdir(parents=True, exist_ok=True)

    if progress_cb:
        progress_cb(0, 0, "正在查询 SnowLuma 最新发行版...")

    info = release_info or resolve_latest_snowluma_release()
    part_file = target_dir.parent / f"{target_dir.name}.download.zip.part"
    staging_dir = target_dir.parent / f"{target_dir.name}.staging"

    if part_file.exists():
        part_file.unlink(missing_ok=True)
    if staging_dir.exists():
        shutil.rmtree(staging_dir, ignore_errors=True)

    downloaded_ok = False
    last_err = ""
    try:
        for url in info.download_urls:
            if cancel_check and cancel_check():
                raise InterruptedError("已取消下载 SnowLuma")
            try:
                with httpx.Client(timeout=httpx.Timeout(connect=10.0, read=60.0, write=15.0, pool=10.0), follow_redirects=True) as client:
                    with client.stream("GET", url, headers={"User-Agent": "MemeManager"}) as resp:
                        if not resp.is_success:
                            last_err = f"HTTP {resp.status_code} ({url})"
                            continue
                        ctype = (resp.headers.get("content-type") or "").lower()
                        if "text/html" in ctype:
                            last_err = f"镜像返回网页内容而非压缩包 ({url})"
                            continue
                        total = int(resp.headers.get("content-length") or 0)
                        done = 0
                        first_chunk = True
                        with open(part_file, "wb") as out:
                            for chunk in resp.iter_bytes(chunk_size=65536):
                                if cancel_check and cancel_check():
                                    raise InterruptedError("已取消下载 SnowLuma")
                                if first_chunk:
                                    first_chunk = False
                                    if not chunk.startswith(b"PK\x03\x04"):
                                        raise ValueError("下载内容不是有效的 ZIP 文件")
                                out.write(chunk)
                                done += len(chunk)
                                if progress_cb:
                                    mb_done = done / (1024 * 1024)
                                    mb_total = total / (1024 * 1024) if total > 0 else 0.0
                                    msg = (
                                        f"正在下载 {info.asset_name} ({mb_done:.1f}/{mb_total:.1f} MB)..."
                                        if total > 0
                                        else f"正在下载 {info.asset_name} ({mb_done:.1f} MB)..."
                                    )
                                    progress_cb(done, total, msg)
                        if part_file.stat().st_size < 100:
                            raise ValueError("下载的文件体积异常过小")
                        downloaded_ok = True
                        break
            except InterruptedError:
                raise
            except Exception as exc:
                last_err = str(exc)
                part_file.unlink(missing_ok=True)

        if not downloaded_ok:
            raise RuntimeError(f"下载 SnowLuma 安装包失败: {last_err or '所有下载源均失败'}")

        if progress_cb:
            progress_cb(0, 0, f"正在解压安装 SnowLuma {info.version}...")

        staging_dir.mkdir(parents=True, exist_ok=True)
        _extract_zip_safely(part_file, staging_dir, cancel_check=cancel_check)
        _flatten_single_wrapper_dir(staging_dir)

        if not (staging_dir / "index.mjs").is_file():
            raise RuntimeError("解压后的 SnowLuma 安装包缺少入口文件 index.mjs")

        # Preserve any existing config/logs if updating/reinstalling over existing directory
        if target_dir.exists():
            existing_cfg = target_dir / "config"
            if existing_cfg.is_dir() and not (staging_dir / "config").exists():
                shutil.copytree(existing_cfg, staging_dir / "config")
            backup_dir = target_dir.parent / f"{target_dir.name}.old"
            if backup_dir.exists():
                shutil.rmtree(backup_dir, ignore_errors=True)
            target_dir.rename(backup_dir)
            staging_dir.rename(target_dir)
            shutil.rmtree(backup_dir, ignore_errors=True)
        else:
            staging_dir.rename(target_dir)

        return target_dir
    finally:
        part_file.unlink(missing_ok=True)
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)


def probe_webui_alive(webui_port: int = DEFAULT_WEBUI_PORT, timeout_sec: float = 1.5) -> bool:
    try:
        with httpx.Client(timeout=timeout_sec) as client:
            resp = client.get(f"http://127.0.0.1:{webui_port}/api/auth/state")
            return resp.status_code == 200
    except Exception:
        return False


class SnowLumaProcessManager:
    def __init__(self) -> None:
        self._process: subprocess.Popen | None = None
        self._log_handle: IO[bytes] | None = None
        self._snowluma_dir: Path | None = None
        self._log_file: Path | None = None
        self._owned_by_us = False

    def is_running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def owned_by_us(self) -> bool:
        return self._owned_by_us

    def snowluma_dir(self) -> Path | None:
        return self._snowluma_dir

    def exit_code(self) -> int | None:
        if self._process is None:
            return None
        return self._process.poll()

    def start(
        self,
        snowluma_dir: str | Path,
        http_port: int = 3000,
        log_file: Path | None = None,
        webui_password: str = "",
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.Popen:
        if self.is_running() and self._process is not None:
            return self._process

        resolved = resolve_snowluma_launch_cmd(snowluma_dir)
        if resolved is None:
            raise RuntimeError(
                f"目录 {snowluma_dir} 中缺少可执行条件（需要 index.mjs 与内置 node.exe 或 Node >=24.22.1）"
            )
        cmd, work_dir = resolved

        env = os.environ.copy()
        env.setdefault("SNOWLUMA_ACCEPT_EULA", "1")
        env.setdefault("SNOWLUMA_ACCEPT_PRIVACY", "1")
        env.setdefault("SNOWLUMA_HOOK_AUTOLOAD", "1")
        env["SNOWLUMA_ONEBOT_HTTP_PORT"] = str(http_port)
        if webui_password.strip():
            env.setdefault("SNOWLUMA_WEBUI_BOOTSTRAP_PASSWORD", webui_password.strip())
        if extra_env:
            env.update(extra_env)

        self._close_log_handle()
        stdout_target: object = subprocess.DEVNULL
        if log_file is not None:
            log_path = Path(log_file)
            log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_handle = open(log_path, "wb")
            self._log_file = log_path
            stdout_target = self._log_handle

        popen_kwargs: dict[str, object] = {
            "cwd": str(work_dir),
            "env": env,
            "stdin": subprocess.DEVNULL,
            "stdout": stdout_target,
            "stderr": subprocess.STDOUT,
        }
        if sys.platform == "win32":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200
            )
            popen_kwargs["creationflags"] = flags

        self._process = subprocess.Popen(cmd, **popen_kwargs)  # type: ignore[arg-type]
        self._snowluma_dir = Path(snowluma_dir)
        self._owned_by_us = True
        return self._process

    def stop(self, timeout_sec: float = 3.0) -> None:
        proc = self._process
        try:
            if proc is not None and self._owned_by_us and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=timeout_sec)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2.0)
        finally:
            self._process = None
            self._owned_by_us = False
            self._close_log_handle()

    def recent_log_tail(self, max_lines: int = 20) -> str:
        if self._log_file and self._log_file.is_file():
            try:
                lines = self._log_file.read_text(encoding="utf-8", errors="replace").splitlines()
                return "\n".join(lines[-max_lines:])
            except OSError:
                return ""
        return ""

    def _close_log_handle(self) -> None:
        if self._log_handle is not None:
            try:
                self._log_handle.close()
            except OSError:
                pass
            self._log_handle = None


def generate_webui_password() -> str:
    """Return a strong password satisfying SnowLuma WebUI policy (upper/lower/digit/symbol, >=10 chars)."""
    return f"SL!a{secrets.token_hex(6)}9Z"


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
    process_status: str = ""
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

    def set_token(self, token: str) -> None:
        self._token = token.strip()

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
        return token

    def get_qq_list(self) -> list[dict[str, Any]]:
        data = self._request_json("GET", "/api/qq-list")
        items = data.get("list")
        return items if isinstance(items, list) else []

    def get_connections(self) -> list[dict[str, Any]]:
        data = self._request_json("GET", "/api/connections")
        items = data.get("list")
        return items if isinstance(items, list) else []

    def get_processes(self) -> list[dict[str, Any]]:
        data = self._request_json("GET", "/api/processes")
        items = data.get("list")
        return items if isinstance(items, list) else []

    def load_process(self, pid: int) -> dict[str, Any]:
        return self._request_json("POST", f"/api/processes/{pid}/load")

    def unload_process(self, pid: int) -> dict[str, Any]:
        return self._request_json("POST", f"/api/processes/{pid}/unload")

    def refresh_process(self, pid: int) -> dict[str, Any]:
        return self._request_json("POST", f"/api/processes/{pid}/refresh")

    def get_onebot_config(self, uin: str) -> dict[str, Any]:
        data = self._request_json("GET", f"/api/config/{uin}")
        inner = data.get("config")
        return dict(inner) if isinstance(inner, dict) else dict(data)

    def save_onebot_config(self, uin: str, config: dict[str, Any]) -> dict[str, Any]:
        return self._request_json("POST", f"/api/config/{uin}", json_body=config)


def _probe_onebot_endpoint(url: str, token: str, timeout_ms: int = 3000) -> ConnectionStatus:
    from .snowluma_client import SnowLumaHttpBackend

    probe_cfg = AppConfig(
        mode="snowluma",
        snowluma_url=url,
        access_token=token,
        timeout_ms=timeout_ms,
    )
    return SnowLumaHttpBackend(lambda: probe_cfg).check_connection()


def gather_snowluma_account_candidates(
    cfg: AppConfig,
    current_connection: ConnectionStatus | None = None,
    local_accounts: list[LocalQQAccount] | None = None,
    snowluma_dir: str | Path | None = None,
    webui_port: int | None = None,
    webui_base_url: str | None = None,
    webui_password: str = "",
) -> tuple[list[SnowLumaAccountCandidate], bool, str]:
    """
    Collect and merge QQ account candidates from SnowLuma WebUI, saved configs, and local QQ files.

    Returns `(candidates, webui_authenticated, hint)`.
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
    password = webui_password.strip() or cfg.snowluma_webui_password.strip()
    client = SnowLumaWebUIClient(webui_target, timeout_sec=3.0)
    try:
        client.auth_state()
        if not password:
            hint = "WebUI 运行中；若需自动扫描未接入的 QQ 进程或自动换号配置端口，请输入 WebUI 管理密码"
        else:
            client.login(password)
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
                c.process_status = str(proc.get("status") or "")
                if proc.get("connected") or proc.get("loggedIn") or c.process_status == "online":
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
    return sorted_list, webui_authenticated, hint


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
    webui_port: int | None = None,
    webui_base_url: str | None = None,
    progress_cb: Callable[[str], None] | None = None,
    timeout_sec: float = 12.0,
) -> tuple[str, str, ConnectionStatus, str]:
    """
    Switch MemeManager's active SnowLuma OneBot endpoint to `target_uin`.

    If `target_uin` already exposes an active OneBot HTTP endpoint matching that QQ,
    reuses it directly. Otherwise authenticates against SnowLuma WebUI to hook any
    waiting QQ process, assign an unobstructed local OneBot HTTP port, hot-reload its
    OneBot config, and verify `/get_login_info` matches `target_uin`.

    Returns `(snowluma_url, access_token, connection_status, used_webui_password)`.
    """
    clean_uin = target_uin.strip()
    local_dir = Path(snowluma_dir) if snowluma_dir else detect_snowluma_dir(cfg.snowluma_dir)
    saved_configs = list_snowluma_onebot_configs(local_dir)
    effective_pw = webui_password.strip() or cfg.snowluma_webui_password.strip()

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
    if not effective_pw:
        raise SnowLumaWebUIAuthError(
            "目标 QQ 尚未开放独立 OneBot HTTP 端口，请输入 SnowLuma WebUI 管理密码以自动注入并切换账号"
        )
    client.login(effective_pw)

    # 1. Ensure target QQ is loaded/online inside SnowLuma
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

    # 2. Ensure target QQ has an active, conflict-free OneBot HTTP server port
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
            # Port conflict with another running QQ instance or occupied port -> assign a fresh free port
            chosen_port = find_free_local_port(preferred_ports=(3000,), exclude={candidate_port})
            chosen_token = tok
            needs_reload = True
        else:
            chosen_port = candidate_port
            chosen_token = tok
            # Reload if accessToken was empty or server needed activation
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
