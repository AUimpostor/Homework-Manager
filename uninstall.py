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

"""External cleanup utility for Homework Manager (Windows)."""

import base64
import ctypes
import os
import errno
import re
import shutil
import stat
import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

from appInfo import APP_ID, APP_NAME
from runtime import (
    MAIN_CONTROL_EVENTS, SHUTDOWN_EVENTS, STARTUP_REGISTRY_PATH, STARTUP_VALUE_NAME,
    _export_location_directory, _is_export_location_token, get_display_startup_command,
)

REGISTRY_PATH = "Software\\Classes\\AppUserModelId\\" + APP_ID
UNINSTALL_REGISTRY_PATH = "Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\" + APP_ID
PROTOCOL_REGISTRY_PATH = "Software\\Classes\\" + APP_ID
APPLICATION_EVENTS = (MAIN_CONTROL_EVENTS["exit"], *SHUTDOWN_EVENTS.values())


def exe_dir():
    """Directory containing the running executable (frozen) or this script (source)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def find_install_dir():
    """In a frozen release, Uninstall.exe sits inside the app directory."""
    here = exe_dir()
    candidates = (here / APP_NAME, here)
    for path in candidates:
        if (path / (APP_NAME + ".exe")).is_file() and (path / "_internal").exists():
            return path
        if (path / (APP_NAME + ".exe")).is_file() and (path / "icon.ico").is_file():
            return path
    return None


def startup_command_matches(value, install_dir):
    if not isinstance(value, str):
        return False
    if install_dir is None and not getattr(sys, "frozen", False):
        return value.strip().casefold() == get_display_startup_command().casefold()
    if install_dir is None:
        return False
    match = re.fullmatch(r'\s*(?:"([^"]+)"|(.+?))\s+--autostart\s*', value, re.IGNORECASE)
    if not match:
        return False
    target = match.group(1) or match.group(2)
    return os.path.normcase(os.path.normpath(target)) == os.path.normcase(
        os.path.normpath(str(install_dir / (APP_NAME + ".exe")))
    )


def remove_registration(install_dir=None):
    import winreg
    errors = []
    for path in (
        PROTOCOL_REGISTRY_PATH + "\\shell\\open\\command",
        PROTOCOL_REGISTRY_PATH + "\\shell\\open",
        PROTOCOL_REGISTRY_PATH + "\\shell",
        PROTOCOL_REGISTRY_PATH, REGISTRY_PATH, UNINSTALL_REGISTRY_PATH,
    ):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
        except FileNotFoundError:
            pass
        except OSError as error:
            errors.append("{}: {}".format(path, error))
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_REGISTRY_PATH, 0,
                            winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
            value, _ = winreg.QueryValueEx(key, STARTUP_VALUE_NAME)
            # The value name is generic, so only remove our own command.
            if startup_command_matches(value, install_dir):
                winreg.DeleteValue(key, STARTUP_VALUE_NAME)
    except FileNotFoundError:
        pass
    except OSError as error:
        errors.append("开机启动项: {}".format(error))
    try:
        link = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs" / (APP_NAME + ".lnk")
        link.unlink(missing_ok=True)
    except (OSError, KeyError) as error:
        errors.append("开始菜单快捷方式: {}".format(error))
    return errors


def remove_temporary_files():
    errors = []
    directory = _export_location_directory()
    try:
        # Do not traverse a redirected directory or remove unrelated files.
        for parent in (directory.parent, directory):
            try:
                attributes = parent.lstat().st_file_attributes
            except FileNotFoundError:
                continue
            if attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                errors.append("临时目录为重解析点，已跳过清理: {}".format(parent))
                break
        else:
            parent = None
        if parent is None and directory.is_dir():
            for path in directory.iterdir():
                if path.suffix == ".json" and _is_export_location_token(path.stem):
                    try:
                        path.unlink()
                    except OSError as error:
                        errors.append("{}: {}".format(path, error))
            for parent in (directory, directory.parent):
                try:
                    parent.rmdir()
                except OSError as error:
                    if error.errno not in (errno.ENOTEMPTY, errno.EEXIST) and getattr(error, "winerror", None) != 145:
                        errors.append("{}: {}".format(parent, error))
    except OSError as error:
        errors.append("{}: {}".format(directory, error))
    splash = directory.parent.parent / "homework-manager-splash.png"
    try:
        splash.unlink(missing_ok=True)
    except OSError as error:
        errors.append("{}: {}".format(splash, error))
    return errors


def request_application_shutdown(events=APPLICATION_EVENTS):
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenEventW.argtypes = [ctypes.c_ulong, ctypes.c_bool, ctypes.c_wchar_p]
    kernel32.OpenEventW.restype = ctypes.c_void_p
    kernel32.SetEvent.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]

    for event_name in events:
        event = kernel32.OpenEventW(0x0002, False, event_name)
        if event:
            try:
                if not kernel32.SetEvent(event):
                    raise ctypes.WinError()
            finally:
                kernel32.CloseHandle(event)
        elif kernel32.GetLastError() != 2:
            raise ctypes.WinError()


def wait_for_application_shutdown(timeout=30, events=APPLICATION_EVENTS):
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenEventW.argtypes = [ctypes.c_ulong, ctypes.c_bool, ctypes.c_wchar_p]
    kernel32.OpenEventW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:
        active_events = []
        for event_name in events:
            event = kernel32.OpenEventW(0x00100000, False, event_name)
            if event:
                active_events.append(event)
                kernel32.CloseHandle(event)
            elif kernel32.GetLastError() != 2:
                raise ctypes.WinError()
        if not active_events:
            return True
        time.sleep(0.2)
    return False


def shutdown_application():
    main_event = (MAIN_CONTROL_EVENTS["exit"],)
    request_application_shutdown(main_event)
    if not wait_for_application_shutdown(events=main_event):
        return False
    component_events = tuple(SHUTDOWN_EVENTS.values())
    request_application_shutdown(component_events)
    return wait_for_application_shutdown(events=component_events)


def schedule_install_dir_removal(install_dir):
    path = str(install_dir).replace("'", "''")
    executable = str(Path(sys.executable).resolve()).replace("'", "''")
    launcher_id = os.getppid() if getattr(sys, "frozen", False) else 0
    script = (
        "$processIds = @({0}); $target = '{1}'; $executable = '{2}'; "
        "$launcher = Get-Process -Id {3} -ErrorAction SilentlyContinue; "
        "if ($launcher -and $launcher.Path -ieq $executable) "
        "{{ $processIds += {3} }}; "
        "foreach ($processId in $processIds) "
        "{{ while (Get-Process -Id $processId -ErrorAction SilentlyContinue) "
        "{{ Start-Sleep -Milliseconds 250 }} }}; "
        "$removed = $false; "
        "for ($attempt = 0; $attempt -lt 120; $attempt++) "
        "{{ try {{ Remove-Item -LiteralPath $target -Recurse -Force -ErrorAction Stop; "
        "$removed = $true; break }} "
        "catch {{ Start-Sleep -Milliseconds 500 }} }}; "
        "if (-not $removed) {{ Add-Type -AssemblyName System.Windows.Forms; "
        "[System.Windows.Forms.MessageBox]::Show("
        "'无法删除程序目录，请关闭相关程序后手动删除：' + $target, "
        "'{4} 卸载失败', 'OK', 'Error') | Out-Null }}"
    ).format(os.getpid(), path, executable, launcher_id, APP_NAME.replace("'", "''"))
    encoded_script = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    subprocess.Popen(
        [
            "powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
            "-EncodedCommand", encoded_script,
        ],
        creationflags=0x08000000,
        cwd=str(install_dir.parent),
    )


def main():
    if sys.platform != "win32":
        raise RuntimeError("此卸载程序仅支持 Windows。")
    root = tk.Tk()
    root.withdraw()
    install_dir = find_install_dir()
    if install_dir is None:
        message = "未找到可确认的 PyInstaller 发布目录。要清理注册信息及 ./data/ 目录吗？"
    else:
        message = "选择“确定”，将删除以下项目及其中全部数据：\n\n{}\n\n并清理注册信息和开始菜单快捷方式。此操作不可撤销。".format(install_dir)
    if not messagebox.askyesno(f"卸载 {APP_NAME}", message, parent=root):
        root.destroy()
        return
    try:
        if not shutdown_application():
            messagebox.showerror(
                "无法卸载",
                f"{APP_NAME} 仍在运行，请关闭程序及其窗口后重试",
                parent=root,
            )
            root.destroy()
            return
        if install_dir:
            schedule_install_dir_removal(install_dir)
    except OSError as error:
        messagebox.showerror("无法卸载", "无法关闭或删除程序文件：{}".format(error), parent=root)
        root.destroy()
        return
    errors = remove_registration(install_dir) + remove_temporary_files()
    if not install_dir:
        data_dir = exe_dir() / "data"
        try:
            if data_dir.exists():
                shutil.rmtree(data_dir)
        except OSError as error:
            errors.append("{}: {}".format(data_dir, error))
    if errors:
        messagebox.showwarning("卸载清理未完成", "部分项目无法清理：\n\n" + "\n".join(errors), parent=root)
    root.destroy()


if __name__ == "__main__":
    main()
