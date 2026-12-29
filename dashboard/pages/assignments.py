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
import re
from datetime import datetime
from itertools import count

from PySide6.QtCore import QEasingCurve, QSize, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLayout,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from assignment_schedule import WEEKDAYS, assignment_is_visible, normalize_schedule, schedule_snapshot
from config import (
    data_directory,
    load_assignment_data,
    load_config,
    marker_hidden,
    save_assignment_data,
    save_config,
)
from inline_markdown import toggle_inline_style
from dashboard.widgets.text import MarkdownLabel
from dashboard.builtin_pages import _load_dashboard_entries
from dashboard.constants import (
    ACCENT,
    assignment_subjects,
)
from dashboard.page_base import DashboardPage
from dashboard.page_layout import build_page_content, build_standard_dashboard_footer, build_standard_popup_footer
from dashboard.resources import APPLICATION_DIR, CONFIG_FILE
from dashboard.widgets.inputs import (
    DashboardColorButton,
    LongTextEdit,
    SettingsComboBox,
    SettingsLineEdit,
    SettingsSwitch,
    SettingsTimeEdit,
)
from dashboard.widgets.layouts import FlowLayout
from dashboard.widgets.lists import DashboardSchemaList
from dashboard.widgets.painting import make_icon
from dashboard.widgets.scrolling import (
    enable_auto_hide_scrollbars,
    enable_touch_scrolling,
)
from dashboard.page_renderer import DashboardComponents


def _dictionary_fields(value):
    pattern = r"%\(([^%\n]+)\)%|%input:([^%\n]+)%|%choose:([^%:\n]+):\(([^%\n]+)\)%"
    for match in re.finditer(pattern, value):
        choices = match.group(1) or match.group(4)
        options = None
        if choices:
            options = [part.split(":", 1) for part in choices.split("|")]
            if any(len(part) != 2 or not part[0] for part in options):
                continue
        yield match, options


