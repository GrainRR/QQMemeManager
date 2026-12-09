from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPixmap


def resource_path(rel_path: str) -> str:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    return (base / rel_path).as_posix()


@dataclass(frozen=True)
class ThemePalette:
    dark: bool
    window_bg: str
    panel_bg: str
    sub_bg: str
    card_bg: str
    card_hover: str
    border: str
    border_strong: str
    text_primary: str
    text_secondary: str
    text_muted: str
    checker_a: str
    checker_b: str
    accent: str
    indigo: str
    violet: str
    danger: str
    success: str
    warning: str


DARK_PALETTE = ThemePalette(
    dark=True,
    window_bg="#090D16",
    panel_bg="#111827",
    sub_bg="#0B1220",
    card_bg="#172033",
    card_hover="#1E293B",
    border="#1F2937",
    border_strong="#334155",
    text_primary="#F1F5F9",
    text_secondary="#CBD5E1",
    text_muted="#94A3B8",
    checker_a="#1E293B",
    checker_b="#151E2E",
    accent="#0284C7",
    indigo="#4F46E5",
    violet="#7C3AED",
    danger="#E11D48",
    success="#10B981",
    warning="#F59E0B",
)

LIGHT_PALETTE = ThemePalette(
    dark=False,
    window_bg="#F1F5F9",
    panel_bg="#FFFFFF",
    sub_bg="#F8FAFC",
    card_bg="#FFFFFF",
    card_hover="#F8FAFC",
    border="#E2E8F0",
    border_strong="#CBD5E1",
    text_primary="#0F172A",
    text_secondary="#334155",
    text_muted="#64748B",
    checker_a="#E2E8F0",
    checker_b="#F8FAFC",
    accent="#0284C7",
    indigo="#4F46E5",
    violet="#7C3AED",
    danger="#E11D48",
    success="#059669",
    warning="#D97706",
)


def get_palette(dark: bool) -> ThemePalette:
    return DARK_PALETTE if dark else LIGHT_PALETTE


def build_app_icon() -> QIcon:
    """Create a crisp multi-size app icon programmatically."""
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pix = QPixmap(size, size)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        grad = QLinearGradient(0, 0, size, size)
        grad.setColorAt(0.0, QColor("#0EA5E9"))
        grad.setColorAt(0.55, QColor("#2563EB"))
        grad.setColorAt(1.0, QColor("#6366F1"))

        radius = size * 0.24
        path = QPainterPath()
        path.addRoundedRect(size * 0.06, size * 0.06, size * 0.88, size * 0.88, radius, radius)
        painter.fillPath(path, grad)

        # Layered card motif inside icon
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 70))
        painter.drawRoundedRect(int(size * 0.22), int(size * 0.20), int(size * 0.44), int(size * 0.44), size * 0.1, size * 0.1)

        painter.setBrush(QColor(255, 255, 255, 235))
        painter.drawRoundedRect(int(size * 0.32), int(size * 0.30), int(size * 0.46), int(size * 0.46), size * 0.1, size * 0.1)

        # Cute smile eyes inside top card
        painter.setBrush(QColor("#2563EB"))
        eye_r = max(1.5, size * 0.045)
        painter.drawEllipse(int(size * 0.43), int(size * 0.46), int(eye_r * 2), int(eye_r * 2))
        painter.drawEllipse(int(size * 0.61), int(size * 0.46), int(eye_r * 2), int(eye_r * 2))
        painter.end()
        icon.addPixmap(pix)
    return icon


