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

from PySide6.QtCore import (
    Property,
    QCoreApplication,
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QTimer,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from dashboard.builtin_pages import _load_dashboard_entries
from dashboard.constants import ACCENT
from dashboard.widgets.text import MarkdownLabel, MarkdownMenu
from dashboard.theme import DARK_MODE, theme_color, theme_stylesheet
from dashboard.page_layout import (
    build_page_content, build_standard_popup_footer, standard_dashboard_list_style,
    standard_dashboard_menu_style, standard_dashboard_footer_style,
)
from dashboard.widgets.inputs import LongTextEdit, PopupExpansion
from dashboard.widgets.painting import paint_radial_reveal
from dashboard.widgets.scrolling import (
    enable_auto_hide_scrollbars,
    enable_touch_scrolling,
)


class PopupPageTransition(QWidget):
    """短暂覆盖顶层浮窗页面切换的快照层"""

    def __init__(self, outgoing, incoming, direction, parent=None):
        super().__init__(parent)
        self._outgoing = outgoing
        self._incoming = incoming
        self._direction = direction
        self._progress = 0.0
        popup = parent.parent() if parent is not None else None
        self._scale = max(0.9, getattr(popup, "_scale", 1.0))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    @Property(float)
    def progress(self):
        return self._progress

    @progress.setter
    def progress(self, value):
        self._progress = value
        self.update()

    def paintEvent(self, event):
        if self._outgoing.isNull() or self._incoming.isNull():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        distance = max(round(18 * self._scale),
                       round(self.width() * 0.035))
        shift = round(distance * self._progress)
        sign = -1 if self._direction == "next" else 1
        painter.setOpacity(1.0 - 0.28 * self._progress)
        painter.drawPixmap(sign * shift, 0, self._outgoing)
        painter.setOpacity(0.72 + 0.28 * self._progress)
        painter.drawPixmap(-sign * (distance - shift), 0, self._incoming)
        painter.end()


class PopupBackButton(QPushButton):
    """绘制可循环平移的返回箭头和由原点展开的强调色"""

    ACCENT_HOVER_DURATION = 100
    ACCENT_CLICK_DURATION = 50

    def __init__(self, object_name, parent=None):
        super().__init__("", parent)
        self.setObjectName(object_name)
        self._arrow_offset = 0.0
        self._arrow_font = QFont("Segoe MDL2 Assets")
        self._arrow_left_padding = 18
        self._accent_progress = 0.0
        self._accent_origin = None
        self._click_origin = None
        self._hovered = False
        self._closing = False
        self._accent_animation = QPropertyAnimation(self, b"accentProgress", self)
        self._accent_animation.setEasingCurve(QEasingCurve.Type.Linear)

    def apply_scale(self, scale, height):
        self.setFixedHeight(height)
        self._arrow_font.setPixelSize(max(8, round(10 * scale)))
        self._arrow_left_padding = round(18 * scale)

    @Property(float)
    def arrowOffset(self):
        return self._arrow_offset

    @arrowOffset.setter
    def arrowOffset(self, value):
        self._arrow_offset = value
        self.update()

    @Property(float)
    def accentProgress(self):
        return self._accent_progress

    @accentProgress.setter
    def accentProgress(self, value):
        self._accent_progress = value
        self.update()

    def set_closing(self):
        self._closing = True
        self._sync_accent(self.ACCENT_CLICK_DURATION)

    def enterEvent(self, event):
        self._hovered = True
        self._click_origin = None
        self._sync_accent(self.ACCENT_HOVER_DURATION)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self._sync_accent(self.ACCENT_HOVER_DURATION)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._click_origin = event.position()
        super().mousePressEvent(event)

    def _sync_accent(self, duration):
        target = 1.0 if self._hovered or self._closing else 0.0
        self._accent_animation.stop()
        if target > 0.0 and self._accent_progress <= 0.0:
            self._accent_origin = self._click_origin
            self._click_origin = None
        elif target <= 0.0 and self._accent_progress <= 0.0:
            self._accent_origin = None
        remaining = abs(target - self._accent_progress)
        if remaining <= 0.0:
            return
        self._accent_animation.setDuration(max(1, round(duration * remaining)))
        self._accent_animation.setStartValue(self._accent_progress)
        self._accent_animation.setEndValue(target)
        self._accent_animation.start()

    def _draw_arrow(self, painter, color, opacity):
        if opacity <= 0.0:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setOpacity(opacity)
        painter.setPen(color)
        center_x = self._arrow_left_padding + QFontMetrics(
            self._arrow_font
        ).horizontalAdvance("\uE72B") / 2
        advance = self.width()
        x = center_x - self._arrow_offset
        for arrow_x in (x - advance, x, x + advance):
            painter.drawText(
                QRectF(arrow_x - 4, 0, advance, self.height()),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                "\uE72B",
            )
        painter.restore()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        rect = pixel_fill_rect(self)
        painter.fillRect(rect, QColor(theme_color("#ffffff")))
        progress = min(1.0, max(0.0, self._accent_progress))
        if progress > 0.0:
            origin = self._accent_origin
            if origin is None:
                origin = QPointF(0.0, float(self.height()) / 2.0)
            paint_radial_reveal(painter, rect, origin, QColor(ACCENT), progress)
        painter.setFont(self._arrow_font)
        idle = QColor(theme_color("#242328"))
        active = QColor("#17272a" if DARK_MODE else "#ffffff")
        self._draw_arrow(painter, idle, 1.0 - progress)
        self._draw_arrow(painter, active, progress)
        painter.end()


_SELECTION_FADES = set()


class _MenuSelectionFade(QWidget):
    """保留菜单选中项并渐隐的顶层覆盖层"""

    def __init__(self, pixmap, rect, top_left):
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowTransparentForInput,
        )
        self._pixmap = pixmap
        self._opacity = 1.0
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setGeometry(top_left.x(), top_left.y(), rect.width(), rect.height())
        self._animation = QPropertyAnimation(self, b"fadeOpacity", self)
        self._animation.setDuration(500)
        self._animation.setEasingCurve(QEasingCurve.Type.Linear)
        self._animation.setKeyValueAt(0.0, 1.0)
        self._animation.setKeyValueAt(0.12, 1.0)
        self._animation.setKeyValueAt(1.0, 0.0)
        self._animation.finished.connect(self._finish)
        _SELECTION_FADES.add(self)
        self.show()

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
        painter.setOpacity(self._opacity)
        painter.drawPixmap(0, 0, self._pixmap)
        painter.end()

    def _finish(self):
        _SELECTION_FADES.discard(self)
        self.hide()
        self.deleteLater()


