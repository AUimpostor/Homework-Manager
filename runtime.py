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
import math
import os
import subprocess
import sys
import tempfile
import time
import uuid
import winreg
from ctypes import wintypes
from pathlib import Path

from appInfo import APP_NAME
from app_icon import application_icon_path


class ComponentDirectoryWatch:
    """Monitor Windows directory changes without walking the tree."""

    def __init__(self, directory, *, recursive=True):
        self.directory = directory
        self.recursive = recursive
        self.handle = None
        self.identity = None
        api = self.api = ctypes.WinDLL("kernel32")
        api.FindFirstChangeNotificationW.argtypes = (wintypes.LPCWSTR, wintypes.BOOL, wintypes.DWORD)
        api.FindFirstChangeNotificationW.restype = wintypes.HANDLE
        api.FindNextChangeNotification.argtypes = (wintypes.HANDLE,)
        api.FindCloseChangeNotification.argtypes = (wintypes.HANDLE,)
        api.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)

    def changed(self):
        try:
            info = self.directory.stat()
        except FileNotFoundError:
            removed = self.identity is not None
            self.close()
            return removed
        except OSError:
            self.close()
            return True
        identity = (info.st_dev, info.st_ino)
        if identity != self.identity:
            self.close()
            # File and directory names, attributes, size and last write
            handle = self.api.FindFirstChangeNotificationW(str(self.directory), self.recursive, 0x1F)
            if handle and handle != wintypes.HANDLE(-1).value:
                self.handle = handle
                self.identity = identity
            return True
        result = self.api.WaitForSingleObject(self.handle, 0)
        if result == 258:  # WAIT_TIMEOUT
            return False
        if result != 0 or not self.api.FindNextChangeNotification(self.handle):
            self.close()
        return True

    def close(self):
        if self.handle:
            self.api.FindCloseChangeNotification(self.handle)
        self.handle = self.identity = None


class ScheduleWakeup:
    """Wait for shutdown, a data file change or a scheduling deadline."""

    def __init__(self, directory):
        self._stop = _create_event(None, manual_reset=True)
        if not self._stop:
            raise ctypes.WinError()
        self._watch = ComponentDirectoryWatch(directory, recursive=False)

    def set(self):
        _set_event_handle(self._stop)

    def run(self, loop):
        try:
            self._watch.changed()
            loop(self)
        finally:
            self._watch.close()
            _close_event(self._stop)

    def is_set(self):
        return _wait_for_event(self._stop, 0)

    def wait(self, seconds, *, extra_handle=None, reload_event=None):
        handles = [self._stop]
        if reload_event:
            handles.append(reload_event)
        if self._watch.handle:
            handles.append(self._watch.handle)
        else:
            seconds = min(seconds, 1)
        if extra_handle:
            handles.append(extra_handle)
        try:
            result = _wait_for_any(handles, max(1, math.ceil(seconds * 1000)))
        except OSError:
            self._watch.close()
            _wait_for_event(self._stop, 1000)
            result = None
        # Re-arm before the caller checks timestamps to avoid missing a write.
        self._watch.changed()
        return bool(reload_event and result == 1)


CONFIG_RELOAD_EVENTS = {
    "display": "Local\\displayconfigReload",
    "desktop": "Local\\HomeworkManagerDesktopConfigReload",
    "tray": "Local\\HomeworkManagerTrayConfigReload",
}
SHUTDOWN_EVENTS = {
    "component_lifecycle": "Local\\HomeworkManagerComponentLifecycleShutdown",
    "display": "Local\\displayShutdown",
    "fluent_dashboard": "Local\\fluentDashboardShutdown",
    "assignment_preview": "Local\\previewShutdown",
    "desktop": "Local\\HomeworkManagerDesktopShutdown",
    "window_helper": "Local\\HomeworkManagerWindowHelperShutdown",
}
SPLASH_EVENTS = {
    "fluent_dashboard": "Local\\fluentDashboardSplashShown",
}
INSTANCE_MUTEXES = {
    "desktop": "Local\\HomeworkManagerDesktopInstance",
    "fluent_dashboard": "Local\\fluentDashboardInstance",
}
DISPLAY_ASSIGNMENT_MAPPING = "Local\\HomeworkManagerDisplayAssignments"
DISPLAY_ASSIGNMENT_MUTEX = "Local\\HomeworkManagerDisplayAssignmentsMutex"
DISPLAY_ASSIGNMENT_CAPACITY = 8 * 1024 * 1024
DISPLAY_ASSIGNMENT_HEADER_SIZE = 12