def build_stylesheet(dark: bool) -> str:
    p = get_palette(dark)
    scroll_thumb = "rgba(148, 163, 184, 0.35)" if dark else "rgba(100, 116, 139, 0.32)"
    scroll_hover = "rgba(148, 163, 184, 0.6)" if dark else "rgba(100, 116, 139, 0.55)"
    btn_sec_bg = "#1E293B" if dark else "#FFFFFF"
    btn_sec_hover = "#293548" if dark else "#F1F5F9"
    chip_checked_text = "#38BDF8" if dark else "#0284C7"
    banner_bg = "rgba(245, 158, 11, 0.12)" if dark else "rgba(245, 158, 11, 0.14)"
    banner_border = "rgba(245, 158, 11, 0.35)"
    banner_text = "#FDE68A" if dark else "#92400E"

    check_img = resource_path("assets/check.png")
    return f"""
    QMainWindow, QDialog {{
        background-color: {p.window_bg};
        color: {p.text_primary};
        font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
        font-size: 12px;
    }}
    QWidget {{
        color: {p.text_primary};
        font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    }}
    QFrame#HeaderBar {{
        background-color: {p.panel_bg};
        border-bottom: 1px solid {p.border};
    }}
    QFrame#ZonePanel {{
        background-color: {p.panel_bg};
        border: 1px solid {p.border};
        border-radius: 14px;
    }}
    QFrame#ZoneSubBar {{
        background-color: {p.sub_bg};
        border-top: 1px solid {p.border};
        border-bottom: 1px solid {p.border};
    }}
    QFrame#PullProgressBox {{
        background-color: {p.sub_bg};
        border-bottom: 1px solid {p.border};
    }}
    QFrame#ZoneFooter {{
        background-color: {p.sub_bg};
        border-top: 1px solid {p.border};
        border-bottom-left-radius: 14px;
        border-bottom-right-radius: 14px;
    }}
    QFrame#OfflineBanner {{
        background-color: {banner_bg};
        border: 1px solid {banner_border};
        border-radius: 12px;
    }}
    QLabel#OfflineBannerLabel {{
        color: {banner_text};
        font-size: 12px;
    }}
    QFrame#UploadTargetBanner {{
        background-color: {"rgba(56, 189, 248, 0.12)" if dark else "rgba(2, 132, 199, 0.09)"};
        border: 1px solid {"rgba(56, 189, 248, 0.30)" if dark else "rgba(2, 132, 199, 0.25)"};
        border-radius: 8px;
    }}
    QLabel#UploadTargetLabel {{
        color: {"#BAE6FD" if dark else "#0369A1"};
        font-size: 11px;
        font-weight: 600;
    }}
    QFrame#UpdateHeroCard {{
        background-color: {"rgba(14, 165, 233, 0.10)" if dark else "rgba(2, 132, 199, 0.06)"};
        border: 1px solid {"rgba(56, 189, 248, 0.42)" if dark else "rgba(2, 132, 199, 0.35)"};
        border-radius: 14px;
    }}
    QLabel#AboutSectionLabel {{
        color: {p.text_primary};
        font-size: 14px;
        font-weight: 700;
        padding-left: 2px;
    }}
    QLabel#AboutCardTitle {{
        color: {p.text_primary};
        font-size: 15px;
        font-weight: 700;
    }}
    QLabel#AboutHeroTitle {{
        color: {p.text_primary};
        font-size: 20px;
        font-weight: 700;
    }}
    QLabel#AboutAuthorTitle {{
        color: {p.text_primary};
        font-size: 16px;
        font-weight: 700;
    }}
    QLabel#VersionPill {{
        background-color: {btn_sec_bg};
        border: 1px solid {p.border_strong};
        color: {p.text_secondary};
        border-radius: 9px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: 600;
    }}
    QLabel#UpdateBadgeNew {{
        background-color: rgba(245, 158, 11, 0.18);
        border: 1px solid rgba(245, 158, 11, 0.45);
        color: {"#FCD34D" if dark else "#B45309"};
        border-radius: 9px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: 700;
    }}
    QLabel#UpdateBadgeOk {{
        background-color: rgba(16, 185, 129, 0.18);
        border: 1px solid rgba(16, 185, 129, 0.45);
        color: {"#34D399" if dark else "#047857"};
        border-radius: 9px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: 700;
    }}
    QFrame#TaskDock {{
        background-color: {p.panel_bg};
        border: 1px solid {p.border};
        border-radius: 12px;
    }}
    QLabel#MutedLabel {{
        color: {p.text_muted};
        font-size: 11px;
    }}
    QLabel#ZoneTitle {{
        color: {p.text_primary};
        font-size: 13px;
        font-weight: 600;
    }}
    QLabel#CountBadge {{
        background-color: {btn_sec_bg};
        border: 1px solid {p.border_strong};
        color: {p.text_secondary};
        border-radius: 9px;
        padding: 1px 7px;
        font-size: 11px;
        font-weight: 600;
    }}
    QLabel#TagExport {{
        background-color: rgba(16, 185, 129, 0.16);
        color: #10B981;
        border-radius: 6px;
        padding: 2px 6px;
        font-size: 10px;
        font-weight: 700;
    }}
    QLabel#TagWorkspace {{
        background-color: rgba(99, 102, 241, 0.18);
        color: #818CF8;
        border-radius: 6px;
        padding: 2px 6px;
        font-size: 10px;
        font-weight: 700;
    }}
    QLabel#TagUpload {{
        background-color: rgba(139, 92, 246, 0.18);
        color: #A78BFA;
        border-radius: 6px;
        padding: 2px 6px;
        font-size: 10px;
        font-weight: 700;
    }}
    QLineEdit, QSpinBox, QPlainTextEdit, QComboBox {{
        background-color: {p.sub_bg};
        border: 1px solid {p.border_strong};
        border-radius: 9px;
        padding: 5px 10px;
        color: {p.text_primary};
        selection-background-color: {p.accent};
    }}
    QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{
        border: 1px solid {p.accent};
    }}
    QComboBox::drop-down {{
        border: none;
        width: 22px;
    }}
    QComboBox::down-arrow {{
        width: 0;
        height: 0;
        border-left: 4px solid transparent;
        border-right: 4px solid transparent;
        border-top: 5px solid {p.text_muted};
        margin-right: 6px;
    }}
    QComboBox QAbstractItemView {{
        background-color: {p.panel_bg};
        border: 1px solid {p.border_strong};
        border-radius: 8px;
        padding: 4px;
        color: {p.text_primary};
        selection-background-color: {p.accent};
        selection-color: #FFFFFF;
        outline: none;
    }}
    QPushButton {{
        background-color: {btn_sec_bg};
        border: 1px solid {p.border_strong};
        border-radius: 9px;
        padding: 6px 12px;
        color: {p.text_primary};
        font-size: 12px;
        font-weight: 500;
    }}
    QPushButton:hover {{
        background-color: {btn_sec_hover};
    }}
    QPushButton:disabled {{
        opacity: 0.45;
        color: {p.text_muted};
    }}
    QPushButton[variant="primary"] {{
        background-color: {p.accent};
        border: 1px solid {p.accent};
        color: #FFFFFF;
        font-weight: 600;
    }}
    QPushButton[variant="primary"]:hover {{
        background-color: #0369A1;
    }}
    QPushButton[variant="indigo"] {{
        background-color: {p.indigo};
        border: 1px solid {p.indigo};
        color: #FFFFFF;
        font-weight: 600;
    }}
    QPushButton[variant="indigo"]:hover {{
        background-color: #4338CA;
    }}
    QPushButton[variant="violet"] {{
        background-color: {p.violet};
        border: 1px solid {p.violet};
        color: #FFFFFF;
        font-weight: 600;
    }}
    QPushButton[variant="violet"]:hover {{
        background-color: #6D28D9;
    }}
    QPushButton[variant="danger"] {{
        background-color: {p.danger};
        border: 1px solid {p.danger};
        color: #FFFFFF;
        font-weight: 600;
    }}
    QPushButton[variant="danger"]:hover {{
        background-color: #BE123C;
    }}
    QPushButton[variant="chip"] {{
        padding: 4px 6px;
        border-radius: 7px;
        font-size: 11px;
        border: 1px solid transparent;
        background-color: transparent;
        color: {p.text_muted};
    }}
    QPushButton[variant="chip"]:hover {{
        background-color: {btn_sec_hover};
        color: {p.text_primary};
    }}
    QPushButton[variant="chip"]:checked {{
        background-color: rgba(14, 165, 233, 0.16);
        border: 1px solid rgba(14, 165, 233, 0.35);
        color: {chip_checked_text};
        font-weight: 600;
    }}
    QPushButton[variant="seg"] {{
        padding: 5px 12px;
        border-radius: 8px;
        border: none;
        background-color: transparent;
        color: {p.text_muted};
        font-size: 12px;
    }}
    QPushButton[variant="seg"]:hover {{
        color: {p.text_primary};
    }}
    QPushButton[variant="seg"]:checked {{
        background-color: {p.accent};
        color: #FFFFFF;
        font-weight: 600;
    }}
    QFrame#SegmentedBox {{
        background-color: {p.sub_bg};
        border: 1px solid {p.border_strong};
        border-radius: 10px;
        padding: 2px;
    }}
    QCheckBox {{
        spacing: 6px;
        color: {p.text_secondary};
        font-size: 11px;
    }}
    QCheckBox::indicator {{
        width: 15px;
        height: 15px;
        border-radius: 4px;
        border: 1px solid {p.border_strong};
        background-color: {p.sub_bg};
    }}
    QCheckBox::indicator:checked {{
        background-color: {p.accent};
        border-color: {p.accent};
        image: url({check_img});
    }}
    QProgressBar {{
        background-color: {p.sub_bg};
        border: 1px solid {p.border};
        border-radius: 5px;
        height: 8px;
        text-align: center;
    }}
    QProgressBar::chunk {{
        background-color: {p.accent};
        border-radius: 4px;
    }}
    QSplitter::handle {{
        background-color: transparent;
        width: 6px;
    }}
    QSplitter::handle:hover {{
        background-color: rgba(14, 165, 233, 0.25);
        border-radius: 3px;
    }}
    QListView {{
        background-color: transparent;
        border: none;
        outline: none;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 8px;
        margin: 2px;
    }}
    QScrollBar::handle:vertical {{
        background: {scroll_thumb};
        border-radius: 4px;
        min-height: 24px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: {scroll_hover};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0px;
    }}
    QMenu {{
        background-color: {p.panel_bg};
        border: 1px solid {p.border_strong};
        border-radius: 10px;
        padding: 4px;
    }}
    QMenu::item {{
        padding: 6px 14px;
        border-radius: 6px;
    }}
    QMenu::item:selected {{
        background-color: {p.accent};
        color: #FFFFFF;
    }}
    """
