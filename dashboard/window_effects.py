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

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QEvent,
    QObject,
    QParallelAnimationGroup,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QTimer,
    QVariantAnimation,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QGraphicsEffect, QWidget

from dashboard.theme import ACCENT, theme_color


def restart_animation(animation, current, target, *, duration=None, full_duration=None):
    """从当前值重新播放，指定全程时长时按剩余进度折算"""
    animation.stop()
    if full_duration is not None:
        remaining = abs(target - current)
        if not remaining:
            return
        duration = max(1, round(full_duration * remaining))
    if duration is not None:
        animation.setDuration(duration)
    animation.setStartValue(current)
    animation.setEndValue(target)
    animation.start()


def animate_press_color(animation, progress, pressed):
    restart_animation(animation, progress, 1.0 if pressed else 0.0, duration=20 if pressed else 80)


class PressScaleEffect(QGraphicsEffect):
    painted = Signal()

    def __init__(self):
        super().__init__()
        self._press_scale = 1.0
        self.capture = None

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
        if self.capture is not None:
            self.capture(pixmap, offset)
            return
        center = self.boundingRect().center()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.translate(center)
        painter.scale(self._press_scale, self._press_scale)
        painter.translate(-center)
        painter.drawPixmap(offset, pixmap)
        painter.restore()
        self.painted.emit()