_INSTANCE_MUTEX_HANDLES = []


def acquire_single_instance(component):
    """Keep at most one process for each named UI component on Windows."""
    if sys.platform != "win32":
        return True
    names = INSTANCE_MUTEXES
    if component not in names:
        raise ValueError("Unknown single-instance component: {}".format(component))
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.GetLastError.restype = ctypes.c_ulong
    handle = kernel32.CreateMutexW(None, False, names[component])
    if not handle:
        return True
    if kernel32.GetLastError() == 183:
        kernel32.CloseHandle(handle)
        return False
    _INSTANCE_MUTEX_HANDLES.append(handle)
    return True


def component_running(component):
    """Return True when another process already holds the component's instance mutex."""
    if sys.platform != "win32":
        return False
    name = INSTANCE_MUTEXES.get(component)
    if name is None:
        raise ValueError("Unknown single-instance component: {}".format(component))
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenMutexW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel32.OpenMutexW(0x00100000, False, name)
    if not handle:
        return False
    kernel32.CloseHandle(handle)
    return True


def desktop_icon_lists():
    """Explorer can move its desktop view between Progman and WorkerW."""
    if sys.platform != "win32":
        return
    user = ctypes.windll.user32
    find = ctypes.WINFUNCTYPE(
        wintypes.HWND, wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR
    )(("FindWindowExW", user))
    for name in ("Progman", "WorkerW"):
        host = None
        while host := find(None, host, name, None):
            view = find(host, None, "SHELLDLL_DefView", None)
            if view and (icons := find(view, None, "SysListView32", None)):
                yield wintypes.HWND(icons)


def set_desktop_icons_hidden(hidden):
    # A window property survives a board crash but disappears with Explorer's
    # list view. Never change Explorer's persistent Show desktop icons setting.
    marker = "HomeworkManager.HiddenDesktopIcons"
    found = False
    for icons in desktop_icon_lists():
        user = ctypes.windll.user32
        marked = user.GetPropW(icons, marker)
        if hidden:
            found = True
            # Check the list's own visibility even if its parent is hidden.
            if user.GetWindowLongW(icons, -16) & 0x10000000:  # WS_VISIBLE
                if not marked and not user.SetPropW(icons, marker, 1):
                    return False
                if not user.ShowWindowAsync(icons, 0):  # SW_HIDE
                    return False
        elif marked and user.ShowWindowAsync(icons, 8):  # SW_SHOWNA
            user.RemovePropW(icons, marker)
    return found


MAIN_CONTROL_EVENTS = {
    "dashboard": "Local\\HomeworkManagerOpenDashboard",
    "dashboard_page": "Local\\HomeworkManagerOpenDashboardPage",
    "exit": "Local\\HomeworkManagerExit",
    "erase_data": "Local\\HomeworkManagerEraseData",
    "restart": "Local\\HomeworkManagerRestart",
    "open": "Local\\HomeworkManagerOpen",
    # 定时推送设置变更后，通知主进程重新判定常驻服务是否启动
    "schedule": "Local\\HomeworkManagerScheduleReload",
    "desktop_started": "Local\\HomeworkManagerDesktopStarted",
}
DASHBOARD_PAGE_EVENTS = {
    "assignment": "Local\\fluentDashboardPageAssignment",
    "archive": "Local\\fluentDashboardPageArchive",
    "route": "Local\\fluentDashboardPageRoute",
}

def allow_foreground_window(process_id):
    if sys.platform == "win32":
        user32 = ctypes.windll.user32
        user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
        user32.AllowSetForegroundWindow(process_id)


def activate_window(title, timeout=2.0, *, raise_on_denied=False):
    if sys.platform != "win32":
        return False

    user32 = ctypes.windll.user32
    user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    user32.FindWindowW.restype = ctypes.c_void_p

    deadline = time.monotonic() + timeout
    while True:
        hwnd = user32.FindWindowW(None, title)
        if hwnd:
            return activate_window_handle(hwnd, raise_on_denied=raise_on_denied)
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)


