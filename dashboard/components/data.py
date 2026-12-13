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

"""Isolated JSON state storage for dashboard components."""

import json
import copy
import math
import os
import re
import tempfile

from config import component_custom_directory


_DATA_KEY = re.compile(r"[a-z][a-z0-9_]{0,31}")
_DATA_LIMIT = 256 * 1024
_KEY_LIMIT = 256
_DEPTH_LIMIT = 16


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"组件数据包含重复字段：{key}")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError(f"组件数据包含无效数字：{value}")


def _validate_json_value(value, depth=0):
    if depth > _DEPTH_LIMIT:
        raise ValueError("组件数据嵌套过深")
    if value is None or type(value) in (bool, int):
        return
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError("组件数据包含无效数字")
        return
    if isinstance(value, str):
        value.encode("utf-8")
        return
    if isinstance(value, list):
        for item in value:
            _validate_json_value(item, depth + 1)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("组件数据对象的键必须是文本")
            key.encode("utf-8")
            _validate_json_value(item, depth + 1)
        return
    raise ValueError("组件数据包含不支持的值类型")


def _validate_defaults(defaults):
    if not isinstance(defaults, dict) or len(defaults) > _KEY_LIMIT:
        raise ValueError("组件默认数据必须是有效的对象")
    for key, value in defaults.items():
        if not isinstance(key, str) or not _DATA_KEY.fullmatch(key):
            raise ValueError(f"无效的组件数据键：{key!r}")
        if not isinstance(value, (str, int, float, bool, list)) or (
            type(value) is float and not math.isfinite(value)
        ):
            raise ValueError(f"无效的组件数据默认值：{key}")
        _validate_json_value(value)
        if isinstance(value, list) and len(json.dumps(value, ensure_ascii=False).encode('utf-8')) > _DATA_LIMIT:
            raise ValueError(f"组件数据默认值过大：{key}")
        if isinstance(value, str) and len(value.encode("utf-8")) > _DATA_LIMIT:
            raise ValueError(f"组件数据默认值过大：{key}")


class ComponentDataStore:
    """Read and atomically update a component's own state.json file."""

    def __init__(self, application_dir, component_id, defaults=None):
        self.component_id = component_id
        self.directory = component_custom_directory(application_dir, component_id)
        self.path = self.directory / "state.json"
        if defaults is None:
            defaults = {}
        _validate_defaults(defaults)
        self.defaults = copy.deepcopy(defaults)

    def read(self):
        try:
            with self.path.open("rb") as source:
                raw = source.read(_DATA_LIMIT + 1)
        except FileNotFoundError:
            return copy.deepcopy(self.defaults)
        if len(raw) > _DATA_LIMIT:
            raise ValueError("组件数据文件过大")
        try:
            document = json.loads(
                raw.decode("utf-8-sig"),
                object_pairs_hook=_unique_keys,
                parse_constant=_reject_constant,
            )
        except RecursionError as error:
            raise ValueError("组件数据嵌套过深") from error
        if not isinstance(document, dict) or len(document) > _KEY_LIMIT:
            raise ValueError("组件数据文件必须是有效的 JSON 对象")
        for key in document:
            if not isinstance(key, str) or not _DATA_KEY.fullmatch(key):
                raise ValueError(f"无效的组件数据键：{key!r}")
        _validate_json_value(document)
        for key, default in self.defaults.items():
            if key not in document:
                continue
            value = document[key]
            if isinstance(default, bool):
                valid = type(value) is bool
            elif isinstance(default, list):
                valid = isinstance(value, list)
            elif isinstance(default, str):
                valid = isinstance(value, str)
            else:
                valid = type(value) in (int, float) and (
                    type(value) is not float or math.isfinite(value)
                )
            if not valid:
                raise ValueError(f"组件数据类型与默认值不匹配：{key}")
        result = copy.deepcopy(self.defaults)
        result.update(document)
        return result

    def write(self, updates):
        if not isinstance(updates, dict):
            raise ValueError("组件数据更新必须是 JSON 对象")
        if updates.keys() - self.defaults.keys():
            raise ValueError("组件只能写入清单声明的数据键")
        for key, value in updates.items():
            default = self.defaults[key]
            if isinstance(default, bool):
                valid = type(value) is bool
            elif isinstance(default, list):
                valid = isinstance(value, list)
            elif isinstance(default, str):
                valid = isinstance(value, str)
            else:
                valid = type(value) in (int, float) and (
                    type(value) is not float or math.isfinite(value)
                )
            if not valid:
                raise ValueError(f"组件数据类型与默认值不匹配：{key}")
            _validate_json_value(value)

        result = self.read()
        result.update(updates)
        _validate_json_value(result)
        encoded = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        if len(encoded) > _DATA_LIMIT:
            raise ValueError("组件数据文件过大")

        self.directory.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", dir=self.directory, prefix=".state-", suffix=".tmp",
                delete=False,
            ) as target:
                temporary = target.name
                target.write(encoded)
                target.flush()
                os.fsync(target.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)
        return result
