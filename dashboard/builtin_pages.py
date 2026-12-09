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

import json
import sys

from dashboard.archives import _read_archive_json
from dashboard.resources import DASHBOARD_BUILTIN_DIR, DASHBOARD_PAGE_DIR


def _load_builtin_document(filename):
    if getattr(sys, "frozen", False):
        from _hwm_builtin_components import DOCUMENTS

        return json.loads(DOCUMENTS[filename])
    return _read_archive_json(DASHBOARD_BUILTIN_DIR / filename)


def _load_builtin_home_cards():
    prefix = "components/home_cards/"
    if getattr(sys, "frozen", False):
        from _hwm_builtin_components import DOCUMENTS

        names = sorted(name for name in DOCUMENTS if name.startswith(prefix) and name.endswith(".json"))
    else:
        names = sorted(path.relative_to(DASHBOARD_BUILTIN_DIR).as_posix()
                       for path in (DASHBOARD_BUILTIN_DIR / prefix).rglob("*.json"))
    return [_load_builtin_document(name) for name in names]


def _load_dashboard_entries(filename, bindings=None):
    if bindings is None:
        bindings = {}
    path = DASHBOARD_PAGE_DIR / filename
    location = f"components/popups/{filename[6:]}" if filename.startswith("popup/") else f"components/pages/{filename}"
    document = _load_builtin_document(location)
    entries = document.get("entries")
    if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
        raise ValueError(f"{path.name}：entries 必须是对象列表")

    def resolve(value):
        if isinstance(value, list):
            return [resolve(item) for item in value]
        if isinstance(value, dict):
            if "$binding" in value:
                name = value["$binding"]
                if len(value) != 1 or not isinstance(name, str) or name not in bindings:
                    raise ValueError(f"{path.name}：无效的页面绑定 {name!r}")
                return bindings[name]
            return {key: resolve(item) for key, item in value.items()}
        return value

    return resolve(entries)
