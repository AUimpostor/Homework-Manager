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

"""Page mixin for declarative third-party dashboard components."""

import copy

from dashboard.constants import ACCENT


class DashboardPackagePageMixin:
    def __init__(self, dashboard):
        self._component_data_controls = {}
        self._component_data_dirty = False
        self._refreshing_component_data = False
        self._component_data_error = ""
        try:
            self._component_data = self.package_data_store.read()
        except (OSError, ValueError) as error:
            self._component_data = {}
            self._component_data_error = str(error)
        super().__init__(dashboard)

    def _build_package_content(self):
        page, _ = self._new_category()
        if self._component_data_error:
            entries = [{
                "type": "text",
                "text": f"组件私有数据无法读取：{self._component_data_error}",
            }]
        else:
            entries = copy.deepcopy(self.package_entries)
        self._bind_package_actions(entries)
        return self._render_schema(page, entries)

    def _bind_package_actions(self, entries, save=None, popup=False):
        for entry in entries:
            if entry["type"] == "actions":
                for button in entry["buttons"]:
                    if button.pop("style", "secondary") == "primary":
                        button["color"] = ACCENT
                    if "open_page" in button:
                        target = self.package_route(button.pop("open_page"))
                        button["callback"] = (
                            lambda target=target, popup=popup: self._open_package_page(target, popup)
                        )
                    elif "open_popup" in button:
                        target = button.pop("open_popup")
                        button["callback"] = lambda target=target: self._open_package_popup(target)
                    elif button.get("action") == "save_data":
                        button.pop("action")
                        button["callback"] = save or self._save_component_data
                    elif button.get("action") == "close_popup":
                        button.pop("action")
                        button["callback"] = self.dashboard.close_popup_page
                    elif "run" in button:
                        action = button.pop("run")
                        button["callback"] = (
                            lambda action=action: self.dashboard.run_component_action(
                                self.COMPONENT_PACKAGE, action, self.package_data_store
                            )
                        )

    def _open_package_page(self, target, popup=False):
        if popup and self.dashboard._popup_layer is not None:
            self.dashboard._popup_layer.close_popup()
        self.dashboard.open_page(target)

    def _open_package_popup(self, target):
        popup = next((item for item in self.COMPONENT_PACKAGE.popups if item["id"] == target), None)
        if popup is None:
            self.dashboard.show_message_popup("无法打开组件浮窗", "浮窗不存在")
            return
        try:
            data = self.package_data_store.read()
        except (OSError, ValueError) as error:
            self.dashboard.show_message_popup("组件数据无法读取", str(error))
            return
        entries = copy.deepcopy(popup["entries"])
        controls = {}

        def prepare(items):
            for entry in items:
                if entry["type"] == "item":
                    control, _ = self._create_standard_control(entry)
                    if entry["control_type"] == "text":
                        control.setMaxLength(entry.get("max_length", 4000))
                    self._set_control_value(control, data[entry["data_key"]])
                    control.apply_scale(self.dashboard._scale)
                    controls[entry["data_key"]] = control
                    entry["control"] = control
                elif entry["type"] == "title":
                    prepare(entry.get("children", []))

        def save():
            try:
                self.package_data_store.write({key: self._control_value(control)
                                               for key, control in controls.items()})
            except (OSError, ValueError) as error:
                self.dashboard.show_message_popup("组件数据未保存", str(error))
                return
            self.refresh_component_data()
            self.dashboard.show_message_popup("组件数据已保存", popup["title"])

        prepare(entries)
        self._bind_package_actions(entries, save=save, popup=True)
        self.dashboard.show_top_level_popup(popup["title"], entries=entries,
                                            description=popup["description"])

    def _create_page_control(self, spec):
        if "data_key" not in spec:
            return super()._create_page_control(spec)
        key = spec["data_key"]
        kind = spec["control_type"]
        control, signal = self._create_standard_control(spec)
        if kind == "text":
            control.setMaxLength(spec.get("max_length", 4000))
        self._set_control_value(control, self._component_data[key])
        signal.connect(self._mark_component_data_dirty)
        self._component_data_controls[key] = control
        return control

    def _mark_component_data_dirty(self, *_args):
        if not self._refreshing_component_data:
            self._component_data_dirty = True

    def refresh_component_data(self):
        if self._component_data_dirty or self._component_data_error:
            return
        try:
            self._component_data = self.package_data_store.read()
        except (OSError, ValueError) as error:
            self.dashboard.show_message_popup("组件数据无法读取", str(error))
            return
        self._refreshing_component_data = True
        try:
            for key, control in self._component_data_controls.items():
                self._set_control_value(control, self._component_data[key])
        finally:
            self._refreshing_component_data = False

    def _save_component_data(self):
        updates = {
            key: self._control_value(control)
            for key, control in self._component_data_controls.items()
        }
        try:
            self._component_data = self.package_data_store.write(updates)
        except (OSError, ValueError) as error:
            self.dashboard.show_message_popup("组件数据未保存", str(error))
            return
        self._component_data_dirty = False
        self.dashboard.show_message_popup(
            "组件数据已保存", self.CATEGORY_DEFINITIONS[0]["display_name"]
        )

    def global_search_entries(self):
        return [{
            "title": self.CATEGORY_DEFINITIONS[0]["display_name"],
            "description": self.CATEGORY_DEFINITIONS[0]["content"],
            "glyph": self.CATEGORY_DEFINITIONS[0]["glyph"],
            "target": ("component_page", 0, None),
        }]

    def apply_scale(self, scale):
        super().apply_scale(scale)
        for control in self._component_data_controls.values():
            control.apply_scale(scale)
