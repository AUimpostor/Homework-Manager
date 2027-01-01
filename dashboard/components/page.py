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
import json
import uuid
from shiboken6 import isValid

from dashboard.constants import ACCENT
from dashboard.widgets.lists import DashboardSchemaList


class DashboardPackagePageMixin:
    def __init__(self, dashboard):
        self._component_data_controls = {}
        self._component_lists = []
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
        try:
            self._bind_package_actions(entries)
        except ValueError as error:
            self._component_lists.clear()
            entries = [{"type": "text", "text": f"组件数据无法读取：{error}"}]
        return self._render_schema(page, entries)

    def _bind_package_actions(self, entries, save=None, popup=False, controls=None):
        for entry in entries:
            if entry["type"] == "title":
                self._bind_package_actions(entry.get("children", []), save=save, popup=popup, controls=controls)
            elif entry["type"] == "list":
                self._bind_package_list(entry, save=save, popup=popup)
            elif entry["type"] in ("actions", "separator"):
                for button in entry.get("buttons", []):
                    style = button.pop("style", "secondary")
                    if entry["type"] == "separator":
                        button["type"] = style
                    elif style == "primary":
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
                    elif button.get("action") == "add_record":
                        key = button.pop("data_key")
                        record = button.pop("record")
                        button.pop("action")
                        button["callback"] = lambda key=key, record=record, controls=controls, popup=popup: self._add_package_record(
                            key, record, controls, popup
                        )
                    elif "run" in button:
                        action = button.pop("run")
                        button["callback"] = (
                            lambda action=action: self.dashboard.run_component_action(
                                self.COMPONENT_PACKAGE, action, self.package_data_store
                            )
                        )

    def _bind_package_list(self, entry, save=None, popup=False):
        schema = entry["schema"]
        key = entry.get("data_key")
        if key is not None:
            records = self._package_list_records(entry, self._component_data)
            entry["data"] = copy.deepcopy(records)
            self._component_lists.append(entry)
        schema["draggable"] = bool(schema.pop("reorder", False))
        select_action = schema.pop("on_select", None)
        reorder_action = schema.pop("on_reorder", None)
        if select_action is not None:
            def selected(record):
                widget = entry.get("widget")
                if record is not None and widget is not None:
                    self._invoke_card_action(select_action, record, widget.selected_index(), None, save, popup)
            entry["on_selection_changed"] = selected
        if schema["draggable"]:
            def reordered(records, order):
                if self._update_package_list(key, records, entry, reordered=True) and reorder_action is not None:
                    self._invoke_card_action(reorder_action, {}, -1, order, save, popup)
            schema["reorder_callback"] = reordered
        expandable = schema.get("expandable", {})
        definitions = expandable.get("actions", [])
        if definitions:
            def actions_for(record):
                actions = []
                for definition in definitions:
                    if not self._card_value(definition.get("visible", True), record):
                        continue
                    action = copy.deepcopy(definition)
                    action.pop("visible", None)
                    for name in ("label", "enabled", "tool_tip"):
                        if name in action:
                            action[name] = self._card_value(action[name], record)
                    kind = action.get("action")
                    if kind in ("toggle_field", "delete_record"):
                        field = action.get("field")
                        action["callback"] = lambda rec, index, kind=kind, field=field: self._change_package_record(
                            key, index, kind, field, entry
                        )
                    else:
                        action["callback"] = lambda rec, index, definition=definition: self._invoke_card_action(
                            definition, rec, index, None, save, popup
                        )
                    actions.append(action)
                return actions
            expandable["actions"] = actions_for
        if "add_action" in schema:
            action = schema.pop("add_action")
            self._bind_package_actions([{"type": "actions", "buttons": [action]}], save=save, popup=popup)
            schema["add_callback"] = action.get("callback")

    @staticmethod
    def _card_value(value, record):
        if not isinstance(value, dict):
            return value
        current = record.get(value["field"])
        matches = current == value["equals"] if "equals" in value else bool(current)
        return value["then"] if matches else value["else"]

    def _invoke_card_action(self, definition, record, index, order, save, popup):
        action = copy.deepcopy(definition)
        for name in ("enabled", "visible", "tool_tip", "menu_only"):
            action.pop(name, None)
        action["label"] = self._card_value(action.get("label", "操作"), record)
        run = action.get("run")
        if isinstance(run, dict):
            args = run.get("args", [])
            for position, arg in enumerate(args):
                if isinstance(arg, dict) and "record" in arg:
                    field = arg["record"]
                    if field not in record:
                        self.dashboard.show_message_popup("组件动作失败", f"卡片字段不存在：{field}")
                        return
                    args[position] = str(record[field])
                elif isinstance(arg, dict) and "event" in arg:
                    args[position] = str(index) if arg["event"] == "index" else json.dumps(order or [])
        self._bind_package_actions([{"type": "actions", "buttons": [action]}], save=save, popup=popup)
        callback = action.get("callback")
        if callable(callback):
            callback()

    def _package_list_records(self, entry, data):
        records = data.get(entry["data_key"])
        fields = set(entry["schema"]["item"].values())
        if not isinstance(records, list) or len(records) > 64 or any(
            not isinstance(record, dict) or not fields.issubset(record)
            or any(not isinstance(value, (str, int, float, bool)) for value in record.values())
            for record in records
        ):
            raise ValueError("组件卡片列表数据无效")
        return records

    def _add_package_record(self, key, sources, controls=None, popup=False):
        try:
            data = self.package_data_store.read()
            records = copy.deepcopy(data[key])
            if not isinstance(records, list) or len(records) >= 64:
                raise ValueError("卡片列表已满或数据无效")
            active_controls = controls if controls is not None else self._component_data_controls
            record = {}
            for field, source in sources.items():
                if "data" in source:
                    source_key = source["data"]
                    value = (self._control_value(active_controls[source_key])
                             if source_key in active_controls else data[source_key])
                elif "uuid" in source:
                    value = uuid.uuid4().hex
                else:
                    value = source["value"]
                if not isinstance(value, (str, int, float, bool)) or len(str(value)) > 2000:
                    raise ValueError("卡片字段值无效或过长")
                record[field] = value
            DashboardSchemaList.add_item(records, record)
            candidate = dict(data, **{key: records})
            for entry in self._component_lists:
                if entry.get("data_key") == key:
                    self._package_list_records(entry, candidate)
            self._component_data = self.package_data_store.write({key: records})
        except (OSError, ValueError, KeyError) as error:
            self.dashboard.show_message_popup("添加卡片失败", str(error))
            return
        for entry in self._component_lists:
            widget = entry.get("widget")
            if entry.get("data_key") == key and widget is not None and isValid(widget):
                widget.set_data(copy.deepcopy(records))
        if popup:
            self.dashboard.close_popup_page()

    def _update_package_list(self, key, records, entry, reordered=False):
        try:
            self._component_data = self.package_data_store.write({key: records})
        except (OSError, ValueError) as error:
            self.dashboard.show_message_popup("组件数据未保存", str(error))
            if entry.get("widget") and isValid(entry["widget"]):
                entry["widget"].set_data(self._component_data[key])
            return False
        for bound in self._component_lists:
            widget = bound.get("widget")
            if (bound.get("data_key") == key and widget is not None and isValid(widget)
                    and not (reordered and bound is entry)):
                widget.set_data(copy.deepcopy(records))
        return True

    def _change_package_record(self, key, index, kind, field, entry):
        records = copy.deepcopy(self._component_data[key])
        if not 0 <= index < len(records):
            return
        if kind == "delete_record":
            DashboardSchemaList.remove_item(records, index)
        elif type(records[index].get(field)) is bool:
            records[index][field] = not records[index][field]
        else:
            self.dashboard.show_message_popup("组件数据未保存", "卡片字段必须是布尔值")
            return
        self._update_package_list(key, records, entry)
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
        if not getattr(self, "_component_data_dirty", False):
            self._component_data = data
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
        first_list = len(self._component_lists)
        try:
            self._bind_package_actions(entries, save=save, popup=True, controls=controls)
        except ValueError as error:
            del self._component_lists[first_list:]
            self.dashboard.show_message_popup("组件数据无法读取", str(error))
            return
        self.dashboard.show_top_level_popup(
            popup["title"],
            entries=entries,
            description=popup["description"],
            fullscreen=popup.get("fullscreen", False),
            width=popup.get("width"),
            height=popup.get("height"),
        )
        # 弹窗列表仅在对应控件存活时参与数据校验和刷新
        for entry in self._component_lists[first_list:]:
            entry["widget"].destroyed.connect(
                lambda _obj=None, bound=entry: self._unbind_component_list(bound)
            )

    def _unbind_component_list(self, entry):
        self._component_lists[:] = [item for item in self._component_lists if item is not entry]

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
        if self._component_data_error:
            return
        try:
            updated = self.package_data_store.read()
            list_data = [(entry, self._package_list_records(entry, updated))
                         for entry in self._component_lists]
        except (OSError, ValueError) as error:
            self.dashboard.show_message_popup("组件数据无法读取", str(error))
            return
        self._refreshing_component_data = True
        try:
            self._component_data = updated
            if not self._component_data_dirty:
                for key, control in self._component_data_controls.items():
                    if self._control_value(control) != updated[key]:
                        self._set_control_value(control, updated[key])
            for entry, records in list_data:
                widget = entry.get("widget")
                if widget is not None and isValid(widget):
                    widget.set_data(copy.deepcopy(records))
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
            "description": self.CATEGORY_DEFINITIONS[0].get("content", ""),
            "glyph": self.CATEGORY_DEFINITIONS[0]["glyph"],
            "target": ("component_page", 0, None),
        }]

    def apply_scale(self, scale):
        super().apply_scale(scale)
        for control in self._component_data_controls.values():
            control.apply_scale(scale)
