# Homework Manager
# Copyright (C) 2026 AUimpostor <auimpostor@outlook.com>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.

import json
import sys
import threading
import copy
import shutil
import subprocess
import calendar
from datetime import datetime
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from runtime import (
    close_config_reload_event,
    close_shutdown_event,
    configure_tk_scaling,
    create_config_reload_event,
    create_shutdown_event,
    enable_high_dpi,
    enable_touch_keyboard,
    notify_config_saved,
    notify_display_assignments_updated,
    show_windows_notification,
    place_window_bottom_right,
    set_window_size_percent,
    wait_for_config_reload,
    wait_for_shutdown,
    set_window_icon,
)
from config import data_directory, load_config, load_assignment_data, save_config, save_assignment_data
from assignment_schedule import WEEKDAYS, normalize_schedule, schedule_is_active


APPLICATION_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
RESOURCE_DIR = APPLICATION_DIR
DATA_DIR = data_directory(RESOURCE_DIR)
CONFIG_FILE = DATA_DIR / "config.json"
ASSIGNMENT_FILE = DATA_DIR / "assignment.json"
SUBJECT_NAMES = {
    "chinese": "语文",
    "maths": "数学",
    "english": "外语",
    "history": "历史",
    "politics": "政治",
    "physics": "物理",
    "chemistry": "化学",
    "biology": "生物",
    "geography": "地理",
    "it": "信息",
    "pe": "体育",
    "art": "美术",
    "other": "其他",
}


def load_assignment():
    entries = {}
    config = load_config(CONFIG_FILE)
    data = load_assignment_data(ASSIGNMENT_FILE, CONFIG_FILE)

    def current_time():
        return datetime.now().isoformat(timespec="seconds")

    for subject_work in data:
        if not isinstance(subject_work, dict):
            raise ValueError("每个科目必须是 JSON 对象")
        for subject, assignments in subject_work.items():
            if not isinstance(subject, str) or not subject:
                raise ValueError("科目名称必须是非空字符串")
            if not isinstance(assignments, list):
                raise ValueError("科目作业必须是 JSON 数组")
            valid_assignments = []
            for assignment in assignments:
                if isinstance(assignment, str) and assignment.strip():
                    valid_assignments.append(
                        {
                            "assignment": assignment.strip(),
                            "hide": False,
                            "date_modified": current_time(),
                        }
                    )
                elif isinstance(assignment, dict):
                    assignment_text = assignment.get("assignment")
                    if (
                        isinstance(assignment_text, str)
                        and assignment_text
                        and isinstance(assignment.get("hide", False), bool)
                    ):
                        valid_assignment = {
                            **assignment,
                            "hide": assignment.get("hide", False),
                            "ignore_prefix": assignment.get("ignore_prefix", False) is True,
                            "ignore_suffix": assignment.get("ignore_suffix", False) is True,
                            "secondary": assignment.get("secondary", False) is True,
                            "date_modified": assignment.get(
                                "date_modified", current_time()
                            ),
                        }
                        schedule = normalize_schedule(assignment.get("schedule"))
                        if schedule is None:
                            valid_assignment.pop("schedule", None)
                        else:
                            valid_assignment["schedule"] = schedule
                        valid_assignments.append(valid_assignment)
                    else:
                        raise ValueError("作业项必须是非空字符串")
                else:
                    raise ValueError("作业项必须是非空字符串")
            entries[subject] = valid_assignments

    return entries, config


def save_assignment(assignment):
    save_assignment_data(ASSIGNMENT_FILE, [{subject: assignments} for subject, assignments in assignment.items()])