def activate_window_handle(hwnd, *, raise_on_denied=False):
    if sys.platform != "win32" or not hwnd:
        return False

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.IsIconic.argtypes = [ctypes.c_void_p]
    user32.IsIconic.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [ctypes.c_void_p]
    user32.BringWindowToTop.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    user32.GetWindowThreadProcessId.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)
    ]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.AttachThreadInput.restype = wintypes.BOOL
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD

    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    elif not user32.IsWindowVisible(hwnd):
        user32.ShowWindow(hwnd, 5)  # SW_SHOW
    activated = user32.GetForegroundWindow() == hwnd
    if not activated:
        user32.BringWindowToTop(hwnd)
        activated = user32.SetForegroundWindow(hwnd)
        if raise_on_denied:
            # 跨线程激活可能异步完成，以 Windows 当前的前台窗口为准
            activated = user32.GetForegroundWindow() == hwnd
    if not activated:
        # 后台进程可能被禁止直接切换前台窗口，临时附加到前台线程后重试
        foreground = user32.GetForegroundWindow()
        foreground_thread = user32.GetWindowThreadProcessId(foreground, None)
        current_thread = kernel32.GetCurrentThreadId()
        if (
            foreground_thread
            and foreground_thread != current_thread
            and user32.AttachThreadInput(current_thread, foreground_thread, True)
        ):
            try:
                activated = user32.SetForegroundWindow(hwnd)
            finally:
                user32.AttachThreadInput(current_thread, foreground_thread, False)

    if raise_on_denied:
        # 前台焦点与窗口层级可以不同，仪表盘已经激活时也要单独提层
        activated = user32.GetForegroundWindow() == hwnd
        user32.SetWindowPos.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        user32.SetWindowPos.restype = wintypes.BOOL
        flags = 0x0013  # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
        if activated and user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, flags):  # HWND_TOP
            return True
        # 后台进程直接调整其他进程的普通窗口层级可能无效，先提升再撤销置顶
        if user32.SetWindowPos(hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, flags):  # HWND_TOPMOST
            user32.SetWindowPos(hwnd, ctypes.c_void_p(-2), 0, 0, 0, 0, flags)  # HWND_NOTOPMOST
    return bool(activated)


def enable_high_dpi():
    """Enable Windows DPI awareness before creating a Tk root window."""
    if sys.platform != "win32":
        return True
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except (AttributeError, OSError):
                return False
    return True


def configure_tk_scaling(window):
    """Set Tk's point scaling from the current display DPI."""
    import tkinter as tk

    try:
        scaling = window.winfo_fpixels("1i") / 72.0
        window.tk.call("tk", "scaling", scaling)
        return scaling
    except (AttributeError, tk.TclError):
        return 1.0


def place_window_bottom_right(window, margin_x=20, margin_y=20):
    """Place a hidden window in its monitor's work area before showing it."""
    window.withdraw()
    window.update_idletasks()
    if sys.platform != "win32":
        width = window.winfo_width()
        height = window.winfo_height()
        x = max(0, window.winfo_screenwidth() - width - margin_x)
        y = max(0, window.winfo_screenheight() - height - margin_y)
        window.geometry("+{}+{}".format(x, y))
        window.deiconify()
        return

    user32 = ctypes.windll.user32
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.MonitorFromWindow.restype = wintypes.HANDLE
    user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL

    hwnd = user32.GetAncestor(wintypes.HWND(window.winfo_id()), 2)
    if not hwnd:
        raise ctypes.WinError()

    owner = getattr(window, "master", None)
    monitor_hwnd = hwnd
    if owner is not None and owner.winfo_exists():
        monitor_hwnd = user32.GetAncestor(wintypes.HWND(owner.winfo_id()), 2)
        if not monitor_hwnd:
            raise ctypes.WinError()
    monitor = user32.MonitorFromWindow(monitor_hwnd, 2)
    if not monitor:
        raise ctypes.WinError()

    class MonitorInfo(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
        ]

    monitor_info = MonitorInfo()
    monitor_info.cbSize = ctypes.sizeof(MonitorInfo)
    if not user32.GetMonitorInfoW(monitor, ctypes.byref(monitor_info)):
        raise ctypes.WinError()

    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise ctypes.WinError()
    width = rect.right - rect.left
    height = rect.bottom - rect.top
    work_area = monitor_info.rcWork
    x = max(work_area.left, work_area.right - width - margin_x)
    y = max(work_area.top, work_area.bottom - height - margin_y)
    flags = 0x0001 | 0x0004 | 0x0010  # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
    if not user32.SetWindowPos(hwnd, None, x, y, 0, 0, flags):
        raise ctypes.WinError()
    window.deiconify()


