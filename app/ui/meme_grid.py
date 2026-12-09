from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QAbstractListModel, QByteArray, QMimeData, QModelIndex, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QListView, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from app.core.image_utils import SUPPORTED_IMAGE_EXTS, detect_image_format
from app.ui.theme import ThemePalette, get_palette

MIME_ROWS = "application/x-mememanager-rows"


@dataclass
class GridCardEntry:
    key: str
    title: str
    sub_badge: str = ""
    sub_badge_color: str = "#0284C7"
    extra_badge: str = ""
    extra_badge_color: str = "#F59E0B"
    tooltip: str = ""
    is_gif: bool = False


class MemeListModel(QAbstractListModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._items: list[GridCardEntry] = []
        self._pixmaps: dict[str, QPixmap] = {}

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self._items)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._items)):
            return None
        entry = self._items[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return entry.title
        if role == Qt.ItemDataRole.ToolTipRole:
            return entry.tooltip or entry.title
        if role == Qt.ItemDataRole.UserRole:
            return entry
        if role == Qt.ItemDataRole.UserRole + 1:
            return self._pixmaps.get(entry.key)
        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        base = super().flags(index)
        if index.isValid():
            return base | Qt.ItemFlag.ItemIsDragEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
        return base | Qt.ItemFlag.ItemIsDropEnabled

    def mimeTypes(self) -> list[str]:
        return [MIME_ROWS]

    def mimeData(self, indexes: list[QModelIndex]) -> QMimeData:
        mime = QMimeData()
        rows = sorted({idx.row() for idx in indexes if idx.isValid()})
        mime.setData(MIME_ROWS, QByteArray(json.dumps(rows).encode("utf-8")))
        return mime

    def set_items(self, items: list[GridCardEntry]) -> None:
        self.beginResetModel()
        self._items = list(items)
        self.endResetModel()

    def items(self) -> list[GridCardEntry]:
        return list(self._items)

    def set_pixmap_bytes(self, key: str, raw: bytes) -> None:
        pix = QPixmap()
        if not pix.loadFromData(raw):
            return
        is_gif = detect_image_format(raw).ext == "gif"
        self._pixmaps[key] = pix
        for row, item in enumerate(self._items):
            if item.key == key:
                item.is_gif = is_gif
                idx = self.index(row, 0)
                self.dataChanged.emit(idx, idx, [Qt.ItemDataRole.UserRole, Qt.ItemDataRole.UserRole + 1])

    def get_pixmap(self, key: str) -> QPixmap | None:
        return self._pixmaps.get(key)


class MemeCardDelegate(QStyledItemDelegate):
    MIN_CARD_W = 82
    DEFAULT_CARD_W = 122
    MAX_CARD_W = 242
    CARD_STEP = 20
    CAPTION_EXTRA_H = 26

    def __init__(self, palette: ThemePalette, parent=None) -> None:
        super().__init__(parent)
        self.palette = palette
        self.card_w = self.DEFAULT_CARD_W
        self.card_h = self.DEFAULT_CARD_W + self.CAPTION_EXTRA_H

    def set_card_width(self, card_w: int) -> int:
        clamped = max(self.MIN_CARD_W, min(self.MAX_CARD_W, int(card_w)))
        self.card_w = clamped
        self.card_h = clamped + self.CAPTION_EXTRA_H
        return clamped

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        return QSize(self.card_w, self.card_h)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        entry: GridCardEntry | None = index.data(Qt.ItemDataRole.UserRole)
        if entry is None:
            return
        pix: QPixmap | None = index.data(Qt.ItemDataRole.UserRole + 1)
        is_selected = bool(option.state & QStyle.StateFlag.State_Selected)
        is_hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = option.rect.adjusted(4, 4, -4, -4)
        card_path = QPainterPath()
        card_path.addRoundedRect(rect, 11, 11)

        bg = QColor(self.palette.card_hover if is_hovered else self.palette.card_bg)
        painter.fillPath(card_path, bg)

        if is_selected:
            painter.fillPath(card_path, QColor(14, 165, 233, 28))
            pen = QPen(QColor("#0EA5E9"), 2.0)
        elif is_hovered:
            pen = QPen(QColor(self.palette.border_strong), 1.4)
        else:
            pen = QPen(QColor(self.palette.border), 1.0)
        painter.setPen(pen)
        painter.drawPath(card_path)

        # Thumbnail box with checkerboard background
        thumb_rect = QRect(rect.left() + 6, rect.top() + 6, rect.width() - 12, rect.width() - 12)
        thumb_path = QPainterPath()
        thumb_path.addRoundedRect(thumb_rect, 8, 8)
        painter.save()
        painter.setClipPath(thumb_path)
        self._paint_checkerboard(painter, thumb_rect)

        if pix is not None and not pix.isNull():
            scaled = pix.scaled(
                thumb_rect.size() - QSize(6, 6),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            px = thumb_rect.left() + (thumb_rect.width() - scaled.width()) // 2
            py = thumb_rect.top() + (thumb_rect.height() - scaled.height()) // 2
            painter.drawPixmap(px, py, scaled)
        else:
            painter.setPen(QColor(self.palette.text_muted))
            painter.drawText(thumb_rect, Qt.AlignmentFlag.AlignCenter, "加载中...")
        painter.restore()

        # Order index badge (#N)
        compact = rect.width() < 96
        pill_pt = 7 if compact else 8
        pill_h = 14 if compact else 16
        order_text = f"#{index.row() + 1}"
        self._draw_pill(
            painter,
            QPoint(thumb_rect.left() + 4, thumb_rect.top() + 4),
            order_text,
            QColor(15, 23, 42, 185),
            QColor("#FFFFFF"),
            font_pt=pill_pt,
            height=pill_h,
        )

        # Selection check indicator top-right
        chk_rect = QRect(thumb_rect.right() - 20, thumb_rect.top() + 4, 16, 16)
        chk_path = QPainterPath()
        chk_path.addRoundedRect(chk_rect, 4, 4)
        if is_selected:
            painter.fillPath(chk_path, QColor("#0EA5E9"))
            painter.setPen(QPen(QColor("#FFFFFF"), 1.8))
            painter.drawLine(chk_rect.left() + 4, chk_rect.top() + 8, chk_rect.left() + 7, chk_rect.top() + 11)
            painter.drawLine(chk_rect.left() + 7, chk_rect.top() + 11, chk_rect.left() + 12, chk_rect.top() + 5)
        elif is_hovered:
            painter.fillPath(chk_path, QColor(15, 23, 42, 120))
            painter.setPen(QPen(QColor(255, 255, 255, 190), 1.1))
            painter.drawPath(chk_path)

        # Bottom-left badge (source or upload status)
        badge_y = thumb_rect.bottom() - (pill_h + 3)
        if entry.sub_badge:
            self._draw_pill(
                painter,
                QPoint(thumb_rect.left() + 4, badge_y),
                entry.sub_badge,
                QColor(entry.sub_badge_color),
                QColor("#FFFFFF"),
                font_pt=pill_pt,
                height=pill_h,
            )

        # Bottom-right badge (extra status / GIF)
        right_label = entry.extra_badge or ("GIF" if entry.is_gif else "")
        right_color = entry.extra_badge_color if entry.extra_badge else "#334155"
        if right_label:
            font = QFont(painter.font())
            font.setPointSize(pill_pt)
            font.setBold(True)
            fm = QFontMetrics(font)
            w = fm.horizontalAdvance(right_label) + (8 if compact else 10)
            self._draw_pill(
                painter,
                QPoint(thumb_rect.right() - w - 3, badge_y),
                right_label,
                QColor(right_color),
                QColor("#FFFFFF"),
                font_pt=pill_pt,
                height=pill_h,
            )

        # Caption row at bottom
        cap_rect = QRect(rect.left() + 7, thumb_rect.bottom() + 4, rect.width() - 14, rect.bottom() - thumb_rect.bottom() - 6)
        cap_font = QFont(painter.font())
        cap_font.setPointSize(9)
        painter.setFont(cap_font)
        if entry.title:
            painter.setPen(QColor(self.palette.text_primary))
            text = QFontMetrics(cap_font).elidedText(entry.title, Qt.TextElideMode.ElideRight, cap_rect.width())
        else:
            painter.setPen(QColor(self.palette.text_muted))
            text = "无备注"
        painter.drawText(cap_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)

        painter.restore()

    def _paint_checkerboard(self, painter: QPainter, rect: QRect) -> None:
        c1 = QColor(self.palette.checker_a)
        c2 = QColor(self.palette.checker_b)
        step = 10
        painter.fillRect(rect, c2)
        for y in range(rect.top(), rect.bottom() + 1, step):
            row = (y - rect.top()) // step
            for x in range(rect.left(), rect.right() + 1, step):
                col = (x - rect.left()) // step
                if (row + col) % 2 == 0:
                    painter.fillRect(QRect(x, y, step, step), c1)

    def _draw_pill(
        self,
        painter: QPainter,
        top_left: QPoint,
        text: str,
        bg: QColor,
        fg: QColor,
        font_pt: int = 8,
        height: int = 16,
    ) -> None:
        painter.save()
        font = QFont(painter.font())
        font.setPointSize(font_pt)
        font.setBold(True)
        painter.setFont(font)
        fm = QFontMetrics(font)
        pad_x = 8 if font_pt < 8 else 10
        w = fm.horizontalAdvance(text) + pad_x
        r = QRect(top_left.x(), top_left.y(), w, height)
        path = QPainterPath()
        path.addRoundedRect(r, 4, 4)
        painter.fillPath(path, bg)
        painter.setPen(fg)
        painter.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()


class MemeGridView(QListView):
    """High-performance icon grid supporting Shift-multi-select, internal drag-reorder, and external file drops."""

    order_reordered = Signal(list, int)  # dragged_rows: list[int], insert_before_row: int
    files_dropped = Signal(list)  # list[str] file or folder paths
    card_double_clicked = Signal(int)  # row
    zoom_step_requested = Signal(int)  # +1 enlarge, -1 shrink

    def __init__(self, enable_reorder: bool = False, empty_hint: str = "", parent=None) -> None:
        super().__init__(parent)
        self.enable_reorder = enable_reorder
        self.empty_hint = empty_hint
        self._drop_insert_row: int | None = None

        self.setViewMode(QListView.ViewMode.IconMode)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWrapping(True)
        self.setUniformItemSizes(True)
        self.setSpacing(6)
        self.setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setSelectionRectVisible(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDropIndicatorShown(False)

        if enable_reorder:
            self.setDragEnabled(True)
            self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
            self.setDefaultDropAction(Qt.DropAction.MoveAction)
        else:
            self.setDragEnabled(False)
            self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)

        self._model = MemeListModel(self)
        self._delegate = MemeCardDelegate(get_palette(True), self)
        self.setModel(self._model)
        self.setItemDelegate(self._delegate)
        self.doubleClicked.connect(lambda idx: self.card_double_clicked.emit(idx.row()))

    def grid_model(self) -> MemeListModel:
        return self._model

    def apply_theme(self, dark: bool) -> None:
        self._delegate.palette = get_palette(dark)
        self.viewport().update()

    def card_size(self) -> int:
        return self._delegate.card_w

    def set_card_size(self, card_width: int) -> int:
        clamped = self._delegate.set_card_width(card_width)
        self.doItemsLayout()
        self.viewport().update()
        return clamped

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            if delta != 0:
                self.zoom_step_requested.emit(1 if delta > 0 else -1)
                event.accept()
                return
        super().wheelEvent(event)

    def selected_rows(self) -> list[int]:
        return sorted({idx.row() for idx in self.selectionModel().selectedIndexes()})

    def select_rows(self, rows: list[int]) -> None:
        sel = self.selectionModel()
        sel.clearSelection()
        from PySide6.QtCore import QItemSelection, QItemSelectionModel

        selection = QItemSelection()
        for r in rows:
            if 0 <= r < self._model.rowCount():
                idx = self._model.index(r, 0)
                selection.select(idx, idx)
        sel.select(selection, QItemSelectionModel.SelectionFlag.Select)

    def _compute_insert_row(self, pos: QPoint) -> int:
        count = self._model.rowCount()
        if count == 0:
            return 0
        idx = self.indexAt(pos)
        if idx.isValid():
            rect = self.visualRect(idx)
            return idx.row() if pos.x() < rect.center().x() else idx.row() + 1

        # Find nearest row when dropping in gap or past end
        best_row = count
        best_dist = 10**9
        for r in range(count):
            vr = self.visualRect(self._model.index(r, 0))
            dist = (pos.y() - vr.center().y()) ** 2 + (pos.x() - vr.center().x()) ** 2
            if dist < best_dist:
                best_dist = dist
                best_row = r if pos.x() < vr.center().x() else r + 1
        return best_row

    def dragEnterEvent(self, event) -> None:
        mime = event.mimeData()
        if (self.enable_reorder and mime.hasFormat(MIME_ROWS) and event.source() is self) or mime.hasUrls():
            event.acceptProposedAction()
            return
        event.ignore()

    def dragMoveEvent(self, event) -> None:
        mime = event.mimeData()
        if self.enable_reorder and mime.hasFormat(MIME_ROWS) and event.source() is self:
            pos = event.position().toPoint()
            self._drop_insert_row = self._compute_insert_row(pos)
            self.viewport().update()
            event.acceptProposedAction()
            return
        if mime.hasUrls():
            event.acceptProposedAction()
            return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._drop_insert_row = None
        self.viewport().update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        mime = event.mimeData()
        if self.enable_reorder and mime.hasFormat(MIME_ROWS) and event.source() is self:
            raw = bytes(mime.data(MIME_ROWS)).decode("utf-8")
            dragged_rows = json.loads(raw)
            insert_row = self._compute_insert_row(event.position().toPoint())
            self._drop_insert_row = None
            self.viewport().update()
            event.acceptProposedAction()
            if dragged_rows:
                self.order_reordered.emit(dragged_rows, insert_row)
            return

        if mime.hasUrls():
            paths = _collect_image_paths([url.toLocalFile() for url in mime.urls() if url.isLocalFile()])
            self._drop_insert_row = None
            self.viewport().update()
            if paths:
                event.acceptProposedAction()
                self.files_dropped.emit(paths)
                return
        self._drop_insert_row = None
        event.ignore()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._model.rowCount() == 0 and self.empty_hint:
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            pal = self._delegate.palette
            box = self.viewport().rect().adjusted(20, 20, -20, -20)
            pen = QPen(QColor(pal.border_strong), 1.5, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            path = QPainterPath()
            path.addRoundedRect(box, 14, 14)
            painter.drawPath(path)
            painter.setPen(QColor(pal.text_muted))
            painter.drawText(box.adjusted(16, 16, -16, -16), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.empty_hint)
            painter.end()
            return
        if self._drop_insert_row is None or self._model.rowCount() == 0:
            return
        count = self._model.rowCount()
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#0EA5E9"), 3.0)
        painter.setPen(pen)

        if self._drop_insert_row < count:
            rect = self.visualRect(self._model.index(self._drop_insert_row, 0))
            x = rect.left() - 2
            y1, y2 = rect.top() + 6, rect.bottom() - 6
        else:
            rect = self.visualRect(self._model.index(count - 1, 0))
            x = rect.right() + 2
            y1, y2 = rect.top() + 6, rect.bottom() - 6

        painter.drawLine(x, y1, x, y2)
        painter.setBrush(QColor("#0EA5E9"))
        painter.drawEllipse(QPoint(x, y1), 4, 4)
        painter.drawEllipse(QPoint(x, y2), 4, 4)
        painter.end()


def _collect_image_paths(raw_paths: list[str]) -> list[str]:
    out: list[str] = []
    for raw in raw_paths:
        if not raw:
            continue
        p = Path(raw)
        if p.is_file() and p.suffix.lower() in SUPPORTED_IMAGE_EXTS:
            out.append(str(p))
        elif p.is_dir():
            for child in sorted(p.iterdir(), key=lambda x: x.name.lower()):
                if child.is_file() and child.suffix.lower() in SUPPORTED_IMAGE_EXTS:
                    out.append(str(child))
    return out
