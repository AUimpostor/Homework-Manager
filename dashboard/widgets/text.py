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

"""Adapters for displaying inline styles in dashboard widgets."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter, QPalette
from PySide6.QtWidgets import (
    QLabel,
    QLineEdit,
    QMenu,
    QStyle,
    QStyleOptionFrame,
    QStyleOptionMenuItem,
    QStyleOptionViewItem,
    QStylePainter,
    QStyledItemDelegate,
    QWidget,
)

from inline_markdown import draw_inline_text, inline_html


class MarkdownLabel(QLabel):
    def __init__(self, text="", parent=None):
        if isinstance(text, QWidget) and parent is None:
            parent, text = text, ""
        super().__init__(parent)
        self.setText(text)

    def setText(self, text):
        rich = inline_html(text)
        super().setTextFormat(Qt.TextFormat.PlainText if rich is None else Qt.TextFormat.RichText)
        super().setText(text if rich is None else rich)


class MarkdownLineEdit(QLineEdit):
    """Render a preview without changing the editor's text, cursor, or signals."""

    def paintEvent(self, event):
        displayed = self.displayText()
        placeholder = not displayed
        if placeholder:
            displayed = self.placeholderText()
        if (
            self.echoMode() != QLineEdit.EchoMode.Normal
            or (self.hasFocus() and not self.isReadOnly())
            or inline_html(displayed) is None
        ):
            super().paintEvent(event)
            return

        option = QStyleOptionFrame()
        self.initStyleOption(option)
        style = self.style()
        painter = QPainter(self)
        style.drawPrimitive(QStyle.PrimitiveElement.PE_PanelLineEdit, option, painter, self)
        rect = style.subElementRect(QStyle.SubElement.SE_LineEditContents, option, self)
        rect = rect.marginsRemoved(self.textMargins()).adjusted(2, 0, -2, 0)
        painter.setFont(self.font())
        role = QPalette.ColorRole.PlaceholderText if placeholder else QPalette.ColorRole.Text
        painter.setPen(option.palette.color(role))
        draw_inline_text(painter, rect, self.alignment() | Qt.AlignmentFlag.AlignVCenter,
                         displayed, elide=True)
        painter.end()


class MarkdownItemDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        option = QStyleOptionViewItem(option)
        self.initStyleOption(option, index)
        text = option.text
        if inline_html(text) is None:
            super().paint(painter, option, index)
            return
        widget = option.widget
        style = widget.style()
        rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, option, widget)
        option.text = ""
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, option, painter, widget)
        role = (QPalette.ColorRole.HighlightedText
                if option.state & QStyle.StateFlag.State_Selected else QPalette.ColorRole.Text)
        painter.save()
        painter.setFont(option.font)
        painter.setPen(option.palette.color(role))
        draw_inline_text(painter, rect, option.displayAlignment, text, elide=True)
        painter.restore()


class MarkdownMenu(QMenu):
    def paintEvent(self, event):
        formatted = {
            action for action in self.actions()
            if inline_html(action.text().partition("\t")[0]) is not None
        }
        if not formatted:
            super().paintEvent(event)
            return

        panel = QStyleOptionMenuItem()
        panel.initFrom(self)
        painter = QStylePainter(self)
        painter.drawPrimitive(QStyle.PrimitiveElement.PE_PanelMenu, panel)
        for action in self.actions():
            rect = self.actionGeometry(action)
            if not rect.intersects(event.rect()):
                continue
            option = QStyleOptionMenuItem()
            self.initStyleOption(option, action)
            option.rect = rect
            if action not in formatted:
                painter.drawControl(QStyle.ControlElement.CE_MenuItem, option)
                continue
            title, tab, shortcut = option.text.partition("\t")
            option.text = tab + shortcut
            painter.drawControl(QStyle.ControlElement.CE_MenuItem, option)
            role = (QPalette.ColorRole.HighlightedText
                    if option.state & QStyle.StateFlag.State_Selected else QPalette.ColorRole.Text)
            painter.setFont(option.font)
            painter.setPen(option.palette.color(role))
            icon_column = (
                max(option.maxIconWidth, 20)
                if option.menuHasCheckableItems or option.maxIconWidth else 0
            )
            rect.adjust(icon_column + 8, 0, -option.reservedShortcutWidth - 8, 0)
            draw_inline_text(painter, rect, Qt.AlignmentFlag.AlignLeft, title, elide=True)
        painter.end()