class DashboardAssignmentPage(DashboardPage):
    """Subject-based assignment editor embedded in the modern dashboard."""

    SIDEBAR_GROUP_LABEL = "编辑"

    def __init__(self, dashboard, *, initial_category=None):
        self.assignments = self._load_assignments()
        self._saved_assignments = copy.deepcopy(self.assignments)
        self._undo_history = []
        self._redo_history = []
        self._assignment_lists = {}
        self._pending_assignment_views = set()
        self._recent_subjects = []
        self._subject_view_state = {}
        self._assignment_cards_scale = dashboard._scale
        config = load_config(CONFIG_FILE)
        subjects = assignment_subjects(config, self.assignments)
        self._subject_names = {item["key"]: item["name"] for item in subjects}
        self._assignment_subjects = list(self._subject_names)
        self._subject_offset = int(not subjects or bool(config["assignment_overview"]))
        overview = (
            {
                "display_name": "概述" if subjects else "暂无科目",
                "content": "按科目管理全部作业",
                "glyph": "\uE74C",
                "id": "overview",
                "builder": "_build_assignment_category",
            },
        )
        self.CATEGORY_DEFINITIONS = overview[:self._subject_offset] + tuple(
            {
                "display_name": item["name"],
                "content": f"管理{item['name']}的作业",
                "glyph": item["icon"],
                "id": f"subject:{item['key']}",
                "builder": "_build_assignment_category",
            }
            for item in subjects
        )
        super().__init__(dashboard, initial_category=initial_category)
        self.group_label.setText(self.SIDEBAR_GROUP_LABEL)
        self.search.setPlaceholderText("查找项目和功能")
        self._visibility_timer = QTimer(self)
        self._visibility_timer.setSingleShot(True)
        self._visibility_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._visibility_timer.timeout.connect(lambda: self._refresh_assignment_views(()))
        self._track_visibility()

    def _build_footer(self, layout):
        entries = _load_dashboard_entries("assignment/footer.json", {
            "undo": self._undo_assignment,
            "redo": self._redo_assignment,
        })
        footer, widgets = build_standard_dashboard_footer(self, entries)
        layout.addWidget(footer)
        self.status = widgets["status"]
        self._history_buttons = (widgets["undo"], widgets["redo"])
        self._additional_footer_buttons.extend(self._history_buttons)
        self._update_history_buttons()

    def _update_history_buttons(self):
        self._history_buttons[0].setEnabled(bool(self._undo_history))
        self._history_buttons[1].setEnabled(bool(self._redo_history))

    def _check_assignment_history(self):
        try:
            current = self._load_assignments()
        except (OSError, TypeError, ValueError) as error:
            self.dashboard.show_message_popup("读取作业失败", str(error))
            self.assignments = copy.deepcopy(self._saved_assignments)
            self._refresh_assignment_views()
            return False
        if current == self._saved_assignments:
            return True
        self.assignments = current
        self._saved_assignments = copy.deepcopy(current)
        self._undo_history.clear()
        self._redo_history.clear()
        self._update_history_buttons()
        self._refresh_assignment_views()
        self.status.setText("作业已从外部更新")
        self.dashboard.show_message_popup("作业已更改", "作业已从外部更新，操作历史已清除")
        return False

    def _restore_assignment_history(self, source, destination):
        if not source or not self._check_assignment_history():
            return
        previous = copy.deepcopy(self._saved_assignments)
        self.assignments = copy.deepcopy(source[-1])
        if self._persist_assignments(record_history=False, check_external=False):
            source.pop()
            destination.append(previous)
            self._update_history_buttons()
            self._refresh_assignment_views()

    def _undo_assignment(self):
        self._restore_assignment_history(self._undo_history, self._redo_history)

    def _redo_assignment(self):
        self._restore_assignment_history(self._redo_history, self._undo_history)

    @staticmethod
    def _load_assignments():
        raw_data = load_assignment_data(
            data_directory(APPLICATION_DIR) / "assignment.json"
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
        # 在切换前补齐隐藏列表的最新内容，让首次测量使用正确高度
        for key in tuple(self._pending_assignment_views):
            if key[0] == index:
                self._assignment_lists[key].set_data(self._assignment_card_data(key[1]))
                self._pending_assignment_views.remove(key)
        super()._select_category(index, record)
        if index < self._subject_offset:
            return
        if index in self._recent_subjects:
            self._recent_subjects.remove(index)
        self._recent_subjects.append(index)
        # The overview retains every subject. Bound duplicate, inactive views.
        if len(self._recent_subjects) > 3:
            expired = self._recent_subjects.pop(0)
            subject = self._assignment_subjects[expired - self._subject_offset]
            view = self._assignment_lists.pop((expired, subject))
            self._pending_assignment_views.discard((expired, subject))
            self._subject_view_state[subject] = view.view_state()
            title, description, old = self._categories[expired]
            self.category_stack.insertWidget(expired, QWidget())
            self.category_stack.removeWidget(old)
            self._categories[expired] = (title, description, None)
            old.deleteLater()

    def _build_assignment_category(self):
        index = self._current_category_index
        subject = None if index < self._subject_offset else self._assignment_subjects[index - self._subject_offset]
        host = QWidget()
        host_layout = QVBoxLayout(host)
        host_layout.setContentsMargins(0, 0, 0, 0)
        host_layout.setSpacing(round(8 * self._scale))
        if subject is None:
            if not self._assignment_subjects:
                host_layout.addWidget(MarkdownLabel("请在设置的“编辑”分类中添加科目"))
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
                self._remove_assignment(subject, row)
            else:
                self._show_remove_assignment_menu(button, subject, row)

        def reorder_assignments(_records, order):
            entries = self.assignments.get(subject, [])
            if sorted(order) != list(range(len(entries))):
                return
            self.assignments[subject] = [entries[index] for index in order]
            if self._persist_assignments():
                self._refresh_assignment_views({subject}, updated=assignment_list)

        def scheduled_hidden():
            now = datetime.now()
            return any(
                entry.get("schedule") is not None
                and not assignment_is_visible(entry, now)
                for entry in self.assignments.get(subject, [])
            )

        def remove_hidden_label(_record):
            name = self._subject_names[subject]
            if scheduled_hidden():
                return f"移除“{name}”中所有隐藏的作业"
            return f"移除“{name}”的所有隐藏项目"

        def remove_hidden_menu(_record):
            confirm_icon = "\uE73E"
            if scheduled_hidden():
                return [
                    {"label": "\u00a0\u00a0没有计划且被隐藏的作业", "icon": confirm_icon,
                     "callback": lambda rec, idx: self._remove_hidden_assignments(subject, False)},
                    {"label": "\u00a0\u00a0所有被隐藏的作业", "icon": confirm_icon,
                     "callback": lambda rec, idx: self._remove_hidden_assignments(subject, True)},
                ]
            return [
                {"label": "\u00a0\u00a0确认移除", "icon": confirm_icon,
                 "callback": lambda rec, idx: self._remove_hidden_assignments(subject, False)},
            ]

        entries = _load_dashboard_entries("assignment/subject_list.json", {
            "reorder_assignments": reorder_assignments,
            "can_remove_hidden": lambda record: not assignment_is_visible(record),
            "remove_hidden_label": remove_hidden_label,
            "remove_hidden_menu": remove_hidden_menu,
            "add_assignment": lambda _checked=False, key=subject: self._open_assignment_editor(key),
            "edit_assignment": edit_assignment,
            "visibility_label": lambda record: '隐藏' if assignment_is_visible(record) else '显示',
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
                "label": self._subject_names[subject],
            })
        components = DashboardComponents()
        build_page_content(layout, entries, self, components=components)
        assignment_list = components["assignments"]
        if not heading and subject in self._subject_view_state:
            assignment_list.restore_view_state(self._subject_view_state.pop(subject))
        self._assignment_lists[(category_index, subject)] = assignment_list

    def _assignment_card_data(self, subject):
        now = datetime.now()
        data = []
        for assignment in self.assignments.get(subject, []):
            details = []
            if not assignment_is_visible(assignment, now):
                details.append("已隐藏")
            if assignment.get("secondary", False):
                details.append("次要作业")
            if assignment.get("schedule") is not None:
                details.append("由计划控制")
            record = dict(assignment)
            # 仅用于当前编辑会话，插入、删除和排序不改变其余作业的卡片标识
            record["_dashboard_key"] = id(assignment)
            record["_dashboard_status"] = " ".join(details)
            data.append(record)
        return data

    def _track_visibility(self):
        self._schedule_states, delay = schedule_snapshot([self.assignments], datetime.now())
        if delay is None:
            self._visibility_timer.stop()
        else:
            self._visibility_timer.start(delay)

    def _refresh_assignment_views(self, subjects=None, *, updated=None):
        previous = self._schedule_states
        self._track_visibility()
        if subjects is not None:
            subjects = set(subjects)
            # 编辑其他科目时也可能恰好跨过计划边界
            subjects.update(key[0] for key, active in self._schedule_states.items()
                            if previous.get(key) != active)
            if not subjects:
                return
        current = self.category_stack.currentIndex()
        changed = False
        for key, assignment_list in self._assignment_lists.items():
            category, subject = key
            if assignment_list is updated or (subjects is not None and subject not in subjects):
                continue
            if category != current:
                self._pending_assignment_views.add(key)
                continue
            assignment_list.set_data(self._assignment_card_data(subject))
            changed = True
        if changed:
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

    def _persist_assignments(self, *, record_history=True, check_external=True):
        if check_external and not self._check_assignment_history():
            return False
        path = data_directory(APPLICATION_DIR) / "assignment.json"
        try:
            save_assignment_data(path, self.assignments)
        except (OSError, TypeError, ValueError) as error:
            self.dashboard.show_message_popup("保存作业失败", str(error))
            self.assignments = copy.deepcopy(self._saved_assignments)
            self._refresh_assignment_views()
            return False
        if record_history and self.assignments != self._saved_assignments:
            self._undo_history.append(self._saved_assignments)
            del self._undo_history[:-100]
            self._redo_history.clear()
        self._saved_assignments = copy.deepcopy(self.assignments)
        self._update_history_buttons()
        self.status.setText("作业已保存")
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
        DashboardSchemaList.remove_item(self.assignments[subject], index)
        if self._persist_assignments():
            self._refresh_assignment_views({subject})

    def _remove_hidden_assignments(self, subject, include_scheduled):
        now = datetime.now()
        entries = self.assignments.get(subject, [])
        kept = [
            entry for entry in entries
            if assignment_is_visible(entry, now)
            or (not include_scheduled and entry.get("schedule") is not None)
        ]
        if len(kept) == len(entries):
            return
        self.assignments[subject] = kept
        if self._persist_assignments():
            self._refresh_assignment_views({subject})

    def _copy_assignment(self, subject, index):
        duplicate = copy.deepcopy(self.assignments[subject][index])
        duplicate["date_modified"] = datetime.now().isoformat(timespec="seconds")
        DashboardSchemaList.add_item(self.assignments[subject], duplicate)
        if self._persist_assignments():
            self._refresh_assignment_views({subject})

    def _move_assignment(self, subject, index):
        targets = [key for key in self._assignment_subjects if key != subject]
        if not targets:
            self.dashboard.show_message_popup("无法移动", "没有其他科目可供移动")
            return
        selector = SettingsComboBox()
        selector.apply_scale(self._scale)
        selector.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        for key in targets:
            selector.addItem(self._subject_names[key], key)

        def commit():
            target = selector.currentData()
            self.dashboard.close_popup_page()
            if target is None or target == subject:
                return
            moved = DashboardSchemaList.remove_item(self.assignments[subject], index)
            moved["date_modified"] = datetime.now().isoformat(timespec="seconds")
            DashboardSchemaList.add_item(self.assignments.setdefault(target, []), moved)
            if self._persist_assignments():
                self._refresh_assignment_views({subject, target})

        self.dashboard.show_top_level_popup("移动作业", entries=[
            {"type": "item", "label": "移动到科目", "control": selector, "full_width": True},
            {"type": "actions", "footer": True, "buttons": [
                {"label": "取消", "callback": self.dashboard.close_popup_page},
                {"label": "确定", "color": ACCENT, "callback": commit},
            ]},
        ])

    def _open_assignment_editor(self, subject, index=None):
        editing = index is not None
        original = dict(self.assignments[subject][index]) if editing else {}
        content = QWidget()
        form = QVBoxLayout(content)
        # 高度动画期间同步更新表单下限，避免外层滚动页挤压上方控件
        form.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)

        dictionary_scroll = QScrollArea()
        dictionary_scroll.setObjectName("assignmentDictionaryScroll")
        dictionary_scroll.setFrameShape(QFrame.Shape.NoFrame)
        dictionary_scroll.setWidgetResizable(True)
        dictionary_scroll.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        dictionary_scroll.setStyleSheet(
            "QScrollArea#assignmentDictionaryScroll {"
            "background: transparent; border: none; }"
            "QWidget#assignmentDictionaryHost { background: transparent; }"
        )
        dictionary_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        dictionary_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        enable_auto_hide_scrollbars(dictionary_scroll)
        enable_touch_scrolling(dictionary_scroll)
        dictionary_host = QWidget()
        dictionary_host.setObjectName("assignmentDictionaryHost")
        dictionary_layout = QHBoxLayout(dictionary_host)
        dictionary_layout.setContentsMargins(0, 0, 0, 0)
        dictionary_scroll.setWidget(dictionary_host)

        class AssignmentTextEdit(LongTextEdit):
            def __init__(editor_self, text):
                super().__init__(text)
                editor_self.has_input_position = False
                editor_self.textChanged.connect(editor_self._remember_input_position)

            def _remember_input_position(editor_self):
                editor_self.has_input_position = True

            def mousePressEvent(editor_self, event):
                editor_self.has_input_position = True
                super().mousePressEvent(event)

            def keyPressEvent(editor_self, event):
                editor_self.has_input_position = True
                super().keyPressEvent(event)

        text_editor = AssignmentTextEdit(original.get("assignment", ""))
        initial_text = text_editor.toPlainText()
        text_editor.apply_scale(self._scale)
        format_row = QHBoxLayout()
        format_row.setContentsMargins(0, 0, 0, 0)
        format_row.setSpacing(max(4, round(6 * self._scale)))
        format_buttons = []
        for label, glyph, marker in (
            ("粗体", "\uE8DD", "**"),
            ("斜体", "\uE8DB", "*"),
            ("删除线", "\uEDE0", "~~"),
            ("下划线", "\uE8DC", "++"),
        ):
            button = DashboardColorButton("", customizable_color=False)
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.apply_scale(self._scale)
            button_size = max(28, round(34 * self._scale))
            icon_size = max(14, round(17 * self._scale))
            button.setFixedSize(button_size, button_size)
            button.setIcon(make_icon(glyph, "#25252a", icon_size))
            button.setIconSize(QSize(icon_size, icon_size))
            format_buttons.append(button)

            def apply_format(marker=marker):
                cursor = text_editor.textCursor()
                if not cursor.hasSelection():
                    return
                # Qt 光标以 UTF-16 计数，只重写选区涉及的完整行
                start, end = cursor.selectionStart(), cursor.selectionEnd()
                cursor.setPosition(start)
                cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
                base = cursor.position()
                cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
                cursor.movePosition(
                    QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor
                )
                source = cursor.selectedText().replace("\u2029", "\n")
                encoded = source.encode("utf-16-le")
                result, left, right = toggle_inline_style(
                    source,
                    len(encoded[:2 * (start - base)].decode("utf-16-le")),
                    len(encoded[:2 * (end - base)].decode("utf-16-le")),
                    marker,
                )
                if result == source:
                    return
                cursor.insertText(result)
                cursor.setPosition(base + len(result[:left].encode("utf-16-le")) // 2)
                cursor.setPosition(
                    base + len(result[:right].encode("utf-16-le")) // 2,
                    QTextCursor.MoveMode.KeepAnchor,
                )
                text_editor.setTextCursor(cursor)

            button.clicked.connect(
                lambda _checked=False, apply=apply_format: apply()
            )
            format_row.addWidget(button)

        def update_format_buttons():
            enabled = text_editor.textCursor().hasSelection()
            for button in format_buttons:
                button.setEnabled(enabled)

        text_editor.cursorPositionChanged.connect(update_format_buttons)
        text_editor.selectionChanged.connect(update_format_buttons)
        text_editor.textChanged.connect(update_format_buttons)
        update_format_buttons()
        format_row.addStretch(1)
        form.addLayout(format_row)
        form.addWidget(text_editor)
        dictionary_row = QHBoxLayout()
        dictionary_row.setContentsMargins(0, 0, 0, 0)
        dictionary_stack = QStackedWidget()
        dictionary_stack.setMinimumWidth(0)
        dictionary_stack.addWidget(dictionary_scroll)
        dictionary_row.addWidget(dictionary_stack, 1, Qt.AlignmentFlag.AlignTop)

        class ExpandedDictionaryScroll(QScrollArea):
            def resizeEvent(scroll_self, event):
                super().resizeEvent(event)
                if event.oldSize().width() != event.size().width():
                    QTimer.singleShot(0, update_expanded_height)

        expanded_scroll = ExpandedDictionaryScroll()
        expanded_scroll.setFrameShape(QFrame.Shape.NoFrame)
        expanded_scroll.setWidgetResizable(True)
        expanded_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        expanded_scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QWidget#expandedDictionaryHost { background: transparent; }"
        )
        enable_auto_hide_scrollbars(expanded_scroll)
        enable_touch_scrolling(expanded_scroll)
        expanded_host = QWidget()
        expanded_host.setObjectName("expandedDictionaryHost")
        expanded_layout = FlowLayout(
            expanded_host, alignment=Qt.AlignmentFlag.AlignLeft
        )
        expanded_scroll.setWidget(expanded_host)
        dictionary_stack.addWidget(expanded_scroll)
        expand_button = DashboardColorButton("展开")
        expand_button.apply_scale(self._scale)
        dictionary_row.addWidget(expand_button, 0, Qt.AlignmentFlag.AlignTop)
        form.addLayout(dictionary_row)

        dictionary_state = {"expanded": False, "collapsed_height": 0}
        dictionary_animation = QVariantAnimation(dictionary_stack)
        dictionary_animation.setDuration(180)
        dictionary_animation.setEasingCurve(QEasingCurve.Type.OutCubic)

        def set_dictionary_height(height):
            dictionary_stack.setFixedHeight(height)

        dictionary_animation.valueChanged.connect(set_dictionary_height)

        def finish_dictionary_transition():
            if not dictionary_state["expanded"]:
                dictionary_stack.setCurrentWidget(dictionary_scroll)

        dictionary_animation.finished.connect(finish_dictionary_transition)

        def animate_dictionary_height(height):
            if dictionary_animation.state() == QVariantAnimation.State.Running:
                if dictionary_animation.endValue() == height:
                    return
            dictionary_animation.stop()
            current = dictionary_stack.maximumHeight()
            if current == height:
                finish_dictionary_transition()
                return
            # 重设关键帧时不发布中间值，避免布局短暂跳到旧终点
            dictionary_animation.blockSignals(True)
            dictionary_animation.setCurrentTime(0)
            dictionary_animation.setStartValue(current)
            dictionary_animation.setEndValue(height)
            dictionary_animation.blockSignals(False)
            dictionary_animation.start()

        def update_expanded_height():
            if not dictionary_state["expanded"]:
                return
            height = expanded_layout.heightForWidth(
                expanded_scroll.maximumViewportSize().width()
            )
            expanded_host.setMinimumHeight(height)
            target = max(
                dictionary_state["collapsed_height"],
                min(max(1, height + 2), max(48, round(180 * self._scale))),
            )
            animate_dictionary_height(target)

        def toggle_dictionary_expanded():
            expanded = not dictionary_state["expanded"]
            dictionary_state["expanded"] = expanded
            expand_button.setText("收起" if expanded else "展开")
            if expanded:
                if dictionary_stack.currentWidget() is dictionary_scroll:
                    dictionary_stack.setCurrentWidget(expanded_scroll)
                    expanded_scroll.verticalScrollBar().setValue(0)
                update_expanded_height()
            else:
                animate_dictionary_height(dictionary_state["collapsed_height"])

        expand_button.clicked.connect(toggle_dictionary_expanded)

        def load_dictionary_buttons():
            configured = load_config(CONFIG_FILE).get(
                "assignment_dictionary_buttons", []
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

        def append_dictionary_content(value):
            cursor = text_editor.textCursor()
            if not text_editor.has_input_position:
                cursor.movePosition(QTextCursor.MoveOperation.End)
            fields = list(_dictionary_fields(value))
            def insert(result):
                cursor.insertText(result)
                text_editor.setTextCursor(cursor)
                text_editor.setFocus()
            if not fields:
                insert(value)
                return
            preview_entry = {"type": "text", "text": ""}
            entries = [{"type": "title", "label": "预览"}, preview_entry]
            controls = []
            for match, options in fields:
                if options is None:
                    label = match.group(2)
                    control = SettingsLineEdit("")
                    control.apply_scale(self._scale)
                    control.setPlaceholderText(match.group(2))
                else:
                    label = match.group(3) or "选择"
                    control = SettingsComboBox()
                    control.apply_scale(self._scale)
                    for option_label, result in options:
                        control.addItem(option_label, result)
                entries.append({"type": "item", "label": label, "control": control, "full_width": True})
                controls.append(control)
            def rendered():
                parts = []
                start = 0
                for (match, options), control in zip(fields, controls):
                    parts.append(value[start:match.start()])
                    parts.append(control.currentData() if options is not None else control.text())
                    start = match.end()
                parts.append(value[start:])
                return "".join(parts)
            def update_preview(*_args):
                preview_entry["widget"].setText(rendered())
            preview_entry["text"] = rendered()
            for (_, options), control in zip(fields, controls):
                if options is None:
                    control.textChanged.connect(update_preview)
                else:
                    control.currentIndexChanged.connect(update_preview)
            def confirm_insert():
                result = rendered()
                self.dashboard.close_popup_page()
                insert(result)
            entries.append({"type": "actions", "footer": True, "buttons": [
                {"label": "取消", "callback": self.dashboard.close_popup_page},
                {"label": "插入", "color": ACCENT, "callback": confirm_insert},
            ]})
            self.dashboard.show_top_level_popup("填写词典内容", entries=entries)
            update_preview()

        def open_dictionary_button_editor(button_index=None, initial=None):
            initial = initial or {}
            name_input = SettingsLineEdit(initial.get("display_name", ""))
            name_input.apply_scale(self._scale)
            name_input.setMaxLength(20)
            subject_input = SettingsComboBox()
            subject_input.apply_scale(self._scale)
            subject_input.addItem("全局", "global")
            for option_subject in self._assignment_subjects:
                subject_input.addItem(
                    self._subject_names[option_subject],
                    option_subject,
                )
            initial_subject = initial.get(
                "subject", subject if button_index is None else "global"
            )
            subject_position = subject_input.findData(initial_subject)
            subject_input.setCurrentIndex(
                subject_position if subject_position >= 0 else 0
            )
            content_input = LongTextEdit(initial.get("content", ""))
            content_input.set_token_matcher(
                lambda text: (match for match, _ in _dictionary_fields(text))
            )
            content_input.apply_scale(self._scale)
            def show_format_editor(is_choice):
                prompt = SettingsLineEdit("")
                prompt.apply_scale(self._scale)
                prompt.setPlaceholderText("例如：选择页码类型" if is_choice else "例如：描述")
                entries = [{"type": "item", "label": "提示", "control": prompt, "full_width": True}]
                if is_choice:
                    options = []
                    option_ids = count()

                    def edit_option(record=None, index=None):
                        fields = []
                        option_entries = []
                        for title, key in (("显示名称", "name"), ("插入内容", "value")):
                            field = SettingsLineEdit(record[key] if record else "")
                            field.apply_scale(self._scale)
                            option_entries.append({"type": "item", "label": title, "control": field, "full_width": True})
                            fields.append(field)
                        name, result = fields
                        result.setPlaceholderText("留空时不插入文字")

                        def save_option():
                            title, value = name.text().strip(), result.text().strip()
                            if not title or any(c in title + value for c in "%|:\n"):
                                self.dashboard.show_message_popup(
                                    "输入无效", "请填写显示名称，且不要使用 %、| 或 :"
                                )
                                return
                            item = {
                                "id": record["id"] if record else next(option_ids),
                                "name": title, "value": value,
                                "subtitle": value or "不插入文字",
                            }
                            if index is None:
                                DashboardSchemaList.add_item(options, item)
                            else:
                                options[index] = item
                            list_entry["widget"].set_data(options)
                            self.dashboard.close_popup_page()

                        option_entries.append({"type": "actions", "footer": True, "buttons": [
                            {"label": "取消", "callback": self.dashboard.close_popup_page},
                            {"label": "保存" if record else "添加", "color": ACCENT, "callback": save_option},
                        ]})
                        self.dashboard.show_top_level_popup(
                            "编辑选项" if record else "添加选项", entries=option_entries
                        )

                    def delete_option(_record, index):
                        DashboardSchemaList.remove_item(options, index)
                        list_entry["widget"].set_data(options)

                    def reorder_options(records, _order):
                        options[:] = records

                    list_entry = {"type": "list", "data": options, "schema": {
                        "key": "id",
                        "add_entry": True,
                        "add_title": "添加选项",
                        "add_icon": "\uE710",
                        "add_callback": edit_option,
                        "item": {"title": "name", "subtitle": "subtitle"},
                        "empty_text": "暂无选项",
                        "expandable": {"actions": [
                            {"label": "编辑", "callback": edit_option},
                            {"label": "删除", "callback": delete_option},
                        ]},
                        "reorder_callback": reorder_options,
                    }}
                    entries.extend([{"type": "title", "label": "选项"}, list_entry])
                def insert_format():
                    if is_choice and not options:
                        self.dashboard.show_message_popup("输入无效", "请至少添加一个选项")
                        return
                    description = prompt.text().strip()
                    if not description or any(c in description for c in "%|:\n"):
                        self.dashboard.show_message_popup("输入无效", "请填写提示，且不要使用 %、| 或 :")
                        return
                    if is_choice:
                        choices = "|".join(item["name"] + ":" + item["value"] for item in options)
                        template = f"%choose:{description}:({choices})%"
                    else:
                        template = f"%input:{description}%"
                    content_input.textCursor().insertText(template)
                    self.dashboard.close_popup_page()
                    content_input.setFocus()
                entries.append({"type": "actions", "footer": True, "buttons": [
                    {"label": "取消", "callback": self.dashboard.close_popup_page},
                    {"label": "插入格式", "color": ACCENT, "callback": insert_format},
                ]})
                self.dashboard.show_top_level_popup(
                    "插入格式 - 选择" if is_choice else "插入格式 - 输入文本",
                    entries=entries,
                )

            def save_dictionary_button():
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
                buttons = config.get("assignment_dictionary_buttons", [])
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
                        "保存失败", "词典条目已不存在"
                    )
                    return
                config["assignment_dictionary_buttons"] = buttons
                try:
                    save_config(CONFIG_FILE, config)
                except (OSError, TypeError, ValueError) as error:
                    self.dashboard.show_message_popup("保存失败", str(error))
                    return
                self.dashboard.close_popup_page()
                refresh_dictionary_buttons()

            self.dashboard.show_top_level_popup(
                "变更词典条目" if button_index is not None else "添加词典条目",
                entries=[
                    {"type": "item", "label": "显示名称", "control": name_input, "full_width": True},
                    {"type": "item", "label": "所属科目", "control": subject_input, "full_width": True},
                    {"type": "item", "label": "内容", "control": content_input, "full_width": True},
                    {"type": "title", "label": "插入格式"},
                    {"type": "actions", "buttons": [
                        {"label": "选择", "callback": lambda: show_format_editor(True)},
                        {"label": "输入文本", "callback": lambda: show_format_editor(False)},
                    ]},
                    {"type": "actions", "footer": True, "buttons": [
                        {"label": "取消", "callback": self.dashboard.close_popup_page},
                        {"label": "保存" if button_index is not None else "添加", "color": ACCENT, "callback": save_dictionary_button},
                    ]},
                ],
            )

        def delete_dictionary_button(button_index):
            config = load_config(CONFIG_FILE)
            buttons = config.get("assignment_dictionary_buttons", [])
            if not isinstance(buttons, list) or not 0 <= button_index < len(buttons):
                return
            del buttons[button_index]
            config["assignment_dictionary_buttons"] = buttons
            try:
                save_config(CONFIG_FILE, config)
            except (OSError, TypeError, ValueError) as error:
                self.dashboard.show_message_popup("删除失败", str(error))
                return
            refresh_dictionary_buttons()

        def show_dictionary_button_menu(button, button_index, item):
            menu = self.dashboard._new_action_menu()
            menu.addAction("插入").triggered.connect(
                lambda _checked=False: append_dictionary_content(item["content"])
            )
            menu.addAction("删除").triggered.connect(
                lambda _checked=False: delete_dictionary_button(button_index)
            )
            menu.addAction("变更").triggered.connect(
                lambda _checked=False:
                open_dictionary_button_editor(button_index, item)
            )
            self.dashboard._popup_action_menu(menu, button, align_left=True)

        dictionary_button_widgets = []
        dictionary_add_buttons = []

        def create_dictionary_button(layout):
            button = DashboardColorButton("")
            button.apply_scale(self._scale)
            button.setFixedHeight(button.sizeHint().height())
            button.clicked.connect(
                lambda _checked=False, target=button:
                append_dictionary_content(
                    target.property("dictionaryContent") or ""
                )
            )
            button.setContextMenuPolicy(
                Qt.ContextMenuPolicy.CustomContextMenu
            )

            def open_menu(_position, target=button):
                config = load_config(CONFIG_FILE)
                configured = config.get("assignment_dictionary_buttons", [])
                index = target.property("dictionaryIndex")
                if (isinstance(configured, list) and isinstance(index, int)
                        and 0 <= index < len(configured)
                        and isinstance(configured[index], dict)):
                    show_dictionary_button_menu(
                        target, index, configured[index]
                    )

            button.customContextMenuRequested.connect(open_menu)
            if dictionary_add_buttons:
                if layout is dictionary_layout:
                    layout.insertWidget(
                        layout.indexOf(dictionary_add_buttons[0]), button
                    )
                else:
                    layout.removeWidget(dictionary_add_buttons[1])
                    layout.addWidget(button)
                    layout.addWidget(dictionary_add_buttons[1])
            else:
                layout.addWidget(button)
            return button

        def refresh_dictionary_buttons():
            visible_buttons = load_dictionary_buttons()
            while len(dictionary_button_widgets) > len(visible_buttons):
                buttons = dictionary_button_widgets.pop()
                for layout, button in zip(
                    (dictionary_layout, expanded_layout), buttons
                ):
                    layout.removeWidget(button)
                    button.hide()
                    button.deleteLater()
            while len(dictionary_button_widgets) < len(visible_buttons):
                dictionary_button_widgets.append((
                    create_dictionary_button(dictionary_layout),
                    create_dictionary_button(expanded_layout),
                ))

            total_width = 0
            button_heights = []
            for position, (button_index, item) in enumerate(visible_buttons):
                buttons = dictionary_button_widgets[position]
                for button in buttons:
                    if button.text() != item["display_name"]:
                        button.setText(item["display_name"])
                        button.setFixedWidth(
                            button.fontMetrics().horizontalAdvance(button.text())
                            + round(20 * self._scale)
                        )
                    if button.property("dictionaryIndex") != button_index:
                        button.setProperty("dictionaryIndex", button_index)
                    if button.property("dictionaryContent") != item["content"]:
                        button.setProperty("dictionaryContent", item["content"])
                button_heights.append(buttons[0].height())
                total_width += buttons[0].width()

            if not dictionary_add_buttons:
                for layout in (dictionary_layout, expanded_layout):
                    add_button = DashboardColorButton("+", ACCENT)
                    add_button.apply_scale(self._scale)
                    add_height = add_button.sizeHint().height()
                    add_button.setFixedSize(
                        max(round(36 * self._scale), add_button.sizeHint().width()),
                        add_height,
                    )
                    add_button.clicked.connect(
                        lambda _checked=False: open_dictionary_button_editor()
                    )
                    layout.addWidget(add_button)
                    dictionary_add_buttons.append(add_button)
                dictionary_layout.addStretch(1)
                dictionary_layout.setSpacing(
                    max(1, round(dictionary_add_buttons[0].fontMetrics().height() * 0.6))
                )
                expanded_layout.setSpacing(dictionary_layout.spacing())
            for add_button in dictionary_add_buttons:
                button_heights.append(add_button.height())
                total_width += add_button.width()
            item_count = len(visible_buttons) + 1
            if item_count > 1:
                total_width += dictionary_layout.spacing() * (item_count - 1)
            dictionary_host.setMinimumWidth(total_width)
            row_height = max(button_heights)
            dictionary_host.setFixedHeight(row_height)
            dictionary_state["collapsed_height"] = row_height + max(
                4, round(8 * self._scale)
            )
            if not dictionary_state["expanded"]:
                set_dictionary_height(dictionary_state["collapsed_height"])
            QTimer.singleShot(0, update_expanded_height)

        refresh_dictionary_buttons()

        properties = QHBoxLayout()
        hide = SettingsSwitch("隐藏", show_state_text=False)
        hide.apply_scale(self._scale)
        hide.setChecked(original.get("hide", False))
        hide_marker_value = marker_hidden(original)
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
            marker_control = SettingsSwitch("隐藏项目标记", show_state_text=False)
            marker_control.apply_scale(self._scale)
            marker_control.setChecked(state["hide_marker"])
            number_control = SettingsSwitch("不计项目序号", show_state_text=False)
            number_control.apply_scale(self._scale)
            number_control.setChecked(state["exclude_from_numbering"])

            def marker_changed(checked):
                state["hide_marker"] = checked
                if not checked:
                    number_control.setChecked(False)

            def number_changed(checked):
                state["exclude_from_numbering"] = checked
                if checked:
                    marker_control.setChecked(True)

            marker_control.toggled.connect(marker_changed)
            number_control.toggled.connect(number_changed)
            self.dashboard.show_top_level_popup(
                ("更改作业" if editing else "添加作业") + " - 拓展选项",
                entries=[
                    {"type": "checkbox", "control": marker_control},
                    {"type": "checkbox", "control": number_control},
                ],
            )

        state = {
            "hide_marker": hide_marker_value,
            "exclude_from_numbering": original.get("exclude_from_numbering") is True,
        }
        advanced_options.clicked.connect(open_advanced_options)

        schedule_type = SettingsComboBox()
        schedule_type.apply_scale(self._scale)
        schedule_type.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        schedule_type.addItem("无计划", "none")
        schedule_type.addItem("始终", "always")
        schedule_type.addItem("每周", "weekly")
        schedule_type.addItem("时间区间", "date_time")
        current_schedule = original.get("schedule")
        if current_schedule:
            schedule_type.setCurrentIndex(
                schedule_type.findData(current_schedule.get("type"))
            )
        weekday_host = QWidget()
        weekday_layout = QHBoxLayout(weekday_host)
        weekday_layout.setContentsMargins(0, 0, 0, 0)
        weekday_checks = {}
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
        range_start = SettingsTimeEdit(self.dashboard, include_date=True)
        range_start.setText(
            current_schedule.get("start", "").replace("T", " ")
            if current_schedule and current_schedule.get("type") == "date_time"
            else ""
        )
        range_end = SettingsTimeEdit(self.dashboard, include_date=True)
        range_end.setText(
            current_schedule.get("end", "").replace("T", " ")
            if current_schedule and current_schedule.get("type") == "date_time"
            else ""
        )
        for field in (range_start, range_end):
            field.apply_scale(self._scale)
        weekday_entry = {
            "type": "item", "control": weekday_host,
            "full_width": True,
        }
        start_entry = {
            "type": "item", "label": "起始时间", "control": range_start,
            "full_width": True, "note": "必要格式：YYYY-MM-DD HH:MM",
        }
        end_entry = {
            "type": "item", "label": "结束时间", "control": range_end,
            "full_width": True,
        }
        build_page_content(form, [
            {"type": "title", "label": "计划", "children": [
                {"type": "item", "control": schedule_type,
                 "full_width": True},
                weekday_entry,
                start_entry,
                end_entry,
            ]},
        ], self.dashboard)

        def update_schedule_controls():
            kind = schedule_type.currentData()
            is_weekly = kind == "weekly"
            is_date_time = kind == "date_time"
            weekday_entry["row"].setVisible(is_weekly)
            start_entry["row"].setVisible(is_date_time)
            end_entry["row"].setVisible(is_date_time)
            hide.setEnabled(kind == "none")

        schedule_type.currentIndexChanged.connect(update_schedule_controls)
        update_schedule_controls()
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
                if kind == "always":
                    schedule = normalize_schedule({"type": "always"})
                elif kind == "weekly":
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
                "hide": hide.isChecked(),
                "hide_marker": state["hide_marker"],
                "exclude_from_numbering": state["exclude_from_numbering"],
                "secondary": secondary.isChecked(),
                "date_modified": now,
            })
            if schedule is None:
                changed.pop("schedule", None)
            else:
                changed["schedule"] = schedule
            if editing:
                entry = self.assignments[subject][index]
                entry.clear()
                entry.update(changed)
            else:
                DashboardSchemaList.add_item(self.assignments.setdefault(subject, []), changed)
            if self._persist_assignments():
                self._refresh_assignment_views({subject})
                self.dashboard.close_popup_page()

        content.popup_footer = build_standard_popup_footer(content, [{
            "type": "actions", "buttons": [
                {"label": "取消", "callback": self.dashboard.close_popup_page},
                {"label": "确定", "color": ACCENT, "callback": commit},
            ],
        }], self.dashboard)
        self.dashboard.show_top_level_popup(
            "更改作业" if editing else "添加作业",
            custom_content=content,
        )

    def global_search_entries(self):
        return [
            {
                "title": category["display_name"],
                "description": category["content"],
                "glyph": category["glyph"],
                "target": ("assignment", index, None),
            }
            for index, category in enumerate(self.CATEGORY_DEFINITIONS)
        ]
