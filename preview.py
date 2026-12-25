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
from bisect import bisect_right
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QIcon, QPainter
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QHBoxLayout,
    QLabel, QMessageBox, QPushButton, QScrollArea, QSlider, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget)

from assignment_schedule import assignment_is_visible
from config import assignment_marker, numbered_assignments, backup_created_at, backup_directory, backup_display_name, data_directory, load_config, load_assignment_data, subject_names
from display import assignment_text, draw_assignment_item, wrapped_assignment_lines
from runtime import (
    close_shutdown_event,
    create_shutdown_event,
    enable_high_dpi,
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
    "chinese": "语文", "maths": "数学", "foreign_language": "外语", "history": "历史",
    "politics": "政治", "physics": "物理", "chemistry": "化学", "biology": "生物",
    "geography": "地理", "it": "信息", "pe": "体育", "art": "美术", "other": "其他",
}


def visible_sections(data=None, *, now=None):
    now = now or datetime.now()
    names = subject_names(load_config(CONFIG_FILE), SUBJECT_NAMES)
    if "foreign_language" in names:
        names = {"english": names["foreign_language"], **names}
    if data is None:
        data = load_assignment_data(ASSIGNMENT_FILE)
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
                elif isinstance(assignment, dict) and assignment_is_visible(assignment, now):
                    text = assignment.get("assignment", "")
                    if isinstance(text, str) and text.strip():
                        visible.append({
                            "assignment": text.strip(),
                            "hide_marker": assignment.get("hide_marker") is True,
                            "exclude_from_numbering": assignment.get("exclude_from_numbering") is True,
                            "secondary": assignment.get("secondary", False) is True,
                        })
            if visible:
                sections.append((names.get(subject, subject), visible))
    return sections


def backup_creation_time(path):
    return backup_created_at(path).strftime("%Y-%m-%d %H:%M:%S")


def assignment_backups():
    directory = backup_directory(APPLICATION_DIR, "assignment")
    if not directory.is_dir():
        return []
    return sorted(
        (path for path in directory.glob("*.json.bak") if path.is_file()),
        key=lambda path: path.stat().st_ctime,
        reverse=True,
    )