def set_window_icon(window, module_file, default_only=True):
    if getattr(sys, "frozen", False):
        directory = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    else:
        directory = Path(module_file).resolve().parent
    icon_path = application_icon_path(directory)
    try:
        if icon_path.is_file():
            if default_only:
                window.iconbitmap(default=str(icon_path))
            else:
                window.iconbitmap(str(icon_path))
    except (OSError, runtimeError):
        pass


def enable_touch_keyboard(window):
    if sys.platform != "win32" or getattr(window, "_hwm_touch_keyboard_bound", False):
        return

    user32 = ctypes.windll.user32
    digitizer = user32.GetSystemMetrics(94)
    if not (digitizer & 0x80 and digitizer & 0x03):
        return

    get_extra_info = user32.GetMessageExtraInfo
    get_extra_info.restype = ctypes.c_size_t
    find_window = user32.FindWindowW
    find_window.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    find_window.restype = ctypes.c_void_p
    is_window_visible = user32.IsWindowVisible
    is_window_visible.argtypes = [ctypes.c_void_p]
    is_window_visible.restype = ctypes.c_bool
    common_files = os.environ.get("CommonProgramFiles", r"C:\Program Files\Common Files")
    tabtip = Path(common_files) / "Microsoft Shared" / "ink" / "TabTip.exe"
    if not tabtip.is_file():
        return

    last_launch = {"time": 0.0}

    def on_pointer_press(event):
        info = int(get_extra_info())
        if (info & 0xFFFFFF00) != 0xFF515700 or not (info & 0x80):
            return
        if event.widget.winfo_class() not in {
            "Entry", "TEntry", "Text", "TCombobox", "Spinbox", "TSpinbox"
        }:
            return

        now = time.monotonic()
        if now - last_launch["time"] < 1.0:
            return
        last_launch["time"] = now
        keyboard = find_window("IPTip_Main_Window", None)
        if keyboard and is_window_visible(keyboard):
            return
        try:
            subprocess.Popen([str(tabtip)], close_fds=True)
        except OSError:
            pass

    window.bind_all("<ButtonPress-1>", on_pointer_press, add="+")
    window._hwm_touch_keyboard_bound = True


def notify_config_saved():
    if sys.platform == "win32":
        for name in CONFIG_RELOAD_EVENTS.values():
            _signal_event(name)


def notify_display_refresh():
    if sys.platform == "win32":
        _signal_event(CONFIG_RELOAD_EVENTS["display"])


def create_display_assignment_channel():
    """Create the shared-memory channel owned by the display process."""
    if sys.platform != "win32":
        return None

    kernel32 = ctypes.windll.kernel32
    kernel32.CreateFileMappingW.restype = ctypes.c_void_p
    kernel32.CreateFileMappingW.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong,
        ctypes.c_ulong, ctypes.c_ulong, ctypes.c_wchar_p,
    ]
    kernel32.MapViewOfFile.restype = ctypes.c_void_p
    kernel32.MapViewOfFile.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
        ctypes.c_ulong, ctypes.c_size_t,
    ]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel32.CreateFileMappingW(
        ctypes.c_void_p(-1), None, 0x04, 0,
        DISPLAY_ASSIGNMENT_CAPACITY, DISPLAY_ASSIGNMENT_MAPPING,
    )
    if not handle:
        raise ctypes.WinError()
    view = kernel32.MapViewOfFile(
        handle, 0x000F001F, 0, 0, DISPLAY_ASSIGNMENT_CAPACITY
    )
    if not view:
        error = ctypes.WinError()
        kernel32.CloseHandle(handle)
        raise error
    ctypes.memset(view, 0, DISPLAY_ASSIGNMENT_HEADER_SIZE)
    return handle, view


def close_display_assignment_channel(channel):
    if channel is None or sys.platform != "win32":
        return
    handle, view = channel
    kernel32 = ctypes.windll.kernel32
    kernel32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.UnmapViewOfFile(view)
    kernel32.CloseHandle(handle)


