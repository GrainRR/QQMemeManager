from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

from app.core import local_qq_scanner as scanner
from tests.fake_backend import render_sample_png as _render_sample_png


def _make_sample_gif_bytes(frames: int = 2) -> bytes:
    imgs = []
    for idx in range(frames):
        color = (240 if idx % 2 == 0 else 40, 120, 220, 255)
        imgs.append(Image.new("RGBA", (24, 24), color))
    buf = io.BytesIO()
    imgs[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=imgs[1:],
        duration=40,
        loop=0,
    )
    return buf.getvalue()


def _make_sample_apng_bytes() -> bytes:
    f1 = Image.new("RGBA", (20, 20), (255, 80, 80, 255))
    f2 = Image.new("RGBA", (20, 20), (80, 200, 255, 255))
    buf = io.BytesIO()
    f1.save(buf, format="PNG", save_all=True, append_images=[f2], duration=50, loop=0)
    return buf.getvalue()


def _encrypt_marketface(gif_bytes: bytes) -> bytes:
    buf = bytearray(gif_bytes)
    for offset in range(0, len(buf), 50):
        for i in range(offset, min(offset + 20, len(buf))):
            buf[i] ^= 0xFF
    return bytes(buf)


def test_detect_qq_accounts_and_categories(tmp_path: Path, monkeypatch) -> None:
    tc_root = tmp_path / "Tencent Files"
    for uin, cats in (
        ("100001", ["personal_emoji", "marketface"]),
        ("200002", ["personal_emoji"]),
    ):
        db_dir = tc_root / uin / "nt_qq" / "nt_db"
        db_dir.mkdir(parents=True)
        (db_dir / "nt_msg.db").write_bytes(b"sqlite")
        nt_data = tc_root / uin / "nt_qq" / "nt_data"
        for c in cats:
            (nt_data / "Emoji" / c).mkdir(parents=True)
        if uin == "100001":
            (nt_data / "Pic").mkdir(parents=True)

    # Non-QQ directory and directory without nt_qq must be ignored
    (tc_root / "All Users").mkdir(parents=True)
    (tc_root / "300003").mkdir(parents=True)

    monkeypatch.setattr(
        scanner,
        "find_locking_qq_pid",
        lambda p: 4321 if f"{'200002'}" in str(p) else None,
    )

    accounts = scanner.detect_qq_accounts(tc_root)
    assert [a.uin for a in accounts] == ["200002", "100001"]
    assert accounts[0].is_logged_in is True
    assert accounts[0].pid == 4321
    assert accounts[1].is_logged_in is False

    assert accounts[1].categories == ["personal_emoji", "pic", "marketface"]


def test_marketface_xor_restore_and_read(tmp_path: Path) -> None:
    gif = _make_sample_gif_bytes(frames=2)
    encrypted = _encrypt_marketface(gif)
    assert encrypted[:6] not in (b"GIF87a", b"GIF89a")

    mf_file = tmp_path / "abc_marketface"
    mf_file.write_bytes(encrypted)

    restored = scanner.restore_marketface(encrypted)
    assert restored == gif
    loaded = scanner.read_local_qq_emoji_bytes(mf_file, category="marketface")
    assert loaded[:6] in (b"GIF87a", b"GIF89a")
    with Image.open(io.BytesIO(loaded)) as im:
        assert getattr(im, "n_frames", 1) == 2


def test_apng_detection_and_conversion() -> None:
    static_png = _render_sample_png((10, 20, 30), (200, 210, 220), 1)
    apng = _make_sample_apng_bytes()

    assert scanner.is_apng_bytes(static_png) is False
    assert scanner.is_apng_bytes(apng) is True

    gif = scanner.convert_apng_bytes_to_gif(apng)
    assert gif is not None and gif[:6] in (b"GIF87a", b"GIF89a")
    with Image.open(io.BytesIO(gif)) as im:
        assert getattr(im, "n_frames", 1) >= 2


def test_scan_local_qq_categories_and_nickname_cache(tmp_path: Path) -> None:
    tc_root = tmp_path / "Tencent Files"
    nt_data = tc_root / "999888" / "nt_qq" / "nt_data"

    # personal_emoji: APNG preferred over static PNG in same group + extensionless MD5 name + duplicate
    pe_root = nt_data / "Emoji" / "personal_emoji"
    (pe_root / "pack1" / "png").mkdir(parents=True)
    (pe_root / "pack1" / "apng").mkdir(parents=True)
    (pe_root / "pack1" / "png" / "hero.png").write_bytes(_render_sample_png((1, 2, 3), (4, 5, 6), 1))
    (pe_root / "pack1" / "apng" / "hero.png").write_bytes(_make_sample_apng_bytes())

    dup_bytes = _render_sample_png((99, 88, 77), (10, 20, 30), 2)
    (pe_root / "0123456789abcdef0123456789abcdef").write_bytes(dup_bytes)
    (pe_root / "copy_sticker.png").write_bytes(dup_bytes)

    stage_events: list[tuple[int, int, str]] = []
    personal_items = scanner.scan_local_qq_category(
        tc_root,
        "999888",
        "personal_emoji",
        stage_cb=lambda cur, tot, msg: stage_events.append((cur, tot, msg)),
    )
    assert len(personal_items) == 3
    assert any("筛选" in msg for _, _, msg in stage_events)
    assert any(cur == 3 and tot == 3 and "MD5" in msg for cur, tot, msg in stage_events)
    assert all(x.source_kind == "local_qq" for x in personal_items)
    hero_items = [x for x in personal_items if x.desc == "hero"]
    assert len(hero_items) == 1
    assert "apng" in hero_items[0].local_path.replace("\\", "/")
    assert sum(1 for x in personal_items if x.is_duplicate) == 2
    assert any(x.desc == "" for x in personal_items)

    # pic: only scans Ori/
    pic_root = nt_data / "Pic" / "2026-12"
    (pic_root / "Ori").mkdir(parents=True)
    (pic_root / "Thumb").mkdir(parents=True)
    (pic_root / "Ori" / "funny.png").write_bytes(dup_bytes)
    (pic_root / "Thumb" / "thumb_only.png").write_bytes(dup_bytes)
    pic_items = scanner.scan_local_qq_category(tc_root, "999888", "pic")
    assert len(pic_items) == 1
    assert pic_items[0].desc == "funny"

    # marketface: decrypts XOR sticker and skips .json
    mf_dir = nt_data / "Emoji" / "marketface" / "set1"
    mf_dir.mkdir(parents=True)
    (mf_dir / "cool_mf").write_bytes(_encrypt_marketface(_make_sample_gif_bytes()))
    (mf_dir / "config.json").write_text("{}", encoding="utf-8")
    mf_items = scanner.scan_local_qq_category(tc_root, "999888", "marketface")
    assert len(mf_items) == 1
    assert mf_items[0].desc == "cool_mf"

    # Nickname cache persistence
    cache = scanner.NicknameCache(tmp_path / "cache")
    cache.put("999888", "测试账号")
    assert cache.get("999888") == "测试账号"