class PreviewContent(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setStyleSheet("background: white")
        self.grabGesture(Qt.GestureType.PinchGesture)
        self._pinch_start_zoom = 100

    def event(self, event):
        if event.type() == QEvent.Type.Gesture:
            pinch = event.gesture(Qt.GestureType.PinchGesture)
            if pinch is not None:
                if pinch.state() == Qt.GestureState.GestureStarted:
                    self._pinch_start_zoom = self.owner.zoom_percent
                if pinch.state() in (Qt.GestureState.GestureStarted, Qt.GestureState.GestureUpdated, Qt.GestureState.GestureFinished):
                    self.owner.zoom_slider.setValue(round(self._pinch_start_zoom * pinch.totalScaleFactor()))
                event.accept(pinch)
                return True
        return super().event(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._prepare_layout()

    def update_height(self):
        self._layout_key = None
        self._prepare_layout()
        self.update()

    def _prepare_layout(self):
        owner = self.owner
        key = (self.width(), owner.zoom_percent, self.devicePixelRatioF())
        if key == getattr(self, "_layout_key", None):
            return
        self._layout_key = key
        config = owner.config
        zoom = owner.zoom_percent / 100
        base = max(1, int(config.get("assignment_font_size", 17)))
        secondary = max(1, int(config.get("secondary_assignment_font_size", 14)))
        fonts = [QFont("Microsoft YaHei UI") for _ in range(2)]
        for font, size in zip(fonts, (base, secondary)):
            font.setPointSizeF(max(0.1, size * zoom))
        header = QFont(fonts[0])
        header.setBold(True)
        marker_config = {**config, "assignment_marker_size_percent": 100}
        count = max((len(items) for _, items in owner.sections), default=0)
        markers = [assignment_marker({}, config, number).replace("\n", " ") for number in range(1, max(1, count) + 1)]
        marker_width = max(QFontMetricsF(font).horizontalAdvance(marker) for font in fonts for marker in markers)
        character_width = max(QFontMetricsF(font).horizontalAdvance("国") for font in fonts)
        header_width = max((QFontMetricsF(header).horizontalAdvance(name) for name, _ in owner.sections), default=0)
        self.setMinimumWidth(int(max(header_width, marker_width + character_width) + 9))
        width = max(1, self.width() - 8, self.minimumWidth() - 8)
        right = config.get("assignment_alignment") != "靠左"
        columns = (marker_width, 0) if marker_config["assignment_marker_side"] == "left" else (0, marker_width)
        y = 4.0
        items = []
        header_metrics = QFontMetricsF(header)
        if not owner.sections:
            message = "（今天没有作业）" if owner.viewing_today else "（该档案没有作业）"
            metrics = QFontMetricsF(fonts[0])
            items.append((y, 4, y + metrics.ascent(), fonts[0], message, None))
            y += metrics.height()
        for index, (name, assignments) in enumerate(owner.sections):
            x = 4 + width - header_metrics.horizontalAdvance(name) if right else 4
            items.append((y, x, y + header_metrics.ascent(), header, name, None))
            y += header_metrics.height()
            for number, assignment in numbered_assignments(assignments):
                font = fonts[1 if assignment.get("secondary") else 0]
                metrics = QFontMetricsF(font)
                body_width = max(1, width - sum(columns))
                prepared = wrapped_assignment_lines(assignment["assignment"], font, body_width, right)
                items.append((y, 4 + width if right else 4, y + metrics.ascent(), font,
                              assignment_text(assignment, config, number), prepared))
                rows, line_height = prepared
                y += sum(count for _, count in rows) * line_height
            if index < len(owner.sections) - 1:
                y += QFontMetricsF(fonts[0]).height()
        self._items = items
        self._columns = columns
        self._right = right
        self._text_width = width
        self._padding = max(QFontMetricsF(font).height() for font in (*fonts, header))
        self.setMinimumHeight(max(1, int(y + 4)))

    def paintEvent(self, event):
        self._prepare_layout()
        painter = QPainter(self)
        painter.fillRect(event.rect(), QColor("white"))
        painter.setPen(QColor("black"))
        top = event.rect().top() - self._padding
        bottom = event.rect().bottom() + self._padding
        first = max(0, bisect_right(self._items, top, key=lambda item: item[0]) - 1)
        for index in range(first, len(self._items)):
            y, x, baseline, font, text, prepared = self._items[index]
            if y > bottom:
                break
            if prepared is None:
                painter.setFont(font)
                painter.drawText(int(x), int(baseline), text)
            else:
                draw_assignment_item(painter, x, baseline, text, font, self._right,
                                     self._text_width, self._columns, "#000000", 100, prepared)
        painter.end()


class Assignmentpreview(QWidget):
    shutdown_requested = Signal()

    def __init__(self):
        super().__init__()
        self.config = load_config(CONFIG_FILE)
        self.sections = visible_sections()
        self.viewing_today = True
        self.zoom_percent = 100
        self.shutdown_event = create_shutdown_event("assignment_preview")
        self.shutdown_requested.connect(self.close)
        self.setWindowTitle("预览作业 - 今日")
        self.setWindowIcon(QIcon(str(APPLICATION_DIR / "icon.ico")))
        screen = QApplication.primaryScreen().geometry()
        self.resize(round(screen.width() * .2), round(screen.height() * .5))
        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.content = PreviewContent(self)
        scroll.setWidget(self.content)
        layout.addWidget(scroll)
        toolbar = QHBoxLayout()
        toolbar.addWidget(QLabel("缩放"))
        toolbar.addWidget(QLabel("1%"))
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(1, 300)
        self.zoom_slider.setValue(100)
        self.zoom_slider.valueChanged.connect(self.set_zoom)
        toolbar.addWidget(self.zoom_slider)
        toolbar.addWidget(QLabel("300%"))
        self.zoom_label = QLabel("100%")
        toolbar.addWidget(self.zoom_label)
        browse = QPushButton("浏览作业")
        browse.clicked.connect(self.open_backup_browser)
        toolbar.addWidget(browse)
        layout.addLayout(toolbar)
        if self.shutdown_event is not None:
            threading.Thread(target=self.wait_for_shutdown_signal, daemon=True).start()

    def wait_for_shutdown_signal(self):
        if wait_for_shutdown(self.shutdown_event):
            self.shutdown_requested.emit()

    def closeEvent(self, event):
        close_shutdown_event(self.shutdown_event)
        self.shutdown_event = None
        super().closeEvent(event)

    def set_zoom(self, value):
        self.zoom_percent = value
        self.zoom_label.setText(f"{value}%")
        self.content.update_height()

    def show_today(self):
        self.viewing_today = True
        self.sections = visible_sections()
        self.setWindowTitle("预览作业 - 今日")
        self.content.update_height()

    def show_backup(self, path):
        try:
            with path.open("r", encoding="utf-8") as source:
                data = json.load(source)
            if not isinstance(data, dict):
                raise ValueError("作业档案必须按科目分组")
            sections = visible_sections(data, now=backup_created_at(path))
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as error:
            QMessageBox.critical(self, "无法读取档案", str(error))
            return False
        self.viewing_today = False
        self.sections = sections
        title = backup_display_name(path)
        if path.name.startswith("auto_"):
            title += " - 自动保存"
        self.setWindowTitle("预览作业 - " + title)
        self.content.update_height()
        return True

    def open_backup_browser(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("浏览作业")
        screen = QApplication.primaryScreen().availableGeometry()
        dialog.resize(int(screen.width() * .35), int(screen.height() * .35))
        layout = QVBoxLayout(dialog)
        tree = QTreeWidget()
        tree.setHeaderLabels(["名称", "时间", "存储类型"])
        backups = assignment_backups()
        tree.addTopLevelItem(QTreeWidgetItem(["今日作业", datetime.now().strftime("%Y-%m-%d"), ""]))
        for backup in backups:
            tree.addTopLevelItem(QTreeWidgetItem([backup_display_name(backup), backup_creation_time(backup), "自动" if backup.name.startswith("auto_") else "手动"]))
        tree.setCurrentItem(tree.topLevelItem(0))
        layout.addWidget(tree)
        buttons = QDialogButtonBox()
        browse = buttons.addButton("浏览", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("关闭", QDialogButtonBox.ButtonRole.RejectRole)
        layout.addWidget(buttons)
        def select():
            index = tree.indexOfTopLevelItem(tree.currentItem())
            if index == 0:
                self.show_today()
            elif index < 0 or not self.show_backup(backups[index - 1]):
                return
            dialog.accept()
        browse.clicked.connect(select)
        tree.itemDoubleClicked.connect(lambda *_: select())
        buttons.rejected.connect(dialog.reject)
        dialog.exec()


def main():
    enable_high_dpi()
    app = QApplication.instance() or QApplication(sys.argv)
    window = Assignmentpreview()
    window.show()
    screen = window.screen().availableGeometry()
    frame = window.frameGeometry()
    window.move(max(screen.left(), screen.right() + 1 - frame.width() - 20),
                max(screen.top(), screen.bottom() + 1 - frame.height() - 20))
    app.exec()


if __name__ == "__main__":
    main()
