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

import copy
import hashlib
import io
import ctypes
import json
import mmap
import ntpath
import os
import re
import shutil
import struct
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from functools import lru_cache
from pathlib import Path, PurePosixPath, PureWindowsPath


BACKUP_TYPES = ("config", "custom", "assignment")
BACKUP_EXTENSIONS = {
    "config": ".json.bak",
    "custom": ".tar",
    "assignment": ".json.bak",
}


def marker_hidden(assignment):
    return assignment.get("hide_marker") is True or assignment.get("exclude_from_numbering") is True


def numbered_assignments(assignments):
    number = 0
    for assignment in assignments:
        if assignment.get("exclude_from_numbering") is not True:
            number += 1
        yield number, assignment


def assignment_marker(assignment, config, number):
    """Resolve the optional marker for a one-based subject position."""
    if marker_hidden(assignment):
        return ""
    return config.get("assignment_marker", "").replace("%n%", str(number))


def backup_directory(application_dir, backup_type):
    if backup_type not in BACKUP_TYPES:
        raise ValueError("未知档案类型: {}".format(backup_type))
    return data_directory(application_dir) / "backup" / backup_type


def next_backup_path(directory, extension, name=None, automatic=False):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    if automatic:
        index = 0
        while True:
            path = directory / "auto_{}{}".format(index, extension)
            if not path.exists():
                return path
            index += 1

    name = validate_backup_name(name)
    path = directory / "{}{}".format(name, extension)
    index = 1
    while path.exists():
        path = directory / "{}_{}{}".format(name, index, extension)
        index += 1
    return path


def validate_backup_name(name):
    name = name.strip() if isinstance(name, str) else ""
    reserved_names = {
        "CON", "PRN", "AUX", "NUL",
    }
    reserved_names.update("COM{}".format(index) for index in range(1, 10))
    reserved_names.update("LPT{}".format(index) for index in range(1, 10))
    if (
        not name
        or name.lower().startswith("auto_")
        or name in (".", "..")
        or name.endswith((".", " "))
        or any(ord(char) < 32 or char in '<>:"/\\|?*' for char in name)
        or name.split(".", 1)[0].upper() in reserved_names
    ):
        raise ValueError("档案名称不能为空或包含无效字符")
    return name


def ensure_backup_layout(application_dir):
    for backup_type in BACKUP_TYPES:
        backup_directory(application_dir, backup_type).mkdir(parents=True, exist_ok=True)


DESKTOP_EXIT_ACTIONS = {
    "close": "关闭桌面",
    "exit": "退出程序",
    "restart": "重启程序",
    "shutdown": "关机",
    "reboot": "重启计算机",
    "hibernate": "休眠",
}


def desktop_exit_preferences(item):
    def valid_keys(field):
        values = item.get(field)
        if not isinstance(values, list):
            return []
        return [key for key in values if isinstance(key, str) and key in DESKTOP_EXIT_ACTIONS]

    order = list(dict.fromkeys([*valid_keys("order"), *DESKTOP_EXIT_ACTIONS]))
    enabled = set(valid_keys("actions")) or {"close"}
    return order, [key for key in order if key in enabled]


def desktop_exit_needs_confirmation(item, config, key):
    if key not in ("shutdown", "reboot", "hibernate"):
        return False
    overrides = item.get("confirmations", {})
    if isinstance(overrides, dict) and isinstance(overrides.get(key), bool):
        return overrides[key]
    if key == "hibernate":
        return config.get("desktop_hibernate_confirm", False) is True
    return config.get("desktop_power_confirm", True) is not False


DESKTOP_SIDEBAR_TYPES = (
    ("exit", "退出"),
    ("dashboard", "仪表盘"),
    ("dashboard_page", "页面"),
    ("explorer", "文件资源管理器"),
    ("file", "任意文件（选中）"),
    ("directory", "任意目录"),
)
DEFAULT_DESKTOP_EXIT_ACTIONS = ("close", "restart", "shutdown", "reboot")
DEFAULT_DESKTOP_SIDEBAR_ITEMS = (
    {"id": "explorer", "type": "explorer"},
    {"id": "edit_page", "type": "dashboard_page", "page": "assignment"},
    {"id": "dashboard", "type": "dashboard"},
    {
        "id": "exit",
        "type": "exit",
        "order": list(DESKTOP_EXIT_ACTIONS),
        "actions": list(DEFAULT_DESKTOP_EXIT_ACTIONS),
        "confirmations": {"shutdown": True, "reboot": True},
    },
)


def normalize_desktop_sidebar_items(items):
    """Return valid desktop sidebar items with a single non-removable exit item."""
    if not isinstance(items, (list, tuple)):
        items = DEFAULT_DESKTOP_SIDEBAR_ITEMS
    type_ids = {key for key, _label in DESKTOP_SIDEBAR_TYPES}
    result = []
    seen_ids = set()
    has_exit = False
    for raw in items:
        if not isinstance(raw, dict):
            continue
        kind = raw.get("type")
        if kind not in type_ids:
            continue
        item = copy.deepcopy(raw)
        if kind == "exit":
            if has_exit:
                continue
            has_exit = True
        elif kind == "dashboard_page":
            page = item.get("page")
            if not isinstance(page, str) or not page.strip():
                continue
            item["page"] = page.strip()
        elif kind in ("file", "directory"):
            path = item.get("path")
            if not isinstance(path, str) or not path.strip():
                continue
            item["path"] = path
        identifier = item.get("id")
        if (not isinstance(identifier, str) or not identifier.strip()
                or identifier in seen_ids):
            while True:
                identifier = uuid.uuid4().hex[:12]
                if identifier not in seen_ids:
                    break
            item["id"] = identifier
        seen_ids.add(identifier)
        result.append(item)
    if not has_exit:
        identifier = "exit"
        while identifier in seen_ids:
            identifier = uuid.uuid4().hex[:12]
        result.append({"id": identifier, "type": "exit"})
    return result


DESKTOP_INFO_POSITIONS = ("top_left", "top_right", "bottom_left", "bottom_right")
DESKTOP_INFO_POSITION_LABELS = {
    "top_left": "左上方",
    "top_right": "右上方",
    "bottom_left": "左下方",
    "bottom_right": "右下方",
}
DESKTOP_INFO_SIZES = {"small": 16, "medium": 22, "large": 30}
DESKTOP_INFO_SIZE_LABELS = {"small": "小号", "medium": "中号", "large": "大号"}
DESKTOP_INFO_ALIGNMENTS = ("left", "center", "right")
DESKTOP_INFO_ALIGNMENT_LABELS = {"left": "左侧", "center": "中间", "right": "右侧"}
DESKTOP_INFO_FIELDS = {
    "date": ("作业修改日期", "%value%的作业"),
    "modified": ("作业修改时间", "修改于 %value%"),
    "clock": ("当前时间", "%value%"),
    "custom": ("自定义信息", "%value%"),
}


