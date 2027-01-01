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

"""Read declarative dashboard component packages without extracting archives."""

import json
import calendar
import hashlib
from io import BytesIO
import copy
import math
import os
import re
import stat
import sys
from functools import lru_cache
import tempfile
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from zipfile import BadZipFile, ZipFile

from appInfo import APP_NAME
from config import read_shared_bytes, replace_with_retry, validate_directory_descriptions
from dashboard.components import unique_json_keys


_ID = re.compile(r"[a-z][a-z0-9_]{0,31}")
_ROUTE = re.compile(r"[a-z][a-z0-9_]{0,31}:[a-z][a-z0-9_]*(?:/[a-z][a-z0-9_]*)*")
_JSON_LIMIT = 256 * 1024
_ARCHIVE_LIMIT = 8 * 1024 * 1024
_SVG_ICON_LIMIT = 256 * 1024
_ICO_ICON_LIMIT = 1024 * 1024
_SVG_ICON_FORBIDDEN = re.compile(
    r"(?is)<\s*(script|foreignObject|iframe|object|embed|image|style|use)\b"
    r"|\bon[a-z]+\s*=|javascript:|url\s*\(|<!entity|<!doctype|\bhref\s*="
)


@dataclass(frozen=True)
class ComponentPackage:
    filename: str
    id: str = ""
    name: str = ""
    description: str = ""
    details: str = ""
    version: str = ""
    author: str = ""
    website: str = ""
    icon: object = ""
    pages: tuple = ()
    popups: tuple = ()
    home_cards: tuple = ()
    data_defaults: dict = field(default_factory=dict)
    data_descriptions: dict | None = None
    permissions: tuple = ()
    tray_items: tuple = ()
    startup_items: tuple = ()
    shutdown_items: tuple = ()
    runtime: dict = field(default_factory=dict)
    is_directory: bool = False
    error: str = ""
    builtin: bool = False
    required: bool = False
    icon_assets: dict = field(default_factory=dict, repr=False)
    templates: dict = field(default_factory=dict)
    categories: dict = field(default_factory=dict)

    def route(self, page_id):
        return page_id if ":" in page_id else f"{self.id}:{page_id}"


_BUILTIN_ROOT = Path(__file__).resolve().parents[2] / "built-in_component"


# Keep legacy IDs reserved so external packages cannot inherit old identities.
_RESERVED_IDS = {
    "hwm", "hwm_settings", "hwm_app", "hwm_assignment", "hwm_push",
    "hwm_preview", "hwm_desktop", "hwm_data",
}

def active_external_components(path):
    snapshot = os.environ.get("HWM_ACTIVE_COMPONENTS")
    return set(json.loads(snapshot)) if snapshot is not None else read_enabled_components(path)


@lru_cache(maxsize=1)
def builtin_packages():
    return _read_builtin_packages()


def _read_builtin_packages():
    package = _read_definition(_BUILTIN_ROOT / "hwm", builtin=True)
    return {"hwm": _resolve_icons(package, {"hwm": package.icon_assets})}


def component_fingerprint(directory, package):
    digest = hashlib.sha256()
    path = Path(directory) / package.filename
    if package.is_directory:
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
            raise ValueError("文件夹组件不能是符号链接")
        for child in path.rglob("*"):
            if child.is_symlink() or getattr(child, "is_junction", lambda: False)():
                raise ValueError("文件夹组件不能包含符号链接")
        digest.update(b"folder-component\0")
        digest.update(str(path.resolve()).casefold().encode("utf-8"))
    else:
        with path.open("rb") as source:
            for block in iter(lambda: source.read(128 * 1024), b""):
                digest.update(block)
    return digest.hexdigest()


ITEM_GROUPS = {"tray_items": "托盘选项", "startup_items": f"随 {APP_NAME} 启动运行",
               "shutdown_items": f"随 {APP_NAME} 退出运行"}


def _read_tray_grants(grants_path):
    try:
        raw = read_shared_bytes(grants_path, 256 * 1024 + 1)
        if len(raw) <= 256 * 1024:
            grants = json.loads(raw.decode("utf-8-sig"))
            if isinstance(grants, dict):
                return grants
    except (OSError, ValueError):
        pass
    return {}


def _verified_decisions(directory, grants, package, group):
    record = grants.get(package.id)
    if not isinstance(record, dict) or not isinstance(record.get(group), dict):
        return {}
    try:
        if record.get("sha256") == component_fingerprint(directory, package):
            return record[group]
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return {}


def component_tray_decision(directory, grants_path, package, item_id, group="tray_items"):
    grants = _read_tray_grants(grants_path)
    decision = _verified_decisions(directory, grants, package, group).get(item_id)
    return decision if type(decision) is bool else None


def log_lifecycle(root, package, group, item, result, elapsed_ms=0):
    from datetime import datetime
    try:
        path = root / "data" / "logs" / "component_runtime.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(f"{datetime.now().isoformat(timespec='seconds')} {package} {group} {item} {result} {elapsed_ms}ms\n")
    except OSError:
        pass


def lifecycle_actions(root, group, report=None):
    """Yield only declared actions covered by both item and external grants."""
    directory = root / "components"
    data = root / "data"
    try:
        with (data / "component_permissions.json").open("rb") as stream:
            raw = stream.read(_JSON_LIMIT + 1)
        if len(raw) > _JSON_LIMIT:
            return
        grants = _decode(raw)
        if not isinstance(grants, dict):
            return
        enabled = active_external_components(data / "components_enabled.json")
    except FileNotFoundError:
        return
    if not any(isinstance(grants.get(key), dict) and grants[key].get(group) for key in enabled):
        return
    for package in discover_components(directory):
        if package.error or package.id not in enabled or not getattr(package, group):
            continue
        record = grants.get(package.id)
        if not isinstance(record, dict) or not isinstance(record.get(group), dict):
            continue
        try:
            if record.get("sha256") != component_fingerprint(directory, package):
                continue
        except (OSError, ValueError):
            continue
        permissions = record.get("permissions")
        for item in getattr(package, group):
            if record[group].get(item["id"]) is not True:
                continue
            action = item["run"]
            if (not isinstance(permissions, list) or action["type"] not in permissions
                    or (action.get("admin") and "admin" not in permissions)):
                if report:
                    report(package.id, group, item["id"], "missing_permission")
                continue
            yield package, item


def available_tray_items(directory, state_path, grants_path):
    enabled = active_external_components(state_path)
    if not enabled:
        return []
    grants = _read_tray_grants(grants_path)
    if not grants:
        return []
    result = []
    for package in discover_components(directory):
        if package.error or package.id not in enabled or not package.tray_items:
            continue
        decisions = _verified_decisions(directory, grants, package, "tray_items")
        for item in package.tray_items:
            if decisions.get(item['id']) is True:
                result.append((f"component:{package.id}:{item['id']}", package, item))
    return result


