"""Read declarative dashboard component packages without extracting archives."""

import json
import math
import os
import re
import tempfile
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from zipfile import BadZipFile, ZipFile


API_VERSION = 1
COMPONENT_ROUTE_PREFIX = "extension_"
_ID = re.compile(r"[a-z][a-z0-9_]{0,31}")
_JSON_LIMIT = 256 * 1024
_ARCHIVE_LIMIT = 8 * 1024 * 1024


@dataclass(frozen=True)
class ComponentPackage:
    filename: str
    id: str = ""
    name: str = ""
    description: str = ""
    version: str = ""
    author: str = ""
    website: str = ""
    icon: str = ""
    pages: tuple = ()
    home_cards: tuple = ()
    data_defaults: dict = field(default_factory=dict)
    permissions: tuple = ()
    runtime: dict = field(default_factory=dict)
    is_directory: bool = False
    error: str = ""

    def route(self, page_id):
        return f"{COMPONENT_ROUTE_PREFIX}{len(self.id)}_{self.id}_{page_id}"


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
    if not isinstance(value, dict) or value.keys() - allowed:
        raise ValueError("定义包含不支持的字段")


def _version(value):
    if type(value) is not int or value != API_VERSION:
        raise ValueError("组件接口版本不受支持")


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
        if member.parts == ("manifest.json",):
            continue
        if member.parts[0] not in ("pages", "scripts", "assets"):
            raise ValueError(f"组件资源必须位于 pages/、scripts/ 或 assets/：{name}")


