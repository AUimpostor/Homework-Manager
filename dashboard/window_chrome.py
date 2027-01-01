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

import ctypes

from PySide6.QtCore import (
    Property, QEasingCurve, QEvent, QObject, QPoint, QPointF, QPropertyAnimation, QRect, Qt, QTimer,
)
from PySide6.QtGui import QColor, QCursor, QFont, QPainter, QRegion
from PySide6.QtWidgets import QApplication, QHBoxLayout, QPushButton, QWidget

from dashboard.widgets.text import MarkdownLabel
from dashboard.constants import (
    ACCENT,
    CAPTION_BUTTON_WIDTH,
    CAPTION_HEIGHT,
    RESIZE_HIT_WIDTH,
)
from dashboard.theme import DARK_MODE, theme_color
from dashboard.widgets.painting import _paint_pixel_border, paint_radial_reveal, pixel_fill_rect
from dashboard.window_effects import CloseSnapshot, ResizeSnapshot, minimize_slide


class CaptionButton(QPushButton):
    """标题栏按钮，返回按钮悬停与按下时从中心晕染底色"""

    HOVER_DURATION = 100
    PRESS_DURATION = 50

    def __init__(self, glyph, object_name, parent=None):
        super().__init__(glyph, parent)
        self.setObjectName(object_name)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._ripple = object_name not in ("captionButton", "captionClose")
        self._hovered = False
        self._reveal_progress = 0.0
        if self._ripple:
            self._reveal_animation = QPropertyAnimation(self, b"revealProgress", self)
            self._reveal_animation.setEasingCurve(QEasingCurve.Type.Linear)
            self.pressed.connect(lambda: self._sync_state(self.PRESS_DURATION))
            self.released.connect(lambda: self._sync_state(self.PRESS_DURATION))

    def apply_scale(self, scale, height):
        self.setFixedSize(max(1, round(CAPTION_BUTTON_WIDTH * scale)), height)
        font = QFont("Segoe MDL2 Assets")
        font.setPixelSize(max(8, round(10 * scale)))
        self.setFont(font)

    def set_glyph(self, glyph):
        self.setText(glyph)
        self.update()

    @Property(float)
    def revealProgress(self):
        return self._reveal_progress

    @revealProgress.setter
    def revealProgress(self, value):
        self._reveal_progress = value
        self.update()

    def enterEvent(self, event):
        if self._ripple:
            self._hovered = True
            self._sync_state(self.HOVER_DURATION)
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self._ripple:
            self._hovered = False
            self._sync_state(self.HOVER_DURATION)
        super().leaveEvent(event)

    @staticmethod
    def _run_animation(animation, current, target, duration):
        animation.stop()
        remaining = abs(target - current)
        if remaining <= 0.0:
            return
        animation.setDuration(max(1, round(duration * remaining)))
        animation.setStartValue(current)
        animation.setEndValue(target)
        animation.start()

    def _sync_state(self, duration):
        active = self._hovered or self.isDown()
        self._run_animation(
            self._reveal_animation, self._reveal_progress,
            1.0 if active else 0.0, duration,
        )

    def paintEvent(self, event):
        if not self._ripple:
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        progress = min(1.0, max(0.0, self._reveal_progress))
        paint_radial_reveal(
            painter, pixel_fill_rect(self),
            QPointF(self.width() / 2.0, self.height() / 2.0),
            QColor(theme_color("#315e7d")), progress,
        )
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setFont(self.font())
        glyph = self.text()
        idle_text = QColor(theme_color("#1c1b20"))
        active_text = QColor("#ffffff" if not DARK_MODE else "#17272a")
        if progress < 1.0:
            painter.setOpacity(1.0 - progress)
            painter.setPen(idle_text)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, glyph)
        if progress > 0.0:
            painter.setOpacity(progress)
            painter.setPen(active_text)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, glyph)
        painter.end()