def _is_command_interpreter(program):
    executable = PurePosixPath(program.replace("\\", "/")).name.lower()
    return executable in {"cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe"}


class _FolderPackage:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self._files = {}
        self._directories = set()
        total_size = 0
        for path in self.root.rglob("*"):
            if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
                raise ValueError("文件夹组件不能包含符号链接")
            relative = path.relative_to(self.root).as_posix()
            if path.is_dir():
                self._directories.add(relative.rstrip("/") + "/")
            elif path.is_file():
                total_size += path.stat().st_size
                if total_size > _ARCHIVE_LIMIT:
                    raise ValueError("文件夹组件总大小过大")
                self._files[relative] = path
        if len(self._files) + len(self._directories) > 256:
            raise ValueError("组件包含过多文件")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def namelist(self):
        return [*self._files, *self._directories]

    def getinfo(self, name):
        if name in self._directories:
            return SimpleNamespace(filename=name, file_size=0, is_dir=lambda: True)
        path = self._files.get(name)
        if path is None:
            raise KeyError(name)
        return SimpleNamespace(filename=name, file_size=path.stat().st_size,
                               is_dir=lambda: False, path=path)

    @staticmethod
    def open(info):
        return info.path.open("rb")


class _EmbeddedPackage(_FolderPackage):
    """Expose PyInstaller documents through the same reader as folder packages."""

    def __init__(self, key):
        from _hwm_builtin_components import DOCUMENTS
        prefix = key + "/"
        self._directories = set()
        self._files = {name[len(prefix):]: value if isinstance(value, bytes) else value.encode("utf-8")
                       for name, value in DOCUMENTS.items() if name.startswith(prefix)}

    def getinfo(self, name):
        return SimpleNamespace(filename=name, file_size=len(self._files[name]), is_dir=lambda: False)

    def open(self, info):
        return BytesIO(self._files[info.filename])


def _decode(raw):
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_json_keys)


def _read_member(archive, name):
    info = archive.getinfo(name)
    if info.is_dir() or info.file_size > _JSON_LIMIT:
        raise ValueError(f"JSON 文件无效或过大：{name}")
    with archive.open(info) as stream:
        raw = stream.read(_JSON_LIMIT + 1)
    if len(raw) > _JSON_LIMIT:
        raise ValueError(f"JSON 文件过大：{name}")
    return _decode(raw)


def _string(value, field, limit=200):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"无效的 {field}")
    if field != "text" and ("<" in value or ">" in value):
        raise ValueError(f"{field} 不支持标记文本")
    value.encode("utf-8")
    return value


def _identifier(value, field):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError(f"无效的 {field}")
    return value


def _fields(value, allowed):
    if not isinstance(value, dict):
        raise ValueError("定义必须是对象")
    unsupported = sorted(str(key) for key in value.keys() - allowed)
    if unsupported:
        raise ValueError(f"包含当前版本不支持的字段：{', '.join(unsupported)}")


_ICON_CODE = re.compile(r"(?:[Ee][0-9a-fA-F]|[Ff][0-8])[0-9a-fA-F]{2}")
_ICON_FILE = re.compile(r'[^<>:"/\\|?*\x00-\x1f]+[.](?:svg|ico)', re.IGNORECASE)


def _validate_icon(value, field):
    if isinstance(value, str) and _ICON_CODE.fullmatch(value):
        return value
    if isinstance(value, str) and len(value) <= 288:
        owner, separator, filename = value.rpartition(":")
        if ((not separator or _ID.fullmatch(owner)) and _ICON_FILE.fullmatch(filename)
                and not filename.startswith((".", " "))):
            return value
    raise ValueError(f"{field}须为 MDL2 编码、图标文件名或组件ID:文件名")


def _validate_schema_icon(icon):
    if isinstance(icon, dict) and "glyph_field" in icon:
        _fields(icon, {"field", "enabled", "disabled", "glyph_field"})
        if len(icon) != 1:
            raise ValueError("动态图标只能指定 glyph_field")
        _identifier(icon["glyph_field"], "图标字段")
        return
    if isinstance(icon, dict) and {"field", "enabled", "disabled"} & set(icon):
        _fields(icon, {"field", "enabled", "disabled", "glyph_field"})
        _identifier(icon.get("field"), "图标字段")
        for name in ("enabled", "disabled"):
            _validate_icon(icon.get(name), "卡片图标")
        return
    _validate_icon(icon, "卡片图标")


def _load_icon_asset(archive, path):
    suffix = PurePosixPath(path).suffix.lower()
    limit = _SVG_ICON_LIMIT if suffix == ".svg" else _ICO_ICON_LIMIT
    info = archive.getinfo(path)
    if info.is_dir() or info.file_size > limit:
        raise ValueError(f"图标文件无效或过大：{path}")
    with archive.open(info) as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f"图标文件过大：{path}")
    if suffix == ".svg":
        try:
            markup = raw.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise ValueError(f"SVG 图标不是有效的 UTF-8 文本：{path}") from error
        if "<svg" not in markup.lower() or _SVG_ICON_FORBIDDEN.search(markup):
            raise ValueError(f"SVG 图标包含不支持的内容：{path}")
        resolved = {"svg": markup}
    else:
        if len(raw) < 6 or raw[:4] != b"\x00\x00\x01\x00":
            raise ValueError(f"ICO 图标格式无效：{path}")
        resolved = {"ico": raw}
    return resolved


def builtin_icon(reference, fallback="\uE9CE"):
    """解析原生页面中直接声明的内置组件图标"""
    owner, _, filename = reference.partition(":")
    package = builtin_packages().get(owner)
    return package.icon_assets.get(filename, fallback) if package else fallback


def _resolve_icons(package, assets):
    """所有包校验完成后按 ID 解析，允许相互引用和引用未启用的组件"""
    def resolve(value):
        _validate_icon(value, "图标")
        if _ICON_CODE.fullmatch(value):
            return chr(int(value, 16))
        owner, _, filename = value.rpartition(":")
        return assets.get(owner or package.id, {}).get(filename, "\uE9CE")

    def dynamic(field):
        def read(record):
            try:
                return resolve((record or {}).get(field))
            except ValueError:
                return "\uE9CE"
        return read

    def entries_icons(entries):
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            if entry.get("type") == "title":
                entries_icons(entry.get("children", []))
            if entry.get("type") != "list":
                continue
            schema = entry.get("schema", {})
            for key in ("icon", "add_icon"):
                if key not in schema:
                    continue
                icon = schema[key]
                if package.builtin and isinstance(icon, dict) and "$binding" in icon:
                    continue
                _validate_schema_icon(icon)
                if isinstance(icon, str):
                    schema[key] = resolve(icon)
                elif "glyph_field" in icon:
                    schema[key] = dynamic(icon["glyph_field"])
                else:
                    for name in ("enabled", "disabled"):
                        icon[name] = resolve(icon[name])

    for document in (*package.pages, *package.popups, *package.templates.values()):
        entries_icons(document["entries"])
    for card in package.home_cards:
        if "glyph" in card:
            card["glyph"] = resolve(card["glyph"])
    for item in package.tray_items:
        if "icon" in item:
            item["icon"] = resolve(item["icon"])
    return replace(package, icon=resolve(package.icon) if package.icon else "")


