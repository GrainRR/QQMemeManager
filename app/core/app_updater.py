from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

from .snowluma_runtime import _mirrored_urls, parse_semver_tuple, resolve_runtime_base_dir

APP_VERSION = "0.3.0"
APP_NAME = "QQMemeManager"
APP_TITLE = "QQMemeManager · QQNT 表情包管理工具"
APP_DESCRIPTION = (
    "一个使用 Python + PySide6 (Qt 6) 设计并构建的现代化 QQNT 表情包管理工具，"
    "支持多源拉取导出、拖拽排序、批量清理与有序导入。"
)
AUTHOR_NAME = "GrainRR"
GITHUB_HOME_URL = "https://github.com/GrainRR"
GITHUB_REPO_URL = "https://github.com/GrainRR/QQMemeManager"
GITHUB_RELEASES_URL = f"{GITHUB_REPO_URL}/releases"
GITHUB_ISSUES_URL = f"{GITHUB_REPO_URL}/issues"
GITHUB_LATEST_RELEASE_API = "https://api.github.com/repos/GrainRR/QQMemeManager/releases/latest"
GITHUB_RELEASES_API = "https://api.github.com/repos/GrainRR/QQMemeManager/releases"


@dataclass
class AppUpdateInfo:
    current_version: str
    latest_version: str
    has_update: bool
    release_name: str
    release_notes: str
    html_url: str
    asset_name: str
    asset_size: int
    download_urls: list[str]


def is_newer_version(latest: str, current: str = APP_VERSION) -> bool:
    lat = parse_semver_tuple(latest)
    cur = parse_semver_tuple(current)
    if lat is None or cur is None:
        return bool(latest.strip()) and latest.strip().lstrip("vV") != current.strip().lstrip("vV")
    return lat > cur


def _pick_exe_asset(assets: list[dict]) -> tuple[str, str, int]:
    fallback: tuple[str, str, int] | None = None
    for item in assets:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        url = str(item.get("browser_download_url") or "").strip()
        size = int(item.get("size") or 0)
        if not name.lower().endswith(".exe") or not url:
            continue
        if name.lower() == "mememanager.exe":
            return name, url, size
        if fallback is None:
            fallback = (name, url, size)
    if fallback is not None:
        return fallback
    return "", "", 0


def check_latest_app_release(
    current_version: str = APP_VERSION,
    timeout_sec: float = 8.0,
    api_url: str | None = None,
) -> AppUpdateInfo:
    endpoints = [api_url] if api_url else [GITHUB_LATEST_RELEASE_API, GITHUB_RELEASES_API]
    headers = {"Accept": "application/vnd.github+json", "User-Agent": APP_NAME}
    last_err = ""
    payload: dict | None = None

    with httpx.Client(timeout=timeout_sec, follow_redirects=True) as client:
        for url in endpoints:
            if not url:
                continue
            try:
                resp = client.get(url, headers=headers)
                if resp.status_code == 404:
                    last_err = "GitHub 仓库暂无已发布的正式 Release"
                    continue
                if not resp.is_success:
                    last_err = f"GitHub API 返回 HTTP {resp.status_code}"
                    continue
                data = resp.json()
                if isinstance(data, list):
                    non_draft = [r for r in data if isinstance(r, dict) and not r.get("draft")]
                    data = non_draft[0] if non_draft else None
                if isinstance(data, dict) and data.get("tag_name"):
                    payload = data
                    break
            except Exception as exc:
                last_err = str(exc)

    if payload is None:
        raise RuntimeError(last_err or "未能获取到 GitHub Release 信息")

    tag = str(payload.get("tag_name") or "").strip()
    release_name = str(payload.get("name") or tag).strip()
    release_notes = str(payload.get("body") or "").strip()
    html_url = str(payload.get("html_url") or GITHUB_RELEASES_URL).strip()
    asset_name, direct_url, asset_size = _pick_exe_asset(payload.get("assets") or [])
    download_urls = _mirrored_urls(direct_url) if direct_url else []

    return AppUpdateInfo(
        current_version=current_version,
        latest_version=tag.lstrip("vV") or tag,
        has_update=is_newer_version(tag, current_version),
        release_name=release_name,
        release_notes=release_notes,
        html_url=html_url,
        asset_name=asset_name,
        asset_size=asset_size,
        download_urls=download_urls,
    )


def is_frozen_executable() -> bool:
    return bool(getattr(sys, "frozen", False))


