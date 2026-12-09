from __future__ import annotations

import base64
import io
import re
from dataclasses import dataclass

from PIL import Image, ImageDraw

from app.core.image_utils import compute_md5_hex
from app.core.models import ConnectionStatus
from app.core.reorder_planner import apply_move_to_front
from app.core.snowluma_client import RawCustomFace


def _draw_sticker_frame(
    bg: tuple[int, int, int],
    fg: tuple[int, int, int],
    mood: int,
    bounce_y: int = 0,
    wink: bool = False,
) -> Image.Image:
    size = 128
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = 14
    top = pad + bounce_y
    bottom = size - pad + bounce_y
    draw.ellipse((pad, top, size - pad, bottom), fill=(*bg, 255), outline=(*fg, 60), width=3)
    draw.arc((24, top + 8, size - 24, bottom - 28), start=205, end=335, fill=(255, 255, 255, 160), width=4)

    eye_y = 52 + bounce_y
    draw.ellipse((38, eye_y - 7, 50, eye_y + 7), fill=(*fg, 255))
    if wink:
        draw.line((76, eye_y, 92, eye_y), fill=(*fg, 255), width=4)
    else:
        draw.ellipse((78, eye_y - 7, 90, eye_y + 7), fill=(*fg, 255))

    draw.ellipse((25, eye_y + 10, 39, eye_y + 20), fill=(251, 113, 133, 190))
    draw.ellipse((89, eye_y + 10, 103, eye_y + 20), fill=(251, 113, 133, 190))

    mouth_y = 78 + bounce_y
    if mood % 4 == 0:
        draw.arc((44, mouth_y - 12, 84, mouth_y + 14), start=15, end=165, fill=(*fg, 255), width=4)
    elif mood % 4 == 1:
        draw.ellipse((55, mouth_y - 6, 73, mouth_y + 12), fill=(*fg, 255))
    elif mood % 4 == 2:
        draw.line((48, mouth_y + 2, 80, mouth_y + 2), fill=(*fg, 255), width=4)
    else:
        draw.polygon([(46, mouth_y - 2), (82, mouth_y - 2), (64, mouth_y + 14)], fill=(*fg, 255))

    return img


def render_sample_png(bg: tuple[int, int, int], fg: tuple[int, int, int], mood: int) -> bytes:
    buf = io.BytesIO()
    _draw_sticker_frame(bg, fg, mood).save(buf, format="PNG")
    return buf.getvalue()


def render_sample_gif(bg: tuple[int, int, int], fg: tuple[int, int, int], mood: int) -> bytes:
    frames = [
        _draw_sticker_frame(bg, fg, mood, bounce_y=-3, wink=False).convert("RGBA"),
        _draw_sticker_frame(bg, fg, mood, bounce_y=3, wink=True).convert("RGBA"),
    ]
    buf = io.BytesIO()
    frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=320,
        loop=0,
        disposal=2,
    )
    return buf.getvalue()


def _decode_base64_source(file_source: str) -> bytes:
    if file_source.startswith("base64://"):
        return base64.b64decode(file_source[9:])
    match = re.match(r"^data:[^;,]*;base64,(.*)$", file_source, flags=re.IGNORECASE | re.DOTALL)
    if match:
        return base64.b64decode(match.group(1))
    raise ValueError("FakeFaceBackend only accepts base64:// or data:;base64, sources")


@dataclass
class _FakeFaceRecord:
    emoji_id: str
    md5: str
    desc: str
    url: str
    data: bytes


class FakeFaceBackend:
    """In-memory stub CustomFaceBackend used exclusively inside automated tests."""

    uin = "2550419068"

    def __init__(self, seed_samples: bool = True) -> None:
        self._faces: list[_FakeFaceRecord] = []
        if seed_samples:
            specs: list[tuple[str, tuple[int, int, int], tuple[int, int, int], bool]] = [
                ("开心摸鱼", (253, 224, 71), (30, 41, 59), True),
                ("震撼我妈", (125, 211, 252), (15, 23, 42), False),
                ("冷静吃瓜", (134, 239, 172), (20, 83, 45), False),
                ("打工人叹气", (253, 186, 116), (67, 20, 7), False),
                ("猫猫暗中观察", (196, 181, 253), (46, 16, 101), True),
                ("确实如此", (249, 168, 212), (80, 7, 36), False),
                ("收到老板", (147, 197, 253), (23, 37, 84), False),
                ("无语凝噎", (203, 213, 225), (15, 23, 42), False),
            ]
            for idx, (desc, bg, fg, animated) in enumerate(specs):
                data = render_sample_gif(bg, fg, idx) if animated else render_sample_png(bg, fg, idx)
                md5 = compute_md5_hex(data)
                emoji_id = f"{self.uin}_0_0_0_{md5}_0_0"
                self._faces.append(
                    _FakeFaceRecord(
                        emoji_id=emoji_id,
                        md5=md5,
                        desc=desc,
                        url=f"https://p.qpic.cn/qq_expression/{self.uin}/{emoji_id}/0",
                        data=data,
                    )
                )

    def check_connection(self) -> ConnectionStatus:
        return ConnectionStatus(
            mode="snowluma",
            online=True,
            uin=self.uin,
            nickname="测试账号",
            message="测试后端已就绪",
        )

    def fetch_custom_face_details(self, count: int) -> list[RawCustomFace]:
        return [
            RawCustomFace(emoji_id=f.emoji_id, md5=f.md5, desc=f.desc, url=f.url)
            for f in self._faces[:count]
        ]

    def add_custom_face(self, file_source: str, desc: str = "") -> str:
        data = _decode_base64_source(file_source)
        md5 = compute_md5_hex(data)
        emoji_id = f"{self.uin}_0_0_0_{md5}_0_0"
        self._faces = [f for f in self._faces if f.emoji_id != emoji_id]
        self._faces.insert(
            0,
            _FakeFaceRecord(
                emoji_id=emoji_id,
                md5=md5,
                desc=desc.strip(),
                url=f"https://p.qpic.cn/qq_expression/{self.uin}/{emoji_id}/0",
                data=data,
            ),
        )
        return emoji_id

    def delete_custom_face(self, emoji_id: str) -> None:
        before = len(self._faces)
        self._faces = [f for f in self._faces if f.emoji_id != emoji_id]
        if len(self._faces) == before:
            raise RuntimeError(f"收藏夹不存在 emoji_id: {emoji_id}")

    def modify_custom_face(self, emoji_id: str, desc: str) -> None:
        for f in self._faces:
            if f.emoji_id == emoji_id:
                f.desc = desc
                return
        raise RuntimeError(f"收藏夹不存在 emoji_id: {emoji_id}")

    def move_custom_face_to_front(self, emoji_id: str) -> None:
        reordered = apply_move_to_front([f.emoji_id for f in self._faces], emoji_id)
        by_id = {f.emoji_id: f for f in self._faces}
        self._faces = [by_id[eid] for eid in reordered]

    def fetch_image_bytes(self, face: RawCustomFace) -> bytes:
        for f in self._faces:
            if f.emoji_id == face.emoji_id:
                return f.data
        raise RuntimeError(f"图片不存在: {face.emoji_id}")