def parse_component_manifest(manifest, *, allow_builtin=False):
    """Parse the shared display metadata from a component pack manifest."""
    _fields(manifest, {"id", "name", "description", "details", "version", "author", "website",
                       "icon", "permissions", *ITEM_GROUPS})
    package_id = _identifier(manifest.get("id"), "组件 ID")
    if not allow_builtin and package_id in _RESERVED_IDS:
        raise ValueError(f"组件 ID {package_id} 已保留")
    permissions = manifest.get("permissions", [])
    allowed_permissions = {"open_web", "open_location", "open_file", "cmd", "powershell", "admin", "worker"}
    if (not isinstance(permissions, list) or len(permissions) > len(allowed_permissions)
            or any(not isinstance(permission, str) or permission not in allowed_permissions
                   for permission in permissions)
            or len(permissions) != len(set(permissions))):
        raise ValueError("组件权限声明无效")
    return {
        "id": package_id,
        "name": _string(manifest.get("name"), "组件名称"),
        "description": _string(manifest["description"], "组件说明", 1000) if "description" in manifest else "",
        "details": _string(manifest["details"], "组件详细说明", 8000) if "details" in manifest else "",
        "version": _string(manifest["version"], "组件版本", 40) if "version" in manifest else "",
        "author": _string(manifest["author"], "作者") if "author" in manifest else "",
        "website": _string(manifest["website"], "网站", 500) if "website" in manifest else "",
        "icon": _validate_icon(manifest["icon"], "卡片图标") if "icon" in manifest else "",
        "permissions": tuple(permissions),
        **{group: manifest.get(group, []) for group in ITEM_GROUPS},
    }


def _data_defaults(value):
    if not isinstance(value, dict) or len(value) > 256:
        raise ValueError("组件默认数据必须是有效的对象")
    defaults = {}
    for key, default in value.items():
        _identifier(key, "组件数据键")
        if not isinstance(default, (str, int, float, bool, list)):
            raise ValueError(f"无效的组件数据默认值：{key}")
        if isinstance(default, list):
            from dashboard.components.data import _validate_json_value
            _validate_json_value(default)
            if len(json.dumps(default, ensure_ascii=False).encode("utf-8")) > 256 * 1024:
                raise ValueError(f"组件数据默认值过大：{key}")
        if type(default) is float and not math.isfinite(default):
            raise ValueError(f"无效的组件数据默认值：{key}")
        if isinstance(default, str) and len(default.encode("utf-8")) > 8000:
            raise ValueError(f"组件数据默认值过大：{key}")
        defaults[key] = default
    return defaults


def _number(value, field):
    if type(value) not in (int, float):
        raise ValueError(f"无效的 {field}")
    try:
        finite = math.isfinite(float(value))
    except OverflowError:
        finite = False
    if not finite:
        raise ValueError(f"无效的 {field}")
    return value


def _validate_package_resources(names):
    for name in names:
        member = PurePosixPath(name)
        if ("\\" in name or member.is_absolute() or ":" in name
                or ".." in member.parts or not member.parts):
            raise ValueError("组件包包含无效的资源路径")
        if member.parts == ("pack.json",):
            continue
        if member.parts[0] not in ("components", "scripts", "assets"):
            raise ValueError(f"包含当前版本不支持的文件：{name}（文件只能放在 components/、scripts/ 或 assets/ 下）")
        if member.parts[0] == "components" and len(member.parts) > 1 and member.parts[1] not in ("data.json", "runtime.json", "pages", "home_cards", "popups"):
            raise ValueError(f"包含当前版本不支持的组件文件：{name}")


def _validate_run_action(
    action, data_defaults, permissions, resource_names, runtime_enabled=False
):
    if not isinstance(action, dict):
        raise ValueError("组件运行动作必须是对象")
    action_type = action.get("type")
    permission = {
        "open_web": "open_web",
        "open_location": "open_location",
        "open_file": "open_file",
        "cmd": "cmd",
        "powershell": "powershell",
        "worker": "worker",
    }.get(action_type)
    if permission is None or permission not in permissions:
        raise ValueError("组件运行动作未声明对应权限")
    if action_type == "worker":
        if not runtime_enabled:
            raise ValueError("worker 动作必须声明组件运行时")
        _fields(action, {"type", "action", "args"})
        _string(action.get("action"), "组件运行时动作", 100)
        _validate_arguments(action.get("args", []), data_defaults, resource_names)
        return
    if action_type in ("open_web", "open_location"):
        if action_type == "open_location":
            _fields(action, {"type", "target", "select"})
            if type(action.get("select", False)) is not bool:
                raise ValueError("位置选择选项必须是布尔值")
        else:
            _fields(action, {"type", "target"})
        _string(action.get("target"), "打开目标", 2000)
        return
    if "admin" in action and (type(action["admin"]) is not bool or (action["admin"] and "admin" not in permissions)):
        raise ValueError("管理员运行选项无效或未声明管理员权限")
    if action_type == "open_file":
        _fields(action, {"type", "target", "args", "admin"})
        program = _string(action.get("target"), "文件路径", 2000)
        if _is_command_interpreter(program):
            raise ValueError("命令解释器必须使用对应的脚本动作和权限")
        suffix = PurePosixPath(program.replace("\\", "/")).suffix.lower()
        if suffix in {".bat", ".cmd", ".ps1", ".lnk", ".url", ".vbs", ".js", ".wsf", ".hta"}:
            raise ValueError("脚本或快捷方式不能作为文件动作打开")
        if (action.get("admin") or action.get("args")) and suffix not in {".exe", ".com"}:
            raise ValueError("只有应用程序支持参数或管理员运行")
    else:
        _fields(action, {"type", "script", "args", "admin", "success_message"})
        if "success_message" in action:
            _string(action["success_message"], "完成提示", 1000)
        script = _string(action.get("script"), "脚本路径", 500)
        member = PurePosixPath(script)
        expected_suffix = ".cmd" if action_type == "cmd" else ".ps1"
        if (member.parts[:1] != ("scripts",) or ".." in member.parts
                or member.suffix.lower() != expected_suffix
                or member.as_posix() not in resource_names):
            raise ValueError("组件脚本必须是包内 scripts/ 下的对应脚本文件")
    _validate_arguments(action.get("args", []), data_defaults, resource_names)
    return