def resolve_update_target_path(asset_name: str, data_dir: Path | None = None) -> tuple[Path, bool]:
    """Return `(download_target_path, is_frozen_self_replace)`."""
    safe_name = os.path.basename(asset_name or "MemeManager.exe") or "MemeManager.exe"
    if is_frozen_executable():
        cur_exe = Path(sys.executable).resolve()
        return cur_exe.with_name(f"{cur_exe.stem}.update.exe"), True
    base = Path(data_dir) / "updates" if data_dir else resolve_runtime_base_dir() / "dist"
    return base / safe_name, False


def download_app_update(
    info: AppUpdateInfo,
    target_path: Path,
    progress_cb: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> Path:
    if not info.download_urls:
        raise RuntimeError("该发行版本未包含可下载的 .exe 安装包，请点击前往 GitHub Releases 查看")

    dest = Path(target_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part_file = dest.with_name(f"{dest.name}.part")
    if part_file.exists():
        part_file.unlink(missing_ok=True)

    last_err = ""
    downloaded_ok = False
    try:
        for url in info.download_urls:
            if cancel_check and cancel_check():
                raise InterruptedError("已取消下载更新")
            try:
                with httpx.Client(
                    timeout=httpx.Timeout(connect=10.0, read=60.0, write=15.0, pool=10.0),
                    follow_redirects=True,
                ) as client:
                    with client.stream("GET", url, headers={"User-Agent": APP_NAME}) as resp:
                        if not resp.is_success:
                            last_err = f"HTTP {resp.status_code} ({url})"
                            continue
                        ctype = (resp.headers.get("content-type") or "").lower()
                        if "text/html" in ctype:
                            last_err = f"下载镜像返回网页而非二进制文件 ({url})"
                            continue
                        total = int(resp.headers.get("content-length") or info.asset_size or 0)
                        done = 0
                        first_chunk = True
                        with open(part_file, "wb") as out:
                            for chunk in resp.iter_bytes(chunk_size=65536):
                                if cancel_check and cancel_check():
                                    raise InterruptedError("已取消下载更新")
                                if first_chunk:
                                    first_chunk = False
                                    if dest.suffix.lower() == ".exe" and not chunk.startswith(b"MZ"):
                                        raise ValueError("下载内容不是有效的 Windows 可执行文件")
                                out.write(chunk)
                                done += len(chunk)
                                if progress_cb:
                                    mb_done = done / (1024 * 1024)
                                    mb_total = total / (1024 * 1024) if total > 0 else 0.0
                                    msg = (
                                        f"正在下载更新 ({mb_done:.1f}/{mb_total:.1f} MB)..."
                                        if total > 0
                                        else f"正在下载更新 ({mb_done:.1f} MB)..."
                                    )
                                    progress_cb(done, total, msg)
                        if part_file.stat().st_size < 1024:
                            raise ValueError("下载文件体积异常过小")
                        downloaded_ok = True
                        break
            except InterruptedError:
                raise
            except Exception as exc:
                last_err = str(exc)
                part_file.unlink(missing_ok=True)

        if not downloaded_ok:
            raise RuntimeError(f"下载更新失败: {last_err or '所有下载源均不可用'}")

        if dest.exists():
            dest.unlink(missing_ok=True)
        part_file.replace(dest)
        return dest
    finally:
        part_file.unlink(missing_ok=True)


def schedule_exe_self_replace_and_restart(
    downloaded_exe: Path,
    current_exe: Path | None = None,
    pid: int | None = None,
) -> Path:
    """Spawn a detached Windows batch helper that replaces `current_exe` after exit and relaunches it."""
    target_exe = Path(current_exe or sys.executable).resolve()
    new_exe = Path(downloaded_exe).resolve()
    wait_pid = int(pid if pid is not None else os.getpid())

    script_fd, script_raw = tempfile.mkstemp(prefix="qqmememanager_update_", suffix=".bat")
    os.close(script_fd)
    script_path = Path(script_raw)
    script_content = (
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        f":waitloop\r\n"
        f'tasklist /FI "PID eq {wait_pid}" 2>nul | find "{wait_pid}" >nul\r\n'
        "if not errorlevel 1 (\r\n"
        "  timeout /t 1 /nobreak >nul\r\n"
        "  goto waitloop\r\n"
        ")\r\n"
        "timeout /t 1 /nobreak >nul\r\n"
        f'move /Y "{new_exe}" "{target_exe}" >nul\r\n'
        f'start "" "{target_exe}"\r\n'
        'del "%~f0" >nul 2>&1\r\n'
    )
    script_path.write_text(script_content, encoding="utf-8")

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200
    )
    subprocess.Popen(
        ["cmd.exe", "/c", str(script_path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
    )
    return script_path
