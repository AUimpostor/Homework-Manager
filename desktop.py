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

"""Full-screen assignment board and Windows shortcut launcher."""

import json
import math
import os
import subprocess
import sys
import threading
import time
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve, QEvent, QFileInfo, QFileSystemWatcher, QMimeData, QPoint, QRect, Qt, QTimer, QVariantAnimation, Signal,
)
from PySide6.QtGui import QColor, QCursor, QDrag, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QFileIconProvider, QGraphicsOpacityEffect,
    QHBoxLayout, QLabel, QMenu, QScrollArea, QScroller, QVBoxLayout, QWidget,
)

from appInfo import APP_NAME
from assignment_schedule import schedule_snapshot
from config import (
    DESKTOP_EXIT_ACTIONS, desktop_exit_preferences,
    load_assignment_data, load_config, normalize_desktop_sidebar_items,
    numbered_assignments,
)
from dashboard.builtin_pages import registered_page_card_details
from dashboard.components.packages import builtin_enabled
from dashboard.page_layout import populate_dashboard_action_menu
from dashboard.popup import AnimatedActionMenu
from dashboard.resources import CONFIG_FILE
from dashboard.theme import dashboard_colors, theme_stylesheet
from dashboard.widgets.inputs import DashboardColorButton, SettingsLineEdit
from dashboard.window_chrome import _set_acrylic_backdrop
from desktop_tiles import SIZES, TILES_FILE, pack_tiles, read_board, save_board, supported
from desktop_wallpaper import Wallpaper
from display import (
    assignment_text, draw_assignment_item, format_assignment, marker_widths,
    wrapped_assignment_lines,
)
from runtime import (
    acquire_single_instance, activate_window, close_shutdown_event,
    create_shutdown_event, enable_high_dpi, request_main_action, request_shutdown,
    show_windows_notification, wait_for_shutdown,
)


TITLE = f"{APP_NAME} 桌面"
ASSIGNMENTS = CONFIG_FILE.with_name("assignment.json")
ALIGN = Qt.AlignmentFlag
RAIL = 48
PANE = 256


def font(size, family="Microsoft YaHei UI"):
    result = QFont(family)
    result.setPixelSize(size)
    return result


def tween(owner, key, start, end, duration, update, finish=None, *, easing=QEasingCurve.Type.Linear):
    previous = getattr(owner, key, None)
    if previous is not None:
        previous.stop()
        previous.deleteLater()
    animation = QVariantAnimation(owner)
    setattr(owner, key, animation)
    animation.setEasingCurve(easing)
    animation.setDuration(duration)
    animation.setStartValue(float(start))
    animation.setEndValue(float(end))
    animation.valueChanged.connect(update)
    if finish:
        animation.finished.connect(finish)
    update(start)
    animation.start()


