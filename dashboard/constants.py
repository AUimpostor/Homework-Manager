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

from dashboard.theme import ACCENT

SENSITIVE_COMPONENT_PERMISSIONS = {
    "open_file": ("打开文件或运行应用程序", "组件可以打开文件并运行外部程序"),
    "cmd": ("运行组件包内的 CMD 脚本", "组件可以运行其包内的 CMD 脚本"),
    "powershell": ("运行组件包内的 PowerShell 脚本", "组件可以运行其包内的 PowerShell 脚本"),
    "worker": ("启动组件进程并通过 JSON 消息交互", "组件可以启动持续运行的后台进程"),
    "admin": ("以管理员权限运行程序或脚本", "组件获得其他所需权限后，可以请求以管理员身份运行程序或脚本"),
}

WINDOW_TITLE = "Homework Manager 仪表盘"

CAPTION_HEIGHT = 32

CAPTION_BUTTON_WIDTH = 46

MIN_DASHBOARD_WIDTH = 400

RESIZE_HIT_WIDTH = 8

REFERENCE_WIDTH = 1920

REFERENCE_HEIGHT = 1080

MIN_UI_SCALE = 0.9

MAX_UI_SCALE = 1.8

PAGE_TRANSITION_INPUT_LOCK_MS = 160

ASSIGNMENT_SUBJECT_NAMES = {
    "chinese": "语文", "maths": "数学", "foreign_language": "外语", "history": "历史",
    "politics": "政治", "physics": "物理", "chemistry": "化学",
    "biology": "生物", "geography": "地理", "it": "信息", "pe": "体育",
    "music": "音乐", "art": "美术", "other": "其他",
}

ASSIGNMENT_SUBJECT_GLYPHS = {
    "chinese": "\uE982", "maths": "\uE8EF", "foreign_language": "\uE774",
    "history": "\uE81C", "politics": "\uE825", "physics": "\uE781",
    "chemistry": "\uE71C", "biology": "\uE8BE", "geography": "\uE909",
    "it": "\uE99A", "pe": "\uE805", "music": "\uE8D6",
    "art": "\uE771", "other": "\uECA5",
}


def assignment_subjects(config, existing):
    from config import subject_names

    names = subject_names(config, ASSIGNMENT_SUBJECT_NAMES)
    configured = config.get("assignment_subjects")
    records = []
    for key in dict.fromkeys([*names, *existing]):
        item = configured.get(key) if isinstance(configured, dict) else None
        icon = item.get("icon") if isinstance(item, dict) else None
        records.append({
            "key": key, "name": names.get(key, key),
            "icon": icon if isinstance(icon, str) and icon else ASSIGNMENT_SUBJECT_GLYPHS.get(key, "\uE8D6"),
        })
    return records
