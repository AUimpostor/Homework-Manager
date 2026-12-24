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

from PySide6.QtCore import QPoint, QRect, QSize, QTimer, Qt
from PySide6.QtWidgets import QLayout, QVBoxLayout, QWidget


def anchor_dynamic_content(widget, content_root):
    """动态内容沿布局链靠上排列，余量留在底部，保留显式对齐和拉伸"""
    def anchor_branch(layout, child):
        for index in range(layout.count()):
            item = layout.itemAt(index)
            if item.widget() is not child:
                nested = item.layout()
                if nested is None or not anchor_branch(nested, child):
                    continue
            if (isinstance(layout, QVBoxLayout)
                    and not layout.alignment() & Qt.AlignmentFlag.AlignVertical_Mask
                    and not layout.expandingDirections() & Qt.Orientation.Vertical
                    and not any(layout.stretch(i) for i in range(layout.count()))):
                layout.setAlignment(layout.alignment() | Qt.AlignmentFlag.AlignTop)
            return True
        return False

    while widget is not content_root:
        parent = widget.parentWidget()
        if parent is None:
            break
        if parent.layout() is not None:
            anchor_branch(parent.layout(), widget)
        widget = parent


class FlowLayout(QLayout):

    def __init__(self, parent=None, spacing=14, alignment=Qt.AlignmentFlag.AlignHCenter):
        super().__init__(parent)
        self._items = []
        self._alignment = alignment
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(spacing)

    def addItem(self, item):
        self._items.append(item)

    def insertWidget(self, index, widget):
        self.addWidget(widget)
        self._items.insert(index, self._items.pop())
        self.invalidate()

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index):
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._arrange(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._arrange(rect, apply=True)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        margins = self.contentsMargins()
        size = QSize(0, 0)
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        return size + QSize(
            margins.left() + margins.right(), margins.top() + margins.bottom()
        )

    def _arrange(self, rect, apply):
        margins = self.contentsMargins()
        left = rect.x() + margins.left()
        width = rect.width() - margins.left() - margins.right()
        gap = self.spacing()

        rows = []
        row = []
        row_width = 0
        for item in self._items:
            widget = item.widget()
            if widget is not None and widget.isHidden():
                continue
            item_width = item.sizeHint().width()
            if row and row_width + gap + item_width > width:
                rows.append((row, row_width))
                row = []
                row_width = 0
            row_width += (gap if row else 0) + item_width
            row.append(item)
        if row:
            rows.append((row, row_width))

        if not rows:
            return margins.top() + margins.bottom()

        block_left = left
        if self._alignment == Qt.AlignmentFlag.AlignHCenter:
            block_width = max(total_width for _row_items, total_width in rows)
            block_left = left + max(0, (width - block_width) // 2)

        y = rect.y() + margins.top()
        for row_items, total_width in rows:
            x = block_left
            if self._alignment == Qt.AlignmentFlag.AlignRight:
                x += max(0, width - total_width)
            row_height = 0
            for item in row_items:
                size = item.sizeHint()
                row_height = max(row_height, size.height())
                if apply:
                    item.setGeometry(QRect(QPoint(x, y), size))
                x += size.width() + gap
            y += row_height + gap
        return y - rect.y() - gap + margins.bottom()


class _ActionFlowHost(QWidget):
    """动作按钮容器：宽度不足时换行，并在宽度变化时通知刷新卡片高度"""

    def __init__(self, parent=None, spacing=8):
        super().__init__(parent)
        self.flow = FlowLayout(self, spacing, alignment=Qt.AlignmentFlag.AlignRight)
        self._height_refresh = None
        self._last_width = -1

    def setHeightRefreshCallback(self, callback):
        self._height_refresh = callback

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self.flow.heightForWidth(width)

    def sizeHint(self):
        hint = super().sizeHint()
        width = self.width() if self.width() > 0 else hint.width()
        return QSize(
            hint.width(), max(hint.height(), self.flow.heightForWidth(width))
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = self.width()
        if width != self._last_width:
            self._last_width = width
            if callable(self._height_refresh):
                QTimer.singleShot(0, self._height_refresh)
