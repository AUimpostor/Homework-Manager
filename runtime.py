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
from contextlib import ExitStack
import json
import math
import mmap
import os
import subprocess
import sys
import time
import uuid
import winreg
from ctypes import wintypes
from pathlib import Path

from appInfo import APP_NAME
from uninstall_shared import (
    MAIN_CONTROL_EVENTS, SHUTDOWN_EVENTS, STARTUP_REGISTRY_PATH, STARTUP_VALUE_NAME,
    _export_location_directory, _is_export_location_token, get_display_startup_command,
)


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
        self.directory_changed = True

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
            seconds = 1 if seconds is None else min(seconds, 1)
        if extra_handle:
            handles.append(extra_handle)
        try:
            timeout = 0xFFFFFFFF if seconds is None else max(1, math.ceil(seconds * 1000))
            result = _wait_for_any(handles, timeout)
        except OSError:
            self._watch.close()
            _wait_for_event(self._stop, 1000)
            result = None
        # Re-arm before the caller checks timestamps to avoid missing a write.
        self.directory_changed = result != 258 or not self._watch.handle
        if self.directory_changed:
            self._watch.changed()
        return bool(reload_event and result == 1)


CONFIG_RELOAD_EVENTS = {
    "display": "Local\\displayconfigReload",
    "desktop": "Local\\HomeworkManagerDesktopConfigReload",
    "tray": "Local\\HomeworkManagerTrayConfigReload",
}
SPLASH_TIMEOUT = 8
_SPLASH_PREFIX = "Local\\HomeworkManagerSplash-"
INSTANCE_MUTEXES = {
    "desktop": "Local\\HomeworkManagerDesktopInstance",
    "dashboard": "Local\\dashboardInstance",
}
ASSIGNMENT_EVENTS = {
    "display": "Local\\HomeworkManagerDisplayAssignmentsChanged",
    "desktop": "Local\\HomeworkManagerDesktopAssignmentsChanged",
}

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


DASHBOARD_PAGE_EVENTS = {
    "assignment": "Local\\dashboardPageAssignment",
    "archive": "Local\\dashboardPageArchive",
    "route": "Local\\dashboardPageRoute",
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


def notify_config_saved():
    if sys.platform == "win32":
        for name in CONFIG_RELOAD_EVENTS.values():
            _signal_event(name)


def notify_document_saved(filename):
    if sys.platform != "win32":
        return
    if filename == "config.json":
        notify_config_saved()
    elif filename == "assignment.json":
        for name in ASSIGNMENT_EVENTS.values():
            _signal_event(name)


def create_assignment_event(component):
    if sys.platform == "win32":
        return _create_event(ASSIGNMENT_EVENTS[component])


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


def wait_for_display_event(shutdown_event, reload_event, assignment_event=None, splash_event=None,
                           tray_event=None):
    """Wait for shutdown or document changes with shutdown taking precedence."""
    handles = [handle for handle in (shutdown_event, reload_event, assignment_event,
                                     splash_event, tray_event) if handle]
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


TRAY_RESULT_MESSAGE = 0x8000 + 42  # WM_APP
_TRAY_PREFIX = "Local\\HomeworkManagerTray-"


def tray_mapping(host):
    return mmap.mmap(-1, 65536, tagname=_TRAY_PREFIX + "mapping-" + host)


def create_tray_event(key):
    return _create_event(_TRAY_PREFIX + key)


def signal_tray_event(key):
    return _signal_event(_TRAY_PREFIX + key)


def close_tray_event(event):
    _close_event(event)


def confirm_tray_menu(host, token, mapping):
    key = f"{host}-{token}"
    show = create_tray_event(key + "-show")
    try:
        mapping[:4] = os.getpid().to_bytes(4, "little")
        return bool(show and signal_tray_event(key) and _wait_for_event(show, 200))
    finally:
        _close_event(show)


def _tray_icon_mapping(token, index, size):
    return mmap.mmap(-1, size, tagname=f"{_TRAY_PREFIX}icon-{token}-{index}")


def read_tray_icon(token, index, spec):
    if spec is None or isinstance(spec, str) and len(spec) == 1:
        return spec
    kind, size = spec
    if kind not in ("svg", "ico") or not isinstance(size, int) or not 0 < size <= 1024 * 1024:
        raise ValueError("无效的托盘图标")
    with _tray_icon_mapping(token, index, size) as mapping:
        data = mapping[:]
    return {kind: data.decode("utf-8") if kind == "svg" else data}


def request_tray_menu(hwnd, token, labels):
    # 图标可能超过消息区容量，单独共享已校验的内容，宿主无需重新扫描组件
    with ExitStack() as stack:
        rows = []
        for index, (label, key, spec) in enumerate(labels, 1):
            if isinstance(spec, dict):
                kind, data = next(iter(spec.items()))
                if kind == "svg":
                    data = data.encode("utf-8")
                mapping = stack.enter_context(_tray_icon_mapping(token, index, len(data)))
                mapping[:] = data
                spec = (kind, len(data))
            rows.append((label, key, spec))
        return _send_tray_menu(hwnd, token, rows)


def _send_tray_menu(hwnd, token, labels):
    """宿主备好选单后才授权显示，超时请求不能与原生选单同时弹出"""
    payload = json.dumps([hwnd, token, labels], ensure_ascii=False).encode("utf-8")
    for host in ("desktop", "display"):
        key = f"{host}-{token}"
        ready = create_tray_event(key)
        try:
            with tray_mapping(host) as mapping:
                if not ready or len(payload) + 5 > len(mapping):
                    return False
                mapping[4:5 + len(payload)] = payload + b"\0"
                if not signal_tray_event(host) or not _wait_for_event(ready, 400):
                    continue
                pid = int.from_bytes(mapping[:4], "little")
                ctypes.windll.user32.AllowSetForegroundWindow(pid)
                if signal_tray_event(key + "-show"):
                    return True
        finally:
            _close_event(ready)
    return False


def splash_mapping(key):
    """托盘按宿主发布启动编号，宿主按启动编号发布首帧位置"""
    return mmap.mmap(-1, 1024, tagname=_SPLASH_PREFIX + "mapping-" + key)


def create_splash_event(key, *, ready=False):
    return _create_event(_SPLASH_PREFIX + key, manual_reset=ready)


def open_splash_event(token):
    # 只有托盘创建本次启动事件，迟到的请求不能重建已经结束的会话
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenEventW.restype = wintypes.HANDLE
    kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    return kernel32.OpenEventW(0x00100000, False, _SPLASH_PREFIX + token)


def set_splash_event(key):
    return _signal_event(_SPLASH_PREFIX + key)


def wait_for_splash_event(event, timeout=0):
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
