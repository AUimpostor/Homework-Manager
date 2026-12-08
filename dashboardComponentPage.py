"""Page mixin for declarative third-party dashboard components."""

import copy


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
        self._settings_footer.hide()

    def _build_package_content(self):
        page, _ = self._new_category()
        if self._component_data_error:
            entries = [{
                "type": "text",
                "text": f"组件私有数据无法读取：{self._component_data_error}",
            }]
        else:
            entries = copy.deepcopy(self.package_entries)
        for entry in entries:
            if entry["type"] == "actions":
                for button in entry["buttons"]:
                    if "open_page" in button:
                        target = self.package_route(button.pop("open_page"))
                        button["callback"] = (
                            lambda target=target: self.dashboard.open_page(target)
                        )
                    elif button.pop("action", None) == "save_data":
                        button["callback"] = self._save_component_data
                    elif "run" in button:
                        action = button.pop("run")
                        button["callback"] = (
                            lambda action=action: self.dashboard.run_component_action(
                                self.COMPONENT_PACKAGE, action, self.package_data_store
                            )
                        )
        return self._render_schema(page, entries)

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