class AnimatedActionMenu(MarkdownMenu):
    @classmethod
    def for_dashboard(cls, parent, scale):
        menu = cls(parent)
        menu._menu_scale = scale
        menu.setObjectName("settingsCancelMenu")
        font = QFont(parent.font())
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
        self._pending_selection = None
        self._pending_pixmap = None
        self.aboutToHide.connect(self._fade_selected_action)

    def mouseReleaseEvent(self, event):
        self._record_selection(self.actionAt(event.position().toPoint()))
        super().mouseReleaseEvent(event)
        if self.isVisible():
            self._pending_selection = None
            self._pending_pixmap = None

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._record_selection(self.activeAction())
        super().keyPressEvent(event)
        if self.isVisible():
            self._pending_selection = None
            self._pending_pixmap = None

    def _record_selection(self, action):
        valid = (
            action is not None
            and action.isEnabled()
            and action.isVisible()
            and not action.isSeparator()
            and action.menu() is None
        )
        if not valid:
            self._pending_selection = None
            self._pending_pixmap = None
            return
        rect = self.actionGeometry(action)
        self._pending_selection = action
        self._pending_pixmap = self.grab(rect) if not rect.isEmpty() else None

    def _fade_selected_action(self):
        action = self._pending_selection
        pixmap = self._pending_pixmap
        self._pending_selection = None
        self._pending_pixmap = None
        if action is None:
            return
        rect = self.actionGeometry(action)
        if rect.isEmpty():
            return
        if pixmap is None or pixmap.isNull():
            pixmap = self.grab(rect)
        fade = _MenuSelectionFade(pixmap, rect, self.mapToGlobal(rect.topLeft()))
        fade.raise_()
        # 菜单仍可见时同步提交覆盖层首帧，随后菜单隐藏不会出现空白帧
        fade.repaint()
        fade.start_fade()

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
        self._pending_selection = None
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