class editor:
    def __init__(self, root):
        self.root = root
        enable_touch_keyboard(root)
        set_window_icon(root, __file__)
        self.root.title("Homework Manager 作业编辑器（旧版）")
        self.assignment, self.config = load_assignment()
        configure_tk_scaling(root)
        set_window_size_percent(
            root,
            self.config.get("editor_width_percent", 50),
            self.config.get("editor_height_percent", 50),
        )
        self.selected_subject = tk.StringVar()
        self.status_text = tk.StringVar(value="就绪")
        self.undo_stack = []
        self.redo_stack = []
        self._dirty = False
        self.management_action_buttons = {}

        self.create_widgets()
        self._update_save_button()
        self.refresh_subjects()
        self.reload_event = create_config_reload_event("assignment_editor")
        self.shutdown_event = create_shutdown_event("assignment_editor")
        if self.reload_event is not None:
            threading.Thread(target=self.wait_for_reload, daemon=True).start()
        if self.shutdown_event is not None:
            threading.Thread(target=self.wait_for_shutdown_signal, daemon=True).start()
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def close(self):
        close_config_reload_event(self.reload_event)
        close_shutdown_event(self.shutdown_event)
        self.root.destroy()

    def wait_for_shutdown_signal(self):
        if wait_for_shutdown(self.shutdown_event):
            self.root.after(0, self.close)

    def wait_for_reload(self):
        if wait_for_config_reload(self.reload_event):
            self.root.after(0, self.reload_config)
            threading.Thread(target=self.wait_for_reload, daemon=True).start()

    def reload_config(self):
        try:
            _, self.config = load_assignment()
            self._dirty = False
            self._update_save_button()
            self._context_status("已从文件刷新配置")
        except (OSError, json.JSONDecodeError, ValueError) as error:
            self._context_status("刷新配置失败（{}）".format(error))

    @staticmethod
    def _make_mousewheel_handler(listbox):
        def on_mousewheel(event):
            if getattr(event, "delta", 0):
                listbox.yview_scroll(int(-1 * (event.delta / 120)), "units")
            elif event.num == 4:
                listbox.yview_scroll(-1, "units")
            elif event.num == 5:
                listbox.yview_scroll(1, "units")
            return "break"
        return on_mousewheel

    def _bind_mousewheel(self, listbox):
        handler = self._make_mousewheel_handler(listbox)
        listbox.bind("<MouseWheel>", handler)
        listbox.bind("<Button-4>", handler)
        listbox.bind("<Button-5>", handler)

    def create_widgets(self):
        main = ttk.Frame(self.root, padding=12)
        main.pack(fill="both", expand=True)
        self.main = main
        main.rowconfigure(1, weight=1)
        main.columnconfigure(1, weight=1)

        ttk.Label(main, text="科目").grid(row=0, column=0, sticky="w", padx=(0, 12))
        ttk.Label(main, text="作业").grid(row=0, column=1, sticky="w")

        subject_frame = ttk.Frame(main)
        subject_frame.grid(row=1, column=0, sticky="nsew", padx=(0, 12))
        subject_frame.rowconfigure(0, weight=1)
        subject_frame.columnconfigure(0, weight=1)

        self.subject_list = tk.Listbox(
            subject_frame,
            width=5,
            exportselection=False,
        )
        self.subject_list.grid(row=0, column=0, sticky="nsew")
        self.subject_list.bind("<<ListboxSelect>>", self.on_subject_selected)
        self._bind_mousewheel(self.subject_list)

        subject_scrollbar = ttk.Scrollbar(
            subject_frame, orient="vertical", command=self.subject_list.yview
        )
        subject_scrollbar.grid(row=0, column=1, sticky="ns")
        self.subject_list.configure(yscrollcommand=subject_scrollbar.set)

        assignment_frame = ttk.Frame(main)
        assignment_frame.grid(row=1, column=1, sticky="nsew")
        assignment_frame.columnconfigure(0, weight=1)
        assignment_frame.rowconfigure(0, weight=1)

        self.assignment_list = tk.Listbox(
            assignment_frame,
            exportselection=False,
            selectmode=tk.SINGLE,
            font=("Microsoft YaHei UI", 10),
        )
        self.assignment_list.grid(row=0, column=0, sticky="nsew")
        self.assignment_list.bind("<<ListboxSelect>>", self.on_assignment_selected)
        self._bind_mousewheel(self.assignment_list)

        scrollbar = ttk.Scrollbar(
            assignment_frame,
            orient="vertical",
            command=self.assignment_list.yview,
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.assignment_list.configure(yscrollcommand=scrollbar.set)

        buttons = ttk.Frame(assignment_frame)
        buttons.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        buttons.columnconfigure(0, weight=1)
        button_group = ttk.Frame(buttons)
        button_group.grid(row=0, column=0, sticky="w")
        self.action_specs = [
            ("add", "添加...", self.add_assignment), ("edit", "编辑...", self.edit_assignment),
            ("toggle", "显示/隐藏", self.toggle_assignment), ("delete", "删除", self.delete_assignment),
            ("copy", "复制", self.copy_assignment), ("move_subject", "移动到...", self.move_assignment_subject),
            ("up", "上置", self.move_up_assignment), ("down", "下置", self.move_down_assignment),
            ("toggle_all", "隐藏所有", self.toggle_all_assignments),
            ("delete_all", "删除所有", self.delete_all_assignments),
        ]
        self.action_buttons = {}
        order = self.config.get("editor_action_order", [key for key, _, _ in self.action_specs])
        ordered_specs = sorted(self.action_specs, key=lambda item: order.index(item[0]) if item[0] in order else len(order))
        for position, (key, label, command) in enumerate(ordered_specs):
            button = ttk.Button(button_group, text=label, command=command)
            button.pack(side="left", padx=(0, 4))
            self.action_buttons[key] = button
        self.add_button = self.action_buttons["add"]
        self.edit_button = self.action_buttons["edit"]
        self.toggle_button = self.action_buttons["toggle"]
        self.delete_button = self.action_buttons["delete"]
        self.copy_button = self.action_buttons["copy"]
        self.move_subject_button = self.action_buttons["move_subject"]
        self.move_up_button = self.action_buttons["up"]
        self.move_down_button = self.action_buttons["down"]
        self.toggle_all_button = self.action_buttons["toggle_all"]
        visible_actions = set(self.config.get("editor_visible_actions", []))
        for action_key, action_button in self.action_buttons.items():
            if action_key not in visible_actions:
                action_button.pack_forget()
        self.all_actions_button = ttk.Button(
            buttons, text="...", command=self.open_all_actions, width=2
        )
        self.all_actions_button.grid(row=0, column=1, sticky="e", padx=(8, 0))

        bottom = ttk.Frame(main)
        bottom.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        bottom.columnconfigure(0, weight=1)
        ttk.Label(bottom, textvariable=self.status_text).grid(row=0, column=0, sticky="w")
        self.undo_button = ttk.Button(bottom, text="撤销", command=self.undo, state="disabled")
        self.undo_button.grid(row=0, column=1, sticky="e", padx=(0, 4))
        self.redo_button = ttk.Button(bottom, text="恢复", command=self.redo, state="disabled")
        self.redo_button.grid(row=0, column=2, sticky="e", padx=(0, 4))
        self.save_button = ttk.Button(bottom, text="保存作业", command=self.save)
        self.dashboard_button = ttk.Button(
            bottom, text="仪表盘...", command=self.open_dashboard
        )
        self.management_toolbar_buttons = {
            "undo": self.undo_button,
            "redo": self.redo_button,
            "save": self.save_button,
            "dashboard": self.dashboard_button,
        }
        self.all_management_button = ttk.Button(
            bottom, text="...", command=self.open_all_management, width=2
        )
        self.all_management_button.grid(row=0, column=4, sticky="e")
        self._apply_management_action_visibility()

    @staticmethod
    def _subject_name(subject):
        return SUBJECT_NAMES.get(subject, subject or "未选择科目")

    def open_all_actions(self):
        subject = self.selected_subject.get()
        dialog = tk.Toplevel(self.root)
        set_window_icon(dialog, __file__)
        dialog.title("所有作业操作")
        dialog.transient(self.root)
        dialog.grab_set()
        self.all_actions_dialog = dialog
        dialog.minsize(260, 120)
        configure_tk_scaling(dialog)
        frame = ttk.Frame(dialog, padding=14)
        frame.pack(fill="both", expand=True)
        selection = self.assignment_list.curselection()
        assignments = self.assignment.get(subject, []) if subject else []
        assignment = assignments[selection[0]]["assignment"] if selection and selection[0] < len(assignments) else "全部作业"
        assignment = assignment.replace("\r\n", "\n").replace("\r", "\n")
        assignment = assignment.split("\n", 1)[0].strip()
        assignment = " ".join(assignment.split())
        if len(assignment) > 24:
            assignment = assignment[:23] + "..."
        ttk.Label(
            frame,
            text="对 {} 或其中的\n {} 进行……".format(self._subject_name(subject), assignment),
        ).pack(anchor="w", pady=(0, 10))
        actions = ttk.Frame(frame)
        actions.pack(fill="x")
        self.all_action_rows = {}
        visible = set(self.config.get("editor_visible_actions", [key for key, _, _ in self.action_specs]))
        order = self.config.get("editor_action_order", [key for key, _, _ in self.action_specs])
        ordered_specs = sorted(self.action_specs, key=lambda item: order.index(item[0]) if item[0] in order else len(order))
        for key, label, command in ordered_specs:
            row = ttk.Frame(actions)
            row.pack(fill="x", pady=2)
            self.all_action_rows[key] = row
            button = ttk.Button(row, text=self.toggle_all_button.cget("text") if key == "toggle_all" else label,
                                command=command, state=self.action_buttons[key].cget("state"))
            button.pack(side="left", fill="x", expand=True)
            selected = tk.BooleanVar(value=key in visible)
            ttk.Checkbutton(row, variable=selected, command=lambda k=key, v=selected: self.set_action_visible(k, v.get())).pack(side="right", padx=(8, 0))
            ttk.Button(row, text="↓", width=0.5, command=lambda k=key: self.move_action_order(k, 1)).pack(side="right", padx=(2, 0))
            ttk.Button(row, text="↑", width=0.5, command=lambda k=key: self.move_action_order(k, -1)).pack(side="right", padx=(2, 0))
        def close_dialog():
            if getattr(self, "all_actions_dialog", None) is dialog:
                self.all_actions_dialog = None
            dialog.destroy()

        dialog.protocol("WM_DELETE_WINDOW", close_dialog)
        place_window_bottom_right(dialog)

    def open_all_management(self):
        dialog = tk.Toplevel(self.root)
        set_window_icon(dialog, __file__)
        dialog.title("所有管理操作")
        self.all_management_dialog = dialog
        dialog.transient(self.root)
        dialog.grab_set()
        configure_tk_scaling(dialog)
        frame = ttk.Frame(dialog, padding=14)
        frame.pack(fill="both", expand=True)
        actions = [
            ("undo", "撤销", self.undo, self.undo_button),
            ("redo", "恢复", self.redo, self.redo_button),
            ("save", "保存作业", self.save, self.save_button),
            ("dashboard", "仪表盘...", self.open_dashboard, None),
        ]
        self.management_action_buttons = {}
        visible = set(self.config.get("editor_visible_management_actions", [key for key, *_ in actions]))
        order = self.config.get("editor_management_action_order", [key for key, *_ in actions])
        ordered = sorted(actions, key=lambda item: order.index(item[0]) if item[0] in order else len(order))
        for key, label, command, state_source in ordered:
            row = ttk.Frame(frame)
            row.pack(fill="x", pady=2)
            button = ttk.Button(row, text=label, command=command,
                                state=state_source.cget("state") if state_source else "normal")
            button.pack(side="left", fill="x", expand=True)
            self.management_action_buttons[key] = button
            selected = tk.BooleanVar(value=key in visible)
            ttk.Checkbutton(row, variable=selected, command=lambda k=key, v=selected: self.set_management_action_visible(k, v.get())).pack(side="right", padx=(8, 0))
            ttk.Button(row, text="↓", width=1.2, command=lambda k=key: self.move_management_action_order(k, 1)).pack(side="right", padx=(2, 0))
            ttk.Button(row, text="↑", width=1.2, command=lambda k=key: self.move_management_action_order(k, -1)).pack(side="right", padx=(2, 0))
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
        place_window_bottom_right(dialog)

    def _management_action_specs(self):
        return [("undo", "撤销", self.undo, self.undo_button), ("redo", "恢复", self.redo, self.redo_button),
                ("save", "保存作业", self.save, self.save_button),
                ("dashboard", "仪表盘...", self.open_dashboard, None)]

    def open_dashboard(self):
        if getattr(sys, "frozen", False):
            command = [sys.executable, "--component", "fluent_dashboard"]
        else:
            executable = Path(sys.executable).with_name("pythonw.exe")
            command = [str(executable if executable.exists() else sys.executable),
                       str(APPLICATION_DIR / "fluentDashboard.py")]
        subprocess.Popen(command, cwd=str(APPLICATION_DIR),
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        dialog = getattr(self, "all_management_dialog", None)
        if dialog is not None and dialog.winfo_exists():
            self.all_management_dialog = None
            dialog.destroy()

    def move_management_action_order(self, key, direction):
        keys = [item[0] for item in self._management_action_specs()]
        order = self.config.get("editor_management_action_order", keys.copy())
        order = [item for item in order if item in keys]
        order.extend(item for item in keys if item not in order)
        target = order.index(key) + direction
        if target < 0 or target >= len(order):
            return
        order[order.index(key)], order[target] = order[target], order[order.index(key)]
        self.config["editor_management_action_order"] = order
        save_config(CONFIG_FILE, self.config)
        dialog = getattr(self, "all_management_dialog", None)
        if dialog and dialog.winfo_exists():
            dialog.destroy()
            self.open_all_management()

    def set_management_action_visible(self, key, visible):
        keys = [item[0] for item in self._management_action_specs()]
        actions = set(self.config.get("editor_visible_management_actions", keys))
        (actions.add if visible else actions.discard)(key)
        self.config["editor_visible_management_actions"] = [item for item in keys if item in actions]
        save_config(CONFIG_FILE, self.config)
        self._apply_management_action_visibility()
        dialog = getattr(self, "all_management_dialog", None)
        if dialog and dialog.winfo_exists():
            dialog.destroy()
            self.open_all_management()

    def _apply_management_action_visibility(self):
        visible = set(self.config.get("editor_visible_management_actions", ["undo", "redo", "save"]))
        keys = [item[0] for item in self._management_action_specs()]
        order = self.config.get("editor_management_action_order", keys)
        ordered = [key for key in order if key in keys]
        ordered.extend(key for key in keys if key not in ordered)
        column = 1
        for key in ordered:
            widget = self.management_toolbar_buttons[key]
            if key in visible:
                widget.grid(row=0, column=column, sticky="e", padx=(0, 4))
                column += 1
            else:
                widget.grid_remove()
        self.all_management_button.grid(row=0, column=column, sticky="e")

    def move_action_order(self, key, direction):
        keys = [item[0] for item in self.action_specs]
        order = self.config.get("editor_action_order", keys.copy())
        order = [item for item in order if item in keys]
        order.extend(item for item in keys if item not in order)
        position = order.index(key)
        target = position + direction
        if target < 0 or target >= len(order):
            return
        order[position], order[target] = order[target], order[position]
        self.config["editor_action_order"] = order
        save_config(CONFIG_FILE, self.config)
        visible = set(self.config.get("editor_visible_actions", keys))
        for action_key in order:
            button = self.action_buttons[action_key]
            button.pack_forget()
            if action_key in visible:
                button.pack(side="left", padx=(0, 4))
        dialog = getattr(self, "all_actions_dialog", None)
        if dialog is not None and dialog.winfo_exists():
            for action_key in order:
                row = getattr(self, "all_action_rows", {}).get(action_key)
                if row is not None and row.winfo_exists():
                    row.pack_forget()
                    row.pack(fill="x", pady=2)

    def set_action_visible(self, key, visible):
        actions = set(self.config.get("editor_visible_actions", [item[0] for item in self.action_specs]))
        if visible:
            actions.add(key)
        else:
            actions.discard(key)
        self.config["editor_visible_actions"] = [item[0] for item in self.action_specs if item[0] in actions]
        save_config(CONFIG_FILE, self.config)
        for action_key, _, _ in self.action_specs:
            button = self.action_buttons[action_key]
            if action_key in actions:
                button.pack(side="left", padx=(0, 4))
            else:
                button.pack_forget()

    def _context_status(self, action, subject=None, assignment=None):
        subject = subject if subject is not None else self.selected_subject.get()
        if assignment is None and subject:
            selection = self.assignment_list.curselection()
            assignments = self.assignment.get(subject, [])
            if selection and selection[0] < len(assignments):
                assignment = assignments[selection[0]]["assignment"]
        assignment = assignment or "全部作业"
        self.status_text.set(
            "{}：{}（{}）".format(
                action, assignment, self._subject_name(subject)
            )
        )

    def _record_undo(self):
        self.undo_stack.append(copy.deepcopy(self.assignment))
        self.redo_stack.clear()
        self._update_history_buttons()
        self._set_dirty(True)

    def _set_dirty(self, dirty):
        self._dirty = dirty
        self._update_save_button()

    def _update_save_button(self):
        state = "normal" if self._dirty else "disabled"
        self.save_button.configure(state=state)
        dialog = getattr(self, "all_management_dialog", None)
        if dialog is not None and dialog.winfo_exists():
            button = self.management_action_buttons.get("save")
            if button is not None:
                button.configure(state=state)

    def _update_history_buttons(self):
        self.undo_button.configure(state="normal" if self.undo_stack else "disabled")
        self.redo_button.configure(state="normal" if self.redo_stack else "disabled")

    def undo(self):
        if not self.undo_stack:
            return
        subject = self.selected_subject.get()
        selection = self.assignment_list.curselection()
        index = selection[0] if selection else None
        self.redo_stack.append(copy.deepcopy(self.assignment))
        self.assignment = self.undo_stack.pop()
        self.refresh_subjects(subject)
        if subject in self.assignment and index is not None and self.assignment[subject]:
            self.refresh_assignments(index)
        self._update_history_buttons()
        self._set_dirty(True)
        self._context_status("已撤销")

    def redo(self):
        if not self.redo_stack:
            return
        subject = self.selected_subject.get()
        selection = self.assignment_list.curselection()
        index = selection[0] if selection else None
        self.undo_stack.append(copy.deepcopy(self.assignment))
        self.assignment = self.redo_stack.pop()
        self.refresh_subjects(subject)
        if subject in self.assignment and index is not None and self.assignment[subject]:
            self.refresh_assignments(index)
        self._update_history_buttons()
        self._set_dirty(True)
        self._context_status("已恢复")

    def refresh_subjects(self, subject_to_select=None):
        subjects = list(self.assignment)
        self.subject_list.delete(0, tk.END)
        for subject in subjects:
            self.subject_list.insert(tk.END, SUBJECT_NAMES.get(subject, subject))

        if subjects:
            selected = subject_to_select if subject_to_select in subjects else subjects[0]
            index = subjects.index(selected)
            self.subject_list.selection_set(index)
            self.subject_list.activate(index)
            self.subject_list.see(index)
            self.selected_subject.set(selected)
            self.refresh_assignments()
        else:
            self.selected_subject.set("")
            self.assignment_list.delete(0, tk.END)
            self._update_buttons_state()

    def refresh_assignments(self, assignment_index=None):
        self.assignment_list.delete(0, tk.END)
        assignments = self.assignment.get(self.selected_subject.get(), [])
        for assignment in assignments:
            index = self.assignment_list.size()
            display_text = assignment["assignment"]
            if assignment["hide"]:
                display_text = "• " + display_text
            self.assignment_list.insert(tk.END, display_text)
            if assignment["hide"]:
                self.assignment_list.itemconfig(index, foreground="#aaaaaa")
        if assignments:
            index = 0 if assignment_index is None else min(
                assignment_index, len(assignments) - 1
            )
            self.assignment_list.selection_set(index)
            self.assignment_list.activate(index)
            self.assignment_list.see(index)
        self._update_buttons_state()

    def on_subject_selected(self, _event=None):
        selection = self.subject_list.curselection()
        if not selection:
            return
        subject = list(self.assignment)[selection[0]]
        self.selected_subject.set(subject)
        self.refresh_assignments()

    def on_assignment_selected(self, _event=None):
        self._update_buttons_state()

    def _update_buttons_state(self, _event=None):
        selection = self.assignment_list.curselection()
        subject = self.selected_subject.get()
        total = len(self.assignment.get(subject, [])) if subject else 0
        has_subject = bool(subject)
        has_selection = bool(selection and subject)
        assignments = self.assignment.get(subject, []) if subject else []
        manual_assignments = [
            assignment for assignment in assignments if not assignment.get("schedule")
        ]
        has_hidden = any(assignment["hide"] for assignment in manual_assignments)
        self.add_button.configure(state="normal" if has_subject else "disabled")
        self.toggle_all_button.configure(
            text="显示所有" if has_hidden else "隐藏所有",
            state="normal" if manual_assignments else "disabled",
        )
        self.edit_button.configure(state="normal" if has_selection else "disabled")
        self.delete_button.configure(state="normal" if has_selection else "disabled")
        self.copy_button.configure(state="normal" if has_selection else "disabled")
        self.move_subject_button.configure(state="normal" if has_selection else "disabled")
        if has_selection:
            index = selection[0]
            selected_assignment = self.assignment[subject][index]
            hidden = selected_assignment["hide"]
            self.toggle_button.configure(
                text=(
                    "由计划控制" if selected_assignment.get("schedule")
                    else "显示" if hidden
                    else "隐藏"
                ),
                state="disabled" if selected_assignment.get("schedule") else "normal",
            )
            self.move_up_button.configure(state="normal" if index > 0 else "disabled")
            self.move_down_button.configure(state="normal" if index < total - 1 else "disabled")
        else:
            self.toggle_button.configure(text="显示/隐藏", state="disabled")
            self.move_up_button.configure(state="disabled")
            self.move_down_button.configure(state="disabled")

    def _open_assignment_dialog(self, assignment_index=None):
        editing = assignment_index is not None
        subject = self.selected_subject.get()
        dialog = tk.Toplevel(self.root)
        set_window_icon(dialog, __file__)
        dialog.title("编辑作业" if editing else "添加作业")
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.minsize(620, 420)
        configure_tk_scaling(dialog)
        set_window_size_percent(dialog, 45, 45)

        form = ttk.Frame(dialog, padding=14)
        form.pack(fill="both", expand=True)
        form.rowconfigure(1, weight=1)
        form.columnconfigure(0, weight=1)
        ttk.Label(form, text="作业内容").grid(
            row=0, column=0, sticky="w", pady=(0, 6)
        )
        text_frame = ttk.Frame(form)
        text_frame.grid(row=1, column=0, sticky="nsew")
        text_frame.rowconfigure(0, weight=1)
        text_frame.columnconfigure(0, weight=1)
        editor = tk.Text(
            text_frame, wrap="word", undo=True, font=("Microsoft YaHei UI", 11)
        )
        editor.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(text_frame, orient="vertical", command=editor.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        editor.configure(yscrollcommand=scrollbar.set)
        if editing:
            current_assignment = self.assignment[subject][assignment_index]
            editor.insert("1.0", current_assignment["assignment"])
        else:
            current_assignment = {}
        initial_text = editor.get("1.0", "end-1c")

        ignore_prefix_var = tk.BooleanVar(value=current_assignment.get("ignore_prefix", False))
        ignore_suffix_var = tk.BooleanVar(value=current_assignment.get("ignore_suffix", False))
        hide_var = tk.BooleanVar(value=current_assignment.get("hide", False))
        secondary_var = tk.BooleanVar(value=current_assignment.get("secondary", False))
        property_row = ttk.Frame(form)
        property_row.grid(row=2, column=0, sticky="w", pady=(8, 0))
        hide_check = ttk.Checkbutton(property_row, text="隐藏", variable=hide_var)
        hide_check.pack(side="left", padx=(0, 12))
        ttk.Checkbutton(property_row, text="忽略前缀", variable=ignore_prefix_var).pack(side="left", padx=(0, 12))
        ttk.Checkbutton(property_row, text="忽略后缀", variable=ignore_suffix_var).pack(side="left", padx=(0, 12))
        ttk.Checkbutton(property_row, text="次要作业", variable=secondary_var).pack(side="left")

        schedule_state = {"value": current_assignment.get("schedule")}
        plan_button = ttk.Button(form, text="", command=lambda: open_schedule_dialog())
        plan_button.grid(row=3, column=0, sticky="w", pady=(8, 0))

        def update_plan_button():
            schedule = schedule_state["value"]
            if schedule is None:
                plan_button.configure(text="计划作业...")
                hide_check.configure(text="隐藏", state="normal")
                dialog.title("编辑作业" if editing else "添加作业")
            else:
                kind = "每周" if schedule["type"] == "weekly" else "区间"
                plan_button.configure(text="计划作业...（{}）".format(kind))
                hide_check.configure(text="由计划控制", state="disabled")
                dialog.title(
                    "编辑作业 - 带计划" if editing else "添加作业 - 带计划"
                )

        def open_schedule_dialog():
            existing_schedule = schedule_state["value"]
            schedule_type = (
                "weekly" if existing_schedule and existing_schedule["type"] == "weekly"
                else "date_time" if existing_schedule
                else "none"
            )
            schedule_dialog = tk.Toplevel(dialog)
            set_window_icon(schedule_dialog, __file__)
            schedule_dialog.title("计划作业")
            schedule_dialog.transient(dialog)
            schedule_dialog.grab_set()
            schedule_dialog.minsize(460, 260)
            configure_tk_scaling(schedule_dialog)
            set_window_size_percent(schedule_dialog, 35, 30)

            schedule_form = ttk.Frame(schedule_dialog, padding=14)
            schedule_form.pack(fill="both", expand=True)
            schedule_form.columnconfigure(1, weight=1)
            ttk.Label(schedule_form, text="计划类型").grid(
                row=0, column=0, sticky="w", padx=(0, 8)
            )
            schedule_type_selector = ttk.Combobox(
                schedule_form,
                state="readonly",
                values=("无计划", "每周", "区间"),
                width=14,
            )
            schedule_type_selector.grid(row=0, column=1, sticky="w")

            weekly_frame = ttk.Frame(schedule_form)
            weekly_frame.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(10, 0))
            ttk.Label(weekly_frame, text="星期").grid(
                row=0, column=0, sticky="w", padx=(0, 8)
            )
            days_frame = ttk.Frame(weekly_frame)
            days_frame.grid(row=0, column=1, sticky="w")
            selected_weekdays = set(
                existing_schedule.get("weekdays", [])
                if schedule_type == "weekly" else []
            )
            weekday_vars = {}
            for day_name, day_number in WEEKDAYS:
                day_var = tk.BooleanVar(value=day_number in selected_weekdays)
                weekday_vars[day_number] = day_var
                ttk.Checkbutton(
                    days_frame, text=day_name, variable=day_var
                ).pack(side="left", padx=(0, 4))

            all_day_var = tk.BooleanVar(
                value=existing_schedule.get("all_day", True)
                if schedule_type == "weekly" else True
            )
            weekly_time_frame = ttk.Frame(weekly_frame)
            weekly_time_frame.grid(
                row=1, column=0, columnspan=2, sticky="w", pady=(8, 0)
            )
            ttk.Checkbutton(
                weekly_time_frame, text="全天", variable=all_day_var
            ).grid(row=0, column=0, sticky="w", padx=(0, 12))
            ttk.Label(weekly_time_frame, text="开始").grid(
                row=0, column=1, padx=(0, 4)
            )
            start_time_var = tk.StringVar(
                value=existing_schedule.get("start_time", "08:00")
                if schedule_type == "weekly" else "08:00"
            )
            start_time_entry = ttk.Entry(
                weekly_time_frame, textvariable=start_time_var, width=8
            )
            start_time_entry.grid(row=0, column=2, padx=(0, 10))
            ttk.Label(weekly_time_frame, text="结束").grid(
                row=0, column=3, padx=(0, 4)
            )
            end_time_var = tk.StringVar(
                value=existing_schedule.get("end_time", "17:00")
                if schedule_type == "weekly" else "17:00"
            )
            end_time_entry = ttk.Entry(
                weekly_time_frame, textvariable=end_time_var, width=8
            )
            end_time_entry.grid(row=0, column=4)

            date_time_frame = ttk.Frame(schedule_form)
            date_time_frame.grid(
                row=2, column=0, columnspan=2, sticky="ew", pady=(10, 0)
            )
            existing_start = ""
            existing_end = ""
            if schedule_type == "date_time":
                if existing_schedule.get("start"):
                    existing_start = datetime.fromisoformat(
                        existing_schedule["start"]
                    ).strftime("%Y-%m-%d %H:%M")
                if existing_schedule.get("end"):
                    existing_end = datetime.fromisoformat(
                        existing_schedule["end"]
                    ).strftime("%Y-%m-%d %H:%M")
            start_date_var = tk.StringVar(value=existing_start)
            end_date_var = tk.StringVar(value=existing_end)

            def open_date_time_picker(target_var):
                try:
                    initial_value = datetime.strptime(
                        target_var.get().strip(), "%Y-%m-%d %H:%M"
                    )
                except ValueError:
                    initial_value = datetime.now()

                picker = tk.Toplevel(schedule_dialog)
                set_window_icon(picker, __file__)
                picker.title("选择日期和时间")
                picker.transient(schedule_dialog)
                picker.grab_set()
                picker.resizable(False, False)
                configure_tk_scaling(picker)

                picker_frame = ttk.Frame(picker, padding=12)
                picker_frame.pack(fill="both", expand=True)
                selected_date = {"value": initial_value.date()}
                shown_month = {
                    "year": initial_value.year,
                    "month": initial_value.month,
                }
                month_text = tk.StringVar()
                month_header = ttk.Frame(picker_frame)
                month_header.pack(fill="x")
                calendar_frame = ttk.Frame(picker_frame)
                calendar_frame.pack(pady=(6, 8))

                def render_calendar():
                    month_text.set("{}年{}月".format(
                        shown_month["year"], shown_month["month"]
                    ))
                    for child in calendar_frame.winfo_children():
                        child.destroy()
                    for column, weekday in enumerate(
                        ("一", "二", "三", "四", "五", "六", "日")
                    ):
                        ttk.Label(
                            calendar_frame, text=weekday, width=4, anchor="center"
                        ).grid(row=0, column=column, pady=(0, 4))
                    weeks = calendar.monthcalendar(
                        shown_month["year"], shown_month["month"]
                    )
                    for row, week in enumerate(weeks, start=1):
                        for column, day in enumerate(week):
                            if day == 0:
                                ttk.Label(calendar_frame, text="", width=4).grid(
                                    row=row, column=column
                                )
                                continue
                            day_date = datetime(
                                shown_month["year"], shown_month["month"], day
                            ).date()
                            button = ttk.Button(
                                calendar_frame,
                                text=str(day),
                                width=3,
                                command=lambda value=day_date: select_date(value),
                            )
                            button.grid(row=row, column=column, padx=1, pady=1)
                            if day_date == selected_date["value"]:
                                button.state(["pressed"])

                def select_date(value):
                    selected_date["value"] = value
                    render_calendar()

                def shift_month(offset):
                    month = shown_month["month"] + offset
                    year = shown_month["year"]
                    if month < 1:
                        month = 12
                        year -= 1
                    elif month > 12:
                        month = 1
                        year += 1
                    shown_month.update(year=year, month=month)
                    render_calendar()

                ttk.Button(
                    month_header, text="‹", width=3,
                    command=lambda: shift_month(-1),
                ).pack(side="left")
                ttk.Label(
                    month_header, textvariable=month_text, anchor="center"
                ).pack(side="left", fill="x", expand=True)
                ttk.Button(
                    month_header, text="›", width=3,
                    command=lambda: shift_month(1),
                ).pack(side="right")
                render_calendar()

                time_frame = ttk.Frame(picker_frame)
                time_frame.pack(anchor="center", pady=(0, 8))
                ttk.Label(time_frame, text="时间").pack(side="left", padx=(0, 8))
                hour_var = tk.StringVar(value="{:02d}".format(initial_value.hour))
                minute_var = tk.StringVar(value="{:02d}".format(initial_value.minute))
                ttk.Spinbox(
                    time_frame, from_=0, to=23, wrap=True,
                    textvariable=hour_var, width=3, format="%02.0f",
                ).pack(side="left")
                ttk.Label(time_frame, text=":").pack(side="left")
                ttk.Spinbox(
                    time_frame, from_=0, to=59, wrap=True,
                    textvariable=minute_var, width=3, format="%02.0f",
                ).pack(side="left")

                def confirm_picker():
                    try:
                        hour = int(hour_var.get())
                        minute = int(minute_var.get())
                        if not 0 <= hour <= 23 or not 0 <= minute <= 59:
                            raise ValueError
                    except ValueError:
                        messagebox.showwarning(
                            "时间无效", "请选择有效的小时和分钟。", parent=picker
                        )
                        return
                    value = datetime.combine(
                        selected_date["value"], datetime.min.time()
                    ).replace(hour=hour, minute=minute)
                    target_var.set(value.strftime("%Y-%m-%d %H:%M"))
                    picker.destroy()

                picker_buttons = ttk.Frame(picker_frame)
                picker_buttons.pack(fill="x")
                ttk.Button(
                    picker_buttons, text="取消", command=picker.destroy
                ).pack(side="right", padx=(8, 0))
                ttk.Button(
                    picker_buttons, text="确定", command=confirm_picker
                ).pack(side="right")
                picker.protocol("WM_DELETE_WINDOW", picker.destroy)
                place_window_bottom_right(picker)

            ttk.Label(
                date_time_frame,
                text="开始时间（留空表示 -∞）",
            ).grid(
                row=0, column=0, columnspan=2, sticky="w"
            )
            ttk.Entry(
                date_time_frame, textvariable=start_date_var, width=22
            ).grid(row=1, column=0, sticky="w", padx=(0, 6))
            ttk.Button(
                date_time_frame,
                text="选择时间...",
                command=lambda: open_date_time_picker(start_date_var),
            ).grid(row=1, column=1, sticky="w")
            ttk.Label(
                date_time_frame, text="结束时间（留空表示 ∞）"
            ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(8, 0))
            ttk.Entry(
                date_time_frame, textvariable=end_date_var, width=22
            ).grid(row=3, column=0, sticky="w", padx=(0, 6))
            ttk.Button(
                date_time_frame,
                text="选择时间...",
                command=lambda: open_date_time_picker(end_date_var),
            ).grid(row=3, column=1, sticky="w")

            def update_weekly_time_state(*_args):
                state = "disabled" if all_day_var.get() else "normal"
                start_time_entry.configure(state=state)
                end_time_entry.configure(state=state)

            def update_schedule_fields(_event=None):
                selected_type = schedule_type_selector.get()
                if selected_type == "每周":
                    weekly_frame.grid()
                    date_time_frame.grid_remove()
                elif selected_type == "区间":
                    weekly_frame.grid_remove()
                    date_time_frame.grid()
                else:
                    weekly_frame.grid_remove()
                    date_time_frame.grid_remove()
                update_weekly_time_state()

            def confirm_schedule():
                selected_type = schedule_type_selector.get()
                try:
                    if selected_type == "每周":
                        schedule = normalize_schedule({
                            "type": "weekly",
                            "weekdays": [
                                day for day, selected in weekday_vars.items()
                                if selected.get()
                            ],
                            "all_day": all_day_var.get(),
                            "start_time": start_time_var.get().strip(),
                            "end_time": end_time_var.get().strip(),
                        })
                    elif selected_type == "区间":
                        start_text = start_date_var.get().strip()
                        end_text = end_date_var.get().strip()
                        start_value = (
                            datetime.strptime(
                                start_text, "%Y-%m-%d %H:%M"
                            ).isoformat(timespec="minutes")
                            if start_text else None
                        )
                        end_value = (
                            datetime.strptime(
                                end_text, "%Y-%m-%d %H:%M"
                            ).isoformat(timespec="minutes")
                            if end_text else None
                        )
                        schedule = normalize_schedule({
                            "type": "date_time",
                            "start": start_value,
                            "end": end_value,
                        })
                    else:
                        schedule = None
                except ValueError as error:
                    messagebox.showwarning(
                        "计划无效", str(error), parent=schedule_dialog
                    )
                    return

                schedule_state["value"] = schedule
                update_plan_button()
                schedule_dialog.destroy()

            schedule_type_selector.bind(
                "<<ComboboxSelected>>", update_schedule_fields
            )
            all_day_var.trace_add("write", update_weekly_time_state)
            schedule_type_selector.set({
                "none": "无计划",
                "weekly": "每周",
                "date_time": "区间",
            }[schedule_type])
            update_schedule_fields()

            buttons = ttk.Frame(schedule_form)
            buttons.grid(row=3, column=0, columnspan=2, sticky="e", pady=(16, 0))
            ttk.Button(
                buttons, text="取消", command=schedule_dialog.destroy
            ).pack(side="right", padx=(8, 0))
            ttk.Button(
                buttons, text="确定", command=confirm_schedule
            ).pack(side="right")
            schedule_dialog.protocol("WM_DELETE_WINDOW", schedule_dialog.destroy)
            place_window_bottom_right(schedule_dialog)

        update_plan_button()

        def save_assignment():
            value = editor.get("1.0", "end-1c")
            if editing and value == initial_text:
                value = current_assignment["assignment"]
            else:
                value = value.strip()
            if not value:
                messagebox.showwarning("输入无效", "作业内容不能为空。", parent=dialog)
                editor.focus_set()
                return
            schedule = schedule_state["value"]

            now = datetime.now().isoformat(timespec="seconds")
            hide = not schedule_is_active(schedule, datetime.now()) if schedule else hide_var.get()
            if editing:
                self._record_undo()
                updated_assignment = self.assignment[subject][assignment_index]
                updated_assignment["assignment"] = value
                updated_assignment["ignore_prefix"] = ignore_prefix_var.get()
                updated_assignment["ignore_suffix"] = ignore_suffix_var.get()
                updated_assignment["hide"] = hide
                updated_assignment["secondary"] = secondary_var.get()
                updated_assignment["date_modified"] = now
                if schedule is None:
                    updated_assignment.pop("schedule", None)
                else:
                    updated_assignment["schedule"] = schedule
                selected_index = assignment_index
                self._context_status("已编辑", subject, value)
            else:
                self._record_undo()
                new_assignment = {
                    "assignment": value,
                    "hide": hide,
                    "ignore_prefix": ignore_prefix_var.get(),
                    "ignore_suffix": ignore_suffix_var.get(),
                    "secondary": secondary_var.get(),
                    "date_modified": now,
                }
                if schedule is not None:
                    new_assignment["schedule"] = schedule
                self.assignment[subject].append(new_assignment)
                selected_index = len(self.assignment[subject]) - 1
                self._context_status("已添加", subject, value)
            self.refresh_assignments(selected_index)
            dialog.destroy()

        buttons = ttk.Frame(form)
        buttons.grid(row=4, column=0, sticky="e", pady=(12, 0))
        ttk.Button(buttons, text="取消", command=dialog.destroy).pack(
            side="right", padx=(8, 0)
        )
        ttk.Button(buttons, text="确定", command=save_assignment).pack(side="right")
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
        dialog.after_idle(editor.focus_set)
        place_window_bottom_right(dialog)

    def add_assignment(self):
        subject = self.selected_subject.get()
        if not subject:
            messagebox.showwarning("未选择科目", "请先选择科目。", parent=self.root)
            return
        self._open_assignment_dialog()

    def edit_assignment(self):
        selection = self.assignment_list.curselection()
        subject = self.selected_subject.get()
        if not subject or not selection:
            messagebox.showwarning("未选择作业", "请先选择要编辑的作业项。", parent=self.root)
            return
        self._open_assignment_dialog(selection[0])

    def _selected_assignment(self):
        subject = self.selected_subject.get()
        selection = self.assignment_list.curselection()
        if not subject or not selection:
            messagebox.showwarning("未选择作业", "请先选择要操作的作业。", parent=self.root)
            return None, None, None
        index = selection[0]
        return subject, index, self.assignment[subject][index]

    def copy_assignment(self):
        subject, index, assignment = self._selected_assignment()
        if assignment is None:
            return
        self._record_undo()
        duplicate = copy.deepcopy(assignment)
        duplicate["date_modified"] = datetime.now().isoformat(timespec="seconds")
        self.assignment[subject].insert(index + 1, duplicate)
        self.refresh_assignments(index + 1)
        self._context_status("已复制", subject, duplicate.get("assignment"))

    def move_assignment_subject(self):
        source, index, assignment = self._selected_assignment()
        if assignment is None:
            return
        subjects = list(self.assignment)
        dialog = tk.Toplevel(self.root)
        set_window_icon(dialog, __file__)
        dialog.title("移动作业")
        dialog.transient(self.root)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=14)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="移动到科目：").pack(anchor="w", pady=(0, 6))
        choices = [SUBJECT_NAMES.get(subject, subject) for subject in subjects]
        target_var = tk.StringVar(value=SUBJECT_NAMES.get(source, source))
        selector = ttk.Combobox(frame, state="readonly", values=choices, textvariable=target_var)
        selector.pack(fill="x")
        def confirm():
            target = subjects[choices.index(target_var.get())]
            dialog.destroy()
            if target == source:
                return
            self._record_undo()
            moved = self.assignment[source].pop(index)
            moved["date_modified"] = datetime.now().isoformat(timespec="seconds")
            self.assignment.setdefault(target, []).append(moved)
            self.refresh_subjects(target)
            self.refresh_assignments(len(self.assignment[target]) - 1)
            self._context_status("已移动", target, moved.get("assignment"))
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=(10, 0))
        ttk.Button(buttons, text="确定", command=confirm).pack(side="right")
        ttk.Button(buttons, text="取消", command=dialog.destroy).pack(side="right", padx=(0, 6))
        configure_tk_scaling(dialog)
        place_window_bottom_right(dialog)

    def toggle_assignment(self):
        selection = self.assignment_list.curselection()
        subject = self.selected_subject.get()
        if not selection or not subject:
            messagebox.showwarning("未选择作业", "请先选择要切换显示状态的作业项。", parent=self.root)
            return
        index = selection[0]
        assignment = self.assignment[subject][index]
        if assignment.get("schedule"):
            return
        self._record_undo()
        assignment["hide"] = not assignment["hide"]
        assignment["date_modified"] = datetime.now().isoformat(timespec="seconds")
        self.refresh_assignments(index)
        state = "已隐藏" if assignment["hide"] else "已显示"
        self._context_status(state, subject, assignment["assignment"])

    def toggle_all_assignments(self):
        subject = self.selected_subject.get()
        assignments = [
            assignment
            for assignment in self.assignment.get(subject, [])
            if not assignment.get("schedule")
        ] if subject else []
        if not assignments:
            return
        show_all = any(assignment["hide"] for assignment in assignments)
        self._record_undo()
        now = datetime.now().isoformat(timespec="seconds")
        for assignment in assignments:
            if assignment["hide"] != (not show_all):
                assignment["hide"] = not show_all
                assignment["date_modified"] = now
        self.refresh_assignments()
        self._context_status(
            "已显示" if show_all else "已隐藏", subject, "全部作业"
        )

    def delete_assignment(self):
        selection = self.assignment_list.curselection()
        subject = self.selected_subject.get()
        if not subject or not selection:
            messagebox.showwarning("未选择作业", "请先选择要删除的作业项。", parent=self.root)
            return
        if not messagebox.askyesno("确认删除", "确定删除选中的作业项吗？", parent=self.root):
            return
        index = selection[0]
        assignment = self.assignment[subject][index]["assignment"]
        self._record_undo()
        del self.assignment[subject][index]
        self.refresh_assignments(index)
        self._context_status("已删除", subject, assignment)
        dialog = getattr(self, "all_actions_dialog", None)
        if dialog is not None and dialog.winfo_exists():
            dialog.destroy()
            self.all_actions_dialog = None

    def delete_all_assignments(self):
        subject = self.selected_subject.get()
        assignments = self.assignment.get(subject, []) if subject else []
        if not assignments:
            return
        if not messagebox.askyesno("确认删除", "确定删除 {} 中的所有作业吗？此操作可撤销。".format(self._subject_name(subject)), parent=self.root):
            return
        self._record_undo()
        self.assignment[subject] = []
        self.refresh_assignments()
        self._context_status("已删除全部作业", subject, "全部作业")
        dialog = getattr(self, "all_actions_dialog", None)
        if dialog is not None and dialog.winfo_exists():
            dialog.destroy()
            self.all_actions_dialog = None

    def _move_assignment(self, direction):
        selection = self.assignment_list.curselection()
        subject = self.selected_subject.get()
        if not selection or not subject:
            return
        index = selection[0]
        assignments = self.assignment[subject]
        new_index = index + direction
        if new_index < 0 or new_index >= len(assignments):
            return
        assignment = assignments[index]["assignment"]
        self._record_undo()
        assignments[index], assignments[new_index] = assignments[new_index], assignments[index]
        now = datetime.now().isoformat(timespec="seconds")
        assignments[index]["date_modified"] = now
        assignments[new_index]["date_modified"] = now
        self.refresh_assignments(new_index)
        state = "已上置" if direction < 0 else "已下置"
        self._context_status(state, subject, assignment)

    def move_up_assignment(self):
        self._move_assignment(-1)

    def move_down_assignment(self):
        self._move_assignment(1)

    def save(self):
        if not self._dirty:
            return
        try:
            save_assignment(self.assignment)
        except (OSError, TypeError, ValueError) as error:
            messagebox.showerror("保存失败", str(error), parent=self.root)
            return
        self._dirty = False
        self._update_save_button()
        self._context_status("已保存到 assignment.json")
        self.refresh_assignments()
        notify_config_saved()
        try:
            notify_display_assignments_updated([
                {subject: entries} for subject, entries in self.assignment.items()
            ])
        except (OSError, TypeError, ValueError) as error:
            messagebox.showwarning(
                "显示器更新失败",
                "作业已保存，但作业浮窗未能热更新：{}".format(error),
                parent=self.root,
            )
        show_windows_notification("已保存各科所有作业", "保存完成")


def main():
    enable_high_dpi()
    from runtime import acquire_single_instance, activate_window
    if not acquire_single_instance("assignment_editor"):
        activate_window("Homework Manager 作业编辑器（旧版）")
        return
    root = tk.Tk()
    try:
        editor(root)
        place_window_bottom_right(root)
    except (OSError, json.JSONDecodeError, ValueError) as error:
        messagebox.showerror("加载失败", str(error), parent=root)
        root.destroy()
        return
    root.mainloop()


if __name__ == "__main__":
    main()
