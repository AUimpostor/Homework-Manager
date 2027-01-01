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

"""仪表盘的启动时主题和颜色转换"""

import re

from config import load_config
from dashboard.resources import CONFIG_FILE


def windows_uses_dark_colors():
    """读取 Windows 应用颜色设置，读取失败时使用亮色"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
    except (ImportError, OSError):
        return False


def windows_accent_color():
    """读取 Windows 强调色，读取失败时使用当前整体预设"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\DWM") as key:
            value = winreg.QueryValueEx(key, "AccentColor")[0]
            return "#{:02x}{:02x}{:02x}".format(value & 255, (value >> 8) & 255, (value >> 16) & 255)
    except (ImportError, OSError, TypeError):
        return None


def dashboard_colors(config):
    mode = config.get("dashboard_color", "windows")
    dark = mode == "dark" or (mode == "windows" and windows_uses_dark_colors())
    accent_mode = config.get("dashboard_accent", "preset")
    accent = {
        "windows": windows_accent_color() if accent_mode == "windows" else None,
        "light": "#315E7D",
        "dark": "#69c8d0",
        "custom": config.get("dashboard_custom_accent"),
    }.get(accent_mode) or ("#69c8d0" if dark else "#315E7D")
    return dark, accent


DEFAULT_SPLASH_BACKGROUND = "#315E7D"


def splash_background(config, accent=None):
    """解析仪表盘等待画面背景色，默认使用亮色模式的强调色"""
    mode = config.get("dashboard_splash_background", "custom")
    if mode == "windows":
        return windows_accent_color() or DEFAULT_SPLASH_BACKGROUND
    if mode == "accent":
        return accent if accent is not None else dashboard_colors(config)[1]
    color = config.get("dashboard_custom_splash_background")
    if isinstance(color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        return color
    return DEFAULT_SPLASH_BACKGROUND


_config = load_config(CONFIG_FILE)
COLOR_MODE = _config.get("dashboard_color", "windows")
DARK_MODE, ACCENT = dashboard_colors(_config)
SPLASH_BACKGROUND = splash_background(_config, ACCENT)
SECONDARY_ACCENT = "#315E7D" if DARK_MODE else "#4c8db4"


def theme_color(value):
    """转换界面颜色，调用者不应传入用户选择的颜色"""
    if not isinstance(value, str):
        return value
    color = value.lower()
    if color == "#315e7d":
        return ACCENT
    if color == "#4c8db4":
        return SECONDARY_ACCENT
    if color == "#69c8d0":
        return ACCENT if DARK_MODE else value
    if not DARK_MODE:
        return value
    if not re.fullmatch(r"#[0-9a-f]{6}", color):
        return value
    rgb = [int(color[index:index + 2], 16) for index in (1, 3, 5)]
    if max(rgb) - min(rgb) > 24:
        return value
    # 反转亮度并保留原有色相，避免浅蓝灰转换成棕色
    average = sum(rgb) / 3
    return "#{:02x}{:02x}{:02x}".format(
        *(max(24, min(235, round(255 - average * 0.88 + (channel - average) * 0.5))) for channel in rgb)
    )


def theme_stylesheet(stylesheet):
    """转换静态界面样式，保留强调色和危险操作背景上的白字"""
    def convert_block(match):
        block = match.group(0)
        colored_background = bool(re.search(
            r"(?:background(?:-color)?|selection-background-color)\s*:\s*"
            r"(?:#(?:315e7d|4c8db4|69c8d0|c42b1c|b0241a)|rgba?\(\s*(?:49|76|105)\s*,)",
            block, re.IGNORECASE,
        ))

        def convert_color(color_match):
            color = color_match.group(0)
            prefix = block[max(0, color_match.start() - 25):color_match.start()]
            if (color.lower() == "#ffffff" and
                    (colored_background and re.search(r"(?:^|[;{])\s*(?:selection-)?color\s*:\s*$", prefix))):
                if DARK_MODE and re.search(r"(?:background|selection-background-color)\s*:\s*#315e7d", block, re.IGNORECASE):
                    return "#17272a"
                return color
            return theme_color(color)

        return re.sub(r"#[0-9a-fA-F]{6}\b", convert_color, block)

    return re.sub(r"\{[^{}]*\}", convert_block, stylesheet)
