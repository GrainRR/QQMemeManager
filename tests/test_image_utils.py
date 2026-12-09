from app.core.image_utils import (
    compute_md5_hex,
    detect_image_format,
    md5_from_emoji_id,
    sanitize_filename_segment,
    strip_file_extension,
)


def test_detect_image_format():
    assert detect_image_format(b"\x89PNG\r\n\x1a\nxxxx").ext == "png"
    assert detect_image_format(b"GIF89axxxx").ext == "gif"
    assert detect_image_format(b"\xff\xd8\xff\xe0xxxx").ext == "jpg"
    assert detect_image_format(b"RIFF1234WEBP").ext == "webp"
    assert detect_image_format(b"BM1234").ext == "bmp"
    assert detect_image_format(b"not an image").ext == "bin"


def test_md5_and_emoji_id_helpers():
    assert compute_md5_hex(b"abc") == "900150983CD24FB0D6963F7D28E17F72"
    eid = "2550419068_0_0_0_2765030d118f8e04b1bfb8dc773c343b_0_0"
    assert md5_from_emoji_id(eid) == "2765030D118F8E04B1BFB8DC773C343B"
    assert md5_from_emoji_id("bad") is None


def test_filename_sanitization():
    assert sanitize_filename_segment('  a/b:c*d?e"f<g>h|  ') == "a_b_c_d_e_f_g_h_"
    assert strip_file_extension("funny_cat.gif") == "funny_cat"
