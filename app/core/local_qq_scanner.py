from __future__ import annotations

import configparser
import ctypes
import io
import json
import os
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path

import httpx
from PIL import Image, ImageSequence

from .image_utils import compute_md5_hex, detect_image_format, strip_file_extension
from .models import LocalQQAccount, QQFaceItem

DEFAULT_INI_PATH = r"C:\Users\Public\Documents\Tencent\QQ\UserDataInfo.ini"
NICKNAME_API = "https://uapis.cn/api/v1/social/qq/userinfo?qq={qq}"
NICKNAME_CACHE_TTL = 3600 * 24

CATEGORY_DISPLAY_MAP: dict[str, str] = {
    "personal_emoji": "个人收藏表情 (personal_emoji)",
    "pic": "收藏的图片 (Pic/Ori)",
    "marketface": "表情商店表情 (marketface)",
    "BaseEmojiSyastems": "系统表情 (BaseEmojiSyastems)",
    "emoji-recv": "接收到的表情 (emoji-recv)",
    "emoji-related": "候选表情 (emoji-related)",
}

CATEGORY_PRIORITY: dict[str, int] = {
    "personal_emoji": 0,
    "pic": 1,
    "marketface": 2,
    "BaseEmojiSyastems": 3,
    "emoji-recv": 4,
    "emoji-related": 5,
}

MARKETFACE_AUX_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".apng", ".json", ".ini"}


def get_category_display_name(folder_key: str) -> str:
    return CATEGORY_DISPLAY_MAP.get(folder_key, f"{folder_key} (其他分类)")


# ─────────────────────── Windows UserData / Tencent Files Discovery ───────────────────────


def _read_ini_userdata_path(ini_path: str = DEFAULT_INI_PATH) -> str | None:
    if not os.path.isfile(ini_path):
        return None
    try:
        raw = Path(ini_path).read_bytes()
    except OSError:
        return None

    for enc in ("utf-8", "gb18030", "utf-16", "gbk", "latin-1"):
        try:
            text = raw.decode(enc, errors="strict")
        except (UnicodeDecodeError, LookupError):
            continue
        if "[UserDataSet]" in text:
            parser = configparser.ConfigParser()
            try:
                parser.read_string(text)
                if parser.has_section("UserDataSet"):
                    val = parser.get("UserDataSet", "UserDataSavePath", fallback="").strip()
                    if val and os.path.isdir(val):
                        return val
            except Exception:
                continue
    return None


def _windows_documents_path() -> str | None:
    if sys.platform != "win32":
        return None
    try:
        import winreg

        sub_key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, sub_key) as key:
            val, _ = winreg.QueryValueEx(key, "Personal")
            return str(val)
    except Exception:
        return None


def _has_ntqq_accounts(tencent_dir: Path) -> bool:
    if not tencent_dir.is_dir():
        return False
    try:
        for child in tencent_dir.iterdir():
            if child.is_dir() and child.name.isdigit() and (child / "nt_qq").is_dir():
                return True
    except OSError:
        return False
    return False


def detect_tencent_files_path() -> str | None:
    candidates: list[Path] = []
    doc_path = _windows_documents_path()
    if doc_path:
        candidates.append(Path(doc_path))
    home = Path(os.path.expanduser("~"))
    candidates.extend([home / "Documents", home, Path(r"C:\Users\Public\Documents")])

    seen: set[Path] = set()
    for root in candidates:
        try:
            resolved = root.resolve()
        except OSError:
            continue
        if resolved in seen or not resolved.is_dir():
            continue
        seen.add(resolved)
        tencent_dir = resolved / "Tencent Files"
        if _has_ntqq_accounts(tencent_dir):
            return str(tencent_dir)
    return None


def get_userdata_save_path(custom_path: str = "", ini_path: str = DEFAULT_INI_PATH) -> str | None:
    if custom_path and os.path.isdir(custom_path):
        return str(Path(custom_path).resolve())
    from_ini = _read_ini_userdata_path(ini_path)
    if from_ini:
        return from_ini
    return detect_tencent_files_path()


