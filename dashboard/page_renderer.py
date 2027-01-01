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

"""Render declarative settings and dashboard page content."""

import html

from PySide6.QtCore import QEvent, Property, QPropertyAnimation, QTimer, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget


from dashboard.widgets.text import MarkdownLabel
from dashboard.widgets.inputs import (
    SettingsBrowseEdit, SettingsComboBox, SettingsLineEdit, SensitiveLineEdit, SettingsSwitch,
)
from dashboard.widgets.painting import _interpolate_color


class SettingsLink(QLabel):
    def __init__(self, label, accent):
        super().__init__()
        self._label = html.escape(str(label))
        self._accent = accent
        self._press_progress = 0.0
        self._press_animation = QPropertyAnimation(self, b"pressProgress", self)
        self._release_timer = QTimer(self)
        self._release_timer.setSingleShot(True)
        self._release_timer.setInterval(65)
        self._release_timer.timeout.connect(lambda: self._set_pressed_feedback(False))
        self._update_color()

    @Property(float)
    def pressProgress(self):
        return self._press_progress

    @pressProgress.setter
    def pressProgress(self, value):
        self._press_progress = value
        self._update_color()

    def _set_pressed_feedback(self, pressed):
        self._press_animation.stop()
        self._press_animation.setDuration(20 if pressed else 80)
        self._press_animation.setStartValue(self._press_progress)
        self._press_animation.setEndValue(1.0 if pressed else 0.0)
        self._press_animation.start()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            self._release_timer.stop()
            self._set_pressed_feedback(True)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._release_timer.start()
        super().mouseReleaseEvent(event)

    def _update_color(self):
        accent = QColor(self._accent)
        gray = round(0.299 * accent.red() + 0.587 * accent.green() + 0.114 * accent.blue())
        pressed_color = QColor(gray, gray, gray, accent.alpha())
        color = (_interpolate_color(accent, pressed_color, self._press_progress).name()
                 if self.isEnabled() else "#99969d")
        self.setText(
            f'<a href="page-action" style="color: {color}; '
            f'text-decoration: underline;">{self._label}</a>'
        )

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange and hasattr(self, "_label"):
            self._update_color()

    def hideEvent(self, event):
        self._release_timer.stop()
        self._press_animation.stop()
        self.pressProgress = 0.0
        super().hideEvent(event)


class DashboardComponents:
    """Runtime widget references and data bindings for one rendered surface."""

    def __init__(self):
        self.widgets = {}
        self._text_bindings = {}
        self._category_items = []
        self.buttons = []

    def __getitem__(self, key):
        return self.widgets[key]

    def register(self, spec, widget):
        key = spec.get("id")
        if key is not None:
            if key in self.widgets:
                raise ValueError(f"重复的组件 ID: {key!r}")
            self.widgets[key] = widget
        if "category" in spec:
            self._category_items.append((spec["category"], widget))

    def bind_text(self, spec, label):
        if "text_source" in spec:
            source = spec["text_source"]
            if not callable(source) or not isinstance(spec.get("text_template"), str):
                raise ValueError("动态文本必须提供 text_source 和 text_template")
            self._text_bindings.setdefault(source, []).append(
                (label, spec["text_template"])
            )

    def refresh(self):
        for source, bindings in self._text_bindings.items():
            values = source()
            for label, template in bindings:
                label.setText(template.format_map(values))

    def select_category(self, index):
        for category, widget in self._category_items:
            widget.setVisible(category == index)


def build_page_content(
    content,
    entries,
    page=None,
    *,
    components=None,
    color_button_class,
    schema_list_class,
    action_connector,
    separator_builder,
    accent,
):
    """Build settings/dashboard content from a small declarative schema."""
    if not isinstance(entries, (list, tuple)):
        raise TypeError("entries 必须是 list 或 tuple")

    renderer = _PageRenderer(
        page, components if components is not None else DashboardComponents(),
        color_button_class, schema_list_class, action_connector, separator_builder, accent,
    )
    for entry in entries:
        renderer.add_entry(content, entry)
    renderer.components.refresh()
    return content


def _note_label(note):
    if note is None or str(note).strip() == "":
        return None
    label = MarkdownLabel(str(note))
    label.setObjectName("settingsRowDescription")
    label.setWordWrap(True)
    label.setIndent(0)
    label.setMargin(0)
    label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    return label

