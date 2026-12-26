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

import json
import re

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QToolTip, QVBoxLayout, QWidget

from config import _save_json
from dashboard.constants import ACCENT
from dashboard.resources import CONFIG_FILE
from dashboard.page_layout import build_standard_popup_footer
from dashboard.popup import AnimatedActionMenu, DashboardPopupLayer
from dashboard.widgets.inputs import DashboardColorButton, SettingsLineEdit
from dashboard.widgets.layouts import FlowLayout
from dashboard.widgets.text import MarkdownLabel


class _Spectrum(QWidget):
    changed = Signal(int, int, int)

    def __init__(self, scale, *, hue_bar=False):
        super().__init__()
        self.scale = scale
        self.hue_bar = hue_bar
        self.h = self.s = self.v = 0
        self.setFixedSize(round((26 if hue_bar else 202) * scale), round(202 * scale))
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("色相" if hue_bar else "饱和度和明度")

    def paintEvent(self, event):
        p = QPainter(self)
        w, h = self.width(), self.height()
        gradient = QLinearGradient(0, 0, 0, h) if self.hue_bar else QLinearGradient(0, 0, w, 0)
        if self.hue_bar:
            for i in range(7):
                gradient.setColorAt(i / 6, QColor.fromHsv(i * 60 % 360, 255, 255))
            p.fillRect(self.rect(), gradient)
            y = self.h / 359 * (h - 1)
            marker = QRectF(0, y - 3 * self.scale, w, 6 * self.scale)
        else:
            gradient.setColorAt(0, Qt.GlobalColor.white)
            gradient.setColorAt(1, QColor.fromHsv(self.h, 255, 255))
            p.fillRect(self.rect(), gradient)
            shade = QLinearGradient(0, 0, 0, h)
            shade.setColorAt(0, Qt.GlobalColor.transparent)
            shade.setColorAt(1, Qt.GlobalColor.black)
            p.fillRect(self.rect(), shade)
            center = QPointF(self.s / 255 * (w - 1), (1 - self.v / 255) * (h - 1))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for color, width in (("#222222", 4), ("#ffffff", 2)):
            p.setPen(QPen(QColor(color), width * self.scale))
            if self.hue_bar:
                p.drawRect(marker)
            else:
                p.drawEllipse(center, 8 * self.scale, 8 * self.scale)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.mouseMoveEvent(event)

    def mouseMoveEvent(self, event):
        if not event.buttons() & Qt.MouseButton.LeftButton:
            return
        x = min(1, max(0, event.position().x() / max(1, self.width() - 1)))
        y = min(1, max(0, event.position().y() / max(1, self.height() - 1)))
        if self.hue_bar:
            self.changed.emit(round(y * 359), self.s, self.v)
        else:
            self.changed.emit(self.h, round(x * 255), round((1 - y) * 255))

    def keyPressEvent(self, event):
        key = Qt.Key
        step = 10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
        dx = {key.Key_Left: -step, key.Key_Right: step}.get(event.key(), 0)
        dy = {key.Key_Down: -step, key.Key_Up: step}.get(event.key(), 0)
        if not dx and not dy:
            return super().keyPressEvent(event)
        if self.hue_bar:
            self.changed.emit((self.h + dx - dy) % 360, self.s, self.v)
        else:
            self.changed.emit(self.h, max(0, min(255, self.s + dx)),
                              max(0, min(255, self.v + dy)))


