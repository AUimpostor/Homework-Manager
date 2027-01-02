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

"""按清单顺序模拟迁移，只有安装程序可以将结果写到离线副本"""

from collections import Counter
from copy import deepcopy
import hashlib
import json
import ntpath
from pathlib import PureWindowsPath

from appInfo import APP_VERSION, resource_dir
from config import read_json_file, save_assignment_data, save_config
from updater.evaluator import expression

BASELINE = "v1.7-Beta"
LEVELS = ("silent", "notice", "warning", "destructive", "blocking")
MISSING = object()


def reserved(part):
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(part)
    return PureWindowsPath(part).is_reserved() or any(ch in '*?"<>|' or ord(ch) < 32 for ch in part)


def safe_name(name):
    if (not isinstance(name, str) or not name or "\\" in name or ":" in name
            or any(part in ("", ".", "..") or part.endswith((" ", "."))
                   or reserved(part) for part in name.split("/"))):
        raise ValueError(f"无效的相对路径 {name}")
    return name


def data_name(name):
    if (not safe_name(name).endswith(".json") or name != name.lower()
            or name == "schema.json" or name.startswith("backup/")):
        raise ValueError(f"禁止迁移此文件 {name}")
    return name


def validate_impact(impact, minimum="silent"):
    level = impact["level"]
    if LEVELS.index(level) < LEVELS.index(minimum):
        raise ValueError("迁移影响等级不足")
    if level != "silent" and not all(isinstance(impact.get(k), str) and impact[k].strip()
                                     for k in ("title", "description")):
        raise ValueError("请说明具体的变更和影响")
    if not isinstance(impact.get("suggestion", ""), str):
        raise ValueError("迁移建议必须是文本")


def validate_operation(op):
    kind = op["type"]
    if kind not in {"rename", "move", "copy", "remove", "set", "default", "transform",
                    "map", "merge", "foreach", "condition", "move_file"}:
        raise ValueError(f"未知迁移动作 {kind}")
    if kind == "move_file":
        data_name(op["to"])
    elif kind in ("move", "copy", "rename"):
        for field in ("from", "to"):
            validate_path(op[field])
        if "to_file" in op:
            data_name(op["to_file"])
    else:
        validate_path(op["path"])
    if kind in ("set", "default", "merge") and "value" not in op:
        raise ValueError("缺少迁移值")
    if kind == "map" and not isinstance(op.get("values"), dict):
        raise ValueError("缺少映射表")
    if kind in ("transform", "condition") or "expression" in op:
        if kind not in ("transform", "condition", "move", "copy"):
            raise ValueError("此动作不支持表达式")
        expression(op["expression"])
    if kind in ("foreach", "condition"):
        if kind == "condition" and "source_file" in op:
            data_name(op["source_file"])
        for child in op["operations"]:
            if "to_file" in child or child["type"] == "move_file":
                raise ValueError("嵌套操作不能移动文件")
            validate_operation(child)
    if op.get("conflict", "error") not in ("error", "overwrite"):
        raise ValueError("未知的目标冲突策略")
    if kind in ("remove", "set", "map", "transform") or op.get("conflict") == "overwrite" or (
            kind == "move" and "expression" in op):
        validate_impact(op["impact"], "destructive")
    elif "impact" in op:
        validate_impact(op["impact"])


def validate_path(path):
    if not isinstance(path, str) or not all(path.split(".")):
        raise ValueError("无效的字段路径")


def load_rules(directory=None):
    directory = directory or resource_dir() / "updater" / "migrations"
    manifest = read_json_file(directory / "manifest.json")
    names = manifest["rules"]
    if (manifest["baseline"] != BASELINE or type(manifest["schema_version"]) is not int
            or not isinstance(names, list) or manifest["schema_version"] != len(names)
            or names != [f"{i:04}.json" for i in range(1, len(names) + 1)]
            or set(names) != {p.name for p in directory.glob("*.json")} - {"manifest.json"}):
        raise ValueError("迁移清单与基线或规则文件不匹配")
    rules = []
    for index, name in enumerate(names):
        rule = read_json_file(directory / safe_name(name))
        if (type(rule["from"]) is not int or type(rule["to"]) is not int
                or rule["from"] != index or rule["to"] != index + 1):
            raise ValueError(f"迁移链不连续 {name}")
        for impact in rule.get("impacts", []):
            validate_impact(impact, "notice")
        for target in rule.get("targets", []):
            data_name(target["file"])
            for op in target["operations"]:
                validate_operation(op)
        rules.append(rule)
    return rules


def schema(data):
    path = data / "schema.json"
    version = read_json_file(path)["schema_version"] if path.exists() else 0
    if type(version) is not int or version < 0:
        raise ValueError("数据结构版本无效")
    return version


def stamp(data, version):
    path = data / "schema.json"
    temp = data / "schema.json.updating"
    temp.write_text(json.dumps({"schema_version": version, "app_version": APP_VERSION}),
                    encoding="utf-8")
    temp.replace(path)


def field(obj, path, create=False):
    *parents, key = path.split(".")
    for part in parents:
        if not isinstance(obj, dict):
            raise ValueError(f"字段不是对象 {path}")
        if part not in obj:
            if not create:
                return {}, key
            obj[part] = {}
        obj = obj[part]
    if not isinstance(obj, dict):
        raise ValueError(f"字段不是对象 {path}")
    return obj, key


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True)


