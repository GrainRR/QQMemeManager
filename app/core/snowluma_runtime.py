from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO
from urllib.parse import urlparse

import httpx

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
