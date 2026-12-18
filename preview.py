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

import json
import sys
import threading
import tkinter as tk
from tkinter import font as tkfont
from datetime import datetime
from tkinter import messagebox, ttk
from pathlib import Path

from config import assignment_marker, backup_directory, backup_display_name, data_directory, load_config, load_assignment_data
from inline_markdown import inline_parts
from runtime import (
    close_shutdown_event,
    configure_tk_scaling,
    create_shutdown_event,
    enable_high_dpi,
    place_window_bottom_right,
    set_window_icon,
    set_window_size_percent,
    wait_for_shutdown,
)


APPLICATION_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
DATA_DIR = data_directory(APPLICATION_DIR)
CONFIG_FILE = DATA_DIR / "config.json"
ASSIGNMENT_FILE = DATA_DIR / "assignment.json"
SUBJECT_NAMES = {
    "chinese": "语文", "maths": "数学", "english": "外语", "history": "历史",
    "politics": "政治", "physics": "物理", "chemistry": "化学", "biology": "生物",
    "geography": "地理", "it": "信息", "pe": "体育", "art": "美术", "other": "其他",
}


def visible_sections(data=None):
    if data is None:
        data = load_assignment_data(ASSIGNMENT_FILE, CONFIG_FILE)
    if isinstance(data, dict):
        data = [data]
    elif not isinstance(data, list):
        data = []
    sections = []
    for item in data:
        if not isinstance(item, dict):
            continue
        for subject, assignments in item.items():
            visible = []
            for assignment in assignments if isinstance(assignments, list) else []:
                if isinstance(assignment, str) and assignment.strip():
                    visible.append({"assignment": assignment.strip()})
                elif isinstance(assignment, dict) and not assignment.get("hide", False):
                    text = assignment.get("assignment", "")
                    if isinstance(text, str) and text.strip():
                        visible.append({
                            "assignment": text.strip(),
                            **{key: assignment[key] for key in ("hide_marker", "ignore_prefix", "ignore_suffix") if key in assignment},
                            "secondary": assignment.get("secondary", False) is True,
                        })
            if visible:
                sections.append((SUBJECT_NAMES.get(subject, subject), visible))
    return sections


def backup_creation_time(path):
    stat = path.stat()
    created = getattr(stat, "st_birthtime", stat.st_ctime)
    return datetime.fromtimestamp(created).strftime("%Y-%m-%d %H:%M:%S")


def assignment_backups():
    directory = backup_directory(APPLICATION_DIR, "assignment")
    if not directory.is_dir():
        return []
    return sorted(
        (path for path in directory.glob("*.json.bak") if path.is_file()),
        key=lambda path: path.stat().st_ctime,
        reverse=True,
    )