DESKTOP_INFO_VALUE_FORMATS = {
    "date": "%MM% 月 %DD% 日",
    "modified": "%hh%:%mm%:%ss%",
    "clock": "%hh%:%mm%:%ss%",
}
DESKTOP_DATE_TOKENS = ("%YY%", "%MM%", "%DD%")
DESKTOP_TIME_TOKENS = ("%hh%", "%mm%", "%ss%")
DEFAULT_DESKTOP_INFO_ORDER = ("clock", "date", "modified", "custom")
DEFAULT_DESKTOP_INFO_ENABLED = ("clock", "date")


def desktop_info_order(value=None):
    order = []
    if isinstance(value, list):
        for key in value:
            if isinstance(key, str) and key in DESKTOP_INFO_FIELDS and key not in order:
                order.append(key)
    return order + [key for key in DEFAULT_DESKTOP_INFO_ORDER if key not in order]


def desktop_info_items(value=None):
    items = dict(value) if isinstance(value, dict) else {}
    for key in DESKTOP_INFO_FIELDS:
        item = dict(items[key]) if isinstance(items.get(key), dict) else {}
        if key in DESKTOP_INFO_VALUE_FORMATS:
            pattern = item.get("value_format")
            if not isinstance(pattern, str) or not pattern.strip():
                item["value_format"] = DESKTOP_INFO_VALUE_FORMATS[key]
        if not isinstance(item.get("format"), str) or not item["format"].strip():
            item["format"] = DESKTOP_INFO_FIELDS[key][1]
        if not isinstance(item.get("enabled"), bool):
            item["enabled"] = key in DEFAULT_DESKTOP_INFO_ENABLED
        if item.get("alignment") not in DESKTOP_INFO_ALIGNMENTS:
            item["alignment"] = "left"
        if item.get("size") not in tuple(DESKTOP_INFO_SIZES):
            item["size"] = "large" if key == "clock" else "medium"
        if key == "custom" and not isinstance(item.get("text"), str):
            item["text"] = ""
        items[key] = item
    return items


DESKTOP_RESTART_KEYS = (
    "dashboard_color", "dashboard_accent", "dashboard_custom_accent",
    "dashboard_splash_background", "dashboard_custom_splash_background",
    "desktop_info_enabled", "desktop_info_position", "desktop_info_items",
    "desktop_info_order", "desktop_lower_start_sidebar", "desktop_sidebar_items",
    "desktop_power_confirm", "desktop_hibernate_confirm",
)


DEFAULT_CONFIG = {
    "auto_shutdown_enabled": True,
    "auto_shutdown_time": "23:30",
    "update_channel": "off",
    "assignment_overview": True,
    "assignment_subjects": {},
    "assignment_subjects_empty": False,
    "title_font_size": 24,
    "assignment_font_size": 22,
    "assignment_dictionary_buttons": [],
    "secondary_assignment_font_size": 14,
    "assignment_font_color": "#CFE8FF",
    "secondary_assignment_font_color": "#A9A9A9",
    "display_text_shadow_enabled": False,
    "display_text_shadow_radius": 3,
    "display_text_shadow_strength": 60,
    "display_text_outline_enabled": True,
    "display_text_outline_color": "#55557F",
    "display_text_outline_radius": 2,
    "title_alignment": "right",
    "assignment_alignment": "right",
    "title_theme": "basic_color_block",
    "auto_start_display": False,
    "auto_start_desktop": False,
    "desktop_hide_windows": True,
    "desktop_window_rules": [
        {
            "match": {
                "process": "seewoserviceassistant.exe",
                "class_name": "Chrome_WidgetWin_0",
                "title": "希沃管家",
            },
            "enabled": False,
        },
        {
            "match": {
                "process": "seewo_widgets.exe",
                "class_name": "WIDGETS_RUNNER_WIN32_WINDOW",
                "title": "seewo_widgets",
            },
            "enabled": True,
        },
    ],
    "desktop_lower_start_sidebar": True,
    "desktop_info_enabled": True,
    "desktop_info_position": "top_left",
    "desktop_info_items": desktop_info_items(),
    "desktop_info_order": desktop_info_order(),
    "desktop_power_confirm": True,
    "desktop_hibernate_confirm": False,
    "tray_click_action": "dashboard",
    "open_action": "dashboard",
    "school": "",
    "class": "",
    "assignment_marker": " - %n%",
    "assignment_marker_side": "right",
    "assignment_marker_color": "#E1F1FF",
    "assignment_marker_size_percent": 75,
    "dashboard_full_acrylic": True,
    "dashboard_color": "windows",
    "dashboard_accent": "preset",
    "dashboard_custom_accent": "#315E7D",
    "dashboard_splash_background": "custom",
    "dashboard_custom_splash_background": "#315E7D",
    "tray_menu_visible_actions": [
        "dashboard", "assignment_edit", "assignment_preview", "desktop",
        "restart", "exit",
    ],
    "tray_menu_action_order": [
        "dashboard", "assignment_edit",
        "assignment_preview", "desktop", "restart", "exit",
    ],
    "display_range_left_percent": 35,
    "display_range_right_percent": 98,
    "display_range_top_percent": 4,
    "display_range_bottom_percent": 55,
    "window_alpha": 90,
    "section_spacing_permill": 24,
    "display_animation": "fade-out",
    "touch_scroll_inertia_enabled": True,
    "touch_scroll_deceleration_percent": 40,
    "touch_scroll_minimum_velocity_cm_s": 5,
    "touch_scroll_maximum_velocity_cm_s": 35,
    "desktop_sidebar_items": [
        copy.deepcopy(item) for item in DEFAULT_DESKTOP_SIDEBAR_ITEMS
    ],
}
TOUCH_SCROLL_LIMITS = {
    "touch_scroll_deceleration_percent": (10, 200),
    "touch_scroll_minimum_velocity_cm_s": (1, 50),
    "touch_scroll_maximum_velocity_cm_s": (5, 100),
}


