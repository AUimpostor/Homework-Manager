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

"""WindowProbe v1 rules and reversible hiding of matching top-level windows."""

import ctypes as ct
from ctypes import wintypes as wt
import json
import hashlib
import ntpath
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
import winreg

import runtime


REQUIRED_FIELDS = {"process", "class_name", "title"}
OPTIONAL_FIELDS = {"width", "height", "topmost", "tool_window"}


def validate_rule(rule):
    match = rule.get("match") if isinstance(rule, dict) else None
    if not isinstance(match, dict) or not REQUIRED_FIELDS <= match.keys() <= REQUIRED_FIELDS | OPTIONAL_FIELDS:
        raise ValueError("窗口规则字段不完整或包含不支持的匹配条件")
    if not all(isinstance(match[k], str) and "\0" not in match[k]
               for k in ("process", "class_name", "title")):
        raise ValueError("进程名、窗口类名和标题必须是文本")
    process = match["process"]
    if (not process.lower().endswith(".exe") or ntpath.basename(process) != process
            or not match["class_name"].strip()):
        raise ValueError("请输入带 .exe 的进程文件名和窗口类名")
    if any(type(match[k]) is not int or match[k] <= 0 for k in ("width", "height") if k in match):
        raise ValueError("宽度和高度必须是正整数")
    if any(type(match[k]) is not bool for k in ("topmost", "tool_window") if k in match) or (
        type(rule.get("enabled", False)) is not bool
    ):
        raise ValueError("窗口开关值无效")
    return {**rule, "enabled": rule.get("enabled", False),
            "match": {**match, "process": process.casefold()}}


def read_rules(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("请选择版本 1 的 WindowProbe 文件")
    rules = data.get("rules")
    if not isinstance(rules, list) or not rules:
        raise ValueError("文件中没有窗口规则")
    return [validate_rule(rule) for rule in rules]


_user = ct.WinDLL("user32")
_kernel = ct.WinDLL("kernel32")
_security = ct.WinDLL("advapi32")


def _api(name, result, *args, dll=_user):
    return ct.WINFUNCTYPE(result, *args)((name, dll))


_callback = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
_enum = _api("EnumWindows", wt.BOOL, _callback, wt.LPARAM)
_visible = _api("IsWindowVisible", wt.BOOL, wt.HWND)
_iconic = _api("IsIconic", wt.BOOL, wt.HWND)
_zoomed = _api("IsZoomed", wt.BOOL, wt.HWND)
_pid = _api("GetWindowThreadProcessId", wt.DWORD, wt.HWND, wt.LPDWORD)
_open = _api("OpenProcess", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD, dll=_kernel)
_image = _api("QueryFullProcessImageNameW", wt.BOOL, wt.HANDLE, wt.DWORD,
              wt.LPWSTR, wt.LPDWORD, dll=_kernel)
_close = _api("CloseHandle", wt.BOOL, wt.HANDLE, dll=_kernel)
_current_process = _api("GetCurrentProcess", wt.HANDLE, dll=_kernel)
_open_token = _api("OpenProcessToken", wt.BOOL, wt.HANDLE, wt.DWORD,
                   ct.POINTER(wt.HANDLE), dll=_security)
_token_info = _api("GetTokenInformation", wt.BOOL, wt.HANDLE, ct.c_int, wt.LPVOID,
                   wt.DWORD, wt.LPDWORD, dll=_security)
_is_admin = _api("IsUserAnAdmin", wt.BOOL, dll=ct.WinDLL("shell32"))
_class = _api("GetClassNameW", ct.c_int, wt.HWND, wt.LPWSTR, ct.c_int)
_text = _api("GetWindowTextW", ct.c_int, wt.HWND, wt.LPWSTR, ct.c_int)
_rect = _api("GetWindowRect", wt.BOOL, wt.HWND, wt.LPRECT)
_style = _api("GetWindowLongW", wt.LONG, wt.HWND, ct.c_int)
_show = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, ct.c_int, use_last_error=True)(
    ("ShowWindowAsync", _user))
_mark = _api("SetPropW", wt.BOOL, wt.HWND, wt.LPCWSTR, wt.HANDLE)
_get = _api("GetPropW", wt.HANDLE, wt.HWND, wt.LPCWSTR)
_remove = _api("RemovePropW", wt.HANDLE, wt.HWND, wt.LPCWSTR)


def _has_limited_token():
    token = wt.HANDLE()
    if not _open_token(_current_process(), 0x0008, ct.byref(token)):  # TOKEN_QUERY
        return False
    try:
        kind, size = wt.DWORD(), wt.DWORD()
        # TokenElevationType = 18, TokenElevationTypeLimited = 3
        return bool(_token_info(token, 18, ct.byref(kind), ct.sizeof(kind), ct.byref(size))
                    and kind.value == 3)
    finally:
        _close(token)


