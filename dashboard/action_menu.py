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

from PySide6.QtCore import (Property, QCoreApplication, QEasingCurve, QEvent,
                            QEventLoop, QPoint, QPropertyAnimation, QRectF, Qt,
                            QVariantAnimation)
from PySide6.QtGui import QColor, QCursor, QFont, QPainter, QRegion
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from dashboard.scaling import _target_screen, compute_ui_scale
from dashboard.theme import theme_color, theme_stylesheet
from dashboard.widgets.text import MarkdownMenu


def standard_dashboard_menu_style(scale, *, custom_arrow=False):
    left_padding = max(14, round(20 * scale))
    right_padding = max(33, round(44 * scale)) if custom_arrow else max(18, round(24 * scale))
    style = f"""
        QMenu#settingsCancelMenu {{
            background: #f2f2f2;
            color: #242328;
            border: 1px solid transparent;
            padding: {max(2, round(3 * scale))}px 0px;
        }}
        QMenu#settingsCancelMenu::item {{
            background: transparent;
            padding: {max(6, round(8 * scale))}px {right_padding}px {max(6, round(8 * scale))}px {left_padding}px;
        }}
        QMenu#settingsCancelMenu::icon {{
            left: {max(9, round(12 * scale))}px;
        }}
        QMenu#settingsCancelMenu::separator {{
            height: 1px;
            background: transparent;
            margin: {max(3, round(4 * scale))}px {max(9, round(12 * scale))}px;
        }}
        QMenu#settingsCancelMenu::item:selected {{
            background: #d8d8d8;
            color: #242328;
        }}
        QMenu#settingsCancelMenu::item:disabled {{
            color: #858585;
        }}
    """
    if custom_arrow:
        style += """
        QMenu#settingsCancelMenu::right-arrow {
            image: none;
            width: 0px;
        }
        """
    return style


class PopupExpansion(QVariantAnimation):
    """Reveal the final layout without moving or resizing any rows."""

    def __init__(self, parent):
        super().__init__(parent)
        self._popup = None
        self.setStartValue(0.)
        self.setEndValue(1.)
        self.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.valueChanged.connect(self._reveal)
        self.finished.connect(self.finish)

    def expand(self, popup, anchor_y):
        self.finish()
        self._popup = popup
        self._upward = popup.geometry().center().y() < anchor_y
        self._mask = popup.mask()
        self.setDuration(105 if popup.height() <= 160 else 205)
        self._reveal(0.)
        self.start()

    def _reveal(self, progress):
        if self._popup is None:
            return
        rect = self._popup.rect()
        rect.setHeight(max(1, round(rect.height() * progress)))
        if self._upward:
            rect.moveBottom(self._popup.rect().bottom())
        region = QRegion(rect)
        self._popup.setMask(region if self._mask.isEmpty() else region & self._mask)

    def finish(self):
        self.stop()
        if self._popup is not None:
            self._popup.setMask(self._mask)
            self._popup = None


_SELECTION_FADES = set()


class _MenuSelectionFade(QWidget):
    """保留菜单选中项并渐隐的顶层覆盖层"""

    def __init__(self, menu, pixmap, rect):
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowTransparentForInput,
        )
        self._pixmap = pixmap
        self._selection_rect = rect
        self._opacity = 1.0
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # 保留菜单的绘制原点，避免小数缩放时将选项另设为窗口原点产生舍入偏移
        self.setScreen(menu.screen())
        self.setGeometry(menu.geometry())
        self._animation = QPropertyAnimation(self, b"fadeOpacity", self)
        self._animation.setDuration(500)
        self._animation.setEasingCurve(QEasingCurve.Type.Linear)
        self._animation.setKeyValueAt(0.0, 1.0)
        self._animation.setKeyValueAt(0.12, 1.0)
        self._animation.setKeyValueAt(1.0, 0.0)
        self._animation.finished.connect(self._finish)
        _SELECTION_FADES.add(self)
        self.show()
        self.raise_()

    def start_fade(self):
        """首帧已经同步提交后再开始计时，避免动画提前流逝"""
        self._animation.start()

    @Property(float)
    def fadeOpacity(self):
        return self._opacity

    @fadeOpacity.setter
    def fadeOpacity(self, value):
        self._opacity = value
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setClipRect(self._selection_rect)
        painter.setOpacity(self._opacity)
        painter.drawPixmap(0, 0, self._pixmap)
        painter.end()

    def _finish(self):
        _SELECTION_FADES.discard(self)
        self.hide()
        self.deleteLater()


