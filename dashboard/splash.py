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

"""由已运行的 Qt 窗口或仪表盘自身显示启动画面"""

import struct
import time

from PySide6.QtCore import (
    QEasingCurve, QObject, QParallelAnimationGroup, QPoint, QPropertyAnimation,
    QRect, QRectF, QSize, QTimer, QVariantAnimation, Qt, Signal,
)
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QWidget

from appInfo import resource_dir
from config import load_storage
from dashboard.constants import MIN_DASHBOARD_WIDTH
from dashboard.resources import CONFIG_FILE
from dashboard.scaling import _target_screen, compute_ui_scale
from dashboard.theme import ACCENT
from dashboard.widgets.painting import _paint_pixel_border
from runtime import (
    close_splash_event, create_splash_event, open_splash_event, splash_mapping,
    wait_for_splash_event, SPLASH_TIMEOUT,
)


class StartupSplash(QWidget):
    ENTER_DURATION = 100
    FADE_DURATION = 150
    BACKGROUND = ACCENT
    # 淡出并隐藏后发出，通知主窗口接管前台
    faded = Signal()
    # 入场动画播放完毕后发出，供冷启动延后构造主窗口
    entered = Signal()

    def __init__(self, geometry):
        super().__init__(None)
        # SplashScreen 只是无边框弹出窗口，并非置顶窗口：主窗口 show() 激活后会
        # 压到它上面，直到淡出前重新 raise 才回去，观感就是主界面闪一下再被盖住
        # 这里显式置顶，保证接管与淡出期间启动画面始终在主窗口之上
        self.setWindowFlags(
            Qt.WindowType.SplashScreen
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._dpr = geometry["dpr"]
        # 按 UWP 启动标志与屏幕短边约 28% 的比例取尺寸
        self._icon_size = max(
            32, round(min(geometry["width"], geometry["height"]) * 0.28)
        )
        self.target_rect = QRect(
            geometry["x"], geometry["y"], geometry["width"], geometry["height"]
        )
        self.setGeometry(self.target_rect)
        self.setWindowOpacity(0.35)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self._icon = self._load_icon(resource_dir())

        self._enter = QParallelAnimationGroup(self)
        self._appear = QPropertyAnimation(self, b"windowOpacity")
        self._appear.setEndValue(1.0)
        self._zoom = QVariantAnimation()
        self._zoom.setStartValue(0.96)
        self._zoom.setEndValue(1.0)
        self._zoom.valueChanged.connect(lambda _: self.update())
        for animation in (self._zoom, self._appear):
            animation.setDuration(self.ENTER_DURATION)
            animation.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._enter.addAnimation(animation)
        self._enter.finished.connect(self.entered.emit)

        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setEndValue(0.0)
        self._fade.setDuration(self.FADE_DURATION)
        self._fade.setEasingCurve(QEasingCurve.Type.Linear)
        self._fade.finished.connect(self._finish_fade)

    def present(self):
        self.show()
        self._enter.start()

    def _load_icon(self, asset_dir):
        size = self._icon_size
        pixel = max(1, round(size * self._dpr))
        svg_path = asset_dir / "icon.svg"
        renderer = QSvgRenderer(str(svg_path))
        if renderer.isValid():
            pixmap = QPixmap(pixel, pixel)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            renderer.render(painter, QRectF(0, 0, pixel, pixel))
            painter.end()
        else:
            icon_path = asset_dir / "icon.ico"
            if not icon_path.is_file():
                return QPixmap()
            pixmap = QIcon(str(icon_path)).pixmap(QSize(pixel, pixel))
        pixmap.setDevicePixelRatio(self._dpr)
        return pixmap

    def finish(self):
        """淡出启动画面，淡出结束后销毁自身"""
        # 主窗口显示后会盖在同尺寸的启动画面上，淡出前必须重新提到最上层，
        # 否则渐变发生在被遮挡的窗口上，观感等同于瞬间消失
        if self.isVisible():
            self.raise_()
        # 提前就绪时继续放大到目标尺寸，透明度从当前值直接转入淡出
        if self._enter.state() == QParallelAnimationGroup.State.Running:
            self._enter.removeAnimation(self._appear)
            self._appear.stop()
        self._fade.setStartValue(self.windowOpacity())
        self._fade.start()

    def _finish_fade(self):
        self.hide()
        self.faded.emit()
        self.deleteLater()

    def paintEvent(self, _event):
        painter = QPainter(self)
        # 原生窗口保持最终位置和尺寸，整幅画面共用固定的缩放中心
        center = QRectF(self.rect()).center()
        ratio = self._zoom.currentValue()
        painter.translate(center)
        painter.scale(ratio, ratio)
        painter.translate(-center)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), QColor(self.BACKGROUND))
        _paint_pixel_border(
            self, painter, QColor(ACCENT), 1, force_single_pixel=True
        )
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        icon_size = self._icon_size
        center_x = self.width() / 2
        center_y = self.height() / 2

        if not self._icon.isNull():
            painter.drawPixmap(
                QRectF(
                    center_x - icon_size / 2,
                    center_y - icon_size / 2,
                    icon_size,
                    icon_size,
                ),
                self._icon,
                QRectF(self._icon.rect()),
            )
        painter.end()


