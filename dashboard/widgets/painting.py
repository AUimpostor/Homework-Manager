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

import math
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor, QFont, QIcon, QIconEngine, QImage, QImageReader, QPainter, QPainterPath,
    QPalette, QPixmap, QRadialGradient,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QLabel
from dashboard.resources import file_stamp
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


def _icon_source(spec):
    """归一化图标来源为 (kind, value)，支持字形字符、SVG 与 ICO"""
    if spec is None:
        return None
    if isinstance(spec, tuple) and len(spec) == 2 and spec[0] in ("glyph", "svg", "ico"):
        return spec
    if isinstance(spec, dict):
        for key in ("svg", "ico", "glyph"):
            value = spec.get(key)
            if not value:
                continue
            if key == "glyph":
                return _icon_source(value)
            if key == "ico" and isinstance(value, bytes):
                return "ico", value
            return key, str(value)
        return None
    if isinstance(spec, Path):
        spec = str(spec)
    if not isinstance(spec, str) or not spec:
        return None
    if spec.lstrip().startswith("<") and "<svg" in spec.lower():
        return "svg", spec
    suffix = Path(spec).suffix.lower()
    if suffix in (".svg", ".ico") and spec.find(":") > 1:
        from dashboard.components.packages import builtin_icon
        return _icon_source(builtin_icon(spec))
    if suffix == ".svg":
        return "svg", spec
    if suffix == ".ico":
        return "ico", spec
    return "glyph", spec


