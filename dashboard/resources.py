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

from pathlib import Path
import sys

from config import data_directory

DASHBOARD_ROOT = Path(__file__).resolve().parent.parent

APPLICATION_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else DASHBOARD_ROOT
)

CONFIG_FILE = data_directory(APPLICATION_DIR) / "config.json"


LICENSE_BUNDLE_DIR = (
    Path(getattr(sys, "_MEIPASS", APPLICATION_DIR)) / "distribution-licenses"
    if getattr(sys, "frozen", False)
    else APPLICATION_DIR
)


def file_stamp(path):
    try:
        stat = Path(path).stat()
        return stat.st_mtime_ns, stat.st_size
    except OSError:
        return None


def dashboard_icon_spec():
    """返回桌面和设置列表中仪表盘入口的图标来源"""
    path = Path(getattr(sys, "_MEIPASS", DASHBOARD_ROOT)) / "icon-line.svg"
    return str(path) if path.is_file() else "\ue713"
