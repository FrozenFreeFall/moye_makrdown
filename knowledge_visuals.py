"""Offline bitmap annotation tools."""
from __future__ import annotations

from math import atan2, cos, sin
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor, QFont, QImage, QImageWriter, QPainter, QPen, QPixmap, QPolygonF,
)
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox, QVBoxLayout,
)

from render import local_image
from storage import atomic_write


def _button(layout, label, fn):
    btn = QPushButton(label)
    btn.setAutoDefault(False)
    btn.clicked.connect(lambda: fn())
    layout.addWidget(btn)
    return btn


def _arrow(painter, a, b, radius):
    angle = atan2(b.y() - a.y(), b.x() - a.x())
    points = [b] + [b - QPointF(cos(angle+x)*radius, sin(angle+x)*radius) for x in (-.52, .52)]
    painter.drawPolygon(QPolygonF(points))


class Canvas(QLabel):
    def __init__(self, source, dialog):
        super().__init__()
        self.source = source
        self.dialog = dialog
        self.marks = []
        self.drawing = False
        self.setMinimumSize(400, 260)
        self.setAlignment(Qt.AlignCenter)
        self.setCursor(Qt.CrossCursor)

    def position(self, event):
        offset = event.position() - QPointF(self.width()/2, self.height()/2)
        x = offset.x() / self.pixmap().width() + .5
        y = offset.y() / self.pixmap().height() + .5
        return QPointF(min(1., max(0., x)), min(1., max(0., y)))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            pt = self.position(event)
            self.marks.append((self.dialog.tool.currentText(), self.dialog.color.currentData(),
                               self.dialog.caption.text(), [pt, pt]))
            self.drawing = True
            self.redraw()

    def mouseMoveEvent(self, event):
        if self.drawing:
            kind, _, _, pts = self.marks[-1]
            if kind == "画笔":
                pts.append(self.position(event))
            else:
                pts[-1] = self.position(event)
            self.redraw()

    def mouseReleaseEvent(self, event):
        self.drawing = False

    def undo(self):
        if self.marks:
            self.marks.pop()
            self.redraw()

    def bitmap(self, size):
        out = self.source.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        out = out.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        unit = max(out.width(), out.height()) / 800
        with QPainter(out) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            font = QFont("Microsoft YaHei")
            font.setPixelSize(max(10, round(unit*22)))
            font.setBold(True)
            painter.setFont(font)
            for kind, color, label, pts in self.marks:
                painter.setPen(QPen(QColor(color), max(1., 3*unit), Qt.SolidLine, Qt.RoundCap))
                painter.setBrush(Qt.NoBrush)
                p = [QPointF(t.x()*out.width(), t.y()*out.height()) for t in pts]
                if kind == "马赛克":
                    rect = QRectF(p[0], p[-1]).normalized().toAlignedRect().intersected(out.rect())
                    if not rect.isEmpty():
                        step = max(6, round(14 * unit))
                        tiny = out.copy(rect).scaled(max(1, rect.width()//step), max(1, rect.height()//step),
                                                     Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
                        painter.drawImage(rect, tiny)
                elif kind == "画框":
                    painter.drawRect(QRectF(p[0], p[-1]).normalized())
                elif kind == "箭头":
                    painter.drawLine(p[0], p[-1])
                    painter.setBrush(QColor(color))
                    _arrow(painter, p[0], p[-1], 14 * unit)
                elif kind == "文字":
                    painter.drawText(p[-1], label)
                else:
                    painter.drawPolyline(QPolygonF(p))
        return out

    def redraw(self):
        self.setPixmap(QPixmap.fromImage(self.bitmap(self.size())))

    def resizeEvent(self, event):
        self.redraw()


class Picture(QDialog):
    def __init__(self, win, path):
        super().__init__(win)
        self.finished.connect(self.deleteLater)
        self.path = path
        image = local_image(path.name, path.parent, QSize(32768, 32768))
        if image is None:
            raise ValueError("无法编辑此图片。请选择不超过 32 MB、4000 万像素的本地位图。")
        self.setWindowTitle("图片处理 · " + path.name)
        self.resize(900, 620)
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        bar.addWidget(QLabel(f"原图 {image.width()} × {image.height()}    输出宽度"))
        self.width_px = QSpinBox()
        self.width_px.setRange(1, image.width())
        self.width_px.setValue(image.width())
        self.width_px.setSuffix(" px")
        bar.addWidget(self.width_px)
        self.height_px = QLabel()
        def update_height(value):
            self.height_px.setText(f"× {max(1, round(value*image.height()/image.width()))} px")
        self.width_px.valueChanged.connect(update_height)
        update_height(image.width())
        bar.addWidget(self.height_px)
        bar.addStretch()
        self.format = QComboBox()
        supported = {bytes(item).decode().lower() for item in QImageWriter.supportedImageFormats()}
        self.format.addItems([x for x in ("PNG", "JPEG", "WEBP") if x.lower() in supported])
        self.format.setCurrentText(path.suffix[1:].upper().replace("JPG", "JPEG"))
        bar.addWidget(self.format)
        bar.addWidget(QLabel("质量"))
        self.quality = QSpinBox()
        self.quality.setRange(1, 100)
        self.quality.setValue(82)
        self.quality.setToolTip("JPEG / WebP 输出质量。PNG 使用无损压缩。")
        self.format.currentTextChanged.connect(lambda s: self.quality.setEnabled(s != "PNG"))
        self.quality.setEnabled(self.format.currentText() != "PNG")
        bar.addWidget(self.quality)
        self.canvas = Canvas(image, self)
        layout.addWidget(self.canvas, 1)
        tools = QHBoxLayout()
        layout.addLayout(tools)
        tools.addWidget(QLabel("拖动进行标注"))
        self.tool = QComboBox()
        self.tool.addItems(["画框", "箭头", "画笔", "文字", "马赛克"])
        tools.addWidget(self.tool)
        self.color = QComboBox()
        for label, hex_code in [("红色", "#e53737"), ("蓝色", "#117ddd"), ("绿色", "#009974"),
                                ("黑色", "#191919"), ("白色", "#ffffff")]:
            self.color.addItem(label, hex_code)
        tools.addWidget(self.color)
        self.caption = QLineEdit()
        self.caption.setPlaceholderText("选择文字工具后，输入标注并在图上定位")
        tools.addWidget(self.caption)
        _button(tools, "撤销标注", self.canvas.undo)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        self.insert = QCheckBox("另存后插入当前文稿")
        self.insert.setEnabled(bool(win.doc.path))
        buttons.addWidget(self.insert)
        buttons.addStretch()
        _button(buttons, "取消", self.reject)
        _button(buttons, "另存副本…", self.save)
        self.output = None

    def encoded(self):
        width = self.width_px.value()
        fmt = self.format.currentText()
        image = self.canvas.bitmap(QSize(width, self.canvas.source.height()))
        if fmt == "JPEG" and image.hasAlphaChannel():
            flat = QImage(image.size(), QImage.Format_RGB32)
            flat.fill(Qt.white)
            with QPainter(flat) as p:
                p.drawImage(0, 0, image)
            image = flat
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        writer = QImageWriter(buf, fmt.encode("ascii"))
        if fmt == "PNG":
            writer.setCompression(9)
        else:
            writer.setQuality(self.quality.value())
        if not writer.write(image):
            raise ValueError(writer.errorString())
        return bytes(buf.data())

    def save(self):
        suffix = self.format.currentText().lower().replace("jpeg", "jpg")
        default = self.path.with_name(f"{self.path.stem} - 副本.{suffix}")
        name = QFileDialog.getSaveFileName(self, "另存处理后的图片", str(default), f"图片 (*.{suffix})")[0]
        if not name:
            return
        try:
            dest = Path(name).resolve()
            if dest == self.path or dest.suffix.lower() != "." + suffix:
                raise ValueError("请使用新文件名并保留输出格式对应的扩展名。")
            atomic_write(dest, self.encoded())
            self.output = dest
            self.accept()
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "保存图片失败", str(error))