# ─────────────────────── Windows Active QQ Process Detection (rstrtmgr.dll) ───────────────────────


def find_locking_qq_pid(file_path: Path) -> int | None:
    """Use Windows Restart Manager (rstrtmgr.dll) to detect if QQ.exe holds `nt_msg.db`."""
    if sys.platform != "win32" or not file_path.is_file():
        return None

    try:
        from ctypes import wintypes

        rstrtmgr = ctypes.WinDLL("rstrtmgr")

        class RM_UNIQUE_PROCESS(ctypes.Structure):
            _fields_ = [
                ("dwProcessId", wintypes.DWORD),
                ("ProcessStartTime", wintypes.FILETIME),
            ]

        class RM_PROCESS_INFO(ctypes.Structure):
            _fields_ = [
                ("Process", RM_UNIQUE_PROCESS),
                ("strAppName", wintypes.WCHAR * 256),
                ("strServiceShortName", wintypes.WCHAR * 64),
                ("ApplicationType", wintypes.UINT),
                ("AppStatus", wintypes.ULONG),
                ("TSSessionId", wintypes.DWORD),
                ("bRestartable", wintypes.BOOL),
            ]

        session_handle = wintypes.DWORD(0)
        session_key = ctypes.create_unicode_buffer(64)
        if rstrtmgr.RmStartSession(ctypes.byref(session_handle), 0, session_key) != 0:
            return None

        try:
            file_arr = (wintypes.LPCWSTR * 1)(str(file_path))
            if rstrtmgr.RmRegisterResources(session_handle, 1, file_arr, 0, None, 0, None) != 0:
                return None

            needed = wintypes.UINT(0)
            count = wintypes.UINT(0)
            reasons = wintypes.DWORD(0)
            ERROR_MORE_DATA = 234

            res = rstrtmgr.RmGetList(
                session_handle,
                ctypes.byref(needed),
                ctypes.byref(count),
                None,
                ctypes.byref(reasons),
            )
            if res != ERROR_MORE_DATA or needed.value == 0:
                return None

            buf_size = needed.value
            infos = (RM_PROCESS_INFO * buf_size)()
            count = wintypes.UINT(buf_size)
            res = rstrtmgr.RmGetList(
                session_handle,
                ctypes.byref(needed),
                ctypes.byref(count),
                infos,
                ctypes.byref(reasons),
            )
            if res != 0:
                return None

            for i in range(count.value):
                app_name = infos[i].strAppName.strip().lower()
                if "qq" in app_name:
                    return int(infos[i].Process.dwProcessId)
        finally:
            rstrtmgr.RmEndSession(session_handle)
    except Exception:
        return None
    return None


def list_qq_categories(userdata_root: str | Path, uin: str) -> list[str]:
    root = Path(userdata_root) / uin / "nt_qq" / "nt_data"
    emoji_root = root / "Emoji"
    cats: list[str] = []
    if emoji_root.is_dir():
        try:
            for entry in emoji_root.iterdir():
                if entry.is_dir():
                    cats.append(entry.name)
        except OSError:
            pass
    if (root / "Pic").is_dir():
        cats.append("pic")
    cats.sort(key=lambda c: (CATEGORY_PRIORITY.get(c, 99), c.lower()))
    return cats