class ColorPicker(QWidget):
    _palette_file = CONFIG_FILE.parent / "hwm" / "saved_color"
    _presets = (
        "#FFB900", "#F7630C", "#E81123", "#E3008C", "#8764B8",
        "#0078D4", "#00B7C3", "#008272", "#10893E", "#515C6B",
    )

    def __init__(self, dashboard, initial_color, on_selected):
        super().__init__()
        scale = dashboard._scale
        self._scale = scale
        initial = QColor(initial_color)
        self.sampling = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(round(12 * scale))
        self.plane = _Spectrum(scale)
        self.hue = _Spectrum(scale, hue_bar=True)
        for spectrum in (self.plane, self.hue):
            spectrum.changed.connect(self._set_hsv)

        preview = QHBoxLayout()
        preview.addWidget(self.plane)
        preview.addWidget(self.hue)
        grid = QGridLayout()
        grid.setVerticalSpacing(round(4 * scale))
        grid.setRowStretch(4, 1)
        top = Qt.AlignmentFlag.AlignTop
        original = DashboardColorButton("", initial)
        original.setAccessibleName("原色")
        original.setToolTip("还原为 " + initial.name().upper())
        original.clicked.connect(lambda: self._set_color(initial))
        self.preview = DashboardColorButton("")
        self.preview.setAccessibleName("新颜色")
        self.preview.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.preview.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        sample = DashboardColorButton("屏幕取色")
        sample.setToolTip("单击屏幕取色，按 Esc 或右键取消")
        sample.clicked.connect(self._start_sampling)
        for row, label, button in ((0, "原色", original), (2, "新颜色", self.preview)):
            button.apply_scale(scale)
            side = round(54 * scale)
            button.setFixedSize(side, side)
            grid.addWidget(MarkdownLabel(label), row, 0, top)
            grid.addWidget(button, row + 1, 0)
        sample.apply_scale(scale)

        self.palette_flow = FlowLayout(spacing=round(4 * scale), alignment=Qt.AlignmentFlag.AlignLeft)
        self.swatches = []
        self.save = DashboardColorButton("+")
        self.save.apply_scale(scale)
        side = max(self.save.minimumHeight(), round(36 * scale))
        self.save.setFixedSize(side, side)
        self.save.setToolTip("添加到自定义颜色")
        self.save.setAccessibleName("添加到自定义颜色")
        self.save.clicked.connect(self._save_color)
        self.palette_flow.addWidget(self.save)
        self._custom_colors = self._load_colors()

        original_values = (initial.name().upper(), initial.red(), initial.green(), initial.blue())
        self.fields = []
        for index, label in enumerate(("十六进制", "红", "绿", "蓝")):
            column = index + 1
            grid.addWidget(MarkdownLabel(label), 0, column, top)
            grid.addWidget(MarkdownLabel(str(original_values[index])), 1, column, top)
            grid.addWidget(MarkdownLabel(label), 2, column, top)
            field = SettingsLineEdit()
            field.apply_scale(scale)
            field.setAccessibleName(label)
            field.textEdited.connect(lambda _, i=index: self._edit(i))
            if index == 0:
                hex_controls = QVBoxLayout()
                hex_controls.setSpacing(round(4 * scale))
                hex_controls.addWidget(field)
                hex_controls.addWidget(sample)
                grid.addLayout(hex_controls, 3, column, top)
            else:
                grid.addWidget(field, 3, column, top)
            grid.setColumnStretch(column, 2 if index == 0 else 1)
            self.fields.append(field)
        preview.addLayout(grid, 1)
        layout.addLayout(preview)
        layout.addWidget(MarkdownLabel("保存的颜色"))
        layout.addLayout(self.palette_flow)
        self._refresh_palette()

        def commit():
            on_selected(QColor(self.color))
            dashboard.close_popup_page()

        accept = {"label": "确定", "color": ACCENT, "callback": commit}
        self.popup_footer = build_standard_popup_footer(self, [{
            "type": "actions", "buttons": [
                {"label": "取消", "callback": dashboard.close_popup_page}, accept,
            ],
        }], dashboard)
        self.accept = accept["button"]
        self._set_color(initial)

    def _load_colors(self):
        try:
            values = json.loads(self._palette_file.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return list(self._presets)
        except (OSError, ValueError):
            return []
        if isinstance(values, list):
            # 旧版只保存自定义颜色，默认色始终追加在末尾
            existing = {value.upper() for value in values if isinstance(value, str)}
            values.extend(value for value in self._presets if value not in existing)
        elif isinstance(values, dict):
            values = values.get("colors")
        if not isinstance(values, list):
            return []
        return [
            value.upper() for value in values
            if isinstance(value, str) and re.fullmatch("#[0-9a-fA-F]{6}", value)
        ]

    def _save_color(self):
        name = self.color.name().upper()
        colors = [name, *self._custom_colors]
        self._store_colors(colors)

    def _swatch_menu(self, swatch, point):
        index = self.swatches.index(swatch)
        if index >= len(self._custom_colors):
            return
        menu = AnimatedActionMenu.for_dashboard(swatch, self._scale)
        remove = menu.addAction("移除")
        replace = menu.addAction("用当前选色覆盖")
        replace.setEnabled(self.save.isEnabled())
        selected = menu.exec_at(swatch.mapToGlobal(point))
        menu.deleteLater()
        colors = self._custom_colors.copy()
        if selected == remove:
            colors.pop(index)
        elif selected == replace:
            colors[index] = self.color.name().upper()
        else:
            return
        self._store_colors(colors)

    def _store_colors(self, colors):
        try:
            _save_json(self._palette_file, {"colors": colors})
        except OSError:
            QToolTip.showText(QCursor.pos(), "无法保存颜色，请重试", self.save)
            return
        self._custom_colors = colors
        self._refresh_palette()

    def _refresh_palette(self):
        colors = self._custom_colors
        while len(self.swatches) > len(colors):
            swatch = self.swatches.pop()
            self.palette_flow.removeWidget(swatch)
            swatch.hide()
            swatch.deleteLater()
        while len(self.swatches) < len(colors):
            swatch = DashboardColorButton("")
            swatch.apply_scale(self._scale)
            swatch.setFixedSize(self.save.size())
            swatch.clicked.connect(
                lambda checked=False, item=swatch: self._set_color(QColor(item.color()))
            )
            swatch.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            swatch.customContextMenuRequested.connect(
                lambda point, item=swatch: self._swatch_menu(item, point)
            )
            self.palette_flow.addWidget(swatch)
            self.swatches.append(swatch)
            swatch.show()
        for swatch, name in zip(self.swatches, colors):
            swatch.setColor(name)
            swatch.setToolTip(name)
            swatch.setAccessibleName(name)

    def _edit(self, index):
        values = [field.text().strip() for field in self.fields]
        if index == 0:
            if re.fullmatch("#?[0-9a-fA-F]{6}", values[0]):
                self._set_color(QColor("#" + values[0].lstrip("#")), index)
                return
            error = "请输入六位十六进制颜色代码，例如 #0078D4"
        else:
            if all(re.fullmatch("[0-9]{1,3}", v) and int(v) <= 255 for v in values[1:]):
                self._set_color(QColor(*map(int, values[1:])), index)
                return
            error = "红、绿、蓝的取值范围为 0 至 255"
        self.accept.setEnabled(False)
        self.save.setEnabled(False)
        self.fields[index].setToolTip(error)

    def _set_hsv(self, h, s, v):
        self._set_color(QColor.fromHsv(h, s, v))

    def _set_color(self, color, editing=None):
        # Keep exact RGB input and preserve the chosen hue through grayscale.
        self.color = color.toRgb()
        h, s, v, _ = color.getHsv()
        for spectrum in (self.plane, self.hue):
            if h >= 0:
                spectrum.h = h
            spectrum.s, spectrum.v = s, v
            spectrum.update()
        self.preview.setColor(self.color)
        values = (color.name().upper(), color.red(), color.green(), color.blue())
        for i, field in enumerate(self.fields):
            field.setToolTip("")
            if i != editing:
                field.setText(str(values[i]))
        self.accept.setEnabled(True)
        self.save.setEnabled(True)

    def _start_sampling(self):
        self.sampling = True
        self.grabMouse(QCursor(Qt.CursorShape.CrossCursor))
        self.grabKeyboard()
        # 保留鼠标捕获，同时让屏幕取色读到遮罩下的原始像素
        window = self.window()
        if isinstance(window, DashboardPopupLayer):
            window.setWindowOpacity(0)

    def _stop_sampling(self):
        self.sampling = False
        self.releaseMouse()
        self.releaseKeyboard()
        window = self.window()
        if isinstance(window, DashboardPopupLayer):
            window.setWindowOpacity(1)
        self._set_color(self.color)

    def hideEvent(self, event):
        if self.sampling:
            self._stop_sampling()
        super().hideEvent(event)

    def keyPressEvent(self, event):
        if self.sampling and event.key() == Qt.Key.Key_Escape:
            self._stop_sampling()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if not self.sampling:
            return super().mousePressEvent(event)
        if event.button() != Qt.MouseButton.LeftButton:
            self._stop_sampling()
            return
        pos = event.globalPosition().toPoint()
        screen = QGuiApplication.screenAt(pos)
        pixel = None
        if screen:
            local = pos - screen.geometry().topLeft()
            pixel = screen.grabWindow(0, local.x(), local.y(), 1, 1)
        self._stop_sampling()
        if pixel is not None and not pixel.isNull():
            self._set_color(pixel.toImage().pixelColor(0, 0))
            return
        QToolTip.showText(QCursor.pos(), "无法读取屏幕颜色，请重试", self)