def _lock_display_assignment_channel():
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CreateMutexW.argtypes = [
        ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p
    ]
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    kernel32.ReleaseMutex.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel32.CreateMutexW(
        None, False, DISPLAY_ASSIGNMENT_MUTEX
    )
    if not handle:
        raise ctypes.WinError()
    result = kernel32.WaitForSingleObject(handle, 5000)
    if result not in (0, 0x80):
        kernel32.CloseHandle(handle)
        raise TimeoutError("等待显示器作业 IPC 锁超时")
    return handle


def notify_display_assignments_updated(data, *, saved_file=None):
    """Publish a complete assignment snapshot without making the display reread its file."""
    if sys.platform != "win32":
        return False
    payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
    if len(payload) > DISPLAY_ASSIGNMENT_CAPACITY - DISPLAY_ASSIGNMENT_HEADER_SIZE:
        raise ValueError("作业数据超过显示器 IPC 大小限制")

    kernel32 = ctypes.windll.kernel32
    kernel32.OpenFileMappingW.restype = ctypes.c_void_p
    kernel32.OpenFileMappingW.argtypes = [
        ctypes.c_ulong, ctypes.c_bool, ctypes.c_wchar_p
    ]
    kernel32.MapViewOfFile.restype = ctypes.c_void_p
    kernel32.MapViewOfFile.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
        ctypes.c_ulong, ctypes.c_size_t,
    ]
    kernel32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.ReleaseMutex.argtypes = [ctypes.c_void_p]
    lock = _lock_display_assignment_channel()
    mapping = None
    view = None
    try:
        # 在锁内检查，避免排队期间发生的档案恢复或新编辑被旧快照覆盖
        if saved_file is not None:
            path, original = saved_file
            current = path.stat()
            if (not os.path.samestat(original, current)
                    or original.st_mtime_ns != current.st_mtime_ns
                    or original.st_size != current.st_size):
                return False
        mapping = kernel32.OpenFileMappingW(
            0x0006, False, DISPLAY_ASSIGNMENT_MAPPING
        )
        if not mapping:
            return False
        view = kernel32.MapViewOfFile(
            mapping, 0x0006, 0, 0, DISPLAY_ASSIGNMENT_CAPACITY
        )
        if not view:
            raise ctypes.WinError()
        generation = ctypes.c_ulonglong.from_address(view).value
        ctypes.memmove(view + DISPLAY_ASSIGNMENT_HEADER_SIZE, payload, len(payload))
        ctypes.c_ulong.from_address(view + 8).value = len(payload)
        ctypes.c_ulonglong.from_address(view).value = generation + 1
    finally:
        if view:
            kernel32.UnmapViewOfFile(view)
        if mapping:
            kernel32.CloseHandle(mapping)
        kernel32.ReleaseMutex(lock)
        kernel32.CloseHandle(lock)
    notify_display_refresh()
    return True


def read_display_assignment_snapshot(channel, *, after_generation=0):
    """Read the latest snapshot while holding the cross-process IPC mutex."""
    if channel is None or sys.platform != "win32":
        return None
    _handle, view = channel
    kernel32 = ctypes.windll.kernel32
    lock = _lock_display_assignment_channel()
    try:
        generation = ctypes.c_ulonglong.from_address(view).value
        length = ctypes.c_ulong.from_address(view + 8).value
        if generation <= after_generation:
            return None
        if length > DISPLAY_ASSIGNMENT_CAPACITY - DISPLAY_ASSIGNMENT_HEADER_SIZE:
            raise ValueError("显示器 IPC 作业数据长度无效")
        payload = ctypes.string_at(view + DISPLAY_ASSIGNMENT_HEADER_SIZE, length)
    finally:
        kernel32.ReleaseMutex(lock)
        kernel32.CloseHandle(lock)
    try:
        return generation, json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("显示器 IPC 作业数据无效") from error


def show_windows_notification(message, title="提醒"):
    """Show a native Windows toast without interrupting the save flow."""
    if sys.platform != "win32":
        return
    try:
        from winotify import Notification
        from appIdentity import APP_ID

        Notification(app_id=APP_ID, title=title, msg=message).show()
    except Exception:
        pass


_WINDOW_ACTION = "confirm-windows/"
_WINDOW_EVENT = "Local\\HomeworkManagerConfirmWindows-"


def handle_window_notification(argument):
    from appIdentity import APP_ID
    prefix = APP_ID.lower() + ":" + _WINDOW_ACTION
    action = argument.lower().rstrip("/")
    if not action.startswith(prefix):
        return False
    token = action[len(prefix):]
    if len(token) == 32 and all(c in "0123456789abcdef" for c in token):
        _signal_event(_WINDOW_EVENT + token)
    return True


