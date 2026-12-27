"""Draw an editable document's outline without inserting generated text."""
from functools import lru_cache
from math import ceil

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF


@lru_cache(maxsize=128)
def _spacer_pixels(height):
    font = QFont("Microsoft YaHei")
    font.setStretch(1)
    font.setPixelSize(100)
    return ceil(height * 100 / QFontMetricsF(font).height()) + 1


class TocPreview:
    # Bound the height of the transparent glyph Qt lays out for a single marker.
    PAGE_SIZE = 48

    def __init__(self, headings, page=0):
        self.headings = headings
        self.level = min((level for _, level, _ in headings), default=1)
        self.pages = max(1, ceil(len(headings) / self.PAGE_SIZE))
        self.page = min(page, self.pages - 1)

    def entries(self):
        start = self.page * self.PAGE_SIZE
        return self.headings[start:start + self.PAGE_SIZE]

    def spacer_pixels(self, size):
        return _spacer_pixels((1 + max(1, len(self.entries()))) * round(size * 1.8) + 12)

    def paint(self, painter, rect, editor):
        """Return only the clickable rows actually visible in the viewport."""
        hl = editor.highlighter
        size = hl.size
        step = round(size * 1.8)
        viewport = QRectF(editor.viewport().rect())
        width = viewport.width()
        row = QRectF(0, rect.top() + 4, width, step)
        links = []
        painter.save()
        painter.setClipRect(rect.intersected(viewport))
        font = QFont(editor.body_family)
        font.setPixelSize(size)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(hl.heading))
        align = Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine
        painter.drawText(row, align, "目录")
        font.setBold(False)
        painter.setFont(font)
        if self.pages > 1:
            pager = QRectF(width - 8 * size, row.top(), 8 * size, step)
            painter.setPen(QColor(hl.muted))
            painter.drawText(pager, Qt.AlignCenter, f"{self.page + 1} / {self.pages}")
            for delta, label, left in ((-1, "‹", pager.left()), (1, "›", width - 2 * size)):
                if 0 <= self.page + delta < self.pages:
                    button = QRectF(left, row.top(), size * 2, step)
                    painter.setPen(QColor(hl.accent))
                    painter.drawText(button, Qt.AlignCenter, label)
                    links.append((button, ("page", delta)))
        row.translate(0, step)
        entries = self.entries()
        painter.fillRect(QRectF(1, row.top(), 2, max(1, len(entries)) * step), QColor(hl.tint))
        if not entries:
            painter.setPen(QColor(hl.muted))
            painter.drawText(row.adjusted(size, 0, 0, 0), align, "添加标题后，这里会自动生成目录。")
        painter.setPen(QColor(hl.accent))
        metrics = painter.fontMetrics()
        for target, level, title in entries:
            if row.intersects(viewport):
                indent = min(width / 2, (level - self.level + 1) * size)
                box = row.adjusted(indent, 0, 0, 0)
                label = metrics.elidedText(title, Qt.ElideRight, int(box.width()))
                painter.drawText(box, align, label)
                box.setWidth(min(box.width(), metrics.horizontalAdvance(label) + size))
                links.append((box, ("jump", target)))
            row.translate(0, step)
        painter.restore()
        return links
