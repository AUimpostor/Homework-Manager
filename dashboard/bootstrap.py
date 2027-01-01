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

from PySide6.QtCore import QEventLoop, QMetaObject, QTimer, Qt
from PySide6.QtGui import QColor, QIcon, QPalette
from PySide6.QtWidgets import QApplication

from appInfo import resource_dir
from dashboard.components.packages import builtin_packages
from dashboard.constants import WINDOW_TITLE
from dashboard.splash import StartupSplash, dashboard_geometry, hosted_geometry
from dashboard.startup_prompt import run_startup_prompt
from dashboard.theme import ACCENT, DARK_MODE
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


def _preload_builtin_packages():
    """自绘等待窗时并行读取内置定义，Qt 控件仍在主线程创建"""
    from concurrent.futures import ThreadPoolExecutor

    loop = QEventLoop()
    with ThreadPoolExecutor(max_workers=1) as executor:
        loading = executor.submit(builtin_packages)
        loading.add_done_callback(
            lambda _: QMetaObject.invokeMethod(loop, "quit", Qt.ConnectionType.QueuedConnection)
        )
        loop.exec()
        loading.result()


def _size_and_center_window(window, geometry):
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


def _splash_token_from_args():
    if "--splash-token" in sys.argv:
        index = sys.argv.index("--splash-token") + 1
        if index < len(sys.argv):
            token = sys.argv[index]
            if len(token) == 32 and all(c in "0123456789abcdef" for c in token):
                return token
    return None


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
    # 引导和仪表盘共用自定义下拉动画，避免 Qt 先播放一次原生动画
    QApplication.setEffectEnabled(Qt.UIEffect.UI_AnimateCombo, False)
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
        ):
            palette.setColor(role, QColor(color))
        app.setPalette(palette)
    asset_dir = resource_dir()
    icon_path = asset_dir / "icon.ico"
    if startup_prompt is not None:
        if icon_path.is_file():
            app.setWindowIcon(QIcon(str(icon_path)))
        return run_startup_prompt(startup_prompt)
    token = _splash_token_from_args()
    geometry = hosted_geometry(token)
    splash = None
    if geometry is None:
        if token:
            set_splash_event(token)
            token = None
        geometry = dashboard_geometry()
        if geometry is not None:
            splash = StartupSplash(geometry)
            splash.present()

    def build_and_show():
        """构造仪表盘窗口并完成显示交接，返回非 None 时表示进程应结束"""
        try:
            if splash is not None:
                _preload_builtin_packages()
            window = Dashboard(initial_page=_open_page_from_args())
        except (OSError, TypeError, ValueError) as error:
            if token:
                set_splash_event(token)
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

        _size_and_center_window(window, geometry)
        if shutdown_requested(shutdown_event):
            # 窗口尚未进入事件循环，直接释放退出事件并结束进程
            if token:
                set_splash_event(token)
            if splash is not None:
                splash.close()
            close_shutdown_event(shutdown_event)
            close_shutdown_event(page_event)
            close_shutdown_event(route_event)
            return 0

        def run_startup_checks():
            window.show_component_startup_error()
            QTimer.singleShot(0, window, window.check_credentials)

        def complete_local_handoff():
            _focus_dashboard_window(window)
            run_startup_checks()

        if splash is not None:
            # 同进程交接时由窗口系统维持前后关系，避免激活主窗口遮住等待窗
            window.winId()
            splash.windowHandle().setTransientParent(window.windowHandle())
            splash.faded.connect(complete_local_handoff, Qt.ConnectionType.QueuedConnection)
        window.show()
        if splash is not None:
            splash.raise_()
        app.processEvents()
        _focus_dashboard_window(window)
        window.set_shutdown_event(shutdown_event)
        window.set_page_event(page_event)
        window.set_route_event(route_event)
        QTimer.singleShot(0, window.start_shutdown_watcher)
        QTimer.singleShot(0, window.start_page_watcher)
        if splash is not None:
            # 等主事件循环接管再启动渐隐，避免冷启动检查占用动画的 GUI 线程
            QTimer.singleShot(0, splash, splash.finish)
        else:
            if token:
                set_splash_event(token)
            delay = StartupSplash.FADE_DURATION if token else 0
            QTimer.singleShot(delay, window, lambda: _focus_dashboard_window(window))
            run_startup_checks()
        return None

    if splash is not None:
        # 冷启动时先让等待画面在事件循环里播完入场动画再构造主窗口，
        # 避免同步构造阻塞 GUI 线程导致动画直接跳到终点
        def start_dashboard():
            code = build_and_show()
            if code is not None:
                app.exit(code)

        splash.entered.connect(start_dashboard, Qt.ConnectionType.QueuedConnection)
        return app.exec()
    code = build_and_show()
    if code is not None:
        return code
    return app.exec()