def touch_scroll_parameters(config):
    """Return enabled flag and QScroller metrics in meter and second units."""
    values = {}
    for key, (minimum, maximum) in TOUCH_SCROLL_LIMITS.items():
        try:
            value = int(config.get(key, DEFAULT_CONFIG[key]))
        except (TypeError, ValueError):
            value = DEFAULT_CONFIG[key]
        values[key] = max(minimum, min(maximum, value))
    if values["touch_scroll_minimum_velocity_cm_s"] > values["touch_scroll_maximum_velocity_cm_s"]:
        values["touch_scroll_minimum_velocity_cm_s"] = values["touch_scroll_maximum_velocity_cm_s"]
    enabled = config.get(
        "touch_scroll_inertia_enabled",
        DEFAULT_CONFIG["touch_scroll_inertia_enabled"],
    )
    if not isinstance(enabled, bool):
        enabled = DEFAULT_CONFIG["touch_scroll_inertia_enabled"]
    return (
        enabled,
        values["touch_scroll_deceleration_percent"] / 100.0,
        values["touch_scroll_minimum_velocity_cm_s"] / 100.0,
        values["touch_scroll_maximum_velocity_cm_s"] / 100.0,
    )
TRAY_MENU_ACTIONS = (
    ("dashboard", "仪表盘"),
    ("assignment_edit", "编辑作业"),
    ("assignment_preview", "预览作业"),
    ("desktop", "桌面"),
    ("restart", "重启程序"),
    ("exit", "退出"),
)
ASSIGNMENT_SUBJECT_NAMES = {
    "chinese": "语文", "maths": "数学", "foreign_language": "外语", "history": "历史",
    "politics": "政治", "physics": "物理", "chemistry": "化学",
    "biology": "生物", "geography": "地理", "it": "信息", "pe": "体育",
    "music": "音乐", "art": "美术", "other": "其他",
}
DEFAULT_SUBJECTS = tuple(ASSIGNMENT_SUBJECT_NAMES)
DISPLAY_ANIMATION_REGISTRY = {
    "fade-out": {
        "label": "淡出循环（默认）",
        "defaults": {
            "scroll_step_interval": 30,
            "scroll_step_size": 1,
            "scroll_end_pause": 1200,
            "restart_pause": 800,
            "fast_rewind": False,
            "fade_interval": 15,
            "fade_step": 3,
        },
        "parameters": (
            "scroll_step_interval",
            "scroll_step_size",
            "scroll_end_pause",
            "restart_pause",
            "fast_rewind",
            "fade_interval",
            "fade_step",
        ),
    },
    "seamless_scroll": {
        "label": "无缝滚动",
        "defaults": {
            "seamless_step_interval": 16,
            "seamless_step_size": 1,
            "seamless_loop_pause": 0,
            "seamless_loop_gap_permill": 80,
        },
        "parameters": (
            "seamless_step_interval",
            "seamless_step_size",
            "seamless_loop_pause",
            "seamless_loop_gap_permill",
        ),
    },
}

DISPLAY_ANIMATION_DEFAULTS = {
    name: dict(spec["defaults"])
    for name, spec in DISPLAY_ANIMATION_REGISTRY.items()
}
TITLE_THEME_REGISTRY = {
    "none": {
        "label": "无",
        "defaults": {},
        "parameters": (),
    },
    "basic_color_block": {
        "label": "基础色块（默认）",
        "defaults": {
            "title_font_color": "#FFFFFF",
            "title_primary_color": "#315E7D",
            "title_secondary_color": "#4C8DB4",
            "title_outline_opacity": 80,
            "title_guide_line_width_permill": 8,
        },
        "parameters": (
            ("title_font_color", "标题字体颜色", "color"),
            ("title_primary_color", "标题主要颜色", "color"),
            ("title_secondary_color", "标题次要颜色", "color"),
            ("title_outline_opacity", "描边透明度（%）", "percent"),
            ("title_guide_line_width_permill", "标题引导线粗（‰）", "permill"),
        ),
    },
}
TITLE_THEME_DEFAULTS = {
    name: dict(spec["defaults"])
    for name, spec in TITLE_THEME_REGISTRY.items()
}


def normalize_tray_menu_preferences(config, component_items=()):
    """Return a complete, duplicate-free tray menu order and visibility list."""
    keys = [key for key, _label in TRAY_MENU_ACTIONS] + [key for key, _package, _item in component_items]
    configured_order = config.get("tray_menu_action_order", keys)
    if not isinstance(configured_order, (list, tuple)):
        configured_order = keys
    order = []
    for key in configured_order:
        if isinstance(key, str) and key in keys and key not in order:
            order.append(key)
    order.extend(key for key in keys if key not in order)

    configured_visible = config.get(
        "tray_menu_visible_actions",
        DEFAULT_CONFIG["tray_menu_visible_actions"],
    )
    if not isinstance(configured_visible, (list, tuple)):
        configured_visible = keys
    visible_set = {
        key for key in configured_visible
        if isinstance(key, str) and key in keys
    }
    saved_order = config.get("tray_menu_action_order", [])
    if not isinstance(saved_order, (list, tuple)):
        saved_order = []
    if "desktop" not in saved_order:
        visible_set.add("desktop")
        order.remove("desktop")
        order.insert(order.index("assignment_preview") + 1, "desktop")
    for key, _package, item in component_items:
        if key not in saved_order and item["default_enabled"]:
            visible_set.add(key)
    visible = [key for key in keys if key in visible_set]
    return order, visible


def data_directory(application_dir):
    """Return the data directory without creating files or directories."""
    return Path(application_dir) / "data"


def custom_directory(application_dir):
    """Return HWM's private custom data directory without creating it."""
    return component_custom_directory(application_dir, "hwm")


def custom_data_directory(application_dir):
    """Return the root containing HWM and external component data."""
    return data_directory(application_dir) / "custom"


def component_custom_directory(application_dir, component_id):
    """Return a component's isolated custom data directory."""
    if not isinstance(component_id, str) or not re.fullmatch(
        r"[a-z][a-z0-9_]{0,31}", component_id
    ):
        raise ValueError("无效的组件 ID")
    return custom_data_directory(application_dir) / component_id


def load_custom_params(application_dir, directory, defaults_table, name, label):
    """Load a named preset's parameters from its custom data file."""
    defaults = defaults_table.get(name)
    if defaults is not None and not defaults:
        return {}
    if defaults is None:
        defaults = next(
            (values for values in defaults_table.values() if values), {}
        )
    path = custom_directory(application_dir) / directory / "{}.json".format(name)
    if not path.is_file():
        save_custom_params(application_dir, directory, defaults_table, name, defaults)
        from runtime import show_windows_notification
        show_windows_notification(
            "活跃的{}自定义数据文件意外丢失\n已将{}重置为默认值".format(label, label),
            "加载{}自定义数据时出现错误".format(label),
        )

    loaded = read_json_file(path)
    if not isinstance(loaded, dict):
        raise ValueError("{}自定义数据文件必须是 JSON 对象".format(label))
    return {key: loaded.get(key, value) for key, value in defaults.items()}