def _validate_arguments(args, data_defaults, resource_names):
    if not isinstance(args, list) or len(args) > 32:
        raise ValueError("组件程序参数无效")
    for argument in args:
        if isinstance(argument, str):
            _string(argument, "程序参数", 2000)
        elif isinstance(argument, dict):
            _fields(argument, {"data", "resource"})
            if len(argument) != 1:
                raise ValueError("组件参数对象必须指定一个来源")
            if "data" in argument:
                key = _identifier(argument.get("data"), "组件数据键")
                if key not in data_defaults:
                    raise ValueError(f"程序参数引用了未声明的数据键：{key}")
            else:
                member = PurePosixPath(_string(argument.get("resource"), "资源路径", 500))
                if (member.parts[:1] not in (('scripts',), ('assets',))
                        or ".." in member.parts or member.as_posix() not in resource_names):
                    raise ValueError("程序参数资源必须来自组件包内的 scripts/ 或 assets/")
        else:
            raise ValueError("程序参数必须是文本或组件数据引用")


def _validate_card_expression(value, name, expected):
    if isinstance(value, dict):
        _fields(value, {"field", "equals", "then", "else"})
        _identifier(value.get("field"), "卡片字段")
        if "then" not in value or "else" not in value:
            raise ValueError(f"{name} 条件必须提供 then 和 else")
        if "equals" in value and type(value["equals"]) not in (str, int, float, bool):
            raise ValueError(f"{name} 条件值无效")
        for branch in (value["then"], value["else"]):
            if type(branch) is not expected:
                raise ValueError(f"{name} 条件结果类型无效")
            if expected is str:
                _string(branch, name, 2000)
    elif type(value) is not expected:
        raise ValueError(f"{name} 类型无效")
    elif expected is str:
        _string(value, name, 2000)


def _validate_card_callback(button, page_ids, data_defaults, used_data_keys, permissions,
                            resource_names, runtime_enabled, popup_ids, package_id):
    if not isinstance(button, dict):
        raise ValueError("卡片回调必须是对象")
    check = copy.deepcopy(button)
    run = check.get("run")
    if isinstance(run, dict) and isinstance(run.get("args"), list):
        for index, arg in enumerate(run["args"]):
            if isinstance(arg, dict) and ("record" in arg or "event" in arg):
                _fields(arg, {"record", "event"})
                if len(arg) != 1:
                    raise ValueError("卡片回调参数必须指定一个来源")
                if "record" in arg:
                    _identifier(arg["record"], "卡片字段")
                elif arg["event"] not in ("index", "order"):
                    raise ValueError("不支持的卡片事件参数")
                run["args"][index] = "event"
    _entries([{"type": "actions", "buttons": [check]}], page_ids, data_defaults, used_data_keys,
             permissions=permissions, resource_names=resource_names, runtime_enabled=runtime_enabled,
             popup_ids=popup_ids, package_id=package_id)


