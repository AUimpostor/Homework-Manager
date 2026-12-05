# Homework Manager
# Copyright (C) 2026 AUimpostor <auimpostor@outlook.com>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.

"""External cleanup utility for Homework Manager (Windows)."""
import base64
import ctypes
import os
import shutil
import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

from appInfo import APP_ID, APP_NAME

REGISTRY_PATH = "Software\\Classes\\AppUserModelId\\" + APP_ID
UNINSTALL_REGISTRY_PATH = "Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\" + APP_ID
APPLICATION_EVENTS = (
    "Local\\HomeworkManagerExit",
    "Local\\displayShutdown",
    "Local\\fluentDashboardShutdown",
    "Local\\editorShutdown",
    "Local\\previewShutdown",
)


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


def remove_registration():
    import winreg
    for path in (REGISTRY_PATH, UNINSTALL_REGISTRY_PATH):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
        except FileNotFoundError:
            pass
    link = Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs" / (APP_NAME + ".lnk")
    link.unlink(missing_ok=True)


def request_application_shutdown():
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenEventW.argtypes = [ctypes.c_ulong, ctypes.c_bool, ctypes.c_wchar_p]
    kernel32.OpenEventW.restype = ctypes.c_void_p
    kernel32.SetEvent.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]

    for event_name in APPLICATION_EVENTS:
        event = kernel32.OpenEventW(0x0002, False, event_name)
        if event:
            try:
                if not kernel32.SetEvent(event):
                    raise ctypes.WinError()
            finally:
                kernel32.CloseHandle(event)
        elif kernel32.GetLastError() != 2:
            raise ctypes.WinError()


def wait_for_application_shutdown(timeout=30):
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenEventW.argtypes = [ctypes.c_ulong, ctypes.c_bool, ctypes.c_wchar_p]
    kernel32.OpenEventW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:
        active_events = []
        for event_name in APPLICATION_EVENTS:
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
        "'Homework Manager 卸载失败', 'OK', 'Error') | Out-Null }}"
    ).format(os.getpid(), path, executable, launcher_id)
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
    if not messagebox.askyesno("卸载 Homework Manager", message, parent=root):
        root.destroy()
        return
    if install_dir:
        try:
            request_application_shutdown()
            if not wait_for_application_shutdown():
                messagebox.showerror(
                    "无法卸载",
                    "Homework Manager 仍在运行。请关闭程序及其窗口后重试。",
                    parent=root,
                )
                root.destroy()
                return
            schedule_install_dir_removal(install_dir)
        except OSError as error:
            messagebox.showerror("无法卸载", "无法关闭或删除程序文件：{}".format(error), parent=root)
            root.destroy()
            return
    remove_registration()
    if not install_dir:
        data_dir = exe_dir() / "data"
        data_dir.exists() and shutil.rmtree(data_dir)
    root.destroy()


if __name__ == "__main__":
    main()
