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
import json

from PySide6.QtCore import QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication

from dashboard.action_menu import AnimatedActionMenu
from dashboard.components.packages import builtin_packages
from dashboard.resources import dashboard_icon_spec
from dashboard.widgets.painting import make_icon
from runtime import (
    TRAY_RESULT_MESSAGE, close_tray_event, confirm_tray_menu, create_tray_event, read_tray_icon,
    tray_mapping,
)


def _builtin_icons():
    icons = {"dashboard": dashboard_icon_spec(), "restart": "\uE777", "exit": "\uE7E8"}
    for card in builtin_packages()["hwm"].home_cards:
        key = card.get("component")
        if card.get("page", "").startswith("hwm:assignment/"):
            key = "assignment_edit"
        if key:
            icons[key] = card["glyph"]
    return icons


class TrayMenuHost(QObject):
    """复用桌面或作业浮窗的 Qt 线程，操作仍由托盘进程执行"""

    requested = Signal()

    def __init__(self, window, component):
        super().__init__(window)
        self.component = component
        self.request = create_tray_event(component)
        self.menu = None
        self.requested.connect(self.show_requested, Qt.ConnectionType.QueuedConnection)

    def show_requested(self):
        if not self.request:
            return
        menu = None
        try:
            with tray_mapping(self.component) as mapping:
                hwnd, token, labels = json.loads(mapping[4:].split(b"\0", 1)[0])
                if not isinstance(hwnd, int) or not isinstance(token, int) or not labels:
                    return
                point = QCursor.pos()
                menu = AnimatedActionMenu.for_dashboard(self.parent())
                menu.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
                icons = _builtin_icons()
                for index, (label, key, spec) in enumerate(labels, 1):
                    action = menu.addAction(label.replace("&", "&&"))
                    icon = icons.get(key) or read_tray_icon(token, index, spec) or "\uE74C"
                    action.setIcon(make_icon(icon, "#25252a", 16))
                    action.setData(index)
                size = menu.sizeHint()
                screen = QGuiApplication.screenAt(point) or self.parent().screen()
                area = screen.availableGeometry()
                origin = QPoint(max(area.left(), point.x() - size.width()),
                                max(area.top(), point.y() - size.height()))
                if not confirm_tray_menu(self.component, token, mapping):
                    return
            if self.menu is not None:
                self.menu.close()
            self.menu = menu
            selection = 0

            def selected(action):
                nonlocal selection
                selection = action.data()

            def closed():
                self.menu = None
                # QMenu 先隐藏再触发动作，等本轮事件结束后回传，零表示取消
                QTimer.singleShot(0, self, lambda: ctypes.windll.user32.PostMessageW(
                    ctypes.c_void_p(hwnd), TRAY_RESULT_MESSAGE, token, selection
                ))
                menu.deleteLater()

            menu.triggered.connect(selected)
            menu.aboutToHide.connect(closed)
            menu._anchor_y = point.y()
            menu.popup(origin)
            ctypes.windll.user32.SetForegroundWindow(ctypes.c_void_p(int(menu.winId())))
        except (ValueError, TypeError, OSError):
            return
        finally:
            if menu is not None and menu is not self.menu:
                menu.deleteLater()

    def stop(self):
        close_tray_event(self.request)
        self.request = None
        if self.menu is not None:
            self.menu.close()
