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

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QApplication
from dashboard.theme import ACCENT, DARK_MODE, theme_color


def _standard_button_color():
    if DARK_MODE:
        return "#383838"
    application = QApplication.instance()
    if application is None:
        return theme_color("#F0F0F0")
    return theme_color(application.palette().color(QPalette.ColorRole.Button).name())


def _font_glyph_icon(glyph, color, size):
    """用 MDL2 字体单独绘制图标，避免与界面文字共用字体"""
    size = max(1, round(size))
    device_pixel_ratio = 2
    pixmap = QPixmap(size * device_pixel_ratio, size * device_pixel_ratio)
    pixmap.setDevicePixelRatio(device_pixel_ratio)
    pixmap.fill(Qt.GlobalColor.transparent)

    font = QFont("Segoe MDL2 Assets")
    font.setPixelSize(max(1, round(size * 0.85)))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    painter.setFont(font)
    painter.setPen(QColor(color if str(color).lower() == ACCENT.lower() else theme_color(color)))
    painter.drawText(
        QRectF(0, 0, size, size),
        Qt.AlignmentFlag.AlignCenter,
        glyph,
    )
    painter.end()
    return QIcon(pixmap)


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