def detect_qq_accounts(userdata_root: str | Path) -> list[LocalQQAccount]:
    root = Path(userdata_root)
    if not root.is_dir():
        return []

    accounts: list[LocalQQAccount] = []
    try:
        entries = [p for p in root.iterdir() if p.is_dir() and p.name.isdigit()]
    except OSError:
        return []

    for acc_dir in entries:
        nt_qq_dir = acc_dir / "nt_qq"
        if not nt_qq_dir.is_dir():
            continue
        uin = acc_dir.name
        nt_msg = nt_qq_dir / "nt_db" / "nt_msg.db"
        pid = find_locking_qq_pid(nt_msg)
        wal = nt_qq_dir / "nt_db" / "nt_msg.db-wal"

        mtime = 0.0
        for candidate in (wal, nt_msg, nt_qq_dir):
            try:
                if candidate.exists():
                    mtime = max(mtime, candidate.stat().st_mtime)
            except OSError:
                pass

        accounts.append(
            LocalQQAccount(
                uin=uin,
                is_logged_in=pid is not None,
                pid=pid,
                data_root=str(root),
                categories=list_qq_categories(root, uin),
                last_active_ts=mtime,
            )
        )

    accounts.sort(key=lambda a: (0 if a.is_logged_in else 1, -a.last_active_ts, a.uin))
    return accounts


# ─────────────────────── Nickname Cache & Lookup ───────────────────────


