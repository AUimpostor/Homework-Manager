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

import json
import urllib.request
from urllib.parse import urlsplit

from appInfo import APP_URL, IS_BRANCH, UPSTREAM_URL


PROJECT_URL = APP_URL
RELEASES_PROJECT_URL = UPSTREAM_URL.strip() if IS_BRANCH else APP_URL

GITHUB_RELEASES_API_URL = (
    "https://api.github.com/repos/{}/releases".format(urlsplit(RELEASES_PROJECT_URL).path.strip("/"))
)


def fetch_releases(url, timeout=15):
    if not url.startswith("https://github.com/"):
        raise ValueError("未设置有效的 GitHub 仓库地址")
    request = urllib.request.Request(
        "https://api.github.com/repos/{}/releases".format(urlsplit(url).path.strip("/")),
        headers={"User-Agent": "Homework-Manager", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read())
    if not isinstance(payload, list):
        raise ValueError("GitHub 返回了无法解析的版本数据")
    return [item for item in payload if isinstance(item, dict) and not item.get("draft")]


def impact_summary(impacts):
    labels = {"notice": "提示", "warning": "需要注意", "destructive": "不可逆更改", "blocking": "阻止升级"}
    details = []
    for item in impacts:
        count = f"（{item['count']} 项）" if item["count"] > 1 else ""
        details.append(f"【{labels[item['level']]}】{item['title']}{count}\n"
                       + item["description"] + ("\n" + item["suggestion"] if item.get("suggestion") else ""))
    return "\n\n".join(details)


def update_details_link(host, report):
    def show():
        labels = {"default": "补齐默认值", "set": "设置", "remove": "删除", "map": "调整选项",
                  "move": "移动", "rename": "重命名", "copy": "复制", "move_file": "移动文件",
                  "transform": "转换", "merge": "合并", "notice": "提示"}
        lines = []
        step = None
        for item in report.get("details", []):
            if item["step"] != step:
                step = item["step"]
                lines.append(f"数据结构 {step - 1} → {step}")
            operation = labels.get(item["type"], item["type"])
            path = item["path"] + (f" → {item['to']}" if item["to"] else "")
            text = f"{operation}  {path}"
            if item["title"]:
                text += "\n" + item["title"]
            lines.append(text)
        message = "\n\n".join(lines) or impact_summary(report["impacts"]) or "没有需要更新的数据"
        host.show_top_level_popup("数据更新明细", entries=[{"type": "text", "text": message}])

    return {"type": "link", "label": "查看数据更新明细", "action": show}


def notify_update(channel):
    from runtime import show_windows_notification
    from updater.packages import newer
    try:
        for item in fetch_releases(RELEASES_PROJECT_URL):
            if item.get("prerelease") and channel != "preview":
                continue
            if newer(item.get("tag_name", "")):
                show_windows_notification(f"请前往“应用”的“更新”页面查看 {item['tag_name']}", "发现新版本")
                return
    except (OSError, ValueError):
        return