def ask_window_elevation(token, processes):
    import re
    from appIdentity import APP_ID, notification_action_url
    from winotify import Notification

    event = _create_event(_WINDOW_EVENT + token)
    if not event:
        return None
    try:
        names = "、".join(dict.fromkeys(re.sub(r"[^\w. -]", "_", p) for p in processes))
        notice = Notification(
            app_id=APP_ID, title="要以管理员身份隐藏或最小化窗口吗？",
            msg=f"Windows 拒绝了对 {len(processes)} 个窗口的操作（{names}）",
            duration="long",
        )
        notice.add_actions("确定", notification_action_url(_WINDOW_ACTION + token))
        notice.actions.append('<action activationType="system" content="取消" arguments="dismiss" />')
        notice.show()
        return event
    except Exception:
        _close_event(event)
        return None


_EXPORT_LOCATION_ACTION = "open-export-location/"
_EXPORT_LOCATION_MAX_AGE = 7 * 24 * 60 * 60


def _export_location_directory():
    return Path(tempfile.gettempdir()) / "HomeworkManager" / "export-notifications"


def _is_export_location_token(value):
    return len(value) == 32 and all(char in "0123456789abcdef" for char in value)


def show_export_completed_notification(path):
    """Keep a per-toast file location for activation after the dashboard exits."""
    if sys.platform != "win32":
        return
    try:
        import base64
        from xml.etree import ElementTree as ET
        from appIdentity import APP_ID, notification_action_url

        directory = _export_location_directory()
        directory.mkdir(parents=True, exist_ok=True)
        cutoff = time.time() - _EXPORT_LOCATION_MAX_AGE
        for old in directory.glob("*.json"):
            if _is_export_location_token(old.stem):
                try:
                    if old.stat().st_mtime < cutoff:
                        old.unlink()
                except OSError:
                    pass

        token = uuid.uuid4().hex
        with (directory / f"{token}.json").open("x", encoding="utf-8") as handoff:
            json.dump(str(path.absolute()), handoff)

        toast = ET.Element("toast")
        binding = ET.SubElement(ET.SubElement(toast, "visual"), "binding", template="ToastGeneric")
        ET.SubElement(binding, "text").text = "导出完成"
        ET.SubElement(binding, "text").text = "档案已导出"
        actions = ET.SubElement(toast, "actions")
        ET.SubElement(
            actions, "action", activationType="protocol", content="打开所在位置",
            arguments=notification_action_url(_EXPORT_LOCATION_ACTION + token),
        )
        ET.SubElement(actions, "action", activationType="system", content="确定", arguments="dismiss")
        ET.SubElement(toast, "audio", silent="true")
        xml_data = base64.b64encode(ET.tostring(toast, encoding="utf-8")).decode("ascii")
        # PowerShell receives only encoded XML and an internally generated tag, never a file path
        script = (
            "[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime] > $null\n"
            "[Windows.UI.Notifications.ToastNotification,Windows.UI.Notifications,ContentType=WindowsRuntime] > $null\n"
            "[Windows.Data.Xml.Dom.XmlDocument,Windows.Data.Xml.Dom.XmlDocument,ContentType=WindowsRuntime] > $null\n"
            "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument\n"
            f"$xml.LoadXml([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{xml_data}')))\n"
            "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)\n"
            f"$toast.Tag = '{token[:16]}'\n"
            f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{APP_ID}').Show($toast)\n"
        )
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except Exception:
        show_windows_notification("档案已导出", "导出完成")


def handle_export_location_notification(argument):
    """Consume only location tokens generated locally; never run a URI-supplied path."""
    from appInfo import APP_ID

    prefix = f"{APP_ID}:{_EXPORT_LOCATION_ACTION}"
    if not argument.lower().startswith(prefix.lower()):
        return False
    token = argument[len(prefix):].rstrip("/")
    if not _is_export_location_token(token):
        return True
    try:
        handoff = _export_location_directory() / f"{token}.json"
        if handoff.stat().st_mtime < time.time() - _EXPORT_LOCATION_MAX_AGE:
            return True
        value = json.loads(handoff.read_text(encoding="utf-8"))
        if not isinstance(value, str):
            return True
        target = Path(value)
        if not target.is_absolute():
            return True
        if target.is_file():
            subprocess.Popen(["explorer.exe", "/select,", str(target)])
        elif target.parent.is_dir():
            os.startfile(str(target.parent))
        else:
            return True
        handoff.unlink(missing_ok=True)
    except (OSError, ValueError):
        pass
    return True


