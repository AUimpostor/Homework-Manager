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

from PySide6.QtCore import (
    QAbstractAnimation,
    QEvent,
    QVariantAnimation,
    QSize,
    QTimer,
    Qt,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QVBoxLayout,
    QWidget,
)

from dashboard.builtin_pages import _load_dashboard_entries, category_search_items
from dashboard.theme import theme_stylesheet
from dashboard.constants import (
    CAPTION_BUTTON_WIDTH,
    CAPTION_HEIGHT,
    MAX_UI_SCALE,
    MIN_UI_SCALE,
)
from dashboard.page_layout import (
    build_page_content,
    build_standard_dashboard_page,
    standard_dashboard_footer_style,
    standard_dashboard_menu_style,
    standard_dashboard_page_chrome_style,
)
from dashboard.widgets.inputs import (
    LongTextEdit,
    NumberSlider,
    SettingsBrowseEdit,
    SettingsColorButton,
    SettingsComboBox,
    SettingsLineEdit,
    SensitiveLineEdit,
    SettingsSwitch,
    SettingsTimeEdit,
)
from dashboard.widgets.lists import DashboardSchemaList
from dashboard.widgets.painting import make_icon
from dashboard.widgets.sidebar import expanded_sidebar_width
from dashboard.widgets.text import MarkdownLabel
from dashboard.page_renderer import DashboardComponents


