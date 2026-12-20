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

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QDialog, QHBoxLayout

from dashboard.constants import ACCENT
from dashboard.widgets.inputs import DashboardColorButton


class DisplayRangePicker(QDialog):
    """Edit left, right, top and bottom in whole screen percentages."""

    def __init__(self, bounds, defaults, scale, parent):
        super().__init__(parent, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setWindowTitle("选择作业浮窗显示区域")
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        self.setMouseTracking(True)
        screen = QGuiApplication.primaryScreen()
        self.setScreen(screen)
        self.setGeometry(screen.geometry())
        left, right, top, bottom = bounds
        self.defaults = defaults
        self.bounds = bounds if left < right and top < bottom else defaults
        self.drag = None
        self.radius = max(4, round(5 * scale))
        font = self.font()
        font.setPixelSize(max(14, round(15 * scale)))
        self.setFont(font)

        bar = QHBoxLayout(self)
        bar.setContentsMargins(0, 3 * self.radius, 0, 3 * self.radius)
        bar.setAlignment(Qt.AlignBottom | Qt.AlignHCenter)
        for label, action in (("重置", self.reset), ("取消", self.reject), ("确定", self.accept)):
            button = DashboardColorButton(label, ACCENT if label == "确定" else "#eeeeee", self)
            button.setAutoDefault(False)
            button.setFocusPolicy(Qt.NoFocus)
            button.apply_scale(scale)
            button.setFixedWidth(max(button.minimumWidth(), round(84 * scale)))
            button.clicked.connect(action)
            bar.addWidget(button)
        self.button_height = max(item.minimumHeight() for item in self.findChildren(DashboardColorButton))
        self._place_toolbar()

    def _place_toolbar(self):
        # Leave the nearer screen edge available for resizing
        self.toolbar_top = sum(self.bounds[2:]) > 100
        edge = Qt.AlignTop if self.toolbar_top else Qt.AlignBottom
        self.layout().setAlignment(edge | Qt.AlignHCenter)

    def reset(self):
        self.drag = None
        self.bounds = self.defaults
        self._place_toolbar()
        self.update()

    def _rect(self):
        l, r, t, b = self.bounds
        x, y = self.width() * l // 100, self.height() * t // 100
        return QRect(x, y, self.width() * r // 100 - x, self.height() * b // 100 - y)

    def _percent(self, point):
        return tuple(max(0, min(100, round(pos * 100 / size)))
                     for pos, size in ((point.x(), self.width()), (point.y(), self.height())))

    def _hit(self, pos):
        rect = self._rect()
        margin = self.radius + 2
        if not rect.adjusted(-margin, -margin, margin, margin).contains(pos):
            return "new"
        # Keep the centre draggable even for a 1% selection
        edges = ""
        for value, low, high, names in (
            (pos.x(), rect.left(), rect.right(), "lr"),
            (pos.y(), rect.top(), rect.bottom(), "tb"),
        ):
            if min(abs(value - low), abs(value - high)) <= margin:
                if low < value < high and min(value - low, high - value) > (high - low) / 3:
                    continue
                edges += names[0] if value - low < high - value else names[1]
        return edges or "move"

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            pos = event.position().toPoint()
            self.drag = self._hit(pos), self._percent(pos), self.bounds

    @staticmethod
    def _move(bounds, dx, dy):
        l, r, t, b = bounds
        dx = max(-l, min(100 - r, dx))
        dy = max(-t, min(100 - b, dy))
        return l + dx, r + dx, t + dy, b + dy

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        if self.drag is None:
            self.setCursor({
                "move": Qt.SizeAllCursor, "new": Qt.CrossCursor,
                "l": Qt.SizeHorCursor, "r": Qt.SizeHorCursor,
                "t": Qt.SizeVerCursor, "b": Qt.SizeVerCursor,
                "lt": Qt.SizeFDiagCursor, "rb": Qt.SizeFDiagCursor,
                "rt": Qt.SizeBDiagCursor, "lb": Qt.SizeBDiagCursor,
            }[self._hit(pos)])
            return
        mode, (x0, y0), original = self.drag
        x, y = self._percent(pos)
        if mode == "new":
            if x != x0 and y != y0:
                self.bounds = min(x, x0), max(x, x0), min(y, y0), max(y, y0)
            else:
                self.bounds = original
        elif mode == "move":
            self.bounds = self._move(original, x - x0, y - y0)
        else:
            l, r, t, b = original
            if "l" in mode:
                l = min(x, r - 1)
            if "r" in mode:
                r = max(x, l + 1)
            if "t" in mode:
                t = min(y, b - 1)
            if "b" in mode:
                b = max(y, t + 1)
            self.bounds = l, r, t, b
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.drag:
            self.mouseMoveEvent(event)
            self.drag = None
            self._place_toolbar()
            self.update()

    def keyPressEvent(self, event):
        delta = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0),
                 Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}.get(event.key())
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.accept()
        elif delta:
            if not self.drag:
                self.bounds = self._move(self.bounds, *delta)
                self._place_toolbar()
                self.update()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        rect = self._rect()
        painter.fillRect(self.rect(), QColor(0, 0, 0, 125))
        # A zero-alpha area passes mouse clicks through on Windows
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(rect, QColor(0, 0, 0, 1))
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.setPen(QPen(QColor(ACCENT), 2))
        painter.drawRect(rect.adjusted(1, 1, -1, -1))
        center = rect.center()
        radius = self.radius
        side = 2 * radius
        color = QColor(ACCENT)
        for x in (rect.left(), center.x(), rect.right()):
            for y in (rect.top(), center.y(), rect.bottom()):
                if QPoint(x, y) != center:
                    left = max(0, min(x - radius, self.width() - side))
                    top = max(0, min(y - radius, self.height() - side))
                    painter.fillRect(left, top, side, side, color)

        def badge(text, cx, cy):
            box = painter.fontMetrics().boundingRect(text).adjusted(-12, -6, 12, 6)
            box.moveCenter(QPoint(cx, cy))
            box.moveLeft(max(0, min(self.width() - box.width(), box.left())))
            box.moveTop(max(0, min(self.height() - box.height(), box.top())))
            painter.fillRect(box, QColor(20, 24, 30, 230))
            painter.setPen(Qt.white)
            painter.drawText(box, Qt.AlignCenter, text)

        l, r, t, b = self.bounds
        size = f"{r - l}% × {b - t}%"
        line = painter.fontMetrics().height() + 18
        if rect.width() > painter.fontMetrics().horizontalAdvance(size) + 48 and rect.height() > 2 * line:
            badge(size, center.x(), center.y())
        else:
            badge(size, center.x(), rect.bottom() + line if center.y() < self.height() // 2 else rect.top() - line)
        offset = 3 * radius + self.button_height + line
        direction = 1 if self.toolbar_top else -1
        y = offset if self.toolbar_top else self.height() - offset
        badge(f"左 {l}%    右 {r}%    上 {t}%    下 {b}%", self.width() // 2, y + direction * line)
        badge("拖动框选或调整边界",
              self.width() // 2, y)
        painter.end()