def dashboard_geometry(screen=None, saved_geometry=None):
    """计算仪表盘窗口的最终位置与尺寸，供主窗口和启动画面共用"""
    screen = _target_screen() if screen is None else screen
    if screen is None:
        return None
    bounds = screen.availableGeometry()
    scale = compute_ui_scale(screen)

    edge = round(24 * scale)
    minimum_width = max(1, min(round(MIN_DASHBOARD_WIDTH * scale), bounds.width() - edge))
    minimum_height = max(1, min(round(400 * scale), bounds.height() - edge))
    max_width = max(minimum_width, bounds.width() - edge)
    max_height = max(minimum_height, bounds.height() - edge)
    if saved_geometry is None:
        saved_geometry = load_storage(CONFIG_FILE.parent / "storage.json").get(
            "dashboard_geometry"
        )
    if (
        isinstance(saved_geometry, dict)
        and all(
            type(saved_geometry.get(key)) is int
            for key in ("x", "y", "width", "height")
        )
    ):
        width = min(max_width, max(minimum_width, saved_geometry["width"]))
        height = min(max_height, max(minimum_height, saved_geometry["height"]))
        x, y = saved_geometry["x"], saved_geometry["y"]
    else:
        width = min(
            max_width,
            max(minimum_width, min(round(900 * scale), round(bounds.width() * 0.8))),
        )
        height = min(
            max_height,
            max(minimum_height, min(round(680 * scale), round(bounds.height() * 0.8))),
        )
        x = y = None

    if x is None:
        frame = QRect(0, 0, width, height)
        frame.moveCenter(bounds.center())
        x, y = frame.x(), frame.y()
    x = min(max(bounds.left(), x), max(bounds.left(), bounds.right() - width + 1))
    y = min(max(bounds.top(), y), max(bounds.top(), bounds.bottom() - height + 1))

    return {
        "scale": scale,
        "dpr": screen.devicePixelRatio(),
        "minimum_width": minimum_width,
        "minimum_height": minimum_height,
        "width": width,
        "height": height,
        "x": x,
        "y": y,
    }


_WINDOW_RECT = struct.Struct("<4i")


def hosted_geometry(token):
    """只有已完成绘制且仍在运行的宿主才持有位置映射"""
    if not token:
        return None
    try:
        with splash_mapping(token) as mapping:
            x, y, width, height = _WINDOW_RECT.unpack_from(mapping)
    except OSError:
        return None
    screen = QApplication.screenAt(QPoint(x, y))
    if screen is not None and width > 0 and height > 0:
        return dashboard_geometry(screen, dict(x=x, y=y, width=width, height=height))
    return None


class SplashHost(QObject):
    """仅在 Qt 主线程操作窗口，自动复位显示请求与每次启动的完成事件分离"""

    requested = Signal()

    def __init__(self, app, component):
        super().__init__(app)
        self.component = component
        self.window = self.mapping = self.ready = None
        self.fading = set()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.check_ready)
        self.request = create_splash_event(component)
        self.requested.connect(self.show_requested, Qt.ConnectionType.QueuedConnection)

    def show_requested(self):
        try:
            with splash_mapping(self.component) as request:
                token = request[:32].decode("ascii")
            if not all(c in "0123456789abcdef" for c in token):
                return
            event = open_splash_event(token)
            if not event or wait_for_splash_event(event):
                close_splash_event(event)
                return
            self.finish()
            self.ready = event
            geometry = dashboard_geometry()
            if geometry is None or wait_for_splash_event(event):
                self.finish()
                return
            self.window = StartupSplash(geometry)
            self.window.present()
            self.window.repaint()
            self.mapping = splash_mapping(token)
            self.mapping.write(_WINDOW_RECT.pack(*self.window.target_rect.getRect()))
            self.deadline = time.monotonic() + SPLASH_TIMEOUT
            self.timer.start(16)
        except (OSError, ValueError):
            self.finish()

    def check_ready(self):
        if wait_for_splash_event(self.ready) or time.monotonic() >= self.deadline:
            self.finish()

    def finish(self):
        self.timer.stop()
        if self.ready:
            close_splash_event(self.ready)
            self.ready = None
        if self.mapping is not None:
            self.mapping.close()
            self.mapping = None
        if self.window is not None:
            window, self.window = self.window, None
            self.fading.add(window)
            window.faded.connect(self._release_window)
            window.finish()

    def _release_window(self):
        self.fading.discard(self.sender())

    def stop(self):
        close_splash_event(self.request)
        self.request = None
        self.finish()
        for window in self.fading:
            window.close()
        self.fading.clear()