class PressScaleController(QObject):
    """按下时缩小，松开时回弹"""

    def __init__(self, widget, *, pressed_scale=0.97, pressed_callback=None, hold_ms=0):
        super().__init__(widget)
        self._pressed_scale = pressed_scale
        self._pressed_callback = pressed_callback
        self._effect = PressScaleEffect()
        widget.setGraphicsEffect(self._effect)
        self._effect.setEnabled(False)
        self._animation = QPropertyAnimation(self._effect, b"pressScale", self)
        self._animation.finished.connect(self._on_animation_finished)
        self._hold = QTimer(self)
        self._hold.setSingleShot(True)
        self._hold.setInterval(hold_ms)
        self._hold.timeout.connect(self._finish_hold)
        self._awaiting_paint = False
        if hold_ms:
            self._effect.painted.connect(self._on_painted)
        self._press_position = QPoint()
        self._pressed = False
        widget.installEventFilter(self)

    def _animate_to(self, scale, duration):
        self._animation.stop()
        self._effect.setEnabled(True)
        self._animation.setStartValue(self._effect.pressScale)
        self._animation.setEndValue(scale)
        self._animation.setDuration(duration)
        self._animation.start()

    def _on_animation_finished(self):
        if self._animation.endValue() == 1.0:
            self._effect.setEnabled(False)
        elif self._hold.interval():
            self._awaiting_paint = True
            self._effect.update()
        elif not self._pressed:
            self._start_rebound()

    def _on_painted(self):
        if self._awaiting_paint:
            self._awaiting_paint = False
            self._hold.start()

    def _finish_hold(self):
        if not self._pressed:
            self._start_rebound()

    def _notify_pressed(self, pressed):
        if self._pressed_callback is not None:
            self._pressed_callback(pressed)

    def _begin_press(self, position):
        self._awaiting_paint = False
        self._hold.stop()
        self._press_position = position
        self._pressed = True
        self._notify_pressed(True)
        self._animate_to(self._pressed_scale, 30)

    def _start_rebound(self, duration=60):
        self._awaiting_paint = False
        self._hold.stop()
        self._animate_to(1.0, duration)
        self._notify_pressed(False)

    @staticmethod
    def ensure_press_visible(animation):
        # 同一帧内按下并松开时，让 clicked 中的转场快照也能捕获按压态
        if animation.state() == QPropertyAnimation.State.Running and animation.currentTime() == 0:
            animation.setCurrentTime(animation.duration() // 2)

    def _release(self):
        self._pressed = False
        # 快速松开时只推迟回弹，按下动画结束后再恢复缩放和颜色
        if self._animation.state() == QPropertyAnimation.State.Running:
            self.ensure_press_visible(self._animation)
        elif not self._awaiting_paint and not self._hold.isActive():
            self._start_rebound()

    def _cancel_press(self):
        self._pressed = False
        self._start_rebound(30)

    def eventFilter(self, watched, event):
        event_type = event.type()
        if event_type in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            if watched.isEnabled() and event.button() == Qt.MouseButton.LeftButton:
                self._begin_press(event.globalPosition().toPoint())
        elif event_type == QEvent.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.LeftButton and self._pressed:
                self._release()
        elif (event_type == QEvent.Type.Hide and watched.graphicsEffect() is self._effect
              and self._hold.interval() and self._effect.isEnabled()):
            # 页面隐藏后不会再绘制，清掉等待状态，避免返回时重播
            self._cancel_press()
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


def _page_curve(x1, y1, x2, y2):
    curve = QEasingCurve(QEasingCurve.Type.BezierSpline)
    curve.addCubicBezierSegment(QPointF(x1, y1), QPointF(x2, y2), QPointF(1, 1))
    return curve


class PageRevealOverlay(QWidget):
    FADE_IN_MS = 200
    # 根据 60 FPS 录屏中的侧栏边缘和亮度分别拟合
    SCALE_IN = _page_curve(0.06, 0.92, 0.34, 0.92)
    FADE_IN = _page_curve(0.04, 0.90, 0.52, 0.91)
    SCALE_OUT = QEasingCurve(QEasingCurve.Type.OutCubic)
    FADE_OUT = _page_curve(0.3, 0, 0.7, 1)

    def __init__(self, parent=None, *, background=Qt.GlobalColor.white):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._backdrop = QPixmap()
        self._snapshot = QPixmap()
        self._background = background
        self._press_layers = []
        self.animation = QVariantAnimation(self)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.valueChanged.connect(self.update)
        self.hide()

    def capture_outgoing(self, page, capture):
        # 只在旧页面截图时分离按钮，原控件隐藏后由转场层继续绘制
        self._press_layers.clear()
        effects = []
        try:
            for controller in page.findChildren(PressScaleController):
                effect = controller._effect
                button = controller.parent()
                if (button.graphicsEffect() is not effect or not effect.isEnabled()
                        or not button.isVisibleTo(page)):
                    continue
                origin = button.mapTo(page, QPoint())
                clip = button.visibleRegion().translated(origin)
                if clip.isEmpty():
                    continue
                def save(pixmap, offset, pos=origin, region=clip, ctrl=controller):
                    self._press_layers.append((
                        pixmap, pos + offset, region, ctrl._effect.pressScale, ctrl._pressed_scale
                    ))
                effect.capture = save
                effects.append(effect)
            return capture(page)
        finally:
            for effect in effects:
                effect.capture = None

    def play(self, backdrop, snapshot, *, entering, fade_only=False, loading=False):
        self.animation.stop()
        QApplication.instance().removeEventFilter(self)
        self._backdrop = backdrop
        self._snapshot = snapshot
        self._fade_only = fade_only
        self._loading = loading
        # 返回时交换两页的缩放端点，仍按原来的缓出曲线播放
        self._in_start, self._out_end = (0.95, 1.02) if entering else (1.02, 0.95)
        # 骨架页淡入后立即构建内容，不等待完整的缩放尾段
        duration = 500 if entering else 450
        self.animation.setDuration(self.FADE_IN_MS if loading or fade_only else duration)
        self.show()
        self.raise_()
        self.animation.start()
        self.update()

    def allow_interruption(self):
        if not self._loading and not self.isHidden():
            QApplication.instance().installEventFilter(self)

    def eventFilter(self, watched, event):
        # 在输入送达真实控件前撤下快照，保留触发收尾的这次操作
        if event.type() in (
            QEvent.Type.MouseButtonPress, QEvent.Type.Wheel, QEvent.Type.KeyPress,
            QEvent.Type.TouchBegin, QEvent.Type.ShortcutOverride, QEvent.Type.ContextMenu,
        ) and isinstance(watched, QWidget) and watched.window() is self.window():
            self.animation.setCurrentTime(self.animation.duration())
        return False

    def clear_images(self):
        QApplication.instance().removeEventFilter(self)
        self._press_layers.clear()
        self._backdrop = QPixmap()
        self._snapshot = QPixmap()

    def _scale_about_center(self, painter, scale):
        center = QRectF(self.rect()).center()
        painter.translate(center)
        painter.scale(scale, scale)
        painter.translate(-center)

    def paintEvent(self, event):
        if self._snapshot.isNull():
            return
        elapsed = self.animation.currentTime()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        # 在主题底色上交替绘制，Source 让半透明侧栏最终仍能露出 DWM 背景
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(event.rect(), self._background)
        if self._fade_only:
            painter.drawPixmap(0, 0, self._backdrop)
        elif elapsed < 80:
            painter.save()
            progress = self.SCALE_OUT.valueForProgress(elapsed / 100)
            self._scale_about_center(painter, 1 + (self._out_end - 1) * progress)
            painter.setOpacity(1 - self.FADE_OUT.valueForProgress(elapsed / 80))
            painter.drawPixmap(0, 0, self._backdrop)
            self._draw_press_layers(painter, elapsed)
            painter.restore()
        if not self._fade_only:
            progress = self.SCALE_IN.valueForProgress(elapsed / self.animation.duration())
            self._scale_about_center(painter, 1 + (self._in_start - 1) * (1 - progress))
        painter.setOpacity(self.FADE_IN.valueForProgress(min(1, elapsed / self.FADE_IN_MS)))
        painter.drawPixmap(0, 0, self._snapshot)
        painter.end()

    def _draw_press_layers(self, painter, elapsed):
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        for image, pos, clip, start, peak in self._press_layers:
            scale = start + (peak - start) * min(1.0, elapsed / 30)
            scale += (1.0 - peak) * min(1.0, max(0, elapsed - 60) / 60)
            painter.save()
            painter.setClipRegion(clip)
            center = QRectF(QPointF(pos), image.deviceIndependentSize()).center()
            painter.translate(center)
            painter.scale(scale, scale)
            painter.translate(-center)
            painter.drawPixmap(pos, image)
            painter.restore()


class InputGuard(QWidget):
    """在指定时段屏蔽仪表盘及其子控件的输入"""

    released = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._locks = set()
        QApplication.instance().installEventFilter(self)
        self.hide()

    def acquire(self, reason):
        self._locks.add(reason)
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()

    def release(self, reason):
        self._locks.discard(reason)
        if not self._locks and not self.isHidden():
            self.hide()
            self.released.emit()

    @staticmethod
    def pending_transition(widget):
        """返回当前遮挡控件的转场结束信号，输入解锁可能早于快照撤下"""
        owner = widget.parentWidget()
        while owner is not None:
            overlay = getattr(owner, "_reveal_overlay", None)
            if isinstance(overlay, PageRevealOverlay) and overlay.animation.state() == QVariantAnimation.State.Running:
                return overlay.animation.finished
            guard = getattr(owner, "_input_guard", None)
            if isinstance(guard, InputGuard) and guard._locks:
                return guard.released
            owner = owner.parentWidget()
        return None

    def eventFilter(self, watched, event):
        if self._locks:
            dashboard = self.parentWidget()
            owner = watched
            while owner is not None and owner is not dashboard:
                owner = owner.parent()
            if owner is dashboard:
                if event.type() in (
                    QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
                    QEvent.Type.MouseButtonDblClick, QEvent.Type.MouseMove,
                    QEvent.Type.Wheel, QEvent.Type.KeyPress, QEvent.Type.KeyRelease,
                    QEvent.Type.Shortcut, QEvent.Type.ShortcutOverride,
                    QEvent.Type.TouchBegin, QEvent.Type.TouchUpdate,
                    QEvent.Type.TouchEnd, QEvent.Type.ContextMenu,
                    QEvent.Type.InputMethod,
                ):
                    return True
        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        pass


class ResizeSnapshot(QWidget):
    """在固定画布内重绘窗口外框与两端内容，避免逐帧调整主窗口布局

    外框按强缓出曲线在两端矩形间缩放，范围内始终垫着主题底色，不会透出桌面
    旧内容轻微放大淡出，新内容从略小处淡入落定，不拉伸文字也避免两态长时间重叠
    最大化与还原共用同一套时间轴，还原略快
    """

    MAXIMIZE_DURATION = 300
    RESTORE_DURATION = 260
    MORPH_EASE = _page_curve(0.23, 1, 0.32, 1)
    DISSOLVE_EASE = _page_curve(0.3, 0, 0.7, 1)
    REVEAL_EASE = _page_curve(0.04, 0.90, 0.52, 0.91)
    OUTGOING_SCALE = 1.02
    INCOMING_SCALE = 0.985
    OUTGOING_END = 0.34
    REVEAL_START = 0.04
    REVEAL_END = 0.50

    def __init__(self, window):
        super().__init__(
            window, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._surface = QColor(theme_color("#ffffff"))
        self._source = window.grab()
        self._target = None
        self._start = QRect(window.geometry())
        self._start_shell = self._shell_rect(window)
        self._end = QRect()
        self._end_shell = QRect()
        # 首次显示前就覆盖两端区域，避免主窗口透明后再扩展快照窗口
        predicted = window.normalGeometry() if window.isMaximized() else window.screen().availableGeometry()
        bounds = self._start.united(predicted)
        self.setGeometry(bounds)
        self._local_start = self._local_rect(self._start, bounds)
        self._local_start_shell = self._local_rect(self._start_shell, bounds)
        self._local_end = QRectF()
        self._local_end_shell = QRectF()
        maximizing = not window.isMaximized()
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(
            self.MAXIMIZE_DURATION if maximizing else self.RESTORE_DURATION
        )
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.animation.valueChanged.connect(lambda _: self.update())

    def stop(self):
        self.animation.stop()

    @staticmethod
    def _shell_rect(window):
        rect = QRect(window.geometry())
        margins = window.contentsMargins()
        return rect.adjusted(
            margins.left(), margins.top(), -margins.right(), -margins.bottom()
        )

    @staticmethod
    def _local_rect(rect, bounds):
        return QRectF(rect.translated(-bounds.topLeft()))

    @staticmethod
    def _lerp_rect(start, end, progress):
        return QRectF(
            start.x() + (end.x() - start.x()) * progress,
            start.y() + (end.y() - start.y()) * progress,
            start.width() + (end.width() - start.width()) * progress,
            start.height() + (end.height() - start.height()) * progress,
        )

    @staticmethod
    def _snap_rect(rect):
        left = round(rect.left())
        top = round(rect.top())
        right = round(rect.right())
        bottom = round(rect.bottom())
        return QRect(left, top, max(0, right - left), max(0, bottom - top))

    @staticmethod
    def _segment(progress, start, end):
        if progress <= start:
            return 0.0
        if progress >= end:
            return 1.0
        return (progress - start) / (end - start)

    def transition_to(self, window):
        self._end = QRect(window.geometry())
        self._end_shell = self._shell_rect(window)
        self._target = window.grab()
        bounds = self.geometry().united(self._end)
        if bounds != self.geometry():
            self.setGeometry(bounds)
        self._local_start = self._local_rect(self._start, bounds)
        self._local_start_shell = self._local_rect(self._start_shell, bounds)
        self._local_end = self._local_rect(self._end, bounds)
        self._local_end_shell = self._local_rect(self._end_shell, bounds)
        self.update()
        self.animation.start()

    def _draw_content(self, painter, pixmap, rect, opacity, scale):
        if opacity <= 0.0:
            return
        painter.setOpacity(opacity)
        if abs(scale - 1.0) < 1e-4:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            painter.drawPixmap(rect.topLeft().toPoint(), pixmap)
            return
        width = rect.width() * scale
        height = rect.height() * scale
        center = rect.center()
        target = QRectF(
            center.x() - width / 2.0,
            center.y() - height / 2.0,
            width,
            height,
        )
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawPixmap(target, pixmap, QRectF(pixmap.rect()))

    def _border_thickness(self):
        ratio = self.devicePixelRatioF()
        return 1.0 / ratio if ratio > 0 else 1.0

    def _paint_border(self, painter, rect):
        if rect.width() <= 0 or rect.height() <= 0:
            return
        thickness = self._border_thickness()
        color = QColor(ACCENT)
        x = float(rect.x())
        y = float(rect.y())
        width = float(rect.width())
        height = float(rect.height())
        painter.setOpacity(1.0)
        painter.fillRect(QRectF(x, y, width, thickness), color)
        painter.fillRect(QRectF(x, y + height - thickness, width, thickness), color)
        painter.fillRect(QRectF(x, y + thickness, thickness, height - 2 * thickness), color)
        painter.fillRect(
            QRectF(x + width - thickness, y + thickness, thickness, height - 2 * thickness),
            color,
        )

    def _paint_transition(self, painter, sheet, progress):
        painter.save()
        painter.setClipRect(sheet)
        painter.fillRect(sheet, self._surface)
        outgoing_time = self._segment(progress, 0.0, self.OUTGOING_END)
        outgoing_alpha = 1.0 - self.DISSOLVE_EASE.valueForProgress(outgoing_time)
        outgoing_scale = 1.0 + (self.OUTGOING_SCALE - 1.0) * outgoing_time
        if outgoing_alpha > 0.0:
            # 旧内容只留在原窗口内部，去掉快照自带的描边，避免与外框描边重影
            thickness = self._border_thickness()
            painter.save()
            painter.setClipRect(
                self._local_start_shell.adjusted(thickness, thickness, -thickness, -thickness),
                Qt.ClipOperation.IntersectClip,
            )
            self._draw_content(
                painter, self._source, self._local_start, outgoing_alpha, outgoing_scale
            )
            painter.restore()
        reveal = self.REVEAL_EASE.valueForProgress(
            self._segment(progress, self.REVEAL_START, self.REVEAL_END)
        )
        incoming_scale = self.INCOMING_SCALE + (
            1.0 - self.INCOMING_SCALE
        ) * reveal
        self._draw_content(
            painter, self._target, self._local_end, reveal, incoming_scale
        )
        painter.restore()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        if self._target is None or self._end.isEmpty():
            bounds = self.geometry()
            origin = self._start.translated(-bounds.topLeft())
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            painter.drawPixmap(origin.topLeft(), self._source)
            self._paint_border(painter, self._start_shell.translated(-bounds.topLeft()))
            painter.end()
            return
        duration = max(1, self.animation.duration())
        progress = min(1.0, max(0.0, self.animation.currentTime() / duration))
        morph = self.MORPH_EASE.valueForProgress(progress)
        sheet = self._snap_rect(self._lerp_rect(self._local_start, self._local_end, morph))
        border = self._snap_rect(self._lerp_rect(
            self._local_start_shell, self._local_end_shell, morph
        ))
        if not sheet.isEmpty():
            self._paint_transition(painter, sheet, progress)
        self._paint_border(painter, border)
        painter.end()


def minimize_slide(window):
    """按任务栏所在边缘计算最小化快照的位移向量，距离随窗口尺寸变化"""
    screen = window.screen() or QApplication.primaryScreen()
    if screen is None:
        return QPointF(0.0, 80.0)
    geometry = window.geometry()
    direction = None
    # 先看窗口所在屏幕，再看主屏，覆盖副屏没有任务栏的情况
    for candidate in (screen, QApplication.primaryScreen()):
        if candidate is None:
            continue
        available = candidate.availableGeometry()
        full = candidate.geometry()
        if available.bottom() < full.bottom():
            direction = QPointF(0.0, 1.0)
        elif available.top() > full.top():
            direction = QPointF(0.0, -1.0)
        elif available.left() > full.left():
            direction = QPointF(-1.0, 0.0)
        elif available.right() < full.right():
            direction = QPointF(1.0, 0.0)
        if direction is not None:
            break
    if direction is None:
        # 任务栏自动隐藏时朝最近的屏幕边缘
        full = screen.geometry()
        center = geometry.center()
        edges = (
            (center.y() - full.top(), QPointF(0.0, -1.0)),
            (full.bottom() - center.y(), QPointF(0.0, 1.0)),
            (center.x() - full.left(), QPointF(-1.0, 0.0)),
            (full.right() - center.x(), QPointF(1.0, 0.0)),
        )
        direction = min(edges, key=lambda item: item[0])[1]
    extent = geometry.height() if direction.y() else geometry.width()
    distance = max(72, round(extent * 0.16))
    return direction * distance


class CloseSnapshot(QWidget):
    SLIDE_DURATION = 150
    SCALE_DURATION = 180
    SCALE_RATIO = 0.96
    SLIDE_SCALE_RATIO = 0.93
    SLIDE_FADE_START = 0.18
    FADE_DURATION = 180
    PRESENT_DELAY = 16
    SLIDE_EASE = QEasingCurve(QEasingCurve.Type.OutCubic)
    FADE_EASE_IN = QEasingCurve(QEasingCurve.Type.Linear)
    finished = Signal()
    presented = Signal()

    def __init__(self, pixmap, geometry, *, slide=QPointF(0.0, 0.0), restoring=False):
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
        self._slide = QPointF(slide)
        self._sliding = not self._slide.isNull()
        self._restoring = bool(restoring and self._sliding)
        self._offset = QPointF(0.0, 0.0)
        self._base = QRectF()
        self._scale = None
        self._fade = None

        if self._sliding:
            # 固定画布覆盖起点和终点，位移只靠重绘，不逐帧移动顶层窗口
            bounds = geometry.united(geometry.translated(self._slide.toPoint()))
            self.setGeometry(bounds)
            self._base = QRectF(geometry.translated(-bounds.topLeft()))
            if self._restoring:
                self._progress = 1.0
                self._offset = QPointF(self._slide)
            self._animation = QVariantAnimation(self)
            self._animation.setDuration(self.SLIDE_DURATION)
            self._animation.setStartValue(0.0)
            self._animation.setEndValue(1.0)
            self._animation.valueChanged.connect(self._on_slide_progress)
            self._animation.finished.connect(self._finish)
        else:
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
            self._fade.setEasingCurve(QEasingCurve.Type.InQuad)
            self._animation = QParallelAnimationGroup(self)
            self._animation.addAnimation(self._scale)
            self._animation.addAnimation(self._fade)
            self._animation.finished.connect(self._finish)

    def _on_slide_progress(self, progress):
        eased = self.SLIDE_EASE.valueForProgress(progress)
        if self._restoring:
            # 恢复时不从全透明起步，避免窗口先消失数帧再淡入
            self._offset = self._slide * (1.0 - eased)
            self._progress = 1.0 - eased
            self._opacity = 1.0
        else:
            self._offset = self._slide * eased
            self._progress = eased
            if progress <= self.SLIDE_FADE_START:
                self._opacity = 1.0
            else:
                fade = (progress - self.SLIDE_FADE_START) / (1.0 - self.SLIDE_FADE_START)
                self._opacity = 1.0 - self.FADE_EASE_IN.valueForProgress(fade)
        self.update()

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
        if self._restoring:
            # 主窗口此时已经透明，无需等待快照上屏再开动画
            self._start_animation()
        else:
            QTimer.singleShot(self.PRESENT_DELAY, self._start_animation)

    def _start_animation(self):
        if not self.isVisible():
            return
        self.presented.emit()
        self._animation.start()

    def stop(self):
        self._animation.stop()

    def _finish(self):
        # 先通知宿主完成交接，再隐藏快照，避免两者之间出现空帧
        self.finished.emit()
        self.hide()
        self.deleteLater()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setOpacity(self._opacity)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        if self._sliding:
            rect = self._base.translated(self._offset)
            ratio = 1.0 - (1.0 - self.SLIDE_SCALE_RATIO) * self._progress
            width = rect.width() * ratio
            height = rect.height() * ratio
            # 以底边中点为基准收拢，快照朝任务栏方向缩进
            target = QRectF(
                rect.center().x() - width / 2.0,
                rect.bottom() - height,
                width,
                height,
            )
        else:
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
        painter.drawPixmap(target, self._pixmap, QRectF(self._pixmap.rect()))
        painter.end()
