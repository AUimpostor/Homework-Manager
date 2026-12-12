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

"""Run an elevated component process while its QProcess proxy remains alive."""

import ctypes
import json
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QProcess, QProcessEnvironment


def run_elevated(spec_file, parent_pid):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong)
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_ulong)
    kernel.WaitForSingleObject.restype = ctypes.c_ulong
    kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
    parent = kernel.OpenProcess(0x00100000, False, int(parent_pid))
    if not parent:
        return 1
    process = None
    try:
        spec = json.loads(Path(spec_file).read_text(encoding="utf-8"))
        if kernel.WaitForSingleObject(parent, 0) != 0x102:
            return 1
        app = QCoreApplication.instance() or QCoreApplication([])
        process = QProcess()
        environment = QProcessEnvironment()
        for key, value in spec["environment"].items():
            environment.insert(key, value)
        process.setProcessEnvironment(environment)
        process.setWorkingDirectory(spec["working_directory"])
        process.setProgram(spec["program"])
        process.setArguments(spec["arguments"])
        if spec.get("native_arguments") is not None:
            process.setNativeArguments(spec["native_arguments"])
        process.start()
        if not process.waitForStarted(10000):
            return 1
        while process.state() != QProcess.ProcessState.NotRunning:
            process.waitForFinished(200)
            if kernel.WaitForSingleObject(parent, 0) != 0x102:
                process.terminate()
                if not process.waitForFinished(1000):
                    process.kill()
                    process.waitForFinished(1000)
                return 1
        return process.exitCode()
    finally:
        if process is not None and process.state() != QProcess.ProcessState.NotRunning:
            process.kill()
            process.waitForFinished(1000)
        kernel.CloseHandle(parent)