class DashboardPage(QWidget):
    """Shared layout and controls for dashboard pages."""

    def __init__(self, dashboard, *, initial_category=None):
        super().__init__(dashboard)
        self.dashboard = dashboard
        self._initial_category = next((
            i for i, spec in enumerate(self.CATEGORY_DEFINITIONS)
            if initial_category in (i, spec["id"])
        ), 0)
        self._scale = max(
            MIN_UI_SCALE,
            min(MAX_UI_SCALE, getattr(dashboard, "_scale", 1.0)),
        )
        self._initialize_page_state()
        self._controls = {}
        self._category_buttons = []
        self._categories = []
        self._category_glyphs = []
        self._search_items = []
        self._nav_icons = []
        self._row_layouts = []
        self._row_text_layouts = []
        self._sidebar_progress = float(dashboard._sidebar_collapsed)
        self._sidebar_width_progress = self._sidebar_progress
        self._sidebar_animation = QVariantAnimation(self)
        self._sidebar_animation.setDuration(260)
        self._sidebar_animation.setStartValue(0.0)
        self._sidebar_animation.setEndValue(1.0)
        self._sidebar_animation.valueChanged.connect(self._animate_sidebar)
        self._sidebar_animation.finished.connect(self._finish_sidebar_transition)
        self._category_components = {}
        self._height_refresh_timer = QTimer(self)
        self._height_refresh_timer.setSingleShot(True)
        self._height_refresh_timer.timeout.connect(self._refresh_category_stack_height)
        self._additional_footer_buttons = []
        self._build_ui()
        self.category_stack.installEventFilter(self)
        self.apply_scale(self._scale)

    def _initialize_page_state(self):
        """Initialize page-specific state before building controls."""

    def _build_ui(self):
        layout, right, right_layout = build_standard_dashboard_page(
            self, self.CATEGORY_DEFINITIONS
        )
        self._footer_layout = right_layout
        self._build_footer(right_layout)
        layout.addWidget(right, 1)
        self._select_category(self._initial_category, record=False)

    def _ensure_category(self, index):
        title, description, page = self._categories[index]
        if page is not None:
            return page
        self._current_category_index = index
        self._current_category_glyph = self._category_glyphs[index]
        definition = self.CATEGORY_DEFINITIONS[index]
        if "template" in definition:
            page, _ = self._new_category()
            category_id = definition["id"]
            bindings = getattr(self, f"_bindings_{category_id}", None)
            entries = _load_dashboard_entries(definition["template"], bindings() if bindings else None)
            render = getattr(self, f"_render_{category_id}", self._render_schema)
            render(page, entries)
            self._bind_entry_conditions(entries, self._category_components.get(page))
            ready = getattr(self, f"_ready_{category_id}", None)
            if ready:
                ready(page, entries)
        else:
            page = getattr(self, definition["builder"])()
        placeholder = self.category_stack.widget(index)
        self.category_stack.insertWidget(index, page)
        self.category_stack.removeWidget(placeholder)
        placeholder.deleteLater()
        self._categories[index] = (title, description, page)
        return page

    def _build_footer(self, layout):
        """Add page-specific footer widgets when needed."""

    def _new_category(self):
        page = QWidget()
        page.setObjectName("settingsCategory")
        content = QVBoxLayout(page)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(0)
        return page, content

    @staticmethod
    def _align_label(label):
        label.setIndent(0)
        label.setMargin(0)
        label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )

    def _set_category_description(self, description):
        label = self.category_description
        if description:
            if label is None:
                label = MarkdownLabel()
                label.setObjectName("settingsPageDescription")
                self._align_label(label)
                label.setWordWrap(True)
                self.category_header.layout().addWidget(label)
                self.category_description = label
            label.setText(description)
            return
        if label is not None:
            self.category_header.layout().removeWidget(label)
            label.hide()
            label.deleteLater()
            self.category_description = None

    def _create_standard_control(self, spec):
        kind = spec["control_type"]
        name = "settingsControl"
        if kind in ("slider", "number"):
            control = NumberSlider(spec.get("minimum", 0), spec.get("maximum", 100), spec.get("suffix", ""))
            signal = control.valueChanged
            name = "settingsSliderControl"
        elif kind == "combo":
            control = SettingsComboBox()
            choices = spec.get("choices")
            if not isinstance(choices, (list, tuple)) or not choices:
                raise ValueError("combo 必须提供非空 choices")
            for value, label in choices:
                control.addItem(str(label), value)
            signal = control.currentIndexChanged
        elif kind == "text":
            control = SettingsLineEdit()
            signal = control.textChanged
        elif kind == "time":
            control = SettingsTimeEdit(
                self.dashboard, output=spec.get("output", "hh:mm"), ranges=spec.get("ranges"),
            )
            signal = control.textChanged
        elif kind == "browse":
            control = SettingsBrowseEdit(file_types=spec.get("file_types"))
            signal = control.textChanged
        elif kind == "long_text":
            control = LongTextEdit(disable_rich_text=spec.get("disable_rich_text", False))
            signal = control.textChanged
        elif kind == "color":
            control = SettingsColorButton()
            signal = control.colorChanged
        elif kind == "switch":
            component_data = "data_key" in spec
            control = SettingsSwitch(
                spec.get("control_label", ""), show_state_text=not component_data
            )
            signal = control.toggled if component_data else control.stateChanged
        else:
            raise ValueError(f"不支持的 control_type {kind!r}")
        control.setObjectName(name)
        return control, signal

    def _create_page_control(self, spec):
        key = spec.get("key")
        if not key:
            if not spec.get("id"):
                raise ValueError("声明式 item control 必须提供 key 或 id")
            control, _signal = self._create_standard_control(spec)
            if "value" in spec:
                self._set_control_value(control, spec["value"])
            return control
        if key in self._controls:
            raise ValueError(f"重复的声明式控件 key: {key!r}")
        control, signal = self._create_standard_control(spec)
        self._controls[key] = control
        signal.connect(lambda *_args, field=key: self._mark_dirty(field))
        return control

    def _render_schema(self, page, entries):
        content = page.layout()
        components = DashboardComponents()
        build_page_content(content, entries, self, components=components)
        self._category_components[page] = components
        content.addStretch(1)
        return page

    def _bind_entry_conditions(self, entries, components):
        def bind(entry):
            for kind, setter in (("visible_when", "setVisible"), ("enabled_when", "setEnabled")):
                condition = entry.get(kind)
                if condition is None:
                    continue
                control = (self._controls[condition["key"]] if "key" in condition
                           else components[condition["id"]])
                target = entry.get("row") or entry.get("widget")
                if target is None:
                    raise ValueError(f"条件条目缺少控件: {entry!r}")
                expected = condition.get("equals", True)

                def update(*_args, control=control, target=target, setter=setter, expected=expected):
                    getattr(target, setter)(self._control_value(control) == expected)
                    if setter == "setVisible":
                        self._queue_category_height_refresh()

                signal = control.toggled if isinstance(control, SettingsSwitch) else control.currentIndexChanged
                signal.connect(update)
                update()
            for child in entry.get("children", ()):
                bind(child)

        for entry in entries:
            bind(entry)

    def refresh_category(self, index):
        page = self.category_stack.widget(index)
        components = self._category_components.get(page)
        if components is not None:
            components.refresh()

    def global_search_entries(self):
        entries = [
            {
                "title": title,
                "description": description,
                "glyph": self._category_glyphs[index],
                "target": (None, index, None),
            }
            for index, (title, description, _page) in enumerate(self._categories)
        ]
        directory = getattr(self, "SEARCH_DIRECTORY", None)
        if directory:
            for index, category in enumerate(self.CATEGORY_DEFINITIONS):
                filename = category.get("template", f'{directory}/{category["id"]}.json')
                for row, (title, note) in enumerate(category_search_items(filename)):
                    entries.append({
                        "title": title,
                        "description": f'{category["display_name"]} {note}',
                        "glyph": self._category_glyphs[index],
                        "target": (None, index, row),
                    })
            return entries
        for item in self._search_items:
            category_title = self._categories[item["category_index"]][0]
            entries.append(
                {
                    "title": item["title"],
                    "description": f'{category_title} {item["description"]}',
                    "glyph": item["glyph"],
                    "target": (None, item["category_index"], item["row"]),
                }
            )
        return entries

    @staticmethod
    def _set_control_value(control, value):
        if isinstance(control, QCheckBox):
            control.setChecked(bool(value))
        elif isinstance(control, QComboBox):
            index = control.findData(value)
            if index < 0:
                control.addItem(str(value), value)
                index = control.count() - 1
            control.setCurrentIndex(index)
        elif isinstance(control, NumberSlider):
            control.setValue(int(value))
        elif isinstance(control, SettingsColorButton):
            control.setColor(str(value if value is not None else "#000000"))
        elif isinstance(control, LongTextEdit):
            control.setPlainText(value)
        else:
            control.setText(str(value if value is not None else ""))

    @staticmethod
    def _control_value(control):
        if isinstance(control, QCheckBox):
            return control.isChecked()
        if isinstance(control, QComboBox):
            return control.currentData()
        if isinstance(control, NumberSlider):
            return control.value()
        if isinstance(control, SettingsColorButton):
            return control.color()
        if isinstance(control, LongTextEdit):
            return control.toPlainText()
        return control.text()

    def eventFilter(self, watched, event):
        if (
            watched is self.category_stack
            and event.type() == QEvent.Type.LayoutRequest
        ):
            # 长文本框在首轮布局后可能调整高度，滚动范围也需要跟进
            self._queue_category_height_refresh()
        return super().eventFilter(watched, event)

    def _queue_category_height_refresh(self):
        if not self._height_refresh_timer.isActive():
            self._height_refresh_timer.start(0)

    def _refresh_category_stack_height(self):
        """按当前分类页面的内容高度锁定 category_stack 的高度"""
        self._height_refresh_timer.stop()
        page_widget = self.category_stack.currentWidget()
        if page_widget is None:
            return
        self.category_stack.layout().activate()
        height = self._category_height(page_widget)
        if (
            self.category_stack.minimumHeight() != height
            or self.category_stack.maximumHeight() != height
        ):
            self.category_stack.setFixedHeight(height)

    def _category_height(self, page_widget):
        return self.category_stack.sizeHint().height()

    def _select_category(self, index, record=True):
        self._pending_search_row = None
        current = self.category_stack.currentIndex()
        if (
            record
            and index != current
            and self.dashboard._active_page is self
        ):
            self.dashboard._remember_view()
        created = self._categories[index][2] is None
        self._ensure_category(index)
        self.category_stack.setCurrentIndex(index)
        # 声明式页面构建时已经刷新过动态文本
        if not created:
            self.refresh_category(index)
        self._refresh_category_stack_height()
        self.category_scroll.verticalScrollBar().setValue(0)
        title, description, _page = self._categories[index]
        self.category_title.setText(title)
        self._set_category_description(description)
        for button_index, (button, _title, _description) in enumerate(self._category_buttons):
            button.setChecked(button_index == index)
        if (
            self.dashboard._active_page is self
            and 0 <= index < len(self._category_buttons)
        ):
            button = self._category_buttons[index][0]
            self.category_nav_scroll.ensureWidgetVisible(
                button, 0, max(8, round(16 * self._scale))
            )
            self.sidebar._selection_bar.select(
                button, animate=self.isVisible()
            )

    def _sync_selection_bar(self):
        """按当前分类把指示条定位到对应导航行"""
        if self.dashboard._active_page is not self:
            return
        index = self.category_stack.currentIndex()
        if 0 <= index < len(self._category_buttons):
            button = self._category_buttons[index][0]
            self.category_nav_scroll.ensureWidgetVisible(
                button, 0, max(8, round(16 * self._scale))
            )
            self.sidebar._selection_bar.select(button)

    def _toggle_sidebar(self):
        dashboard = self.dashboard
        dashboard._sidebar_collapsed = not dashboard._sidebar_collapsed
        animation = self._sidebar_animation
        animation.setDirection(
            QAbstractAnimation.Direction.Forward
            if dashboard._sidebar_collapsed
            else QAbstractAnimation.Direction.Backward
        )
        if dashboard._sidebar_transitioning:
            return

        dashboard._sidebar_transitioning = True
        self._sidebar_slots = [
            self.sidebar_toggle_slot, self.sidebar.home_button_slot,
            *(button.parentWidget() for button, *_ in self._category_buttons),
        ]
        animation.start()

    def _animate_sidebar(self, progress):
        self._sidebar_progress = progress
        expanded = self._expanded_sidebar_width(self.dashboard._stack.width())
        compact = max(1, round(CAPTION_BUTTON_WIDTH * self._scale))
        # 中点速度最大，按钮完全移出后从另一侧滑入
        collapsed = progress >= 0.5
        distance = 2 * (1 - progress if collapsed else progress)
        offset = distance ** 3
        eased = 1 - offset / 2 if collapsed else offset / 2
        self._sidebar_width_progress = eased
        width = round(expanded + (compact - expanded) * eased)
        if self.sidebar_toggle.property("sidebarCollapsed") != collapsed:
            self._apply_sidebar_mode(collapsed)
            self._size_sidebar_buttons(collapsed, compact)
            for widget in (self.sidebar, self.sidebar.category_nav_stack,
                           self.category_nav_scroll, self.category_nav_content):
                if widget.layout() is not None:
                    widget.layout().activate()
            self._sync_selection_bar()

        self.sidebar.set_sidebar_width(width)
        self.dashboard._title_bar.set_sidebar_width(width)
        for slot in self._sidebar_slots:
            slot.set_slide(offset if collapsed else -offset, expanded)

        for widget in (self.search_container, self.group_container):
            effect = widget.graphicsEffect()
            effect.setEnabled(0 < progress < 0.5)
            if effect.isEnabled():
                effect.setOpacity(1 - offset)
        self.sidebar._selection_bar.set_slide_opacity(1 - offset)

    def _finish_sidebar_transition(self):
        if not self.dashboard._sidebar_transitioning:
            return
        self._sidebar_animation.stop()
        target = float(self.dashboard._sidebar_collapsed)
        if self._sidebar_progress != target:
            self._animate_sidebar(target)
        self.dashboard._sidebar_transitioning = False
        self.apply_sidebar_width()
        self.dashboard._sync_settings_titlebar()

    def _apply_sidebar_mode(self, collapsed=None):
        if collapsed is None:
            collapsed = self.dashboard._sidebar_collapsed
        style = (
            Qt.ToolButtonStyle.ToolButtonIconOnly
            if collapsed
            else Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        for button, _title, _description in self._category_buttons:
            button.setToolButtonStyle(style)
        self.home_button.setToolButtonStyle(style)
        self.sidebar_toggle.setToolButtonStyle(style)
        for button in [self.sidebar_toggle, self.home_button] + [
            item[0] for item in self._category_buttons
        ]:
            if button.property("sidebarCollapsed") == collapsed:
                continue
            button.setProperty("sidebarCollapsed", collapsed)
            button.style().unpolish(button)
            button.style().polish(button)
            button.update()

        self.search_container.setVisible(not collapsed)
        self.group_container.setVisible(not collapsed)

    def _set_expanded_sidebar_button_widths(self):
        for button, _title, _description in self._category_buttons:
            button.setMinimumWidth(0)
            button.setMaximumWidth(16777215)
            button.setMinimumSize(0, round(48 * self._scale))
            button.setMaximumHeight(16777215)
        self.home_button.setMinimumSize(0, round(48 * self._scale))
        self.home_button.setMinimumWidth(0)
        self.home_button.setMaximumWidth(16777215)
        self.home_button.setMaximumHeight(16777215)
        self.sidebar_toggle.setMinimumWidth(0)
        self.sidebar_toggle.setMaximumWidth(16777215)
        self.sidebar_toggle.setMinimumSize(0, round(48 * self._scale))
        self.sidebar_toggle.setMaximumHeight(16777215)

    def show_search_result(self, index, row=None):
        self._select_category(index, record=False)
        if isinstance(row, int):
            rows = [item["row"] for item in self._search_items
                    if item["category_index"] == index]
            row = rows[row] if 0 <= row < len(rows) else None
        if row is not None:
            self._pending_search_row = row
            self._scroll_to_search_row()
            # A newly built category can still be hidden or awaiting layout.
            QTimer.singleShot(0, self, self._finish_search_scroll)

    def _finish_search_scroll(self):
        self._scroll_to_search_row()
        self._pending_search_row = None

    def _scroll_to_search_row(self):
        row = self._pending_search_row
        if row is not None and self.isVisible():
            self.category_stack.layout().activate()
            self.category_scroll.ensureWidgetVisible(
                row, 0, max(40, round(80 * self._scale))
            )

    def _expanded_sidebar_width(self, available):
        """展开宽度要兼顾内容区最小宽度，窗口过窄时先压缩侧边栏"""
        page_stack = getattr(self.dashboard, "_page_stack", None)
        reserved = (
            page_stack.minimumSizeHint().width()
            if page_stack is not None
            else 0
        )
        return expanded_sidebar_width(available, self._scale, reserved)

    def apply_sidebar_width(self, width=None):
        if self.dashboard._sidebar_transitioning:
            return
        width = self.dashboard._stack.width() if width is None else width
        compact = max(1, round(CAPTION_BUTTON_WIDTH * self._scale))
        collapsed = self.dashboard._sidebar_collapsed
        self.sidebar.set_sidebar_width(
            compact if collapsed else self._expanded_sidebar_width(width)
        )
        self._size_sidebar_buttons(collapsed, compact)
        self._sync_selection_bar()

    def _size_sidebar_buttons(self, collapsed, width):
        if collapsed:
            for slot in self.sidebar._button_slide_slots:
                slot.setFixedHeight(width)
            for button, _title, _description in self._category_buttons:
                button.setFixedSize(width, width)
            self.home_button.setFixedSize(width, width)
            self.sidebar_toggle.setFixedSize(width, width)
            return
        for slot in self.sidebar._button_slide_slots:
            slot.setMinimumHeight(0)
            slot.setMaximumHeight(16777215)
        self._set_expanded_sidebar_button_widths()

    @staticmethod
    def _scale_control(control, scale):
        if isinstance(control, (SettingsLineEdit, SensitiveLineEdit, LongTextEdit, SettingsComboBox,
                                SettingsColorButton, NumberSlider, SettingsSwitch,
                                SettingsTimeEdit, SettingsBrowseEdit)):
            control.apply_scale(scale)

    def apply_scale(self, scale):
        self._scale = scale
        self.apply_sidebar_width(self.dashboard._stack.width())
        for card_list in self.findChildren(DashboardSchemaList):
            card_list.apply_scale(scale)
        for control in self._controls.values():
            self._scale_control(control, scale)
        self._scale_footer(scale)
        for button in self._additional_footer_buttons:
            button.apply_scale(scale)
            button.setFixedHeight(round(36 * scale))
        status = getattr(self, "status", None)
        if status is not None:
            status.setContentsMargins(round(10 * scale), 0, 0, 0)
        title_bar = getattr(self.dashboard, "_title_bar", None)
        caption_height = (
            title_bar.height()
            if title_bar is not None
            else max(24, round(CAPTION_HEIGHT * scale))
        )
        self.category_header.layout().setContentsMargins(
            round(24 * scale),
            caption_height + round(26 * scale),
            round(30 * scale),
            round(14 * scale),
        )
        self.category_header.layout().setSpacing(round(8 * scale))
        icon_size = max(14, round(22 * scale))
        search_size = max(10, round(16 * scale))
        card_description_size = max(9, round(14 * scale))
        search_pad_left = max(6, round(12 * scale))
        search_pad_right = max(10, round(24 * scale))
        for button, glyph in self._nav_icons:
            button.setIcon(make_icon(glyph, "#25252a", icon_size))
            button.setIconSize(QSize(icon_size, icon_size))
        for text_layout in self._row_text_layouts:
            text_layout.setSpacing(max(3, round(6 * scale)))
        row_padding = round(12 * scale)
        for row_layout in self._row_layouts:
            row_layout.setContentsMargins(0, row_padding, 0, row_padding)
        self.category_stack.setStyleSheet(theme_stylesheet(
            f"""
            QStackedWidget#settingsCategoryStack {{
                background: #ffffff;
                border: none;
            }}
            QWidget#settingsCategory {{
                background: #ffffff;
                color: #242328;
                font-family: "Segoe UI", "Microsoft YaHei UI";
                font-size: {max(9, round(14 * scale))}px;
            }}
            QLabel#settingsSectionTitle {{
                color: #201d24;
                font-size: {max(15, round(21 * scale))}px;
                padding-top: {round(48 * scale)}px;
                padding-bottom: {round(12 * scale)}px;
            }}
            QLabel#settingsSectionTitle[firstSection="true"] {{
                padding-top: {round(4 * scale)}px;
            }}
            QLabel#settingsPageDescription {{
                color: #38363d;
                font-size: {max(11, round(15 * scale))}px;
            }}
            QLabel#settingsRowDescription {{
                color: #5c5962;
                font-size: {max(10, round(14 * scale))}px;
            }}
            QLabel#settingsRowLabel {{
                color: #28262b;
                font-size: {max(10, round(15 * scale))}px;
            }}
            QDoubleSpinBox#settingsControl {{
                min-width: {round(200 * scale)}px;
                background: #ffffff;
                border: none;
                padding: 0px {round(8 * scale)}px;
                color: #242328;
            }}
            QCheckBox#settingsControl {{
                background: transparent;
                border: none;
                color: #242328;
            }}
            QWidget#settingsSliderControl {{
                min-height: {round(34 * scale)}px;
                background: transparent;
                border: none;
                padding: 0px;
            }}
            QLabel#settingsValue {{
                color: #242328;
                font-size: {max(9, round(14 * scale))}px;
            }}
            """
        ))
        self.setStyleSheet(theme_stylesheet(
            standard_dashboard_page_chrome_style(
                scale, search_pad_left, search_pad_right
            )
            + standard_dashboard_footer_style(scale)
            + f"""
            QLabel#settingsStatus {{
                color: #77747b;
                font-size: {max(9, round(12 * scale))}px;
            }}
            QLabel#settingsLink {{
                font-size: {card_description_size}px;
            }}
            """
            + standard_dashboard_menu_style(scale)
        ))
        self._apply_category_margins()
        self._queue_category_height_refresh()

    def _apply_category_margins(self):
        scale = self._scale
        self.category_stack.setContentsMargins(
            round(24 * scale), round(4 * scale),
            round(30 * scale), round(22 * scale),
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._scale and not self.dashboard._sidebar_transitioning:
            self.apply_sidebar_width(self.dashboard._stack.width())
            self.dashboard._sync_settings_titlebar()

    def _mark_dirty(self, _key):
        """Handle edits to registered controls when the page tracks changes."""

    def _scale_footer(self, scale):
        """Scale controls owned by the page footer."""
