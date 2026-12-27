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

"""Windows wallpaper sources and physical-pixel layout for the HWM desktop."""

import ctypes as ct
from ctypes import wintypes as wt
import os
from pathlib import Path
import threading
from uuid import UUID

from PySide6.QtCore import QObject, QPoint, QRect, Qt, Signal, Slot
from PySide6.QtGui import QBrush, QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from runtime import set_desktop_icons_hidden


def compose(image, color, position, screen, virtual):
    """Render a full monitor before cropping the taskbar area."""
    canvas = QImage(screen.size(), QImage.Format.Format_RGB32)
    canvas.fill(color)
    if image.isNull():
        return canvas
    with QPainter(canvas) as painter:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if position == 1:  # TILE
            painter.setBrushOrigin(-screen.topLeft())
            painter.fillRect(canvas.rect(), QBrush(image))
        else:
            area = virtual if position == 5 else screen
            size = image.size()
            if position == 2:  # STRETCH
                size = area.size()
            elif position in (3, 4, 5):  # FIT, FILL, SPAN
                mode = (Qt.AspectRatioMode.KeepAspectRatio if position == 3
                        else Qt.AspectRatioMode.KeepAspectRatioByExpanding)
                size.scale(area.size(), mode)
            origin = area.topLeft() - screen.topLeft()
            target = QRect(origin + QPoint((area.width() - size.width()) // 2,
                                           (area.height() - size.height()) // 2), size)
            painter.drawImage(target, image)
    return canvas


def _settings(screen):
    # IDesktopWallpaper returns physical rectangles and CoTaskMem strings.
    ole = ct.windll.ole32
    guid = lambda value: ct.create_string_buffer(UUID(value).bytes_le)
    obj = ct.c_void_p()
    result = ole.CoCreateInstance(
        guid("C2CF3110-460E-4FC1-B9D0-8A1C0C9CC4BD"), None, 23,
        guid("B92B56A9-8B55-4E14-9A89-0199BBB6F93B"), ct.byref(obj))
    if result < 0:
        raise OSError(result)

    def call(index, *types):
        # COM method indices include the three IUnknown methods.
        return ct.WINFUNCTYPE(ct.HRESULT, *types)(index, "IDesktopWallpaper")

    def string(index, argtype, arg):
        value = ct.c_wchar_p()
        try:
            call(index, argtype, ct.POINTER(ct.c_wchar_p))(obj, arg, ct.byref(value))
            return value.value or ""
        finally:
            ole.CoTaskMemFree(value)

    def number(index):
        value = wt.DWORD()
        call(index, ct.POINTER(wt.DWORD))(obj, ct.byref(value))
        return value.value

    try:
        virtual = QRect()
        monitor = None
        for i in range(number(6)):
            device = string(5, wt.UINT, i)
            rect = wt.RECT()
            call(7, wt.LPCWSTR, ct.POINTER(wt.RECT))(obj, device, ct.byref(rect))
            bounds = _bounds(rect)
            virtual = virtual.united(bounds)
            if bounds.contains(screen.center()):
                monitor = device
        path = string(4, wt.LPCWSTR, monitor)
        rgb = number(9)
        return path, QColor(rgb & 255, (rgb >> 8) & 255, (rgb >> 16) & 255), number(11), virtual
    finally:
        ct.WINFUNCTYPE(wt.ULONG)(2, "Release")(obj)


def _bounds(rect):
    return QRect(rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)


def _providers(screen):
    """Only accept visible wallpaper players hosted directly by Explorer."""
    user = ct.windll.user32
    kernel = ct.windll.kernel32
    find = ct.WINFUNCTYPE(wt.HWND, wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR)(
        ("FindWindowExW", user))
    open_process = ct.WINFUNCTYPE(wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)(
        ("OpenProcess", kernel))
    for name in ("WorkerW", "Progman"):
        host = None
        while host := find(None, host, name, None):
            child = None
            while child := find(host, child, None, None):
                hwnd = wt.HWND(child)
                rect = wt.RECT()
                if not user.IsWindowVisible(hwnd) or not user.GetWindowRect(hwnd, ct.byref(rect)):
                    continue
                bounds = _bounds(rect)
                if not bounds.contains(screen):
                    continue
                pid = wt.DWORD()
                user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
                process = open_process(0x1000, False, pid)
                if not process:
                    continue
                try:
                    buffer = ct.create_unicode_buffer(1024)
                    length = wt.DWORD(len(buffer))
                    if not kernel.QueryFullProcessImageNameW(
                            wt.HANDLE(process), 0, buffer, ct.byref(length)):
                        continue
                    exe = Path(buffer.value).name.lower()
                    if exe in ("wallpaper32.exe", "wallpaper64.exe", "lively.exe",
                               "livelywpf.exe", "mpv.exe") or exe.startswith("lively.player"):
                        yield child, bounds, pid.value
                finally:
                    kernel.CloseHandle(wt.HANDLE(process))


class Wallpaper(QObject):
    ready = Signal(object, QImage, bool)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.image = QImage()
        self.live = False
        self.ready.connect(self._update, Qt.ConnectionType.QueuedConnection)
        self.stop_event = None

    def start(self):
        if QApplication.platformName() != "windows" or not self.window.isVisible():
            return
        if self.stop_event:
            self.stop_event.set()
        screen = self.window.screen()
        geometry = screen.geometry()
        self.scale = screen.devicePixelRatio()
        self.screen = QRect(geometry.topLeft(), geometry.size() * self.scale)
        self.stop_event = threading.Event()
        self.need_static = False
        args = self.stop_event, self.screen, self.window.background_color()
        threading.Thread(target=self._run, args=args, daemon=True).start()

    def stop(self):
        if self.stop_event:
            self.stop_event.set()
            self.stop_event = None
        if self.live:
            self.live = False
            set_desktop_icons_hidden(False)

    @Slot(object, QImage, bool)
    def _update(self, stop, image, live):
        if stop.is_set():
            return
        self.need_static = live and not set_desktop_icons_hidden(True)
        if self.need_static or (self.live and not live):
            set_desktop_icons_hidden(False)
        live = live and not self.need_static
        if image.isNull():
            image = self.image
        if live != self.live or (not live and self.image.cacheKey() != image.cacheKey()):
            self.live = live
            self.image = image
            self.window.update()

    def _run(self, stop, screen, tint):
        ole = ct.windll.ole32
        initialized = ole.CoInitializeEx(None, 2) >= 0
        key = None
        static = QImage()
        misses = 2
        try:
            while not stop.is_set():
                # Tolerate a brief player window replacement during scene changes.
                misses = misses + 1 if next(_providers(screen), None) is None else 0
                live = misses < 2
                if live and not self.need_static:
                    # Recheck the icon list after Explorer restarts, without
                    # requesting a repaint or copying any wallpaper pixels.
                    self.ready.emit(stop, QImage(), True)
                    stop.wait(1)
                    continue

                try:
                    path, color, mode, virtual = _settings(screen)
                except OSError:
                    path_buffer = ct.create_unicode_buffer(32768)
                    ct.windll.user32.SystemParametersInfoW(115, len(path_buffer), path_buffer, 0)
                    path, color, mode, virtual = path_buffer.value, QColor("black"), 4, screen
                try:
                    stamp = os.stat(path).st_mtime_ns if path else None
                except OSError:
                    stamp = None
                current = path, stamp, color, mode, virtual
                changed = current != key
                if changed:
                    static = compose(QImage(path) if path else QImage(), color, mode, screen, virtual)
                    # 静态壁纸仅在内容变化时合成一次，滚动时直接复制可见区域
                    with QPainter(static) as painter:
                        painter.fillRect(static.rect(), tint)
                    key = current
                if changed or live or self.live or misses == 2:
                    if stop.is_set():
                        return
                    self.ready.emit(stop, static, live)
                stop.wait(1 if live else 3)
        finally:
            if initialized:
                ole.CoUninitialize()

    def paint(self, painter):
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        if self.live:
            painter.fillRect(self.window.rect(), self.window.background_color())
            return
        source = QRect()
        if not self.image.isNull():
            offset = self.window.pos() - self.screen.topLeft()
            source = QRect(offset * self.scale, self.window.size() * self.scale)
        if source.isEmpty() or not self.image.rect().contains(source):
            painter.fillRect(self.window.rect(), QColor("black"))
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            painter.fillRect(self.window.rect(), self.window.background_color())
        if not source.isEmpty():
            painter.drawImage(self.window.rect(), self.image, source)

