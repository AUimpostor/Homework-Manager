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

from pathlib import Path
import shutil
import uuid

from PySide6.QtCore import QSize
from PySide6.QtGui import QColor, QFont

from config import (
    DEFAULT_CONFIG,
    DESKTOP_EXIT_ACTIONS,
    DESKTOP_SIDEBAR_TYPES,
    desktop_exit_preferences, desktop_exit_needs_confirmation,
    DISPLAY_ANIMATION_REGISTRY,
    TITLE_THEME_REGISTRY,
    DESKTOP_INFO_FIELDS,
    DESKTOP_INFO_VALUE_FORMATS,
    DESKTOP_DATE_TOKENS,
    DESKTOP_TIME_TOKENS,
    DESKTOP_INFO_POSITIONS,
    DESKTOP_INFO_POSITION_LABELS,
    DESKTOP_INFO_SIZE_LABELS,
    DESKTOP_INFO_ALIGNMENT_LABELS,
    desktop_info_items,
    desktop_info_order,
    TRAY_MENU_ACTIONS,
    backup_directory,
    create_custom_backup,
    data_directory,
    load_assignment_data,
    save_assignment_data,
    ensure_backup_layout,
    load_config,
    load_storage,
    load_display_animation_params,
    load_title_theme_params,
    next_backup_path,
    normalize_desktop_sidebar_items,
    normalize_tray_menu_preferences,
    save_config,
    save_display_animation_params,
    save_title_theme_params,
    update_stats,
)
from dashboard.builtin_pages import (
    _load_dashboard_entries,
    registered_page_card_details,
    registered_page_cards,
)
from dashboard.constants import ACCENT, assignment_subjects
from desktop_window_rules import OPTIONAL_FIELDS, read_rules, validate_rule
from dashboard.page_base import DashboardPage
from dashboard.page_layout import (
    build_standard_dashboard_footer,
    populate_dashboard_action_menu,
)
from dashboard.popup import AnimatedActionMenu
from dashboard.resources import APPLICATION_DIR, CONFIG_FILE, dashboard_icon_spec
from dashboard.widgets.display_range import DisplayRangePicker
from dashboard.widgets.inputs import (
    NumberSlider,
    SettingsBrowseEdit,
    SettingsColorButton,
    SettingsComboBox,
    SettingsLineEdit,
    SettingsSwitch,
)
from dashboard.widgets.lists import DashboardSchemaList
from dashboard.widgets.painting import make_icon
from dashboard.widgets.scrolling import (
    ANIMATION_PARAMETER_UI,
    RESTART_REQUIRED_CONFIG_KEYS,
    TITLE_THEME_PARAMETER_UI,
)
from runtime import (
    notify_config_saved,
    show_restart_notification,
    show_windows_notification,
    show_archive_notice,
    update_display_startup,
)