@lru_cache(maxsize=256)
def _svg_pixmap(source, stamp, pixels, color):
    if source.lstrip().startswith("<"):
        data = source.encode("utf-8")
    else:
        try:
            data = Path(source).read_bytes()
        except OSError:
            return None
    renderer = QSvgRenderer(QByteArray(data))
    if not renderer.isValid():
        return None
    image = QImage(pixels, pixels, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        view = renderer.viewBoxF()
        if view.width() > 0 and view.height() > 0:
            scale = min(pixels / view.width(), pixels / view.height())
            width, height = view.width() * scale, view.height() * scale
            target = QRectF((pixels - width) / 2, (pixels - height) / 2, width, height)
        else:
            target = QRectF(0, 0, pixels, pixels)
        renderer.render(painter, target)
        if color is not None:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
            painter.fillRect(image.rect(), QColor(color))
    return QPixmap.fromImage(image)


def _paint_svg(painter, rect, source, color):
    rect = QRectF(rect)
    side = min(rect.width(), rect.height())
    if side <= 0:
        return
    device = painter.device()
    ratio = device.devicePixelRatioF() if device is not None else 1.0
    if ratio <= 0:
        ratio = 1.0
    pixels = max(1, round(side * ratio))
    stamp = None if source.lstrip().startswith("<") else file_stamp(source)
    color_name = None if color is None else QColor(color).name(QColor.NameFormat.HexArgb)
    pixmap = _svg_pixmap(source, stamp, pixels, color_name)
    if pixmap is None:
        return
    painter.drawPixmap(rect, pixmap, QRectF(pixmap.rect()))


@lru_cache(maxsize=64)
def _ico_icon(source, stamp):
    if isinstance(source, bytes):
        buffer = QBuffer()
        buffer.setData(source)
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        reader = QImageReader(buffer, b"ico")
        icon = QIcon()
        for index in range(max(1, reader.imageCount())):
            if index and not reader.jumpToImage(index):
                continue
            image = reader.read()
            if not image.isNull():
                icon.addPixmap(QPixmap.fromImage(image))
        return icon
    return QIcon(source)


def _paint_ico(painter, rect, source):
    stamp = None if isinstance(source, bytes) else file_stamp(source)
    icon = _ico_icon(source, stamp)
    if icon.isNull():
        return
    pixels = max(1, round(rect.width() * painter.device().devicePixelRatioF()))
    pixmap = icon.pixmap(QSize(pixels, pixels))
    if pixmap.isNull():
        return
    scale = rect.width() / max(pixmap.width(), pixmap.height())
    target = QRectF(0, 0, pixmap.width() * scale, pixmap.height() * scale)
    target.moveCenter(rect.center())
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.drawPixmap(target, pixmap, QRectF(pixmap.rect()))
    painter.restore()


def paint_icon(painter, rect, spec, color, glyph_pixels=None):
    """按图标来源绘制字形、SVG 或 ICO，SVG 使用 color 统一着色"""
    resolved = _icon_source(spec)
    if resolved is None:
        return
    kind, value = resolved
    if kind == "glyph":
        _paint_glyph(painter, rect, value, color, 16 if glyph_pixels is None else glyph_pixels)
        return
    side = min(rect.width(), rect.height())
    if glyph_pixels is not None:
        side = min(side, glyph_pixels)
    if side <= 0:
        return
    target = QRectF(0, 0, side, side)
    target.moveCenter(QRectF(rect).center())
    if kind == "svg":
        _paint_svg(painter, target, value, color)
    else:
        _paint_ico(painter, target, value)


class IconLabel(QLabel):
    def __init__(self, spec, parent=None):
        super().__init__(parent)
        self.icon_pixels = 16
        self._icon_spec = None
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_icon(spec)

    def set_icon(self, spec):
        self._icon_spec = _icon_source(spec)
        glyph = self._icon_spec[1] if self._icon_spec and self._icon_spec[0] == "glyph" else ""
        self.setText(glyph)
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            paint_icon(painter, self.rect(), self._icon_spec,
                       self.palette().windowText().color(), self.icon_pixels)


class _IconEngine(QIconEngine):
    def __init__(self, spec, color, size):
        super().__init__()
        self.spec = spec
        self.color = color
        self.size = size

    def clone(self):
        return _IconEngine(self.spec, self.color, self.size)

    def availableSizes(self, mode, state):
        return [QSize(self.size, self.size)]

    def paint(self, painter, rect, mode, state):
        painter.save()
        if mode == QIcon.Mode.Disabled:
            painter.setOpacity(painter.opacity() * 0.4)
        paint_icon(painter, rect, self.spec, self.color, min(rect.width(), rect.height()) * 0.85)
        painter.restore()

    def pixmap(self, size, mode, state):
        pixmap = QPixmap(size)
        pixmap.fill(Qt.GlobalColor.transparent)
        with QPainter(pixmap) as painter:
            self.paint(painter, pixmap.rect(), mode, state)
        return pixmap

    def scaledPixmap(self, size, mode, state, scale):
        pixmap = self.pixmap(size * scale, mode, state)
        pixmap.setDevicePixelRatio(scale)
        return pixmap


def make_icon(spec, color, size):
    color = color if str(color).lower() == ACCENT.lower() else theme_color(color)
    return QIcon(_IconEngine(_icon_source(spec), QColor(color), max(1, round(size))))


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


def pixel_fill_rect(widget):
    """返回覆盖完整物理像素的填充矩形，避免小数缩放下边缘被裁剪"""
    ratio = widget.devicePixelRatioF()
    if ratio <= 0:
        return QRectF(widget.rect())
    width = max(float(widget.width()), math.ceil(widget.width() * ratio - 1e-6) / ratio)
    height = max(float(widget.height()), math.ceil(widget.height() * ratio - 1e-6) / ratio)
    return QRectF(0.0, 0.0, width, height)


def paint_radial_reveal(painter, rect, origin, color, progress, feather=None):
    """以 origin 为圆心向外铺开带羽化边缘的颜色，progress 为 0 到 1"""
    progress = min(1.0, max(0.0, progress))
    width = float(rect.width())
    height = float(rect.height())
    if progress <= 0.0 or width <= 0.0 or height <= 0.0:
        return
    center = QPointF(origin.x() - rect.left(), origin.y() - rect.top())
    reach = max(
        math.hypot(x - center.x(), y - center.y())
        for x in (0.0, width) for y in (0.0, height)
    ) * progress
    if feather is None:
        feather = max(2.0, height * 0.3)
    outer = reach + feather
    fill = QColor(color)
    fade = QColor(fill)
    fade.setAlpha(0)
    gradient = QRadialGradient(center, outer)
    gradient.setColorAt(0.0, fill)
    gradient.setColorAt(reach / outer, fill)
    gradient.setColorAt(1.0, fade)
    painter.fillRect(rect, gradient)


def _interpolate_color(start, end, progress):
    """线性插值两个 QColor"""
    return QColor(
        int(start.red() + (end.red() - start.red()) * progress),
        int(start.green() + (end.green() - start.green()) * progress),
        int(start.blue() + (end.blue() - start.blue()) * progress),
    )