class TitleBar(QWidget):
    """自绘标题栏：承载标题和最小化/最大化/关闭按钮"""

    def __init__(self, window, parent=None):
        super().__init__(parent or window)
        self.setObjectName("titleBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._window = window
        self._settings_mode = False

        self._title = MarkdownLabel("仪表盘")
        self._title.setObjectName("captionTitle")
        self._title.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self._title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self._leading_area = QWidget()
        self._leading_area.setObjectName("titleBarLeading")
        self._leading_layout = QHBoxLayout(self._leading_area)
        self._leading_layout.setContentsMargins(0, 0, 0, 0)
        self._leading_layout.setSpacing(0)
        self._back = CaptionButton("\uE72B", "settingsBackCaption")
        self._back.clicked.connect(self._window._navigate_back)
        self._back.hide()
        self._leading_layout.addWidget(self._back)
        self._leading_layout.addWidget(self._title, 0, Qt.AlignmentFlag.AlignVCenter)
        self._caption_title_spacer = QWidget(self)
        self._caption_title_spacer.setFixedWidth(0)

        self._minimize = CaptionButton("\uE921", "captionButton")
        self._maximize = CaptionButton("\uE922", "captionButton")
        self._close = CaptionButton("\uE8BB", "captionClose")
        self._switching = False
        self._opacity_animation = QPropertyAnimation(self._window, b"windowOpacity", self)
        self._opacity_animation.setDuration(120)
        self._opacity_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._opacity_animation.finished.connect(self._finish_transition)
        self._snapshot = None
        self._minimize.clicked.connect(self._minimize_window)
        self._maximize.clicked.connect(self._toggle_maximize)
        self._close.clicked.connect(self._window.close)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._leading_area, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addStretch(1)
        layout.addWidget(self._minimize)
        layout.addWidget(self._maximize)
        layout.addWidget(self._close)
        self._layout = layout

        self.apply_scale(1.0)

    def _toggle_maximize(self):
        window = self._window
        if self._snapshot is not None or window._closing:
            return
        self._opacity_animation.stop()
        window.setWindowOpacity(1.0)
        window._begin_acrylic_fallback()
        snapshot = ResizeSnapshot(window)
        self._snapshot = snapshot
        snapshot.show()
        snapshot.repaint()
        QTimer.singleShot(16, snapshot, self._switch_state)

    def _switch_state(self):
        window = self._window
        snapshot = self._snapshot
        if snapshot is None:
            return
        window.setWindowOpacity(0.0)
        # 自己触发的状态变化不应取消这次过渡
        self._switching = True
        try:
            if window.isMaximized():
                window.showNormal()
            else:
                window.showMaximized()
        finally:
            self._switching = False
        snapshot.animation.finished.connect(self._finish_resize)
        # 窗口管理器可能在状态通知之后才提交新的客户区尺寸
        QTimer.singleShot(16, snapshot, lambda: snapshot.transition_to(window))

    def _finish_resize(self):
        # finished 可能先于最后一次异步绘制，交接前同步画完两层
        self._snapshot.repaint()
        self._window.repaint()
        self._window.setWindowOpacity(1.0)
        QTimer.singleShot(16, self._snapshot, self.cancel_state_animation)

    def cancel_state_animation(self):
        if self._switching:
            return
        self._opacity_animation.stop()
        snapshot = self._snapshot
        self._snapshot = None
        if snapshot is not None:
            if isinstance(snapshot, ResizeSnapshot):
                snapshot.animation.stop()
            else:
                # 停止动画，避免已取消的快照稍后触发 finished 回调
                snapshot.stop()
            snapshot.hide()
            snapshot.deleteLater()
        if not self._window.isMinimized():
            self._window.setWindowOpacity(1.0)
        self._finish_transition()

    def _finish_transition(self):
        self._window._acrylic_drag_timer.stop()
        self._window._restore_acrylic_after_move()

    def _minimize_window(self):
        window = self._window
        if self._snapshot is not None or window._closing:
            return
        self._opacity_animation.stop()
        window._begin_acrylic_fallback()
        snapshot = CloseSnapshot(
            window.grab(), window.geometry(),
            slide=minimize_slide(window),
        )
        self._snapshot = snapshot
        snapshot.presented.connect(lambda: window.setWindowOpacity(0.0))
        snapshot.finished.connect(self._finish_minimize)
        snapshot.start()

    def _finish_minimize(self):
        self._snapshot = None
        self._window.showMinimized()

    def animate_restore(self):
        window = self._window
        if window._closing:
            return
        previous = self._snapshot
        if previous is not None:
            # 丢弃残留快照，防止旧动画的回调改动本次恢复状态
            self._snapshot = None
            if isinstance(previous, ResizeSnapshot):
                previous.animation.stop()
            else:
                previous.stop()
            previous.hide()
            previous.deleteLater()
        window._begin_acrylic_fallback()
        snapshot = CloseSnapshot(
            window.grab(), window.geometry(),
            slide=minimize_slide(window),
            restoring=True,
        )
        self._snapshot = snapshot
        snapshot.finished.connect(self._finish_restore)
        snapshot.start()

    def _finish_restore(self):
        self._snapshot = None
        window = self._window
        if not window.isMinimized():
            # 先同步画好真实窗口再恢复不透明，随后由快照隐藏交接，避免闪出空帧
            window.repaint()
            window.setWindowOpacity(1.0)
        self._finish_transition()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self._window.windowHandle()
            if handle is not None and handle.startSystemMove():
                event.accept()
                return
            self._drag_offset = (
                event.globalPosition().toPoint()
                - self._window.frameGeometry().topLeft()
            )
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (
            getattr(self, "_drag_offset", None) is not None
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            self._window.move(
                event.globalPosition().toPoint() - self._drag_offset
            )
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._toggle_maximize()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def apply_scale(self, scale):
        height = max(24, round(CAPTION_HEIGHT * scale))
        margin_x = max(4, round(12 * scale))

        self.setFixedHeight(height)
        self._layout.setContentsMargins(0 if self._settings_mode else margin_x, 0, 0, 0)
        self._leading_layout.setSpacing(round(12 * scale))

        title_font = QFont()
        title_font.setFamilies(["Segoe UI", "Microsoft YaHei UI"])
        title_font.setPixelSize(max(9, round(12 * scale)))
        self._title.setFont(title_font)

        for button in (self._back, self._minimize, self._maximize, self._close):
            button.apply_scale(scale, height)

    def set_sidebar_width(self, width):
        # 过渡中标题留在返回按钮外侧，避免随侧栏变窄被裁切
        if self._title.parentWidget() is self._leading_area:
            self.set_settings_mode(True, width)
        progress = self._window._active_page._sidebar_width_progress
        expanded_gap = self._leading_layout.spacing()
        compact_gap = round(24 * self._window._scale)
        self._leading_area.setFixedWidth(self._back.width())
        self._caption_title_spacer.setFixedWidth(
            round(expanded_gap + (compact_gap - expanded_gap) * progress)
        )

    def set_settings_mode(self, enabled, sidebar_width=None):
        self._back.setVisible(enabled)
        if enabled:
            self._layout.setContentsMargins(0, 0, 0, 0)
            if sidebar_width is not None:
                self._leading_area.setFixedWidth(max(1, sidebar_width))
            collapsed = self._window._sidebar_collapsed or self._window._sidebar_transitioning
            if collapsed:
                self._leading_layout.removeWidget(self._title)
                self._layout.removeWidget(self._caption_title_spacer)
                self._caption_title_spacer.setFixedWidth(
                    round(24 * self._window._scale)
                )
                self._layout.insertWidget(
                    self._layout.indexOf(self._leading_area) + 1,
                    self._caption_title_spacer,
                )
                self._layout.insertWidget(
                    self._layout.indexOf(self._caption_title_spacer) + 1,
                    self._title,
                    0,
                    Qt.AlignmentFlag.AlignVCenter,
                )
            else:
                self._layout.removeWidget(self._title)
                self._layout.removeWidget(self._caption_title_spacer)
                self._title.setParent(self._leading_area)
                self._leading_layout.addWidget(
                    self._title, 0, Qt.AlignmentFlag.AlignVCenter
                )
        else:
            self._layout.removeWidget(self._title)
            self._layout.removeWidget(self._caption_title_spacer)
            self._title.setParent(self._leading_area)
            self._leading_layout.addWidget(
                self._title, 0, Qt.AlignmentFlag.AlignVCenter
            )
            self._leading_area.setMinimumWidth(0)
            self._leading_area.setMaximumWidth(16777215)
            self._layout.setContentsMargins(max(4, round(12 * self._window._scale)), 0, 0, 0)
        self._settings_mode = enabled
        self._position_overlay()

    def _position_overlay(self):
        self.setGeometry(
            0, 0, self.parentWidget().width(), self.height()
        )
        self.raise_()

    def set_maximized(self, maximized):
        self._maximize.set_glyph("\uE923" if maximized else "\uE922")


class _ResizeInputRing(QWidget):
    def __init__(self, window):
        super().__init__(
            window, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)

    def paintEvent(self, event):
        painter = QPainter(self)
        # A nonzero alpha keeps the layered window eligible for mouse input
        painter.fillRect(event.rect(), QColor(0, 0, 0, 1))
        painter.end()


class WindowResizeHandler(QObject):
    def __init__(self, window, shell):
        super().__init__(window)
        self._window = window
        self._shell = shell
        self._resize_start = None
        self._cursor_override = False
        self._input_ring = None
        if window._use_resize_input_ring:
            self._input_ring = _ResizeInputRing(window)
        window.setMouseTracking(True)
        QApplication.instance().installEventFilter(self)

    def sync_input_ring(self):
        ring = self._input_ring
        window = self._window
        if ring is None:
            return
        if (
            not window.isVisible() or window.isMinimized()
            or window.isMaximized() or window.isFullScreen() or window._closing
        ):
            ring.hide()
            return
        inner = QRect(self._shell.mapToGlobal(QPoint()), self._shell.size())
        outer = inner.adjusted(-3, -3, 3, 3)
        ring.setGeometry(outer)
        ring.setMask(QRegion(ring.rect()).subtracted(
            QRegion(inner.translated(-outer.topLeft()))
        ))
        if not ring.isVisible():
            ring.show()

    def _resize_edges(self, position):
        edges = Qt.Edges()
        # Include a small strip just outside the shell so the border is easier
        # to grab without changing the visible resize width inside the window.
        outer_extension = 3
        if not (-outer_extension <= position.x() < self._shell.width() + outer_extension and
                -outer_extension <= position.y() < self._shell.height() + outer_extension):
            return edges
        if position.x() < RESIZE_HIT_WIDTH:
            edges |= Qt.Edge.LeftEdge
        if position.x() >= self._shell.width() - RESIZE_HIT_WIDTH:
            edges |= Qt.Edge.RightEdge
        if position.y() < RESIZE_HIT_WIDTH:
            edges |= Qt.Edge.TopEdge
        if position.y() >= self._shell.height() - RESIZE_HIT_WIDTH:
            edges |= Qt.Edge.BottomEdge
        return edges

    def _is_caption_button(self, widget):
        return any(
            widget is button or button.isAncestorOf(widget)
            for button in (
                self._window._title_bar._back,
                self._window._title_bar._minimize,
                self._window._title_bar._maximize,
                self._window._title_bar._close,
            )
        )

    def _update_resize_cursor(self, edges):
        if edges in (
            Qt.Edge.LeftEdge | Qt.Edge.TopEdge,
            Qt.Edge.RightEdge | Qt.Edge.BottomEdge,
        ):
            cursor = Qt.CursorShape.SizeFDiagCursor
        elif edges in (
            Qt.Edge.RightEdge | Qt.Edge.TopEdge,
            Qt.Edge.LeftEdge | Qt.Edge.BottomEdge,
        ):
            cursor = Qt.CursorShape.SizeBDiagCursor
        elif edges & (Qt.Edge.LeftEdge | Qt.Edge.RightEdge):
            cursor = Qt.CursorShape.SizeHorCursor
        elif edges & (Qt.Edge.TopEdge | Qt.Edge.BottomEdge):
            cursor = Qt.CursorShape.SizeVerCursor
        else:
            if self._cursor_override:
                QApplication.restoreOverrideCursor()
                self._cursor_override = False
            return
        if self._cursor_override:
            QApplication.changeOverrideCursor(QCursor(cursor))
        else:
            QApplication.setOverrideCursor(QCursor(cursor))
            self._cursor_override = True

    def _resize_manually(self, position):
        edges, start_position, start_geometry = self._resize_start
        delta = position - start_position
        left, top = start_geometry.left(), start_geometry.top()
        right, bottom = start_geometry.right(), start_geometry.bottom()
        minimum_width = self._window.minimumWidth()
        minimum_height = self._window.minimumHeight()

        if edges & Qt.Edge.LeftEdge:
            left = min(left + delta.x(), right - minimum_width + 1)
        elif edges & Qt.Edge.RightEdge:
            right = max(right + delta.x(), left + minimum_width - 1)
        if edges & Qt.Edge.TopEdge:
            top = min(top + delta.y(), bottom - minimum_height + 1)
        elif edges & Qt.Edge.BottomEdge:
            bottom = max(bottom + delta.y(), top + minimum_height - 1)

        self._window.setGeometry(QRect(QPoint(left, top), QPoint(right, bottom)))

    def eventFilter(self, watched, event):
        event_type = event.type()
        if watched is self._window and self._input_ring is not None:
            if event_type == QEvent.Type.Hide:
                self._input_ring.hide()
            elif event_type in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.WindowStateChange):
                self.sync_input_ring()
        if event_type == QEvent.Type.Resize:
            if watched is self._shell:
                self.sync_input_ring()
            if watched is self._window._stack:
                self._window._position_title_bar()
            home_exit_button = getattr(self._window, "home_exit_button", None)
            if home_exit_button is not None and watched is home_exit_button.parentWidget():
                self._window._position_home_exit()
            return False

        if event_type not in (
            QEvent.Type.Leave,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonRelease,
            QEvent.Type.MouseMove,
        ):
            return False
        if watched is not self._input_ring and (
            not isinstance(watched, QWidget) or watched.window() is not self._window
        ):
            return False
        if event_type == QEvent.Type.Leave:
            if not self._resize_edges(self._shell.mapFromGlobal(QCursor.pos())):
                self._update_resize_cursor(Qt.Edges())
            return False

        position = self._shell.mapFromGlobal(event.globalPosition().toPoint())
        edges = self._resize_edges(position)
        if self._is_caption_button(watched):
            edges = Qt.Edges()
        if (
            event_type == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
            and edges
            and not (self._window.isMaximized() or self._window.isFullScreen())
        ):
            self._resize_start = (
                edges,
                event.globalPosition().toPoint(),
                self._window.frameGeometry(),
            )
            event.accept()
            return True

        if (
            event_type == QEvent.Type.MouseMove
            and self._resize_start is not None
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            self._resize_manually(event.globalPosition().toPoint())
            event.accept()
            return True

        if (
            event_type == QEvent.Type.MouseButtonRelease
            and event.button() == Qt.MouseButton.LeftButton
            and self._resize_start is not None
        ):
            self._resize_start = None
            event.accept()
            return True

        if event_type == QEvent.Type.MouseMove and self._resize_start is None:
            if self._window.isMaximized() or self._window.isFullScreen():
                self._update_resize_cursor(Qt.Edges())
            else:
                self._update_resize_cursor(edges)
        return super().eventFilter(watched, event)


class _WindowBorderOverlay(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        _paint_pixel_border(
            self, painter, QColor(ACCENT), 1, force_single_pixel=True
        )
        painter.end()


class _WindowShell(QWidget):
    """窗口外壳：自绘主题色描边，避免用底色填充而影响半透明侧边栏"""

    def __init__(self):
        super().__init__()
        self._border_overlay = _WindowBorderOverlay(self)

    def raise_border(self):
        self._border_overlay.setGeometry(self.rect())
        self._border_overlay.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.raise_border()


def _set_acrylic_backdrop(hwnd, enabled=True, gradient_color=0x66F8FBFD):
    class AccentPolicy(ctypes.Structure):
        _fields_ = [
            ("accent_state", ctypes.c_int),
            ("accent_flags", ctypes.c_int),
            ("gradient_color", ctypes.c_uint),
            ("animation_id", ctypes.c_int),
        ]

    class WindowCompositionAttributeData(ctypes.Structure):
        _fields_ = [
            ("attribute", ctypes.c_int),
            ("data", ctypes.POINTER(AccentPolicy)),
            ("size", ctypes.c_size_t),
        ]

    policy = AccentPolicy(4 if enabled else 0, 0, gradient_color, 0)
    data = WindowCompositionAttributeData(
        19, ctypes.pointer(policy), ctypes.sizeof(policy)
    )
    set_attribute = ctypes.WinDLL("user32").SetWindowCompositionAttribute
    set_attribute.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(WindowCompositionAttributeData),
    ]
    set_attribute.restype = ctypes.c_int
    return bool(
        set_attribute(ctypes.c_void_p(int(hwnd)), ctypes.byref(data))
    )