class NicknameCache:
    def __init__(self, data_dir: Path) -> None:
        self.file_path = Path(data_dir) / "qq_nicknames.json"

    def load_all(self) -> dict[str, dict]:
        if self.file_path.is_file():
            try:
                raw = json.loads(self.file_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return raw
            except Exception:
                pass
        return {}

    def get(self, uin: str) -> str:
        cache = self.load_all()
        entry = cache.get(uin)
        if isinstance(entry, dict) and entry.get("expire_at", 0) > time.time():
            return str(entry.get("name") or "")
        return ""

    def put(self, uin: str, name: str) -> None:
        if not name:
            return
        cache = self.load_all()
        cache[uin] = {"name": name, "expire_at": int(time.time()) + NICKNAME_CACHE_TTL}
        try:
            self.file_path.parent.mkdir(parents=True, exist_ok=True)
            self.file_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def fetch_remote_nickname(self, uin: str, timeout_sec: float = 5.0) -> str:
        cached = self.get(uin)
        if cached:
            return cached
        try:
            with httpx.Client(timeout=timeout_sec) as client:
                resp = client.get(NICKNAME_API.format(qq=uin))
                if resp.is_success:
                    payload = resp.json()
                    nick = str(payload.get("nickname") or "").strip()
                    if nick:
                        self.put(uin, nick)
                        return nick
        except Exception:
            pass
        return ""


# ─────────────────────── APNG / Marketface / Category Scanning ───────────────────────


def is_apng_bytes(data: bytes) -> bool:
    if len(data) < 8 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return False
    pos = 8
    while pos + 8 <= len(data):
        length = int.from_bytes(data[pos : pos + 4], "big")
        chunk_type = data[pos + 4 : pos + 8]
        if chunk_type == b"acTL":
            return True
        if chunk_type in (b"IDAT", b"IEND"):
            break
        pos += 12 + length
    return False


def is_apng_file(file_path: str | Path) -> bool:
    try:
        with open(file_path, "rb") as f:
            header = f.read(8)
            if header != b"\x89PNG\r\n\x1a\n":
                return False
            while True:
                lb = f.read(4)
                if len(lb) < 4:
                    break
                length = int.from_bytes(lb, "big")
                ctype = f.read(4)
                if ctype == b"acTL":
                    return True
                if ctype in (b"IDAT", b"IEND"):
                    break
                f.seek(length + 4, 1)
    except Exception:
        return False
    return False


def convert_apng_bytes_to_gif(apng_bytes: bytes) -> bytes | None:
    try:
        with Image.open(io.BytesIO(apng_bytes)) as im:
            frames = []
            durations = []
            for frame in ImageSequence.Iterator(im):
                frames.append(frame.convert("RGBA"))
                dur = int(frame.info.get("duration", 40) or 40)
                durations.append(max(dur, 20))
            if not frames:
                return None
            out = io.BytesIO()
            frames[0].save(
                out,
                format="GIF",
                save_all=True,
                append_images=frames[1:],
                duration=durations,
                loop=0,
                disposal=2,
            )
            return out.getvalue()
    except Exception:
        return None


def restore_marketface(data: bytes) -> bytes:
    """Restore QQNT marketface (20-byte XOR 0xFF + 30-byte plain cycle)."""
    if len(data) >= 6 and data[:6] in (b"GIF87a", b"GIF89a"):
        return data
    out = bytearray(data)
    for offset in range(0, len(out), 50):
        end = min(offset + 20, len(out))
        for i in range(offset, end):
            out[i] ^= 0xFF
    return bytes(out)


def read_marketface_gif(file_path: str | Path) -> bytes | None:
    try:
        raw = Path(file_path).read_bytes()
        restored = restore_marketface(raw)
        if len(restored) < 6 or restored[:6] not in (b"GIF87a", b"GIF89a"):
            return None
        with Image.open(io.BytesIO(restored)) as im:
            im.load()
        return restored
    except Exception:
        return None


def read_local_qq_emoji_bytes(
    file_path: str | Path,
    category: str = "",
    convert_apng: bool = False,
) -> bytes:
    path = Path(file_path)
    if category.lower() == "marketface":
        restored = read_marketface_gif(path)
        if restored is None:
            raise ValueError(f"无法还原 marketface 文件: {path.name}")
        return restored

    raw = path.read_bytes()
    if convert_apng and is_apng_bytes(raw):
        gif = convert_apng_bytes_to_gif(raw)
        if gif is not None:
            return gif
    return raw


def _sniff_file_ext(file_path: str | Path) -> str | None:
    try:
        with open(file_path, "rb") as f:
            head = f.read(16)
        ext = detect_image_format(head).ext
        return None if ext == "bin" else ext
    except OSError:
        return None


def _emoji_group_key(file_path: str, emoji_root: Path) -> str:
    try:
        rel_path = os.path.relpath(file_path, str(emoji_root))
    except Exception:
        rel_path = os.path.basename(file_path)
    rel_dir = os.path.dirname(rel_path)
    file_base = os.path.splitext(os.path.basename(file_path))[0].lower()
    clean_name = re.sub(r"_\d+$", "", file_base)
    normalized_dir = re.sub(
        r"(?:[\\/]|^)(apng|png|ori|raw|thumb|preview)$", "", rel_dir, flags=re.IGNORECASE
    )
    if normalized_dir.lower() in (".", "apng", "png", "ori", "raw", "thumb", "preview"):
        normalized_dir = ""
    if normalized_dir:
        return f"{normalized_dir}/{clean_name}".replace("\\", "/").lower().strip("/")
    return clean_name.lower().strip("/")


def _score_emoji_candidate(file_path: str, ext: str) -> float:
    score = 0.0
    file_base = os.path.splitext(os.path.basename(file_path))[0].lower()
    lowered = file_path.lower().replace("\\", "/")

    if (ext == "png" and is_apng_file(file_path)) or ext == "gif":
        score += 1000.0
    if not re.search(r"_\d+$", file_base):
        score += 200.0
    if "/apng/" in lowered or lowered.endswith("/apng"):
        score += 100.0
    elif "/ori/" in lowered or "/raw/" in lowered:
        score += 80.0
    elif "/png/" in lowered:
        score += 40.0
    elif "/thumb/" in lowered or "/preview/" in lowered:
        score -= 100.0

    try:
        score += min(os.path.getsize(file_path) / 1024.0, 50.0)
    except OSError:
        pass
    return score


def scan_local_qq_category(
    userdata_root: str | Path,
    uin: str,
    category: str,
    progress_cb: Callable[[int, int], None] | None = None,
    stage_cb: Callable[[int, int, str], None] | None = None,
) -> list[QQFaceItem]:
    nt_data = Path(userdata_root) / uin / "nt_qq" / "nt_data"
    cat_lower = category.lower()
    selected_paths: list[str] = []

    if stage_cb:
        stage_cb(0, 0, f"正在扫描 {get_category_display_name(category)} 目录...")

    if cat_lower == "pic":
        pic_root = nt_data / "Pic"
        if pic_root.is_dir():
            candidates = [
                os.path.join(root, fname)
                for root, _, files in os.walk(str(pic_root))
                if os.path.basename(root).lower() == "ori"
                for fname in files
            ]
            total = len(candidates)
            for idx, fp in enumerate(candidates):
                if progress_cb:
                    progress_cb(idx + 1, total)
                if stage_cb:
                    stage_cb(idx + 1, total, "正在扫描收藏图片...")
                if _sniff_file_ext(fp):
                    selected_paths.append(fp)
        selected_paths.sort()
    elif cat_lower == "marketface":
        mf_root = nt_data / "Emoji" / category
        if mf_root.is_dir():
            candidates = [
                os.path.join(root, fname)
                for root, _, files in os.walk(str(mf_root))
                for fname in files
                if Path(fname).suffix.lower() not in MARKETFACE_AUX_SUFFIXES
            ]
            total = len(candidates)
            for idx, fp in enumerate(candidates):
                if progress_cb:
                    progress_cb(idx + 1, total)
                if stage_cb:
                    stage_cb(idx + 1, total, "正在解析商城表情数据...")
                if read_marketface_gif(fp) is not None:
                    selected_paths.append(fp)
        selected_paths.sort()
    else:
        emoji_root = nt_data / "Emoji" / category
        if emoji_root.is_dir():
            raw_files = [
                os.path.join(root, fname)
                for root, _, files in os.walk(str(emoji_root))
                for fname in files
            ]
            groups: dict[str, tuple[str, float]] = {}
            total = len(raw_files)
            for idx, fp in enumerate(raw_files):
                if progress_cb:
                    progress_cb(idx + 1, total)
                if stage_cb:
                    stage_cb(idx + 1, total, "正在筛选原图与动图...")
                ext = _sniff_file_ext(fp)
                if not ext:
                    continue
                gkey = _emoji_group_key(fp, emoji_root)
                score = _score_emoji_candidate(fp, ext)
                if gkey not in groups or score > groups[gkey][1]:
                    groups[gkey] = (fp, score)
            selected_paths = sorted(val[0] for val in groups.values())

    # Sort newest modified first for personal_emoji / pic so user sees most recently added emojis on top
    if cat_lower in ("personal_emoji", "pic"):
        selected_paths.sort(key=lambda p: os.path.getmtime(p) if os.path.exists(p) else 0.0, reverse=True)

    raw_items: list[tuple[str, str, str]] = []
    md5_counts: dict[str, int] = {}
    parse_total = len(selected_paths)
    for idx, fp in enumerate(selected_paths):
        if stage_cb:
            stage_cb(idx + 1, parse_total, "正在读取表情并计算 MD5...")
        try:
            data = read_local_qq_emoji_bytes(fp, category=category, convert_apng=False)
        except Exception:
            continue
        md5 = compute_md5_hex(data)
        md5_counts[md5] = md5_counts.get(md5, 0) + 1
        desc = strip_file_extension(fp)
        # If filename is a raw 32-char hex MD5 hash, treat remark as empty instead of cluttering with hex
        if re.fullmatch(r"[0-9a-fA-F]{32}(?:_\d+)?", desc):
            desc = ""
        raw_items.append((fp, md5, desc))

    items: list[QQFaceItem] = []
    for idx, (fp, md5, desc) in enumerate(raw_items):
        emoji_id = f"local:{uin}:{category}:{md5}:{idx}"
        items.append(
            QQFaceItem(
                emoji_id=emoji_id,
                md5=md5,
                desc=desc,
                url="",
                order_index=idx,
                is_duplicate=md5_counts.get(md5, 0) > 1,
                source_kind="local_qq",
                local_path=fp,
                category=category,
            )
        )
    return items
