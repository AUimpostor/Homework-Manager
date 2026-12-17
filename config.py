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

import hashlib
import ctypes
import json
import ntpath
import re
import shutil
import sys
import tarfile
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath


BACKUP_TYPES = ("config", "custom", "assignment")
BACKUP_EXTENSIONS = {
    "config": ".json.bak",
    "custom": ".tar",
    "assignment": ".json.bak",
}


def marker_hidden(assignment, config):
    if "hide_marker" in assignment:
        return assignment["hide_marker"] is True
    legacy_key = "ignore_prefix" if config.get("assignment_marker_side") == "左侧" else "ignore_suffix"
    return assignment.get(legacy_key) is True


def assignment_marker(assignment, config, number):
    """Resolve the optional marker for a one-based subject position."""
    if marker_hidden(assignment, config):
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
    backup_root = data_directory(application_dir) / "backup"
    backup_root.mkdir(parents=True, exist_ok=True)
    for backup_type in BACKUP_TYPES:
        backup_directory(application_dir, backup_type).mkdir(parents=True, exist_ok=True)

    legacy_state = backup_root / ".custom_backup_state.json"
    custom_state = backup_directory(application_dir, "custom") / legacy_state.name
    if legacy_state.is_file():
        if custom_state.exists():
            legacy_state.unlink()
        else:
            legacy_state.replace(custom_state)

    prefixes = {
        "config": "config_",
        "custom": "custom_",
        "assignment": "assignment_",
    }
    for source in sorted(
        (path for path in backup_root.iterdir() if path.is_file()),
        key=lambda path: (path.stat().st_ctime, path.name),
    ):
        if source.name == legacy_state.name:
            continue
        backup_type = next(
            (
                item for item in BACKUP_TYPES
                if source.name.startswith(prefixes[item])
                and source.name.endswith(BACKUP_EXTENSIONS[item])
            ),
            None,
        )
        if backup_type is None:
            continue
        destination = next_backup_path(
            backup_directory(application_dir, backup_type),
            BACKUP_EXTENSIONS[backup_type],
            automatic=True,
        )
        source.replace(destination)