def initialize_custom_params(application_dir):
    """Create missing preset files before the first post-welcome parameter read."""
    for directory, defaults_table in (
        ("display_animation", DISPLAY_ANIMATION_DEFAULTS),
        ("title_theme", TITLE_THEME_DEFAULTS),
    ):
        for name, defaults in defaults_table.items():
            if not defaults:
                continue
            path = custom_directory(application_dir) / directory / "{}.json".format(name)
            if not path.is_file():
                save_custom_params(application_dir, directory, defaults_table, name, defaults)


def save_custom_params(application_dir, directory, defaults_table, name, params):
    """Persist a preset's parameters under the custom data directory."""
    defaults = defaults_table.get(name)
    if defaults is not None and not defaults:
        return
    if defaults is None:
        defaults = next(
            (values for values in defaults_table.values() if values), {}
        )
    normalized = {}
    for key in defaults:
        normalized[key] = params.get(key, defaults[key])
    target_dir = custom_directory(application_dir) / directory
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / "{}.json".format(name)
    if path.is_file():
        existing = read_json_file(path)
        if isinstance(existing, dict):
            normalized = {**existing, **normalized}
    _save_json(path, normalized)


def load_display_animation_params(application_dir, name):
    return load_custom_params(
        application_dir, "display_animation", DISPLAY_ANIMATION_DEFAULTS, name, "显示动画"
    )


def save_display_animation_params(application_dir, name, params):
    save_custom_params(
        application_dir, "display_animation", DISPLAY_ANIMATION_DEFAULTS, name, params
    )


def load_title_theme_params(application_dir, name):
    return load_custom_params(
        application_dir, "title_theme", TITLE_THEME_DEFAULTS, name, "标题主题"
    )


def save_title_theme_params(application_dir, name, params):
    save_custom_params(application_dir, "title_theme", TITLE_THEME_DEFAULTS, name, params)


def initialize_data_directory(application_dir):
    ensure_backup_layout(application_dir)
    return data_directory(application_dir)


def subject_names(config, defaults):
    subjects = config.get("assignment_subjects")
    if subjects == {} and config.get("assignment_subjects_empty"):
        return {}
    if not isinstance(subjects, dict) or not subjects:
        return defaults
    return {
        key: item["name"] for key, item in subjects.items()
        if key.strip() and isinstance(item, dict)
        and isinstance(item.get("name"), str) and item["name"].strip()
    } or defaults


def archive_subject_names(config, defaults):
    """旧档案可能保留 english，显式配置的同名科目优先"""
    names = subject_names(config, defaults)
    if "foreign_language" in names and "english" not in names:
        return {**names, "english": names["foreign_language"]}
    return names


def default_assignment_data(config=None):
    return [{subject: []} for subject in subject_names(config or {}, DEFAULT_SUBJECTS)]


