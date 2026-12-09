# Homework Manager
# Copyright (C) 2026 AUimpostor <auimpostor@outlook.com>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.

import time

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QElapsedTimer,
    QEvent,
    QObject,
    QParallelAnimationGroup,
    QPauseAnimation,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSequentialAnimationGroup,
    QTimer,
    Qt,
    Signal,
)
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QAbstractButton, QApplication, QGraphicsEffect, QWidget

from dashboard.constants import CLICK_DEBOUNCE_MS


class _ClickDebouncer(QObject):
    """短时间内忽略对同一按钮的重复点击，避免双击或按钮将消失时的重复操作"""

    def __init__(self, application):
        super().__init__(application)
        self._last_button = None
        self._last_time = 0.0
        application.installEventFilter(self)

    def eventFilter(self, watched, event):
        event_type = event.type()
        if event_type == QEvent.Type.MouseButtonDblClick:
            # QWidget 默认把双击转成按下，按钮会因此触发两次；直接吞掉整个双击
            if self._resolve_button(watched) is not None:
                return True
        elif event_type == QEvent.Type.MouseButtonPress:
            button = self._resolve_button(watched)
            if button is not None:
                now = time.monotonic()
                if (
                    button is self._last_button
                    and (now - self._last_time) * 1000 < CLICK_DEBOUNCE_MS
                ):
                    return True
                self._last_button = button
                self._last_time = now
        return super().eventFilter(watched, event)

    @staticmethod
    def _resolve_button(watched):
        widget = watched if isinstance(watched, QWidget) else None
        while widget is not None:
            if isinstance(widget, QAbstractButton):
                return widget
            widget = widget.parentWidget()
        return None


class PressScaleEffect(QGraphicsEffect):
    def __init__(self):
        super().__init__()
        self._press_scale = 1.0

    @Property(float)
    def pressScale(self):
        return self._press_scale

    @pressScale.setter
    def pressScale(self, value):
        self._press_scale = value
        self.update()

    def draw(self, painter):
        offset = QPoint()
        pixmap = self.sourcePixmap(Qt.CoordinateSystem.LogicalCoordinates, offset)
        center = self.boundingRect().center()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.translate(center)
        painter.scale(self._press_scale, self._press_scale)
        painter.translate(-center)
        painter.drawPixmap(offset, pixmap)
        painter.restore()


class PressScaleController(QObject):
    """按压反馈：鼠标靠按住时长，触屏靠最小可见时长补足"""

    MIN_VISIBLE_PRESS_MS = 90

    def __init__(self, widget):
        super().__init__(widget)
        self._effect = PressScaleEffect()
        widget.setGraphicsEffect(self._effect)
        self._effect.setEnabled(False)
        self._animation = QPropertyAnimation(self._effect, b"pressScale", self)
        self._animation.finished.connect(self._on_animation_finished)
        self._press_clock = QElapsedTimer()
        self._press_position = QPoint()
        self._pressed = False
        self._release_timer = QTimer(self)
        self._release_timer.setSingleShot(True)
        self._release_timer.timeout.connect(self._release)
        widget.installEventFilter(self)

    def _animate_to(self, scale, duration):
        self._animation.stop()
        self._effect.setEnabled(True)
        self._animation.setStartValue(self._effect.pressScale)
        self._animation.setEndValue(scale)
        self._animation.setDuration(duration)
        self._animation.start()

    def _on_animation_finished(self):
        if abs(self._effect.pressScale - 1.0) < 0.001:
            self._effect.setEnabled(False)

    def _notify_pressed(self, pressed):
        """按压态开始/结束（含最小可见时长补足后）的回调"""

    def _begin_press(self, position):
        self._release_timer.stop()
        self._press_clock.restart()
        self._press_position = position
        self._pressed = True
        self._animate_to(0.97, 30)
        self._notify_pressed(True)

    def _release(self, duration=60):
        self._pressed = False
        self._animate_to(1.0, duration)
        self._notify_pressed(False)

    def _cancel_press(self):
        self._release_timer.stop()
        self._release(30)

    def eventFilter(self, watched, event):
        event_type = event.type()
        if event_type == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.LeftButton:
                self._begin_press(event.globalPosition().toPoint())
        elif event_type == QEvent.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.LeftButton and self._pressed:
                # 触屏点击的 press/release 间隔只有几毫秒，补足到可感知时长再回弹
                remaining = self.MIN_VISIBLE_PRESS_MS - self._press_clock.elapsed()
                if remaining > 0:
                    self._pressed = False
                    self._release_timer.start(remaining)
                else:
                    self._release()
        elif event_type == QEvent.Type.MouseMove and self._pressed:
            # 触屏合成的移动不算拖动，避免手指轻微滑动就吃掉点击反馈
            real_mouse = event.source() == Qt.MouseEventSource.MouseEventNotSynthesized
            moved = (
                event.globalPosition().toPoint() - self._press_position
            ).manhattanLength()
            if real_mouse and moved >= QApplication.startDragDistance():
                # 判定为拖动/滚动，撤销这次按压反馈
                self._cancel_press()
        return super().eventFilter(watched, event)