def _entries(
    value, page_ids, data_defaults, used_data_keys, depth=0,
    permissions=(), resource_names=(), runtime_enabled=False, popup_ids=(), package_id="",
    popup=False,
):
    if not isinstance(value, list) or len(value) > 64 or depth > 3:
        raise ValueError("页面条目不是有效的列表")
    for entry in value:
        if not isinstance(entry, dict):
            raise ValueError("页面条目必须是对象")
        kind = entry.get("type")
        if kind == "title":
            # The standard renderer supports sections at the top level only.
            if depth:
                raise ValueError("标题区段必须位于页面顶层")
            _fields(entry, {"type", "label", "note", "children"})
            _string(entry.get("label"), "label")
            if "note" in entry:
                _string(entry["note"], "note", 2000)
            _entries(
                entry.get("children", []), page_ids, data_defaults,
                used_data_keys, depth + 1, permissions, resource_names,
                runtime_enabled, popup_ids, package_id,
            )
        elif kind == "text":
            _fields(entry, {"type", "text"})
            _string(entry.get("text"), "text", 8000)
        elif kind == "list":
            _fields(entry, {"type", "schema", "data", "data_key"})
            schema = entry.get("schema")
            if not isinstance(schema, dict):
                raise ValueError("卡片列表必须提供 schema 对象")
            _fields(schema, {"item", "icon", "add_icon", "empty_text", "key", "reorder", "expandable", "add_entry", "add_title", "add_action", "selection", "on_select", "on_reorder"})
            item = schema.get("item")
            if not isinstance(item, dict) or not item:
                raise ValueError("卡片列表必须声明卡片字段")
            _fields(item, {"title", "subtitle"})
            if "title" not in item:
                raise ValueError("卡片列表必须声明标题字段")
            fields = set()
            for field_name in item.values():
                fields.add(_identifier(field_name, "卡片字段名"))
            if "key" in schema:
                _identifier(schema["key"], "卡片标识字段")
            for key_name in ("icon", "add_icon"):
                if key_name in schema:
                    _validate_schema_icon(schema[key_name])
            if "empty_text" in schema:
                _string(schema["empty_text"], "卡片列表空状态")
            key = entry.get("data_key")
            if key is not None:
                _identifier(key, "组件数据键")
                if not isinstance(data_defaults.get(key), list) or "data" in entry:
                    raise ValueError("卡片列表数据键必须引用列表默认值，且不能同时指定 data")
            data = data_defaults[key] if key is not None else entry.get("data")
            if not isinstance(data, list) or len(data) > 64:
                raise ValueError("卡片列表数据无效")
            for record in data:
                if not isinstance(record, dict) or not fields.issubset(record):
                    raise ValueError("卡片数据必须包含列表 schema 中的字段")
                for value in record.values():
                    if not isinstance(value, (str, int, float, bool)):
                        raise ValueError("卡片字段值必须是简单文本或数字")
                    _string(str(value), "卡片字段值", 2000)
            if "reorder" in schema and type(schema["reorder"]) is not bool:
                raise ValueError("卡片排序选项必须是布尔值")
            if schema.get("reorder") and key is None:
                raise ValueError("可排序列表必须绑定组件数据键")
            if schema.get("selection") not in (None, "first"):
                raise ValueError("卡片默认选择选项无效")
            if "on_reorder" in schema and not schema.get("reorder"):
                raise ValueError("排序回调必须启用拖动排序")
            for event in ("on_select", "on_reorder"):
                if event in schema:
                    _validate_card_callback(schema[event], page_ids, data_defaults, used_data_keys,
                                            permissions, resource_names, runtime_enabled, popup_ids, package_id)
            if "add_entry" in schema and type(schema["add_entry"]) is not bool:
                raise ValueError("添加入口选项必须是布尔值")
            if "add_title" in schema:
                _string(schema["add_title"], "添加入口标题")
            expandable = schema.get("expandable", {})
            _fields(expandable, {"actions"})
            actions = expandable.get("actions", [])
            if not isinstance(actions, list) or len(actions) > 8:
                raise ValueError("卡片动作列表无效")
            if "add_action" in schema:
                actions = actions + [schema["add_action"]]
            for action in actions:
                if not isinstance(action, dict):
                    raise ValueError("卡片动作必须是对象")
                action = copy.deepcopy(action)
                for name, expected in (("label", str), ("enabled", bool), ("visible", bool), ("tool_tip", str)):
                    if name in action:
                        _validate_card_expression(action[name], name, expected)
                        if name == "label" and isinstance(action[name], dict):
                            action[name] = "action"
                        elif name != "label":
                            action.pop(name)
                if "menu_only" in action and type(action.pop("menu_only")) is not bool:
                    raise ValueError("menu_only 必须是布尔值")
                if action.get("action") in ("toggle_field", "delete_record"):
                    _fields(action, {"label", "action", "field"})
                    _string(action.get("label"), "label")
                    if key is None:
                        raise ValueError("卡片数据动作必须绑定组件数据键")
                    if action["action"] == "toggle_field":
                        _identifier(action.get("field"), "卡片字段")
                    elif "field" in action:
                        raise ValueError("删除卡片动作不能指定字段")
                else:
                    _validate_card_callback(action, page_ids, data_defaults, used_data_keys,
                                            permissions, resource_names, runtime_enabled, popup_ids, package_id)
        elif kind == "item":
            _fields(entry, {
                "type", "control_type", "data_key", "label", "note",
                "minimum", "maximum", "max_length", "output", "ranges", "file_types",
            })
            control_type = entry.get("control_type")
            data_key = _identifier(entry.get("data_key"), "组件数据键")
            if data_key not in data_defaults:
                raise ValueError(f"组件数据键未声明默认值：{data_key}")
            if data_key in used_data_keys:
                raise ValueError(f"组件页面重复的数据键：{data_key}")
            used_data_keys.add(data_key)
            _string(entry.get("label"), "label")
            if "note" in entry:
                _string(entry["note"], "note", 2000)
            default = data_defaults[data_key]
            if control_type != "time" and any(key in entry for key in ("output", "ranges")):
                raise ValueError("只有 time 控件支持时间配置")
            if control_type != "browse" and "file_types" in entry:
                raise ValueError("只有 browse 控件支持文件类型配置")
            if control_type == "text":
                if not isinstance(default, str):
                    raise ValueError(f"text 控件默认值必须是文本：{data_key}")
                max_length = entry.get("max_length", 4000)
                if type(max_length) is not int or not 1 <= max_length <= 8000:
                    raise ValueError(f"无效的 max_length：{data_key}")
                if len(default) > max_length:
                    raise ValueError(f"text 默认值超过 max_length：{data_key}")
                if "minimum" in entry or "maximum" in entry:
                    raise ValueError("text 控件不支持 minimum/maximum")
            elif control_type == "time":
                if not isinstance(default, str):
                    raise ValueError(f"time 控件默认值必须是文本：{data_key}")
                output = entry.get("output", "hh:mm")
                if not isinstance(output, str) or not output or len(output) > 100:
                    raise ValueError("无效的时间输出格式")
                tokens = re.findall(r"YYYY|MM|DD|hh|mm|ss", output)
                remaining = re.sub(r"YYYY|MM|DD|hh|mm|ss", "", output)
                if not tokens or len(tokens) != len(set(tokens)) or re.search(r"[A-Za-z]", remaining):
                    raise ValueError("无效的时间输出格式")
                ranges = entry.get("ranges", {})
                defaults = {
                    "year": (2020, 2050, 1, 9999), "month": (1, 12, 1, 12),
                    "day": (1, 31, 1, 31), "hour": (0, 23, 0, 23),
                    "minute": (0, 59, 0, 59), "second": (0, 59, 0, 59),
                }
                if not isinstance(ranges, dict) or set(ranges) - defaults.keys():
                    raise ValueError("无效的时间可选范围")
                resolved = {}
                for name, (default_min, default_max, allowed_min, allowed_max) in defaults.items():
                    bounds = ranges.get(name, {})
                    if not isinstance(bounds, dict) or set(bounds) - {"minimum", "maximum"}:
                        raise ValueError(f"无效的时间范围：{name}")
                    minimum = bounds.get("minimum", default_min)
                    maximum = bounds.get("maximum", default_max)
                    if (type(minimum) is not int or type(maximum) is not int
                            or not allowed_min <= minimum <= maximum <= allowed_max):
                        raise ValueError(f"无效的时间范围：{name}")
                    resolved[name] = (minimum, maximum)
                if "DD" in tokens and "MM" in tokens:
                    year_min, year_max = resolved["year"]
                    month_min, month_max = resolved["month"]
                    day_min = resolved["day"][0]
                    years = range(year_min, year_max + 1) if "YYYY" in tokens else (2024,)
                    if any(day_min > calendar.monthrange(year, month)[1]
                           for year in years
                           for month in range(month_min, month_max + 1)):
                        raise ValueError("日期范围包含没有可选日期的年月")
                if any(key in entry for key in ("minimum", "maximum", "max_length")):
                    raise ValueError("time 控件不支持范围或 max_length")
            elif control_type == "browse":
                if not isinstance(default, str):
                    raise ValueError(f"browse 控件默认值必须是文本：{data_key}")
                if any(key in entry for key in ("minimum", "maximum", "max_length")):
                    raise ValueError("browse 控件不支持范围或 max_length")
                if "file_types" in entry:
                    file_types = entry["file_types"]
                    if isinstance(file_types, str):
                        items = [file_types]
                    elif isinstance(file_types, list) and 1 <= len(file_types) <= 8:
                        items = file_types
                    else:
                        raise ValueError("file_types 必须是字符串或 1 至 8 项字符串列表")
                    for item in items:
                        _string(item, "file_types", 1000 if isinstance(file_types, str) else 200)
                        if any(char in item for char in ("\n", "\r", "\0")):
                            raise ValueError("无效的 file_types")
            elif control_type == "number":
                if type(default) is not int:
                    raise ValueError(f"number 控件默认值必须是整数：{data_key}")
                if "minimum" not in entry or "maximum" not in entry:
                    raise ValueError(f"number 控件必须声明 minimum/maximum：{data_key}")
                minimum = _number(entry["minimum"], "minimum")
                maximum = _number(entry["maximum"], "maximum")
                if type(minimum) is not int or type(maximum) is not int:
                    raise ValueError(f"number 控件范围必须是整数：{data_key}")
                if minimum >= maximum or not minimum <= default <= maximum:
                    raise ValueError(f"number 控件范围无效：{data_key}")
                if "max_length" in entry:
                    raise ValueError("number 控件不支持 max_length")
            elif control_type == "switch":
                if type(default) is not bool:
                    raise ValueError(f"switch 控件默认值必须是布尔值：{data_key}")
                if any(key in entry for key in ("minimum", "maximum", "max_length")):
                    raise ValueError("switch 控件不支持范围或 max_length")
            else:
                raise ValueError(f"不支持的组件控件类型：{control_type!r}")
        elif kind in ("actions", "separator"):
            if depth:
                raise ValueError("按钮组必须位于页面顶层")
            _fields(entry, {"type", "buttons", "footer"} if popup and kind == "actions" else {"type", "buttons"})
            if "footer" in entry and type(entry["footer"]) is not bool:
                raise ValueError("footer 必须是布尔值")
            buttons = entry.get("buttons", [] if kind == "separator" else None)
            if not isinstance(buttons, list) or len(buttons) > 8 or (kind == "actions" and not buttons):
                raise ValueError("无效的按钮列表")
            for button in buttons:
                _fields(button, {"label", "style", "open_page", "open_popup", "action", "run", "data_key", "record"})
                _string(button.get("label"), "label")
                if button.get("style", "secondary") not in ("primary", "secondary"):
                    raise ValueError("按钮样式必须是 primary 或 secondary")
                targets = sum(key in button for key in ("open_page", "open_popup", "action", "run"))
                if targets != 1:
                    raise ValueError("按钮必须指定一个组件动作")
                if "open_page" in button:
                    target = button["open_page"]
                    if not isinstance(target, str) or not _ROUTE.fullmatch(target):
                        raise ValueError("无效的页面目标")
                    if target.split(":", 1)[0] == package_id and target not in page_ids:
                        raise ValueError("按钮目标页面不存在")
                elif "open_popup" in button:
                    if not isinstance(button["open_popup"], str) or button["open_popup"] not in popup_ids:
                        raise ValueError("按钮目标浮窗不存在")
                elif button.get("action") == "add_record":
                    key = _identifier(button.get("data_key"), "组件数据键")
                    if not isinstance(data_defaults.get(key), list):
                        raise ValueError("添加卡片必须引用列表数据键")
                    record = button.get("record")
                    if not isinstance(record, dict) or not record or len(record) > 32:
                        raise ValueError("添加卡片字段无效")
                    for field, source in record.items():
                        _identifier(field, "卡片字段")
                        if not isinstance(source, dict) or len(source) != 1:
                            raise ValueError("卡片字段必须指定一个来源")
                        _fields(source, {"data", "value", "uuid"})
                        if "data" in source:
                            source_key = _identifier(source["data"], "组件数据键")
                            if source_key not in data_defaults or isinstance(data_defaults[source_key], list):
                                raise ValueError("卡片字段引用了无效的组件数据键")
                        elif "uuid" in source:
                            if source["uuid"] is not True:
                                raise ValueError("卡片标识生成选项无效")
                        elif "value" in source:
                            value = source["value"]
                            if not isinstance(value, (str, int, float, bool)):
                                raise ValueError("卡片字段值必须是简单文本或数字")
                            if type(value) is float and not math.isfinite(value):
                                raise ValueError("卡片字段数字无效")
                            _string(str(value), "卡片字段值", 2000)
                        else:
                            raise ValueError("卡片字段来源无效")
                elif "action" in button and (
                    button["action"] not in ("save_data", "close_popup")
                    or (button["action"] == "save_data" and not data_defaults)
                ):
                    raise ValueError("不支持的组件动作")
                if button.get("action") != "add_record" and ("data_key" in button or "record" in button):
                    raise ValueError("只有添加卡片动作支持 data_key 和 record")
                if "run" in button:
                    _validate_run_action(
                        button["run"], data_defaults, permissions, resource_names,
                        runtime_enabled=runtime_enabled,
                    )
        else:
            raise ValueError(f"不支持的组件页面条目：{kind!r}")