def _validate_run_action(
    action, data_defaults, permissions, resource_names, runtime_enabled=False
):
    if not isinstance(action, dict):
        raise ValueError("组件运行动作必须是对象")
    action_type = action.get("type")
    permission = {
        "open": "open",
        "process": "process",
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
    if action_type == "open":
        _fields(action, {"type", "target"})
        _string(action.get("target"), "打开目标", 2000)
        return
    if action_type == "process":
        _fields(action, {"type", "program", "args"})
        program = _string(action.get("program"), "程序路径", 1000)
        executable = PurePosixPath(program.replace("\\", "/")).name.lower()
        if executable in {"cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe"}:
            raise ValueError("命令解释器必须使用对应的脚本动作和权限")
    else:
        _fields(action, {"type", "script", "args"})
        script = _string(action.get("script"), "脚本路径", 500)
        member = PurePosixPath(script)
        expected_suffix = ".cmd" if action_type == "cmd" else ".ps1"
        if (member.parts[:1] != ("scripts",) or ".." in member.parts
                or member.suffix.lower() != expected_suffix
                or member.as_posix() not in resource_names):
            raise ValueError("组件脚本必须是包内 scripts/ 下的对应脚本文件")
    _validate_arguments(action.get("args", []), data_defaults, resource_names)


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
    permissions=(), resource_names=(), runtime_enabled=False,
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
                runtime_enabled,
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
                _fields(button, {"label", "open_page", "action", "run"})
                _string(button.get("label"), "label")
                targets = sum(key in button for key in ("open_page", "action", "run"))
                if targets != 1:
                    raise ValueError("按钮必须指定一个组件动作")
                if "open_page" in button:
                    if _identifier(button["open_page"], "open_page") not in page_ids:
                        raise ValueError("按钮目标必须是当前组件包的页面")
                elif "action" in button and (
                    button["action"] != "save_data" or not data_defaults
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
        manifest = _read_member(archive, "manifest.json")
        _fields(manifest, {"id", "name", "description", "version", "author", "website",
                           "icon", "home_cards", "pages", "data_defaults", "permissions", "runtime"})
        package_id = _identifier(manifest.get("id"), "组件 ID")
        if package_id == "hwm":
            raise ValueError("组件 ID hwm 已保留")
        name = _string(manifest.get("name"), "组件名称")
        description = _string(manifest.get("description"), "组件说明", 1000)
        data_defaults = _data_defaults(manifest.get("data_defaults"))
        permissions = manifest.get("permissions", [])
        allowed_permissions = {"open", "process", "cmd", "powershell", "worker"}
        if (not isinstance(permissions, list) or len(permissions) > len(allowed_permissions)
                or any(not isinstance(permission, str) or permission not in allowed_permissions
                       for permission in permissions)
                or len(permissions) != len(set(permissions))):
            raise ValueError("组件权限声明无效")
        runtime = manifest.get("runtime", {})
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
            if runtime_executable in {"cmd", "cmd.exe"} and "cmd" not in permissions:
                raise ValueError("CMD worker 还必须声明 cmd 权限")
            if runtime_executable in {
                "powershell", "powershell.exe", "pwsh", "pwsh.exe"
            } and "powershell" not in permissions:
                raise ValueError("PowerShell worker 还必须声明 powershell 权限")
            _validate_arguments(runtime.get("args", []), data_defaults, names)
        version = _string(manifest["version"], "组件版本", 40) if "version" in manifest else ""
        author = _string(manifest["author"], "作者") if "author" in manifest else ""
        website = _string(manifest["website"], "网站", 500) if "website" in manifest else ""
        icon = _string(manifest["icon"], "卡片图标", 1) if "icon" in manifest else ""
        pages = manifest.get("pages")
        if not isinstance(pages, list) or not 1 <= len(pages) <= 16:
            raise ValueError("组件包必须声明 1 至 16 个页面")
        page_ids = set()
        archive_files = set(names)
        for page in pages:
            _fields(page, {"id", "title", "description", "file"})
            page_id = _identifier(page.get("id"), "页面 ID")
            if page_id in page_ids:
                raise ValueError(f"页面 ID 重复：{page_id}")
            page_ids.add(page_id)
        definitions = []
        for page in pages:
            file = _string(page.get("file"), "页面文件")
            member = PurePosixPath(file)
            if member.parts[:1] != ("pages",) or ".." in member.parts or member.suffix != ".json":
                raise ValueError("页面文件必须位于 ZIP 的 pages/ 下")
            document = _read_member(archive, member.as_posix())
            _fields(document, {"version", "entries"})
            _version(document.get("version"))
            _entries(
                document.get("entries"), page_ids, data_defaults, set(),
                permissions=permissions, resource_names=archive_files,
                runtime_enabled=bool(runtime),
            )
            definitions.append({
                "id": page["id"],
                "title": _string(page.get("title"), "页面标题"),
                "description": _string(page.get("description", name), "页面说明"),
                "entries": document["entries"],
            })
        _validate_package_resources(archive_files)
        cards = manifest.get("home_cards", [])
        if not isinstance(cards, list) or len(cards) > len(pages):
            raise ValueError("无效的 home_cards")
        by_id = {page["id"]: page for page in definitions}
        card_pages = set()
        home_cards = []
        for card in cards:
            _fields(card, {"page", "title", "description"})
            page_id = _identifier(card.get("page"), "首页卡片目标页面")
            if page_id not in by_id or page_id in card_pages:
                raise ValueError(f"未知或重复的首页卡片目标：{page_id}")
            card_pages.add(page_id)
            page = by_id[page_id]
            home_cards.append({
                "page": page_id,
                "title": _string(card.get("title", page["title"]), "卡片标题"),
                "description": _string(card.get("description", page["description"]), "卡片说明"),
            })
    return ComponentPackage(
        filename=path.name, id=package_id, name=name, description=description,
        version=version, author=author, website=website, icon=icon,
        pages=tuple(definitions), home_cards=tuple(home_cards),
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
                    and (Path(directory) / entry.name / "manifest.json").is_file()
                    and not (Path(directory) / entry.name / "manifest.json").is_symlink()
                )
            )
    except FileNotFoundError:
        return ()
    packages = []
    for filename in paths:
        try:
            package = _read_package(directory / filename)
        except (OSError, ValueError, KeyError, BadZipFile, RuntimeError) as error:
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