class PageRevealOverlay(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._backdrop = QPixmap()
        self._snapshot = QPixmap()
        self._reveal_scale = 1.0
        self._reveal_opacity = 1.0
        self.hide()

    def set_images(self, backdrop, snapshot):
        self._backdrop = backdrop
        self._snapshot = snapshot
        self.update()

    def clear_images(self):
        self._backdrop = QPixmap()
        self._snapshot = QPixmap()

    @Property(float)
    def revealScale(self):
        return self._reveal_scale

    @revealScale.setter
    def revealScale(self, value):
        self._reveal_scale = value
        self.update()

    @Property(float)
    def revealOpacity(self):
        return self._reveal_opacity

    @revealOpacity.setter
    def revealOpacity(self, value):
        self._reveal_opacity = value
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        # 替换窗口像素，让快照的透明区域直接露出 DWM 背景
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(event.rect(), Qt.GlobalColor.transparent)
        if not self._backdrop.isNull():
            painter.drawPixmap(0, 0, self._backdrop)
        if self._snapshot.isNull():
            painter.end()
            return
        painter.setOpacity(self._reveal_opacity)
        center = QPointF(self.rect().center())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.translate(center)
        painter.scale(self._reveal_scale, self._reveal_scale)
        painter.translate(-center)
        painter.drawPixmap(0, 0, self._snapshot)
        painter.end()


class InputGuard(QWidget):
    """短时覆盖窗口的透明遮罩，只负责吞掉鼠标误触，不绘制任何内容"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hide()

    def paintEvent(self, event):
        pass


class CloseSnapshot(QWidget):
    SCALE_DURATION = 60
    SCALE_RATIO = 0.8
    FADE_DELAY = 30
    FADE_DURATION = 120
    PRESENT_DELAY = 16
    finished = Signal()
    presented = Signal()

    def __init__(self, pixmap, geometry):
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._pixmap = pixmap
        self._progress = 0.0
        self._opacity = 1.0
        self.setGeometry(geometry)

        self._scale = QPropertyAnimation(self, b"scaleProgress", self)
        self._scale.setDuration(self.SCALE_DURATION)
        self._scale.setStartValue(0.0)
        self._scale.setEndValue(1.0)
        self._scale.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._fade = QPropertyAnimation(self, b"fadeOpacity", self)
        self._fade.setDuration(self.FADE_DURATION)
        self._fade.setStartValue(1.0)
        self._fade.setEndValue(0.0)
        self._fade.setEasingCurve(QEasingCurve.Type.Linear)

        # 缩放一开始就播放，渐隐延后 30ms 再开始，两段动画并行重叠
        delayed_fade = QSequentialAnimationGroup(self)
        delayed_fade.addAnimation(QPauseAnimation(self.FADE_DELAY, self))
        delayed_fade.addAnimation(self._fade)

        self._animation = QParallelAnimationGroup(self)
        self._animation.addAnimation(self._scale)
        self._animation.addAnimation(delayed_fade)
        self._animation.finished.connect(self._finish)

    def _get_scale_progress(self):
        return self._progress

    def _set_scale_progress(self, value):
        self._progress = value
        self.update()

    def _get_fade_opacity(self):
        return self._opacity

    def _set_fade_opacity(self, value):
        self._opacity = value
        self.update()

    scaleProgress = Property(float, _get_scale_progress, _set_scale_progress)
    fadeOpacity = Property(float, _get_fade_opacity, _set_fade_opacity)

    def start(self):
        self.show()
        self.raise_()
        self.repaint()
        QTimer.singleShot(self.PRESENT_DELAY, self._start_animation)

    def _start_animation(self):
        if not self.isVisible():
            return
        self.presented.emit()
        self._animation.start()

    def _finish(self):
        self.hide()
        self.finished.emit()
        self.deleteLater()

    def paintEvent(self, _event):
        ratio = 1.0 - (1.0 - self.SCALE_RATIO) * self._progress
        width = self.width() * ratio
        height = self.height() * ratio
        # 以控件中心为基准居中，中心始终不动
        target = QRectF(
            (self.width() - width) / 2,
            (self.height() - height) / 2,
            width,
            height,
        )
        painter = QPainter(self)
        painter.setOpacity(self._opacity)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawPixmap(target, self._pixmap, QRectF(self._pixmap.rect()))
        painter.end()
