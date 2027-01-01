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

"""Lightweight definitions shared by the runtime and uninstaller."""

import subprocess
import sys
import tempfile
from pathlib import Path

from appInfo import application_dir

SHUTDOWN_EVENTS = {
    "component_lifecycle": "Local\\HomeworkManagerComponentLifecycleShutdown",
    "display": "Local\\displayShutdown",
    "dashboard": "Local\\dashboardShutdown",
    "assignment_preview": "Local\\previewShutdown",
    "desktop": "Local\\HomeworkManagerDesktopShutdown",
    "window_helper": "Local\\HomeworkManagerWindowHelperShutdown",
}
MAIN_CONTROL_EVENTS = {
    "dashboard": "Local\\HomeworkManagerOpenDashboard",
    "dashboard_page": "Local\\HomeworkManagerOpenDashboardPage",
    "exit": "Local\\HomeworkManagerExit",
    "erase_data": "Local\\HomeworkManagerEraseData",
    "restart": "Local\\HomeworkManagerRestart",
    "open": "Local\\HomeworkManagerOpen",
    "schedule": "Local\\HomeworkManagerScheduleReload",
    "desktop_started": "Local\\HomeworkManagerDesktopStarted",
}
STARTUP_REGISTRY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_VALUE_NAME = "main"


def _export_location_directory():
    return Path(tempfile.gettempdir()) / "HomeworkManager" / "export-notifications"


def _is_export_location_token(value):
    return len(value) == 32 and all(char in "0123456789abcdef" for char in value)


def get_display_startup_command():
    directory = application_dir()
    if getattr(sys, "frozen", False):
        main_file = directory / "Homework Manager.exe"
        return subprocess.list2cmdline([str(main_file), "--autostart"])
    python_executable = Path(sys.executable).with_name("pythonw.exe")
    if not python_executable.exists():
        python_executable = Path(sys.executable)
    return subprocess.list2cmdline(
        [str(python_executable), str(directory / "main.py"), "--autostart"]
    )
