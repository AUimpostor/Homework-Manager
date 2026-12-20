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

import html
import shutil

from PySide6.QtCore import QPoint, QSize
from PySide6.QtGui import QColor, QFont

from config import (
    DEFAULT_CONFIG,
    DISPLAY_ANIMATION_REGISTRY,
    TITLE_THEME_REGISTRY,
    TRAY_MENU_ACTIONS,
    backup_directory,
    create_custom_backup,
    ensure_backup_layout,
    load_config,
    load_storage,
    load_display_animation_params,
    load_title_theme_params,
    next_backup_path,
    normalize_tray_menu_preferences,
    save_config,
    save_display_animation_params,
    save_title_theme_params,
    update_stats,
)
from dashboard.builtin_pages import _load_dashboard_entries
from dashboard.constants import ACCENT
from dashboard.page_base import DashboardPage
from dashboard.page_layout import (
    build_standard_dashboard_footer,
    populate_dashboard_action_menu,
)
from dashboard.popup import AnimatedActionMenu
from dashboard.resources import APPLICATION_DIR, CONFIG_FILE
from dashboard.widgets.display_range import DisplayRangePicker
from dashboard.widgets.inputs import (
    DashboardColorButton,
    NumberSlider,
    SettingsColorButton,
)
from dashboard.widgets.lists import DashboardSchemaList
from dashboard.widgets.text import MarkdownLabel
from dashboard.widgets.painting import _font_glyph_icon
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
            "display_name": "仪表盘外观",
            "content": "调整仪表盘的外观",
            "glyph": "\uE790",
            "id": "dashboard_appearance",
            "builder": "_build_dashboard_appearance_category",
        },
    )

    OPEN_ACTIONS = (
        ("fluent_dashboard", "仪表盘"),
        ("assignment_edit", "编辑作业"),
    )
    TRAY_ACTIONS = TRAY_MENU_ACTIONS + (("menu", "托盘菜单"),)

    def _initialize_page_state(self):
        self._loading = True
        self._dirty = False
        self._config = load_config(CONFIG_FILE)
        self._animation_params = {}
        self._title_theme_params = {}
        self._title_theme_params_link = None
        self._title_theme_params_link_spec = None
        self._tray_menu_prefs = None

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
            _font_glyph_icon("\uE73E", "#25252a", cancel_icon_size)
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

        entries.append({"type": "actions", "buttons": [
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
        self._title_theme_params_link_spec = theme_params_link
        self._title_theme_params_link = theme_params_link["widget"]
        self._controls["title_theme"].currentIndexChanged.connect(
            self._update_title_theme_parameters_link
        )
        self._update_title_theme_parameters_link()
        return page

    def _build_preferences_category(self):
        page, _ = self._new_category()
        entries = _load_dashboard_entries("settings/preferences.json", {
            "open_actions": self.OPEN_ACTIONS,
            "tray_actions": self.TRAY_ACTIONS,
            "edit_tray_menu": self._edit_tray_menu,
        })
        self._render_schema(page, entries)
        return page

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
        self.cancel_menu.adjustSize()
        menu_size = self.cancel_menu.sizeHint()
        position = self.cancel_button.mapToGlobal(
            QPoint(
                self.cancel_button.width() - menu_size.width(),
                -menu_size.height() - max(2, round(4 * self._scale)),
            )
        )
        self.cancel_menu.popup(position)

    def _cancel_changes(self):
        if not self._dirty:
            return
        self.cancel_menu.close()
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
        children = []
        for key in fields:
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

        def commit():
            self._animation_params[animation] = {
                key: control.value() for key, control in sliders.items()
            }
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
        label = self._title_theme_params_link_spec["label"]
        color = ACCENT if enabled else "#99969d"
        self._title_theme_params_link.setEnabled(enabled)
        self._title_theme_params_link.setText(
            '<a href="page-action" style="color: {}; text-decoration: underline;">{}</a>'.format(
                color, html.escape(label)
            )
        )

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

        def toggle_visibility(record, index, button=None):
            key = record["key"]
            if key in visible:
                visible.remove(key)
            else:
                visible.add(key)
            record["enabled"] = key in visible
            popup = self.dashboard._popup_layer
            card_list = popup.findChild(DashboardSchemaList) if popup else None
            card = card_list._row_widgets[index][0] if card_list else None
            if card is None:
                return
            if button is None:
                button = card.findChild(DashboardColorButton, "dashboardActionButton")
            if button is not None:
                button.setText("禁用" if record["enabled"] else "启用")
            icon = card.findChild(MarkdownLabel, "dashboardSchemaListIcon")
            if icon is not None:
                icon.setText("\uE73E" if record["enabled"] else "\uE711")

        def reorder(records, _indices):
            order[:] = [record["key"] for record in records]

        def build_entries():
            entries = [{
                "type": "list",
                "schema": {
                    "key": "key",
                    "item": {"title": "label"},
                    "icon": {"field": "enabled", "enabled": "\uE73E", "disabled": "\uE711"},
                    "reorder_callback": reorder,
                    "expandable": {"actions": [{
                        "label": lambda record: "禁用" if record["enabled"] else "启用",
                        "callback": toggle_visibility,
                        "pass_button": True,
                    }]},
                },
                "data": [
                    {"key": key, "label": action_labels[key], "enabled": key in visible}
                    for key in order
                ],
            }]
            actions = _load_dashboard_entries("popup/settings/tray_menu.json", {
                "close": self.dashboard.close_popup_page,
                "commit": commit,
                "accent": ACCENT,
            })
            return [*entries, *actions]

        self.dashboard.show_top_level_popup(
            "选择哪些选项显示在托盘菜单上",
            entries=build_entries(),
            description="调整托盘菜单项的顺序和显示状态",
        )

    def _save(self):
        updated = dict(self._config)
        updated.update(zip(self.RANGE_KEYS, self._display_range))
        updated["builtin_components"] = load_config(CONFIG_FILE).get("builtin_components", {})
        for key, control in self._controls.items():
            updated[key] = self._control_value(control)

        if self._tray_menu_prefs is not None:
            order, visible = self._tray_menu_prefs
            updated["tray_menu_action_order"] = list(order)
            updated["tray_menu_visible_actions"] = list(visible)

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
            save_config(CONFIG_FILE, updated)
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
        notify_config_saved()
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