class Assignmentpreview:
    def __init__(self, root):
        self.root = root
        self.config = load_config(CONFIG_FILE)
        self.sections = visible_sections()
        self.shutdown_event = create_shutdown_event("assignment_preview")
        set_window_icon(root, __file__)
        self.viewing_today = True
        root.title("预览作业 - 今日")
        configure_tk_scaling(root)
        set_window_size_percent(root, 20, 50)
        place_window_bottom_right(root)
        self.build_preview()
        if self.shutdown_event is not None:
            threading.Thread(target=self.wait_for_shutdown_signal, daemon=True).start()
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def close(self):
        close_shutdown_event(self.shutdown_event)
        self.root.destroy()

    def wait_for_shutdown_signal(self):
        if wait_for_shutdown(self.shutdown_event):
            self.root.after(0, self.close)

    def build_preview(self):
        background = "#FFFFFF"
        self.root.configure(background=background)
        style = ttk.Style(self.root)
        if style.theme_use() == "classic":
            themes = style.theme_names()
            preferred_theme = "vista" if sys.platform == "win32" else "clam"
            if preferred_theme in themes:
                style.theme_use(preferred_theme)
        alignment = "w" if self.config.get("assignment_alignment") == "靠左" else "e"
        justify = "left" if alignment == "w" else "right"
        base_size = max(1, int(self.config.get("assignment_font_size", 17)))
        content_frame = tk.Frame(self.root, background=background)
        preview = tk.Text(
            content_frame,
            wrap="none",
            undo=False,
            bg=background,
            fg="#000000",
            insertbackground="#000000",
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            insertwidth=0,
            insertofftime=0,
            insertontime=0,
            font=("Microsoft YaHei UI", base_size),
            cursor="arrow",
            takefocus=False,
        )
        self.base_sizes = {
            "subject": base_size,
            "assignment": base_size,
            "secondary": max(1, int(self.config.get("secondary_assignment_font_size", 14))),
            "empty": base_size,
        }
        self.preview_tags = {"subject": ("bold",), "assignment": (), "secondary": (), "empty": ()}
        self.preview = preview
        self.justify = justify
        self.zoom_percent = 100

        toolbar = ttk.Frame(self.root, padding=(8, 6))
        toolbar.pack(side="bottom", fill="x")
        ttk.Label(toolbar, text="缩放").pack(side="left", padx=(0, 6))
        ttk.Label(toolbar, text="10%").pack(side="left", padx=(0, 4))
        self.zoom_scale = ttk.Scale(
            toolbar,
            from_=10,
            to=500,
            orient="horizontal",
            command=self.set_zoom,
        )
        self.zoom_scale.pack(side="left", fill="x", expand=True)
        ttk.Label(toolbar, text="500%").pack(side="left", padx=(4, 8))
        browse_button = ttk.Button(
            toolbar, text="浏览作业", command=self.open_backup_browser
        )
        browse_button.pack(side="right", padx=(8, 0))
        self.zoom_label = ttk.Label(toolbar, text="100%", width=5, anchor="e")
        self.zoom_label.pack(side="right")
        self.zoom_scale.set(self.zoom_percent)
        content_frame.pack(fill="both", expand=True)

        self.render_sections()

        # Keep the preview read-only.
        preview.bind("<KeyPress>", lambda event: "break")
        preview.bind("<<Paste>>", lambda event: "break")
        preview.bind("<<Cut>>", lambda event: "break")
        preview.bind("<<Clear>>", lambda event: "break")
        preview.bind("<<Undo>>", lambda event: "break")
        preview.bind("<<Redo>>", lambda event: "break")

        for tag, size in self.base_sizes.items():
            preview.tag_configure(
                tag,
                font=("Microsoft YaHei UI", size, *self.preview_tags[tag]),
                justify=self.justify,
            )

        # Connect both scroll directions so long assignments remain reachable at
        # high zoom levels.
        vertical_scrollbar = ttk.Scrollbar(
            content_frame, orient="vertical", command=preview.yview
        )
        horizontal_scrollbar = ttk.Scrollbar(
            content_frame, orient="horizontal", command=preview.xview
        )
        preview.configure(
            yscrollcommand=vertical_scrollbar.set,
            xscrollcommand=horizontal_scrollbar.set,
        )
        preview.grid(row=0, column=0, sticky="nsew")
        self._preview_resize_job = None
        preview.bind("<Configure>", self._preview_resized)
        vertical_scrollbar.grid(row=0, column=1, sticky="ns")
        horizontal_scrollbar.grid(row=1, column=0, sticky="ew")
        content_frame.grid_rowconfigure(0, weight=1)
        content_frame.grid_columnconfigure(0, weight=1)

    def _preview_resized(self, _event):
        if self._preview_resize_job is not None:
            self.root.after_cancel(self._preview_resize_job)
        self._preview_resize_job = self.root.after(80, self._render_after_resize)

    def _render_after_resize(self):
        self._preview_resize_job = None
        self.render_sections()

    def render_sections(self):
        preview = self.preview
        preview.delete("1.0", "end")
        self._preview_fonts = []
        if not self.sections:
            message = "（今天没有作业）" if self.viewing_today else "（该档案没有作业）"
            preview.insert("end", message, "empty")
            return
        width = max(3, preview.winfo_width() - 4) if preview.winfo_width() > 1 else 300
        fonts = [tkfont.Font(root=self.root, family="Microsoft YaHei UI", size=max(1, round(self.base_sizes[key] * self.zoom_percent / 100)))
                 for key in ("assignment", "secondary")]
        count = max((len(items) for _, items in self.sections), default=0)
        markers = [assignment_marker({}, self.config, number) for number in range(1, max(1, count) + 1)]
        marker_fonts = fonts
        marker_width = min(width // 3, max(font.measure(marker.replace("\n", " ")) for font in marker_fonts for marker in markers))
        self._marker_columns = (marker_width, 0) if self.config["assignment_marker_side"] == "left" else (0, marker_width)
        self._assignment_width = width
        for section_index, (name, assignments) in enumerate(self.sections):
            preview.insert("end", name + "\n", "subject")
            for number, assignment in enumerate(assignments, 1):
                self._insert_assignment(assignment, number)
            if section_index < len(self.sections) - 1:
                preview.insert("end", "\n")

    def _insert_assignment(self, assignment, number):
        size = max(1, round(self.base_sizes["secondary" if assignment.get("secondary") else "assignment"] * self.zoom_percent / 100))
        font = tkfont.Font(root=self.root, family="Microsoft YaHei UI", size=size)
        self._preview_fonts.append(font)
        marker_font = font
        width = self._assignment_width
        marker = assignment_marker(assignment, self.config, number).replace("\n", " ")
        columns = self._marker_columns
        body_width = max(1, width - sum(columns))
        frame = tk.Frame(self.preview, background="white", width=width)
        frame.columnconfigure(0, minsize=columns[0])
        frame.columnconfigure(1, minsize=body_width, weight=1)
        frame.columnconfigure(2, minsize=columns[1])
        first_height = font.metrics("linespace")
        marker_height = marker_font.metrics("linespace") if marker else 0
        top_padding = max(0, (marker_height - first_height + 1) // 2)
        if marker:
            left = self.config["assignment_marker_side"] == "left"
            anchor = "nw" if left else "ne"
            label = tk.Label(frame, text=marker, font=marker_font, background="white",
                             anchor=anchor, padx=0, pady=0, borderwidth=0)
            label.place(relx=0 if left else 1, y=max(0, (first_height - marker_height) // 2), anchor=anchor)
        justify = "left" if self.justify == "left" else "right"
        parts = list(inline_parts(assignment["assignment"]))
        body = tk.Text(frame, font=font, background="white", foreground="black", wrap="word",
                       padx=0, pady=0, borderwidth=0, highlightthickness=0, height=1,
                       cursor="arrow", takefocus=False, insertwidth=0)
        style_tags = {}
        for part, styles in parts:
            if styles and styles not in style_tags:
                tag = "style_" + "".join(sorted(styles))
                styled_font = tkfont.Font(root=self.root, family="Microsoft YaHei UI", size=size,
                                          weight="bold" if "b" in styles else "normal",
                                          slant="italic" if "i" in styles else "roman",
                                          underline="u" in styles, overstrike="s" in styles)
                self._preview_fonts.append(styled_font)
                body.tag_configure(tag, font=styled_font)
                style_tags[styles] = tag
            body.insert("end", part, (style_tags[styles],) if styles else ())
        body.tag_configure("alignment", justify=justify)
        body.tag_add("alignment", "1.0", "end")
        body.configure(state="disabled")
        body.grid(row=0, column=1, sticky="new", pady=(top_padding, 0))
        frame.configure(width=width)
        frame.grid_propagate(False)
        frame.configure(height=max(first_height + top_padding, marker_height))
        self.preview.window_create("end", window=frame, align="top")
        self.preview.insert("end", "\n")
        frame.update_idletasks()
        display_lines = body.count("1.0", "end-1c", "displaylines")
        line_count = (display_lines[0] if display_lines else 0) + 1
        frame.configure(height=max(line_count * first_height + top_padding, marker_height))


    def show_today(self):
        self.viewing_today = True
        self.sections = visible_sections()
        self.root.title("预览作业 - 今日")
        self.render_sections()

    def show_backup(self, path):
        try:
            with path.open("r", encoding="utf-8") as source:
                data = json.load(source)
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as error:
            messagebox.showerror("无法读取档案", str(error), parent=self.root)
            return False
        automatic = path.name.startswith("auto_")
        title = backup_display_name(path)
        if automatic:
            title += " - 自动保存"
        self.viewing_today = False
        self.sections = visible_sections(data)
        self.root.title("预览作业 - {}".format(title))
        self.render_sections()
        return True

    def open_backup_browser(self):
        existing = getattr(self, "backup_browser", None)
        if existing is not None and existing.winfo_exists():
            existing.lift()
            existing.focus_force()
            return

        dialog = tk.Toplevel(self.root)
        self.backup_browser = dialog
        set_window_icon(dialog, __file__)
        dialog.title("浏览作业")
        dialog.transient(self.root)
        dialog.grab_set()
        configure_tk_scaling(dialog)
        set_window_size_percent(dialog, 35, 35)
        dialog.columnconfigure(0, weight=1)
        dialog.rowconfigure(0, weight=1)

        backup_list = ttk.Treeview(
            dialog,
            columns=("name", "time", "storage_type"),
            show="headings",
            selectmode="browse",
        )
        backup_list.heading("name", text="名称")
        backup_list.heading("time", text="时间")
        backup_list.heading("storage_type", text="存储类型")
        backup_list.column("name", width=220, anchor="w")
        backup_list.column("time", width=150, anchor="center")
        backup_list.column("storage_type", width=90, anchor="center")
        backup_list.grid(row=0, column=0, sticky="nsew", padx=(10, 0), pady=(10, 8))
        scrollbar = ttk.Scrollbar(dialog, orient="vertical", command=backup_list.yview)
        scrollbar.grid(row=0, column=1, sticky="ns", padx=(0, 10), pady=(10, 8))
        backup_list.configure(yscrollcommand=scrollbar.set)

        backups = assignment_backups()
        backup_list.insert(
            "", "end", iid="today",
            values=("今日作业", datetime.now().strftime("%Y-%m-%d"), ""),
        )
        for index, backup in enumerate(backups):
            backup_list.insert(
                "", "end", iid=str(index),
                values=(
                    backup_display_name(backup),
                    backup_creation_time(backup),
                    "自动" if backup.name.startswith("auto_") else "手动",
                ),
            )

        buttons = ttk.Frame(dialog)
        buttons.grid(row=1, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 10))

        def close_browser():
            if getattr(self, "backup_browser", None) is dialog:
                self.backup_browser = None
            dialog.destroy()

        def browse_selected():
            selection = backup_list.selection()
            if not selection:
                return
            if selection[0] == "today":
                self.show_today()
            elif not self.show_backup(backups[int(selection[0])]):
                return
            close_browser()

        ttk.Button(buttons, text="关闭", command=close_browser).pack(side="right")
        ttk.Button(buttons, text="浏览", command=browse_selected).pack(
            side="right", padx=(0, 8)
        )
        backup_list.bind(
            "<Double-Button-1>",
            lambda event: browse_selected()
            if backup_list.identify_region(event.x, event.y) == "cell"
            else None,
        )
        backup_list.bind("<Return>", lambda _event: browse_selected())
        dialog.protocol("WM_DELETE_WINDOW", close_browser)
        backup_list.selection_set("today")
        backup_list.focus("today")
        place_window_bottom_right(dialog)

    def set_zoom(self, value):
        zoom_percent = max(10, min(500, int(round(float(value)))))
        self.zoom_percent = zoom_percent
        self.zoom_label.configure(text="{}%".format(zoom_percent))
        for tag, base_size in self.base_sizes.items():
            size = max(1, int(base_size * zoom_percent / 100 + 0.5))
            self.preview.tag_configure(
                tag,
                font=("Microsoft YaHei UI", size, *self.preview_tags[tag]),
            )
        self.render_sections()


def main():
    enable_high_dpi()
    root = tk.Tk()
    Assignmentpreview(root)
    root.mainloop()


if __name__ == "__main__":
    main()