def _builtin_category(file, category):
    path = PurePosixPath(file)
    if len(path.parts) != 4 or path.parts[:2] != ("components", "pages"):
        raise ValueError(f"{file}：分类须位于页面分组目录下")
    _fields(category, {"id", "display_name", "glyph", "index", "content"})
    title = _string(category.get("display_name"), "分类名称")
    glyph = _string(category.get("glyph"), "分类图标")
    if not _ICON_CODE.fullmatch(glyph):
        raise ValueError(f"{file}：分类图标须为 MDL2 编码")
    index = category.get("index")
    if type(index) is not int or index < 0:
        raise ValueError(f"{file}：分类位置须为非负整数")
    return {
        "id": _identifier(category.get("id", path.stem), "分类 ID"),
        "display_name": title, "glyph": chr(int(glyph, 16)),
        "content": _string(category["content"], "分类说明") if "content" in category else "",
        "index": index, "template": path.relative_to("components/pages").as_posix(),
    }


def _validate_builtin_home(entries):
    fields = {
        "heading": ("label",), "search": ("placeholder",),
        "cards": ("title", "description", "glyph"),
        "unlock": ("title", "description", "glyph"),
        "menu": ("label", "icon"),
    }
    for entry in entries:
        kind = _string(entry.get("type"), "首页条目类型")
        if kind not in fields:
            raise ValueError(f"未知或重复的首页条目：{kind}")
        for key in fields.pop(kind):
            _string(entry.get(key), f"首页 {kind}.{key}")
        if kind in ("heading", "search"):
            if type(entry.get("gap")) is not int or not 0 <= entry["gap"] <= 20:
                raise ValueError(f"首页间距无效：{kind}")
        if kind == "menu":
            choices = entry.get("choices")
            if not isinstance(choices, list) or not choices:
                raise ValueError("首页菜单不能为空")
            for choice in choices:
                _fields(choice, {"label", "icon", "callback"})
                _string(choice.get("label"), "首页菜单标题")
                if choice.get("callback") not in ({"$binding": action} for action in ("close", "exit", "restart")):
                    raise ValueError("无效的首页菜单动作")
    if fields:
        raise ValueError(f"缺少首页条目：{', '.join(fields)}")


def _validate_entry_conditions(entries):
    rows = [item for entry in entries for item in (entry, *entry.get("children", ()))]
    sources = {
        (field, row[field]) for row in rows if row.get("control_type") in ("switch", "combo")
        for field in ("key", "id") if field in row
    }
    for row in rows:
        for field in ("visible_when", "enabled_when"):
            if field in row:
                rule = row[field]
                _fields(rule, {"key", "id", "equals"})
                source = "key" if "key" in rule else "id"
                if ("key" in rule and "id" in rule
                        or (source, _string(rule.get(source), "条件控件")) not in sources):
                    raise ValueError(f"{field} 须引用同页开关或下拉框")