class Sidebar(QWidget):
    def __init__(self, desk):
        # Keep the rail and pane on the same surface for their entire lifetime.
        flags = Qt.WindowType.Widget
        if QApplication.platformName() == "windows":
            flags = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                     | Qt.WindowType.WindowDoesNotAcceptFocus)
        super().__init__(desk, flags)
        if self.isWindow():
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.desk = desk
        self.progress = 0.
        self.selection_position = 1.
        self.native = False

    def apply_acrylic(self):
        if not self.isWindow():
            return
        if not self.desk.config.get("dashboard_full_acrylic", True):
            if self.native:
                _set_acrylic_backdrop(self.winId(), enabled=False)
                self.native = False
            self.update()
            return
        # Combine the former 49% base over 33% accent into one DWM tint (ABGR).
        base = self.desk.background_color().getRgb()
        accent = self.desk.accent.getRgb()
        tint = 168 << 24
        for i in range(3):
            tint |= ((3 * base[i] + accent[i] + 2) // 4) << (8 * i)
        try:
            self.native = _set_acrylic_backdrop(self.winId(), gradient_color=tint)
        except (AttributeError, OSError):
            self.native = False

    def slide(self, expanded):
        def frame(value):
            if value == self.progress:
                return
            if not self.progress:
                self.apply_acrylic()
            elif not value and self.native:
                _set_acrylic_backdrop(self.winId(), enabled=False)
                self.native = False
            self.progress = value
            self.desk.place_sidebar()

        tween(self, "_slide", self.progress, int(expanded), 180 if expanded else 70,
              frame, easing=QEasingCurve.Type.OutCubic)

    @staticmethod
    def visible_width(side, progress):
        return round(side + (PANE - side) * progress)

    def paintEvent(self, event):
        if not self.progress and not self.isWindow():
            return
        painter = QPainter(self)
        if self.native or not self.progress:
            # Fully transparent pixels in a layered window pass mouse clicks through.
            painter.fillRect(self.rect(), QColor(0, 0, 0, 1))
        else:
            tint = self.desk.background_color()
            tint.setAlpha(242)
            painter.fillRect(self.rect(), tint)
            accent = QColor(self.desk.accent)
            accent.setAlpha(51)
            painter.fillRect(self.rect(), accent)
        painter.end()


class GroupHeader(QLabel):
    def __init__(self, parent, desktop, group, title):
        super().__init__(parent)
        self.desktop, self.group, self.title = desktop, group, title

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.desktop.rename_group(self.group)
            event.accept()
        else:
            super().mousePressEvent(event)


class GroupNameEdit(SettingsLineEdit):
    finished = Signal()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.finished.emit()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.setProperty("cancelled", True)
            self.clearFocus()
            event.accept()
            return
        super().keyPressEvent(event)


class Tile(QWidget):
    def __init__(self, parent, desktop, label, action=None, glyph=None):
        super().__init__(parent)
        self.desktop = desktop
        self.label = label
        self.action = action
        self.glyph = glyph
        self.selected = self.pressed = False
        self.icon = None
        self.slot = self.path = None
        self.hover = self.press = 0.
        self._press_rising = False
        self._touch_feedback = False
        self.lines = []
        self.setAccessibleName(label)
        if action:
            self.setToolTip(label)
            self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            self.setCursor(Qt.CursorShape.PointingHandCursor)

    def enterEvent(self, event):
        if self.action:
            tween(self, "_hover", self.hover, 1, 80, self.set_hover)

    def leaveEvent(self, event):
        if self.action:
            tween(self, "_hover", self.hover, 0, 80, self.set_hover)

    def set_hover(self, value):
        self.hover = value
        self.update()

    def set_press(self, value):
        self.press = value
        self.update()

    def finish_press_rise(self):
        self._press_rising = False
        if not self.pressed and not self._touch_feedback:
            tween(self, "_press", self.press, 0, 180, self.set_press)

    def touch_feedback(self, active):
        self._touch_feedback = active
        if active:
            self._press_rising = True
            tween(self, "_press", self.press, 1, 80, self.set_press,
                  self.finish_press_rise)
        elif not self.pressed and not self._press_rising:
            tween(self, "_press", self.press, 0, 180, self.set_press)

    def mousePressEvent(self, event):
        if self.action and event.button() == Qt.MouseButton.LeftButton:
            self.pressed = True
            self.origin = event.position().toPoint()
            if not self._touch_feedback:
                self._press_rising = True
                tween(self, "_press", self.press, 1, 80, self.set_press,
                      self.finish_press_rise)

    def mouseMoveEvent(self, event):
        if (self.pressed and self.path and
                (event.position().toPoint() - self.origin).manhattanLength() >= QApplication.startDragDistance()):
            self.pressed = False
            self._press_rising = False
            tween(self, "_press", self.press, 0, 100, self.set_press)
            drag = QDrag(self)
            mime = QMimeData()
            mime.setData("application/x-hwm-tile", b"tile")
            drag.setMimeData(mime)
            drag.setPixmap(self.grab())
            drag.setHotSpot(self.origin)
            drag.exec(Qt.DropAction.MoveAction)
            drag.deleteLater()

    def mouseReleaseEvent(self, event):
        if self.pressed:
            self.pressed = False
            if not self._press_rising:
                tween(self, "_press", self.press, 0, 180, self.set_press)
            if self.rect().contains(event.position().toPoint()):
                self.action()

    def keyPressEvent(self, event):
        if self.action and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Space, Qt.Key.Key_Enter):
            self.action()
        else:
            super().keyPressEvent(event)

    def prepare_subject(self, entries, width):
        config = self.desktop.config
        fonts = (font(22), font(17))
        self.right = config.get("assignment_alignment") == "right"
        self.percent = config["assignment_marker_size_percent"]
        self.columns = marker_widths(config, fonts, width - 32, len(entries))
        y = 14
        for number, entry in numbered_assignments(entries):
            face = fonts[bool(entry.get("secondary"))]
            text = assignment_text(entry, config, number)
            layout = wrapped_assignment_lines(text[1], face, width - 32 - sum(self.columns), self.right)
            self.lines.append((y + QFontMetricsF(face).ascent(), face, text, layout))
            rows, height = layout
            y += sum(count for _, count in rows) * height + 7
        self.resize(width, max(88, math.ceil(y + 8)))

    def paintEvent(self, event):
        desk = self.desktop
        painter = QPainter(self)
        painter.setPen(desk.ink)
        if self.press and not self.glyph:
            painter.translate(self.width() * .025 * self.press, self.height() * .025 * self.press)
            painter.scale(1 - .05 * self.press, 1 - .05 * self.press)
        active = self.action and (self.underMouse() or self.hasFocus())
        fill = QColor(desk.ink)
        base = 0 if self.glyph else 30 if desk.dark else 23
        fill.setAlpha(round(base + (52 - base) * self.hover + (58 if self.glyph else 38) * self.press))
        painter.fillRect(self.rect(), fill)
        if active and (not self.glyph or self.hasFocus()):
            painter.save()
            painter.setPen(QPen(desk.accent if self.hasFocus() else desk.ink, 1))
            painter.setOpacity(.8 if self.hasFocus() else .48)
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
            painter.restore()
        if self.glyph:
            if self in desk.buttons[1:3]:
                top = 4 + round(desk.sidebar.selection_position * self.height()) - self.y()
                painter.fillRect(0, top, 4, self.height(), desk.accent)
            if self.selected:
                if not active:
                    painter.setOpacity(.4)
            painter.setFont(font(16, "Segoe MDL2 Assets"))
            painter.drawText(QRect(0, 0, self.height(), self.height()), ALIGN.AlignCenter, self.glyph)
            face = font(15)
            face.setBold(self is desk.buttons[0])
            painter.setFont(face)
            if desk.sidebar.progress:
                painter.drawText(self.rect().adjusted(self.height(), 0, 0, 0), ALIGN.AlignVCenter, self.label)
        elif self.action and not self.path:
            painter.setFont(font(28, "Segoe UI Light"))
            painter.drawText(self.rect().adjusted(0, 0, 0, -12), ALIGN.AlignCenter, "+")
            painter.setFont(font(12))
            painter.drawText(self.rect().adjusted(0, 0, 0, -6), ALIGN.AlignHCenter | ALIGN.AlignBottom, self.label)
        elif self.action:
            if self.icon is None:
                self.icon = desk.icons.icon(QFileInfo(str(self.path)))
                if self.icon.isNull():
                    self.icon = desk.icons.icon(QFileIconProvider.IconType.File)
            side = min(64 if self.height() > 150 else 36, self.width() // 2)
            self.icon.paint(painter, (self.width() - side) // 2, (self.height() - side) // 2, side, side)
            if self.height() < 70:
                painter.end()
                return
            painter.setFont(font(12, "Segoe UI"))
            metrics = painter.fontMetrics()
            width = self.width() - 16
            label = self.label
            if self.height() >= 96 and metrics.horizontalAdvance(label) > width:
                split = max((i for i, char in enumerate(label) if char == " "
                             and metrics.horizontalAdvance(label[:i]) <= width), default=0)
                if split:
                    painter.drawText(8, self.height() - 6 - metrics.descent() - metrics.height(), label[:split])
                    label = label[split + 1:]
            label = metrics.elidedText(label, Qt.TextElideMode.ElideRight, width)
            painter.drawText(self.rect().adjusted(8, 0, -8, -6), ALIGN.AlignBottom, label)
        elif self.lines:
            for baseline, face, text, layout in self.lines:
                draw_assignment_item(painter, self.width() - 16 if self.right else 16,
                                     baseline, text, face, self.right, self.width() - 32,
                                     self.columns, desk.ink, self.percent, layout)
        painter.end()


class Desktop(QWidget):
    shutdown = Signal()

    def __init__(self, config):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnBottomHint)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, True)
        self.wallpaper = Wallpaper(self)
        self.setWindowTitle(TITLE)
        self.config = config
        self.dark, color = dashboard_colors(config)
        self.accent = QColor(color)
        self.ink = QColor("#ffffff" if self.dark else "#151515")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAcceptDrops(True)
        self.closing = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.icons = QFileIconProvider()
        self.expanded = self.apps = False
        self._touch_tile = None
        self.board = None
        self.data = []
        self.sections = []
        self.error = ""
        self.stamp = None
        self.scroll = QScrollArea(self)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet(
            "QScrollArea {background: transparent}"
            "QScrollBar:vertical {width: 10px; background: transparent; margin: 0}"
            "QScrollBar::handle:vertical {background: rgba(128,128,128,150); min-height: 30px}"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {height: 0}"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {background: transparent}"
        )
        self.scroll.viewport().setAutoFillBackground(False)
        QScroller.grabGesture(self.scroll.viewport(), QScroller.ScrollerGestureType.TouchGesture)
        self.fade = QGraphicsOpacityEffect(self.scroll)
        self.fade.setOpacity(1)
        self.scroll.setGraphicsEffect(self.fade)
        self.sidebar = Sidebar(self)
        QApplication.instance().installEventFilter(self)
        self.buttons = [
            Tile(self.sidebar, self, label, action, glyph)
            for label, glyph, action in (
                ("开始", "\ue700", self.toggle_menu),
                ("作业", "\ueca5", lambda: self.change_page(False)),
                ("应用", "\ue8fd", lambda: self.change_page(True)),
            )
        ]
        self._sidebar_items = None
        self._set_sidebar_items(
            normalize_desktop_sidebar_items(config.get("desktop_sidebar_items"))
        )
        self.shutdown.connect(self.stop, Qt.ConnectionType.QueuedConnection)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        self.file_watcher = QFileSystemWatcher(self)
        self.file_watcher.fileChanged.connect(self.refresh)
        self.file_watcher.directoryChanged.connect(self.refresh)
        self._watch_data_files()
        self.refresh()

    def _watch_data_files(self):
        watched = set(self.file_watcher.files()) | set(self.file_watcher.directories())
        for path in {CONFIG_FILE.parent, ASSIGNMENTS.parent, CONFIG_FILE, ASSIGNMENTS}:
            name = str(path)
            if name not in watched and path.exists():
                self.file_watcher.addPath(name)

    def _set_sidebar_items(self, items):
        if items == self._sidebar_items:
            return
        for tile in self.buttons[3:]:
            tile.hide()
            tile.deleteLater()
        del self.buttons[3:]
        self._sidebar_items = [dict(item) for item in items]
        for item in self._sidebar_items:
            self.buttons.append(self._sidebar_tile(item))

    def _sidebar_tile(self, item):
        kind = item.get("type")
        path = None
        if kind == "exit":
            label, glyph = "退出", "\ue7e8"
            action = lambda: self._desktop_exit(tile, item)
        elif kind == "dashboard":
            label, glyph, action = "仪表盘", "\ue713", self.open_dashboard
        elif kind == "dashboard_page":
            route = item.get("page", "")
            label, glyph = self._registered_page_card(route)
            if label is None:
                label = self._dashboard_route_label(route)
            glyph = glyph or "\ue8a5"
            action = lambda route=route: self.open_dashboard_page(route)
        elif kind == "explorer":
            label, glyph, action = "文件资源管理器", "\uec50", self.open_explorer
        elif kind in ("file", "directory"):
            path = Path(item.get("path", ""))
            label = path.name or str(path)
            glyph = "\ue8b7" if kind == "directory" else "\ue7c3"
            action = lambda path=path, kind=kind: self.open_sidebar_location(path, kind)
        else:
            return None
        tile = Tile(self.sidebar, self, label, action, glyph)
        if kind == "exit":
            _, enabled = desktop_exit_preferences(item)
            if len(enabled) > 1:
                QTimer.singleShot(0, tile, lambda: self._prepare_exit_menu(tile, enabled))
        if path is not None:
            tile.path = path
        return tile

    def _desktop_exit(self, tile, item):
        _, enabled = desktop_exit_preferences(item)
        if len(enabled) == 1:
            self._run_exit_action(enabled[0])
            return
        menu = self._prepare_exit_menu(tile, enabled)
        menu.popup_above(tile, align_left=True)

    def _prepare_exit_menu(self, tile, enabled):
        menu = getattr(tile, "_exit_menu", None)
        if menu is not None:
            return menu
        menu = AnimatedActionMenu.for_dashboard(tile, 1.0)
        tile._exit_menu = menu
        icons = {"close": "\uE8BB", "exit": "\uE7E8", "restart": "\uE777",
                 "shutdown": "\uE7E8", "reboot": "\uE777"}
        populate_dashboard_action_menu(menu, [
            {"label": "\u00a0\u00a0" + DESKTOP_EXIT_ACTIONS[key], "icon": icons[key],
             "callback": lambda key=key: self._run_exit_action(key)}
            for key in enabled
        ], 1.0)
        menu.adjustSize()
        return menu

    def _run_exit_action(self, key):
        if key == "close":
            self.close()
        elif key in ("exit", "restart"):
            if not request_main_action(key):
                show_windows_notification(f"无法请求{DESKTOP_EXIT_ACTIONS[key]}", "桌面")
        elif key in ("shutdown", "reboot"):
            executable = Path(os.environ["SystemRoot"]) / "System32" / "shutdown.exe"
            try:
                subprocess.run(
                    [str(executable), "/s" if key == "shutdown" else "/r", "/t", "0"],
                    creationflags=subprocess.CREATE_NO_WINDOW, check=True,
                )
            except (OSError, subprocess.CalledProcessError):
                show_windows_notification(f"无法执行{DESKTOP_EXIT_ACTIONS[key]}", "桌面")

    def _registered_page_card(self, route):
        application_dir = Path(CONFIG_FILE).parent.parent
        for page_id, title, glyph in registered_page_card_details(
            self.config, application_dir
        ):
            if page_id == route:
                return title, glyph
        return None, None

    def _dashboard_route_label(self, route):
        title, _glyph = self._registered_page_card(route)
        if title is not None:
            return title
        if route.startswith("hwm:"):
            return route[4:].replace("/", " · ")
        return route

    def open_explorer(self):
        try:
            subprocess.Popen(["explorer.exe"])
        except OSError:
            show_windows_notification("无法打开文件资源管理器", "桌面")
            return
        if self.expanded:
            self.toggle_menu()

    def open_sidebar_location(self, path, kind):
        try:
            if not (path.is_dir() if kind == "directory" else path.is_file()):
                raise FileNotFoundError(path)
            arguments = ["explorer.exe"]
            if kind == "file":
                arguments.append("/select,")
            subprocess.Popen([*arguments, str(path.resolve())])
        except OSError:
            show_windows_notification(f"无法打开 {path.name}", "桌面")
            return
        if self.expanded:
            self.toggle_menu()

    def open_dashboard_page(self, route):
        if self.expanded:
            self.toggle_menu()
        if not route:
            self.open_dashboard()
            return
        try:
            from runtime import request_main_action
            request_file = CONFIG_FILE.with_name("dashboard_page_request.json")
            temporary = request_file.with_suffix(".tmp")
            temporary.write_text(
                json.dumps({"page": route, "time": time.time()}),
                encoding="utf-8",
            )
            os.replace(temporary, request_file)
            request_main_action("dashboard_page")
        except (OSError, ValueError):
            show_windows_notification("无法打开仪表盘页面", "桌面")

    def refresh(self, *_args):
        self._watch_data_files()
        acrylic_enabled = bool(self.config.get("dashboard_full_acrylic", True))
        try:
            stamp = tuple(p.stat().st_mtime_ns if p.exists() else 0 for p in (CONFIG_FILE, ASSIGNMENTS))
            changed = stamp != self.stamp
            if changed:
                config = load_config(CONFIG_FILE)
                if not builtin_enabled(config, "hwm_desktop"):
                    self.stop()
                    return
                self.data = load_assignment_data(ASSIGNMENTS) if stamp[1] else []
                self.config = config
                self.stamp = stamp
                items = normalize_desktop_sidebar_items(
                    self.config.get("desktop_sidebar_items")
                )
                if items != self._sidebar_items:
                    self._set_sidebar_items(items)
                    changed = True
            now = datetime.now()
            sections = format_assignment(self.data, self.config, now=now)
            _, delay = schedule_snapshot(self.data, now)
            if delay is None:
                self.timer.stop()
            else:
                self.timer.start(delay)
            error = ""
        except (ValueError, OSError, TypeError):
            sections, error, changed = [], "无法读取作业", False
        dark, color = dashboard_colors(self.config)
        theme_changed = (dark, QColor(color)) != (self.dark, self.accent)
        if theme_changed:
            self.dark, self.accent = dark, QColor(color)
            self.ink = QColor("#ffffff" if dark else "#151515")
            self.update()
            changed = True
        if self.sidebar.progress and (
            theme_changed
            or acrylic_enabled != bool(self.config.get("dashboard_full_acrylic", True))
        ):
            self.sidebar.apply_acrylic()
            self.sidebar.update()
        content_changed = sections != self.sections or error != self.error
        self.sections, self.error = sections, error
        if changed or (content_changed and not self.apps):
            self.arrange()

    def toggle_menu(self):
        self.expanded = not self.expanded
        self.sidebar.slide(self.expanded)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.TouchBegin and self.apps:
            points = event.points()
            if points:
                position = points[0].globalPosition().toPoint()
                tile = QApplication.widgetAt(position)
                if isinstance(tile, Tile) and tile.desktop is self and not tile.glyph and tile.action:
                    self._touch_tile = tile
                    tile.touch_feedback(True)
        elif event.type() in (QEvent.Type.TouchEnd, QEvent.Type.TouchCancel):
            tile = self._touch_tile
            self._touch_tile = None
            if tile is not None:
                try:
                    tile.touch_feedback(False)
                except RuntimeError:
                    pass
        if (self.expanded and self.isVisible()
                and event.type() == QEvent.Type.MouseButtonPress
                and isinstance(watched, QWidget) and watched.window() is self
                and not self.sidebar.rect().contains(
                    self.sidebar.mapFromGlobal(event.globalPosition().toPoint()))):
            self.toggle_menu()
        return super().eventFilter(watched, event)

    def change_page(self, apps):
        if self.expanded:
            self.toggle_menu()
        if apps == self.apps and (not apps or self.board):
            return
        self.apps = apps
        def move_indicator(value):
            self.sidebar.selection_position = value
            for button in self.buttons[1:3]:
                button.update()

        tween(self.sidebar, "_selection", self.sidebar.selection_position,
              2 if apps else 1, 200, move_indicator)
        if apps and self.board is None:
            try:
                self.board = read_board(TILES_FILE)
            except (OSError, ValueError):
                self.board = None
        self.arrange()
        self.scroll.verticalScrollBar().setValue(0)
        tween(self, "_page", 0, 1, 150, self.page_frame)

    def page_frame(self, value):
        self.fade.setOpacity(value)
        self.scroll.move(self.scroll.x(), round(14 * (1 - value)))

    def open_dashboard(self):
        if self.expanded:
            self.toggle_menu()
        if not request_main_action("dashboard"):
            from dashboard.constants import WINDOW_TITLE
            activate_window(WINDOW_TITLE, timeout=.1)

    def launch(self, path):
        try:
            os.startfile(path)
        except OSError:
            show_windows_notification(f"无法打开 {path.stem}", "桌面")

    def commit(self, board):
        try:
            save_board(TILES_FILE, board)
        except OSError as error:
            show_windows_notification(f"无法保存磁贴布局：{error}", "桌面")
            return
        self.board = board
        self.arrange()

    def pin(self, group, paths, index=None):
        board = deepcopy(self.board)
        items = board["groups"][group]["tiles"]
        existing = {Path(item["path"]) for item in items}
        added = []
        for path in paths:
            if supported(path) and path.is_file() and path not in existing:
                added.append({"path": str(path), "name": path.stem, "size": "中"})
                existing.add(path)
        if added:
            pos = len(items) if index is None else index
            items[pos:pos] = added
            self.commit(board)

    def choose(self, group):
        files, _ = QFileDialog.getOpenFileNames(self, "固定到桌面", "", "应用和快捷方式 (*.exe *.lnk)",
                                                options=QFileDialog.Option.DontResolveSymlinks)
        if files:
            self.pin(group, map(Path, files))

    def move_tile(self, source, target):
        if source == target:
            return
        board = deepcopy(self.board)
        groups = board["groups"]
        item = groups[source[0]]["tiles"].pop(source[1])
        items = groups[target[0]]["tiles"]
        items.insert(len(items) if target[1] is None else target[1], item)
        self.commit(board)

    def name_dialog(self, title, value=""):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.setStyleSheet(theme_stylesheet("QDialog {background: #f5f5f5}"))
        layout = QVBoxLayout(dialog)
        field = SettingsLineEdit(value, dialog)
        field.setMinimumWidth(280)
        field.selectAll()
        layout.addWidget(field)
        row = QHBoxLayout()
        for text, callback in (("取消", dialog.reject), ("确定", dialog.accept)):
            button = DashboardColorButton(text, self.accent if text == "确定" else "#888888",
                                          dialog, customizable_color=False)
            button.setAutoDefault(False)
            button.clicked.connect(callback)
            row.addWidget(button)
        layout.addLayout(row)
        field.returnPressed.connect(dialog.accept)
        result = field.text().strip() if dialog.exec() else ""
        dialog.deleteLater()
        return result

    def rename_group(self, group):
        header = self.group_headers.get(group)
        if header is None or not self.board:
            return
        field = GroupNameEdit(self.board["groups"][group]["name"], header.parentWidget())
        field.setGeometry(header.geometry())
        header.hide()
        field.show()
        field.setFocus()
        field.selectAll()

        def finish():
            name = field.text().strip()
            cancelled = field.property("cancelled")
            field.hide()
            field.deleteLater()
            header.show()
            if not cancelled and name and name != self.board["groups"][group]["name"]:
                board = deepcopy(self.board)
                board["groups"][group]["name"] = name
                self.commit(board)

        field.finished.connect(finish)
        field.returnPressed.connect(field.clearFocus)

    def slot_at(self, point):
        canvas = self.scroll.widget()
        local = canvas.mapFrom(self, point)
        target = canvas.childAt(local)
        if isinstance(target, Tile) and target.slot:
            return target.slot
        for rect, group in self.group_rects:
            if rect.contains(local):
                return group, None
        return 0, None

    def tile_menu(self, point):
        if not self.apps or not self.board:
            return
        group, index = self.slot_at(point)
        board = deepcopy(self.board)
        groups = board["groups"]
        section = groups[group]
        menu = AnimatedActionMenu.for_dashboard(self, 1.0)
        actions = {}
        if index is not None:
            item = section["tiles"][index]
            actions[menu.addAction("打开")] = ("open", None)
            actions[menu.addAction("重命名")] = ("rename", item)
            sizes = AnimatedActionMenu.for_dashboard(menu, 1.0)
            sizes.setTitle("调整大小")
            menu.addMenu(sizes)
            for size, (w, h) in SIZES.items():
                action = sizes.addAction(f"{size}  {w} × {h}")
                action.setCheckable(True)
                action.setChecked(size == item["size"])
                actions[action] = ("size", size)
            if len(groups) > 1:
                move = AnimatedActionMenu.for_dashboard(menu, 1.0)
                move.setTitle("移动到分组")
                menu.addMenu(move)
                for i, other in enumerate(groups):
                    if i != group:
                        actions[move.addAction(other["name"].replace("&", "&&"))] = ("move", i)
            actions[menu.addAction("取消固定")] = ("remove", None)
            menu.addSeparator()
        actions[menu.addAction("添加应用")] = ("add", None)
        actions[menu.addAction("新建分组")] = ("new", None)
        actions[menu.addAction("重命名分组")] = ("rename_group", None)
        if not section["tiles"] and len(groups) > 1:
            actions[menu.addAction("删除空分组")] = ("delete", None)
        selected = menu.exec_at(self.mapToGlobal(point))
        menu.deleteLater()
        if selected not in actions:
            return
        command, value = actions[selected]
        if command == "open":
            return self.launch(Path(item["path"]))
        if command == "add":
            return self.choose(group)
        if command == "move":
            return self.move_tile((group, index), (value, None))
        if command == "rename_group":
            return self.rename_group(group)
        if command == "size":
            item["size"] = value
        elif command == "remove":
            section["tiles"].pop(index)
        elif command == "delete":
            groups.pop(group)
        elif command == "new":
            name = self.name_dialog("新建分组")
            if not name:
                return
            groups.append({"name": name, "tiles": []})
        elif command == "rename":
            name = self.name_dialog("重命名", value["name"])
            if not name:
                return
            value["name"] = name
        self.commit(board)

    def dragEnterEvent(self, event):
        if not self.apps or not self.board:
            return
        source = event.source()
        if isinstance(source, Tile) and source.desktop is self and source.path:
            event.setDropAction(Qt.DropAction.MoveAction)
        elif (event.possibleActions() & Qt.DropAction.CopyAction
              and any(url.isLocalFile() and supported(Path(url.toLocalFile()))
                      for url in event.mimeData().urls())):
            event.setDropAction(Qt.DropAction.CopyAction)
        else:
            event.ignore()
            return
        event.accept()

    def dragMoveEvent(self, event):
        bar = self.scroll.verticalScrollBar()
        y = event.position().y()
        if y < 32 or y > self.height() - 32:
            bar.setValue(bar.value() + (-18 if y < 32 else 18))
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        if not self.apps or not self.board:
            return
        target = self.slot_at(event.position().toPoint())
        source = event.source()
        if isinstance(source, Tile) and source.desktop is self and source.path:
            self.move_tile(source.slot, target)
            event.setDropAction(Qt.DropAction.MoveAction)
        elif event.possibleActions() & Qt.DropAction.CopyAction:
            paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
            self.pin(target[0], paths, target[1])
            event.setDropAction(Qt.DropAction.CopyAction)
        else:
            event.ignore()
            return
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            if self.expanded:
                self.toggle_menu()
            else:
                self.close()
        else:
            super().keyPressEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self.wallpaper.start()
        if not event.spontaneous():
            tween(self, "_window", 0, 1, 150, self.set_desktop_opacity)
        if self.sidebar.isWindow():
            self.place_sidebar()
            self.sidebar.show()

    def hideEvent(self, event):
        self.wallpaper.stop()
        if self.sidebar.isWindow():
            self.sidebar.hide()
        super().hideEvent(event)

    def set_desktop_opacity(self, opacity):
        self.setWindowOpacity(opacity)
        if self.sidebar.isWindow():
            self.sidebar.setWindowOpacity(opacity)

    def stop(self):
        self.closing = True
        for popup in self.findChildren(QDialog):
            popup.reject()
        for menu in self.findChildren(QMenu):
            menu.close()
        self.sidebar.hide()
        self.close()

    def closeEvent(self, event):
        if self.closing:
            self.wallpaper.stop()
            self.timer.stop()
            if hasattr(self.sidebar, "_slide"):
                self.sidebar._slide.stop()
            self.sidebar.hide()
            event.accept()
            return
        event.ignore()
        if self.expanded:
            self.toggle_menu()
        tween(self, "_window", self.windowOpacity(), 0, 120, self.set_desktop_opacity, self.stop)

    def background_color(self):
        return QColor(23, 23, 27, 172) if self.dark else QColor(249, 249, 249, 164)

    def paintEvent(self, event):
        painter = QPainter(self)
        self.wallpaper.paint(painter)
        painter.fillRect(self.rect(), self.background_color())
        painter.end()

    def moveEvent(self, event):
        if self.sidebar.isWindow():
            self.place_sidebar()

    def resizeEvent(self, event):
        self.arrange()

    def place_sidebar(self):
        total = len(self.buttons)
        side = max(1, min(RAIL, (self.height() - 4) // max(5, total)))
        width = self.sidebar.visible_width(side, self.sidebar.progress)
        origin = self.mapToGlobal(QPoint()) if self.sidebar.isWindow() else QPoint()
        self.sidebar.setGeometry(origin.x(), origin.y(), width, self.height())
        self.sidebar.update()
        for index, button in enumerate(self.buttons):
            if index < 3:
                button.selected = index == (2 if self.apps else 1)
                y = 4 + side * index
            else:
                button.selected = False
                y = self.height() - (total - index) * side
            button.setGeometry(0, y, width, side)
            button.update()

    def arrange(self):
        self.place_sidebar()
        left = self.buttons[0].height()
        self.scroll.setGeometry(left, 0, max(1, self.width() - left), self.height())
        width = max(160, self.scroll.width() - 14)
        available = max(120, self.width() - 2 * (left + min(32, width // 16)))
        gap = min(70, available // 16)
        columns = max(1, (available + gap) // (380 + gap))
        group_width = min(412, (available - (columns - 1) * gap) // columns)
        margin = (self.width() - columns * group_width - (columns - 1) * gap) // 2 - left
        canvas = QWidget()
        self.group_rects = []
        self.group_headers = {}
        heights = [0] * columns
        groups = self.sections
        if self.apps:
            groups = [(g["name"], g["tiles"]) for g in self.board["groups"]] if self.board else []
            canvas.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            canvas.customContextMenuRequested.connect(lambda point: self.tile_menu(canvas.mapTo(self, point)))
        if not groups:
            message = "无法读取磁贴布局，请检查 tiles.json" if self.apps else self.error or "当前没有作业"
            empty = QLabel(message, canvas)
            empty.setFont(font(20))
            empty.setStyleSheet(f"color: {self.ink.name()}")
            empty.setAlignment(ALIGN.AlignCenter)
            empty.setGeometry(0, 0, max(1, self.width() - 2 * left), 48)
        for group, (title, items) in enumerate(groups):
            column = heights.index(min(heights))
            x = margin + column * (group_width + gap)
            y = heights[column]
            if title:
                header = GroupHeader(canvas, self, group, title) if self.apps else QLabel(canvas)
                if self.apps:
                    self.group_headers[group] = header
                header.setTextFormat(Qt.TextFormat.PlainText)
                header.setFont(font(16))
                header.setText(header.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, group_width))
                header.setToolTip(title)
                header.setStyleSheet(f"color: {self.ink.name()}")
                header.setGeometry(x, y, group_width, 24)
                y += 36
            if self.apps:
                bottom = y
                for index, (dx, dy, w, h) in enumerate(pack_tiles([*items, {"size": "中"}], group_width)):
                    if index == len(items):
                        tile = Tile(canvas, self, "添加应用", lambda g=group: self.choose(g))
                        tile.slot = (group, None)
                    else:
                        item = items[index]
                        path = Path(item["path"])
                        tile = Tile(canvas, self, item["name"], lambda p=path: self.launch(p))
                        tile.path = path
                        tile.slot = (group, index)
                    tile.setGeometry(x + dx, y + dy, w, h)
                    bottom = max(bottom, y + dy + h)
                self.group_rects.append((QRect(x, heights[column], group_width, bottom - heights[column]), group))
                y = bottom
            else:
                tile = Tile(canvas, self, title)
                tile.prepare_subject(items, group_width)
                tile.move(x, y)
                y += tile.height()
            heights[column] = y + 20
        height = max(heights) - 20 if groups else 48
        top = max(36, (self.height() - height) // 2 - (self.height() // 21 if groups else 0))
        for child in canvas.children():
            child.move(child.x(), child.y() + top)
        for rect, _ in self.group_rects:
            rect.translate(0, top)
        canvas.resize(width, max(self.height(), height + top + 36))
        bar = self.scroll.verticalScrollBar()
        position = bar.value()
        old = self.scroll.takeWidget()
        if old:
            old.hide()
            old.deleteLater()
        self.scroll.setWidget(canvas)
        canvas.setAutoFillBackground(False)
        bar.setValue(position)


def main():
    enable_high_dpi()
    config = load_config(CONFIG_FILE)
    if not builtin_enabled(config, "hwm_desktop"):
        return
    if not acquire_single_instance("desktop"):
        activate_window(TITLE)
        return
    app = QApplication(sys.argv)
    app.setApplicationName(TITLE)
    app.setApplicationDisplayName(TITLE)
    event = create_shutdown_event("desktop")
    listener = None
    try:
        window = Desktop(config)
        screen = app.screenAt(QCursor.pos()) or app.primaryScreen()
        window.setScreen(screen)
        window.setGeometry(screen.availableGeometry())
        screen.availableGeometryChanged.connect(window.setGeometry)
        screen.geometryChanged.connect(window.wallpaper.start)
        window.show()
        request_main_action("desktop_started")

        def listen():
            if wait_for_shutdown(event):
                window.shutdown.emit()

        if event:
            listener = threading.Thread(target=listen, daemon=True)
            listener.start()
        app.exec()
    finally:
        if listener:
            request_shutdown("desktop")
            listener.join()
        close_shutdown_event(event)


if __name__ == "__main__":
    main()