def show_restart_notification():
    if sys.platform != "win32":
        return
    try:
        from winotify import Notification
        from appIdentity import APP_ID, notification_action_url

        notification = Notification(
            app_id=APP_ID,
            title="现在重启程序吗？",
            msg="你刚刚修改了一些需要重启程序才能生效的设置",
            duration="long",
        )
        notification.add_actions("现在重启", notification_action_url("restart"))
        notification.actions.append(
            '<action activationType="system" content="稍后" arguments="dismiss" />'
        )
        notification.show()
    except Exception:
        pass


def show_archive_notice(restart_required=False):
    if sys.platform != "win32":
        return
    try:
        from winotify import Notification
        from appIdentity import APP_ID, notification_action_url
        message = f"每次保存设置时，{APP_NAME} 都会备份一份自动档案\n如果你误更改了某些设置，可在仪表盘:\\数据\\档案回滚你的设置"
        if restart_required:
            message = f"你刚刚修改了一些需要重启程序才能生效的设置\n\n另外，每次保存设置时，{APP_NAME} 都会备份一份自动档案，你可以按需恢复"
        notice = Notification(app_id=APP_ID, title="现在重启程序吗？" if restart_required else "恢复旧档案", msg=message, duration="long")
        notice.add_actions("转到档案", notification_action_url("archive-open"))
        if restart_required:
            notice.add_actions("现在重启", notification_action_url("archive-restart"))
            notice.add_actions("稍后", notification_action_url("archive-later"))
        else:
            notice.add_actions("确定", notification_action_url("archive-ack"))
        notice.show()
    except Exception:
        pass


STARTUP_REGISTRY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_VALUE_NAME = "main"


def get_display_startup_command():
    if getattr(sys, "frozen", False):
        application_dir = Path(sys.executable).resolve().parent
        main_file = application_dir / "Homework Manager.exe"
        return subprocess.list2cmdline([str(main_file), "--autostart"])
    application_dir = Path(__file__).resolve().parent
    python_executable = Path(sys.executable).with_name("pythonw.exe")
    if not python_executable.exists():
        python_executable = Path(sys.executable)
    return subprocess.list2cmdline(
        [str(python_executable), str(application_dir / "main.py"), "--autostart"]
    )


def update_display_startup(enabled):
    """按设置写入或移除“开机启动”注册表项。"""
    if sys.platform != "win32":
        return
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        STARTUP_REGISTRY_PATH,
        0,
        winreg.KEY_SET_VALUE,
    ) as startup_key:
        if enabled:
            winreg.SetValueEx(
                startup_key,
                STARTUP_VALUE_NAME,
                0,
                winreg.REG_SZ,
                get_display_startup_command(),
            )
        else:
            try:
                winreg.DeleteValue(startup_key, STARTUP_VALUE_NAME)
            except FileNotFoundError:
                pass


def _create_event(name, *, manual_reset=False):
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateEventW.restype = ctypes.c_void_p
    kernel32.CreateEventW.argtypes = [
        ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, ctypes.c_wchar_p
    ]
    event = kernel32.CreateEventW(None, manual_reset, False, name)
    if event and manual_reset:
        # A named event may already exist in the signalled state
        kernel32.ResetEvent.argtypes = [ctypes.c_void_p]
        kernel32.ResetEvent(event)
    return event


def _set_event_handle(event):
    kernel32 = ctypes.windll.kernel32
    kernel32.SetEvent.argtypes = [wintypes.HANDLE]
    if not kernel32.SetEvent(event):
        raise ctypes.WinError()


def _wait_for_any(handles, timeout_ms=0xFFFFFFFF):
    kernel32 = ctypes.windll.kernel32
    kernel32.WaitForMultipleObjects.argtypes = [
        wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE), wintypes.BOOL, wintypes.DWORD
    ]
    array = (wintypes.HANDLE * len(handles))(*handles)
    result = kernel32.WaitForMultipleObjects(len(handles), array, False, timeout_ms)
    if result == -1:
        raise ctypes.WinError()
    return result