def _dispatch_link(spec):
    action = spec.get("action")
    mode = spec.get("mode", "auto")
    if mode in ("goto", "select"):
        if not callable(action):
            raise TypeError(f"{mode} 链接的 action 必须是 callable")
        action()
    elif mode == "browser":
        if not isinstance(action, str) or not action.strip():
            raise ValueError("browser 链接必须提供非空 URL")
        QDesktopServices.openUrl(QUrl(action))
    elif mode == "auto":
        if callable(action):
            action()
        elif isinstance(action, str) and action.strip():
            QDesktopServices.openUrl(QUrl(action))
        else:
            raise ValueError("link 项必须提供 callable 或 URL action")
    else:
        raise ValueError(f"未知 link mode: {mode!r}")


class _PageRenderer:
    def __init__(self, page, components, color_button_class, schema_list_class,
                 action_connector, separator_builder, accent):
        self.page = page
        self.scale = getattr(page, "_scale", 1.0)
        self.components = components
        self.color_button_class = color_button_class
        self.schema_list_class = schema_list_class
        self.action_connector = action_connector
        self.separator_builder = separator_builder
        self.accent = accent

    def add_link(self, layout, spec):
        if not isinstance(spec, dict) or not spec.get("label"):
            raise ValueError("link 必须是包含 label 的词典")
        label = SettingsLink(spec["label"], self.accent)
        label.setObjectName("settingsLink")
        label.setTextInteractionFlags(
            Qt.TextInteractionFlag.LinksAccessibleByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByKeyboard
        )
        label.linkActivated.connect(lambda _href, item=spec: _dispatch_link(item))
        spec["widget"] = label
        self.components.register(spec, label)
        layout.addWidget(label)
        note = _note_label(spec.get("note"))
        if note is not None:
            layout.addWidget(note)
        return label

    def add_item(self, layout, spec):
        control = spec.get("control")
        if control is None and self.page is not None and spec.get("control_type"):
            control = self.page._create_page_control(spec)
            spec["control"] = control
        if not isinstance(control, QWidget):
            raise TypeError("item 必须提供 QWidget control 或合法 control_type")
        if isinstance(control, (SettingsLineEdit, SensitiveLineEdit, SettingsComboBox, SettingsBrowseEdit)):
            control.apply_scale(self.scale)
        row = QWidget()
        row_layout = QVBoxLayout(row)
        pad = round(12 * self.scale)
        row_layout.setContentsMargins(0, pad, 0, pad)
        row_layout.setSpacing(max(4, round(8 * self.scale)))
        note = _note_label(spec.get("note"))
        if spec.get("label") or note is not None:
            text_host = QWidget()
            text_layout = QVBoxLayout(text_host)
            text_layout.setContentsMargins(0, 0, 0, 0)
            text_layout.setSpacing(max(3, round(6 * self.scale)))
            if spec.get("label"):
                name = MarkdownLabel(str(spec["label"]))
                name.setObjectName("settingsRowLabel")
                text_layout.addWidget(name)
            if note is not None:
                text_layout.addWidget(note)
            row_layout.addWidget(text_host)
        if spec.get("full_width"):
            row_layout.addWidget(control)
        else:
            row_layout.addWidget(control, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(row)
        spec["row"] = row
        self.components.register(spec, control)
        if self.page is not None and hasattr(self.page, "_search_items"):
            self.page._search_items.append({
                "title": spec.get("label", ""),
                "description": spec.get("note", ""),
                "category_index": getattr(self.page, "_current_category_index", 0),
                "glyph": getattr(self.page, "_current_category_glyph", ""),
                "row": row,
            })
        return row

    def add_text(self, layout, spec):
        host = QWidget()
        vertical = QVBoxLayout(host)
        vertical.setContentsMargins(0, 0, 0, round(10 * self.scale))
        vertical.setSpacing(0)
        label = MarkdownLabel(str(spec.get("text", "")))
        label.setObjectName("settingsPageDescription")
        label.setWordWrap(True)
        if spec.get("selectable"):
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        vertical.addWidget(label)
        for link_spec in spec.get("links", []):
            self.add_link(vertical, link_spec)
        layout.addWidget(host)
        spec["widget"] = label
        self.components.register(spec, label)
        self.components.bind_text(spec, label)
        return host

    def add_checkbox(self, layout, spec):
        checkbox = spec.get("control")
        if not isinstance(checkbox, QCheckBox):
            checkbox = SettingsSwitch(str(spec.get("label", "")), show_state_text=False)
            checkbox.setChecked(bool(spec.get("checked", False)))
            checkbox.setObjectName(spec.get("object_name", "settingsControl"))
        apply_scale = getattr(checkbox, "apply_scale", None)
        if callable(apply_scale):
            apply_scale(self.scale)
        links = spec.get("links") or ([spec["link"]] if spec.get("link") else [])
        if links:
            row = QHBoxLayout()
            row.setSpacing(round(12 * self.scale))
            row.addWidget(checkbox)
            for link_spec in links:
                self.add_link(row, link_spec).setWordWrap(True)
            row.setStretch(row.count() - 1, 1)
            layout.addLayout(row)
        else:
            layout.addWidget(checkbox)
        spec["widget"] = checkbox
        self.components.register(spec, checkbox)
        return checkbox

    def add_actions(self, layout, spec):
        actions = spec.get("buttons")
        if not isinstance(actions, (list, tuple)) or not actions:
            raise ValueError("actions 必须提供非空 buttons")
        host = QWidget()
        row = QHBoxLayout(host)
        row.setContentsMargins(0, round(8 * self.scale), 0, round(8 * self.scale))
        row.setSpacing(round(8 * self.scale))
        for action in actions:
            if not isinstance(action, dict) or not action.get("label"):
                raise ValueError("actions.buttons 项必须提供 label")
            button = self.color_button_class(str(action["label"]), parent=host)
            if action.get("color"):
                button.setColor(action["color"])
            button.apply_scale(self.scale)
            button.setEnabled(action.get("enabled", True))
            self.action_connector(button, action, self.page)
            action["button"] = button
            self.components.register(action, button)
            row.addWidget(button)
        row.addStretch(1)
        layout.addWidget(host)
        return host

    def add_title(self, layout, spec):
        host = QWidget()
        vertical = QVBoxLayout(host)
        vertical.setContentsMargins(0, 0, 0, 0)
        vertical.setSpacing(0)
        label = MarkdownLabel(str(spec.get("label", spec.get("text", ""))))
        label.setObjectName("settingsSectionTitle")
        if layout.count() == 0:
            label.setProperty("firstSection", True)
        label.setIndent(0)
        label.setMargin(0)
        label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        vertical.addWidget(label)
        note = _note_label(spec.get("note"))
        if note is not None:
            vertical.addWidget(note)
        for child in spec.get("children", []):
            if child.get("type") not in ("item", "link", "text"):
                raise ValueError("title children 仅支持 item/link/text")
            self.add_entry(vertical, child)
        layout.addWidget(host)
        return host

    def add_list(self, layout, spec):
        schema = spec.get("schema")
        if not isinstance(schema, dict):
            raise TypeError("list entry 必须提供 schema 词典")
        list_widget = self.schema_list_class(schema, spec.get("data", []), self.page)
        list_widget.setObjectName(
            spec.get("object_name", "dashboardSchemaListHost")
        )
        layout.addWidget(list_widget, 0, Qt.AlignmentFlag.AlignLeft)
        if callable(spec.get("on_selection_changed")):
            list_widget.selectionChanged.connect(
                spec["on_selection_changed"]
            )
        spec["widget"] = list_widget
        self.components.register(spec, list_widget)
        return list_widget

    def add_separator(self, layout, spec):
        buttons = spec.get("buttons", [])
        if not isinstance(buttons, (list, tuple)):
            raise TypeError("separator.buttons 必须是 list 或 tuple")
        if any(not isinstance(button, dict) or button.get("type") not in ("primary", "secondary")
               for button in buttons):
            raise ValueError("separator.buttons 仅支持 primary/secondary 按钮")
        host, button_components = self.separator_builder(self.page, list(reversed(buttons)), flow=True)
        if not buttons:
            host.setFixedHeight(1)
        for button, widget in zip(reversed(buttons), button_components.buttons):
            button["button"] = widget
            self.components.register(button, widget)
            self.components.buttons.append(widget)
        spec["widget"] = host
        self.components.register(spec, host)
        layout.addWidget(host)
        return host

    _builders = {
        "title": add_title,
        "item": add_item,
        "list": add_list,
        "link": add_link,
        "text": add_text,
        "checkbox": add_checkbox,
        "actions": add_actions,
        "separator": add_separator,
    }

    def add_entry(self, layout, spec):
        if not isinstance(spec, dict):
            raise TypeError("页面条目必须是词典")
        kind = spec.get("type")
        builder = self._builders.get(kind) if isinstance(kind, str) else None
        if builder is None:
            raise ValueError(f"未知页面内容类型: {kind!r}")
        return builder(self, layout, spec)