class DashboardSettingsPage(DashboardPage):
    """设置页以内嵌双栏布局呈现，并直接编辑应用配置"""

    SIDEBAR_GROUP_LABEL = "设置"
    SEARCH_DIRECTORY = "settings"
    RANGE_KEYS = tuple(f"display_range_{side}_percent" for side in ("left", "right", "top", "bottom"))

    CATEGORY_DEFINITIONS = (
        {
            "display_name": "作业浮窗",
            "content": "设置作业浮窗窗口",
            "glyph": "\uE7F4",
            "id": "display",
            "builder": "_build_display_category",
        },
        {
            "display_name": "作业显示",
            "content": "调整显示的作业内容",
            "glyph": "\uE790",
            "id": "appearance",
            "builder": "_build_appearance_category",
        },
        {
            "display_name": "编辑",
            "content": "启用概述、所有科目",
            "glyph": "\uE70F",
            "id": "editing",
            "builder": "_build_editing_category",
        },
        {
            "display_name": "信息",
            "content": "学校、班级",
            "glyph": "\uE77B",
            "id": "custom_info",
            "builder": "_build_custom_info_category",
        },
        {
            "display_name": "程序",
            "content": "启动、打开方式和窗口尺寸",
            "glyph": "\uE71D",
            "id": "preferences",
            "builder": "_build_preferences_category",
        },
        {
            "display_name": "桌面",
            "content": "调整桌面侧边栏的操作和项目",
            "glyph": "\uE7F4",
            "id": "desktop",
            "builder": "_build_desktop_category",
        },
        {
            "display_name": "界面外观",
            "content": "调整界面外观",
            "glyph": "\uE790",
            "id": "dashboard_appearance",
            "builder": "_build_dashboard_appearance_category",
        },
    )

    OPEN_ACTIONS = (
        ("dashboard", "仪表盘"),
        ("assignment_edit", "编辑作业"),
    )
    TRAY_ACTIONS = tuple(item for item in TRAY_MENU_ACTIONS if item[0] != "desktop") + (("menu", "托盘菜单"),)

    def _initialize_page_state(self):
        self._loading = True
        self._dirty = False
        self._config = load_config(CONFIG_FILE)
        self._subjects = None
        self._animation_params = {}
        self._title_theme_params = {}
        self._title_theme_params_link = None
        self._title_theme_params_link_spec = None
        self._tray_menu_prefs = None
        self._desktop_sidebar_items = None
        self._saved_desktop_sidebar_items = None
        self._desktop_sidebar_list = None

    def _build_ui(self):
        super()._build_ui()
        self._load_values()

    def _ensure_category(self, index):
        creating = self._categories[index][2] is None
        page = super()._ensure_category(index)
        if creating and not self._loading:
            self.dashboard._resize_search()
        return page

    def _create_page_control(self, spec):
        control = super()._create_page_control(spec)
        if spec.get("key") == "assignment_marker":
            control.set_template_tokens("%n%")
        if not self._loading and spec.get("key"):
            self._loading = True
            try:
                self._set_control_value(control, self._config.get(spec["key"]))
                self._scale_control(control, self._scale)
            finally:
                self._loading = False
        return control

    def _build_footer(self, layout):
        entries = _load_dashboard_entries("settings/footer.json", {
            "show_cancel": self._show_cancel_menu,
            "cancel": self._cancel_changes,
            "save": self._save,
        })
        footer, widgets = build_standard_dashboard_footer(self, entries)
        self.status = widgets["status"]
        self.cancel_button = widgets["cancel"]
        self.save_button = widgets["save"]
        self.cancel_menu = AnimatedActionMenu(self.cancel_button)
        self.cancel_menu.setObjectName("settingsCancelMenu")
        self.cancel_confirm_action, = populate_dashboard_action_menu(
            self.cancel_menu, next(entry["choices"] for entry in entries if entry.get("id") == "cancel"), self._scale
        )
        layout.addWidget(footer)

    def _scale_footer(self, scale):
        self.cancel_button.apply_scale(scale)
        cancel_size = max(32, round(36 * scale))
        self.cancel_button.setFixedSize(cancel_size, cancel_size)
        cancel_icon_size = max(15, round(16 * scale))
        self.cancel_button.setIconSize(QSize(cancel_icon_size, cancel_icon_size))
        self.save_button.apply_scale(scale)
        self.save_button.setMinimumWidth(round(92 * scale))
        self.save_button.setFixedHeight(round(36 * scale))
        cancel_font = QFont(self.font())
        cancel_font.setFamilies(["Segoe UI", "Microsoft YaHei UI"])
        cancel_font.setPixelSize(max(9, round(14 * scale)))
        self.cancel_menu.setFont(cancel_font)
        self.cancel_menu.setMinimumWidth(self.cancel_button.width())
        cancel_icon_size = max(15, round(16 * scale))
        self.cancel_confirm_action.setIcon(
            make_icon("\uE73E", "#25252a", cancel_icon_size)
        )

    def _build_display_category(self):
        page, _ = self._new_category()
        entries = _load_dashboard_entries("settings/display.json", {
            "display_animation_choices": [
                (key, entry["label"]) for key, entry in DISPLAY_ANIMATION_REGISTRY.items()
            ],
            "edit_animation_parameters": self._edit_animation_parameters,
            "select_display_range": self._select_display_range,
            "edit_display_range": self._edit_display_range,
            "accent": ACCENT,
        })
        self._animation_params_link = None
        return self._render_schema(page, entries)

    def _set_display_range(self, bounds):
        if bounds != self._display_range:
            self._display_range = bounds
            self._mark_dirty("display_range")

    def _edit_display_range(self):
        sliders = []
        entries = []
        for label, value in zip(("左侧", "右侧", "顶部", "底部"), self._display_range):
            slider = NumberSlider(0, 100, " %", self)
            slider.apply_scale(self._scale)
            slider.setValue(value)
            sliders.append(slider)
            entries.append({"type": "item", "label": label, "control": slider})

        def commit():
            bounds = tuple(slider.value() for slider in sliders)
            left, right, top, bottom = bounds
            if left >= right or top >= bottom:
                self.dashboard.show_message_popup("显示区域无效", "左侧必须小于右侧，顶部必须小于底部")
                return
            self._set_display_range(bounds)
            self.dashboard.close_popup_page()

        entries.append({"type": "actions", "footer": True, "buttons": [
            {"label": "取消", "callback": self.dashboard.close_popup_page},
            {"label": "确定", "callback": commit, "color": ACCENT},
        ]})
        self.dashboard.show_top_level_popup("手动调整显示区域", entries=entries)

    def _select_display_range(self):
        window = self.window()
        picker = DisplayRangePicker(
            self._display_range,
            tuple(DEFAULT_CONFIG[key] for key in self.RANGE_KEYS),
            self._scale, window,
        )

        def finish(result):
            if result == picker.DialogCode.Accepted:
                self._set_display_range(picker.bounds)
            picker.deleteLater()
            if not window._closing:
                window.show()
                window.activateWindow()

        picker.finished.connect(finish)
        window._shutdown_bridge.requested.connect(picker.reject)
        window.hide()
        picker.showFullScreen()
        picker.activateWindow()

    def _build_appearance_category(self):
        page, _ = self._new_category()
        entries = _load_dashboard_entries("settings/appearance.json", {
            "title_theme_choices": [
                (key, spec["label"]) for key, spec in TITLE_THEME_REGISTRY.items()
            ],
            "edit_title_theme_parameters": self._edit_title_theme_parameters,
        })
        theme_params_link = next(
            item for entry in entries for item in entry.get("children", ())
            if item.get("id") == "title_theme_parameters"
        )
        self._render_schema(page, entries)
        effect_rows = {
            item["key"]: item["row"] for entry in entries
            for item in entry.get("children", ())
            if item.get("key", "").startswith("display_text_")
        }
        for effect, keys in (
            ("shadow", ("radius", "strength")),
            ("outline", ("color", "radius")),
        ):
            control = self._controls[f"display_text_{effect}_enabled"]

            def update_effect_visibility(_checked=None, *, control=control, effect=effect, keys=keys):
                for key in keys:
                    effect_rows[f"display_text_{effect}_{key}"].setEnabled(control.isChecked())

            control.toggled.connect(update_effect_visibility)
            update_effect_visibility()
        self._title_theme_params_link_spec = theme_params_link
        self._title_theme_params_link = theme_params_link["widget"]
        self._controls["title_theme"].currentIndexChanged.connect(
            self._update_title_theme_parameters_link
        )
        self._update_title_theme_parameters_link()
        return page

    def _build_preferences_category(self):
        page, _ = self._new_category()
        desktop_action = (("desktop", "Homework Manager 桌面"),) if "hwm_desktop" in self.dashboard._active_component_ids else ()
        entries = _load_dashboard_entries("settings/preferences.json", {
            "open_actions": self.OPEN_ACTIONS + desktop_action,
            "tray_actions": self.TRAY_ACTIONS + desktop_action,
            "edit_tray_menu": self._edit_tray_menu,
        })
        self._render_schema(page, entries)
        return page

    def _read_subjects(self):
        path = data_directory(APPLICATION_DIR) / "assignment.json"
        try:
            data = load_assignment_data(path) if path.is_file() else []
        except (OSError, ValueError) as error:
            self.dashboard.show_message_popup("读取作业失败", str(error))
            data = []
        records = assignment_subjects(self._config, (key for item in data for key in item))
        return [dict(row, original_key=row["key"]) for row in records]

    def _build_editing_category(self):
        page, _ = self._new_category()
        self._saved_subjects = self._read_subjects()
        self._subjects = self._saved_subjects.copy()
        entries = _load_dashboard_entries("settings/editing.json", {
            "subjects": self._subjects,
            "icon": lambda record: record["icon"],
            "add_subject": lambda *_: self._edit_subject(),
            "edit_subject": lambda record, index: self._edit_subject(index),
            "delete_subject": self._delete_subject,
        })
        self._render_schema(page, entries)
        self._subject_list = self._category_components[page]["subjects"]
        return page

    def _refresh_subject_list(self):
        self._subject_list.set_data(self._subjects)
        self._refresh_category_stack_height()
        self._mark_dirty("assignment_subjects")

    def _delete_subject(self, record, index):
        key = record.get("original_key")
        path = data_directory(APPLICATION_DIR) / "assignment.json"
        if key is not None and path.is_file():
            try:
                data = load_assignment_data(path)
            except (OSError, ValueError) as error:
                self.dashboard.show_message_popup("读取作业失败", str(error))
                return
            if any(group.get(key, []) != [] for group in data):
                self.dashboard.show_message_popup(
                    "无法删除此科目", "我们发现此科目下还有作业，为了保证这不是错误的删除，请先移走或移除此科目的全部作业",
                )
                return

        def confirm():
            self.dashboard.close_popup_page()
            DashboardSchemaList.remove_item(self._subjects, index)
            self._refresh_subject_list()

        self.dashboard.show_top_level_popup("删除科目", entries=[
            {"type": "text", "text": f"确定删除科目“{record['name']}”吗？保存设置后生效"},
            {"type": "actions", "footer": True, "buttons": [
                {"label": "取消", "callback": self.dashboard.close_popup_page},
                {"label": "删除", "callback": confirm, "color": ACCENT},
            ]},
        ])

    def _edit_subject(self, index=None):
        current = self._subjects[index] if index is not None else {"icon": "\uE8D6"}
        fields = {}
        for key in ("icon", "name", "key"):
            field = SettingsLineEdit()
            field.apply_scale(self._scale)
            value = current.get(key, "")
            if key == "icon" and len(value) == 1 and "\uE000" <= value <= "\uF8FF":
                value = f"U+{ord(value):04X}"
            field.setText(value)
            fields[key] = field

        def commit():
            item = {key: field.text().strip() for key, field in fields.items()}
            icon = item["icon"]
            if icon.upper().startswith("U+"):
                try:
                    icon = chr(int(icon[2:], 16))
                except (ValueError, OverflowError):
                    icon = ""
            if len(icon) != 1 or not (icon.isprintable() or "\uE000" <= icon <= "\uF8FF") or icon.isspace():
                self.dashboard.show_message_popup("图标无效", "请输入单个可见字符或有效的图标编码")
                return
            item["icon"] = icon
            for key, label in (("name", "显示名"), ("key", "内部名")):
                if not item[key] or any(i != index and row[key] == item[key]
                                        for i, row in enumerate(self._subjects)):
                    self.dashboard.show_message_popup("科目无效", f"{label}不能为空或与其他科目重复")
                    return
            if item["key"] == "global":
                self.dashboard.show_message_popup("科目无效", "内部名 global 已用于全局词典")
                return
            item["original_key"] = current.get("original_key")
            if index is None:
                DashboardSchemaList.add_item(self._subjects, item)
            else:
                self._subjects[index] = item
            self._refresh_subject_list()
            self.dashboard.close_popup_page()

        entries = _load_dashboard_entries("popup/settings/subject.json", {
            **fields,
            "close": self.dashboard.close_popup_page,
            "commit": commit,
            "accent": ACCENT,
        })
        self.dashboard.show_top_level_popup(
            "添加科目" if index is None else "更改科目", entries=entries,
        )

    def _build_custom_info_category(self):
        page, _ = self._new_category()
        entries = _load_dashboard_entries("settings/custom_info.json")
        self._render_schema(page, entries)
        return page

    def _build_dashboard_appearance_category(self):
        page, _ = self._new_category()
        entries = _load_dashboard_entries("settings/dashboard_appearance.json")
        self._render_schema(page, entries)
        custom_entry = next(
            item for section in entries for item in section.get("children", [])
            if item.get("key") == "dashboard_custom_accent"
        )
        accent_control = self._controls["dashboard_accent"]

        def update_custom_accent_visibility(*_args):
            custom_entry["row"].setVisible(accent_control.currentData() == "custom")
            self._refresh_category_stack_height()

        accent_control.currentIndexChanged.connect(update_custom_accent_visibility)
        update_custom_accent_visibility()
        return page

    def _build_desktop_category(self):
        page, _layout = self._new_category()
        items = normalize_desktop_sidebar_items(
            self._config.get("desktop_sidebar_items")
        )
        self._desktop_sidebar_items = [dict(item) for item in items]
        self._saved_desktop_sidebar_items = [dict(item) for item in items]
        self._reset_window_rules()
        self._info_items = desktop_info_items(self._config.get("desktop_info_items"))
        self._info_order = desktop_info_order(self._config.get("desktop_info_order"))
        entries = _load_dashboard_entries("settings/desktop.json", {
            "info_positions": [(p, DESKTOP_INFO_POSITION_LABELS[p]) for p in DESKTOP_INFO_POSITIONS],
            "info_items": self._info_records(),
            "info_actions": self._info_actions,
            "reorder_info_items": self._reorder_info_items,
            "sidebar_items": self._desktop_sidebar_records(),
            "window_records": self._window_records(),
            "window_actions": self._window_actions,
            "import_window_rules": self._import_window_rules,
            "new_window_rule": lambda *_: self._edit_window_rule(),
            "sidebar_icon": self._desktop_sidebar_icon,
            "sidebar_actions": self._desktop_sidebar_actions,
            "add_sidebar_item": self._add_desktop_sidebar_item,
            "reorder_sidebar_items": self._reorder_desktop_sidebar_items,
            "desktop_notice": "启用内置组件“桌面”后即可调整桌面设置",
        })
        self._render_schema(page, entries)
        components = self._category_components[page]
        self._desktop_sidebar_list = components["desktop_sidebar_items"]
        self._window_list = components["desktop_window_rules"]
        self._info_list = components["desktop_info_items"]
        info_switch = self._controls["desktop_info_enabled"]
        position_row = next(
            item["row"] for entry in entries for item in entry.get("children", ())
            if item.get("key") == "desktop_info_position"
        )
        for widget in (position_row, self._info_list):
            info_switch.toggled.connect(widget.setEnabled)
            widget.setEnabled(info_switch.isChecked())
        notice = components["desktop_notice"]
        enabled = "hwm_desktop" in self.dashboard._active_component_ids
        page.setEnabled(enabled)
        notice.parentWidget().setVisible(not enabled)
        return page

    def _reset_window_rules(self):
        self._window_rules = []
        rules = self._config.get("desktop_window_rules")
        for item in rules if isinstance(rules, list) else ():
            try:
                self._window_rules.append(validate_rule(item))
            except ValueError:
                continue

    def _window_records(self):
        records = []
        for index, rule in enumerate(self._window_rules):
            match = rule["match"]
            state = "已启用" if rule["enabled"] else "已禁用"
            details = []
            for key, label in (("width", "宽"), ("height", "高")):
                if key in match:
                    details.append(f"{label} {match[key]}")
            if "topmost" in match:
                details.append("置顶" if match["topmost"] else "非置顶")
            if "tool_window" in match:
                details.append("工具窗口" if match["tool_window"] else "非工具窗口")
            records.append({
                "id": str(index), "enabled": rule["enabled"],
                "title": match["title"] or match["class_name"],
                "subtitle": "  ".join([state, match["process"], *details]),
            })
        return records

    def _windows_changed(self):
        self._window_list.set_data(self._window_records())
        self._refresh_category_stack_height()
        self._mark_dirty("desktop_window_rules")

    def _window_actions(self, record):
        index = int(record["id"])

        def toggle(*_):
            rule = self._window_rules[index]
            rule["enabled"] = not rule["enabled"]
            self._windows_changed()

        def delete(_record, _index, button=None):
            def confirm():
                self._window_rules.pop(index)
                self._windows_changed()

            self.dashboard.show_confirmation_menu(button, "确定删除", confirm, icon="\uE73E")

        return [
            {"label": "禁用" if record["enabled"] else "启用", "callback": toggle},
            {"label": "更改", "callback": lambda *_: self._edit_window_rule(index)},
            {"label": "删除", "callback": delete, "pass_button": True},
        ]

    def _window_popup(self, title, entries, commit):
        entries.append({"type": "actions", "footer": True, "buttons": [
            {"label": "取消", "callback": self.dashboard.close_popup_page},
            {"label": "确定", "callback": commit, "color": ACCENT},
        ]})
        self.dashboard.show_top_level_popup(title, entries=entries)

    def _import_window_rules(self, *_):
        browse = SettingsBrowseEdit("JSON (*.json)", title="选择窗口规则")
        strict = SettingsSwitch()
        strict.setChecked(False)

        def commit():
            try:
                rules = read_rules(Path(browse.text().strip()))
            except (OSError, ValueError, RecursionError) as error:
                self.dashboard.show_message_popup("无法导入窗口规则", str(error))
                return
            matches = [rule["match"] for rule in self._window_rules]
            before = len(matches)
            for rule in rules:
                if not strict.isChecked():
                    for key in OPTIONAL_FIELDS:
                        rule["match"].pop(key, None)
                if rule["match"] not in matches:
                    self._window_rules.append(rule)
                    matches.append(rule["match"])
            if len(matches) == before:
                self.dashboard.show_message_popup("没有新增窗口", "文件中的窗口规则均已存在")
                return
            self.dashboard.close_popup_page()
            self._windows_changed()

        self._window_popup("导入窗口规则", [{
            "type": "item", "label": "WindowProbe 文件", "control": browse,
            "note": "追加文件中的规则并跳过重复项，导入后请启用所需规则及“隐藏窗口”开关并保存",
        }, {
            "type": "item", "label": "保留尺寸和窗口属性限制", "control": strict,
            "note": "关闭时仅匹配进程名、窗口类名和标题，所有符合条件的窗口都会隐藏",
        }], commit)

    def _edit_window_rule(self, index=None):
        rule = self._window_rules[index] if index is not None else {"enabled": True}
        match = rule.get("match", {})
        entries, controls = [], {}
        for key, label in (("process", "进程名（含 .exe）"), ("class_name", "窗口类名"),
                           ("title", "窗口标题（留空仅匹配无标题窗口）"),
                           ("width", "宽度（像素，留空不限）"), ("height", "高度（像素，留空不限）"),
                           ("topmost", "置顶窗口"), ("tool_window", "工具窗口")):
            if key in ("topmost", "tool_window"):
                control = SettingsComboBox()
                for text, value in (("不限", None), ("是", True), ("否", False)):
                    control.addItem(text, value)
                control.setCurrentIndex(0 if key not in match else 1 if match[key] else 2)
            else:
                control = SettingsLineEdit(str(match.get(key, "")))
            controls[key] = control
            entries.append({"type": "item", "label": label, "control": control})

        def commit():
            values = {key: self._control_value(control) for key, control in controls.items()}
            for key in ("topmost", "tool_window"):
                if values[key] is None:
                    del values[key]
            try:
                for key in ("width", "height"):
                    if not values[key].strip():
                        del values[key]
                        continue
                    if not str(values[key]).isdecimal():
                        raise ValueError("宽度和高度必须是正整数")
                    values[key] = int(values[key])
                updated = validate_rule({**rule, "match": values})
                if any(i != index and r["match"] == updated["match"]
                       for i, r in enumerate(self._window_rules)):
                    raise ValueError("该窗口规则已存在")
            except ValueError as error:
                self.dashboard.show_message_popup("请检查窗口规则", str(error))
                return
            if index is None:
                self._window_rules.append(updated)
            else:
                self._window_rules[index] = updated
            self._windows_changed()
            self.dashboard.close_popup_page()

        self._window_popup("添加窗口规则" if index is None else "更改窗口规则", entries, commit)

    def _info_records(self):
        records = []
        for key in self._info_order:
            title, _ = DESKTOP_INFO_FIELDS[key]
            item = self._info_items[key]
            value = item["text"].strip() if key == "custom" else "……"
            preview = item["format"].replace("%value%", value or "未填写")
            records.append({"id": key, "title": title, "enabled": item["enabled"],
                            "subtitle": f"{DESKTOP_INFO_SIZE_LABELS[item['size']]}  "
                                        f"{DESKTOP_INFO_ALIGNMENT_LABELS[item['alignment']]}"})
        return records

    def _reorder_info_items(self, records, _order):
        self._info_order = desktop_info_order([record.get("id") for record in records])
        self._mark_dirty("desktop_info_order")

    def _info_actions(self, record):
        enabled = self._info_items[record["id"]]["enabled"]
        return [
            {"label": "禁用" if enabled else "启用", "callback": self._toggle_info_item},
            {"label": "更改", "callback": self._edit_info_item},
        ]

    def _update_info_item(self, key, **changes):
        self._info_items[key].update(changes)
        self._info_list.set_data(self._info_records())
        self._queue_category_height_refresh()
        self._mark_dirty("desktop_info_items")

    def _toggle_info_item(self, record, _index=None):
        key = record["id"]
        self._update_info_item(key, enabled=not self._info_items[key]["enabled"])

    def _edit_info_item(self, record, _index=None):
        key = record["id"]
        item = self._info_items[key]
        size = SettingsComboBox()
        for value, label in DESKTOP_INFO_SIZE_LABELS.items():
            size.addItem(label, value)
        self._set_control_value(size, item["size"])
        entries = [{"type": "item", "label": "文本大小", "control": size}]
        alignment = SettingsComboBox()
        for value, label in DESKTOP_INFO_ALIGNMENT_LABELS.items():
            alignment.addItem(label, value)
        self._set_control_value(alignment, item["alignment"])
        entries.append({"type": "item", "label": "位置", "control": alignment})
        if key == "custom":
            field = SettingsLineEdit(item["text"])
            entries.append({"type": "item", "label": "文本内容", "control": field})
        else:
            tokens = DESKTOP_DATE_TOKENS if key == "date" else DESKTOP_TIME_TOKENS
            labels = ("年份", "月份", "日") if key == "date" else ("小时", "分钟", "秒")
            variables = "、".join(f"{token} {label}" for token, label in zip(tokens, labels))
            field = SettingsLineEdit(item["value_format"])
            field.set_template_tokens(*tokens)
            entries.append({"type": "item", "label": "日期格式" if key == "date" else "时间格式",
                            "note": f"可用的变量：{variables}",
                            "control": field})
        template = SettingsLineEdit(item["format"])
        template.set_template_tokens("%value%")
        entries.append({"type": "item", "label": "显示格式", "control": template,
                        "note": f"可用的变量：%value% {record['title']}"})

        def commit():
            changes = {"size": size.currentData(), "alignment": alignment.currentData(),
                       "format": template.text().strip() or DESKTOP_INFO_FIELDS[key][1]}
            if key == "custom":
                changes["text"] = field.text()
            else:
                changes["value_format"] = field.text().strip() or DESKTOP_INFO_VALUE_FORMATS[key]
            self._update_info_item(key, **changes)
            self.dashboard.close_popup_page()

        entries.append({"type": "actions", "footer": True, "buttons": [
            {"label": "取消", "callback": self.dashboard.close_popup_page},
            {"label": "确定", "callback": commit, "color": ACCENT},
        ]})
        self.dashboard.show_top_level_popup(record["title"], entries=entries)

    def _desktop_sidebar_item(self, identifier):
        for item in self._desktop_sidebar_items or []:
            if item.get("id") == identifier:
                return item
        return None

    def _desktop_sidebar_records(self):
        records = []
        for item in self._desktop_sidebar_items or []:
            records.append(self._desktop_sidebar_record(item))
        return records

    def _desktop_sidebar_record(self, item):
        kind = item.get("type", "")
        title = dict(DESKTOP_SIDEBAR_TYPES).get(kind, kind)
        subtitle = ""
        if kind == "exit":
            _, enabled = desktop_exit_preferences(item)
            subtitle = DESKTOP_EXIT_ACTIONS[enabled[0]] if len(enabled) == 1 else f"已启用 {len(enabled)} 个选项"
        elif kind == "dashboard":
            subtitle = "打开仪表盘"
        elif kind == "dashboard_page":
            subtitle = self._dashboard_route_label(item.get("page", ""))
        elif kind == "explorer":
            subtitle = "打开文件资源管理器"
        elif kind in ("file", "directory"):
            path = item.get("path", "")
            name = Path(path).name
            if name:
                title = name
            subtitle = path
        return {
            "id": item.get("id", ""),
            "type": kind,
            "title": title,
            "subtitle": subtitle,
        }

    def _desktop_sidebar_icon(self, record):
        kind = record.get("type")
        if kind == "dashboard_page":
            item = self._desktop_sidebar_item(record.get("id")) or {}
            return self._dashboard_page_glyph(item.get("page", "")) or "\uE8A5"
        return {
            "exit": "\uE7E8",
            "dashboard": dashboard_icon_spec(),
            "explorer": "\uEC50",
            "file": "\uE7C3",
            "directory": "\uE8B7",
        }.get(kind, "\uE7C3")

    def _desktop_sidebar_actions(self, record):
        kind = record.get("type")
        if kind == "exit":
            return [{"label": "更改", "callback": self._edit_desktop_exit}]
        actions = []
        if kind in ("dashboard_page", "file", "directory"):
            actions.append({
                "label": "更改",
                "callback": self._edit_desktop_sidebar_item,
            })
        actions.append({
            "label": "删除",
            "callback": self._delete_desktop_sidebar_item,
            "pass_button": True,
        })
        return actions

    def _refresh_desktop_sidebar_list(self):
        if self._desktop_sidebar_list is not None:
            self._desktop_sidebar_list.set_data(self._desktop_sidebar_records())
        self._queue_category_height_refresh()

    def _append_desktop_sidebar_item(self, item):
        if self._desktop_sidebar_items is None:
            self._desktop_sidebar_items = []
        self._desktop_sidebar_items.append(item)
        self._refresh_desktop_sidebar_list()
        self._mark_dirty("desktop_sidebar_items")

    def _reorder_desktop_sidebar_items(self, records, _order):
        if self._desktop_sidebar_items is None:
            return
        by_id = {item.get("id"): item for item in self._desktop_sidebar_items}
        reordered = [
            by_id[record["id"]]
            for record in records
            if record.get("id") in by_id
        ]
        reordered.extend(
            item for item in self._desktop_sidebar_items
            if item.get("id") not in {record.get("id") for record in records}
        )
        self._desktop_sidebar_items = reordered
        self._mark_dirty("desktop_sidebar_items")

    def _desktop_application_dir(self):
        component_directory = getattr(self.dashboard, "_component_directory", None)
        if component_directory is not None:
            return Path(component_directory).parent
        return None

    def _desktop_page_choices(self):
        return list(registered_page_cards(
            self._config, self._desktop_application_dir()
        ))

    def _dashboard_page_glyph(self, route):
        for page_id, _title, glyph in registered_page_card_details(
            self._config, self._desktop_application_dir()
        ):
            if page_id == route:
                return glyph
        return ""

    def _dashboard_route_label(self, route):
        for value, label in self._desktop_page_choices():
            if value == route:
                return label
        if route.startswith("hwm:"):
            return route[4:].replace("/", " · ")
        return route

    @staticmethod
    def _desktop_path_browse(kind, initial=""):
        if kind == "file":
            browse = SettingsBrowseEdit(title="选择文件")
        else:
            browse = SettingsBrowseEdit(title="选择目录", directory=True)
        if initial:
            browse.setText(initial)
        return browse

    def _edit_desktop_sidebar_path_item(self, item):
        kind = item.get("type")
        is_file = kind == "file"
        browse = self._desktop_path_browse(kind, item.get("path", ""))

        def commit():
            path = browse.text().strip()
            if not path:
                self.dashboard.show_message_popup(
                    "未选择文件" if is_file else "未选择目录",
                    "请先选择要打开的文件" if is_file else "请先选择要打开的目录",
                )
                return
            item["path"] = path
            self._refresh_desktop_sidebar_list()
            self._mark_dirty("desktop_sidebar_items")
            self.dashboard.close_popup_page()

        entries = [
            {
                "type": "item",
                "label": "文件" if is_file else "目录",
                "note": "选择要选中的任意文件" if is_file else "选择要打开的任意目录",
                "control": browse,
            },
            {
                "type": "actions",
                "footer": True,
                "buttons": [
                    {"label": "取消", "callback": self.dashboard.close_popup_page},
                    {"label": "确定", "callback": commit, "color": ACCENT},
                ],
            },
        ]
        self.dashboard.show_top_level_popup(
            "更改文件" if is_file else "更改目录", entries=entries
        )

    def _choose_desktop_sidebar_page(self, current=None):
        choices = self._desktop_page_choices()
        if not choices:
            self.dashboard.show_message_popup("无法选择页面", "当前没有可打开的仪表盘页面")
            return False
        combo = SettingsComboBox()
        combo.apply_scale(self._scale)
        for value, label in choices:
            combo.addItem(label, value)
        if current is not None:
            index = combo.findData(current.get("page"))
            if index >= 0:
                combo.setCurrentIndex(index)

        def commit():
            route = combo.currentData()
            if current is None:
                self._append_desktop_sidebar_item({
                    "id": uuid.uuid4().hex[:12],
                    "type": "dashboard_page",
                    "page": route,
                })
            else:
                current["page"] = route
                self._refresh_desktop_sidebar_list()
                self._mark_dirty("desktop_sidebar_items")
            self.dashboard.close_popup_page()

        entries = [
            {
                "type": "item",
                "label": "页面",
                "note": "选择要打开的页面",
                "control": combo,
            },
            {
                "type": "actions",
                "footer": True,
                "buttons": [
                    {"label": "取消", "callback": self.dashboard.close_popup_page},
                    {"label": "确定", "callback": commit, "color": ACCENT},
                ],
            },
        ]
        self.dashboard.show_top_level_popup("选择页面", entries=entries)
        return True

    def _add_desktop_sidebar_item(self, *_args):
        if "hwm_desktop" not in self.dashboard._active_component_ids:
            return
        existing_types = {
            item.get("type") for item in self._desktop_sidebar_items or []
        }
        choices = [
            (key, label) for key, label in DESKTOP_SIDEBAR_TYPES
            if key != "exit" or "exit" not in existing_types
        ]
        combo = SettingsComboBox()
        combo.apply_scale(self._scale)
        for value, label in choices:
            combo.addItem(label, value)
        page_combo = SettingsComboBox()
        page_combo.apply_scale(self._scale)
        for value, label in self._desktop_page_choices():
            page_combo.addItem(label, value)
        page_spec = {
            "type": "item",
            "label": "页面",
            "note": "选择要打开的页面",
            "control": page_combo,
        }
        file_spec = {
            "type": "item",
            "label": "文件",
            "note": "选择要选中的任意文件",
            "control": SettingsBrowseEdit(title="选择文件"),
        }
        directory_spec = {
            "type": "item",
            "label": "目录",
            "note": "选择要打开的任意目录",
            "control": SettingsBrowseEdit(title="选择目录", directory=True),
        }

        def update_rows(*_args):
            kind = combo.currentData()
            for spec, visible in (
                (page_spec, kind == "dashboard_page"),
                (file_spec, kind == "file"),
                (directory_spec, kind == "directory"),
            ):
                row = spec.get("row")
                if row is not None:
                    row.setVisible(visible)

        def commit():
            kind = combo.currentData()
            if kind == "dashboard_page":
                route = page_combo.currentData()
                if not route:
                    return
                self._append_desktop_sidebar_item({
                    "id": uuid.uuid4().hex[:12],
                    "type": "dashboard_page",
                    "page": route,
                })
                self.dashboard.close_popup_page()
            elif kind == "file":
                path = file_spec["control"].text().strip()
                if not path:
                    self.dashboard.show_message_popup(
                        "未选择文件", "请先选择要打开的文件"
                    )
                    return
                self._append_desktop_sidebar_item({
                    "id": uuid.uuid4().hex[:12],
                    "type": kind,
                    "path": path,
                })
                self.dashboard.close_popup_page()
            elif kind == "directory":
                path = directory_spec["control"].text().strip()
                if not path:
                    self.dashboard.show_message_popup(
                        "未选择目录", "请先选择要打开的目录"
                    )
                    return
                self._append_desktop_sidebar_item({
                    "id": uuid.uuid4().hex[:12],
                    "type": kind,
                    "path": path,
                })
                self.dashboard.close_popup_page()
            else:
                self._append_desktop_sidebar_item({
                    "id": uuid.uuid4().hex[:12],
                    "type": kind,
                })
                self.dashboard.close_popup_page()

        combo.currentIndexChanged.connect(update_rows)
        entries = [
            {"type": "text", "text": "向桌面侧边栏添加操作或项目"},
            {"type": "item", "label": "类型", "control": combo},
            page_spec,
            file_spec,
            directory_spec,
            {
                "type": "actions",
                "footer": True,
                "buttons": [
                    {"label": "取消", "callback": self.dashboard.close_popup_page},
                    {"label": "确定", "callback": commit, "color": ACCENT},
                ],
            },
        ]
        self.dashboard.show_top_level_popup("添加操作或项目", entries=entries)
        update_rows()

    def _edit_desktop_sidebar_item(self, record, _index=None):
        item = self._desktop_sidebar_item(record.get("id"))
        if item is None:
            return
        kind = item.get("type")
        if kind == "dashboard_page":
            self._choose_desktop_sidebar_page(item)
        elif kind in ("file", "directory"):
            self._edit_desktop_sidebar_path_item(item)

    def _delete_desktop_sidebar_item(self, record, _index=None, button=None):
        item = self._desktop_sidebar_item(record.get("id"))
        if item is None or item.get("type") == "exit":
            return

        def confirm():
            self._desktop_sidebar_items = [
                entry for entry in self._desktop_sidebar_items or []
                if entry.get("id") != item.get("id")
            ]
            self._refresh_desktop_sidebar_list()
            self._mark_dirty("desktop_sidebar_items")

        if button is None:
            confirm()
            return
        self.dashboard.show_confirmation_menu(
            button,
            "\u00a0\u00a0确定删除",
            confirm,
            icon="\uE73E",
        )

    def _load_values(self):
        self._loading = True
        self._display_range = tuple(int(self._config.get(key, DEFAULT_CONFIG[key])) for key in self.RANGE_KEYS)
        for key, control in self._controls.items():
            self._set_control_value(control, self._config.get(key))
        self._loading = False
        self._dirty = False
        self.cancel_button.setEnabled(False)
        self.save_button.setEnabled(False)
        self.status.setText("更改会在保存后生效")

    def _mark_dirty(self, _key):
        if self._loading:
            return
        self._dirty = True
        self.cancel_button.setEnabled(True)
        self.save_button.setEnabled(True)
        self.status.setText("有尚未保存的更改")

    def _show_cancel_menu(self):
        if not self._dirty:
            return
        self.cancel_menu.popup_above(self.cancel_button, gap=max(2, round(4 * self._scale)))

    def _cancel_changes(self):
        if not self._dirty:
            return
        self.cancel_menu.close()
        if self._subjects is not None:
            self._subjects = self._saved_subjects.copy()
            self._subject_list.set_data(self._subjects)
            self._refresh_category_stack_height()
        if (self._desktop_sidebar_items is not None
                and self._saved_desktop_sidebar_items is not None):
            self._desktop_sidebar_items = [
                dict(item) for item in self._saved_desktop_sidebar_items
            ]
            self._refresh_desktop_sidebar_list()
            self._reset_window_rules()
            self._window_list.set_data(self._window_records())
            self._info_items = desktop_info_items(self._config.get("desktop_info_items"))
            self._info_order = desktop_info_order(self._config.get("desktop_info_order"))
            self._info_list.set_data(self._info_records())
        self._animation_params.clear()
        self._title_theme_params.clear()
        self._tray_menu_prefs = None
        self._load_values()
        self.status.setText("更改已取消")

    def _edit_animation_parameters(self, _link=None):
        animation = self._controls["display_animation"].currentData()
        specification = DISPLAY_ANIMATION_REGISTRY.get(animation)
        if specification is None:
            self.dashboard.show_message_popup(
                "动画参数", "所选动画没有可编辑的参数"
            )
            return

        fields = specification["parameters"]
        if not fields:
            self.dashboard.show_message_popup(
                "动画参数", "该动画没有可调整的参数"
            )
            return

        try:
            params = dict(
                self._animation_params.get(animation)
                or load_display_animation_params(APPLICATION_DIR, animation)
            )
        except (OSError, TypeError, ValueError) as error:
            self.dashboard.show_message_popup("加载动画参数失败", str(error))
            return

        sliders = {}
        rewind = None
        children = []
        if "fast_rewind" in fields:
            rewind = SettingsSwitch(parent=self)
            rewind.apply_scale(self._scale)
            rewind.setChecked(params.get("fast_rewind") is True)
            children.append({
                "type": "item",
                "label": "使用快速回滚而不是淡出渐入",
                "note": "滚动到末尾并停留后，快速向上回到顶部",
                "control": rewind,
            })
        for key in fields:
            if key == "fast_rewind":
                continue
            ui = ANIMATION_PARAMETER_UI.get(key)
            if ui is None:
                raise KeyError("动画参数缺少界面配置: {}".format(key))
            label, minimum, maximum, suffix, note = ui
            try:
                current = int(params.get(key, minimum))
            except (TypeError, ValueError):
                current = minimum
            control = NumberSlider(minimum, maximum, suffix, self)
            control.apply_scale(self._scale)
            control.setValue(current)
            sliders[key] = control
            children.append({
                "type": "item",
                "label": label,
                "note": note,
                "control": control,
            })

        if rewind is not None:
            for key in ("fade_interval", "fade_step"):
                sliders[key].setDisabled(rewind.isChecked())
                rewind.toggled.connect(sliders[key].setDisabled)

        def commit():
            self._animation_params[animation] = {
                key: control.value() for key, control in sliders.items()
            }
            if rewind is not None:
                self._animation_params[animation]["fast_rewind"] = rewind.isChecked()
            self._mark_dirty("display_animation")
            self.dashboard.close_popup_page()

        content_entries = _load_dashboard_entries("popup/settings/animation_parameters.json", {
            "label": specification['label'],
            "children": children,
            "close_popup_page": self.dashboard.close_popup_page,
            "commit": commit,
            "accent": ACCENT,
        })
        self.dashboard.show_top_level_popup(
            "动画参数",
            entries=content_entries,
        )

    def _update_title_theme_parameters_link(self, *_args):
        if self._title_theme_params_link is None:
            return
        theme = self._controls["title_theme"].currentData()
        specification = TITLE_THEME_REGISTRY.get(theme, {})
        enabled = bool(specification.get("parameters"))
        self._title_theme_params_link.setEnabled(enabled)

    def _edit_title_theme_parameters(self, _link=None):
        theme = self._controls["title_theme"].currentData()
        specification = TITLE_THEME_REGISTRY.get(theme)
        if specification is None or not specification["parameters"]:
            return

        try:
            params = self._title_theme_params.get(theme)
            if params is None:
                params = load_title_theme_params(APPLICATION_DIR, theme)
            params = dict(params)
        except (OSError, TypeError, ValueError) as error:
            self.dashboard.show_message_popup("加载标题主题参数失败", str(error))
            return

        controls = {}
        children = []
        for key, label, kind in specification["parameters"]:
            value = params.get(key, specification["defaults"][key])
            if kind == "color":
                control = SettingsColorButton(str(value), self)
                control.apply_scale(self._scale)
            else:
                ui = TITLE_THEME_PARAMETER_UI.get(key)
                if ui is None:
                    raise KeyError("标题主题参数缺少界面配置: {}".format(key))
                minimum, maximum, suffix, note = ui[1:]
                try:
                    current = int(value)
                except (TypeError, ValueError):
                    current = minimum
                control = NumberSlider(minimum, maximum, suffix, self)
                control.apply_scale(self._scale)
                control.setValue(current)
            controls[key] = control
            children.append({
                "type": "item",
                "label": label,
                "control": control,
            })

        def commit():
            self._title_theme_params[theme] = {
                key: (
                    control.color()
                    if isinstance(control, SettingsColorButton)
                    else control.value()
                )
                for key, control in controls.items()
            }
            self._mark_dirty("title_theme")
            self.dashboard.close_popup_page()

        content_entries = _load_dashboard_entries("popup/settings/title_theme_parameters.json", {
            "label": specification['label'],
            "children": children,
            "close_popup_page": self.dashboard.close_popup_page,
            "commit": commit,
            "accent": ACCENT,
        })
        self.dashboard.show_top_level_popup(
            "标题主题参数",
            entries=content_entries,
        )

    def _edit_desktop_exit(self, record, _index=None):
        item = self._desktop_sidebar_item(record["id"])
        if item is None:
            return
        order, enabled = desktop_exit_preferences(item)
        visible = set(enabled)
        confirmation_keys = ("shutdown", "reboot", "hibernate")
        confirmations = {
            key: desktop_exit_needs_confirmation(item, self._config, key)
            for key in confirmation_keys
        }

        def commit():
            item.update(order=list(order), actions=[key for key in order if key in visible])
            previous = item.get("confirmations")
            item["confirmations"] = {**(previous if isinstance(previous, dict) else {}), **confirmations}
            self._refresh_desktop_sidebar_list()
            self._mark_dirty("desktop_sidebar_items")
            self.dashboard.close_popup_page()

        self._edit_menu_choices(
            "更改退出选项",
            "至少启用一项，可拖动排序\n可在关机、重启计算机和休眠选项中设置是否需要确认",
            DESKTOP_EXIT_ACTIONS, order, visible, commit, require_one=True,
            confirmations=confirmations,
        )

    def _edit_tray_menu(self, _link=None):
        from dashboard.components.packages import available_tray_items
        try:
            component_items = available_tray_items(
                self.dashboard._component_directory, self.dashboard._component_state_path,
                self.dashboard._component_grants_path,
            )
        except (OSError, ValueError) as error:
            self.dashboard.show_message_popup("无法读取托盘选项", str(error))
            return
        if self._tray_menu_prefs is not None:
            saved_order, saved_visible = self._tray_menu_prefs
            order, visible = normalize_tray_menu_preferences({
                "tray_menu_action_order": saved_order,
                "tray_menu_visible_actions": saved_visible,
            }, component_items)
            order, visible = list(order), set(visible)
        else:
            order, visible = normalize_tray_menu_preferences(self._config, component_items)
            order = list(order)
            visible = set(visible)
        action_labels = dict(TRAY_MENU_ACTIONS)
        action_labels.update({key: f"{package.name}：{item['name']}" for key, package, item in component_items})

        def commit():
            old_order = self._config.get("tray_menu_action_order", [])
            old_visible = self._config.get("tray_menu_visible_actions", [])
            if not isinstance(old_order, list):
                old_order = []
            if not isinstance(old_visible, list):
                old_visible = []
            hidden_keys = [key for key in old_order if isinstance(key, str) and key.startswith("component:") and key not in order]
            self._tray_menu_prefs = (
                list(order) + hidden_keys, [key for key in order if key in visible] + [key for key in hidden_keys if key in old_visible]
            )
            self._mark_dirty("tray_menu")
            self.dashboard.close_popup_page()

        self._edit_menu_choices(
            "选择哪些选项显示在托盘菜单上",
            "可启用或禁用选项，并拖动排序",
            action_labels, order, visible, commit,
        )

    def _edit_menu_choices(self, title, description, action_labels, order, visible, commit,
                           require_one=False, confirmations=None):
        def menu_records():
            records = []
            for key in order:
                record = {"key": key, "label": action_labels[key], "enabled": key in visible}
                if confirmations is not None and key in confirmations:
                    record["confirmation"] = "需要确认" if confirmations[key] else "无需确认"
                records.append(record)
            return records

        def toggle_visibility(record, _index):
            key = record["key"]
            if key in visible:
                if require_one and len(visible) == 1:
                    self.dashboard.show_message_popup("至少启用一项", "请先启用其他退出选项")
                    return
                visible.remove(key)
            else:
                visible.add(key)
            entries[0]["widget"].set_data(menu_records())

        def reorder(records, _indices):
            order[:] = [record["key"] for record in records]

        def toggle_confirmation(record, _index):
            key = record["key"]
            confirmations[key] = not confirmations[key]
            entries[0]["widget"].set_data(menu_records())

        def record_actions(record):
            actions = [{
                "label": "禁用" if record["enabled"] else "启用",
                "callback": toggle_visibility,
            }]
            if confirmations is not None and record["key"] in confirmations:
                actions.append({
                    "label": "关闭确认" if confirmations[record["key"]] else "开启确认",
                    "callback": toggle_confirmation,
                })
            return actions

        def build_entries():
            entries = [{
                "type": "list",
                "schema": {
                    "key": "key",
                    "item": {"title": "label", "subtitle": "confirmation"},
                    "icon": {"field": "enabled", "enabled": "\uE73E", "disabled": "\uE711"},
                    "reorder_callback": reorder,
                    "expandable": {"actions": record_actions},
                },
                "data": menu_records(),
            }]
            actions = _load_dashboard_entries("popup/settings/tray_menu.json", {
                "close": self.dashboard.close_popup_page,
                "commit": commit,
                "accent": ACCENT,
            })
            return [*entries, *actions]

        entries = build_entries()
        self.dashboard.show_top_level_popup(
            title,
            entries=entries,
            description=description,
        )

    def _save_editing_config(self, updated):
        if self._subjects is None or self._subjects == self._saved_subjects:
            save_config(CONFIG_FILE, updated)
            return
        updated["assignment_subjects"] = {
            row["key"]: {"name": row["name"], "icon": row["icon"]}
            for row in self._subjects
        }
        updated["assignment_subjects_empty"] = not self._subjects
        retained = {row["original_key"]: row["key"] for row in self._subjects
                    if row["original_key"] is not None}
        removed = {row["key"]: row["name"] for row in self._saved_subjects
                   if row["key"] not in retained}
        renamed = {key: target for key, target in retained.items() if key != target}
        if not removed and not renamed and len(self._subjects) == len(self._saved_subjects):
            save_config(CONFIG_FILE, updated)
            self._saved_subjects = self._subjects.copy()
            return
        buttons = updated.get("assignment_dictionary_buttons")
        if isinstance(buttons, list):
            for button in buttons:
                if isinstance(button, dict) and isinstance(button.get("subject"), str):
                    button["subject"] = renamed.get(button["subject"], button["subject"])
        path = data_directory(APPLICATION_DIR) / "assignment.json"
        original = load_assignment_data(path) if path.exists() else []
        migrated = {}
        for group in original:
            for key, assignments in group.items():
                if key in removed:
                    if assignments != []:
                        raise ValueError(f"科目“{removed[key]}”仍有作业，无法删除")
                    continue
                target = renamed.get(key, key)
                if target in migrated:
                    raise ValueError(f"内部名 {target} 已有作业，请选择其他内部名")
                migrated[target] = assignments
        for key in updated["assignment_subjects"]:
            migrated.setdefault(key, [])
        save_assignment_data(path, migrated)
        try:
            save_config(CONFIG_FILE, updated)
        except (OSError, TypeError, ValueError):
            save_assignment_data(path, original)
            raise
        for row in self._subjects:
            row["original_key"] = row["key"]
        self._saved_subjects = self._subjects.copy()

    def _save(self):
        updated = load_config(CONFIG_FILE)
        updated.update(zip(self.RANGE_KEYS, self._display_range))
        for key, control in self._controls.items():
            updated[key] = self._control_value(control)

        if self._tray_menu_prefs is not None:
            order, visible = self._tray_menu_prefs
            updated["tray_menu_action_order"] = list(order)
            updated["tray_menu_visible_actions"] = list(visible)
        if self._desktop_sidebar_items is not None:
            updated["desktop_window_rules"] = [dict(rule) for rule in self._window_rules]
            updated["desktop_info_items"] = desktop_info_items(self._info_items)
            updated["desktop_info_order"] = desktop_info_order(self._info_order)
            updated["desktop_sidebar_items"] = normalize_desktop_sidebar_items(
                self._desktop_sidebar_items
            )

        if updated["display_range_left_percent"] >= updated["display_range_right_percent"]:
            self._show_validation_error("显示区域的左侧必须小于右侧")
            return
        if updated["display_range_top_percent"] >= updated["display_range_bottom_percent"]:
            self._show_validation_error("显示区域的顶部必须小于底部")
            return
        for key in ("assignment_font_color", "secondary_assignment_font_color"):
            if not QColor(str(updated[key])).isValid():
                self._show_validation_error("{}不是有效的颜色值".format(
                    "作业字体颜色" if key == "assignment_font_color" else "次要作业颜色"
                ))
                return

        try:
            if self._animation_params or self._title_theme_params:
                create_custom_backup(APPLICATION_DIR)
                for name, params in self._animation_params.items():
                    save_display_animation_params(APPLICATION_DIR, name, params)
                for name, params in self._title_theme_params.items():
                    save_title_theme_params(APPLICATION_DIR, name, params)
            if CONFIG_FILE.is_file():
                ensure_backup_layout(APPLICATION_DIR)
                backup = next_backup_path(
                    backup_directory(APPLICATION_DIR, "config"),
                    ".json.bak",
                    automatic=True,
                )
                shutil.copy2(CONFIG_FILE, backup)
            # Dictionary equality ignores subject order, which both editor views use.
            subjects_changed = self._subjects is not None and self._subjects != self._saved_subjects
            self._save_editing_config(updated)
            notify_config_saved()
            if subjects_changed or any(
                updated[key] != self._config.get(key)
                for key in ("assignment_subjects", "assignment_subjects_empty", "assignment_overview")
            ):
                self.dashboard.invalidate_assignment_page()
            update_display_startup(updated["auto_start_display"])
        except (OSError, TypeError, ValueError) as error:
            self.dashboard.show_message_popup("保存失败", str(error))
            self.status.setText("保存失败")
            return

        restart_required = any(
            self._config.get(key) != updated.get(key)
            for key in RESTART_REQUIRED_CONFIG_KEYS
        )
        self._config = updated
        if self._desktop_sidebar_items is not None:
            normalized = normalize_desktop_sidebar_items(
                self._desktop_sidebar_items
            )
            self._desktop_sidebar_items = [dict(item) for item in normalized]
            self._saved_desktop_sidebar_items = [
                dict(item) for item in normalized
            ]
        self._animation_params.clear()
        self._title_theme_params.clear()
        self._tray_menu_prefs = None
        self._dirty = False
        self.cancel_button.setEnabled(False)
        self.save_button.setEnabled(False)
        self.status.setText("设置已保存")
        try:
            update_stats(APPLICATION_DIR, settings_saved=1)
        except OSError:
            pass
        if self._show_archive_notice_once(restart_required):
            return
        if restart_required:
            show_restart_notification()
        else:
            show_windows_notification("已保存 Homework Manager 配置", "保存完成")

    def _show_archive_notice_once(self, restart_required=False):
        storage_file = CONFIG_FILE.parent / "storage.json"
        try:
            storage = load_storage(storage_file)
            if storage.get("settings_archive_notice_shown"):
                return False
        except (OSError, TypeError, ValueError):
            return False

        show_archive_notice(restart_required)
        return True

    def _show_validation_error(self, message):
        self.dashboard.show_message_popup("设置无效", message)