def _open_shared_handle(path, access):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_ulong,
                                  ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p]
    kernel.CreateFileW.restype = ctypes.c_void_p
    # FILE_SHARE_READ | WRITE | DELETE, OPEN_EXISTING
    handle = kernel.CreateFileW(str(path), access, 7, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return kernel, handle


def read_shared_bytes(path, limit=-1):
    """Allow atomic replacement while a reader holds the previous version."""
    if sys.platform != "win32":
        with Path(path).open("rb") as stream:
            return stream.read(limit)
    import msvcrt

    kernel, handle = _open_shared_handle(path, 0x80000000)  # GENERIC_READ
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(ctypes.c_void_p(handle))
        raise
    with os.fdopen(fd, "rb") as stream:
        return stream.read(limit)


def read_json_file(path):
    return json.loads(read_shared_bytes(path).decode("utf-8-sig"))


_DOCUMENT_LOCK = threading.RLock()
_CACHE_SIZE = 8 * 1024 * 1024
_SNAPSHOT_HEADER = struct.Struct("<32sI")  # file version, payload length


@lru_cache(maxsize=2)
def _document_cache(key):
    # Anonymous paging-file mappings survive while at least one process uses them.
    tag = "Local\\HomeworkManagerSnapshot-" + hashlib.sha256(key.encode()).hexdigest()
    return mmap.mmap(-1, _CACHE_SIZE, tagname=tag)


def _cache_for(path):
    if sys.platform == "win32":
        try:
            return _document_cache(str(path.resolve()).casefold())
        except (OSError, ValueError):
            pass
    return None


def _version(info):
    return hashlib.sha256(str((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)).encode()).digest()


def _store_snapshot(cache, version, payload):
    # Invalidate first so an interrupted writer never leaves a partial snapshot valid.
    start = _SNAPSHOT_HEADER.size
    cache[:start] = bytes(start)
    if len(payload) <= _CACHE_SIZE - start:
        cache[start:start + len(payload)] = payload
        _SNAPSHOT_HEADER.pack_into(cache, 0, version, len(payload))


def _load_document(path):
    payload = None
    with _file_lock(_DOCUMENT_LOCK, path, "Document"):
        cache = _cache_for(path)
        if cache is not None:
            version = _version(path.stat())
            cached_version, size = _SNAPSHOT_HEADER.unpack_from(cache)
            start = _SNAPSHOT_HEADER.size
            if cached_version == version and 0 < size <= _CACHE_SIZE - start:
                payload = cache[start:start + size]
        if payload is None:
            payload = read_shared_bytes(path)
            if cache is not None and version == _version(path.stat()):
                _store_snapshot(cache, version, payload)
    return json.loads(payload.decode("utf-8-sig"))


def _commit_document(path, temporary, payload):
    with _file_lock(_DOCUMENT_LOCK, path, "Document"):
        identity = temporary.stat()
        cache = _cache_for(path)
        replace_with_retry(temporary, path)
        if cache is not None:
            _store_snapshot(cache, _version(identity), payload)
    if sys.platform == "win32":
        from runtime import notify_document_saved
        notify_document_saved(path.name)
    return identity


def load_config(config_file):
    config = DEFAULT_CONFIG.copy()
    try:
        document = _load_document(Path(config_file))
    except (OSError, ValueError):
        return config
    if not isinstance(document, dict):
        return config
    config.update(document)
    subjects = config.get("assignment_subjects")
    if isinstance(subjects, dict):
        legacy = subjects.get("english")
        if (isinstance(legacy, dict) and legacy.get("name") == "外语"
                and "foreign_language" not in subjects):
            subjects = config["assignment_subjects"] = {
                ("foreign_language" if key == "english" else key): item
                for key, item in subjects.items()
            }
        buttons = config.get("assignment_dictionary_buttons")
        if "english" not in subjects and isinstance(buttons, list):
            for button in buttons:
                if isinstance(button, dict) and button.get("subject") == "english":
                    button["subject"] = "foreign_language"
    if "dashboard_color" not in document and isinstance(document.get("dashboard_dark_mode"), bool):
        config["dashboard_color"] = "dark" if document["dashboard_dark_mode"] else "light"
    if config.get("dashboard_color") not in ("windows", "light", "dark"):
        config["dashboard_color"] = "windows"
    if config.get("dashboard_accent") not in ("preset", "windows", "light", "dark", "custom"):
        config["dashboard_accent"] = "preset"
    if not isinstance(config.get("dashboard_custom_accent"), str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", config["dashboard_custom_accent"]):
        config["dashboard_custom_accent"] = DEFAULT_CONFIG["dashboard_custom_accent"]
    if config.get("dashboard_splash_background") not in ("custom", "windows", "accent"):
        config["dashboard_splash_background"] = DEFAULT_CONFIG["dashboard_splash_background"]
    if not isinstance(config.get("dashboard_custom_splash_background"), str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", config["dashboard_custom_splash_background"]):
        config["dashboard_custom_splash_background"] = DEFAULT_CONFIG["dashboard_custom_splash_background"]
    try:
        config["assignment_marker_size_percent"] = max(1, min(150, int(config["assignment_marker_size_percent"])))
    except (KeyError, TypeError, ValueError):
        config["assignment_marker_size_percent"] = DEFAULT_CONFIG["assignment_marker_size_percent"]
    for key in ("title_alignment", "assignment_alignment"):
        value = config.get(key)
        config[key] = value if value in ("left", "right") else DEFAULT_CONFIG[key]
    if not isinstance(config.get("assignment_marker"), str):
        config["assignment_marker"] = DEFAULT_CONFIG["assignment_marker"]
    if config.get("assignment_marker_side") not in ("left", "right"):
        config["assignment_marker_side"] = DEFAULT_CONFIG["assignment_marker_side"]
    if not isinstance(config.get("assignment_marker_color"), str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", config["assignment_marker_color"]):
        config["assignment_marker_color"] = DEFAULT_CONFIG["assignment_marker_color"]
    config["desktop_info_items"] = desktop_info_items(config.get("desktop_info_items"))
    config["desktop_info_order"] = desktop_info_order(config.get("desktop_info_order"))
    if config.get("desktop_info_position") not in DESKTOP_INFO_POSITIONS:
        config["desktop_info_position"] = "top_left"
    config["desktop_sidebar_items"] = normalize_desktop_sidebar_items(
        config.get("desktop_sidebar_items")
    )
    for key, (minimum, maximum) in TOUCH_SCROLL_LIMITS.items():
        try:
            config[key] = max(minimum, min(maximum, int(config[key])))
        except (KeyError, TypeError, ValueError):
            config[key] = DEFAULT_CONFIG[key]
    if not isinstance(config.get("touch_scroll_inertia_enabled"), bool):
        config["touch_scroll_inertia_enabled"] = DEFAULT_CONFIG["touch_scroll_inertia_enabled"]
    if config["touch_scroll_minimum_velocity_cm_s"] > config["touch_scroll_maximum_velocity_cm_s"]:
        config["touch_scroll_minimum_velocity_cm_s"] = config["touch_scroll_maximum_velocity_cm_s"]
    return config


def save_config(config_file, config):
    _save_json(Path(config_file), dict(config), shared=True)


_STORAGE_LOCK = threading.Lock()


@contextmanager
def _file_lock(thread_lock, file_path, namespace):
    with thread_lock:
        if sys.platform != "win32":
            yield
            return
        path = str(Path(file_path).resolve()).casefold()
        name = f"Local\\HomeworkManager{namespace}-" + hashlib.sha256(path.encode("utf-8")).hexdigest()
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        kernel32.WaitForSingleObject.restype = ctypes.c_ulong
        kernel32.ReleaseMutex.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel32.CreateMutexW(None, False, name)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        acquired = False
        try:
            result = kernel32.WaitForSingleObject(handle, 0xFFFFFFFF)
            if result not in (0, 0x80):
                raise ctypes.WinError(ctypes.get_last_error())
            acquired = True
            yield
        finally:
            if acquired:
                kernel32.ReleaseMutex(handle)
            kernel32.CloseHandle(handle)


def _storage_lock(storage_file):
    return _file_lock(_STORAGE_LOCK, storage_file, "Storage")


def _load_storage_unlocked(storage_file):
    try:
        storage = read_json_file(storage_file)
        return storage if isinstance(storage, dict) else {}
    except (OSError, ValueError):
        return {}


def load_storage(storage_file):
    with _storage_lock(storage_file):
        return _load_storage_unlocked(storage_file)


def _save_json(path, document, *, shared=False, indent=4):
    payload = json.dumps(document, ensure_ascii=False, indent=indent) + "\n"
    return _save_payload(path, payload.encode("utf-8"), shared)


def _save_payload(path, payload, shared):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".{}.tmp".format(uuid.uuid4().hex))
    try:
        temporary.write_bytes(payload)
        if shared:
            return _commit_document(path, temporary, payload)
        identity = temporary.stat()
        replace_with_retry(temporary, path)
        return identity
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass  # 保留原始保存错误


def _save_storage_unlocked(storage_file, storage):
    _save_json(Path(storage_file), storage)


def save_storage(storage_file, storage):
    with _storage_lock(storage_file):
        _save_storage_unlocked(storage_file, storage)


def update_storage(storage_file, updates):
    with _storage_lock(storage_file):
        storage = _load_storage_unlocked(storage_file)
        storage.update(updates)
        _save_storage_unlocked(storage_file, storage)


def load_assignment_data(assignment_file, *, config=None):
    assignment_path = Path(assignment_file)
    try:
        data = _load_document(assignment_path)
        if isinstance(data, dict):
            if "english" in data and "foreign_language" not in data:
                if config is None:
                    config = load_config(assignment_path.with_name("config.json"))
                if "english" not in subject_names(config, DEFAULT_SUBJECTS):
                    data = {
                        ("foreign_language" if key == "english" else key): items
                        for key, items in data.items()
                    }
            return [{subject: assignments} for subject, assignments in data.items()]
        raise ValueError("assignment.json 必须是 JSON 对象")
    except FileNotFoundError:
        try:
            from runtime import show_windows_notification
            show_windows_notification(
                "活跃的作业文件意外丢失\n已将作业文件重置为空", "加载作业时出现错误"
            )
        except Exception:
            pass

    if config is None:
        config = load_config(assignment_path.with_name("config.json"))
    data = default_assignment_data(config)
    save_assignment_data(assignment_path, data)
    return data


def _replace_open_file(temporary, path):
    """Use FileRenameInfoEx so existing shared readers can finish on the old file."""
    class RenameInfo(ctypes.Structure):
        _fields_ = [("flags", ctypes.c_ulong), ("root", ctypes.c_void_p),
                    ("length", ctypes.c_ulong), ("name", ctypes.c_wchar * 1)]

    name = os.path.abspath(path).encode("utf-16-le")
    buffer = ctypes.create_string_buffer(ctypes.sizeof(RenameInfo) + len(name))
    info = RenameInfo.from_buffer(buffer)
    info.flags = 3  # FILE_RENAME_REPLACE_IF_EXISTS | FILE_RENAME_POSIX_SEMANTICS
    info.length = len(name)
    ctypes.memmove(ctypes.addressof(buffer) + RenameInfo.name.offset, name, len(name))
    kernel, handle = _open_shared_handle(temporary, 0x10000)  # DELETE
    try:
        kernel.SetFileInformationByHandle.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong
        ]
        return bool(kernel.SetFileInformationByHandle(handle, 22, buffer, len(buffer)))
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


def replace_with_retry(temporary, path):
    temporary = Path(temporary)
    # Windows 读取句柄可能短暂阻止替换，限制同步保存的等待时间
    delays = iter((0.01, 0.02, 0.04, 0.08))
    while True:
        try:
            temporary.replace(path)
            return
        except OSError as error:
            if getattr(error, "winerror", None) not in (5, 32, 33):
                raise
            if sys.platform == "win32":
                try:
                    if _replace_open_file(temporary, path):
                        return
                except OSError:
                    pass  # Keep the original error and bounded retry on older systems.
            delay = next(delays, None)
            if delay is None:
                raise
            time.sleep(delay)


def save_assignment_data(assignment_file, data):
    path = Path(assignment_file)
    if isinstance(data, list):
        normalized = {}
        for item in data:
            if isinstance(item, dict):
                normalized.update(item)
    elif isinstance(data, dict):
        normalized = dict(data)
    else:
        raise ValueError("作业数据必须是 JSON 对象")
    snapshot = json.dumps(normalized, ensure_ascii=False, indent=4)
    identity = _save_payload(path, (snapshot + "\n").encode(), path.name == "assignment.json")
    return snapshot, identity


STATS_FILENAME = "stats.json"
_STATS_LOCK = threading.Lock()


def _stats_write_lock(application_dir):
    return _file_lock(_STATS_LOCK, stats_file(application_dir), "Stats")


def stats_file(application_dir):
    return data_directory(application_dir) / STATS_FILENAME


def default_stats():
    return {
        "first_launch_at": "",
        "settings_saved_count": 0,
        "push_count": 0,
        "push_email_count": 0,
        "push_dingtalk_count": 0,
        "push_qq_bot_count": 0,
    }


def load_stats(application_dir):
    stats = default_stats()
    try:
        loaded = read_json_file(stats_file(application_dir))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return stats
    if not isinstance(loaded, dict):
        return stats
    for key, default in stats.items():
        value = loaded.get(key)
        if isinstance(default, int):
            if isinstance(value, int) and value >= 0:
                stats[key] = value
        elif isinstance(value, str):
            stats[key] = value
    return stats


def save_stats(application_dir, stats):
    _save_json(stats_file(application_dir), stats)


def _earliest_data_timestamp(application_dir):
    candidates = (
        data_directory(application_dir) / "config.json",
        data_directory(application_dir) / "assignment.json",
    )
    timestamps = []
    for path in candidates:
        try:
            timestamps.append(path.stat().st_ctime)
        except OSError:
            continue
    return min(timestamps) if timestamps else None


def record_first_launch(application_dir):
    """在首次完成配置后写入首次启动时间，已有记录时保持不变。"""
    with _stats_write_lock(application_dir):
        stats = load_stats(application_dir)
        if stats["first_launch_at"]:
            return stats
        timestamp = _earliest_data_timestamp(application_dir)
        stats["first_launch_at"] = (
            datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S")
            if timestamp is not None
            else datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        )
        save_stats(application_dir, stats)
        return stats


def update_stats(
    application_dir, settings_saved=0, push_count=0, push_emails=0,
    push_dingtalks=0, push_qq_bot_messages=0,
):
    with _stats_write_lock(application_dir):
        stats = load_stats(application_dir)
        stats["settings_saved_count"] += settings_saved
        stats["push_count"] += push_count
        stats["push_email_count"] += push_emails
        stats["push_dingtalk_count"] += push_dingtalks
        stats["push_qq_bot_count"] += push_qq_bot_messages
        save_stats(application_dir, stats)
        return stats


def backup_display_name(path):
    path = Path(path)
    name = path.name
    for extension in BACKUP_EXTENSIONS.values():
        if name.endswith(extension):
            name = name[:-len(extension)]
            break
    if name.startswith("auto_"):
        index = name[len("auto_"):]
        if index.isdigit():
            return "自动档案（{}）".format(index)
    return name


def backup_created_at(path):
    # copy2 保留源文件修改时间，计划应以生成档案的时间为准
    stat = Path(path).stat()
    return datetime.fromtimestamp(getattr(stat, "st_birthtime", stat.st_ctime))


def backup_modified_time(path, *, info=None):
    if info is None:
        info = Path(path).stat()
    return datetime.fromtimestamp(info.st_mtime).strftime(
        "%Y-%m-%d %H:%M:%S"
    )


def list_backups(application_dir, backup_type):
    if backup_type not in BACKUP_TYPES:
        raise ValueError("未知档案类型: {}".format(backup_type))
    ensure_backup_layout(application_dir)
    extension = BACKUP_EXTENSIONS[backup_type]
    return sorted(
        (
            path
            for path in backup_directory(application_dir, backup_type).glob(
                "*" + extension
            )
            if path.is_file()
        ),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )


def create_config_backup(application_dir):
    config_file = data_directory(application_dir) / "config.json"
    if not config_file.is_file():
        return None
    ensure_backup_layout(application_dir)
    backup = next_backup_path(
        backup_directory(application_dir, "config"), ".json.bak", automatic=True
    )
    shutil.copy2(config_file, backup)
    return backup


_DIRECTORY_INFO = "directories.json"
_DIRECTORY_INFO_LIMIT = 4 * 1024 * 1024


def _invalid_custom_part(part):
    return (
        part in ("", ".", "..") or part.endswith((".", " "))
        or any(ord(char) < 32 or char in '<>:"/\\|?*' for char in part)
        or (ntpath.isreserved(part) if hasattr(ntpath, "isreserved")
            else PureWindowsPath(part).is_reserved())
    )


def validate_directory_descriptions(value):
    if not isinstance(value, dict):
        raise ValueError("自定义数据目录说明必须是对象")
    seen = set()
    for path, description in value.items():
        if (not isinstance(path, str) or not isinstance(description, str)
                or path.casefold() in seen
                or (path != "." and any(_invalid_custom_part(p) for p in path.split("/")))):
            raise ValueError(f"无效的自定义数据目录说明：{path}")
        seen.add(path.casefold())
    return value


def _declared_directory(parts, lookup):
    """Assign a file to the closest declared ancestor, keeping root files separate."""
    if not parts:
        return lookup.get(".")
    for length in range(len(parts), 0, -1):
        key = lookup.get("/".join(parts[:length]).casefold())
        if key is not None:
            return key
    return None


def _custom_backup_contents(application_dir):
    from dashboard.components.packages import builtin_packages, discover_components

    custom_dir = custom_data_directory(application_dir)
    files, descriptions = [], {}
    if not custom_dir.is_dir():
        return custom_dir, files, descriptions
    packages = (*builtin_packages().values(), *discover_components(Path(application_dir) / "components"))
    rules = {p.id: p.data_descriptions for p in packages if p.id and p.data_descriptions is not None}
    lookups = {name: {key.casefold(): key for key in paths} for name, paths in rules.items()}

    def collect(directory):
        if directory.is_symlink() or getattr(directory, "is_junction", lambda: False)():
            return
        relative = directory.relative_to(custom_dir)
        component = relative.parts[0] if relative.parts else None
        allowed = rules.get(component.casefold()) if component else None
        if allowed is not None:
            root = custom_dir / component
            key = _declared_directory(relative.parts[1:], lookups[component.casefold()])
            if key is None and not any((root / path).is_relative_to(directory) for path in allowed):
                return
        for path in directory.iterdir():
            if path.is_symlink():
                continue
            if path.is_dir():
                collect(path)
            elif path.is_file():
                if component is None and path.name.casefold() == _DIRECTORY_INFO:
                    raise ValueError("自定义数据根目录中的 directories.json 为档案保留文件名")
                if allowed is not None:
                    if key is None:
                        continue
                    descriptions.setdefault(component, {})[key] = allowed[key]
                files.append(path)

    collect(custom_dir)
    return custom_dir, sorted(files), descriptions


def _directory_info_bytes(descriptions):
    raw = json.dumps(descriptions, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")
    if len(raw) > _DIRECTORY_INFO_LIMIT:
        raise ValueError("自定义数据目录说明过大")
    return raw


def _write_directory_info(archive, descriptions):
    if descriptions:
        import tarfile
        raw = _directory_info_bytes(descriptions)
        info = tarfile.TarInfo(_DIRECTORY_INFO)
        info.size = len(raw)
        archive.addfile(info, io.BytesIO(raw))


def _write_custom_backup(backup, custom_dir, files, descriptions):
    with _archive_target(backup, validate_custom_archive) as target:
        with _open_custom_archive(fileobj=target, mode="w") as archive:
            _write_directory_info(archive, descriptions)
            for path in files:
                archive.add(path, arcname=path.relative_to(custom_dir).as_posix(), recursive=False)


def custom_directory_hash(application_dir):
    return _custom_contents_hash(*_custom_backup_contents(application_dir))


def _custom_contents_hash(custom_dir, files, descriptions):
    if not files:
        return None
    hasher = hashlib.sha256()
    if descriptions:
        hasher.update(_directory_info_bytes(descriptions))
    for path in files:
        hasher.update(
            str(path.relative_to(custom_dir)).encode("utf-8", "replace")
        )
        hasher.update(b"\0")
        hasher.update(read_shared_bytes(path))
    return hasher.hexdigest()


def _open_custom_archive(*args, **kwargs):
    # 常驻进程仅在实际读写自定义档案时加载 tarfile
    import tarfile

    return tarfile.open(*args, **kwargs)


def create_custom_backup(application_dir, force=False):
    """仅在自定义数据内容变化时打包一份 tar 档案"""
    ensure_backup_layout(application_dir)
    contents = _custom_backup_contents(application_dir)
    current_hash = _custom_contents_hash(*contents)
    if current_hash is None:
        return None
    directory = backup_directory(application_dir, "custom")
    state_file = directory / ".custom_backup_state.json"
    last_hash = None
    try:
        last_hash = json.loads(
            state_file.read_text(encoding="utf-8")
        ).get("hash")
    except (OSError, json.JSONDecodeError, TypeError, AttributeError):
        pass
    if current_hash == last_hash and not force:
        return None
    backup = next_backup_path(directory, ".tar", automatic=True)
    _write_custom_backup(backup, *contents)
    state_file.write_text(
        json.dumps({"hash": current_hash}, ensure_ascii=False, indent=4),
        encoding="utf-8",
    )
    return backup


def create_manual_backup(application_dir, backup_type, name):
    if backup_type not in BACKUP_TYPES:
        raise ValueError("未知档案类型: {}".format(backup_type))
    name = validate_backup_name(name)
    ensure_backup_layout(application_dir)
    directory = backup_directory(application_dir, backup_type)
    backup = next_backup_path(
        directory, BACKUP_EXTENSIONS[backup_type], name=name
    )
    if backup_type == "config":
        source = data_directory(application_dir) / "config.json"
        if not source.is_file():
            raise FileNotFoundError(str(source))
        shutil.copy2(source, backup)
    elif backup_type == "assignment":
        source = data_directory(application_dir) / "assignment.json"
        if not source.is_file():
            raise FileNotFoundError(str(source))
        shutil.copy2(source, backup)
    else:
        _write_custom_backup(backup, *_custom_backup_contents(application_dir))
    return backup


@contextmanager
def _archive_target(destination, validate=None):
    destination = Path(destination)
    temporary = destination.with_name(f".{uuid.uuid4().hex}.tmp")
    created = False
    try:
        with temporary.open("xb") as target:
            created = True
            yield target
        if validate is not None:
            validate(temporary)
        temporary.replace(destination)
    finally:
        if created:
            temporary.unlink(missing_ok=True)


def copy_archive_file(source, destination, validate=None):
    with _archive_target(destination, validate) as target:
        with Path(source).open("rb") as original:
            shutil.copyfileobj(original, target)


def _custom_archive_members(archive):
    members = {}
    for member in archive.getmembers():
        path = PurePosixPath(member.name)
        if (
            path.is_absolute()
            or ".." in path.parts
            or not (member.isfile() or member.isdir())
            or (not path.parts and not member.isdir())
            or any(_invalid_custom_part(part) for part in path.parts)
        ):
            raise ValueError(f"TAR 包含不支持的路径或文件类型：{member.name}")
        key = tuple(part.casefold() for part in path.parts)
        if key in members:
            raise ValueError(f"TAR 包含重复路径：{member.name}")
        members[key] = member
    for path, member in members.items():
        if any(parent in members and not members[parent].isdir() for parent in (
            path[:length] for length in range(1, len(path))
        )):
            raise ValueError(f"TAR 路径的上级不是目录：{member.name}")
    return list(members.values())


def _custom_archive_groups(archive):
    groups = {}
    descriptions = {}
    for member in _custom_archive_members(archive):
        parts = PurePosixPath(member.name).parts
        if not parts:
            continue
        if len(parts) == 1 and parts[0].casefold() == _DIRECTORY_INFO and member.isfile():
            from dashboard.components import unique_json_keys
            if member.size > _DIRECTORY_INFO_LIMIT:
                raise ValueError("自定义数据目录说明过大")
            with archive.extractfile(member) as stream:
                try:
                    descriptions = json.load(stream, object_pairs_hook=unique_json_keys)
                except RecursionError as error:
                    raise ValueError("自定义数据目录说明嵌套过深") from error
            if not isinstance(descriptions, dict):
                raise ValueError("自定义数据目录说明无效")
            continue
        directory = parts[0] if len(parts) > 1 or member.isdir() else "."
        groups.setdefault(directory, []).append(member)
    archive.fileobj.seek(archive.offset)
    if archive.fileobj.read(1024) != bytes(1024):
        raise ValueError("TAR 不完整或结束标记无效")
    for component, entries in descriptions.items():
        if component not in groups or not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", component.casefold()):
            raise ValueError("自定义数据目录说明中的组件无效")
        validate_directory_descriptions(entries)
    return groups, descriptions


def custom_archive_details(path):
    with _open_custom_archive(path, "r:") as archive:
        groups, descriptions = _custom_archive_groups(archive)
        return sorted(groups, key=str.casefold), descriptions


def validate_custom_archive(path):
    """Return top-level directories, using '.' for loose files at the root."""
    return custom_archive_details(path)[0]


def copy_custom_archive(source, destination, directories):
    """Accept component names or a mapping to selected paths (None for whole groups)."""
    selected = set(directories)
    if not selected:
        raise ValueError("请至少选择一个数据目录")
    if Path(destination).exists() and Path(source).samefile(destination):
        raise ValueError("请选择与原档案不同的保存位置")
    with _archive_target(destination, validate_custom_archive) as target:
        with _open_custom_archive(source, "r:") as archive:
            groups, descriptions = _custom_archive_groups(archive)
            if selected - groups.keys():
                raise ValueError("档案中的数据目录已变化，请重新选择")
            metadata = {}
            for name in selected:
                requested = directories[name] if isinstance(directories, dict) else None
                declared = descriptions.get(name)
                if requested is None:
                    if declared:
                        metadata[name] = declared
                    continue
                if not requested or not declared or not set(requested) <= declared.keys():
                    raise ValueError("档案中的数据目录已变化，请重新选择")
                lookup = {key.casefold(): key for key in declared}
                included = {}
                members = []
                for member in groups[name]:
                    if not member.isfile():
                        continue
                    parts = PurePosixPath(member.name).parts[1:-1]
                    key = _declared_directory(parts, lookup)
                    if key in requested:
                        members.append(member)
                        included[key] = declared[key]
                if not members:
                    raise ValueError("所选目录中没有数据，请重新选择")
                groups[name] = members
                metadata[name] = included
            with _open_custom_archive(fileobj=target, mode="w") as output:
                _write_directory_info(output, metadata)
                for directory, members in groups.items():
                    if directory not in selected:
                        continue
                    for member in members:
                        if member.isdir():
                            output.addfile(member)
                        else:
                            with archive.extractfile(member) as content:
                                output.addfile(member, content)


def restore_custom_backup(application_dir, path):
    custom_dir = custom_data_directory(application_dir)
    custom_dir.mkdir(parents=True, exist_ok=True)
    root_resolved = custom_dir.resolve()
    with _open_custom_archive(path, "r:") as tar:
        groups, _ = _custom_archive_groups(tar)
        members = [member for group in groups.values() for member in group]
        for member in members:
            target = (custom_dir / member.name).resolve()
            if target != root_resolved and root_resolved not in target.parents:
                raise ValueError("档案包含非法路径，已取消恢复")
        tar.extractall(custom_dir, members=members, filter="data")


def restore_backup(application_dir, backup_type, backup_path, create_automatic_backup=True):
    backup_path = Path(backup_path)
    if backup_type not in BACKUP_TYPES:
        raise ValueError("未知档案类型: {}".format(backup_type))
    if not backup_path.is_file():
        raise FileNotFoundError(str(backup_path))
    if backup_type == "custom":
        if create_automatic_backup:
            create_custom_backup(application_dir, force=True)
        restore_custom_backup(application_dir, backup_path)
        return
    if backup_type == "assignment":
        assignment_file = data_directory(application_dir) / "assignment.json"
        if create_automatic_backup and assignment_file.is_file():
            automatic = next_backup_path(
                backup_directory(application_dir, "assignment"),
                ".json.bak",
                automatic=True,
            )
            shutil.copy2(assignment_file, automatic)
        _restore_document(backup_path, assignment_file)
        return
    if create_automatic_backup:
        create_config_backup(application_dir)
    _restore_document(backup_path, data_directory(application_dir) / "config.json")


def _restore_document(source, path):
    temporary = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
    try:
        shutil.copy2(source, temporary)
        _commit_document(path, temporary, temporary.read_bytes())
    finally:
        temporary.unlink(missing_ok=True)