class Migration:
    def __init__(self, data, rules):
        self.data = data
        self.start = schema(data)
        self.end = len(rules)
        if self.start > self.end:
            raise ValueError("当前数据结构高于目标版本，无法降级")
        self.documents = {}
        self.original = {}
        self.impacts = {}
        self.origins = {}
        self.changes = 0
        self.details = []
        # 即便本次没有迁移规则，损坏的核心数据也不能被当作全新安装
        for name in ("config.json", "assignment.json"):
            self.document(name)
        for index, rule in enumerate(rules[self.start:], self.start):
            self.step = index + 1
            for number, impact in enumerate(rule.get("impacts", [])):
                self.record((index, number), impact)
            for target in rule.get("targets", []):
                name = target["file"]
                obj = self.document(name)
                if obj is None:
                    continue
                for op in target["operations"]:
                    if op["type"] == "move_file":
                        dest = op["to"]
                        if self.document(dest) is not None:
                            raise ValueError(f"目标文件已存在 {dest}")
                        self.documents[dest], self.documents[name] = obj, None
                        self.relocate((name,), (dest,))
                        self.record(self.origin((dest,)), op.get("impact"), "move_file", (name,), (dest,))
                        name = dest
                    else:
                        self.apply(obj, (name,), op)

    def document(self, name):
        if name not in self.documents:
            path = self.data / name
            if not path.resolve().is_relative_to(self.data.resolve()):
                raise ValueError("数据文件超出迁移范围")
            present = path.exists()
            obj = read_json_file(path) if present else None
            if present and not isinstance(obj, dict):
                raise ValueError(f"无法迁移非对象文件 {name}")
            self.original[name] = encode(obj)
            self.documents[name] = obj
        return self.documents[name]

    def origin(self, address):
        for size in range(len(address), 0, -1):
            if address[:size] in self.origins:
                return self.origins[address[:size]] + address[size:]
        return address

    def relocate(self, source, dest):
        origin = self.origin(source)
        for key, value in list(self.origins.items()):
            if key[:len(source)] == source:
                del self.origins[key]
                self.origins[dest + key[len(source):]] = value
        self.origins[dest] = origin

    def record(self, key, impact, kind="notice", address=(), dest=()):
        self.changes += 1
        self.details.append({"step": self.step, "type": kind, "title": (impact or {}).get("title", ""),
                             "path": "/".join(map(str, address)), "to": "/".join(map(str, dest))})
        if impact and impact["level"] != "silent":
            previous = self.impacts.get(key)
            if not previous or LEVELS.index(previous["level"]) <= LEVELS.index(impact["level"]):
                self.impacts[key] = impact

    def apply(self, obj, prefix, op):
        kind = op["type"]
        path = op["from"] if kind in ("move", "rename", "copy") else op["path"]
        source = obj
        if kind == "condition" and "source_file" in op:
            source = self.document(op["source_file"])
            if source is None:
                return
        parent, key = field(source, path, kind in ("default", "set"))
        old = parent.get(key, MISSING)
        if old is MISSING and kind not in ("default", "set"):
            return
        if old is not MISSING and kind == "default":
            return
        address = prefix + tuple(path.split("."))
        origin = self.origin(address)
        if kind == "condition":
            if expression(op["expression"])(old):
                if "impact" in op:
                    self.record(origin, op["impact"], "notice", address)
                for child in op["operations"]:
                    self.apply(obj, prefix, child)
            return
        if kind == "foreach":
            items = old.items() if isinstance(old, dict) else enumerate(old)
            for index, item in items:
                for child in op["operations"]:
                    self.apply(item, address + (index,), child)
            return
        if kind in ("rename", "move", "copy"):
            dest_obj, dest_prefix = obj, prefix
            if "to_file" in op:
                name = op["to_file"]
                if self.document(name) is None:
                    self.documents[name] = {}
                dest_obj, dest_prefix = self.documents[name], (name,)
            dest = dest_prefix + tuple(op["to"].split("."))
            if address[:len(dest)] == dest or dest[:len(address)] == address:
                raise ValueError("迁移路径重叠")
            target, target_key = field(dest_obj, op["to"], True)
            if target_key in target and op.get("conflict") != "overwrite":
                raise ValueError(f"目标字段已存在 {op['to']}")
            target[target_key] = expression(op["expression"])(old) if "expression" in op else deepcopy(old)
            if kind != "copy":
                del parent[key]
                self.relocate(address, dest)
        elif kind == "remove":
            del parent[key]
            for previous in list(self.impacts):
                if previous[:len(origin)] == origin and self.impacts[previous]["level"] != "blocking":
                    del self.impacts[previous]
        else:
            if kind == "transform":
                value = expression(op["expression"])(old)
            elif kind == "map":
                value = op["values"].get(str(old), old)
            elif kind == "merge":
                if old.keys() & op["value"].keys() and op.get("conflict") != "overwrite":
                    raise ValueError("合并字段冲突")
                value = old | op["value"]
            else:
                value = op["value"]
            if old is not MISSING and encode(old) == encode(value):
                return
            parent[key] = deepcopy(value)
        self.record(origin, op.get("impact"), kind, address,
                    dest if kind in ("rename", "move", "copy") else ())

    def report(self):
        counts = Counter(encode(item) for item in self.impacts.values())
        impacts = [dict(json.loads(key), count=count) for key, count in counts.items()]
        signature = encode([self.start, self.end, self.original, self.documents, impacts])
        return {"changes": self.changes, "impacts": impacts, "details": self.details,
                "digest": hashlib.sha256(signature.encode()).hexdigest()}

    def commit(self, copy_dir, approved):
        report = self.report()
        if approved != report or any(i["level"] == "blocking" for i in report["impacts"]):
            raise ValueError("数据或迁移影响已变化，请重新检查并确认")
        for name, obj in self.documents.items():
            if self.original[name] == encode(obj):
                continue
            path = copy_dir / name
            if obj is None:
                path.unlink()
            elif name == "config.json":
                save_config(path, obj)
            elif name == "assignment.json":
                save_assignment_data(path, obj)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=4),
                                encoding="utf-8")
        stamp(copy_dir, self.end)
