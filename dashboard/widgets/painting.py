# SPDX-FileCopyrightText: 2026 AUimpostor <auimpostor@outlook.com>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Copyright (C) 2026 AUimpostor <auimpostor@outlook.com>
# Homework Manager is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Homework Manager is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Homework Manager. If not, see <https://www.gnu.org/licenses/>.

from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QIconEngine, QPainter, QPainterPath, QPalette, QPixmap
from PySide6.QtWidgets import QApplication, QLabel, QStyleOption
from dashboard.theme import ACCENT, DARK_MODE, theme_color


def _standard_button_color():
    if DARK_MODE:
        return "#383838"
    application = QApplication.instance()
    if application is None:
        return theme_color("#F0F0F0")
    return theme_color(application.palette().color(QPalette.ColorRole.Button).name())


@lru_cache(maxsize=256)
def _glyph_path(glyph):
    # 在统一字号下提取轮廓，避免小字号的字体微调改变图标比例
    font = QFont("Segoe MDL2 Assets")
    font.setPixelSize(256)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    path = QPainterPath()
    path.addText(QPointF(), font, glyph)
    return path


def _paint_glyph(painter, rect, glyph, color, pixels):
    path = _glyph_path(glyph)
    bounds = path.boundingRect()
    if bounds.isEmpty():
        return
    scale = min(pixels / 256, rect.width() / bounds.width(), rect.height() / bounds.height())
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.translate(QRectF(rect).center())
    painter.scale(scale, scale)
    painter.translate(-bounds.center())
    painter.fillPath(path, color)
    painter.restore()


class GlyphLabel(QLabel):
    def __init__(self, glyph, parent=None):
        super().__init__(glyph, parent)
        self.glyph_pixels = 16
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

    def paintEvent(self, event):
        with QPainter(self) as painter:
            _paint_glyph(painter, self.rect(), self.text(), self.palette().windowText(),
                         self.glyph_pixels)


class _GlyphIconEngine(QIconEngine):
    def __init__(self, glyph, color, size):
        super().__init__()
        self.glyph = glyph
        self.color = color
        self.size = size

    def clone(self):
        return _GlyphIconEngine(self.glyph, self.color, self.size)

    def availableSizes(self, mode, state):
        return [QSize(self.size, self.size)]

    def paint(self, painter, rect, mode, state):
        _paint_glyph(painter, rect, self.glyph, self.color, min(rect.width(), rect.height()) * 0.85)

    def pixmap(self, size, mode, state):
        pixmap = QPixmap(size)
        pixmap.fill(Qt.GlobalColor.transparent)
        with QPainter(pixmap) as painter:
            self.paint(painter, pixmap.rect(), mode, state)
        if mode == QIcon.Mode.Disabled:
            return QApplication.style().generatedIconPixmap(mode, pixmap, QStyleOption())
        return pixmap

    def scaledPixmap(self, size, mode, state, scale):
        pixmap = self.pixmap(size * scale, mode, state)
        pixmap.setDevicePixelRatio(scale)
        return pixmap


def _font_glyph_icon(glyph, color, size):
    color = color if str(color).lower() == ACCENT.lower() else theme_color(color)
    return QIcon(_GlyphIconEngine(glyph, QColor(color), max(1, round(size))))


def _paint_pixel_border(
    widget,
    painter,
    color,
    border_width,
    *,
    left_border=True,
    right_border=True,
    force_single_pixel=False,
):
    dpr = widget.devicePixelRatioF()
    if dpr <= 0:
        return None
    # Keep the outer edge on the widget's actual logical boundary. Rounding
    # width * DPR and converting it back can place the far edge fractionally
    # outside the widget, where Qt clips away its last physical pixel.
    width = float(widget.width())
    height = float(widget.height())
    thickness_px = 1 if force_single_pixel else max(1, int(border_width * dpr + 0.5))
    thickness = thickness_px / dpr
    if width <= 0 or height <= 0 or width <= 2 * thickness or height <= 2 * thickness:
        return None

    painter.fillRect(QRectF(0, 0, width, thickness), color)
    painter.fillRect(
        QRectF(0, height - thickness, width, thickness),
        color,
    )
    if left_border:
        painter.fillRect(
            QRectF(
                0,
                thickness,
                thickness,
                height - 2 * thickness,
            ),
            color,
        )
    if right_border:
        painter.fillRect(
            QRectF(
                width - thickness,
                thickness,
                thickness,
                height - 2 * thickness,
            ),
            color,
        )
    return thickness


def _interpolate_color(start, end, progress):
    """线性插值两个 QColor"""
    return QColor(
        int(start.red() + (end.red() - start.red()) * progress),
        int(start.green() + (end.green() - start.green()) * progress),
        int(start.blue() + (end.blue() - start.blue()) * progress),
    )
