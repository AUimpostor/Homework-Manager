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
import math
import os
import re
import stat
import tempfile
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from zipfile import BadZipFile, ZipFile


_ID = re.compile(r"[a-z][a-z0-9_]{0,31}")
_ROUTE = re.compile(r"[a-z][a-z0-9_]{0,31}:[a-z][a-z0-9_]*(?:/[a-z][a-z0-9_]*)*")
_JSON_LIMIT = 256 * 1024
_ARCHIVE_LIMIT = 8 * 1024 * 1024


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
    icon: str = ""
    pages: tuple = ()
    popups: tuple = ()
    home_cards: tuple = ()
    data_defaults: dict = field(default_factory=dict)
    permissions: tuple = ()
    runtime: dict = field(default_factory=dict)
    is_directory: bool = False
    error: str = ""

    def route(self, page_id):
        return page_id if ":" in page_id else f"{self.id}:{page_id}"


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"重复字段：{key}")
        result[key] = value
    return result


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


def _decode(raw):
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_keys)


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


def parse_component_manifest(manifest, *, allow_builtin=False):
    """Parse the shared display metadata from a component pack manifest."""
    _fields(manifest, {"id", "name", "description", "details", "version", "author", "website",
                       "icon", "permissions"})
    package_id = _identifier(manifest.get("id"), "组件 ID")
    if package_id == "hwm" and not allow_builtin:
        raise ValueError("组件 ID hwm 已保留")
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
        "icon": _string(manifest["icon"], "卡片图标", 1) if "icon" in manifest else "",
        "permissions": tuple(permissions),
    }


def _data_defaults(value):
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > 256:
        raise ValueError("组件默认数据必须是有效的对象")
    defaults = {}
    for key, default in value.items():
        _identifier(key, "组件数据键")
        if not isinstance(default, (str, int, float, bool)):
            raise ValueError(f"无效的组件数据默认值：{key}")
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
        executable = PurePosixPath(program.replace("\\", "/")).name.lower()
        if executable in {"cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe"}:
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


def _entries(
    value, page_ids, data_defaults, used_data_keys, depth=0,
    permissions=(), resource_names=(), runtime_enabled=False, popup_ids=(), package_id="",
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
        elif kind == "item":
            _fields(entry, {
                "type", "control_type", "data_key", "label", "note",
                "minimum", "maximum", "max_length",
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
        elif kind == "actions":
            if depth:
                raise ValueError("按钮组必须位于页面顶层")
            _fields(entry, {"type", "buttons"})
            buttons = entry.get("buttons")
            if not isinstance(buttons, list) or not 1 <= len(buttons) <= 8:
                raise ValueError("无效的按钮列表")
            for button in buttons:
                _fields(button, {"label", "style", "open_page", "open_popup", "action", "run"})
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
                elif "action" in button and (
                    button["action"] not in ("save_data", "close_popup")
                    or (button["action"] == "save_data" and not data_defaults)
                ):
                    raise ValueError("不支持的组件动作")
                if "run" in button:
                    _validate_run_action(
                        button["run"], data_defaults, permissions, resource_names,
                        runtime_enabled=runtime_enabled,
                    )
        else:
            raise ValueError(f"不支持的组件页面条目：{kind!r}")


def _read_package(path):
    path = Path(path)
    is_directory = path.is_dir()
    if not is_directory and path.stat().st_size > _ARCHIVE_LIMIT:
        raise ValueError("组件包过大")
    source = _FolderPackage(path) if is_directory else ZipFile(path)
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
        metadata = parse_component_manifest(manifest)
        package_id = metadata["id"]
        name = metadata["name"]
        description = metadata["description"]
        details = metadata["details"]
        data_defaults = _data_defaults(_read_member(archive, "components/data.json") if "components/data.json" in names else {})
        permissions = metadata["permissions"]
        runtime = _read_member(archive, "components/runtime.json") if "components/runtime.json" in names else {}
        if not isinstance(runtime, dict):
            raise ValueError("组件运行时定义必须是对象")
        if runtime:
            _fields(runtime, {"program", "args"})
            runtime_program = _string(runtime.get("program"), "组件运行时程序", 1000)
            if "worker" not in permissions:
                raise ValueError("组件运行时必须声明 worker 权限")
            runtime_executable = PurePosixPath(
                runtime_program.replace("\\", "/")
            ).name.lower()
            if runtime_executable in {"cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe"}:
                raise ValueError("worker 不能使用命令解释器")
            _validate_arguments(runtime.get("args", []), data_defaults, names)
        version = metadata["version"]
        author = metadata["author"]
        website = metadata["website"]
        icon = metadata["icon"]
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
        if len(pages) > 16:
            raise ValueError("组件包最多包含 16 个页面")
        page_ids = {f"{package_id}:{PurePosixPath(file).relative_to('components/pages').with_suffix('').as_posix()}" for file in pages}
        popup_ids = {f"{package_id}:{PurePosixPath(file).relative_to('components/popups').with_suffix('').as_posix()}" for file in popup_files}
        if len(popup_files) > 16:
            raise ValueError("组件包最多包含 16 个浮窗")
        for route in page_ids | popup_ids:
            if not _ROUTE.fullmatch(route):
                raise ValueError(f"无效的页面路径：{route}")
        archive_files = set(names)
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
                _fields(document, {"title", "description", "entries"})
                _entries(document.get("entries"), page_ids, data_defaults, set(),
                         permissions=permissions, resource_names=archive_files,
                         runtime_enabled=bool(runtime), popup_ids=popup_ids, package_id=package_id)
            except (ValueError, TypeError, KeyError) as error:
                raise ValueError(f"浮窗定义 {file}：{error}") from error
            popups.append({
                "id": f"{package_id}:{member.relative_to('components/popups').with_suffix('').as_posix()}",
                "title": _string(document.get("title"), "浮窗标题"),
                "description": _string(document["description"], "浮窗说明") if "description" in document else "",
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
        version=version, author=author, website=website, icon=icon,
        pages=tuple(definitions), popups=tuple(popups), home_cards=tuple(home_cards),
        data_defaults=data_defaults,
        permissions=tuple(permissions),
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
            package = _read_package(directory / filename)
        except (OSError, ValueError, TypeError, KeyError, BadZipFile, RuntimeError) as error:
            package = ComponentPackage(
                filename, error=str(error),
                is_directory=(Path(directory) / filename).is_dir(),
            )
        packages.append(package)
    counts = Counter(package.id for package in packages if package.id)
    return tuple(
        replace(package, error=f"组件 ID 重复：{package.id}")
        if counts[package.id] > 1 else package
        for package in packages
    )


def read_enabled_components(path):
    try:
        with path.open("rb") as stream:
            raw = stream.read(_JSON_LIMIT + 1)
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
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            os.unlink(temporary)
