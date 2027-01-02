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

"""常驻进程中的自动关机调度"""

import re
import subprocess
from datetime import datetime

from config import DEFAULT_CONFIG, read_json_file, load_storage, update_storage


def read_schedule(path):
    """读取失败或配置无效时不执行关机"""
    try:
        document = read_json_file(path)
        if not isinstance(document, dict):
            return None
        enabled = document.get("auto_shutdown_enabled", DEFAULT_CONFIG["auto_shutdown_enabled"])
        at = document.get("auto_shutdown_time", DEFAULT_CONFIG["auto_shutdown_time"])
        if enabled is not True or not isinstance(at, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", at):
            return None
        return at
    except (OSError, ValueError, TypeError):
        return None


def stop_prompt(process):
    try:
        process.terminate()
    except OSError:
        pass  # 进程可能刚刚自行退出
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            process.kill()
        except OSError:
            pass
        process.wait()


def run_schedule(wakeup, config_file, storage_file, launch, shutdown, open_settings, notify,
                 now=datetime.now):
    """只在配置的分钟内提示，同一次定时不重复提示"""
    try:
        last_prompt = load_storage(storage_file).get("auto_shutdown_last_prompt")
    except (OSError, ValueError, TypeError):
        last_prompt = None
    schedule = read_schedule(config_file)
    process = None
    prompt_schedule = None
    try:
        while not wakeup.is_set():
            if wakeup.directory_changed:
                schedule = read_schedule(config_file)
            if process is not None:
                result = process.poll()
                if result is None and schedule != prompt_schedule:
                    stop_prompt(process)
                    process = None
                elif result is not None:
                    process = None
                    if result == 11:
                        open_settings()
                    elif result == 10 and not wakeup.is_set() and read_schedule(config_file) == prompt_schedule:
                        shutdown()
                    elif result not in (0, 10, 11):
                        notify("自动关机提示意外关闭，已取消本次关机")
            current = now()
            occurrence = f"{current.date().isoformat()}T{schedule}"
            if process is None and schedule and current.strftime("%H:%M") == schedule and last_prompt != occurrence:
                # 先持久化去重标记，重启程序不会在同一分钟再次执行关机
                try:
                    update_storage(storage_file, {"auto_shutdown_last_prompt": occurrence})
                    last_prompt = occurrence
                    process = launch()
                    prompt_schedule = schedule
                except (OSError, ValueError, TypeError):
                    last_prompt = occurrence
                    notify("无法显示自动关机提示，已取消本次关机")
            wakeup.wait(1)
    finally:
        if process is not None and process.poll() is None:
            stop_prompt(process)