def _read_definition(path, *, builtin=False):
    path = Path(path)
    embedded = builtin and getattr(sys, "frozen", False)
    is_directory = embedded or path.is_dir()
    if embedded:
        source = _EmbeddedPackage(path.name)
    elif is_directory:
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
            raise ValueError("文件夹组件不能是符号链接")
        source = _FolderPackage(path)
    else:
        if path.stat().st_size > _ARCHIVE_LIMIT:
            raise ValueError("组件包过大")
        source = ZipFile(path)
    with source as archive:
        names = archive.namelist()
        if len(names) > 256 or len(names) != len(set(names)):
            raise ValueError("组件包含过多或重复的文件")
        if not is_directory and any(stat.S_ISLNK(info.external_attr >> 16) for info in archive.infolist()):
            raise ValueError("组件包不能包含符号链接")
        if not is_directory and sum(info.file_size for info in archive.infolist()) > _ARCHIVE_LIMIT:
            raise ValueError("组件包解压后过大")
        _validate_package_resources(names)
        manifest = _read_member(archive, "pack.json")
        metadata = parse_component_manifest(manifest, allow_builtin=builtin)
        package_id = metadata["id"]
        name = metadata["name"]
        description = metadata["description"]
        details = metadata["details"]
        document = _read_member(archive, "components/data.json") if "components/data.json" in names else {}
        _fields(document, {"data", "description"})
        data_defaults = _data_defaults(document.get("data", {}))
        data_descriptions = None
        if "description" in document:
            data_descriptions = validate_directory_descriptions(document["description"])
        permissions = metadata["permissions"]
        runtime = _read_member(archive, "components/runtime.json") if "components/runtime.json" in names else {}
        if not isinstance(runtime, dict):
            raise ValueError("组件运行时定义必须是对象")
        if runtime:
            _fields(runtime, {"program", "args"})
            runtime_program = _string(runtime.get("program"), "组件运行时程序", 1000)
            if "worker" not in permissions:
                raise ValueError("组件运行时必须声明 worker 权限")
            if _is_command_interpreter(runtime_program):
                raise ValueError("worker 不能使用命令解释器")
            _validate_arguments(runtime.get("args", []), data_defaults, names)
        version = metadata["version"]
        author = metadata["author"]
        website = metadata["website"]
        icon_assets = {
            member.name: _load_icon_asset(archive, filename)
            for filename in names
            if (member := PurePosixPath(filename)).parent == PurePosixPath("assets/icon")
            and filename == member.as_posix() and _ICON_FILE.fullmatch(member.name)
        }
        pages = sorted(name for name in names if name.startswith("components/pages/") and name.endswith(".json"))
        popup_files = sorted(name for name in names if name.startswith("components/popups/") and name.endswith(".json"))
        ignored_definitions = sorted(
            name for name in names
            if not name.endswith("/") and (
                (name.startswith("components/pages/") and not name.endswith(".json"))
                or (name.startswith("components/popups/") and not name.endswith(".json"))
                or (name.startswith("components/home_cards/") and not name.endswith(".json"))
            )
        )
        if ignored_definitions:
            raise ValueError(
                "包含当前版本无法识别的定义文件（定义文件须使用 .json）："
                + ", ".join(ignored_definitions)
            )
        if not builtin and len(pages) > 16:
            raise ValueError("组件包最多包含 16 个页面")
        page_ids = {f"{package_id}:{PurePosixPath(file).relative_to('components/pages').with_suffix('').as_posix()}" for file in pages}
        popup_ids = {f"{package_id}:{PurePosixPath(file).relative_to('components/popups').with_suffix('').as_posix()}" for file in popup_files}
        if not builtin and len(popup_files) > 16:
            raise ValueError("组件包最多包含 16 个浮窗")
        for route in page_ids | popup_ids:
            if not _ROUTE.fullmatch(route):
                raise ValueError(f"无效的页面路径：{route}")
        archive_files = set(names)
        for group, label in ITEM_GROUPS.items():
            items = metadata[group]
            if not isinstance(items, list) or len(items) > 16:
                raise ValueError(f"{label}必须是最多包含 16 项的列表")
            ids = set()
            fields = {"id", "name", "run"}
            if group == "tray_items":
                fields.update(("default_enabled", "icon"))
            for item in items:
                _fields(item, fields)
                item_id = _identifier(item.get("id"), f"{label} ID")
                if item_id in ids:
                    raise ValueError(f"{label} ID 重复")
                ids.add(item_id)
                _string(item.get("name"), f"{label}名称", 80)
                if group == "tray_items" and "icon" in item:
                    _validate_icon(item["icon"], "托盘选项图标")
                if group == "tray_items" and type(item.get("default_enabled")) is not bool:
                    raise ValueError("托盘选项默认状态必须是布尔值")
                _validate_run_action(item.get("run"), data_defaults, permissions,
                                     archive_files, runtime_enabled=bool(runtime))
        if builtin:
            if package_id != "hwm" or package_id != path.name:
                raise ValueError(f"内置组件 ID 不匹配：{path.name}")
            templates = {}
            categories = {}
            positions = set()
            category_ids = set()
            for file in pages + popup_files:
                document = _read_member(archive, file)
                if "category" in document:
                    category = _builtin_category(file, document["category"])
                    route = category["template"].removesuffix(".json")
                    position = (route.split("/")[0], category["index"])
                    if position in positions:
                        raise ValueError(f"{file}：分类位置重复")
                    positions.add(position)
                    key = (position[0], category["id"])
                    if key in category_ids:
                        raise ValueError(f"{file}：分类 ID 重复")
                    category_ids.add(key)
                    categories[route] = category
                entries = document.get("entries")
                if not isinstance(entries, list) or any(not isinstance(e, dict) for e in entries):
                    raise ValueError(f"{file}：entries 必须是对象列表")
                if "category" in document:
                    _validate_entry_conditions(entries)
                templates[file] = document
            _validate_builtin_home(templates.get("components/pages/home.json", {}).get("entries", []))
            groups = {group for group, _ in positions}
            for group in groups:
                indices = sorted(index for owner, index in positions if owner == group)
                if indices != list(range(len(indices))):
                    raise ValueError(f"分类位置须从 0 开始连续排列：{group}")
            cards = []
            for file in sorted(names):
                if not file.startswith("components/home_cards/") or not file.endswith(".json"):
                    continue
                card = _read_member(archive, file)
                _fields(card, {"page", "component", "title", "description", "glyph", "controller", "search_title"})
                _string(card.get("title"), "卡片标题")
                _string(card.get("description"), "卡片说明")
                _validate_icon(card.get("glyph"), "卡片图标")
                if "component" in card:
                    if (card["component"] not in ("assignment_preview", "desktop")
                            or {"page", "controller", "search_title"} & card.keys()):
                        raise ValueError(f"内置组件卡片目标无效：{file}")
                else:
                    route = card.get("page")
                    if (not isinstance(route, str) or not route.startswith("hwm:")
                            or route[4:] not in categories):
                        raise ValueError(f"内置组件卡片目标无效：{file}")
                    group = route[4:].split("/")[0]
                    if group not in groups:
                        raise ValueError(f"重复的内置页面组：{group}")
                    groups.remove(group)
                    if not re.fullmatch(r"[a-z][a-z0-9_]*\.Dashboard[A-Za-z]+Page",
                                        _string(card.get("controller"), "内置页面控制器")):
                        raise ValueError(f"无效的内置页面控制器：{file}")
                    if "search_title" in card:
                        _string(card["search_title"], "页面搜索标题")
                cards.append(card)
            if groups:
                raise ValueError(f"页面组缺少首页入口：{', '.join(sorted(groups))}")
            return ComponentPackage(
                filename=path.name, builtin=True, required=True,
                icon_assets=icon_assets, templates=templates, categories=categories,
                home_cards=tuple(cards), data_defaults=data_defaults,
                data_descriptions=data_descriptions,
                runtime=runtime, **metadata,
            )
        definitions = []
        for file in pages:
            member = PurePosixPath(file)
            try:
                document = _read_member(archive, member.as_posix())
                _fields(document, {"title", "description", "entries"})
                _entries(
                    document.get("entries"), page_ids, data_defaults, set(),
                    permissions=permissions, resource_names=archive_files,
                    runtime_enabled=bool(runtime), popup_ids=popup_ids, package_id=package_id,
                )
            except (ValueError, TypeError, KeyError) as error:
                raise ValueError(f"页面定义 {file}：{error}") from error
            definitions.append({
                "id": f"{package_id}:{member.relative_to('components/pages').with_suffix('').as_posix()}",
                "title": _string(document.get("title"), "页面标题"),
                "description": _string(document.get("description", name), "页面说明"),
                "entries": document["entries"],
            })
        popups = []
        for file in popup_files:
            member = PurePosixPath(file)
            try:
                document = _read_member(archive, file)
                _fields(document, {"title", "description", "entries", "fullscreen", "width", "height"})
                fullscreen = document.get("fullscreen", False)
                if type(fullscreen) is not bool:
                    raise ValueError("fullscreen 必须是布尔值")
                for dimension in ("width", "height"):
                    if dimension not in document:
                        continue
                    value = document[dimension]
                    if type(value) is not int or not 1 <= value <= 10000:
                        raise ValueError(f"{dimension} 必须是 1 至 10000 的整数")
                _entries(document.get("entries"), page_ids, data_defaults, set(),
                         permissions=permissions, resource_names=archive_files,
                         runtime_enabled=bool(runtime), popup_ids=popup_ids, package_id=package_id,
                         popup=True)
            except (ValueError, TypeError, KeyError) as error:
                raise ValueError(f"浮窗定义 {file}：{error}") from error
            popups.append({
                "id": f"{package_id}:{member.relative_to('components/popups').with_suffix('').as_posix()}",
                "title": _string(document.get("title"), "浮窗标题"),
                "description": _string(document["description"], "浮窗说明") if "description" in document else "",
                "fullscreen": fullscreen,
                "width": document.get("width"),
                "height": document.get("height"),
                "entries": document["entries"],
            })
        cards = [_read_member(archive, file) for file in sorted(names) if file.startswith("components/home_cards/") and file.endswith(".json")]
        if len(cards) > len(pages):
            raise ValueError("无效的 home_cards")
        by_id = {page["id"]: page for page in definitions}
        card_pages = set()
        home_cards = []
        for card in cards:
            _fields(card, {"page", "title", "description"})
            page_id = card.get("page")
            if not isinstance(page_id, str) or page_id not in by_id or page_id in card_pages:
                raise ValueError(f"未知或重复的首页卡片目标：{page_id}")
            card_pages.add(page_id)
            page = by_id[page_id]
            home_cards.append({
                "page": page_id,
                "title": _string(card.get("title", page["title"]), "卡片标题"),
                "description": _string(card.get("description", page["description"]), "卡片说明"),
            })
    return ComponentPackage(
        filename=path.name, id=package_id, name=name, description=description, details=details,
        version=version, author=author, website=website, icon=metadata["icon"], icon_assets=icon_assets,
        pages=tuple(definitions), popups=tuple(popups), home_cards=tuple(home_cards),
        data_defaults=data_defaults,
        data_descriptions=data_descriptions,
        permissions=tuple(permissions),
        **{group: tuple(metadata[group]) for group in ITEM_GROUPS},
        runtime=runtime,
        is_directory=is_directory,
    )


