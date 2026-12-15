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
from datetime import datetime

from PySide6.QtCore import QEasingCurve, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLayout,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from assignment_schedule import WEEKDAYS, normalize_schedule, schedule_is_active
from config import (
    DEFAULT_SUBJECTS,
    data_directory,
    load_assignment_data,
    load_config,
    save_assignment_data,
    save_config,
)
from dashboard.widgets.text import MarkdownLabel
from dashboard.builtin_pages import _load_dashboard_entries
from dashboard.constants import (
    ACCENT,
    ASSIGNMENT_SUBJECT_GLYPHS,
    ASSIGNMENT_SUBJECT_NAMES,
)
from dashboard.page_base import DashboardPage
from dashboard.page_layout import build_page_content
from dashboard.resources import APPLICATION_DIR, CONFIG_FILE
from dashboard.widgets.inputs import (
    DashboardColorButton,
    LongTextEdit,
    SettingsComboBox,
    SettingsLineEdit,
    SettingsSwitch,
)
from dashboard.widgets.layouts import FlowLayout
from dashboard.widgets.scrolling import (
    enable_auto_hide_scrollbars,
    enable_touch_scrolling,
)
from dashboard.page_renderer import DashboardComponents


class DashboardAssignmentPage(DashboardPage):
    """Subject-based assignment editor embedded in the modern dashboard."""

    SIDEBAR_GROUP_LABEL = "编辑"

    def __init__(self, dashboard, *, initial_category=None):
        self.assignments = self._load_assignments()
        self._assignment_lists = {}
        self._recent_subjects = []
        self._subject_view_state = {}
        self._assignment_cards_scale = dashboard._scale
        self._assignment_subjects = list(DEFAULT_SUBJECTS)
        for subject in self.assignments:
            if subject not in self._assignment_subjects:
                self._assignment_subjects.append(subject)
        self.CATEGORY_DEFINITIONS = (
            {
                "display_name": "概述",
                "content": "按科目管理全部作业",
                "glyph": "\uE74C",
                "id": "overview",
                "builder": "_build_assignment_category",
            },
            *(
                {
                    "display_name": ASSIGNMENT_SUBJECT_NAMES.get(subject, subject),
                    "content": "管理{}的作业".format(
                        ASSIGNMENT_SUBJECT_NAMES.get(subject, subject)
                    ),
                    "glyph": ASSIGNMENT_SUBJECT_GLYPHS.get(subject, "\uE8D6"),
                    "id": f"subject:{subject}",
                    "builder": "_build_assignment_category",
                }
                for subject in self._assignment_subjects
            ),
        )
        super().__init__(dashboard, initial_category=initial_category)
        self.group_label.setText(self.SIDEBAR_GROUP_LABEL)
        self.search.setPlaceholderText("查找项目和功能")
        self.status = MarkdownLabel("更改会立即保存", self)
        self.status.hide()

    @staticmethod
    def _load_assignments():
        raw_data = load_assignment_data(
            data_directory(APPLICATION_DIR) / "assignment.json", CONFIG_FILE
        )
        assignments = {}
        for subject_work in raw_data:
            if not isinstance(subject_work, dict):
                raise ValueError("每个科目必须是 JSON 对象")
            for subject, entries in subject_work.items():
                if not isinstance(subject, str) or not subject:
                    raise ValueError("科目名称必须是非空字符串")
                if not isinstance(entries, list):
                    raise ValueError("科目作业必须是 JSON 数组")
                normalized = []
                for entry in entries:
                    if isinstance(entry, str) and entry.strip():
                        normalized.append({"assignment": entry.strip(), "hide": False})
                    elif isinstance(entry, dict):
                        text = entry.get("assignment")
                        if not isinstance(text, str) or not text:
                            raise ValueError("作业项必须是非空字符串")
                        item = dict(entry)
                        item["hide"] = item.get("hide", False)
                        if not isinstance(item["hide"], bool):
                            raise ValueError("作业隐藏状态无效")
                        schedule = normalize_schedule(item.get("schedule"))
                        if schedule is None:
                            item.pop("schedule", None)
                        else:
                            item["schedule"] = schedule
                        normalized.append(item)
                    else:
                        raise ValueError("作业项必须是非空字符串")
                assignments[subject] = normalized
        return assignments

    def _select_category(self, index, record=True):
        super()._select_category(index, record)
        if not index:
            return
        if index in self._recent_subjects:
            self._recent_subjects.remove(index)
        self._recent_subjects.append(index)
        # The overview retains every subject. Bound duplicate, inactive views.
        if len(self._recent_subjects) > 3:
            expired = self._recent_subjects.pop(0)
            subject = self._assignment_subjects[expired - 1]
            view = self._assignment_lists.pop((expired, subject))
            self._subject_view_state[subject] = view.view_state()
            title, description, old = self._categories[expired]
            self.category_stack.insertWidget(expired, QWidget())
            self.category_stack.removeWidget(old)
            self._categories[expired] = (title, description, None)
            old.deleteLater()

    def _build_assignment_category(self):
        index = self._current_category_index
        subject = None if index == 0 else self._assignment_subjects[index - 1]
        host = QWidget()
        host_layout = QVBoxLayout(host)
        host_layout.setContentsMargins(0, 0, 0, 0)
        host_layout.setSpacing(round(8 * self._scale))
        if subject is None:
            for item_subject in self._assignment_subjects:
                self._add_assignment_list(host_layout, index, item_subject, heading=True)
        else:
            self._add_assignment_list(host_layout, index, subject)
        host_layout.addStretch(1)
        return host

    def _add_assignment_list(self, layout, category_index, subject, *, heading=False):
        def edit_assignment(_record, row):
            self._open_assignment_editor(subject, row)

        def toggle_visibility(_record, row):
            self._toggle_assignment_visibility(subject, row)

        def copy_assignment(_record, row):
            self._copy_assignment(subject, row)

        def move_assignment(_record, row):
            self._move_assignment(subject, row)

        def remove_assignment(_record, row, button=None):
            if button is None:
                button = assignment_list
            self._show_remove_assignment_menu(button, subject, row)

        def reorder_assignments(_records, order):
            entries = self.assignments.get(subject, [])
            if sorted(order) != list(range(len(entries))):
                return
            self.assignments[subject] = [entries[index] for index in order]
            if self._persist_assignments():
                for index, record in enumerate(_records):
                    record["_dashboard_key"] = index
                assignment_list._selected_key = (
                    assignment_list._key(_records[assignment_list._selected_index], assignment_list._selected_index)
                    if assignment_list._selected_index is not None else None
                )
                for (_category, item_subject), other_list in self._assignment_lists.items():
                    if item_subject == subject and other_list is not assignment_list:
                        other_list.set_data(self._assignment_card_data(subject))

        entries = _load_dashboard_entries("assignment/subject_list.json", {
            "reorder_assignments": reorder_assignments,
            "add_assignment": lambda _checked=False, key=subject: self._open_assignment_editor(key),
            "edit_assignment": edit_assignment,
            "visibility_label": lambda record: '显示' if record.get('hide', False) else '隐藏',
            "can_toggle_visibility": lambda record: record.get('schedule') is None,
            "visibility_tooltip": lambda record: '此作业的显示状态由计划控制' if record.get('schedule') is not None else '',
            "toggle_visibility": toggle_visibility,
            "copy_assignment": copy_assignment,
            "move_assignment": move_assignment,
            "remove_assignment": remove_assignment,
            "assignments": self._assignment_card_data(subject),
        })
        if heading:
            entries.insert(0, {
                "type": "title",
                "label": ASSIGNMENT_SUBJECT_NAMES.get(subject, subject),
            })
        components = DashboardComponents()
        build_page_content(layout, entries, self, components=components)
        assignment_list = components["assignments"]
        if category_index and subject in self._subject_view_state:
            assignment_list.restore_view_state(self._subject_view_state.pop(subject))
        self._assignment_lists[(category_index, subject)] = assignment_list

    def _assignment_card_data(self, subject):
        data = []
        for index, assignment in enumerate(self.assignments.get(subject, [])):
            details = []
            if assignment.get("hide", False):
                details.append("已隐藏")
            if assignment.get("secondary", False):
                details.append("次要作业")
            if assignment.get("schedule") is not None:
                details.append("由计划控制")
            record = dict(assignment)
            record["_dashboard_key"] = index
            record["_dashboard_status"] = " ".join(details)
            data.append(record)
        return data

    def _refresh_assignment_views(self, subjects=None):
        subjects = None if subjects is None else set(subjects)
        card_data = {}
        for key, assignment_list in self._assignment_lists.items():
            _category_index, subject = key
            if subjects is not None and subject not in subjects:
                continue
            if subject not in card_data:
                card_data[subject] = self._assignment_card_data(subject)
            assignment_list.set_data(card_data[subject])
        self._refresh_category_stack_height()

    def apply_scale(self, scale):
        super().apply_scale(scale)
        if scale != self._assignment_cards_scale:
            for assignment_list in self._assignment_lists.values():
                assignment_list.refresh()
            self._assignment_cards_scale = scale

    def _show_remove_assignment_menu(self, button, subject, index):
        self.dashboard.show_confirmation_menu(
            button,
            "\u00a0\u00a0确定移除作业",
            lambda: self._remove_assignment(subject, index),
            icon="\uE73E",
        )

    def _persist_assignments(self):
        data = [{subject: entries} for subject, entries in self.assignments.items()]
        try:
            save_assignment_data(
                data_directory(APPLICATION_DIR) / "assignment.json", data
            )
        except (OSError, TypeError, ValueError) as error:
            self.dashboard.show_message_popup("保存作业失败", str(error))
            self.assignments = self._load_assignments()
            self._refresh_assignment_views()
            return False
        try:
            from runtime import notify_display_assignments_updated
            display_updated = notify_display_assignments_updated(data)
        except (OSError, TimeoutError, ValueError) as error:
            self.status.setText("作业已保存；显示器热更新失败：{}".format(error))
            return True
        self.status.setText(
            "作业已保存并同步到显示器" if display_updated else "作业已保存"
        )
        return True

    def _toggle_assignment_visibility(self, subject, index):
        entry = self.assignments[subject][index]
        if entry.get("schedule") is not None:
            return
        entry["hide"] = not entry.get("hide", False)
        entry["date_modified"] = datetime.now().isoformat(timespec="seconds")
        if self._persist_assignments():
            self._refresh_assignment_views({subject})

    def _remove_assignment(self, subject, index):
        del self.assignments[subject][index]
        if self._persist_assignments():
            self._refresh_assignment_views({subject})

    def _copy_assignment(self, subject, index):
        duplicate = copy.deepcopy(self.assignments[subject][index])
        duplicate["date_modified"] = datetime.now().isoformat(timespec="seconds")
        self.assignments[subject].insert(index + 1, duplicate)
        if self._persist_assignments():
            self._refresh_assignment_views({subject})

    def _move_assignment(self, subject, index):
        targets = [key for key in self._assignment_subjects if key != subject]
        if not targets:
            self.dashboard.show_message_popup("无法移动", "没有其他科目可供移动")
            return
        content = QWidget()
        form = QVBoxLayout(content)
        label = MarkdownLabel("移动到科目")
        label.setObjectName("settingsRowLabel")
        form.addWidget(label)
        selector = SettingsComboBox()
        selector.apply_scale(self._scale)
        selector.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        for key in targets:
            selector.addItem(ASSIGNMENT_SUBJECT_NAMES.get(key, key), key)
        form.addWidget(selector)
        buttons = QHBoxLayout()
        cancel = DashboardColorButton("取消")
        cancel.clicked.connect(self.dashboard.close_popup_page)
        buttons.addWidget(cancel)
        confirm = DashboardColorButton("确定", ACCENT)
        buttons.addWidget(confirm)
        buttons.addStretch(1)
        form.addLayout(buttons)

        def commit():
            target = selector.currentData()
            self.dashboard.close_popup_page()
            if target is None or target == subject:
                return
            moved = self.assignments[subject].pop(index)
            moved["date_modified"] = datetime.now().isoformat(timespec="seconds")
            self.assignments.setdefault(target, []).append(moved)
            if self._persist_assignments():
                self._refresh_assignment_views({subject, target})

        confirm.clicked.connect(commit)
        self.dashboard.show_top_level_popup("移动作业", custom_content=content)

    def _open_assignment_editor(self, subject, index=None):
        editing = index is not None
        original = dict(self.assignments[subject][index]) if editing else {}
        content = QWidget()
        form = QVBoxLayout(content)
        # 高度动画期间同步更新表单下限，避免外层滚动页挤压上方控件
        form.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        assignment_label = MarkdownLabel("作业内容")
        assignment_label.setObjectName("settingsRowLabel")
        form.addWidget(assignment_label)

        clipboard_scroll = QScrollArea()
        clipboard_scroll.setObjectName("assignmentClipboardScroll")
        clipboard_scroll.setFrameShape(QFrame.Shape.NoFrame)
        clipboard_scroll.setWidgetResizable(True)
        clipboard_scroll.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        clipboard_scroll.setStyleSheet(
            "QScrollArea#assignmentClipboardScroll {"
            "background: transparent; border: none; }"
            "QWidget#assignmentClipboardHost { background: transparent; }"
        )
        clipboard_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        clipboard_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        enable_auto_hide_scrollbars(clipboard_scroll)
        enable_touch_scrolling(clipboard_scroll)
        clipboard_host = QWidget()
        clipboard_host.setObjectName("assignmentClipboardHost")
        clipboard_layout = QHBoxLayout(clipboard_host)
        clipboard_layout.setContentsMargins(0, 0, 0, 0)
        clipboard_scroll.setWidget(clipboard_host)

        text_editor = LongTextEdit(original.get("assignment", ""))
        initial_text = text_editor.toPlainText()
        text_editor.apply_scale(self._scale)
        form.addWidget(text_editor)
        clipboard_row = QHBoxLayout()
        clipboard_row.setContentsMargins(0, 0, 0, 0)
        clipboard_stack = QStackedWidget()
        clipboard_stack.setMinimumWidth(0)
        clipboard_stack.addWidget(clipboard_scroll)
        clipboard_row.addWidget(clipboard_stack, 1, Qt.AlignmentFlag.AlignTop)

        class ExpandedClipboardScroll(QScrollArea):
            def resizeEvent(scroll_self, event):
                super().resizeEvent(event)
                if event.oldSize().width() != event.size().width():
                    QTimer.singleShot(0, update_expanded_height)

        expanded_scroll = ExpandedClipboardScroll()
        expanded_scroll.setFrameShape(QFrame.Shape.NoFrame)
        expanded_scroll.setWidgetResizable(True)
        expanded_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        expanded_scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QWidget#expandedClipboardHost { background: transparent; }"
        )
        enable_auto_hide_scrollbars(expanded_scroll)
        enable_touch_scrolling(expanded_scroll)
        expanded_host = QWidget()
        expanded_host.setObjectName("expandedClipboardHost")
        expanded_layout = FlowLayout(
            expanded_host, alignment=Qt.AlignmentFlag.AlignLeft
        )
        expanded_scroll.setWidget(expanded_host)
        clipboard_stack.addWidget(expanded_scroll)
        expand_button = DashboardColorButton("展开")
        expand_button.apply_scale(self._scale)
        clipboard_row.addWidget(expand_button, 0, Qt.AlignmentFlag.AlignTop)
        form.addLayout(clipboard_row)

        clipboard_state = {"expanded": False, "collapsed_height": 0}
        clipboard_animation = QVariantAnimation(clipboard_stack)
        clipboard_animation.setDuration(180)
        clipboard_animation.setEasingCurve(QEasingCurve.Type.OutCubic)

        def set_clipboard_height(height):
            clipboard_stack.setFixedHeight(height)

        clipboard_animation.valueChanged.connect(set_clipboard_height)

        def finish_clipboard_transition():
            if not clipboard_state["expanded"]:
                clipboard_stack.setCurrentWidget(clipboard_scroll)

        clipboard_animation.finished.connect(finish_clipboard_transition)

        def animate_clipboard_height(height):
            if clipboard_animation.state() == QVariantAnimation.State.Running:
                if clipboard_animation.endValue() == height:
                    return
            clipboard_animation.stop()
            current = clipboard_stack.maximumHeight()
            if current == height:
                finish_clipboard_transition()
                return
            # 重设关键帧时不发布中间值，避免布局短暂跳到旧终点
            clipboard_animation.blockSignals(True)
            clipboard_animation.setCurrentTime(0)
            clipboard_animation.setStartValue(current)
            clipboard_animation.setEndValue(height)
            clipboard_animation.blockSignals(False)
            clipboard_animation.start()

        def update_expanded_height():
            if not clipboard_state["expanded"]:
                return
            height = expanded_layout.heightForWidth(
                expanded_scroll.maximumViewportSize().width()
            )
            expanded_host.setMinimumHeight(height)
            target = max(
                clipboard_state["collapsed_height"],
                min(max(1, height + 2), max(48, round(180 * self._scale))),
            )
            animate_clipboard_height(target)

        def toggle_clipboard_expanded():
            expanded = not clipboard_state["expanded"]
            clipboard_state["expanded"] = expanded
            expand_button.setText("收起" if expanded else "展开")
            if expanded:
                if clipboard_stack.currentWidget() is clipboard_scroll:
                    clipboard_stack.setCurrentWidget(expanded_scroll)
                    expanded_scroll.verticalScrollBar().setValue(0)
                update_expanded_height()
            else:
                animate_clipboard_height(clipboard_state["collapsed_height"])

        expand_button.clicked.connect(toggle_clipboard_expanded)

        def load_clipboard_buttons():
            configured = load_config(CONFIG_FILE).get(
                "assignment_clipboard_buttons", []
            )
            if not isinstance(configured, list):
                return []
            return [
                (index, item) for index, item in enumerate(configured)
                if isinstance(item, dict)
                and isinstance(item.get("display_name"), str)
                and item["display_name"].strip()
                and isinstance(item.get("content"), str)
                and item["content"]
                and item.get("subject", "global") in ("global", subject)
            ]

        def append_clipboard_content(value):
            cursor = text_editor.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            cursor.insertText(value)
            text_editor.setTextCursor(cursor)
            text_editor.setFocus()

        def open_clipboard_button_editor(button_index=None, initial=None):
            initial = initial or {}
            page = QWidget()
            page_layout = QVBoxLayout(page)
            name_label = MarkdownLabel("显示名称")
            name_label.setObjectName("settingsRowLabel")
            page_layout.addWidget(name_label)
            name_input = SettingsLineEdit(initial.get("display_name", ""))
            name_input.apply_scale(self._scale)
            name_input.setMaxLength(20)
            page_layout.addWidget(name_input)
            subject_label = MarkdownLabel("科目")
            subject_label.setObjectName("settingsRowLabel")
            page_layout.addWidget(subject_label)
            subject_input = SettingsComboBox()
            subject_input.apply_scale(self._scale)
            subject_input.addItem("全局", "global")
            for option_subject in self._assignment_subjects:
                subject_input.addItem(
                    ASSIGNMENT_SUBJECT_NAMES.get(option_subject, option_subject),
                    option_subject,
                )
            initial_subject = initial.get(
                "subject", subject if button_index is None else "global"
            )
            subject_position = subject_input.findData(initial_subject)
            subject_input.setCurrentIndex(
                subject_position if subject_position >= 0 else 0
            )
            page_layout.addWidget(subject_input)
            content_label = MarkdownLabel("内容")
            content_label.setObjectName("settingsRowLabel")
            page_layout.addWidget(content_label)
            content_input = LongTextEdit(initial.get("content", ""))
            content_input.apply_scale(self._scale)
            page_layout.addWidget(content_input, 1)
            page_buttons = QHBoxLayout()
            cancel_button = DashboardColorButton("取消")
            cancel_button.clicked.connect(self.dashboard.close_popup_page)
            page_buttons.addWidget(cancel_button)
            add_button = DashboardColorButton(
                "保存" if button_index is not None else "添加", ACCENT
            )
            page_buttons.addWidget(add_button)
            page_buttons.addStretch(1)
            page_layout.addLayout(page_buttons)

            def save_clipboard_button():
                display_name = name_input.text().strip()
                value = content_input.toPlainText()
                if not display_name:
                    self.dashboard.show_message_popup(
                        "输入无效", "显示名称不能为空"
                    )
                    name_input.setFocus()
                    return
                if len(display_name) > 20:
                    self.dashboard.show_message_popup(
                        "输入无效", "显示名称最多 20 个字符"
                    )
                    name_input.setFocus()
                    return
                if not value:
                    self.dashboard.show_message_popup(
                        "输入无效", "内容不能为空"
                    )
                    content_input.setFocus()
                    return
                config = load_config(CONFIG_FILE)
                buttons = config.get("assignment_clipboard_buttons", [])
                if not isinstance(buttons, list):
                    buttons = []
                updated = {
                    "display_name": display_name,
                    "content": value,
                    "subject": subject_input.currentData(),
                }
                if button_index is None:
                    buttons.append(updated)
                elif 0 <= button_index < len(buttons):
                    buttons[button_index] = updated
                else:
                    self.dashboard.show_message_popup(
                        "保存失败", "快捷按钮已不存在"
                    )
                    return
                config["assignment_clipboard_buttons"] = buttons
                try:
                    save_config(CONFIG_FILE, config)
                except (OSError, TypeError, ValueError) as error:
                    self.dashboard.show_message_popup("保存失败", str(error))
                    return
                self.dashboard.close_popup_page()
                refresh_clipboard_buttons()

            add_button.clicked.connect(save_clipboard_button)
            self.dashboard.show_top_level_popup(
                "变更快捷内容" if button_index is not None else "添加快捷内容",
                custom_content=page,
            )

        def delete_clipboard_button(button_index):
            config = load_config(CONFIG_FILE)
            buttons = config.get("assignment_clipboard_buttons", [])
            if not isinstance(buttons, list) or not 0 <= button_index < len(buttons):
                return
            del buttons[button_index]
            config["assignment_clipboard_buttons"] = buttons
            try:
                save_config(CONFIG_FILE, config)
            except (OSError, TypeError, ValueError) as error:
                self.dashboard.show_message_popup("删除失败", str(error))
                return
            refresh_clipboard_buttons()

        def show_clipboard_button_menu(button, button_index, item):
            menu = self.dashboard._new_action_menu()
            menu.addAction("删除").triggered.connect(
                lambda _checked=False: delete_clipboard_button(button_index)
            )
            menu.addAction("变更").triggered.connect(
                lambda _checked=False:
                open_clipboard_button_editor(button_index, item)
            )
            self.dashboard._popup_action_menu(menu, button, align_left=True)

        clipboard_button_widgets = []
        clipboard_add_buttons = []

        def create_clipboard_button(layout):
            button = DashboardColorButton("")
            button.apply_scale(self._scale)
            button.setFixedHeight(button.sizeHint().height())
            button.clicked.connect(
                lambda _checked=False, target=button:
                append_clipboard_content(
                    target.property("clipboardContent") or ""
                )
            )
            button.setContextMenuPolicy(
                Qt.ContextMenuPolicy.CustomContextMenu
            )

            def open_menu(_position, target=button):
                config = load_config(CONFIG_FILE)
                configured = config.get("assignment_clipboard_buttons", [])
                index = target.property("clipboardIndex")
                if (isinstance(configured, list) and isinstance(index, int)
                        and 0 <= index < len(configured)
                        and isinstance(configured[index], dict)):
                    show_clipboard_button_menu(
                        target, index, configured[index]
                    )

            button.customContextMenuRequested.connect(open_menu)
            if clipboard_add_buttons:
                if layout is clipboard_layout:
                    layout.insertWidget(
                        layout.indexOf(clipboard_add_buttons[0]), button
                    )
                else:
                    layout.removeWidget(clipboard_add_buttons[1])
                    layout.addWidget(button)
                    layout.addWidget(clipboard_add_buttons[1])
            else:
                layout.addWidget(button)
            return button

        def refresh_clipboard_buttons():
            visible_buttons = load_clipboard_buttons()
            while len(clipboard_button_widgets) > len(visible_buttons):
                buttons = clipboard_button_widgets.pop()
                for layout, button in zip(
                    (clipboard_layout, expanded_layout), buttons
                ):
                    layout.removeWidget(button)
                    button.hide()
                    button.deleteLater()
            while len(clipboard_button_widgets) < len(visible_buttons):
                clipboard_button_widgets.append((
                    create_clipboard_button(clipboard_layout),
                    create_clipboard_button(expanded_layout),
                ))

            total_width = 0
            button_heights = []
            for position, (button_index, item) in enumerate(visible_buttons):
                buttons = clipboard_button_widgets[position]
                for button in buttons:
                    if button.text() != item["display_name"]:
                        button.setText(item["display_name"])
                        button.setFixedWidth(
                            button.fontMetrics().horizontalAdvance(button.text())
                            + round(20 * self._scale)
                        )
                    if button.property("clipboardIndex") != button_index:
                        button.setProperty("clipboardIndex", button_index)
                    if button.property("clipboardContent") != item["content"]:
                        button.setProperty("clipboardContent", item["content"])
                button_heights.append(buttons[0].height())
                total_width += buttons[0].width()

            if not clipboard_add_buttons:
                for layout in (clipboard_layout, expanded_layout):
                    add_button = DashboardColorButton("+", ACCENT)
                    add_button.apply_scale(self._scale)
                    add_height = add_button.sizeHint().height()
                    add_button.setFixedSize(
                        max(round(36 * self._scale), add_button.sizeHint().width()),
                        add_height,
                    )
                    add_button.clicked.connect(
                        lambda _checked=False: open_clipboard_button_editor()
                    )
                    layout.addWidget(add_button)
                    clipboard_add_buttons.append(add_button)
                clipboard_layout.addStretch(1)
                clipboard_layout.setSpacing(
                    max(1, round(clipboard_add_buttons[0].fontMetrics().height() * 0.6))
                )
                expanded_layout.setSpacing(clipboard_layout.spacing())
            for add_button in clipboard_add_buttons:
                button_heights.append(add_button.height())
                total_width += add_button.width()
            item_count = len(visible_buttons) + 1
            if item_count > 1:
                total_width += clipboard_layout.spacing() * (item_count - 1)
            clipboard_host.setMinimumWidth(total_width)
            row_height = max(button_heights)
            clipboard_host.setFixedHeight(row_height)
            clipboard_state["collapsed_height"] = row_height + max(
                4, round(8 * self._scale)
            )
            if not clipboard_state["expanded"]:
                set_clipboard_height(clipboard_state["collapsed_height"])
            QTimer.singleShot(0, update_expanded_height)

        refresh_clipboard_buttons()

        properties = QHBoxLayout()
        hide = SettingsSwitch("隐藏", show_state_text=False)
        hide.apply_scale(self._scale)
        hide.setChecked(original.get("hide", False))
        ignore_prefix_value = bool(original.get("ignore_prefix", False))
        ignore_suffix_value = bool(original.get("ignore_suffix", False))
        secondary = SettingsSwitch("次要作业", show_state_text=False)
        secondary.apply_scale(self._scale)
        secondary.setChecked(original.get("secondary", False))
        properties.addWidget(hide)
        properties.addSpacing(round(20 * self._scale))
        properties.addWidget(secondary)
        properties.addStretch(1)

        advanced_options = DashboardColorButton("拓展选项")
        advanced_options.apply_scale(self._scale)
        properties.addWidget(advanced_options, 0, Qt.AlignmentFlag.AlignRight)
        form.addLayout(properties)

        def open_advanced_options():
            page = QWidget()
            layout = QVBoxLayout(page)
            prefix_control = SettingsSwitch(
                "忽略前缀", show_state_text=False
            )
            prefix_control.apply_scale(self._scale)
            prefix_control.setChecked(ignore_prefix_value)
            prefix_control.toggled.connect(
                lambda checked: state.update(ignore_prefix=checked)
            )
            suffix_control = SettingsSwitch(
                "忽略后缀", show_state_text=False
            )
            suffix_control.apply_scale(self._scale)
            suffix_control.setChecked(ignore_suffix_value)
            suffix_control.toggled.connect(
                lambda checked: state.update(ignore_suffix=checked)
            )
            layout.addWidget(prefix_control)
            layout.addWidget(suffix_control)
            layout.addStretch(1)
            self.dashboard.show_top_level_popup(
                ("更改作业" if editing else "添加作业") + " - 拓展选项",
                custom_content=page,
            )

        state = {
            "ignore_prefix": ignore_prefix_value,
            "ignore_suffix": ignore_suffix_value,
        }
        advanced_options.clicked.connect(open_advanced_options)

        schedule_box = QGroupBox("计划")
        schedule_layout = self._new_form_layout()
        schedule_box.setLayout(schedule_layout)
        schedule_type = SettingsComboBox()
        schedule_type.apply_scale(self._scale)
        schedule_type.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        schedule_type.addItem("无计划", "none")
        schedule_type.addItem("每周", "weekly")
        schedule_type.addItem("日期区间", "date_time")
        current_schedule = original.get("schedule")
        if current_schedule:
            schedule_type.setCurrentIndex(
                1 if current_schedule.get("type") == "weekly" else 2
            )
        self._add_form_row(schedule_layout, "计划类型", schedule_type)
        weekday_host = QWidget()
        weekday_layout = QHBoxLayout(weekday_host)
        weekday_layout.setContentsMargins(0, 0, 0, 0)
        weekday_checks = {}
        schedule_layout.addRow(weekday_host)
        selected_days = set(
            current_schedule.get("weekdays", [])
            if current_schedule and current_schedule.get("type") == "weekly"
            else []
        )
        for name, day in WEEKDAYS:
            check = SettingsSwitch(name, show_state_text=False)
            check.apply_scale(self._scale)
            check.setChecked(day in selected_days)
            weekday_checks[day] = check
            weekday_layout.addWidget(check)
        range_start = SettingsLineEdit(
            current_schedule.get("start", "").replace("T", " ")
            if current_schedule and current_schedule.get("type") == "date_time"
            else ""
        )
        range_end = SettingsLineEdit(
            current_schedule.get("end", "").replace("T", " ")
            if current_schedule and current_schedule.get("type") == "date_time"
            else ""
        )
        for field in (range_start, range_end):
            field.apply_scale(self._scale)
            field.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
            )
            field.setMinimumWidth(0)
        range_start_label = self._add_form_row(
            schedule_layout, "起始时间", range_start
        )
        range_end_label = self._add_form_row(
            schedule_layout, "结束时间", range_end
        )
        form.addWidget(schedule_box)

        date_format_hint = MarkdownLabel("必要格式：YYYY-MM-DD HH:MM")

        def update_schedule_controls():
            kind = schedule_type.currentData()
            is_weekly = kind == "weekly"
            is_date_time = kind == "date_time"
            weekday_host.setVisible(is_weekly)
            range_start.setVisible(is_date_time)
            range_start_label.setVisible(is_date_time)
            range_end.setVisible(is_date_time)
            range_end_label.setVisible(is_date_time)
            date_format_hint.setVisible(is_date_time)
            hide.setEnabled(kind == "none")

        schedule_type.currentIndexChanged.connect(update_schedule_controls)
        update_schedule_controls()
        form.addWidget(date_format_hint)
        buttons = QHBoxLayout()
        cancel = DashboardColorButton("取消")
        cancel.clicked.connect(self.dashboard.close_popup_page)
        buttons.addWidget(cancel)
        save = DashboardColorButton("确定", ACCENT)
        buttons.addWidget(save)
        buttons.addStretch(1)
        form.addLayout(buttons)
        form.addStretch(1)

        def commit():
            text = text_editor.toPlainText()
            if editing and text == initial_text:
                text = original["assignment"]
            else:
                text = text.strip()
            if not text:
                self.dashboard.show_message_popup(
                    "输入无效", "作业内容不能为空"
                )
                text_editor.setFocus()
                return
            try:
                schedule = None
                kind = schedule_type.currentData()
                if kind == "weekly":
                    schedule = normalize_schedule({
                        "type": "weekly",
                        "weekdays": [
                            day for day, control in weekday_checks.items()
                            if control.isChecked()
                        ],
                        "all_day": True,
                    })
                elif kind == "date_time":
                    values = {}
                    for field, control in (
                        ("start", range_start), ("end", range_end)
                    ):
                        value = control.text().strip()
                        if value:
                            values[field] = datetime.strptime(
                                value, "%Y-%m-%d %H:%M"
                            ).isoformat(timespec="minutes")
                    schedule = normalize_schedule({
                        "type": "date_time", **values
                    })
            except ValueError as error:
                self.dashboard.show_message_popup("计划无效", str(error))
                return
            changed = dict(original)
            now = datetime.now().isoformat(timespec="seconds")
            changed.update({
                "assignment": text,
                "hide": (
                    not schedule_is_active(schedule)
                    if schedule is not None else hide.isChecked()
                ),
                "ignore_prefix": state["ignore_prefix"],
                "ignore_suffix": state["ignore_suffix"],
                "secondary": secondary.isChecked(),
                "date_modified": now,
            })
            if schedule is None:
                changed.pop("schedule", None)
            else:
                changed["schedule"] = schedule
            if editing:
                self.assignments[subject][index] = changed
            else:
                self.assignments.setdefault(subject, []).append(changed)
            if self._persist_assignments():
                self._refresh_assignment_views({subject})
                self.dashboard.close_popup_page()

        save.clicked.connect(commit)
        self.dashboard.show_top_level_popup(
            "更改作业" if editing else "添加作业",
            custom_content=content,
        )

    def global_search_entries(self):
        return [
            {
                "title": title,
                "description": description,
                "glyph": glyph,
                "target": ("assignment", index, None),
            }
            for index, (title, description, glyph) in enumerate(
                (("概述", "按科目浏览所有作业", "\uE80F"),)
                + tuple(
                    (
                        ASSIGNMENT_SUBJECT_NAMES.get(subject, subject),
                        "管理该科目的作业",
                        ASSIGNMENT_SUBJECT_GLYPHS.get(subject, "\uE8D6"),
                    )
                    for subject in self._assignment_subjects
                )
            )
        ]