DEFAULT_CONFIG = {
    "builtin_components": {},
    "title_width_permill": 55,
    "title_length_permill": 55,
    "title_font_size": 24,
    "assignment_font_size": 22,
    "assignment_clipboard_buttons": [],
    "secondary_assignment_font_size": 14,
    "assignment_font_color": "#CFE8FF",
    "secondary_assignment_font_color": "#A9A9A9",
    "title_alignment": "right",
    "assignment_alignment": "right",
    "title_theme": "basic_color_block",
    "auto_start_display": False,
    "tray_click_action": "fluent_dashboard",
    "open_action": "fluent_dashboard",
    "school": "",
    "class": "",
    "assignment_marker": "- %n%",
    "assignment_marker_side": "右侧",
    "assignment_marker_color": "#E1F1FF",
    "assignment_marker_size_percent": 75,
    "dashboard_full_acrylic": True,
    "dashboard_dark_mode": False,
    "tray_menu_visible_actions": [
        "fluent_dashboard", "assignment_edit", "assignment_preview",
        "restart", "exit",
    ],
    "tray_menu_action_order": [
        "fluent_dashboard", "assignment_edit",
        "assignment_preview", "restart", "exit",
    ],
    "display_range_left_percent": 35,
    "display_range_right_percent": 98,
    "display_range_top_percent": 4,
    "display_range_bottom_percent": 55,
    "window_alpha": 90,
    "section_spacing_permill": 24,
    "display_animation": "fade-out",
}
TRAY_MENU_ACTIONS = (
    ("fluent_dashboard", "仪表盘"),
    ("assignment_edit", "编辑作业"),
    ("assignment_preview", "预览作业"),
    ("restart", "重启程序"),
    ("exit", "退出"),
)
DEFAULT_SUBJECTS = (
    "chinese", "maths", "english", "history", "politics", "physics",
    "chemistry", "biology", "geography", "it", "pe", "music", "art", "other",
)
DISPLAY_ANIMATION_REGISTRY = {
    "fade-out": {
        "label": "淡出循环（默认）",
        "defaults": {
            "scroll_step_interval": 30,
            "scroll_step_size": 1,
            "scroll_end_pause": 1200,
            "restart_pause": 800,
            "fade_interval": 15,
            "fade_step": 3,
        },
        "parameters": (
            "scroll_step_interval",
            "scroll_step_size",
            "scroll_end_pause",
            "restart_pause",
            "fade_interval",
            "fade_step",
        ),
    },
    "seamless_scroll": {
        "label": "无缝滚动",
        "defaults": {
            "seamless_step_interval": 20,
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
    """Return the root containing HWM and third-party component data."""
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

    with path.open("r", encoding="utf-8") as source:
        loaded = json.load(source)
    if not isinstance(loaded, dict):
        raise ValueError("{}自定义数据文件必须是 JSON 对象".format(label))
    if any(key not in loaded for key in defaults):
        save_custom_params(
            application_dir,
            directory,
            defaults_table,
            name,
            {key: loaded.get(key, value) for key, value in defaults.items()},
        )
        with path.open("r", encoding="utf-8") as source:
            loaded = json.load(source)
    return {key: loaded[key] for key in defaults}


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
    temporary = path.with_suffix(path.suffix + ".{}.tmp".format(uuid.uuid4().hex))
    with temporary.open("w", encoding="utf-8") as target:
        json.dump(normalized, target, ensure_ascii=False, indent=4)
        target.write("\n")
    temporary.replace(path)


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
    """Create the data directories and move existing root-level user files once."""
    application_dir = Path(application_dir)
    data_dir = data_directory(application_dir)
    backup_dir = data_dir / "backup"
    data_dir.mkdir(parents=True, exist_ok=True)
    backup_dir.mkdir(parents=True, exist_ok=True)
    for name in ("config.json", "assignment.json", "subscriptions.json"):
        source = application_dir / name
        destination = data_dir / name
        if source.is_file() and not destination.exists():
            shutil.move(str(source), str(destination))
    for source in application_dir.glob("config_*.json.bak"):
        destination = backup_dir / source.name
        if not source.is_file():
            continue
        index = 1
        while destination.exists():
            stem = source.name[:-len(".json.bak")]
            destination = backup_dir / "{}_{}.json.bak".format(stem, index)
            index += 1
        shutil.move(str(source), str(destination))
    ensure_backup_layout(application_dir)
    return data_dir


def default_document():
    return [
        {"config": DEFAULT_CONFIG.copy()},
        {"data": [{subject: []} for subject in DEFAULT_SUBJECTS]},
    ]


def _write_default_config(config_file):
    """Write a fresh config file using the built-in defaults."""
    document = default_document()
    path = Path(config_file)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as target:
            json.dump(document[0]["config"], target, ensure_ascii=False, indent=4)
            target.write("\n")
    except OSError:
        pass


def load_config_document(config_file):
    try:
        with Path(config_file).open("r", encoding="utf-8-sig") as source:
            document = json.load(source)
        config = DEFAULT_CONFIG.copy()
        data = []
        legacy_font_color = None
        has_assignment_font_color = False
        legacy_array = isinstance(document, list)
        items = document if legacy_array else [document]
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("config.json 必须是 JSON 对象")
            if legacy_array:
                config_item = item.get("config", {})
            else:
                config_item = item.get("config") if isinstance(item.get("config"), dict) else item
            if isinstance(config_item, dict):
                config.update(config_item)
                if "assignment_marker" not in config_item and any(key in config_item for key in ("assignment_prefix", "assignment_suffix")):
                    side = "左侧" if config_item.get("assignment_prefix") else "右侧"
                    config["assignment_marker_side"] = side
                    config["assignment_marker"] = config_item.get("assignment_prefix" if side == "左侧" else "assignment_suffix", "")
                config.pop("assignment_prefix", None)
                config.pop("assignment_suffix", None)
                for old_key, new_key in (
                    ("title_width", "title_width_permill"),
                    ("title_length", "title_length_permill"),
                    ("section_spacing", "section_spacing_permill"),
                    ("display_range_left", "display_range_left_percent"),
                    ("display_range_right", "display_range_right_percent"),
                    ("display_range_top", "display_range_top_percent"),
                    ("display_range_bottom", "display_range_bottom_percent"),
                ):
                    if new_key not in config_item and old_key in config_item:
                        config[new_key] = config_item[old_key]
                    config.pop(old_key, None)
                for obsolete_key in (
                    "dashboard_width", "dashboard_height",
                    "dashboard_width_percent", "dashboard_height_percent",
                    "editor_width",
                    "editor_height", "editor_subject_width",
                    "editor_width_percent", "editor_height_percent",
                    "editor_action_order", "editor_visible_actions",
                    "editor_visible_management_actions", "editor_management_action_order",
                    "subject_list_width_percent",
                    "content_padding_x_permill", "content_padding_y_permill",
                    "scroll_step_interval", "scroll_step_size",
                    "scroll_end_pause", "restart_pause", "fade_interval", "fade_step",
                    "title_font_color", "title_primary_color", "title_secondary_color",
                    "title_outline_opacity", "title_guide_line_width",
                    "title_guide_line_width_permill",
                    "title_background_color", "title_guide_line_color",
                ):
                    config.pop(obsolete_key, None)
                legacy_font_color = config_item.get("font_color", legacy_font_color)
                has_assignment_font_color |= "assignment_font_color" in config_item
            if isinstance(item.get("data"), list):
                data.extend(item["data"])
        if legacy_font_color is not None:
            if not has_assignment_font_color:
                config["assignment_font_color"] = legacy_font_color
        return config, data
    except FileNotFoundError:
        return DEFAULT_CONFIG.copy(), default_document()[1]["data"]
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        _write_default_config(config_file)
        return DEFAULT_CONFIG.copy(), default_document()[1]["data"]


def load_config(config_file):
    config, _legacy_data = load_config_document(config_file)
    try:
        config["assignment_marker_size_percent"] = max(1, min(150, int(config["assignment_marker_size_percent"])))
    except (KeyError, TypeError, ValueError):
        config["assignment_marker_size_percent"] = DEFAULT_CONFIG["assignment_marker_size_percent"]
    for key in ("title_alignment", "assignment_alignment"):
        value = config.get(key)
        if isinstance(value, str):
            value = {"靠左": "left", "靠右": "right"}.get(value, value)
        config[key] = value if value in ("left", "right") else DEFAULT_CONFIG[key]
    if not isinstance(config.get("assignment_marker"), str):
        config["assignment_marker"] = DEFAULT_CONFIG["assignment_marker"]
    if config.get("assignment_marker_side") not in ("左侧", "右侧"):
        config["assignment_marker_side"] = DEFAULT_CONFIG["assignment_marker_side"]
    if not isinstance(config.get("assignment_marker_color"), str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", config["assignment_marker_color"]):
        config["assignment_marker_color"] = DEFAULT_CONFIG["assignment_marker_color"]
    config.pop("fluent_dashboard_geometry", None)
    # 旧版“仪表盘”入口已移除，统一回退到仪表盘
    for key in ("open_action", "tray_click_action"):
        if config.get(key) == "dashboard":
            config[key] = "fluent_dashboard"
    # 旧配置首次升级时套用新的托盘默认项
    tray_order = config.get("tray_menu_action_order")
    tray_visible = config.get("tray_menu_visible_actions")
    if (
        isinstance(tray_order, (list, tuple))
        and isinstance(tray_visible, (list, tuple))
        and "assignment_edit" not in tray_order
        and "assignment_edit" not in tray_visible
    ):
        config["tray_menu_action_order"] = list(
            DEFAULT_CONFIG["tray_menu_action_order"]
        )
        config["tray_menu_visible_actions"] = list(
            DEFAULT_CONFIG["tray_menu_visible_actions"]
        )
    return config


def save_config(config_file, config):
    path = Path(config_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".{}.tmp".format(uuid.uuid4().hex))
    with temporary.open("w", encoding="utf-8") as target:
        json.dump(config, target, ensure_ascii=False, indent=4)
        target.write("\n")
    temporary.replace(path)


def load_storage(storage_file):
    try:
        with Path(storage_file).open("r", encoding="utf-8-sig") as source:
            storage = json.load(source)
        return storage if isinstance(storage, dict) else {}
    except (OSError, ValueError):
        return {}


def save_storage(storage_file, storage):
    path = Path(storage_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".{}.tmp".format(uuid.uuid4().hex))
    with temporary.open("w", encoding="utf-8") as target:
        json.dump(storage, target, ensure_ascii=False, indent=4)
        target.write("\n")
    temporary.replace(path)


def load_assignment_data(assignment_file, legacy_config_file=None):
    assignment_path = Path(assignment_file)
    try:
        with assignment_path.open("r", encoding="utf-8") as source:
            data = json.load(source)
        if isinstance(data, dict):
            return [{subject: assignments} for subject, assignments in data.items()]
        if isinstance(data, list):
            return data
        raise ValueError("assignment.json 必须是 JSON 对象")
    except FileNotFoundError:
        try:
            from runtime import show_windows_notification
            show_windows_notification(
                "活跃的作业文件意外丢失\n已将作业文件重置为空", "加载作业时出现错误"
            )
        except Exception:
            pass

    data = None
    migrated_legacy_data = False
    if legacy_config_file is not None:
        try:
            with Path(legacy_config_file).open("r", encoding="utf-8") as source:
                legacy_document = json.load(source)
            if isinstance(legacy_document, list):
                data = []
                for item in legacy_document:
                    if isinstance(item, dict) and isinstance(item.get("data"), list):
                        data.extend(item["data"])
                        migrated_legacy_data = True
        except (OSError, json.JSONDecodeError, TypeError):
            data = None
    if data is None:
        data = default_document()[1]["data"]
    save_assignment_data(assignment_path, data)
    if migrated_legacy_data:
        save_config(legacy_config_file, load_config(legacy_config_file))
    return data


def save_assignment_data(assignment_file, data):
    path = Path(assignment_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".{}.tmp".format(uuid.uuid4().hex))
    if isinstance(data, list):
        normalized = {}
        for item in data:
            if isinstance(item, dict):
                normalized.update(item)
    elif isinstance(data, dict):
        normalized = dict(data)
    else:
        raise ValueError("作业数据必须是 JSON 对象")
    for subject, entries in normalized.items():
        if isinstance(entries, list) and any(
            isinstance(entry, dict) and "date_assigned" in entry for entry in entries
        ):
            normalized[subject] = [
                {key: value for key, value in entry.items() if key != "date_assigned"}
                if isinstance(entry, dict) else entry
                for entry in entries
            ]
    with temporary.open("w", encoding="utf-8") as target:
        json.dump(normalized, target, ensure_ascii=False, indent=4)
        target.write("\n")
    temporary.replace(path)


STATS_FILENAME = "stats.json"
_STATS_LOCK = threading.Lock()


@contextmanager
def _stats_write_lock(application_dir):
    with _STATS_LOCK:
        if sys.platform != "win32":
            yield
            return
        path = str(stats_file(application_dir).resolve()).casefold()
        name = "Local\\HomeworkManagerStats-" + hashlib.sha256(
            path.encode("utf-8")
        ).hexdigest()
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


def stats_file(application_dir):
    return data_directory(application_dir) / STATS_FILENAME


def default_stats():
    return {
        "first_launch_at": "",
        "settings_saved_count": 0,
        "push_count": 0,
        "push_email_count": 0,
        "push_dingtalk_count": 0,
    }


def load_stats(application_dir):
    stats = default_stats()
    try:
        loaded = json.loads(
            stats_file(application_dir).read_text(encoding="utf-8")
        )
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
    path = stats_file(application_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".{}.tmp".format(uuid.uuid4().hex))
    with temporary.open("w", encoding="utf-8") as target:
        json.dump(stats, target, ensure_ascii=False, indent=4)
        target.write("\n")
    temporary.replace(path)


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
    push_dingtalks=0,
):
    with _stats_write_lock(application_dir):
        stats = load_stats(application_dir)
        stats["settings_saved_count"] += settings_saved
        stats["push_count"] += push_count
        stats["push_email_count"] += push_emails
        stats["push_dingtalk_count"] += push_dingtalks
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


def backup_modified_time(path):
    return datetime.fromtimestamp(Path(path).stat().st_mtime).strftime(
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


def custom_directory_hash(application_dir):
    custom_dir = custom_data_directory(application_dir)
    if not custom_dir.is_dir():
        return None
    files = sorted(path for path in custom_dir.rglob("*") if path.is_file())
    if not files:
        return None
    hasher = hashlib.sha256()
    for path in files:
        hasher.update(
            str(path.relative_to(custom_dir)).encode("utf-8", "replace")
        )
        hasher.update(b"\0")
        hasher.update(path.read_bytes())
    return hasher.hexdigest()


def create_custom_backup(application_dir, force=False):
    """仅在自定义数据内容变化时打包一份 tar 档案"""
    ensure_backup_layout(application_dir)
    current_hash = custom_directory_hash(application_dir)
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
    custom_dir = custom_data_directory(application_dir)
    with tarfile.open(backup, "w") as tar:
        for path in sorted(
            item for item in custom_dir.rglob("*") if item.is_file()
        ):
            tar.add(path, arcname=str(path.relative_to(custom_dir)))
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
        custom_dir = custom_data_directory(application_dir)
        with tarfile.open(backup, "w") as tar:
            if custom_dir.is_dir():
                for path in sorted(
                    item for item in custom_dir.rglob("*") if item.is_file()
                ):
                    tar.add(path, arcname=str(path.relative_to(custom_dir)))
    return backup


def copy_archive_file(source, destination, validate=None):
    destination = Path(destination)
    temporary = destination.with_name(f".{uuid.uuid4().hex}.tmp")
    created = False
    try:
        with temporary.open("xb") as target:
            created = True
            with Path(source).open("rb") as original:
                shutil.copyfileobj(original, target)
        if validate is not None:
            validate(temporary)
        temporary.replace(destination)
    finally:
        if created:
            temporary.unlink(missing_ok=True)


def _custom_archive_members(archive):
    members = {}
    for member in archive.getmembers():
        path = PurePosixPath(member.name)
        if (
            path.is_absolute()
            or ".." in path.parts
            or not (member.isfile() or member.isdir())
            or (not path.parts and not member.isdir())
            or any(
                part.endswith((".", " "))
                or any(ord(char) < 32 or char in '<>:"/\\|?*' for char in part)
                or (
                    ntpath.isreserved(part) if hasattr(ntpath, "isreserved")
                    else PureWindowsPath(part).is_reserved()
                )
                for part in path.parts
            )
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


def validate_custom_archive(path):
    with tarfile.open(path, "r:") as archive:
        _custom_archive_members(archive)
        archive.fileobj.seek(archive.offset)
        if archive.fileobj.read(1024) != bytes(1024):
            raise ValueError("TAR 不完整或结束标记无效")


def restore_custom_backup(application_dir, path):
    custom_dir = custom_data_directory(application_dir)
    custom_dir.mkdir(parents=True, exist_ok=True)
    root_resolved = custom_dir.resolve()
    with tarfile.open(path, "r:") as tar:
        members = _custom_archive_members(tar)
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
        shutil.copy2(backup_path, assignment_file)
        return
    if create_automatic_backup:
        create_config_backup(application_dir)
    shutil.copy2(
        backup_path, data_directory(application_dir) / "config.json"
    )
