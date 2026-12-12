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

"""Demonstrate the component worker JSON-line protocol."""

import json
import sys


def send(message):
    sys.stdout.buffer.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


for line in sys.stdin.buffer:
    try:
        message = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        continue
    if not isinstance(message, dict):
        continue
    if message.get("type") == "shutdown":
        break
    if message.get("type") != "invoke":
        continue
    action = message.get("action")
    if action == "message":
        send({"type": "message", "title": "Worker 示例", "text": "收到参数：" + json.dumps(message.get("args", []), ensure_ascii=False)})
    elif action == "save":
        send({"type": "save_data", "values": {"note": "由 worker 更新的示例备注"}})
        send({"type": "message", "title": "Worker 示例", "text": "已请求保存示例备注"})
    elif action == "open_web":
        send({"type": "open_web", "target": "https://example.com"})
    elif action == "page":
        send({"type": "page", "id": "components_example:details"})