class AnimatedActionMenu(MarkdownMenu):
    @classmethod
    def for_dashboard(cls, parent):
        # 缩放统一由公共域按父窗口所在屏幕计算，调用方不再自行传参
        handle = parent.window().windowHandle() if parent is not None else None
        screen = handle.screen() if handle is not None else None
        if screen is None:
            screen = _target_screen()
        scale = compute_ui_scale(screen)
        menu = cls(parent)
        menu._menu_scale = scale
        menu.setObjectName("settingsCancelMenu")
        font = QFont(parent.font()) if parent is not None else QFont()
        font.setFamilies(["Segoe UI", "Microsoft YaHei UI"])
        font.setPixelSize(max(9, round(14 * scale)))
        menu.setFont(font)
        menu.setStyleSheet(theme_stylesheet(
            standard_dashboard_menu_style(scale, custom_arrow=True)
        ))
        return menu

    def __init__(self, parent=None):
        super().__init__(parent)
        self._popup_animation = PopupExpansion(self)
        self._anchor_y = None
        self._pending_fade = None
        self.aboutToHide.connect(self._fade_selected_action)

    def mouseReleaseEvent(self, event):
        if not self._prepare_selection(self.actionAt(event.position().toPoint())):
            return
        super().mouseReleaseEvent(event)
        self._discard_pending_fade()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not self._prepare_selection(self.activeAction()):
                return
        super().keyPressEvent(event)
        self._discard_pending_fade()

    def _prepare_selection(self, action):
        """预绘选中项，若处理曝光事件期间菜单已关闭则停止分发"""
        valid = (
            action is not None
            and action.isEnabled()
            and action.isVisible()
            and not action.isSeparator()
            and action.menu() is None
        )
        if not valid:
            return True
        rect = self.actionGeometry(action)
        if rect.isEmpty():
            return True
        pixmap = self.grab()
        if pixmap.isNull():
            return True
        fade = _MenuSelectionFade(self, pixmap, rect)
        # Windows 在 aboutToHide 前已隐藏菜单，新窗口须先处理首次曝光才能同步重绘
        QCoreApplication.processEvents(
            QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents
            | QEventLoop.ProcessEventsFlag.ExcludeSocketNotifiers
        )
        if not isValid(self) or not self.isVisible():
            fade._finish()
            return False
        fade.repaint()
        self._pending_fade = fade
        return True

    def _fade_selected_action(self):
        fade, self._pending_fade = self._pending_fade, None
        if fade is not None:
            fade.start_fade()

    def _discard_pending_fade(self):
        # Qt 未关闭菜单时，移除预先绘制的选项
        fade, self._pending_fade = self._pending_fade, None
        if fade is not None:
            fade._finish()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        ratio = self.devicePixelRatioF()
        pixel = 1.0 / ratio
        width = math.floor(self.width() * ratio + 0.5) / ratio
        height = math.floor(self.height() * ratio + 0.5) / ratio
        border = QColor(theme_color("#7a7a7a"))
        painter.fillRect(QRectF(0, 0, width, pixel), border)
        painter.fillRect(QRectF(0, height - pixel, width, pixel), border)
        painter.fillRect(QRectF(0, 0, pixel, height), border)
        painter.fillRect(QRectF(width - pixel, 0, pixel, height), border)
        separator = QColor(theme_color("#909090"))
        margin = max(9, round(12 * getattr(self, "_menu_scale", 1.0)))
        for action in self.actions():
            if action.isSeparator() and action.isVisible():
                rect = self.actionGeometry(action)
                y = round(rect.center().y() * ratio) / ratio
                x1 = round(margin * ratio) / ratio
                x2 = round((self.width() - margin) * ratio) / ratio
                painter.fillRect(QRectF(x1, y, x2 - x1, pixel), separator)
        arrow_font = QFont("Segoe MDL2 Assets")
        arrow_font.setPixelSize(max(9, round(self.font().pixelSize() * 0.85)))
        painter.setFont(arrow_font)
        painter.setPen(self.palette().color(self.foregroundRole()))
        for action in self.actions():
            if action.menu() and action.isVisible():
                rect = self.actionGeometry(action)
                painter.drawText(rect.adjusted(0, 0, -self.font().pixelSize(), 0),
                                 Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                                 "\uE76C")
        painter.end()

    def popup_above(self, anchor, align_left=False, gap=4):
        self.adjustSize()
        size = self.sizeHint()
        x = 0 if align_left else anchor.width() - size.width()
        self._anchor_y = anchor.mapToGlobal(anchor.rect().center()).y()
        self.popup(anchor.mapToGlobal(QPoint(x, -size.height() - gap)))

    def exec_at(self, position):
        self._anchor_y = position.y()
        return self.exec(position)

    def showEvent(self, event):
        super().showEvent(event)
        parent = self.parentWidget()
        anchor_y = self._anchor_y
        self._anchor_y = None
        if isinstance(parent, AnimatedActionMenu):
            row = parent.actionGeometry(self.menuAction())
            anchor_y = parent.mapToGlobal(row.center()).y()
        self._popup_animation.expand(self, QCursor.pos().y() if anchor_y is None else anchor_y)

    def hideEvent(self, event):
        self._popup_animation.finish()
        super().hideEvent(event)