def discover_components(directory):
    try:
        with os.scandir(directory) as entries:
            paths = sorted(
                entry.name for entry in entries
                if (
                    entry.is_file(follow_symlinks=False)
                    and entry.name.lower().endswith(".zip")
                ) or (
                    entry.is_dir(follow_symlinks=False)
                    and (Path(directory) / entry.name / "pack.json").is_file()
                    and not (Path(directory) / entry.name / "pack.json").is_symlink()
                )
            )
    except FileNotFoundError:
        return ()
    packages = []
    for filename in paths:
        try:
            package = _read_definition(directory / filename)
        except (OSError, ValueError, TypeError, KeyError, BadZipFile, RuntimeError) as error:
            package = ComponentPackage(
                filename, error=str(error),
                is_directory=(Path(directory) / filename).is_dir(),
            )
        packages.append(package)
    counts = Counter(package.id for package in packages if package.id)
    assets = {key: package.icon_assets for key, package in builtin_packages().items()}
    assets.update({p.id: p.icon_assets for p in packages if p.id and counts[p.id] == 1})
    return tuple(
        replace(package, error=f"组件 ID 重复：{package.id}")
        if counts[package.id] > 1 else _resolve_icons(package, assets)
        for package in packages
    )


def read_enabled_components(path):
    try:
        raw = read_shared_bytes(path, _JSON_LIMIT + 1)
    except FileNotFoundError:
        return set()
    if len(raw) > _JSON_LIMIT:
        raise ValueError("组件启用配置过大")
    document = _decode(raw)
    if not isinstance(document, list):
        raise ValueError("无效的组件启用配置")
    return {_identifier(value, "组件 ID") for value in document}


def write_enabled_components(path, enabled):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as stream:
            temporary = stream.name
            json.dump(sorted(enabled), stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        replace_with_retry(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            os.unlink(temporary)