class PopupBackdrop(QWidget):
    """所有全屏顶层浮窗共用的固定背景遮罩"""

    def __init__(self, host, screen):
        super().__init__(
            host,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self._screen = screen
        self._shade_opacity = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if screen is not None:
            self.setGeometry(screen.geometry())
            screen.geometryChanged.connect(self._sync_geometry)

    def _sync_geometry(self, *_args):
        if self._screen is not None:
            self.setGeometry(self._screen.geometry())

    @Property(float)
    def shadeOpacity(self):
        return self._shade_opacity

    @shadeOpacity.setter
    def shadeOpacity(self, value):
        self._shade_opacity = value
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(
            self.rect(), QColor(95, 95, 95, round(150 * self._shade_opacity))
        )
        painter.end()


class PopupHost:
    _popup_layer = None
    _popup_backdrop = None

    def show_message_popup(self, title, message, *, fullscreen=False):
        return self.show_top_level_popup(
            title,
            fullscreen=fullscreen,
            entries=_load_dashboard_entries("popup/message.json", {
                "text": str(message),
                "close_popup_page": self.close_popup_page,
                "accent": ACCENT,
            }),
        )

    def show_top_level_popup(
        self, title, entries=None, description="", custom_content=None,
        *, fullscreen=False, width=None, height=None,
    ):
        """Nested pages share the original surface and inherit omitted dimensions."""
        popup = self._popup_layer
        if popup is not None and popup.isVisible():
            top = popup.push_page(title, entries, description, custom_content,
                                  width=width, height=height)
            top.raise_()
            return top
        popup = DashboardPopupLayer(
            self, title, entries, description, custom_content,
            fullscreen=fullscreen, width=width, height=height,
        )
        popup.closed.connect(lambda layer=popup: self._popup_layer_closed(layer))
        self._popup_layer = popup
        popup.start()
        return popup

    def _popup_closed(self):
        self._popup_layer = None

    def _ensure_popup_backdrop(self, screen):
        backdrop = getattr(self, "_popup_backdrop", None)
        if backdrop is not None and backdrop._screen is screen:
            return backdrop
        if backdrop is not None:
            backdrop.hide()
            backdrop.deleteLater()
        backdrop = PopupBackdrop(self, screen)
        self._popup_backdrop = backdrop
        return backdrop

    def _dismiss_popup_backdrop(self):
        backdrop = getattr(self, "_popup_backdrop", None)
        if backdrop is not None:
            backdrop.hide()
            backdrop.deleteLater()
            self._popup_backdrop = None

    def hide_popup_layers(self):
        layer = getattr(self, "_popup_layer", None)
        while layer is not None:
            below = getattr(layer, "_layer_below", None)
            layer.hide()
            layer = below
        self._dismiss_popup_backdrop()

    def _popup_layer_closed(self, popup):
        below = popup._layer_below
        discarded = []
        while below is not None:
            next_below = below._layer_below
            below._layer_below = None
            below._layer_above = None
            discarded.append(below)
            below = next_below
        popup._layer_below = None
        popup._layer_above = None
        relay = getattr(popup, "_closed_relay", None)
        if relay is not None:
            popup._closed_relay = None
            discarded.append(relay)
        if self._popup_layer is popup:
            self._popup_layer = None
            self._popup_closed()
        for layer in discarded:
            layer.hide()
            layer.closed.emit()
            layer.deleteLater()
        if self._popup_layer is None:
            self._dismiss_popup_backdrop()

    def _stack_fullscreen_popup(
        self, previous, title, entries, description="", custom_content=None,
        *, width=None, height=None, replace=False,
    ):
        layer = DashboardPopupLayer(
            self, title, entries, description, custom_content,
            fullscreen=True, width=width, height=height,
        )
        if replace:
            below = previous._layer_below
            layer._layer_below = below
            if below is not None:
                below._layer_above = layer
            previous._layer_below = None
            layer._closed_relay = previous
        else:
            layer._layer_below = previous
            previous._layer_above = layer
        layer.closed.connect(lambda current=layer: self._popup_layer_closed(current))
        self._popup_layer = layer
        layer.start_stacked(previous, replace=replace)
        return layer

    def close_popup_page(self):
        if self._popup_layer is not None:
            self._popup_layer.go_back()


class DashboardPopupLayer(QWidget):
    """Modal page stack covering its owner or the owner's screen."""

    closed = Signal()

    def __init__(
        self, dashboard, title, entries=None, description="", custom_content=None,
        *, fullscreen=False, width=None, height=None,
    ):
        flags = Qt.WindowType.Widget
        if fullscreen:
            flags = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                     | Qt.WindowType.WindowStaysOnTopHint)
        super().__init__(dashboard, flags)
        self._screen = dashboard.screen() if fullscreen else None
        if fullscreen:
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            self.setWindowModality(Qt.WindowModality.ApplicationModal)
            self.setScreen(self._screen)
            self._screen.geometryChanged.connect(self._position_contents)
        self.dashboard = dashboard
        self._pages = []
        self._shade_opacity = 0.0
        self._closing_popup = False
        self._fullscreen = fullscreen
        self._layer_below = None
        self._layer_above = None
        self._closed_relay = None
        self._slide_in_animation = None
        self._fade_out_animation = None
        self._return_animation = None
        self._stack_previous = None
        self._stack_replace = False
        self._backdrop = None
        if fullscreen:
            self._backdrop = dashboard._ensure_popup_backdrop(self._screen)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._scale = max(0.9, getattr(dashboard, "_scale", 1.0))

        self.panel = QWidget(self)
        self.panel.setObjectName("dashboardPopupPanel")
        self.panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        panel_layout = QVBoxLayout(self.panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(0)

        header = QWidget(self.panel)
        header.setObjectName("dashboardPopupHeader")
        header_layout = QHBoxLayout(header)
        scale = self._scale
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(0)
        header.setFixedHeight(max(40, round(46 * scale)))
        self.back_button = PopupBackButton("dashboardPopupBack", header)
        self.back_button.apply_scale(scale, header.height())
        self.back_button.setMinimumWidth(0)
        self.back_button.setMaximumWidth(16777215)
        self.back_button.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.back_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_button.setAccessibleName("返回")
        self.back_button.clicked.connect(self._handle_back_clicked)
        header_layout.addWidget(self.back_button)
        panel_layout.addWidget(header)

        self.stack = QStackedWidget(self.panel)
        self.stack.setObjectName("dashboardPopupStack")
        panel_layout.addWidget(self.stack, 1)
        self.setStyleSheet(theme_stylesheet(
            standard_dashboard_list_style(scale) + standard_dashboard_footer_style(scale) + f"""
            QWidget#dashboardPopupPanel {{
                background: #ffffff;
                border: 1px solid #a0a0a0;
            }}
            QWidget#dashboardPopupHeader {{
                background: #ffffff;
            }}
            QPushButton#dashboardPopupBack {{
                background: transparent;
                color: #242328;
                border: none;
                text-align: left;
                padding-left: {round(18 * scale)}px;
                min-height: {round(46 * scale)}px;
            }}
            QStackedWidget#dashboardPopupStack {{
                background: #ffffff;
            }}
            QWidget#dashboardPopupPage {{
                background: #ffffff;
                color: #242328;
                font-family: "Segoe UI", "Microsoft YaHei UI";
                font-size: {max(9, round(14 * scale))}px;
            }}
            QWidget#dashboardPopupPageHeader {{
                background: #ffffff;
            }}
            QGroupBox {{
                color: #242328;
            }}
            ColorPicker QLabel {{
                color: #242328;
            }}
            QLabel#dashboardPopupPageTitle {{
                color: #201d24;
                font-size: {max(20, round(28 * scale))}px;
            }}
            QLabel#dashboardPopupPageDescription {{
                color: #4b4950;
                font-size: {max(11, round(15 * scale))}px;
            }}
            QLabel#settingsSectionTitle {{
                font-size: {max(15, round(21 * scale))}px;
            }}
            QLabel#settingsRowLabel {{
                color: #28262b;
                font-size: {max(10, round(15 * scale))}px;
            }}
            QLabel#settingsPageDescription {{
                color: #38363d;
                font-size: {max(11, round(15 * scale))}px;
            }}
            QLabel#settingsRowDescription {{
                color: #5c5962;
                font-size: {max(10, round(14 * scale))}px;
            }}
            QLabel#settingsValue, QLineEdit#settingsValueEditor {{
                font-size: {max(9, round(14 * scale))}px;
            }}
            QScrollArea#dashboardPopupScroll {{
                background: #ffffff;
                border: none;
            }}
            """
        ))
        self._push_page(title, entries, description, custom_content, width, height)
        self._page_transition = None
        self._page_transition_animation = None
        self._back_arrow_animation = QPropertyAnimation(
            self.back_button, b"arrowOffset", self
        )
        self._back_arrow_animation.setDuration(360)
        self._back_arrow_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self._back_arrow_animation.finished.connect(self._reset_back_arrow)
        self._shade_animation = QPropertyAnimation(self, b"shadeOpacity", self)
        self._shade_animation.setDuration(350)
        self._shade_animation.setEasingCurve(QEasingCurve.Type.OutQuad)
        self._shade_animation.finished.connect(
            lambda: self.dashboard._input_guard.release("popup_open")
        )
        self._close_animation = QPropertyAnimation(self.panel, b"pos", self)
        self._close_animation.setDuration(200)
        self._close_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._close_animation.finished.connect(self._finish_close)
        self._position_contents()

    def _handle_back_clicked(self):
        self.go_back()

    @Property(float)
    def shadeOpacity(self):
        if self._backdrop is not None:
            return self._backdrop.shadeOpacity
        return self._shade_opacity

    @shadeOpacity.setter
    def shadeOpacity(self, value):
        if self._backdrop is not None:
            self._backdrop.shadeOpacity = value
            return
        self._shade_opacity = value
        self.update()

    def start(self):
        self.dashboard._input_guard.acquire("popup_open")
        self._fit_page_editors(self.stack.currentWidget())
        if self._backdrop is not None:
            self._backdrop.shadeOpacity = 0.0
            self._backdrop.show()
        self.show()
        self.raise_()
        if self._screen:
            self.activateWindow()
        self.panel.raise_()
        self.dashboard._input_guard.raise_()
        self.setFocus(Qt.FocusReason.PopupFocusReason)
        # 显示后才能按实际视口宽度测量文本，首帧绘制前同步完成表单布局
        self._fit_page_editors(self.stack.currentWidget())
        self.shadeOpacity = 0.0
        QTimer.singleShot(40, self._start_shade)

    def start_stacked(self, previous, replace=False):
        self._stack_previous = previous
        self._stack_replace = replace
        self.dashboard._input_guard.acquire("popup_page")
        self._fit_page_editors(self.stack.currentWidget())
        if self._backdrop is not None and not self._backdrop.isVisible():
            self._backdrop.shadeOpacity = 1.0
            self._backdrop.show()
        screen = self._screen
        if screen is not None:
            rect = screen.geometry()
            start_pos = QPoint(rect.x() + rect.width(), rect.y())
            end_pos = QPoint(rect.x(), rect.y())
            self.move(start_pos)
        else:
            start_pos = end_pos = None
        self.show()
        self.raise_()
        if screen is not None:
            self.activateWindow()
        self.panel.raise_()
        self.dashboard._input_guard.raise_()
        self.setFocus(Qt.FocusReason.PopupFocusReason)
        self._fit_page_editors(self.stack.currentWidget())
        if screen is None:
            self._finish_slide_in()
            return
        self.move(start_pos)
        animation = QPropertyAnimation(self, b"pos", self)
        animation.setDuration(300)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.setStartValue(start_pos)
        animation.setEndValue(end_pos)
        animation.finished.connect(self._finish_slide_in)
        self._slide_in_animation = animation
        animation.start()

    def _finish_slide_in(self):
        self._slide_in_animation = None
        previous = self._stack_previous
        replace = self._stack_replace
        self._stack_previous = None
        self._stack_replace = False
        if previous is None:
            self.dashboard._input_guard.release("popup_page")
            return
        animation = QPropertyAnimation(previous, b"windowOpacity", self)
        animation.setDuration(160)
        animation.setEasingCurve(QEasingCurve.Type.OutQuad)
        animation.setStartValue(1.0)
        animation.setEndValue(0.0)
        animation.finished.connect(
            lambda: self._finish_fade_previous(previous, replace)
        )
        self._fade_out_animation = animation
        animation.start()

    def _finish_fade_previous(self, previous, replace):
        self._fade_out_animation = None
        previous.setWindowOpacity(1.0)
        previous.hide()
        if not replace:
            previous._layer_above = self
        self.dashboard._input_guard.release("popup_page")

    def _start_shade(self):
        if not self.isVisible() or self._closing_popup:
            return
        self._shade_animation.setStartValue(0.0)
        self._shade_animation.setEndValue(1.0)
        self._shade_animation.start()

    def _build_standard_page(self, title, entries, description, custom_content):
        wrapper = QWidget(self.stack)
        wrapper.setObjectName("dashboardPopupPage")
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = QWidget(wrapper)
        header.setObjectName("dashboardPopupPageHeader")
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(
            round(24 * self._scale),
            round(14 * self._scale),
            round(30 * self._scale),
            round(8 * self._scale),
        )
        header_layout.setSpacing(round(6 * self._scale))
        title_label = MarkdownLabel(title, header)
        title_label.setObjectName("dashboardPopupPageTitle")
        title_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        header_layout.addWidget(title_label)
        description_label = MarkdownLabel(description, header)
        description_label.setObjectName("dashboardPopupPageDescription")
        description_label.setWordWrap(True)
        description_label.setVisible(bool(description))
        if description:
            header_layout.addWidget(description_label)
        layout.addWidget(header)

        scroll = QScrollArea(wrapper)
        scroll.setObjectName("dashboardPopupScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(
            round(24 * self._scale),
            round(4 * self._scale),
            round(30 * self._scale),
            round(24 * self._scale),
        )
        content_layout.setSpacing(round(8 * self._scale))
        if custom_content is not None:
            custom_content.setParent(content)
            content_layout.addWidget(custom_content)
        else:
            body_entries = [entry for entry in entries if not entry.get("footer")]
            build_page_content(content_layout, body_entries, self)
        content_layout.addStretch(1)
        scroll.setWidget(content)
        # setWidget 会开启系统背景填充，桌面进程的系统调色板可能与浮窗主题不同
        content.setAutoFillBackground(False)
        enable_auto_hide_scrollbars(scroll)
        enable_touch_scrolling(scroll)
        layout.addWidget(scroll, 1)
        footer = getattr(custom_content, "popup_footer", None)
        footer_entries = [entry for entry in entries if entry.get("footer")]
        if footer_entries:
            footer = build_standard_popup_footer(wrapper, footer_entries, self)
        if footer is not None:
            footer.setParent(wrapper)
            layout.addWidget(footer)
        return wrapper

    def _push_page(self, title, entries, description, custom_content, width, height):
        if entries is not None and custom_content is not None:
            raise ValueError("声明式 entries 与 custom_content 不能同时提供")
        if entries is None:
            entries = ()
        if not isinstance(entries, (list, tuple)):
            raise TypeError("顶层浮窗 entries 必须是 list 或 tuple")
        if custom_content is not None and not isinstance(custom_content, QWidget):
            raise TypeError("顶层浮窗 custom_content 必须是 QWidget")
        stack_page = self._build_standard_page(
            title, entries, description, custom_content
        )
        self.stack.addWidget(stack_page)
        self.stack.setCurrentWidget(stack_page)
        previous = self._pages[-1][2] if self._pages else (None, None)
        size = (previous[0] if width is None else width,
                previous[1] if height is None else height)
        self._pages.append((title, stack_page, size))
        self._position_contents()

    def _requested_page_size(self, width, height):
        previous = self._pages[-1][2] if self._pages else (None, None)
        return (previous[0] if width is None else width,
                previous[1] if height is None else height)

    def push_page(
        self, title, entries=None, description="", custom_content=None, *,
        width=None, height=None,
    ):
        target = self._requested_page_size(width, height)
        current = self._pages[-1][2] if self._pages else (None, None)
        if self._fullscreen and target != current:
            return self.dashboard._stack_fullscreen_popup(
                self, title, entries, description, custom_content,
                width=target[0], height=target[1], replace=False,
            )
        self.dashboard._input_guard.acquire("popup_page")
        outgoing = self.stack.currentWidget().grab()
        self._push_page(title, entries, description, custom_content, width, height)
        incoming_page = self.stack.currentWidget()
        self._fit_page_editors(incoming_page)
        self._animate_page_transition(outgoing, incoming_page.grab(), "next")
        return self

    def _fit_page_editors(self, page):
        # 先按浮窗的目标尺寸完成布局，避免初始尺寸产生的临时滚动范围进入首帧
        for widget in (self, self.panel, self.stack, page):
            if widget.layout() is not None:
                widget.layout().activate()
        for editor in page.findChildren(LongTextEdit):
            viewport_width = editor.viewport().width()
            self._fit_editor_layout(editor)
            if editor.viewport().width() != viewport_width:
                self._fit_editor_layout(editor)
        for widget in (page, *page.findChildren(QWidget)):
            QCoreApplication.sendPostedEvents(widget, QEvent.Type.LayoutRequest)
            if widget.layout() is not None:
                widget.layout().activate()

    def _fit_editor_layout(self, editor):
        editor.fit_document_height()
        # 只处理编辑框所在表单和滚动区的布局请求
        widget = editor.parentWidget()
        while widget is not self.stack:
            QCoreApplication.sendPostedEvents(widget, QEvent.Type.LayoutRequest)
            widget = widget.parentWidget()

    def replace_current_page(
        self, title, entries, description="", *, width=None, height=None, animate=False
    ):
        if not self._pages:
            raise RuntimeError("顶层浮窗没有可替换的当前页面")
        if not isinstance(entries, (list, tuple)):
            raise TypeError("顶层浮窗 entries 必须是 list 或 tuple")
        target = self._requested_page_size(width, height)
        current = self._pages[-1][2]
        if animate and self._fullscreen and target != current:
            return self.dashboard._stack_fullscreen_popup(
                self, title, entries, description, None,
                width=target[0], height=target[1], replace=True,
            )
        if animate:
            self.dashboard._input_guard.acquire("popup_page")
        _old_title, old_page, size = self._pages[-1]
        outgoing = old_page.grab() if animate else None
        page = self._build_standard_page(title, entries, description, None)
        self.stack.addWidget(page)
        self.stack.setCurrentWidget(page)
        self.stack.removeWidget(old_page)
        old_page.deleteLater()
        if width is not None or height is not None:
            size = (size[0] if width is None else width,
                    size[1] if height is None else height)
        self._pages[-1] = (title, page, size)
        self._position_contents()
        if animate:
            self._fit_page_editors(page)
            self._animate_page_transition(outgoing, page.grab(), "next")
        return self

    def go_back(self):
        if len(self._pages) > 1:
            self.dashboard._input_guard.acquire("popup_page")
            outgoing = self.stack.currentWidget().grab()
            _title, page, _size = self._pages.pop()
            self.stack.removeWidget(page)
            page.deleteLater()
            _previous_title, previous_page, _size = self._pages[-1]
            self.stack.setCurrentWidget(previous_page)
            self._position_contents()
            self._animate_back_arrow()
            self._animate_page_transition(
                outgoing, self.stack.currentWidget().grab(), "back"
            )
            return
        if self._layer_below is not None:
            self._return_to_layer()
            return
        self.close_popup()

    def _return_to_layer(self):
        below = self._layer_below
        if below is None:
            self.close_popup()
            return
        self._layer_below = None
        self.dashboard._input_guard.acquire("popup_page")
        self._back_arrow_animation.stop()
        self._reset_back_arrow()
        below.setWindowOpacity(1.0)
        below.show()
        below.raise_()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.PopupFocusReason)
        start = self.panel.pos()
        animation = QPropertyAnimation(self.panel, b"pos", self)
        animation.setDuration(200)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.setStartValue(start)
        animation.setEndValue(QPoint(-self.panel.width(), start.y()))
        animation.finished.connect(lambda: self._finish_return_to_layer(below))
        self._return_animation = animation
        animation.start()

    def _finish_return_to_layer(self, below):
        self._return_animation = None
        self.hide()
        host = self.dashboard
        if getattr(host, "_popup_layer", None) is self:
            host._popup_layer = below
        below._layer_above = None
        below.setWindowOpacity(1.0)
        below.raise_()
        below.activateWindow()
        below.setFocus(Qt.FocusReason.PopupFocusReason)
        host._input_guard.release("popup_page")
        self.deleteLater()

    def _animate_back_arrow(self):
        self._back_arrow_animation.stop()
        self._reset_back_arrow()
        self._back_arrow_animation.setStartValue(0.0)
        arrow_width = QFontMetrics(self.back_button._arrow_font).horizontalAdvance("\uE72B")
        slide_out = self.back_button._arrow_left_padding + 1.5 * arrow_width
        self._back_arrow_animation.setKeyValueAt(
            0.4, min(float(self.back_button.width()), slide_out)
        )
        self._back_arrow_animation.setEndValue(float(self.back_button.width()))
        self._back_arrow_animation.start()

    def _reset_back_arrow(self):
        # 循环一周后归零，避免按钮变宽或变窄时仍按旧宽度偏移
        self.back_button.arrowOffset = 0.0

    def _animate_page_transition(self, outgoing, incoming, direction):
        self._clear_page_transition()
        layer = PopupPageTransition(
            outgoing, incoming, direction, self.stack
        )
        layer.setGeometry(self.stack.rect())
        layer.progress = 0.0
        layer.show()
        layer.raise_()
        animation = QPropertyAnimation(layer, b"progress", self)
        animation.setDuration(220)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.finished.connect(
            lambda current=layer: self._finish_page_transition(current)
        )
        self._page_transition = layer
        self._page_transition_animation = animation
        animation.start()

    def _finish_page_transition(self, layer):
        if self._page_transition is not layer:
            return
        self._clear_page_transition()
        self.dashboard._input_guard.release("popup_page")

    def _clear_page_transition(self):
        animation = self._page_transition_animation
        if animation is not None:
            animation.stop()
            animation.deleteLater()
            self._page_transition_animation = None
        layer = self._page_transition
        if layer is not None:
            layer.hide()
            layer.deleteLater()
            self._page_transition = None

    def close_popup(self):
        if self._closing_popup:
            return
        self._closing_popup = True
        self._back_arrow_animation.stop()
        self._reset_back_arrow()
        self.dashboard._input_guard.acquire("popup_close")
        self.back_button.set_closing()
        self._shade_animation.stop()
        self._shade_animation.setDuration(self._close_animation.duration())
        self._shade_animation.setStartValue(self.shadeOpacity)
        self._shade_animation.setEndValue(0.0)
        self._shade_animation.start()
        start = self.panel.pos()
        self._close_animation.setStartValue(start)
        self._close_animation.setEndValue(
            QPoint(-self.panel.width(), start.y())
        )
        self._close_animation.start()

    def _finish_close(self):
        self._shade_animation.stop()
        self.hide()
        self.dashboard._input_guard.release("popup_open")
        self.dashboard._input_guard.release("popup_page")
        self.dashboard._input_guard.release("popup_close")
        self.closed.emit()
        self.deleteLater()

    def closeEvent(self, event):
        event.ignore()
        self.close_popup()

    def keyPressEvent(self, event):
        if self._screen and event.key() == Qt.Key.Key_Escape:
            self.go_back()
            return
        super().keyPressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_contents()

    def _position_contents(self):
        if not hasattr(self, "panel"):
            return
        self.setGeometry(self._screen.geometry() if self._screen else self.dashboard.rect())
        if self._closing_popup:
            return
        width, height = self._pages[-1][2] if self._pages else (None, None)
        width = min(max(360, width or round(self.width() * 0.86)), max(1, self.width() - 48))
        height = min(max(280, height or round(self.height() * 0.84)), max(1, self.height() - 48))
        self.panel.setGeometry(
            (self.width() - width) // 2,
            (self.height() - height) // 2,
            width,
            height,
        )

    def paintEvent(self, _event):
        if self._fullscreen:
            return
        painter = QPainter(self)
        shade = QColor(95, 95, 95, round(150 * self._shade_opacity))
        painter.fillRect(self.rect(), shade)
        painter.end()