def _wait_for_event(event, timeout_ms=0xFFFFFFFF):
    if event is None:
        return False
    kernel32 = ctypes.windll.kernel32
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    return kernel32.WaitForSingleObject(event, timeout_ms) == 0


def _close_event(event):
    if event and sys.platform == "win32":
        kernel32 = ctypes.windll.kernel32
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle(event)


def _signal_event(name):
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenEventW.restype = ctypes.c_void_p
    kernel32.OpenEventW.argtypes = [ctypes.c_ulong, wintypes.BOOL, ctypes.c_wchar_p]
    kernel32.SetEvent.argtypes = [ctypes.c_void_p]
    event = kernel32.OpenEventW(0x0002, False, name)
    if not event:
        return False
    try:
        return bool(kernel32.SetEvent(event))
    finally:
        _close_event(event)


def create_config_reload_event(component="display"):
    if sys.platform != "win32":
        return None
    return _create_event(CONFIG_RELOAD_EVENTS.get(component, component))


def wait_for_config_reload(event):
    return _wait_for_event(event)


def wait_for_display_event(shutdown_event, reload_event):
    """Wait on both events with shutdown taking precedence."""
    handles = [handle for handle in (shutdown_event, reload_event) if handle]
    if not handles:
        return None
    return handles[_wait_for_any(handles)]


def wake_display_listener(event):
    if event:
        _set_event_handle(event)


def close_config_reload_event(event):
    _close_event(event)


def create_shutdown_event(component):
    if sys.platform != "win32":
        return None
    return _create_event(SHUTDOWN_EVENTS[component], manual_reset=True)


def wait_for_shutdown(event):
    return _wait_for_event(event)


def shutdown_requested(event):
    return _wait_for_event(event, 0)


def request_shutdown(component):
    if sys.platform == "win32":
        _signal_event(SHUTDOWN_EVENTS[component])


def close_shutdown_event(event):
    _close_event(event)


def read_dashboard_page_request(config_file):
    request_file = config_file.with_name("dashboard_page_request.json")
    try:
        request = json.loads(request_file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError):
        return None
    if isinstance(request, dict) and isinstance(request.get("page"), str):
        return request["page"].strip() or None
    return None


def create_dashboard_page_event(page="assignment"):
    name = DASHBOARD_PAGE_EVENTS.get(page)
    if sys.platform != "win32" or not name:
        return None
    return _create_event(name)


def wait_for_dashboard_page(event):
    return _wait_for_event(event)


def request_dashboard_page(page="assignment", timeout=2.0):
    """请求已运行的仪表盘切换到指定页面"""
    name = DASHBOARD_PAGE_EVENTS.get(page)
    if sys.platform != "win32" or not name:
        return False

    deadline = time.monotonic() + timeout
    while not _signal_event(name):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
    return True


def create_splash_event(component):
    """创建“启动画面已显示”事件，由组件在首帧绘制完成后置位"""
    if sys.platform != "win32":
        return None
    return _create_event(SPLASH_EVENTS[component], manual_reset=True)


def set_splash_event(component):
    name = SPLASH_EVENTS.get(component)
    if sys.platform == "win32" and name is not None:
        _signal_event(name)


def wait_for_splash_event(event, timeout=8.0):
    """等待启动画面首帧事件，超时返回 False"""
    return _wait_for_event(event, max(0, int(timeout * 1000)))


def close_splash_event(event):
    _close_event(event)


def request_main_action(action):
    if sys.platform == "win32":
        return _signal_event(MAIN_CONTROL_EVENTS[action])
    return False


def create_main_control_events():
    if sys.platform != "win32":
        return {}
    events = {"stop": _create_event(None)}
    if not events["stop"]:
        raise ctypes.WinError()
    events.update({action: _create_event(name) for action, name in MAIN_CONTROL_EVENTS.items()})
    return events


def wait_for_main_action(events, timeout_ms=0xFFFFFFFF):
    active = [(action, event) for action, event in events.items() if event]
    if not active:
        return False
    actions, handles = zip(*active)
    index = _wait_for_any(handles, timeout_ms)
    return "timeout" if index == 0x102 else actions[index]  # WAIT_TIMEOUT


def stop_main_control_wait(events):
    _set_event_handle(events["stop"])


def close_main_control_events(events):
    for event in events.values():
        _close_event(event)
