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

from pathlib import Path
import sys

from PySide6.QtCore import (
    QEasingCurve,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    QTimer,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QWidget

from config import load_storage
from dashboard.constants import MIN_DASHBOARD_WIDTH, WINDOW_TITLE
from appInfo import resource_dir
from dashboard.resources import CONFIG_FILE
from dashboard.scaling import _target_screen, compute_ui_scale
from dashboard.startup_prompt import run_startup_prompt
from dashboard.theme import ACCENT, DARK_MODE
from dashboard.widgets.painting import _paint_pixel_border
from dashboard.window import Dashboard
from runtime import (
    acquire_single_instance,
    activate_window,
    activate_window_handle,
    close_shutdown_event,
    create_dashboard_page_event,
    create_shutdown_event,
    enable_high_dpi,
    set_splash_event,
    show_windows_notification,
    shutdown_requested,
)


class StartupSplash(QWidget):
    FADE_DURATION = 150
    BACKGROUND = ACCENT
    FOREGROUND = "#ffffff"
    # 淡出并隐藏后发出，通知主窗口接管前台
    faded = Signal()

    def __init__(self, geometry, asset_dir, background=None):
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
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._scale = geometry["scale"]
        self._dpr = geometry["dpr"]
        self.setGeometry(
            geometry["x"], geometry["y"], geometry["width"], geometry["height"]
        )
        # 托盘侧已经把启动画面画成位图时直接复用，接管过程不会出现像素差异
        self._background = background
        if background is not None and not background.isNull():
            self._icon = QPixmap()
        else:
            self._icon = self._load_icon(asset_dir)

        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setStartValue(1.0)
        self._fade.setEndValue(0.0)
        self._fade.setDuration(self.FADE_DURATION)
        self._fade.setEasingCurve(QEasingCurve.Type.Linear)
        self._fade.finished.connect(self._finish_fade)

    def _load_icon(self, asset_dir):
        size = max(32, round(72 * self._scale))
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
        self._fade.start()

    def _finish_fade(self):
        self.hide()
        self.faded.emit()
        self.deleteLater()

    def paintEvent(self, _event):
        painter = QPainter(self)
        if self._background is not None and not self._background.isNull():
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            painter.drawPixmap(
                QRectF(self.rect()),
                self._background,
                QRectF(self._background.rect()),
            )
            painter.end()
            return
        painter.fillRect(self.rect(), QColor(self.BACKGROUND))
        _paint_pixel_border(
            self, painter, QColor(ACCENT), 1, force_single_pixel=True
        )
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        scale = self._scale
        icon_size = max(32, round(72 * scale))
        title_size = max(12, round(20 * scale))
        icon_gap = max(10, round(20 * scale))

        title_font = QFont()
        title_font.setFamilies(["Segoe UI Light", "Microsoft YaHei UI Light"])
        title_font.setWeight(QFont.Weight.Light)
        title_font.setPixelSize(title_size)
        title_height = QFontMetrics(title_font).height()

        total = icon_size + icon_gap + title_height
        top = max(0.0, (self.height() - total) / 2)
        center_x = self.width() / 2

        if not self._icon.isNull():
            painter.drawPixmap(
                QRectF(center_x - icon_size / 2, top, icon_size, icon_size),
                self._icon,
                QRectF(self._icon.rect()),
            )

        title_top = top + icon_size + icon_gap
        painter.setFont(title_font)
        painter.setPen(QColor(self.FOREGROUND))
        painter.drawText(
            QRectF(0, title_top, self.width(), title_height),
            Qt.AlignmentFlag.AlignCenter,
            "Homework Manager",
        )
        painter.end()


def _dashboard_geometry(screen=None):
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
            max(minimum_width, min(round(680 * scale), round(bounds.width() * 0.66))),
        )
        height = min(
            max_height,
            max(minimum_height, min(round(480 * scale), round(bounds.height() * 0.62))),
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


def _size_and_center_window(window):
    geometry = _dashboard_geometry()
    if geometry is None:
        return None
    if abs(geometry["scale"] - window._scale) >= 0.01:
        window._apply_scale(geometry["scale"])

    window.setMinimumSize(geometry["minimum_width"], geometry["minimum_height"])
    window.resize(geometry["width"], geometry["height"])
    window.move(geometry["x"], geometry["y"])


def _focus_dashboard_window(window):
    """让已显示的仪表盘接管前台"""
    if not window.isVisible() or window.isMinimized():
        return
    if sys.platform == "win32":
        activate_window_handle(int(window.winId()), raise_on_denied=True)
    else:
        window.raise_()
        window.activateWindow()


def _splash_image_from_args():
    """读取托盘传入的启动画面位图，直接使用时与托盘窗口像素一致"""
    if "--splash-image" not in sys.argv:
        return None
    index = sys.argv.index("--splash-image") + 1
    if index >= len(sys.argv):
        return None
    path = Path(sys.argv[index])
    if not path.is_file():
        return None
    pixmap = QPixmap(str(path))
    return None if pixmap.isNull() else pixmap


def _open_page_from_args():
    """读取启动参数中要求直接打开的页面"""
    if "--open-page" not in sys.argv:
        return None
    index = sys.argv.index("--open-page") + 1
    return sys.argv[index] if index < len(sys.argv) else None


def _startup_prompt_from_args():
    """读取启动参数中的全屏启动提示模式"""
    if "--startup-prompt" not in sys.argv:
        return None
    index = sys.argv.index("--startup-prompt") + 1
    if index >= len(sys.argv):
        return None
    return Path(sys.argv[index])


def main():
    enable_high_dpi()
    startup_prompt = _startup_prompt_from_args()
    if startup_prompt is None:
        if not acquire_single_instance("dashboard"):
            activate_window(WINDOW_TITLE, raise_on_denied=True)
            return

        # 尽早创建退出与页面切换事件，避免启动过程中收到的请求被漏掉
        shutdown_event = create_shutdown_event("dashboard")
        page_event = create_dashboard_page_event("assignment")
        route_event = create_dashboard_page_event("route")
    app = QApplication(sys.argv)
    app.setApplicationName("Homework Manager")
    app.setStyle("windowsvista")
    if DARK_MODE:
        palette = app.palette()
        for role, color in (
            (QPalette.ColorRole.Window, "#1f1f1f"),
            (QPalette.ColorRole.WindowText, "#e0e0e0"),
            (QPalette.ColorRole.Base, "#292929"),
            (QPalette.ColorRole.AlternateBase, "#353535"),
            (QPalette.ColorRole.Text, "#e0e0e0"),
            (QPalette.ColorRole.Button, "#383838"),
            (QPalette.ColorRole.ButtonText, "#e0e0e0"),
            (QPalette.ColorRole.Highlight, ACCENT),
            (QPalette.ColorRole.HighlightedText, "#17272a"),
            (QPalette.ColorRole.PlaceholderText, "#a6a6a6"),
            (QPalette.ColorRole.ToolTipBase, "#353535"),
            (QPalette.ColorRole.ToolTipText, "#e0e0e0"),
        ):
            palette.setColor(role, QColor(color))
        app.setPalette(palette)
    app.setStyleSheet(
        "QToolTip {"
        f"color: {'#e0e0e0' if DARK_MODE else '#242328'}; "
        f"background-color: {'#353535' if DARK_MODE else '#fff7d6'}; "
        f"border: 1px solid {'#606060' if DARK_MODE else '#8a8a8a'};"
        "}"
    )
    asset_dir = resource_dir()
    icon_path = asset_dir / "icon.ico"
    if startup_prompt is not None:
        if icon_path.is_file():
            app.setWindowIcon(QIcon(str(icon_path)))
        return run_startup_prompt(startup_prompt)
    splash_background = _splash_image_from_args()

    # 主窗口构建期间先显示启动画面，避免这段时间屏幕没有任何反馈
    splash = None
    geometry = _dashboard_geometry()
    if geometry is not None:
        splash = StartupSplash(geometry, asset_dir, splash_background)
        splash.show()
        app.processEvents()

    try:
        window = Dashboard(initial_page=_open_page_from_args())
    except (OSError, TypeError, ValueError) as error:
        if splash is not None:
            splash.close()
        message = "加载仪表盘失败：{}".format(error)
        print(message, file=sys.stderr)
        show_windows_notification(message, "加载仪表盘失败")
        close_shutdown_event(shutdown_event)
        close_shutdown_event(page_event)
        close_shutdown_event(route_event)
        return 1
    if icon_path.is_file():
        window.setWindowIcon(QIcon(str(icon_path)))
        app.setWindowIcon(QIcon(str(icon_path)))

    _size_and_center_window(window)
    if shutdown_requested(shutdown_event):
        # 窗口尚未进入事件循环，直接释放退出事件并结束进程
        if splash is not None:
            splash.close()
        close_shutdown_event(shutdown_event)
        close_shutdown_event(page_event)
        close_shutdown_event(route_event)
        return 0
    window.show()
    if splash is not None:
        # 主窗口的首次布局与重绘发生在 processEvents 内，先确认启动画面仍在上层，
        # 避免重绘期间露出主界面
        splash.raise_()
        # 先让 Qt 处理启动画面的隐藏，再检查主窗口是否接管了前台
        splash.faded.connect(
            lambda: _focus_dashboard_window(window), Qt.ConnectionType.QueuedConnection
        )
    app.processEvents()
    _focus_dashboard_window(window)
    if splash is not None:
        # 主窗口首轮布局和重绘完成后，Qt 启动画面已经可以稳定接管，
        # 此时再通知托盘撤下等待窗，避免主体构建期间出现短暂空档
        set_splash_event("dashboard")
        splash.finish()
    else:
        QTimer.singleShot(0, window, lambda: _focus_dashboard_window(window))
    window.show_component_startup_error()
    QTimer.singleShot(0, window, window.check_credentials)
    window.set_shutdown_event(shutdown_event)
    window.set_page_event(page_event)
    window.set_route_event(route_event)
    QTimer.singleShot(0, window.start_shutdown_watcher)
    QTimer.singleShot(0, window.start_page_watcher)
    return app.exec()
