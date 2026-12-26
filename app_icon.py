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

"""Generate the multi-size Windows ICO from icon.svg when needed"""

import os
import sys
from io import BytesIO
from pathlib import Path

from config import data_directory

ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)


def _render_svg(svg_path, size):
    from PIL import Image
    from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QRectF, Qt
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    renderer = QSvgRenderer(QByteArray(Path(svg_path).read_bytes()))
    if not renderer.isValid():
        raise ValueError("无效的图标 SVG")
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        view = renderer.viewBoxF()
        if view.width() > 0 and view.height() > 0:
            scale = min(size / view.width(), size / view.height())
            width, height = view.width() * scale, view.height() * scale
            target = QRectF((size - width) / 2, (size - height) / 2, width, height)
        else:
            target = QRectF(0, 0, size, size)
        renderer.render(painter, target)
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return Image.open(BytesIO(bytes(buffer.data()))).convert("RGBA")


def generate_ico(svg_path, ico_path, sizes=ICON_SIZES):
    """把 SVG 栅格化为多尺寸 ICO 文件"""
    svg_path = Path(svg_path)
    ico_path = Path(ico_path)
    images = [_render_svg(svg_path, size) for size in sorted(sizes)]
    ico_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = ico_path.with_name(ico_path.name + ".tmp")
    try:
        images[-1].save(temporary, format="ICO", append_images=images[:-1])
        os.replace(temporary, ico_path)
    finally:
        temporary.unlink(missing_ok=True)


def application_icon_path(directory):
    """返回可用的应用图标 ICO，icon.svg 更新时自动重新生成"""
    directory = Path(directory)
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", directory)) / "icon.ico"
    ico = directory / "icon.ico"
    svg = directory / "icon.svg"
    if not svg.is_file():
        return ico
    try:
        if ico.is_file() and ico.stat().st_mtime_ns >= svg.stat().st_mtime_ns:
            return ico
    except OSError:
        pass
    for target in (ico, data_directory(directory) / "icon.ico"):
        try:
            generate_ico(svg, target)
            return target
        except Exception:
            continue
    return ico