def _can_elevate_silently():
    # The admin prompt policy does not apply to a standard user.
    if not _has_limited_token():
        return False
    path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0,
                            winreg.KEY_QUERY_VALUE | winreg.KEY_WOW64_64KEY) as key:
            if winreg.QueryValueEx(key, "ConsentPromptBehaviorAdmin") != (0, winreg.REG_DWORD):
                return False
            # Administrator Protection has its own prompt policy.
            try:
                mode = winreg.QueryValueEx(key, "TypeOfAdminApprovalMode")
            except FileNotFoundError:
                return True  # Classic Admin Approval Mode
            return mode == (1, winreg.REG_DWORD)
    except OSError:
        return False


def _handles():
    result = []

    @_callback
    def collect(hwnd, _):
        if _visible(hwnd) and not _iconic(hwnd):
            result.append(hwnd)
        return True

    _enum(collect, 0)
    return result


def _describe(hwnd, classes):
    name = ct.create_unicode_buffer(256)
    if not _class(hwnd, name, len(name)) or name.value not in classes:
        return None
    pid = wt.DWORD()
    if not _pid(hwnd, ct.byref(pid)) or pid.value == os.getpid():
        return None
    handle = _open(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        path = ct.create_unicode_buffer(32768)
        if not _image(handle, 0, path, ct.byref(wt.DWORD(len(path)))):
            return None
        process = ntpath.basename(path.value).casefold()
    finally:
        _close(handle)
    if process in {"explorer.exe", "dwm.exe", "winlogon.exe", "homework manager.exe"}:
        return None
    title = ct.create_unicode_buffer(32768)
    _text(hwnd, title, len(title))
    rect = wt.RECT()
    if not _rect(hwnd, ct.byref(rect)):
        return None
    style = _style(hwnd, -20)
    return dict(process=process, class_name=name.value, title=title.value,
                width=rect.right - rect.left, height=rect.bottom - rect.top,
                topmost=bool(style & 8), tool_window=bool(style & 0x80))


def _owner(hwnd):
    pid = wt.DWORD()
    thread = _pid(hwnd, ct.byref(pid))
    name = ct.create_unicode_buffer(256)
    if thread and _class(hwnd, name, len(name)):
        return pid.value, thread, name.value
    return None


class WindowRules:
    def __init__(self, notify=None):
        self.notify = notify
        self.denied = set()
        self.requests = {}
        self.leases = []
        self.rules = []
        self.hidden = set()
        self.pending_hide = set()
        self.minimized = {}
        # A destroyed HWND loses its property even if Windows reuses the number.
        self.marker = f"HomeworkManager.Hidden.{os.getpid()}"

    def configure(self, rules):
        self.rules = []
        for item in rules if isinstance(rules, list) else ():
            try:
                rule = validate_rule(item)
            except ValueError:
                continue
            if rule["enabled"]:
                self.rules.append(rule["match"])

    def sync(self, allowed=None):
        if not self.rules:
            return
        self._check_requests()
        blocked = {}
        classes = {match["class_name"] for match in self.rules}
        # ShowWindowAsync only queues the request. Check it on the next scan.
        still_visible = set()
        for hwnd in self.hidden.copy():
            if _get(hwnd, self.marker) != 1:
                self.hidden.remove(hwnd)
            elif _visible(hwnd):
                self.hidden.remove(hwnd)
                _remove(hwnd, self.marker)
                if hwnd in self.pending_hide:
                    still_visible.add(hwnd)
        self.pending_hide.clear()
        for hwnd, (owner, _) in list(self.minimized.items()):
            if not _iconic(hwnd) or _owner(hwnd) != owner:
                del self.minimized[hwnd]
        for hwnd in _handles():
            if allowed is not None and hwnd not in allowed:
                continue
            info = _describe(hwnd, classes)
            if not info or not any(rule.items() <= info.items() for rule in self.rules):
                continue
            if not _visible(hwnd) or _iconic(hwnd):
                continue
            if hwnd in self.denied:
                continue
            if hwnd not in still_visible and _mark(hwnd, self.marker, 1):
                if _show(hwnd, 0):  # SW_HIDE
                    self.hidden.add(hwnd)
                    self.pending_hide.add(hwnd)
                    continue
                _remove(hwnd, self.marker)
            # Without a property marker, only minimize so the user can recover
            # the window independently. Never force a foreign thread to minimize.
            owner = _owner(hwnd)
            maximized = bool(_zoomed(hwnd))
            if not owner or not _visible(hwnd) or _iconic(hwnd):
                continue
            ct.set_last_error(0)
            if _show(hwnd, 7):  # SW_SHOWMINNOACTIVE
                self.minimized[hwnd] = (owner, maximized)
            elif ct.get_last_error() == 5 and self.notify:
                self.denied.add(hwnd)
                blocked[hwnd] = (owner, info)
        if blocked:
            if _is_admin():
                # The attempted operations already ran with administrator rights.
                runtime.show_windows_notification("已使用管理员权限，Windows 仍拒绝了窗口操作", "桌面")
                return
            token = secrets.token_hex(16)
            if _can_elevate_silently():
                self._start_helper(token, blocked)
                return
            event = self.notify(token, [info["process"] for _, info in blocked.values()])
            if event:
                self.requests[token] = (event, time.monotonic() + 120, blocked)

    def _check_requests(self):
        for token, (event, deadline, blocked) in list(self.requests.items()):
            expired = time.monotonic() >= deadline
            if not expired and not runtime._wait_for_event(event, 0):
                continue
            runtime._close_event(event)
            del self.requests[token]
            if not expired:
                self._start_helper(token, blocked)

    def _start_helper(self, token, blocked):
        targets = [f"{h}:{_identity(owner, info)}" for h, (owner, info) in blocked.items()
                   if _visible(h) and not _iconic(h) and _owner(h) == owner
                   and _describe(h, {owner[2]}) == info]
        if not targets:
            return
        lease = runtime._create_event(_LEASE + token)
        if not lease:
            return
        try:
            _launch_helper(token, ",".join(targets))
        except OSError as error:
            runtime._close_event(lease)
            if error.winerror != 1223:
                runtime.show_windows_notification("无法启动窗口管理助手", "桌面")
        else:
            self.leases.append(lease)

    def stop(self):
        for event, _, _ in self.requests.values():
            runtime._close_event(event)
        self.requests.clear()
        self.denied.clear()
        for lease in self.leases:
            runtime._close_event(lease)
        self.leases.clear()
        for hwnd in self.hidden:
            if _remove(hwnd, self.marker) == 1:
                _show(hwnd, 8)  # SW_SHOWNA, also queued behind pending hides
        self.hidden.clear()
        self.pending_hide.clear()
        for hwnd, (owner, maximized) in self.minimized.items():
            if _owner(hwnd) == owner and _visible(hwnd):
                _show(hwnd, 3 if maximized else 4)  # SW_SHOWMAXIMIZED / SW_SHOWNOACTIVATE
        self.minimized.clear()
        self.rules.clear()


_LEASE = "Local\\HomeworkManagerWindows-"
_open_event = _api("OpenEventW", wt.HANDLE, wt.DWORD, wt.BOOL, wt.LPCWSTR, dll=_kernel)


def _identity(owner, info):
    # Only numeric handles and fingerprints cross the elevation boundary.
    payload = json.dumps([owner, info], sort_keys=True).encode()
    return hashlib.sha256(payload).hexdigest()


def _launch_helper(token, targets):
    args = ["--window-helper", token, targets]
    if not getattr(sys, "frozen", False):
        args.insert(0, str(Path(__file__).resolve().with_name("main.py")))
    os.startfile(sys.executable, "runas", subprocess.list2cmdline(args),
                 str(Path(sys.executable).parent), 0)


def _lease_alive(token):
    # Do not hold a reference between checks: parent exit must release the lease.
    handle = _open_event(0x00100000, False, _LEASE + token)
    if not handle:
        return False
    _close(handle)
    return True


def run_window_helper(token, targets):
    if len(token) != 32 or not all(c in "0123456789abcdef" for c in token):
        return
    if not _lease_alive(token):
        return
    approved = {}
    for target in targets.split(","):
        raw, _, digest = target.partition(":")
        if not raw.isdecimal() or len(raw) > 16:
            return
        hwnd = int(raw)
        owner = _owner(hwnd)
        info = _describe(hwnd, {owner[2]}) if owner else None
        if info and _identity(owner, info) == digest and _visible(hwnd) and not _iconic(hwnd):
            approved[hwnd] = (owner, info)
    if not approved:
        return
    manager = WindowRules()
    manager.configure([{"enabled": True, "match": info} for _, info in approved.values()])
    shutdown = runtime.create_shutdown_event("window_helper")
    try:
        while approved and _lease_alive(token) and not runtime.shutdown_requested(shutdown):
            for h, (owner, _) in list(approved.items()):
                if _owner(h) != owner:
                    del approved[h]
            manager.sync(approved)
            for _ in range(10):
                if runtime._wait_for_event(shutdown, 200) or not _lease_alive(token):
                    return
    finally:
        manager.stop()
        runtime.close_shutdown_event(shutdown)
