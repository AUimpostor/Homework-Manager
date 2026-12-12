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

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout

from dashboard.widgets.text import MarkdownLabel
from dashboard.window_effects import PressScaleController


class FeatureCard(QPushButton):
    BASE_WIDTH = 260
    BASE_HEIGHT = 84

    def __init__(self, title, description, glyph, parent=None):
        super().__init__(parent)
        self.setObjectName("featureCard")
        self.setAccessibleName(title)

        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(10)

        self._icon = MarkdownLabel(glyph)
        self._icon.setObjectName("featureIcon")
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        self._layout.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignVCenter)

        self._text_layout = QVBoxLayout()
        self._text_layout.setSpacing(4)
        self._heading = MarkdownLabel(title)
        self._heading.setObjectName("featureTitle")
        self._heading.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        self._detail = MarkdownLabel(description)
        self._detail.setObjectName("featureDescription")
        self._detail.setWordWrap(True)
        self._detail.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        self._text_layout.addWidget(self._heading)
        self._text_layout.addWidget(self._detail)
        self._text_layout.addStretch(1)
        self._layout.addLayout(self._text_layout, 1)

        self.apply_scale(1.0)
        self._press_scale = PressScaleController(self)

    def apply_scale(self, scale):
        self.setFixedSize(
            max(1, round(self.BASE_WIDTH * scale)),
            max(1, round(self.BASE_HEIGHT * scale)),
        )
        margin_x = max(4, round(12 * scale))
        margin_y = max(4, round(10 * scale))
        self._layout.setContentsMargins(margin_x, margin_y, margin_x, margin_y)
        self._layout.setSpacing(max(4, round(10 * scale)))

        icon_size = max(21, round(42 * scale))
        self._icon.setFixedSize(icon_size, icon_size)
        icon_font = QFont("Segoe MDL2 Assets")
        icon_font.setPointSizeF(max(10.0, 21.5 * scale))
        self._icon.setFont(icon_font)

        self._text_layout.setSpacing(max(1, round(4 * scale)))
