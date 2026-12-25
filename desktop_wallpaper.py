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


def _capture(source, screen, flags=2):
    # Never sample the screen DC: it would include desktop icons or HWM itself.
    child, bounds, expected = source
    user, gdi = ct.windll.user32, ct.windll.gdi32
    hwnd = wt.HWND(child)
    pid = wt.DWORD()
    user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
    if pid.value != expected or not user.IsWindowVisible(hwnd):
        return QImage()
    create_dc = ct.WINFUNCTYPE(wt.HDC, wt.HDC)(("CreateCompatibleDC", gdi))
    select = ct.WINFUNCTYPE(wt.HANDLE, wt.HDC, wt.HANDLE)(("SelectObject", gdi))
    dc = wt.HDC(create_dc(None))
    if not dc:
        return QImage()
    bitmap = None
    try:
        blank = QImage(screen.size(), QImage.Format.Format_RGB32)
        blank.fill(Qt.GlobalColor.black)
        bitmap = blank.toHBITMAP()
        old = select(dc, bitmap)
        if not old:
            return QImage()
        try:
            offset = bounds.topLeft() - screen.topLeft()
            gdi.SetViewportOrgEx(dc, offset.x(), offset.y(), None)
            if not user.PrintWindow(hwnd, dc, flags):
                return QImage()
        finally:
            select(dc, old)
        frame = QImage.fromHBITMAP(bitmap)
        frame.reinterpretAsFormat(QImage.Format.Format_RGB32)
        if not frame.isNull() and any(frame.pixel(x, y) & 0xffffff
                                      for x in range(0, frame.width(), 64)
                                      for y in range(0, frame.height(), 64)):
            return frame
        return QImage()
    finally:
        if bitmap:
            gdi.DeleteObject(wt.HANDLE(bitmap))
        gdi.DeleteDC(dc)


class Wallpaper(QObject):
    ready = Signal(object, QImage)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.image = QImage()
        self.ready.connect(self._update, Qt.ConnectionType.QueuedConnection)
        self.stop_event = None

    def start(self):
        if QApplication.platformName() != "windows" or not self.window.isVisible():
            return
        self.stop()
        screen = self.window.screen()
        geometry = screen.geometry()
        self.scale = screen.devicePixelRatio()
        self.screen = QRect(geometry.topLeft(), geometry.size() * self.scale)
        self.stop_event = threading.Event()
        self.pending = False
        threading.Thread(target=self._run, args=(self.stop_event, self.screen), daemon=True).start()

    def stop(self):
        if self.stop_event:
            self.stop_event.set()

    @Slot(object, QImage)
    def _update(self, stop, image):
        if not stop.is_set():
            self.image = image
            self.pending = False
            self.window.update()

    def _run(self, stop, screen):
        # PrintWindow can block in another process. Keep one frame at most.
        ole = ct.windll.ole32
        initialized = ole.CoInitializeEx(None, 2) >= 0
        key = None
        static = QImage()
        live = False
        flags = 2  # PW_RENDERFULLCONTENT
        try:
            while not stop.is_set():
                source = next(_providers(screen), None)
                if source:
                    for index in range(45):
                        # Capture the first frame immediately, before loading any still image.
                        if (index or live) and stop.wait(.066):
                            return
                        if self.pending:
                            continue
                        frame = _capture(source, screen, flags)
                        if frame.isNull() and not stop.is_set():
                            # Some GDI players only support regular WM_PRINT.
                            flags = 0 if flags else 2
                            frame = _capture(source, screen, flags)
                        if stop.is_set():
                            return
                        if frame.isNull():
                            break
                        self.pending = True
                        self.ready.emit(stop, frame)
                        live = True
                    else:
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
                    key = current
                if changed or live:
                    if stop.is_set():
                        return
                    self.ready.emit(stop, static)
                    live = False
                stop.wait(3)
        finally:
            if initialized:
                ole.CoUninitialize()

    def paint(self, painter):
        painter.fillRect(self.window.rect(), QColor("black"))
        if not self.image.isNull():
            offset = self.window.pos() - self.screen.topLeft()
            painter.drawImage(self.window.rect(), self.image,
                              QRect(offset * self.scale, self.window.size() * self.scale))

