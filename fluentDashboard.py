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

import copy
import csv
import ctypes
import hashlib
import html
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import webbrowser
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from dashboardComponentPackages import (
    COMPONENT_ROUTE_PREFIX,
    discover_components,
    read_enabled_components,
    write_enabled_components,
)
from dashboardComponentData import ComponentDataStore
from dashboardComponentPage import DashboardPackagePageMixin
from dashboardComponentRuntime import ComponentRuntimeManager
from dashboardPageRenderer import (
    DashboardComponents,
    build_page_content as _build_page_content,
)

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QElapsedTimer,
    QEvent,
    QObject,
    QParallelAnimationGroup,
    QPauseAnimation,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QSequentialAnimationGroup,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
    QUrl,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QIcon,
    QLinearGradient,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
    QRegion,
    QDesktopServices,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QCheckBox,
    QComboBox,
    QColorDialog,
    QFrame,
    QFormLayout,
    QGraphicsEffect,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QLayout,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QFileDialog,
    QPushButton,
    QScrollArea,
    QScroller,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QSpacerItem,
    QStyledItemDelegate,
    QStyle,
    QStyleOptionViewItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtSvg import QSvgRenderer

from config import (
    DEFAULT_CONFIG,
    DEFAULT_SUBJECTS,
    BACKUP_EXTENSIONS,
    DISPLAY_ANIMATION_REGISTRY,
    TITLE_THEME_REGISTRY,
    TRAY_MENU_ACTIONS,
    backup_directory,
    backup_display_name,
    backup_modified_time,
    copy_archive_file,
    create_config_backup,
    create_custom_backup,
    create_manual_backup,
    component_custom_directory,
    data_directory,
    ensure_backup_layout,
    list_backups,
    load_assignment_data,
    load_config,
    load_display_animation_params,
    load_stats,
    load_title_theme_params,
    next_backup_path,
    normalize_tray_menu_preferences,
    restore_backup,
    save_display_animation_params,
    save_title_theme_params,
    save_config,
    save_assignment_data,
    update_stats,
    validate_custom_archive,
)
from assignment_schedule import WEEKDAYS, normalize_schedule, schedule_is_active
from appInfo import APP_BUILD, APP_VERSION


_UAF_DATE_PATTERN = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
    r"(?:T(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]"
    r"(?:\.[0-9]+)?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])?)?"
)
_UAF_PAYLOAD_NAME = "uaf_payload.csv"
_UAF_HEADER = "subject,date,content,tags"
_UAF_WATERMARK = "本文件符合UAF标准规范"
_UAF_CSV_FIELD = r'(?:"(?:[^"]|"")*"|[^,"\r\n]*)'
_UAF_CSV_RECORD = re.compile(
    rf"{_UAF_CSV_FIELD}(?:,{_UAF_CSV_FIELD}){{3}}(?:\r\n|\r|\n|$)"
)


def _validate_uaf_date(value):
    if not isinstance(value, str) or not _UAF_DATE_PATTERN.fullmatch(value):
        raise ValueError("日期格式无效")
    datetime.fromisoformat(value.removesuffix("Z"))


def _validate_uaf_tags(tags):
    if not isinstance(tags, list) or len(tags) > 20 or any(
        not isinstance(tag, str) or not 1 <= len(tag) <= 50 or ";" in tag
        for tag in tags
    ):
        raise ValueError("最多可有 20 个标签，每个须为 1 至 50 个字符且不含英文分号")


def _parse_uaf_payload(payload):
    csv_text = payload.decode("utf-8")
    header = re.match(r"subject,date,content,tags(?:\r\n|\r|\n|$)", csv_text)
    if header is None:
        raise ValueError("UAF CSV 必须使用无 BOM 的 UTF-8 和固定表头")
    records = []
    position = header.end()
    while position < len(csv_text):
        index = len(records) + 1
        record = _UAF_CSV_RECORD.match(csv_text, position)
        if record is None:
            raise ValueError(f"UAF 第 {index} 项的 CSV 列数或引号无效")
        subject, date, content, label_text = next(
            csv.reader(io.StringIO(record[0], newline=""), strict=True)
        )
        tags = label_text.split(";") if label_text else []
        if not 1 <= len(subject) <= 200 or not 1 <= len(content) <= 2000:
            raise ValueError(f"UAF 第 {index} 项的科目或正文长度无效")
        try:
            _validate_uaf_date(date)
            _validate_uaf_tags(tags)
        except ValueError as error:
            raise ValueError(f"UAF 第 {index} 项：{error}") from error
        records.append((subject, date, content, tags))
        position = record.end()
    if not records:
        raise ValueError("UAF 至少需要一项作业")
    return records


def _read_uaf_archive(path):
    try:
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError
        import pymupdf
    except ImportError as error:
        raise ValueError("导入 UAF PDF 需要 pypdf 和 PyMuPDF") from error

    try:
        with path.open("rb") as source:
            pdf = PdfReader(source, strict=True)
            if pdf.is_encrypted or not len(pdf.pages):
                raise ValueError("UAF 必须是可读取且至少有一页的 PDF")
            payloads = [
                file for file in pdf.attachment_list
                if _UAF_PAYLOAD_NAME in (file.name, file.alternative_name)
            ]
            if len(payloads) != 1 or payloads[0].pdf_object.get("/UF") != _UAF_PAYLOAD_NAME:
                raise ValueError(f"PDF 必须包含唯一且文件名正确的 {_UAF_PAYLOAD_NAME} 附件")
            records = _parse_uaf_payload(payloads[0].content)
            source.seek(0)
            with pymupdf.open(stream=source.read(), filetype="pdf") as document:
                for index, page in enumerate(document, 1):
                    if _UAF_WATERMARK not in re.sub(r"\s+", "", page.get_text()):
                        raise ValueError(f"PDF 第 {index} 页无法识别 UAF 水印文字")
    except (PyPdfError, KeyError, AttributeError, TypeError, RuntimeError, csv.Error) as error:
        raise ValueError(f"无法读取 UAF PDF：{error}") from error

    archive = {}
    subject_keys = {name: key for key, name in ASSIGNMENT_SUBJECT_NAMES.items()}
    for index, (subject, date, content, tags) in enumerate(records):
        archive.setdefault(subject_keys.get(subject, subject), []).append({
            "assignment": content,
            "date_modified": date,
            "tags": tags,
            "uaf_subject": subject,
            "uaf_order": index,
        })
    return _validate_assignment_archive(archive)


def _validate_assignment_archive(raw):
    groups = [raw] if isinstance(raw, dict) else raw
    if not isinstance(groups, list) or any(not isinstance(group, dict) for group in groups):
        raise ValueError("作业档案必须按科目分组")
    archive = {}
    for group in groups:
        for subject, items in group.items():
            if not subject.strip() or not isinstance(items, list):
                raise ValueError("科目名称不能为空，且每科作业须为列表")
            if subject in archive:
                raise ValueError(f"档案包含重复的科目“{subject}”")
            for index, item in enumerate(items, 1):
                location = f"科目“{subject}”第 {index} 项作业"
                if isinstance(item, dict):
                    content = item.get("assignment")
                    for key in ("hide", "secondary", "ignore_prefix", "ignore_suffix"):
                        if key in item and not isinstance(item[key], bool):
                            raise ValueError(f"{location}的 {key} 必须为布尔值")
                    try:
                        normalize_schedule(item.get("schedule"))
                        if "tags" in item:
                            _validate_uaf_tags(item["tags"])
                        if item.get("date_modified") not in (None, ""):
                            _validate_uaf_date(item["date_modified"])
                    except ValueError as error:
                        raise ValueError(f"{location}：{error}") from error
                else:
                    content = item
                if not isinstance(content, str) or not content.strip():
                    raise ValueError(f"{location}的正文须为非空文本")
            archive[subject] = items
    return archive


def _read_archive_json(path):
    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"JSON 字段“{key}”重复")
            result[key] = value
        return result

    raw = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys)
    # 写入前检查非有限数值和无法编码的 Unicode
    json.dumps(raw, allow_nan=False, ensure_ascii=False).encode("utf-8")
    return raw


def _read_json_archive(path):
    return _validate_assignment_archive(_read_archive_json(path))


def _validate_config_archive(path):
    raw = _read_archive_json(path)
    if isinstance(raw, list):
        if any(not isinstance(item, dict) for item in raw):
            raise ValueError("旧版配置档案必须包含配置对象")
        sections = [item["config"] for item in raw if "config" in item]
    else:
        sections = [raw.get("config", raw)] if isinstance(raw, dict) else []
    if not sections or any(not isinstance(section, dict) for section in sections):
        raise ValueError("配置档案必须包含配置对象")
    known_fields = DEFAULT_CONFIG.keys() | {
        "font_color", "title_width", "title_length", "section_spacing",
        "display_range_left", "display_range_right", "display_range_top", "display_range_bottom",
    }
    for section in sections:
        if section and not known_fields.intersection(section):
            raise ValueError("JSON 文件中没有可识别的配置项")
        for key in DEFAULT_CONFIG.keys() & section.keys():
            expected = type(DEFAULT_CONFIG[key])
            value = section[key]
            if expected is int:
                valid = type(value) in (int, float)
            else:
                valid = isinstance(value, expected)
            if not valid:
                raise ValueError(f"配置项“{key}”的数据类型无效")


def _uaf_assignments(raw, backup_date):
    groups = [raw] if isinstance(raw, dict) else raw
    if not isinstance(groups, list):
        raise ValueError("作业档案必须按科目分组")

    assignments = []
    original_order = []
    for group in groups:
        if not isinstance(group, dict):
            raise ValueError("科目分组必须是 JSON 对象")
        for subject, items in group.items():
            name = ASSIGNMENT_SUBJECT_NAMES.get(subject, subject)
            if not isinstance(items, list):
                raise ValueError(f"科目“{name}”的作业必须是列表")
            for index, item in enumerate(items, 1):
                location = f"科目“{name}”第 {index} 项作业"
                if not 1 <= len(name) <= 200:
                    raise ValueError(f"{location}的科目名称须为 1 至 200 个字符")
                if isinstance(item, dict):
                    content, tags = item.get("assignment"), item.get("tags", [])
                    modified = item.get("date_modified")
                    uaf_subject = item.get("uaf_subject", name)
                    uaf_order = item.get("uaf_order")
                else:
                    content, tags = item, []
                    modified = None
                    uaf_subject, uaf_order = name, None
                if not isinstance(uaf_subject, str) or not 1 <= len(uaf_subject) <= 200:
                    raise ValueError(f"{location}的科目名称须为 1 至 200 个字符")
                if not isinstance(content, str) or not 1 <= len(content) <= 2000:
                    raise ValueError(f"{location}的正文须为 1 至 2000 个字符")
                try:
                    _validate_uaf_tags(tags)
                except ValueError as error:
                    raise ValueError(f"{location}：{error}") from error
                if modified is None or modified == "":
                    assignment_date = backup_date.isoformat()
                else:
                    try:
                        _validate_uaf_date(modified)
                    except ValueError as error:
                        raise ValueError(f"{location}的修改时间不符合 UAF 日期格式") from error
                    assignment_date = modified
                assignments.append((uaf_subject, assignment_date, content, ";".join(tags)))
                original_order.append(uaf_order)
    if not assignments:
        raise ValueError("没有可导出的作业")
    if all(type(index) is int for index in original_order) and sorted(original_order) == list(range(len(assignments))):
        return [record for _, record in sorted(zip(original_order, assignments))]
    return assignments


def export_uaf_pdf(raw, output_path, backup_date):
    from PySide6.QtCore import QBuffer, QIODevice, QMarginsF, QSaveFile, QSizeF
    from PySide6.QtGui import QPageSize, QPdfWriter, QTextDocument, QTextOption

    if output_path.suffix.lower() != ".pdf":
        raise ValueError("UAF 文件名须以 .pdf 结尾")
    try:
        import pymupdf
    except ImportError as error:
        raise ValueError("生成 UAF PDF 需要 PyMuPDF") from error

    assignments = _uaf_assignments(raw, backup_date)
    payload_buffer = io.StringIO(newline="")
    payload_buffer.write(_UAF_HEADER + "\n")
    # 为所有数据字段加引号，包括含独立 CR 的字段
    writer = csv.writer(payload_buffer, lineterminator="\n", quoting=csv.QUOTE_ALL)
    writer.writerows(assignments)
    payload = payload_buffer.getvalue().encode("utf-8")

    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    pdf_writer = QPdfWriter(buffer)
    pdf_writer.setResolution(72)
    pdf_writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    pdf_writer.setPageMargins(QMarginsF(16, 16, 16, 16))
    pdf_writer.setTitle("作业")

    font = QFont("Microsoft YaHei")
    font.setPixelSize(12)
    document = QTextDocument()
    document.setDefaultFont(font)
    options = document.defaultTextOption()
    options.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    document.setDefaultTextOption(options)
    document.setPlainText(
        "\n\n".join(
            f"科目：{subject}\n日期：{date}\n{content}\n标签：{tags}"
            for subject, date, content, tags in assignments
        ).replace("\r\n", "\n").replace("\r", "\n")
    )

    page = pdf_writer.pageLayout().paintRectPixels(pdf_writer.resolution())
    header_height = 26
    body_height = page.height() - header_height
    document.setPageSize(QSizeF(page.width(), body_height))
    painter = QPainter()
    if not painter.begin(pdf_writer):
        raise OSError("无法创建 PDF 页面")
    try:
        for index in range(document.pageCount()):
            if index and not pdf_writer.newPage():
                raise OSError("无法创建 PDF 续页")
            painter.setFont(font)
            painter.setPen(QColor("#444444"))
            painter.drawText(QPointF(4, 13), _UAF_WATERMARK)
            page_top = index * body_height
            body = QRectF(0, page_top, page.width(), body_height)
            painter.save()
            painter.translate(0, header_height - page_top)
            painter.setClipRect(body)
            document.drawContents(painter, body)
            painter.restore()
    finally:
        painter.end()
    buffer.close()

    attachment = _UAF_PAYLOAD_NAME
    try:
        with pymupdf.open(stream=bytes(buffer.data()), filetype="pdf") as pdf:
            stream = pdf.embfile_add(attachment, payload, filename=attachment, ufilename=attachment)
            pdf.xref_set_key(stream, "Subtype", "/text#2Fcsv")
            result = pdf.tobytes()
    except (RuntimeError, ValueError) as error:
        raise ValueError(f"无法嵌入 UAF 作业数据：{error}") from error

    target = QSaveFile(str(output_path))
    if not target.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(target.errorString())
    if target.write(result) != len(result) or not target.commit():
        raise OSError(target.errorString())


from runtime import (
    acquire_single_instance,
    activate_window,
    close_shutdown_event,
    create_dashboard_page_event,
    create_shutdown_event,
    enable_high_dpi,
    notify_config_saved,
    request_main_action,
    set_splash_event,
    shutdown_requested,
    show_restart_notification,
    show_windows_notification,
    update_display_startup,
    wait_for_dashboard_page,
    wait_for_shutdown,
)


ACCENT = "#315E7D"

PROJECT_URL = "https://github.com/AUimpostor/Homework-Manager"
GITHUB_RELEASES_API_URL = (
    "https://api.github.com/repos/AUimpostor/Homework-Manager/releases"
)
PRERELEASE_NOTICE = (
    "不推荐使用 Beta 版本，除非你希望格外参与先进构建，"
    "因为它们可能在某些部分存在缺陷"
)

_VERSION_STAGE_RANK = {
    "dev": 0, "alpha": 1, "a": 1, "beta": 2, "b": 2,
    "pre": 3, "preview": 3, "rc": 4,
}


def _release_version_key(text):
    """把 1.6 Beta 5、v1.6.0-beta.5 等写法归一化为可比较的键"""
    value = str(text or "").strip().split("+", 1)[0]
    if value[:1].lower() == "v":
        value = value[1:]
    match = re.match(r"\d+(?:\.\d+)*", value)
    numbers = ()
    if match:
        numbers = tuple(int(part) for part in match.group(0).split("."))
        value = value[match.end():]
    prerelease = tuple(
        (word.lower(), int(number) if number else 0)
        for word, number in re.findall(r"([A-Za-z]+)\s*[.\-_ ]?\s*(\d*)", value)
    )
    return numbers, prerelease


def _compare_release_versions(left, right):
    """按版本号大小比较，返回 -1、0 或 1"""
    left_key = _release_version_key(left)
    right_key = _release_version_key(right)
    length = max(len(left_key[0]), len(right_key[0]))
    left_numbers = left_key[0] + (0,) * (length - len(left_key[0]))
    right_numbers = right_key[0] + (0,) * (length - len(right_key[0]))
    if left_numbers != right_numbers:
        return 1 if left_numbers > right_numbers else -1
    if left_key[1] == right_key[1]:
        return 0
    if not left_key[1]:
        return 1
    if not right_key[1]:
        return -1

    def stage(key):
        word, number = key[0]
        return _VERSION_STAGE_RANK.get(word, 5), number

    left_stage = stage(left_key[1])
    right_stage = stage(right_key[1])
    if left_stage == right_stage:
        return 0
    return 1 if left_stage > right_stage else -1



WINDOW_TITLE = "Homework Manager 现代仪表盘"
CAPTION_HEIGHT = 32
CAPTION_BUTTON_WIDTH = 46
RESIZE_HIT_WIDTH = 8

REFERENCE_WIDTH = 1920
REFERENCE_HEIGHT = 1080
MIN_UI_SCALE = 0.9
MAX_UI_SCALE = 1.8

# 页面切换或浮窗呼出后短暂屏蔽鼠标输入的时长入口与页面内部按钮可能位置重叠，
# 若不屏蔽，切换瞬间的后续点击会落到新页面按钮上造成误触
INPUT_LOCK_MS = 240

# 同一按钮在该时长内的重复点击会被忽略，避免双击或按钮将消失时的重复操作
CLICK_DEBOUNCE_MS = 150


def _standard_button_color():
    application = QApplication.instance()
    if application is None:
        return "#F0F0F0"
    return application.palette().color(QPalette.ColorRole.Button).name()


APPLICATION_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
CONFIG_FILE = data_directory(APPLICATION_DIR) / "config.json"
DASHBOARD_BUILTIN_DIR = Path(__file__).resolve().parent / "built-in_component"
DASHBOARD_PAGE_DIR = DASHBOARD_BUILTIN_DIR / "pages"
LICENSE_BUNDLE_DIR = (
    Path(getattr(sys, "_MEIPASS", APPLICATION_DIR)) / "distribution-licenses"
    if getattr(sys, "frozen", False)
    else APPLICATION_DIR
)
def enable_touch_scrolling(scroll_area):
    """启用 QScrollArea 的触屏拖动及惯性滚动"""
    QScroller.grabGesture(
        scroll_area.viewport(),
        QScroller.ScrollerGestureType.TouchGesture,
    )


class _AutoHideScrollBars(QObject):
    IDLE_TIMEOUT_MS = 900
    COLLAPSED_EXTENT = 2
    # 折叠后仅剩 2px 宽，原生浅灰滑块在白底上几乎不可见，
    # 折叠态需换用更深的颜色保证可辨识度
    COLLAPSED_HANDLE_COLOR = "#4B4B4B"
    HIT_TOLERANCE = 3

    def __init__(self, scroll_area):
        super().__init__(scroll_area)
        self._scroll_area = scroll_area
        self._base_stylesheet = scroll_area.styleSheet()
        self._viewport = scroll_area.viewport()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self.IDLE_TIMEOUT_MS)
        self._timer.timeout.connect(self._hide)
        self._scrollbars = []
        self._collapsed = True

        self._viewport.setMouseTracking(True)
        self._viewport.installEventFilter(self)
        scroll_area.setMouseTracking(True)
        scroll_area.installEventFilter(self)
        watched_parents = [self._viewport, scroll_area]
        for scrollbar, policy, orientation in (
            (
                scroll_area.verticalScrollBar(),
                scroll_area.verticalScrollBarPolicy(),
                Qt.Orientation.Vertical,
            ),
            (
                scroll_area.horizontalScrollBar(),
                scroll_area.horizontalScrollBarPolicy(),
                Qt.Orientation.Horizontal,
            ),
        ):
            scrollbar.setMouseTracking(True)
            scrollbar.installEventFilter(self)
            scrollbar.sliderPressed.connect(self._show)
            scrollbar.sliderReleased.connect(self._schedule_hide)
            scrollbar_parent = scrollbar.parentWidget()
            if (
                scrollbar_parent is not None
                and scrollbar_parent not in watched_parents
            ):
                scrollbar_parent.setMouseTracking(True)
                scrollbar_parent.installEventFilter(self)
                watched_parents.append(scrollbar_parent)
            if policy != Qt.ScrollBarPolicy.ScrollBarAlwaysOff:
                object_name = "autoHideScrollBar{}".format(id(scrollbar))
                scrollbar.setObjectName(object_name)
                extent = (
                    scrollbar.sizeHint().width()
                    if orientation == Qt.Orientation.Vertical
                    else scrollbar.sizeHint().height()
                )
                self._scrollbars.append(
                    (scrollbar, orientation, max(1, extent), object_name)
                )
        self._apply_extents()

    def _apply_extents(self):
        rules = []
        extents = []
        for scrollbar, orientation, expanded_extent, object_name in self._scrollbars:
            extent = (
                expanded_extent
                if not self._collapsed
                else self.COLLAPSED_EXTENT
            )
            extents.append((scrollbar, orientation, extent, object_name))
            if orientation == Qt.Orientation.Vertical:
                direction = "vertical"
                size_rule = "width: {}px;".format(extent)
            else:
                direction = "horizontal"
                size_rule = "height: {}px;".format(extent)
            selector = "QScrollBar#{}".format(object_name)
            if self._collapsed:
                # 仅给 handle 设颜色时，Qt 仍会用原生样式绘制整条滚动条，
                # 因此必须同时清掉槽道与翻页区域背景，才会走自绘路径
                rules.append(
                    "{0}:{1} {{ {2} background: transparent; }}".format(
                        selector,
                        direction,
                        size_rule,
                    )
                )
                rules.append(
                    "{0}::handle:{1} {{ background: {2}; border: none; border-radius: 0px; }}".format(
                        selector,
                        direction,
                        self.COLLAPSED_HANDLE_COLOR,
                    )
                )
                rules.append(
                    "{0}::add-line:{1}, {0}::sub-line:{1} {{ {2}: 0px; background: transparent; }}".format(
                        selector,
                        direction,
                        "height" if direction == "vertical" else "width",
                    )
                )
                rules.append(
                    "{0}::add-page:{1}, {0}::sub-page:{1} {{ background: transparent; }}".format(
                        selector,
                        direction
                    )
                )
            else:
                rules.append(
                    "{}:{} {{ {} }}".format(selector, direction, size_rule)
                )
        if rules:
            stylesheet = "\n".join(
                item for item in (self._base_stylesheet, "\n".join(rules)) if item
            )
            self._scroll_area.setStyleSheet(stylesheet)
            for scrollbar, orientation, extent, _object_name in extents:
                container = scrollbar.parentWidget()
                if orientation == Qt.Orientation.Vertical:
                    container.setFixedWidth(extent)
                else:
                    container.setFixedHeight(extent)

    def eventFilter(self, watched, event):
        event_type = event.type()
        if event_type == QEvent.Type.Wheel:
            if self._is_over_scrollbar(QCursor.pos()):
                self._show()
        elif event_type in (
            QEvent.Type.Enter,
            QEvent.Type.MouseMove,
            QEvent.Type.MouseButtonPress,
        ):
            global_position = (
                QCursor.pos()
                if event_type == QEvent.Type.Enter
                else event.globalPosition().toPoint()
            )
            if self._is_over_scrollbar(global_position):
                self._show()
        elif event_type == QEvent.Type.Leave:
            self._schedule_hide()
        return super().eventFilter(watched, event)

    def _is_over_scrollbar(self, global_position):
        position = self._scroll_area.mapFromGlobal(global_position)
        for scrollbar, orientation, _extent, _object_name in self._scrollbars:
            scrollbar_position = scrollbar.mapFrom(self._scroll_area, position)
            hit_area = scrollbar.rect()
            if orientation == Qt.Orientation.Vertical:
                hit_area.adjust(-self.HIT_TOLERANCE, 0, self.HIT_TOLERANCE, 0)
            else:
                hit_area.adjust(0, -self.HIT_TOLERANCE, 0, self.HIT_TOLERANCE)
            if hit_area.contains(scrollbar_position):
                return True
        return False

    def _show(self, *_args):
        self._timer.start()
        if self._collapsed:
            self._collapsed = False
            self._apply_extents()

    def _schedule_hide(self, *_args):
        self._timer.start()

    def _hide(self):
        if not self._collapsed:
            self._collapsed = True
            self._apply_extents()


def enable_auto_hide_scrollbars(scroll_area):
    scroll_area._auto_hide_scrollbars = _AutoHideScrollBars(scroll_area)


class _ClickDebouncer(QObject):
    """短时间内忽略对同一按钮的重复点击，避免双击或按钮将消失时的重复操作"""

    def __init__(self, application):
        super().__init__(application)
        self._last_button = None
        self._last_time = 0.0
        application.installEventFilter(self)

    def eventFilter(self, watched, event):
        event_type = event.type()
        if event_type == QEvent.Type.MouseButtonDblClick:
            # QWidget 默认把双击转成按下，按钮会因此触发两次；直接吞掉整个双击
            if self._resolve_button(watched) is not None:
                return True
        elif event_type == QEvent.Type.MouseButtonPress:
            button = self._resolve_button(watched)
            if button is not None:
                now = time.monotonic()
                if (
                    button is self._last_button
                    and (now - self._last_time) * 1000 < CLICK_DEBOUNCE_MS
                ):
                    return True
                self._last_button = button
                self._last_time = now
        return super().eventFilter(watched, event)

    @staticmethod
    def _resolve_button(watched):
        widget = watched if isinstance(watched, QWidget) else None
        while widget is not None:
            if isinstance(widget, QAbstractButton):
                return widget
            widget = widget.parentWidget()
        return None


class _ContentWidthScrollArea(QScrollArea):
    """QScrollArea 让内部 widget 仅水平跟随视口宽度，高度由 widget 自身决定

    Qt 默认的 ``setWidgetResizable(True)`` 会在视口缩放时把内部 widget 强制
    resize 到与视口同高，当内部是 QStackedWidget 且各页内容多少不同步时，
    会把短页面也撑到视口高度，滚动条拖到底出现大片空白
    该子类只对内部 widget 设置宽度，让其高度保持自己的 sizeHint，
    这样滚动条总高度才会与实际内容高度一致
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._height_refresh = None

    def setHeightRefreshCallback(self, callback):
        """设置视口宽度变化后需要同步刷新内容高度的回调"""
        self._height_refresh = callback

    def resizeEvent(self, event):
        super().resizeEvent(event)
        widget = self.widget()
        if widget is not None:
            # 仅同步宽度，高度交给 widget 自身的 sizePolicy / fixedSize
            widget.setFixedWidth(self.viewport().width())
            widget.updateGeometry()
            # 等事件循环空闲时 layout 已根据新宽度重新算过，再刷新高度
            if self._height_refresh is not None:
                QTimer.singleShot(0, self._height_refresh)


RESTART_REQUIRED_CONFIG_KEYS = (
    "open_action",
    "tray_click_action",
    "tray_menu_action_order",
    "tray_menu_visible_actions",
    "dashboard_full_acrylic",
)

# 动画参数的界面元数据：标签、滑块范围、单位后缀、行说明
ANIMATION_PARAMETER_UI = {
    "scroll_start_delay": (
        "首次滚动前停顿", 1, 5000, " ms",
        "开始滚动前的等待时长，数值越大启动越慢",
    ),
    "scroll_step_interval": (
        "滚动间隔", 1, 200, " ms",
        "两步滚动之间的时间间隔，数值越小滚动越流畅",
    ),
    "scroll_step_size": (
        "每次滚动幅度", 1, 30, " px",
        "每一步滚动的距离，数值越大滚动越快",
    ),
    "scroll_end_pause": (
        "滚动到末尾停留", 1, 5000, " ms",
        "滚动到末尾后停留的时长",
    ),
    "restart_pause": (
        "回到顶部后停留", 1, 5000, " ms",
        "回到顶部后重新开始前的等待时长",
    ),
    "fade_interval": (
        "淡入淡出间隔", 1, 200, " ms",
        "淡入、淡出每一步之间的时间间隔",
    ),
    "fade_step": (
        "淡入淡出步长", 1, 100, " %",
        "每一步变化的不透明度，数值越大过渡越快",
    ),
    "seamless_start_delay": (
        "首次滚动前停顿", 1, 5000, " ms",
        "开始滚动前的等待时长，数值越大启动越慢",
    ),
    "seamless_step_interval": (
        "滚动间隔", 1, 200, " ms",
        "两步滚动之间的时间间隔，数值越小滚动越流畅",
    ),
    "seamless_step_size": (
        "每次滚动幅度", 1, 30, " px",
        "每一步滚动的距离，数值越大滚动越快",
    ),
    "seamless_loop_pause": (
        "循环重置停顿", 0, 5000, " ms",
        "一轮内容滚完后重置前的停顿",
    ),
    "seamless_loop_gap_permill": (
        "循环间留空", 1, 300, " ‰",
        "两轮内容之间的空白间距，数值越大间隔越明显",
    ),
}

TITLE_THEME_PARAMETER_UI = {
    "title_outline_opacity": (
        "描边透明度", 0, 100, " %",
        "数值越高，色块描边越接近主题颜色",
    ),
    "title_guide_line_width_permill": (
        "标题引导线宽度", 1, 1000, " ‰",
        "相对于显示器宽度设置标题右侧色块宽度",
    ),
}


def compute_ui_scale(screen):
    if screen is None:
        return 1.0
    resolution = screen.geometry()
    if resolution.width() <= 0 or resolution.height() <= 0:
        return 1.0
    # Scale from both axes while respecting usable screen area; the clamp keeps
    # compact displays legible and prevents oversized controls on 4K panels.
    ratio = min(resolution.width() / REFERENCE_WIDTH, resolution.height() / REFERENCE_HEIGHT)
    return max(MIN_UI_SCALE, min(MAX_UI_SCALE, ratio))


def _target_screen():
    return QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()


def _font_glyph_icon(glyph, color, size):
    """用 MDL2 字体单独绘制图标，避免与界面文字共用字体"""
    size = max(1, round(size))
    device_pixel_ratio = 2
    pixmap = QPixmap(size * device_pixel_ratio, size * device_pixel_ratio)
    pixmap.setDevicePixelRatio(device_pixel_ratio)
    pixmap.fill(Qt.GlobalColor.transparent)

    font = QFont("Segoe MDL2 Assets")
    font.setPixelSize(max(1, round(size * 0.85)))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    painter.setFont(font)
    painter.setPen(QColor(color))
    painter.drawText(
        QRectF(0, 0, size, size),
        Qt.AlignmentFlag.AlignCenter,
        glyph,
    )
    painter.end()
    return QIcon(pixmap)


class ShutdownBridge(QObject):
    requested = Signal()


class PageRequestBridge(QObject):
    requested = Signal(str)


class PressScaleEffect(QGraphicsEffect):
    def __init__(self):
        super().__init__()
        self._press_scale = 1.0

    @Property(float)
    def pressScale(self):
        return self._press_scale

    @pressScale.setter
    def pressScale(self, value):
        self._press_scale = value
        self.update()

    def draw(self, painter):
        offset = QPoint()
        pixmap = self.sourcePixmap(Qt.CoordinateSystem.LogicalCoordinates, offset)
        center = self.boundingRect().center()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.translate(center)
        painter.scale(self._press_scale, self._press_scale)
        painter.translate(-center)
        painter.drawPixmap(offset, pixmap)
        painter.restore()


class PressScaleController(QObject):
    """按压反馈：鼠标靠按住时长，触屏靠最小可见时长补足"""

    MIN_VISIBLE_PRESS_MS = 90

    def __init__(self, widget):
        super().__init__(widget)
        self._effect = PressScaleEffect()
        widget.setGraphicsEffect(self._effect)
        self._effect.setEnabled(False)
        self._animation = QPropertyAnimation(self._effect, b"pressScale", self)
        self._animation.finished.connect(self._on_animation_finished)
        self._press_clock = QElapsedTimer()
        self._press_position = QPoint()
        self._pressed = False
        self._release_timer = QTimer(self)
        self._release_timer.setSingleShot(True)
        self._release_timer.timeout.connect(self._release)
        widget.installEventFilter(self)

    def _animate_to(self, scale, duration):
        self._animation.stop()
        self._effect.setEnabled(True)
        self._animation.setStartValue(self._effect.pressScale)
        self._animation.setEndValue(scale)
        self._animation.setDuration(duration)
        self._animation.start()

    def _on_animation_finished(self):
        if abs(self._effect.pressScale - 1.0) < 0.001:
            self._effect.setEnabled(False)

    def _notify_pressed(self, pressed):
        """按压态开始/结束（含最小可见时长补足后）的回调"""

    def _begin_press(self, position):
        self._release_timer.stop()
        self._press_clock.restart()
        self._press_position = position
        self._pressed = True
        self._animate_to(0.97, 30)
        self._notify_pressed(True)

    def _release(self, duration=60):
        self._pressed = False
        self._animate_to(1.0, duration)
        self._notify_pressed(False)

    def _cancel_press(self):
        self._release_timer.stop()
        self._release(30)

    def eventFilter(self, watched, event):
        event_type = event.type()
        if event_type == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.LeftButton:
                self._begin_press(event.globalPosition().toPoint())
        elif event_type == QEvent.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.LeftButton and self._pressed:
                # 触屏点击的 press/release 间隔只有几毫秒，补足到可感知时长再回弹
                remaining = self.MIN_VISIBLE_PRESS_MS - self._press_clock.elapsed()
                if remaining > 0:
                    self._pressed = False
                    self._release_timer.start(remaining)
                else:
                    self._release()
        elif event_type == QEvent.Type.MouseMove and self._pressed:
            # 触屏合成的移动不算拖动，避免手指轻微滑动就吃掉点击反馈
            real_mouse = event.source() == Qt.MouseEventSource.MouseEventNotSynthesized
            moved = (
                event.globalPosition().toPoint() - self._press_position
            ).manhattanLength()
            if real_mouse and moved >= QApplication.startDragDistance():
                # 判定为拖动/滚动，撤销这次按压反馈
                self._cancel_press()
        return super().eventFilter(watched, event)


class PageRevealOverlay(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._backdrop = QPixmap()
        self._snapshot = QPixmap()
        self._reveal_scale = 1.0
        self._reveal_opacity = 1.0
        self.hide()

    def set_images(self, backdrop, snapshot):
        self._backdrop = backdrop
        self._snapshot = snapshot
        self.update()

    def clear_images(self):
        self._backdrop = QPixmap()
        self._snapshot = QPixmap()

    @Property(float)
    def revealScale(self):
        return self._reveal_scale

    @revealScale.setter
    def revealScale(self, value):
        self._reveal_scale = value
        self.update()

    @Property(float)
    def revealOpacity(self):
        return self._reveal_opacity

    @revealOpacity.setter
    def revealOpacity(self, value):
        self._reveal_opacity = value
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        # 替换窗口像素，让快照的透明区域直接露出 DWM 背景
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(event.rect(), Qt.GlobalColor.transparent)
        if not self._backdrop.isNull():
            painter.drawPixmap(0, 0, self._backdrop)
        if self._snapshot.isNull():
            painter.end()
            return
        painter.setOpacity(self._reveal_opacity)
        center = QPointF(self.rect().center())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.translate(center)
        painter.scale(self._reveal_scale, self._reveal_scale)
        painter.translate(-center)
        painter.drawPixmap(0, 0, self._snapshot)
        painter.end()


class InputGuard(QWidget):
    """短时覆盖窗口的透明遮罩，只负责吞掉鼠标误触，不绘制任何内容"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hide()

    def paintEvent(self, event):
        pass


class CaptionButton(QPushButton):
    def __init__(self, glyph, object_name, parent=None):
        super().__init__(glyph, parent)
        self.setObjectName(object_name)
        self.setCursor(Qt.CursorShape.ArrowCursor)

    def apply_scale(self, scale, height):
        self.setFixedSize(max(1, round(CAPTION_BUTTON_WIDTH * scale)), height)
        font = QFont("Segoe MDL2 Assets")
        font.setPixelSize(max(8, round(10 * scale)))
        self.setFont(font)

    def set_glyph(self, glyph):
        self.setText(glyph)


class PopupPageTransition(QWidget):
    """短暂覆盖顶层浮窗页面切换的快照层"""

    def __init__(self, outgoing, incoming, direction, parent=None):
        super().__init__(parent)
        self._outgoing = outgoing
        self._incoming = incoming
        self._direction = direction
        self._progress = 0.0
        popup = parent.parent() if parent is not None else None
        self._scale = max(0.9, getattr(popup, "_scale", 1.0))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    @Property(float)
    def progress(self):
        return self._progress

    @progress.setter
    def progress(self, value):
        self._progress = value
        self.update()

    def paintEvent(self, event):
        if self._outgoing.isNull() or self._incoming.isNull():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        distance = max(round(18 * self._scale),
                       round(self.width() * 0.035))
        shift = round(distance * self._progress)
        sign = -1 if self._direction == "next" else 1
        painter.setOpacity(1.0 - 0.28 * self._progress)
        painter.drawPixmap(sign * shift, 0, self._outgoing)
        painter.setOpacity(0.72 + 0.28 * self._progress)
        painter.drawPixmap(-sign * (distance - shift), 0, self._incoming)
        painter.end()


class PopupBackButton(CaptionButton):
    """绘制可循环平移的返回箭头"""

    def __init__(self, object_name, parent=None):
        super().__init__("", object_name, parent)
        self._arrow_offset = 0.0
        self._arrow_font = QFont("Segoe MDL2 Assets")
        self._arrow_left_padding = 18

    def apply_scale(self, scale, height):
        super().apply_scale(scale, height)
        self._arrow_font.setPixelSize(max(8, round(10 * scale)))
        self._arrow_left_padding = round(18 * scale)

    @Property(float)
    def arrowOffset(self):
        return self._arrow_offset

    @arrowOffset.setter
    def arrowOffset(self, value):
        self._arrow_offset = value
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setFont(self._arrow_font)
        color = QColor("#ffffff" if self.underMouse() or
                       self.property("popupClosing") else "#242328")
        painter.setPen(color)
        center_x = self._arrow_left_padding + QFontMetrics(
            self._arrow_font
        ).horizontalAdvance("\uE72B") / 2
        advance = self.width()
        x = center_x - self._arrow_offset
        for arrow_x in (x - advance, x, x + advance):
            painter.drawText(
                QRectF(arrow_x - 4, 0, advance, self.height()),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                "\uE72B",
            )
        painter.end()


class TitleBar(QWidget):
    """自绘标题栏：承载标题和最小化/最大化/关闭按钮"""

    def __init__(self, window, parent=None):
        super().__init__(parent or window)
        self.setObjectName("titleBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._window = window
        self._settings_mode = False

        self._title = QLabel("仪表盘")
        self._title.setObjectName("captionTitle")
        self._title.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self._title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self._leading_area = QWidget()
        self._leading_area.setObjectName("titleBarLeading")
        self._leading_layout = QHBoxLayout(self._leading_area)
        self._leading_layout.setContentsMargins(0, 0, 0, 0)
        self._leading_layout.setSpacing(0)
        self._back = CaptionButton("\uE72B", "settingsBackCaption")
        self._back.clicked.connect(self._window._navigate_back)
        self._back.hide()
        self._leading_layout.addWidget(self._back)
        self._leading_layout.addWidget(self._title, 0, Qt.AlignmentFlag.AlignVCenter)
        self._caption_title_spacer = QWidget(self)
        self._caption_title_spacer.setFixedWidth(0)

        self._minimize = CaptionButton("\uE921", "captionButton")
        self._maximize = CaptionButton("\uE922", "captionButton")
        self._close = CaptionButton("\uE8BB", "captionClose")
        self._minimize.setToolTip("最小化")
        self._maximize.setToolTip("最大化")
        self._close.setToolTip("关闭")
        self._minimize.clicked.connect(self._window.showMinimized)
        self._maximize.clicked.connect(self._toggle_maximize)
        self._close.clicked.connect(self._window.close)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._leading_area, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addStretch(1)
        layout.addWidget(self._minimize)
        layout.addWidget(self._maximize)
        layout.addWidget(self._close)
        self._layout = layout

        self.apply_scale(1.0)

    def _toggle_maximize(self):
        if self._window.isMaximized():
            self._window.showNormal()
        else:
            self._window.showMaximized()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self._window.windowHandle()
            if handle is not None and handle.startSystemMove():
                event.accept()
                return
            self._drag_offset = (
                event.globalPosition().toPoint()
                - self._window.frameGeometry().topLeft()
            )
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (
            getattr(self, "_drag_offset", None) is not None
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            self._window.move(
                event.globalPosition().toPoint() - self._drag_offset
            )
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._toggle_maximize()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def apply_scale(self, scale):
        height = max(24, round(CAPTION_HEIGHT * scale))
        margin_x = max(4, round(12 * scale))

        self.setFixedHeight(height)
        self._layout.setContentsMargins(0 if self._settings_mode else margin_x, 0, 0, 0)
        self._leading_layout.setSpacing(round(12 * scale))

        title_font = QFont()
        title_font.setFamilies(["Segoe UI", "Microsoft YaHei UI"])
        title_font.setPixelSize(max(9, round(12 * scale)))
        self._title.setFont(title_font)

        for button in (self._back, self._minimize, self._maximize, self._close):
            button.apply_scale(scale, height)

    def set_settings_mode(self, enabled, sidebar_width=None):
        self._back.setVisible(enabled)
        if enabled:
            self._layout.setContentsMargins(0, 0, 0, 0)
            if sidebar_width is not None:
                self._leading_area.setFixedWidth(max(1, sidebar_width))
            current_page = self._window._active_page
            collapsed = self._window._sidebar_collapsed
            if collapsed:
                self._leading_layout.removeWidget(self._title)
                self._layout.removeWidget(self._caption_title_spacer)
                self._caption_title_spacer.setFixedWidth(
                    round(24 * self._window._scale)
                )
                self._layout.insertWidget(
                    self._layout.indexOf(self._leading_area) + 1,
                    self._caption_title_spacer,
                )
                self._layout.insertWidget(
                    self._layout.indexOf(self._caption_title_spacer) + 1,
                    self._title,
                    0,
                    Qt.AlignmentFlag.AlignVCenter,
                )
            else:
                self._layout.removeWidget(self._title)
                self._layout.removeWidget(self._caption_title_spacer)
                self._title.setParent(self._leading_area)
                self._leading_layout.addWidget(
                    self._title, 0, Qt.AlignmentFlag.AlignVCenter
                )
        else:
            self._layout.removeWidget(self._title)
            self._layout.removeWidget(self._caption_title_spacer)
            self._title.setParent(self._leading_area)
            self._leading_layout.addWidget(
                self._title, 0, Qt.AlignmentFlag.AlignVCenter
            )
            self._leading_area.setMinimumWidth(0)
            self._leading_area.setMaximumWidth(16777215)
            self._layout.setContentsMargins(max(4, round(12 * self._window._scale)), 0, 0, 0)
        self._settings_mode = enabled
        self._position_overlay()

    def _position_overlay(self):
        self.setGeometry(
            0, 0, self.parentWidget().width(), self.height()
        )
        self.raise_()

    def set_maximized(self, maximized):
        self._maximize.set_glyph("\uE923" if maximized else "\uE922")
        self._maximize.setToolTip("还原" if maximized else "最大化")

class WindowResizeHandler(QObject):
    def __init__(self, window, shell):
        super().__init__(window)
        self._window = window
        self._shell = shell
        self._resize_start = None
        self._cursor_override = False
        QApplication.instance().installEventFilter(self)

    def _resize_edges(self, position):
        edges = Qt.Edges()
        if position.x() < RESIZE_HIT_WIDTH:
            edges |= Qt.Edge.LeftEdge
        if position.x() >= self._shell.width() - RESIZE_HIT_WIDTH:
            edges |= Qt.Edge.RightEdge
        if position.y() < RESIZE_HIT_WIDTH:
            edges |= Qt.Edge.TopEdge
        if position.y() >= self._shell.height() - RESIZE_HIT_WIDTH:
            edges |= Qt.Edge.BottomEdge
        return edges

    def _is_caption_button(self, widget):
        return any(
            widget is button or button.isAncestorOf(widget)
            for button in (
                self._window._title_bar._back,
                self._window._title_bar._minimize,
                self._window._title_bar._maximize,
                self._window._title_bar._close,
            )
        )

    def _update_resize_cursor(self, edges):
        if edges in (
            Qt.Edge.LeftEdge | Qt.Edge.TopEdge,
            Qt.Edge.RightEdge | Qt.Edge.BottomEdge,
        ):
            cursor = Qt.CursorShape.SizeFDiagCursor
        elif edges in (
            Qt.Edge.RightEdge | Qt.Edge.TopEdge,
            Qt.Edge.LeftEdge | Qt.Edge.BottomEdge,
        ):
            cursor = Qt.CursorShape.SizeBDiagCursor
        elif edges & (Qt.Edge.LeftEdge | Qt.Edge.RightEdge):
            cursor = Qt.CursorShape.SizeHorCursor
        elif edges & (Qt.Edge.TopEdge | Qt.Edge.BottomEdge):
            cursor = Qt.CursorShape.SizeVerCursor
        else:
            if self._cursor_override:
                QApplication.restoreOverrideCursor()
                self._cursor_override = False
            return
        if self._cursor_override:
            QApplication.changeOverrideCursor(QCursor(cursor))
        else:
            QApplication.setOverrideCursor(QCursor(cursor))
            self._cursor_override = True

    def _resize_manually(self, position):
        edges, start_position, start_geometry = self._resize_start
        delta = position - start_position
        left, top = start_geometry.left(), start_geometry.top()
        right, bottom = start_geometry.right(), start_geometry.bottom()
        minimum_width = self._window.minimumWidth()
        minimum_height = self._window.minimumHeight()

        if edges & Qt.Edge.LeftEdge:
            left = min(left + delta.x(), right - minimum_width + 1)
        elif edges & Qt.Edge.RightEdge:
            right = max(right + delta.x(), left + minimum_width - 1)
        if edges & Qt.Edge.TopEdge:
            top = min(top + delta.y(), bottom - minimum_height + 1)
        elif edges & Qt.Edge.BottomEdge:
            bottom = max(bottom + delta.y(), top + minimum_height - 1)

        self._window.setGeometry(QRect(QPoint(left, top), QPoint(right, bottom)))

    def eventFilter(self, watched, event):
        if not isinstance(watched, QWidget) or watched.window() is not self._window:
            return super().eventFilter(watched, event)

        if (
            watched is self._window._stack
            and event.type() == QEvent.Type.Resize
        ):
            self._window._position_title_bar()

        home_exit_button = getattr(self._window, "home_exit_button", None)
        if (
            home_exit_button is not None
            and watched is home_exit_button.parentWidget()
            and event.type() == QEvent.Type.Resize
        ):
            self._window._position_home_exit()

        if event.type() == QEvent.Type.Leave:
            if not self._shell.rect().contains(
                self._shell.mapFromGlobal(QCursor.pos())
            ):
                self._update_resize_cursor(Qt.Edges())
            return super().eventFilter(watched, event)

        if event.type() not in (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonRelease,
            QEvent.Type.MouseMove,
        ):
            return super().eventFilter(watched, event)

        position = self._shell.mapFromGlobal(event.globalPosition().toPoint())
        edges = self._resize_edges(position)
        if self._is_caption_button(watched):
            edges = Qt.Edges()
        if (
            event.type() == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
            and edges
            and not (self._window.isMaximized() or self._window.isFullScreen())
        ):
            self._resize_start = (
                edges,
                event.globalPosition().toPoint(),
                self._window.frameGeometry(),
            )
            event.accept()
            return True

        if (
            event.type() == QEvent.Type.MouseMove
            and self._resize_start is not None
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            self._resize_manually(event.globalPosition().toPoint())
            event.accept()
            return True

        if (
            event.type() == QEvent.Type.MouseButtonRelease
            and event.button() == Qt.MouseButton.LeftButton
            and self._resize_start is not None
        ):
            self._resize_start = None
            event.accept()
            return True

        if event.type() == QEvent.Type.MouseMove and self._resize_start is None:
            if self._window.isMaximized() or self._window.isFullScreen():
                self._update_resize_cursor(Qt.Edges())
            else:
                self._update_resize_cursor(edges)
        return super().eventFilter(watched, event)


def _paint_pixel_border(
    widget,
    painter,
    color,
    border_width,
    *,
    left_border=True,
    right_border=True,
    force_single_pixel=False,
):
    dpr = widget.devicePixelRatioF()
    if dpr <= 0:
        return None
    # Keep the outer edge on the widget's actual logical boundary. Rounding
    # width * DPR and converting it back can place the far edge fractionally
    # outside the widget, where Qt clips away its last physical pixel.
    width = float(widget.width())
    height = float(widget.height())
    thickness_px = 1 if force_single_pixel else max(1, int(border_width * dpr + 0.5))
    thickness = thickness_px / dpr
    if width <= 0 or height <= 0 or width <= 2 * thickness or height <= 2 * thickness:
        return None

    painter.fillRect(QRectF(0, 0, width, thickness), color)
    painter.fillRect(
        QRectF(0, height - thickness, width, thickness),
        color,
    )
    if left_border:
        painter.fillRect(
            QRectF(
                0,
                thickness,
                thickness,
                height - 2 * thickness,
            ),
            color,
        )
    if right_border:
        painter.fillRect(
            QRectF(
                width - thickness,
                thickness,
                thickness,
                height - 2 * thickness,
            ),
            color,
        )
    return thickness


class SearchLineEdit(QLineEdit):
    BORDER_WIDTH = 2
    MAX_WIDTH = 520

    def configure_responsive(self, scale=1.0):
        self.setMinimumWidth(0)
        limit = round(self.MAX_WIDTH * scale)
        self.setMaximumWidth(limit)
        self.setFixedHeight(self.fontMetrics().height() + round(12 * scale))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.set_border_width(self.BORDER_WIDTH * scale)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._border_width = self.BORDER_WIDTH

    def set_border_width(self, width):
        width = max(1, round(width))
        if width != self._border_width:
            self._border_width = width
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        # Paint the outline as one surface. The left extension is only used
        # for the animated reveal; the editor always owns its right edge.
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        border = _paint_pixel_border(self, painter, QColor(ACCENT), self._border_width)
        if border is None:
            painter.end()
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._draw_magnifier(painter, border)
        painter.end()

    def _draw_magnifier(self, painter, border):
        height = self.height()
        diameter = max(7.0, height * 0.24)
        handle = diameter * 0.9
        margin = max(4.0, height * 0.19)
        center_x = self.width() - border - margin - handle * 0.4 - diameter / 2
        center_y = height / 2 - handle * 0.3
        pen = QPen(QColor("#6e6a72"))
        pen.setWidthF(max(0.8, height * 0.035))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(
            QRectF(
                center_x - diameter / 2,
                center_y - diameter / 2,
                diameter,
                diameter,
            )
        )
        diagonal = 0.70710678
        offset = diameter / 2 * diagonal
        start = QPointF(center_x - offset, center_y + offset)
        end = QPointF(start.x() - handle * diagonal, start.y() + handle * diagonal)
        painter.drawLine(start, end)


class GlobalSearchPopup(QListWidget):
    activated = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setObjectName("globalSearchResults")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.setMouseTracking(True)
        self.itemClicked.connect(self._activate_item)
        self.itemActivated.connect(self._activate_item)
        self._source = None
        self._row_height = 40
        self._icon_size = 20

    def show_for(self, source, entries, scale):
        self._source = source
        self._row_height = max(32, round(42 * scale))
        self._icon_size = max(16, round(20 * scale))
        self.setIconSize(QSize(self._icon_size, self._icon_size))
        self.setStyleSheet(
            f"""
            QListWidget#globalSearchResults {{
                background: #f2f2f2;
                color: #242328;
                border: 1px solid #7a7a7a;
                border-radius: 0px;
                padding: 0px;
                font-family: "Segoe UI", "Microsoft YaHei UI";
                font-size: {max(10, round(14 * scale))}px;
            }}
            QListWidget#globalSearchResults::item {{
                padding: 0px {max(6, round(10 * scale))}px;
                border: none;
            }}
            QListWidget#globalSearchResults::item:hover {{
                background: #e4e4e4;
            }}
            QListWidget#globalSearchResults::item:selected {{
                background: #d8d8d8;
                color: #242328;
            }}
            QListWidget#globalSearchResults::item:disabled {{
                color: #777777;
            }}
            """
        )
        self.clear()
        for entry in entries:
            if entry is None:
                separator = QListWidgetItem()
                separator.setFlags(Qt.ItemFlag.NoItemFlags)
                separator.setSizeHint(
                    QSize(source.width(), max(7, round(9 * scale)))
                )
                self.addItem(separator)
                line_host = QWidget(self)
                line_host.setAttribute(
                    Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
                )
                line_layout = QHBoxLayout(line_host)
                margin_x = max(6, round(10 * scale))
                margin_y = max(3, round(4 * scale))
                line_layout.setContentsMargins(
                    margin_x, margin_y, margin_x, margin_y
                )
                line_layout.setSpacing(0)
                line = QFrame(line_host)
                line.setFixedHeight(max(1, round(scale)))
                line.setStyleSheet("background: #cdcdcd; border: none;")
                line_layout.addWidget(line)
                self.setItemWidget(separator, line_host)
                continue
            item = QListWidgetItem(
                _font_glyph_icon(entry["glyph"], "#25252a", self._icon_size),
                entry["title"],
            )
            item.setData(Qt.ItemDataRole.UserRole, entry)
            item.setToolTip(entry["description"])
            item.setSizeHint(QSize(source.width(), self._row_height))
            self.addItem(item)
        if not entries:
            item = QListWidgetItem("未找到匹配的结果")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            item.setSizeHint(QSize(source.width(), self._row_height))
            self.addItem(item)

        visible_rows = max(1, min(7, self.count()))
        width = max(160, source.width())
        height = sum(
            self.item(row).sizeHint().height() for row in range(visible_rows)
        ) + 2
        self.setFixedSize(width, height)
        position = source.mapToGlobal(QPoint(0, source.height()))
        screen = QApplication.screenAt(position) or source.window().screen()
        if screen is not None:
            available = screen.availableGeometry()
            source_top = source.mapToGlobal(QPoint(0, 0)).y()
            if position.y() + height > available.bottom() + 1:
                above = source_top - height
                if above >= available.top():
                    position.setY(above)
            position.setX(
                max(
                    available.left(),
                    min(position.x(), available.right() - width + 1),
                )
            )
        self.move(position)
        self.show()
        self.raise_()

    def _activate_item(self, item):
        if item is None:
            return
        entry = item.data(Qt.ItemDataRole.UserRole)
        if entry is not None:
            self.activated.emit(entry)


class GlobalSearchController(QObject):
    def __init__(self, dashboard, sources):
        super().__init__(dashboard)
        self.dashboard = dashboard
        self.sources = tuple(sources)
        self.popup = GlobalSearchPopup(dashboard)
        self.popup.activated.connect(self._activate)
        self._active_source = None
        self._ime_composing = False
        for source in self.sources:
            source.installEventFilter(self)
            source.textChanged.connect(self._text_changed)

    def register_source(self, source):
        if source in self.sources:
            return
        self.sources = self.sources + (source,)
        source.installEventFilter(self)
        source.textChanged.connect(self._text_changed)

    def _text_changed(self, _text):
        self._update(self.sender())

    def _update(self, source):
        if source not in self.sources:
            return
        self._active_source = source
        for other in self.sources:
            if other is source:
                continue
            blocked = other.blockSignals(True)
            other.setText(source.text())
            other.blockSignals(blocked)

        query = source.text().strip().casefold()
        if not query:
            self.popup.hide()
            return
        terms = query.split()
        ranked = []
        for order, entry in enumerate(self.dashboard._global_search_entries()):
            title = entry["title"].casefold()
            haystack = " ".join(
                (entry["title"], entry["description"])
            ).casefold()
            if not all(term in haystack for term in terms):
                continue
            target = entry["target"]
            if target[0] in ("home", "component"):
                group = 0
            elif target[2] is None:
                group = 1
            else:
                group = 2
            if title == query:
                rank = 0
            elif title.startswith(query):
                rank = 1
            elif query in title:
                rank = 2
            else:
                rank = 3
            ranked.append((group, rank, order, entry))
        ranked.sort(key=lambda item: (item[0], item[1], item[2]))
        results = []
        previous_group = None
        for group, _rank, _order, entry in ranked:
            if previous_group is not None and group != previous_group:
                results.append(None)
            results.append(entry)
            previous_group = group
        self.popup.show_for(source, results, self.dashboard._scale)

    def refresh(self):
        if self.popup.isVisible() and self._active_source is not None:
            self._update(self._active_source)

    def eventFilter(self, watched, event):
        if watched in self.sources:
            if event.type() == QEvent.Type.InputMethod:
                self._ime_composing = bool(event.preeditString())
        if self.popup.isVisible():
            if event.type() == QEvent.Type.ApplicationDeactivate:
                self.popup.hide()
            elif event.type() == QEvent.Type.WindowActivate and isinstance(
                watched, QWidget
            ):
                if watched.window() not in (self.dashboard, self.popup):
                    self.popup.hide()
            elif (
                watched is self.dashboard
                and event.type() == QEvent.Type.WindowDeactivate
            ):
                active_window = QApplication.activeWindow()
                if active_window is not None and active_window is not self.popup:
                    self.popup.hide()
            elif event.type() == QEvent.Type.MouseButtonPress:
                widget = watched if isinstance(watched, QWidget) else None
                inside_popup = (
                    widget is not None
                    and (widget is self.popup or self.popup.isAncestorOf(widget))
                ) or self.popup.frameGeometry().contains(QCursor.pos())
                if not inside_popup:
                    self.popup.hide()
            elif watched is self.dashboard and event.type() in (
                QEvent.Type.Move,
                QEvent.Type.Resize,
                QEvent.Type.Hide,
            ):
                self.popup.hide()
        if watched in self.sources:
            if event.type() == QEvent.Type.MouseButtonPress:
                if watched.text().strip() and not self.popup.isVisible():
                    self._update(watched)
        return super().eventFilter(watched, event)

    def _activate(self, entry):
        self.popup.hide()
        self.dashboard._activate_search_entry(entry)


def _interpolate_color(start, end, progress):
    """线性插值两个 QColor"""
    return QColor(
        int(start.red() + (end.red() - start.red()) * progress),
        int(start.green() + (end.green() - start.green()) * progress),
        int(start.blue() + (end.blue() - start.blue()) * progress),
    )


class TouchComboBoxItemDelegate(QStyledItemDelegate):
    """Paint combo-box items without the keyboard focus rectangle."""

    def paint(self, painter, option, index):
        option = QStyleOptionViewItem(option)
        option.state &= ~QStyle.StateFlag.State_HasFocus
        super().paint(painter, option, index)


class SettingsComboBox(QComboBox):
    BORDER_WIDTH = 2
    BACKGROUND = QColor("#ffffff")
    NORMAL_BORDER_COLOR = QColor("#c8c8c8")
    HOVER_BORDER_COLOR = QColor("#9a9a9a")

    def __init__(self, parent=None):
        super().__init__(parent)
        self._border_width = self.BORDER_WIDTH
        self._hover_progress = 0.0
        self._hover_animation = QPropertyAnimation(self, b"hoverProgress")
        self._hover_animation.setDuration(180)
        self._popup_animation = None
        self._text_padding = 10
        self._arrow_width = 26
        self._arrow_font = QFont("Segoe MDL2 Assets")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setStyleSheet(
            """
            QComboBox {
                background: transparent;
                border: none;
            }
            QComboBox::drop-down {
                border: none;
                width: 0px;
            }
            QComboBox::down-arrow {
                image: none;
                width: 0px;
                height: 0px;
            }
            """
        )
        self.view().setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.apply_scale(1.0)

    @Property(float)
    def hoverProgress(self):
        return self._hover_progress

    @hoverProgress.setter
    def hoverProgress(self, value):
        self._hover_progress = value
        self.update()

    def apply_scale(self, scale):
        self._border_width = max(1, round(self.BORDER_WIDTH * scale))
        self._text_padding = max(6, round(10 * scale))
        self._arrow_width = max(20, round(26 * scale))
        self._arrow_font.setPixelSize(max(8, round(12 * scale)))
        font = QFont(self.font())
        font.setPixelSize(max(10, round(16 * scale)))
        self.setFont(font)
        self.view().setFont(font)
        self.view().setItemDelegate(TouchComboBoxItemDelegate(self.view()))
        self.view().setStyleSheet(
            f"""
            QAbstractItemView {{
                background: #e8e8e8;
                color: #242328;
                border: 1px solid #9a9a9a;
                padding: 2px 0px;
                selection-background-color: {ACCENT};
                selection-color: #ffffff;
            }}
            QAbstractItemView::item {{
                min-height: {max(24, round(34 * scale))}px;
                padding: 0px {max(6, round(10 * scale))}px;
                border: none;
            }}
            QAbstractItemView::item:selected {{
                background: {ACCENT};
                color: #ffffff;
                border: none;
            }}
            QAbstractItemView::item:focus {{
                border: none;
                outline: none;
            }}
            """
        )
        self.update()

    def enterEvent(self, event):
        if self.isEnabled():
            self._hover_animation.stop()
            self._hover_animation.setStartValue(self._hover_progress)
            self._hover_animation.setEndValue(1.0)
            self._hover_animation.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover_progress)
        self._hover_animation.setEndValue(0.0)
        self._hover_animation.start()
        super().leaveEvent(event)

    def showPopup(self):
        super().showPopup()
        popup = self.view().window()
        final_geometry = popup.geometry()
        if final_geometry.height() <= 1:
            self._restore_popup_scrollbar()
            return

        combo_top = self.mapToGlobal(QPoint(0, 0)).y()
        start_geometry = QRect(final_geometry)
        start_geometry.setHeight(1)
        if final_geometry.bottom() <= combo_top:
            start_geometry.moveTop(final_geometry.bottom())

        if self._popup_animation is not None:
            self._popup_animation.stop()
        # 滑动展开期间隐藏滚动条，避免滚动条在动画中途闪现或挤压选项宽度
        self.view().setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        # Short popups are prone to geometry/layout feedback during a two-stage
        # animation (especially when the view's size hint or scrollbar changes).
        # Use one animation for them to avoid the visible micro-rebound.
        if final_geometry.height() <= 160:
            self._popup_animation = QPropertyAnimation(popup, b"geometry", self)
            self._popup_animation.setDuration(105)
            self._popup_animation.setStartValue(start_geometry)
            self._popup_animation.setEndValue(final_geometry)
            self._popup_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        else:
            intermediate_geometry = QRect(start_geometry)
            intermediate_geometry.setHeight(max(1, round(final_geometry.height() * 0.72)))
            self._popup_animation = QSequentialAnimationGroup(self)
            fast = QPropertyAnimation(popup, b"geometry", self._popup_animation)
            fast.setDuration(55)
            fast.setStartValue(start_geometry)
            fast.setEndValue(intermediate_geometry)
            fast.setEasingCurve(QEasingCurve.Type.OutCubic)
            slow = QPropertyAnimation(popup, b"geometry", self._popup_animation)
            slow.setDuration(150)
            slow.setStartValue(intermediate_geometry)
            slow.setEndValue(final_geometry)
            slow.setEasingCurve(QEasingCurve.Type.OutQuart)
            self._popup_animation.addAnimation(fast)
            self._popup_animation.addAnimation(slow)

        self._popup_animation.finished.connect(self._restore_popup_scrollbar)
        self._popup_animation.start()

    def _restore_popup_scrollbar(self):
        """展开动画结束后恢复按需显示的滚动条。"""
        self.view().setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )

    def hidePopup(self):
        super().hidePopup()
        self._restore_popup_scrollbar()

    def paintEvent(self, event):
        border_color = _interpolate_color(
            self.NORMAL_BORDER_COLOR, self.HOVER_BORDER_COLOR, self._hover_progress
        )
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.fillRect(self.rect(), self.BACKGROUND)
        border = _paint_pixel_border(self, painter, border_color, self._border_width)
        if border is None:
            border = 0.0

        text_left = border + self._text_padding
        text_right = self.width() - border - self._arrow_width
        text_rect = QRectF(
            text_left, 0, max(0.0, text_right - text_left), self.height()
        )
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setFont(self.font())
        painter.setPen(QColor("#242328" if self.isEnabled() else "#8a8a8a"))
        text = self.fontMetrics().elidedText(
            self.currentText(), Qt.TextElideMode.ElideRight, int(text_rect.width())
        )
        painter.drawText(
            text_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            text,
        )

        arrow_rect = QRectF(text_right, 0, self._arrow_width, self.height())
        painter.setFont(self._arrow_font)
        painter.setPen(QColor("#5f5f5f" if self.isEnabled() else "#a0a0a0"))
        painter.drawText(arrow_rect, Qt.AlignmentFlag.AlignCenter, "\uE70D")
        painter.end()


class SettingsLineEdit(QLineEdit):
    # 文本框边框与下拉选择框保持同一宽度
    BORDER_WIDTH = SettingsComboBox.BORDER_WIDTH
    NORMAL_BORDER_COLOR = SettingsComboBox.NORMAL_BORDER_COLOR
    HOVER_BORDER_COLOR = SettingsComboBox.HOVER_BORDER_COLOR

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self._border_width = self.BORDER_WIDTH
        self._hover_progress = 0.0
        self._hover_animation = QPropertyAnimation(self, b"hoverProgress")
        self._hover_animation.setDuration(180)
        self.setStyleSheet("QLineEdit { background: #ffffff; border: none; }")

    @Property(float)
    def hoverProgress(self):
        return self._hover_progress

    @hoverProgress.setter
    def hoverProgress(self, value):
        self._hover_progress = value
        self.update()

    def _border_color(self):
        return _interpolate_color(
            self.NORMAL_BORDER_COLOR,
            self.HOVER_BORDER_COLOR,
            self._hover_progress,
        )

    def set_border_width(self, width):
        # `width` is already scaled by the caller. Preserve it here; subtracting
        # a pixel made every settings line edit thinner than its configured size.
        self._border_width = max(1, round(width))
        self.update()

    def apply_scale(self, scale):
        self._border_width = max(1, round(self.BORDER_WIDTH * scale))
        font = QFont(self.font())
        font.setFamilies(["Segoe UI", "Microsoft YaHei UI"])
        font.setPixelSize(max(10, round(14 * scale)))
        self.setFont(font)
        self.setFixedHeight(max(28, round(36 * scale)))
        self.setStyleSheet(
            "QLineEdit {{ background: #ffffff; border: none; "
            "padding: 0px {}px; }}".format(max(5, round(8 * scale)))
        )
        self.update()

    def enterEvent(self, event):
        if self.isEnabled():
            self._hover_animation.stop()
            self._hover_animation.setStartValue(self._hover_progress)
            self._hover_animation.setEndValue(1.0)
            self._hover_animation.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover_progress)
        self._hover_animation.setEndValue(0.0)
        self._hover_animation.start()
        super().leaveEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        _paint_pixel_border(
            self,
            painter,
            self._border_color(),
            self._border_width,
            left_border=True,
            right_border=True,
        )
        painter.end()


class LongTextEdit(QPlainTextEdit):
    """A full-width, wrapping text editor that grows to fit its document."""

    BORDER_WIDTH = SettingsLineEdit.BORDER_WIDTH

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self._scale = 1.0
        self._border_width = self.BORDER_WIDTH
        self._hover_progress = 0.0
        self._hover_animation = QPropertyAnimation(self, b"hoverProgress")
        self._hover_animation.setDuration(180)
        self._text_padding = max(6, round(8 * self._scale))
        self._height_update_pending = False
        self.setObjectName("longTextEdit")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(0)
        self.document().documentLayout().documentSizeChanged.connect(
            self._queue_height_update
        )
        self.textChanged.connect(self._queue_height_update)
        self.apply_scale(1.0)
        if text:
            self.setPlainText(str(text))
        self._queue_height_update()

    def apply_scale(self, scale):
        self._scale = scale
        self._border_width = max(1, round(self.BORDER_WIDTH * scale))
        font = QFont(self.font())
        font.setFamilies(["Segoe UI", "Microsoft YaHei UI"])
        font.setPixelSize(max(10, round(14 * scale)))
        self.setFont(font)
        self._text_padding = max(6, round(8 * scale))
        self.document().setDocumentMargin(
            max(2, round(5 * scale)) + self._text_padding
        )
        self.setViewportMargins(0, 0, 0, 0)
        self.setStyleSheet(
            "QPlainTextEdit#longTextEdit {{ background: #ffffff; "
            "color: #242328; border: none; }}"
        )
        self._queue_height_update()

    @Property(float)
    def hoverProgress(self):
        return self._hover_progress

    @hoverProgress.setter
    def hoverProgress(self, value):
        self._hover_progress = value
        self.viewport().update()

    def _border_color(self):
        return _interpolate_color(
            SettingsLineEdit.NORMAL_BORDER_COLOR,
            SettingsLineEdit.HOVER_BORDER_COLOR,
            self._hover_progress,
        )

    def _animate_hover(self, hovered):
        if hovered and not self.isEnabled():
            return
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover_progress)
        self._hover_animation.setEndValue(1.0 if hovered else 0.0)
        self._hover_animation.start()

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.Enter:
            self._animate_hover(True)
        elif event.type() == QEvent.Type.Leave:
            self._animate_hover(False)
        return super().viewportEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        _paint_pixel_border(
            self,
            painter,
            self._border_color(),
            self._border_width,
            left_border=True,
            right_border=True,
        )
        painter.end()

    def _minimum_document_height(self):
        margins = self.contentsMargins()
        return (
            self.fontMetrics().lineSpacing() * 3
            + self.document().documentMargin() * 2
            + self._border_width * 2
            + margins.top()
            + margins.bottom()
        )

    def _document_content_height(self):
        height = 0.0
        block = self.document().begin()
        while block.isValid():
            layout = block.layout()
            block_height = sum(
                layout.lineAt(index).height()
                for index in range(layout.lineCount())
            )
            height += max(block_height, self.fontMetrics().lineSpacing())
            block = block.next()
        return height

    def _queue_height_update(self, *_args):
        if self._height_update_pending:
            return
        self._height_update_pending = True
        QTimer.singleShot(0, self._update_height)

    def _update_height(self):
        self._height_update_pending = False
        if not self.isVisible():
            height = self._minimum_document_height()
            if self.height() != height:
                self.setFixedHeight(height)
                self.updateGeometry()
            return
        document_height = self._document_content_height()
        margins = self.contentsMargins()
        height = max(
            self._minimum_document_height(),
            round(document_height)
            + self._border_width * 2
            + self.document().documentMargin() * 2
            + margins.top()
            + margins.bottom(),
        )
        if self.height() != height:
            self.setFixedHeight(height)
            self.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._queue_height_update()

    def showEvent(self, event):
        super().showEvent(event)
        self._queue_height_update()

class AnimatedActionMenu(QMenu):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._popup_animation = QPropertyAnimation(self, b"geometry", self)
        self._popup_animation.setDuration(105)
        self._popup_animation.setEasingCurve(QEasingCurve.Type.OutCubic)

    def popup(self, position, action=None):
        self._popup_animation.stop()
        super().popup(position, action)
        final_geometry = self.geometry()
        if final_geometry.height() <= 1:
            return
        start_geometry = QRect(final_geometry)
        start_geometry.setHeight(1)
        start_geometry.moveTop(final_geometry.bottom())
        self._popup_animation.setStartValue(start_geometry)
        self._popup_animation.setEndValue(final_geometry)
        self._popup_animation.start()


class SettingsColorButton(QPushButton):
    colorChanged = Signal(str)
    BORDER_WIDTH = SettingsComboBox.BORDER_WIDTH

    def __init__(self, color="#000000", parent=None):
        super().__init__(parent)
        parsed = QColor(color)
        self._color = parsed if parsed.isValid() else QColor("#000000")
        self._scale = 1.0
        self._border_width = self.BORDER_WIDTH
        self._hover_progress = 0.0
        self._hover_animation = QPropertyAnimation(self, b"hoverProgress")
        self._hover_animation.setDuration(180)
        self.clicked.connect(self._choose_color)
        self._refresh()

    def color(self):
        return self._color.name().upper()

    def setColor(self, color):
        # QColor 的 str() 在 PySide6 中是 "QColor.fromRgbF(...)"，无法被
        # QColor(str) 解析，因此对象需直接复制，只有字符串才走文本解析
        parsed = QColor(color) if isinstance(color, QColor) else QColor(str(color))
        if parsed.isValid() and parsed != self._color:
            self._color = parsed
            self._refresh()
            self.colorChanged.emit(self.color())

    def _refresh(self):
        size = max(14, round(18 * self._scale))
        swatch = QPixmap(size, size)
        swatch.fill(self._color)
        painter = QPainter(swatch)
        painter.setPen(QColor("#b8b8b8"))
        painter.drawRect(0, 0, size - 1, size - 1)
        painter.end()
        self.setIcon(QIcon(swatch))
        self.setIconSize(QSize(size, size))
        self.setText(self.color())
        self.setFixedSize(round(260 * self._scale), round(32 * self._scale))
        self.setStyleSheet("""
            QPushButton { background: #ffffff; color: #242328;
                border: none; border-radius: 0px;
                text-align: left; padding: 0px 9px; }
            QPushButton:hover { background: #f7f7f7; }
            QPushButton:pressed { background: #eeeeee; }
        """)

    def _choose_color(self):
        dashboard = self.window()
        if not hasattr(dashboard, "show_color_picker"):
            raise RuntimeError("颜色选择器需要由现代仪表盘弹窗承载")
        dashboard.show_color_picker(self._color, self.setColor)

    def apply_scale(self, scale):
        self._scale = scale
        self._border_width = max(1, round(self.BORDER_WIDTH * scale))
        self._refresh()

    @Property(float)
    def hoverProgress(self):
        return self._hover_progress

    @hoverProgress.setter
    def hoverProgress(self, value):
        self._hover_progress = value
        self.update()

    def enterEvent(self, event):
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover_progress)
        self._hover_animation.setEndValue(1.0)
        self._hover_animation.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover_progress)
        self._hover_animation.setEndValue(0.0)
        self._hover_animation.start()
        super().leaveEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        border_color = _interpolate_color(
            SettingsComboBox.NORMAL_BORDER_COLOR,
            SettingsComboBox.HOVER_BORDER_COLOR,
            self._hover_progress,
        )
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        _paint_pixel_border(self, painter, border_color, self._border_width)
        painter.end()


class DashboardColorButton(QPushButton):
    """Flat color action button with search-style hover border and press feedback."""

    DEFAULT_COLOR = QColor("#C8C8C8")
    BORDER_WIDTH = SearchLineEdit.BORDER_WIDTH

    def __init__(
        self, text="", color="#C8C8C8", parent=None, *,
        disabled_color=None, disabled_text_color=None, customizable_color=True
    ):
        super().__init__(text, parent)
        self._color = QColor(color)
        if not self._color.isValid():
            self._color = QColor(self.DEFAULT_COLOR)
        self._disabled_color = (
            QColor(disabled_color) if disabled_color is not None else None
        )
        self._disabled_text_color = disabled_text_color
        self._customizable_color = customizable_color
        self._hover_progress = 0.0
        self._press_progress = 0.0
        self._border_width = self.BORDER_WIDTH
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.apply_scale(1.0)
        self._hover_animation = QPropertyAnimation(self, b"hoverProgress", self)
        self._hover_animation.setDuration(180)
        self._press_animation = QPropertyAnimation(self, b"pressProgress", self)
        self._press_animation.setDuration(20)

    def color(self):
        return self._color.name().upper()

    def setColor(self, color):
        parsed = QColor(color) if isinstance(color, QColor) else QColor(str(color))
        if parsed.isValid() and parsed != self._color:
            self._color = parsed
            self.update()

    def apply_scale(self, scale):
        self._border_width = max(1, round(self.BORDER_WIDTH * scale))
        self.setMinimumHeight(
            max(round(28 * scale), self.fontMetrics().height() + round(12 * scale))
        )
        self.setMinimumWidth(
            max(1, self.fontMetrics().horizontalAdvance(self.text()) + round(20 * scale))
        )

    @Property(float)
    def hoverProgress(self):
        return self._hover_progress

    @hoverProgress.setter
    def hoverProgress(self, value):
        self._hover_progress = value
        self.update()

    @Property(float)
    def pressProgress(self):
        return self._press_progress

    @pressProgress.setter
    def pressProgress(self, value):
        self._press_progress = value
        self.update()

    def enterEvent(self, event):
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover_progress)
        self._hover_animation.setEndValue(1.0)
        self._hover_animation.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover_progress)
        self._hover_animation.setEndValue(0.0)
        self._hover_animation.start()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_animation.stop()
            self._press_animation.setDuration(20)
            self._press_animation.setStartValue(self._press_progress)
            self._press_animation.setEndValue(1.0)
            self._press_animation.start()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_animation.stop()
            self._press_animation.setDuration(80)
            self._press_animation.setStartValue(self._press_progress)
            self._press_animation.setEndValue(0.0)
            self._press_animation.start()
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event):
        event.ignore()

    def paintEvent(self, _event):
        pressed_color = QColor(self._color)
        hue, saturation, value, alpha = pressed_color.getHsv()
        pressed_color = QColor.fromHsv(
            hue, saturation, max(0, value - 18), alpha
        )
        background = _interpolate_color(
            self._color, pressed_color, self._press_progress
        )
        if not self.isEnabled() and self._disabled_color is not None:
            background = QColor(self._disabled_color)
        border_color = _interpolate_color(
            self._color.darker(115),
            self._color.darker(130),
            self._hover_progress * (1.0 - self._press_progress),
        )
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.fillRect(self.rect(), background)
        if self.isEnabled() and self._hover_progress > 0 and self._press_progress < 1:
            _paint_pixel_border(self, painter, border_color, self._border_width)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setFont(self.font())
        text_color = "#242328" if background.lightness() >= 128 else "#ffffff"
        if not self.isEnabled() and self._disabled_text_color is not None:
            text_color = self._disabled_text_color
        elif not self.isEnabled():
            text_color = "#777777"
        painter.setPen(QColor(text_color))
        icon = self.icon()
        if not icon.isNull():
            icon_size = self.iconSize()
            if icon_size.width() <= 0 or icon_size.height() <= 0:
                icon_size = QSize(16, 16)
            if self.text():
                icon_rect = QRect(
                    8,
                    (self.height() - icon_size.height()) // 2,
                    icon_size.width(),
                    icon_size.height(),
                )
                text_rect = self.rect().adjusted(
                    icon_rect.right() + 6, 0, -8, 0
                )
                alignment = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            else:
                icon_rect = QRect(
                    (self.width() - icon_size.width()) // 2,
                    (self.height() - icon_size.height()) // 2,
                    icon_size.width(),
                    icon_size.height(),
                )
                text_rect = QRect()
                alignment = Qt.AlignmentFlag.AlignCenter
            icon.paint(
                painter,
                icon_rect,
                Qt.AlignmentFlag.AlignCenter,
                QIcon.Mode.Normal if self.isEnabled() else QIcon.Mode.Disabled,
                QIcon.State.Off,
            )
        else:
            text_rect = self.rect().adjusted(8, 0, -8, 0)
            alignment = Qt.AlignmentFlag.AlignCenter
        painter.drawText(text_rect, alignment, self.text())
        painter.end()


class DashboardPopupLayer(QWidget):
    """In-window modal host for a primary popup and centered detail pages."""

    closed = Signal()

    def __init__(
        self, dashboard, title, entries=None, description="", custom_content=None
    ):
        super().__init__(dashboard)
        self.dashboard = dashboard
        self._pages = []
        self._shade_opacity = 0.0
        self._closing_popup = False
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._scale = max(0.9, getattr(dashboard, "_scale", 1.0))

        self.panel = QWidget(self)
        self.panel.setObjectName("dashboardPopupPanel")
        self.panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        panel_layout = QVBoxLayout(self.panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(0)

        header = QWidget(self.panel)
        header.setObjectName("dashboardPopupHeader")
        header_layout = QHBoxLayout(header)
        scale = self._scale
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(0)
        header.setFixedHeight(max(40, round(46 * scale)))
        self.back_button = PopupBackButton("dashboardPopupBack", header)
        self.back_button.apply_scale(scale, header.height())
        self.back_button.setMinimumWidth(0)
        self.back_button.setMaximumWidth(16777215)
        self.back_button.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.back_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_button.setAccessibleName("返回")
        self.back_button.setToolTip("返回")
        self.back_button.clicked.connect(self._handle_back_clicked)
        header_layout.addWidget(self.back_button)
        panel_layout.addWidget(header)

        self.stack = QStackedWidget(self.panel)
        self.stack.setObjectName("dashboardPopupStack")
        panel_layout.addWidget(self.stack, 1)
        self.setStyleSheet(
            f"""
            QWidget#dashboardPopupPanel {{
                background: #ffffff;
                border: 1px solid #a0a0a0;
            }}
            QWidget#dashboardPopupHeader {{
                background: #ffffff;
            }}
            QPushButton#dashboardPopupBack {{
                background: #ffffff;
                color: #242328;
                border: none;
                text-align: left;
                padding-left: {round(18 * scale)}px;
                min-height: {round(46 * scale)}px;
            }}
            QPushButton#dashboardPopupBack:hover {{
                background: {ACCENT};
                color: #ffffff;
            }}
            QPushButton#dashboardPopupBack[popupClosing="true"] {{
                background: {ACCENT};
                color: #ffffff;
            }}
            QStackedWidget#dashboardPopupStack {{
                background: #ffffff;
            }}
            QWidget#dashboardPopupPage {{
                background: #ffffff;
                color: #242328;
                font-family: "Segoe UI", "Microsoft YaHei UI";
                font-size: {max(9, round(14 * scale))}px;
            }}
            QWidget#dashboardPopupPageHeader {{
                background: #ffffff;
            }}
            QLabel#dashboardPopupPageTitle {{
                color: #201d24;
                font-size: {max(20, round(28 * scale))}px;
            }}
            QLabel#dashboardPopupPageDescription {{
                color: #4b4950;
                font-size: {max(11, round(15 * scale))}px;
            }}
            QLabel#settingsSectionTitle {{
                font-size: {max(15, round(21 * scale))}px;
            }}
            QLabel#settingsRowLabel {{
                font-size: {max(10, round(15 * scale))}px;
            }}
            QLabel#settingsPageDescription {{
                color: #38363d;
                font-size: {max(11, round(15 * scale))}px;
            }}
            QLabel#settingsRowDescription {{
                color: #5c5962;
                font-size: {max(10, round(14 * scale))}px;
            }}
            QLabel#settingsValue, QLineEdit#settingsValueEditor {{
                font-size: {max(9, round(14 * scale))}px;
            }}
            QScrollArea#dashboardPopupScroll {{
                background: #ffffff;
                border: none;
            }}
            """
        )
        self._push_page(title, entries, description, custom_content)
        self._page_transition = None
        self._page_transition_animation = None
        self._back_arrow_animation = QPropertyAnimation(
            self.back_button, b"arrowOffset", self
        )
        self._back_arrow_animation.setDuration(360)
        self._back_arrow_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._shade_animation = QPropertyAnimation(self, b"shadeOpacity", self)
        self._shade_animation.setDuration(170)
        self._shade_animation.setEasingCurve(QEasingCurve.Type.OutQuad)
        self._close_animation = QPropertyAnimation(self.panel, b"pos", self)
        self._close_animation.setDuration(200)
        self._close_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._close_animation.finished.connect(self._finish_close)
        self._position_contents()

    def _handle_back_clicked(self):
        if len(self._pages) > 1:
            self.go_back()
            return
        self.close_popup()

    @Property(float)
    def shadeOpacity(self):
        return self._shade_opacity

    @shadeOpacity.setter
    def shadeOpacity(self, value):
        self._shade_opacity = value
        self.update()

    def start(self):
        self.show()
        self.raise_()
        self.panel.raise_()
        self.setFocus(Qt.FocusReason.PopupFocusReason)
        self.shadeOpacity = 0.0
        QTimer.singleShot(40, self._start_shade)

    def _start_shade(self):
        if not self.isVisible():
            return
        self._shade_animation.setStartValue(0.0)
        self._shade_animation.setEndValue(1.0)
        self._shade_animation.start()

    def _build_standard_page(self, title, entries, description, custom_content):
        wrapper = QWidget(self.stack)
        wrapper.setObjectName("dashboardPopupPage")
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = QWidget(wrapper)
        header.setObjectName("dashboardPopupPageHeader")
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(
            round(24 * self._scale),
            round(14 * self._scale),
            round(30 * self._scale),
            round(8 * self._scale),
        )
        header_layout.setSpacing(round(6 * self._scale))
        title_label = QLabel(title, header)
        title_label.setObjectName("dashboardPopupPageTitle")
        title_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        header_layout.addWidget(title_label)
        description_label = QLabel(description, header)
        description_label.setObjectName("dashboardPopupPageDescription")
        description_label.setWordWrap(True)
        description_label.setVisible(bool(description))
        if description:
            header_layout.addWidget(description_label)
        layout.addWidget(header)

        scroll = QScrollArea(wrapper)
        scroll.setObjectName("dashboardPopupScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(
            round(24 * self._scale),
            round(4 * self._scale),
            round(30 * self._scale),
            round(24 * self._scale),
        )
        content_layout.setSpacing(round(8 * self._scale))
        if custom_content is not None:
            custom_content.setParent(content)
            content_layout.addWidget(custom_content)
        else:
            build_page_content(content_layout, entries or (), self)
        content_layout.addStretch(1)
        scroll.setWidget(content)
        enable_auto_hide_scrollbars(scroll)
        enable_touch_scrolling(scroll)
        layout.addWidget(scroll, 1)
        return wrapper

    def _push_page(self, title, entries=None, description="", custom_content=None):
        if entries is not None and custom_content is not None:
            raise ValueError("声明式 entries 与 custom_content 不能同时提供")
        if entries is None:
            entries = ()
        if not isinstance(entries, (list, tuple)):
            raise TypeError("顶层浮窗 entries 必须是 list 或 tuple")
        if custom_content is not None and not isinstance(custom_content, QWidget):
            raise TypeError("顶层浮窗 custom_content 必须是 QWidget")
        stack_page = self._build_standard_page(
            title, entries, description, custom_content
        )
        self.stack.addWidget(stack_page)
        self.stack.setCurrentWidget(stack_page)
        self._pages.append((title, stack_page))
        self._position_contents()

    def push_page(
        self, title, entries=None, description="", custom_content=None
    ):
        outgoing = self.stack.currentWidget().grab()
        self._push_page(title, entries, description, custom_content)
        self._animate_page_transition(
            outgoing, self.stack.currentWidget().grab(), "next"
        )

    def replace_current_page(self, title, entries, description=""):
        if not self._pages:
            raise RuntimeError("顶层浮窗没有可替换的当前页面")
        if not isinstance(entries, (list, tuple)):
            raise TypeError("顶层浮窗 entries 必须是 list 或 tuple")
        _old_title, old_page = self._pages[-1]
        page = self._build_standard_page(title, entries, description, None)
        self.stack.addWidget(page)
        self.stack.setCurrentWidget(page)
        self.stack.removeWidget(old_page)
        old_page.deleteLater()
        self._pages[-1] = (title, page)
        self._position_contents()

    def go_back(self):
        if len(self._pages) > 1:
            outgoing = self.stack.currentWidget().grab()
            _title, page = self._pages.pop()
            self.stack.removeWidget(page)
            page.deleteLater()
            _previous_title, previous_page = self._pages[-1]
            self.stack.setCurrentWidget(previous_page)
            self._position_contents()
            self._animate_back_arrow()
            self._animate_page_transition(
                outgoing, self.stack.currentWidget().grab(), "back"
            )
            return
        self.close_popup()

    def _animate_back_arrow(self):
        self._back_arrow_animation.stop()
        self.back_button.arrowOffset = 0.0
        self._back_arrow_animation.setStartValue(0.0)
        self._back_arrow_animation.setEndValue(float(self.back_button.width()))
        self._back_arrow_animation.start()

    def _animate_page_transition(self, outgoing, incoming, direction):
        self._clear_page_transition()
        layer = PopupPageTransition(
            outgoing, incoming, direction, self.stack
        )
        layer.setGeometry(self.stack.rect())
        layer.progress = 0.0
        layer.show()
        layer.raise_()
        animation = QPropertyAnimation(layer, b"progress", self)
        animation.setDuration(220)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.finished.connect(
            lambda current=layer: self._finish_page_transition(current)
        )
        self._page_transition = layer
        self._page_transition_animation = animation
        animation.start()

    def _finish_page_transition(self, layer):
        if self._page_transition is not layer:
            return
        self._clear_page_transition()

    def _clear_page_transition(self):
        animation = self._page_transition_animation
        if animation is not None:
            animation.stop()
            animation.deleteLater()
            self._page_transition_animation = None
        layer = self._page_transition
        if layer is not None:
            layer.hide()
            layer.deleteLater()
            self._page_transition = None

    def close_popup(self):
        if self._closing_popup:
            return
        self._closing_popup = True
        # 关闭动画期间仍需屏蔽点击：面板滑出时按钮尚未消失，点击会造成重复操作
        self.dashboard._lock_input()
        self.back_button.setProperty("popupClosing", True)
        self.back_button.style().unpolish(self.back_button)
        self.back_button.style().polish(self.back_button)
        self.back_button.update()
        start = self.panel.pos()
        self._close_animation.setStartValue(start)
        self._close_animation.setEndValue(
            QPoint(-self.panel.width(), start.y())
        )
        self._close_animation.start()

    def _finish_close(self):
        self._shade_animation.stop()
        self.hide()
        self.closed.emit()
        self.deleteLater()

    def closeEvent(self, event):
        event.ignore()
        self.close_popup()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_contents()

    def _position_contents(self):
        if not hasattr(self, "panel"):
            return
        self.setGeometry(self.dashboard.rect())
        if self._closing_popup:
            return
        width = min(max(360, round(self.width() * 0.86)), max(360, self.width() - 48))
        height = min(max(280, round(self.height() * 0.84)), max(280, self.height() - 48))
        self.panel.setGeometry(
            (self.width() - width) // 2,
            (self.height() - height) // 2,
            width,
            height,
        )

    def paintEvent(self, _event):
        painter = QPainter(self)
        shade = QColor(95, 95, 95, round(150 * self._shade_opacity))
        painter.fillRect(self.rect(), shade)
        painter.end()


class SettingsSwitch(QCheckBox):
    def __init__(
        self, text="", parent=None, show_state_text=True, compact=False
    ):
        super().__init__(text, parent)
        self._show_state_text = show_state_text
        self._compact = compact
        self._scale = 1.0
        self._track_width = 46
        self._track_height = 24
        self._text_gap = 10
        self._thumb_progress = 1.0 if self.isChecked() else 0.0
        self._thumb_animation = QPropertyAnimation(
            self, b"thumbProgress", self
        )
        self._thumb_animation.setDuration(180)
        self.toggled.connect(self._animate_thumb)
        self.apply_scale(1.0)

    def apply_scale(self, scale):
        self._scale = scale
        self._track_width = max(
            28, round((36 if self._compact else 46) * scale)
        )
        self._track_height = max(
            18, round((20 if self._compact else 24) * scale)
        )
        self._text_gap = max(
            4, round((6 if self._compact else 10) * scale)
        )
        font = QFont(self.font())
        font.setFamilies(["Segoe UI", "Microsoft YaHei UI"])
        font.setPixelSize(
            max(9, round((12 if self._compact else 14) * scale))
        )
        self.setFont(font)
        text = (
            ("开" if self.isChecked() else "关")
            if self._show_state_text else self.text()
        )
        text_width = self.fontMetrics().horizontalAdvance(text)
        self.setFixedSize(
            (
                max(68, round(82 * scale))
                if self._show_state_text
                else self._track_width + self._text_gap + text_width
            ),
            max(24, round(30 * scale)),
        )
        self.update()

    @Property(float)
    def thumbProgress(self):
        return self._thumb_progress

    @thumbProgress.setter
    def thumbProgress(self, value):
        self._thumb_progress = value
        self.update()

    def _animate_thumb(self, checked):
        # 开启时小球由慢到快平移，关闭时按相反曲线回退
        self._thumb_animation.stop()
        self._thumb_animation.setEasingCurve(
            QEasingCurve.Type.InQuad if checked else QEasingCurve.Type.OutQuad
        )
        self._thumb_animation.setStartValue(self._thumb_progress)
        self._thumb_animation.setEndValue(1.0 if checked else 0.0)
        self._thumb_animation.start()

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        checked = self.isChecked()
        disabled = not self.isEnabled()
        track_rect = QRectF(
            0,
            (self.height() - self._track_height) / 2,
            self._track_width,
            self._track_height,
        )
        if disabled:
            off_fill, on_fill = QColor("#f6f6f6"), QColor("#b9c3c9")
            off_border = QColor("#c3c3c3")
            off_thumb, on_thumb = QColor("#c3c3c3"), QColor("#f2f2f2")
        else:
            off_fill, on_fill = QColor("#ffffff"), QColor(ACCENT)
            off_border = QColor("#5c5c5c")
            off_thumb, on_thumb = QColor("#4d4d4d"), QColor("#ffffff")
        # 轨道与滑块颜色随小球位移插值，避免瞬间变色
        progress = self._thumb_progress
        border_width = max(1.0, 1.4 * self._scale)
        track_rect.adjust(
            border_width / 2,
            border_width / 2,
            -border_width / 2,
            -border_width / 2,
        )
        border = QPen(_interpolate_color(off_border, on_fill, progress))
        border.setWidthF(border_width)
        painter.setPen(border)
        painter.setBrush(_interpolate_color(off_fill, on_fill, progress))
        radius = track_rect.height() / 2
        painter.drawRoundedRect(track_rect, radius, radius)

        thumb_diameter = max(8.0, self._track_height - 8 * self._scale)
        thumb_margin = (self._track_height - thumb_diameter) / 2
        off_x = track_rect.left() + thumb_margin
        on_x = track_rect.right() - thumb_margin - thumb_diameter
        thumb_x = off_x + (on_x - off_x) * progress
        thumb_rect = QRectF(
            thumb_x,
            track_rect.center().y() - thumb_diameter / 2,
            thumb_diameter,
            thumb_diameter,
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_interpolate_color(off_thumb, on_thumb, progress))
        painter.drawEllipse(thumb_rect)

        painter.setPen(QColor("#a6a6a6" if disabled else "#242328"))
        painter.setFont(self.font())
        text_left = self._track_width + self._text_gap
        painter.drawText(
            QRectF(text_left, 0, max(0, self.width() - text_left), self.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            (
                ("开" if checked else "关")
                if self._show_state_text else self.text()
            ),
        )
        painter.end()


class SliderValueLabel(QLabel):
    clicked = Signal()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class NumberSlider(QWidget):
    valueChanged = Signal(int)

    SLIDER_WIDTH = 260
    VALUE_WIDTH = 58

    def __init__(self, minimum, maximum, suffix="", parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._minimum = minimum
        self._maximum = maximum
        self._suffix = suffix
        self._value = minimum

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self._slider = QSlider(Qt.Orientation.Horizontal, self)
        self._slider.setRange(minimum, maximum)
        self._slider.setPageStep(max(1, (maximum - minimum) // 10))
        self._slider.valueChanged.connect(self._on_slider_value)
        layout.addWidget(self._slider)

        self._value_label = SliderValueLabel(self)
        self._value_label.setObjectName("settingsValue")
        self._value_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self._value_label.setToolTip("单击以输入数值")
        self._value_label.clicked.connect(self._begin_edit)
        layout.addWidget(self._value_label)

        self._editor = SettingsLineEdit(parent=self)
        self._editor.setObjectName("settingsValueEditor")
        self._editor.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self._editor.hide()
        self._editor.editingFinished.connect(self._commit_edit)
        layout.addWidget(self._editor)

        self._refresh()
        self.apply_scale(1.0)

    def value(self):
        return self._value

    def setValue(self, value):
        value = max(self._minimum, min(self._maximum, int(value)))
        changed = value != self._value
        self._value = value
        self._slider.blockSignals(True)
        self._slider.setValue(value)
        self._slider.blockSignals(False)
        self._refresh()
        if changed:
            self.valueChanged.emit(value)

    def _on_slider_value(self, value):
        if value == self._value:
            return
        self._value = value
        self._refresh()
        self.valueChanged.emit(value)

    def _refresh(self):
        self._value_label.setText("{}{}".format(self._value, self._suffix))

    def _begin_edit(self):
        self._value_label.hide()
        self._editor.setText(str(self._value))
        self._editor.show()
        self._editor.setFocus()
        self._editor.selectAll()

    def _commit_edit(self):
        if not self._editor.isVisible():
            return
        text = self._editor.text().strip()
        try:
            value = int(round(float(text)))
        except ValueError:
            value = self._value
        self._editor.hide()
        self._value_label.show()
        self.setValue(value)

    def apply_scale(self, scale):
        value_width = round(self.VALUE_WIDTH * scale)
        self._slider.setFixedWidth(round(self.SLIDER_WIDTH * scale))
        self._slider.setMinimumHeight(max(24, round(28 * scale)))
        groove_height = max(2, round(4 * scale))
        handle_size = max(12, round(16 * scale))
        handle_margin = max(4, round((handle_size - groove_height) / 2))
        handle_hover_color = QColor(ACCENT).darker(120).name()
        self._slider.setStyleSheet(
            f"""
            QSlider::groove:horizontal {{
                height: {groove_height}px;
                background: #d8d8d8;
                border: none;
            }}
            QSlider::sub-page:horizontal {{
                background: {ACCENT};
            }}
            QSlider::add-page:horizontal {{
                background: #d8d8d8;
            }}
            QSlider::handle:horizontal {{
                width: {handle_size}px;
                margin: -{handle_margin}px 0px;
                background: {ACCENT};
                border: none;
                border-radius: {handle_size // 2}px;
            }}
            QSlider::handle:horizontal:hover {{
                background: {handle_hover_color};
            }}
            QSlider::handle:horizontal:pressed {{
                background: #69C8D0;
            }}
            """
        )
        self._value_label.setFixedWidth(value_width)
        self._editor.setFixedWidth(value_width)
        self._editor.set_border_width(self._editor.BORDER_WIDTH * scale)


class FlowLayout(QLayout):

    def __init__(self, parent=None, spacing=14, center=True):
        super().__init__(parent)
        self._items = []
        self._center = center
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(spacing)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index):
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._arrange(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._arrange(rect, apply=True)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        margins = self.contentsMargins()
        size = QSize(0, 0)
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        return size + QSize(
            margins.left() + margins.right(), margins.top() + margins.bottom()
        )

    def _arrange(self, rect, apply):
        margins = self.contentsMargins()
        left = rect.x() + margins.left()
        width = rect.width() - margins.left() - margins.right()
        gap = self.spacing()

        rows = []
        row = []
        row_width = 0
        for item in self._items:
            widget = item.widget()
            if widget is not None and widget.isHidden():
                continue
            item_width = item.sizeHint().width()
            if row and row_width + gap + item_width > width:
                rows.append((row, row_width))
                row = []
                row_width = 0
            row_width += (gap if row else 0) + item_width
            row.append(item)
        if row:
            rows.append((row, row_width))

        if not rows:
            return margins.top() + margins.bottom()

        block_width = max(total_width for _row_items, total_width in rows)
        if self._center:
            block_left = left + max(0, (width - block_width) // 2)
        else:
            block_left = left

        y = rect.y() + margins.top()
        for row_items, total_width in rows:
            x = block_left
            row_height = 0
            for item in row_items:
                size = item.sizeHint()
                row_height = max(row_height, size.height())
                if apply:
                    item.setGeometry(QRect(QPoint(x, y), size))
                x += size.width() + gap
            y += row_height + gap
        return y - rect.y() - gap + margins.bottom()


class _ActionFlowHost(QWidget):
    """动作按钮容器：宽度不足时换行，并在宽度变化时通知刷新卡片高度"""

    def __init__(self, parent=None, spacing=8):
        super().__init__(parent)
        self.flow = FlowLayout(self, spacing, center=False)
        self._height_refresh = None
        self._last_width = -1

    def setHeightRefreshCallback(self, callback):
        self._height_refresh = callback

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self.flow.heightForWidth(width)

    def sizeHint(self):
        hint = super().sizeHint()
        width = self.width() if self.width() > 0 else hint.width()
        return QSize(
            hint.width(), max(hint.height(), self.flow.heightForWidth(width))
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = self.width()
        if width != self._last_width:
            self._last_width = width
            if callable(self._height_refresh):
                QTimer.singleShot(0, self._height_refresh)


class FeatureCard(QPushButton):
    BASE_WIDTH = 260
    BASE_HEIGHT = 84

    def __init__(self, title, description, glyph, parent=None):
        super().__init__(parent)
        self.setObjectName("featureCard")
        self.setAccessibleName(title)

        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(10)

        self._icon = QLabel(glyph)
        self._icon.setObjectName("featureIcon")
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        self._layout.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignVCenter)

        self._text_layout = QVBoxLayout()
        self._text_layout.setSpacing(4)
        self._heading = QLabel(title)
        self._heading.setObjectName("featureTitle")
        self._heading.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        self._detail = QLabel(description)
        self._detail.setObjectName("featureDescription")
        self._detail.setWordWrap(True)
        self._detail.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        self._text_layout.addWidget(self._heading)
        self._text_layout.addWidget(self._detail)
        self._text_layout.addStretch(1)
        self._layout.addLayout(self._text_layout, 1)

        self.apply_scale(1.0)
        self._press_scale = PressScaleController(self)

    def apply_scale(self, scale):
        self.setFixedSize(
            max(1, round(self.BASE_WIDTH * scale)),
            max(1, round(self.BASE_HEIGHT * scale)),
        )
        margin_x = max(4, round(12 * scale))
        margin_y = max(4, round(10 * scale))
        self._layout.setContentsMargins(margin_x, margin_y, margin_x, margin_y)
        self._layout.setSpacing(max(4, round(10 * scale)))

        icon_size = max(21, round(42 * scale))
        self._icon.setFixedSize(icon_size, icon_size)
        icon_font = QFont("Segoe MDL2 Assets")
        icon_font.setPointSizeF(max(10.0, 21.5 * scale))
        self._icon.setFont(icon_font)

        self._text_layout.setSpacing(max(1, round(4 * scale)))


class SidebarButton(QToolButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._press_scale = PressScaleController(self)


class AnimatedSidebar(QWidget):
    _acrylic_noise_tile = None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        if AnimatedSidebar._acrylic_noise_tile is None:
            tile = QPixmap(128, 128)
            tile.fill(QColor(0, 0, 0, 0))
            painter = QPainter(tile)
            noise = random.Random(0xAC71C)
            for _ in range(1200):
                x = noise.randrange(tile.width())
                y = noise.randrange(tile.height())
                color = (
                    QColor(255, 255, 255, 24)
                    if noise.randrange(3)
                    else QColor(45, 70, 88, 16)
                )
                painter.setPen(color)
                painter.drawPoint(x, y)
            painter.end()
            AnimatedSidebar._acrylic_noise_tile = tile

    @Property(int)
    def animatedWidth(self):
        return self.width()

    @animatedWidth.setter
    def animatedWidth(self, width):
        self.setFixedWidth(max(1, width))
        parent = self.parentWidget()
        if parent is not None and parent.layout() is not None:
            parent.layout().activate()

    @Property(float)
    def dragFallbackProgress(self):
        return getattr(self, "_drag_fallback_progress", 0.0)

    @dragFallbackProgress.setter
    def dragFallbackProgress(self, value):
        self._drag_fallback_progress = max(0.0, min(1.0, float(value)))
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        rect = self.rect()
        if rect.isEmpty():
            return
        painter = QPainter(self)
        dashboard = self.window()
        acrylic_requested = bool(
            getattr(dashboard, "_acrylic_enabled", False)
        )
        acrylic_enabled = acrylic_requested
        fallback_progress = self.dragFallbackProgress

        def blended_color(acrylic_color, normal_color):
            if not acrylic_enabled:
                return QColor(*normal_color)
            return QColor(
                *(
                    round(start + (end - start) * fallback_progress)
                    for start, end in zip(
                        acrylic_color,
                        (197, 199, 201, 255),
                    )
                )
            )

        gradient = QLinearGradient(0, 0, rect.width(), rect.height())
        gradient.setColorAt(
            0.0,
            blended_color((248, 251, 253, 76), (248, 251, 253, 210)),
        )
        gradient.setColorAt(
            0.52,
            blended_color((232, 240, 246, 68), (232, 240, 246, 198)),
        )
        gradient.setColorAt(
            1.0,
            blended_color((216, 231, 240, 76), (216, 231, 240, 208)),
        )
        painter.fillRect(rect, gradient)
        painter.setOpacity(0.4)
        painter.drawTiledPixmap(rect, AnimatedSidebar._acrylic_noise_tile)
        painter.setOpacity(1.0)

        # 静态顶部柔光增强材质层次，不引入模糊或逐帧效果
        ui_scale = getattr(self.window(), "_scale", 1.0)
        highlight_height = min(rect.height(), max(1, round(168 * ui_scale)))
        highlight = QLinearGradient(0, 0, 0, highlight_height)
        highlight.setColorAt(0.0, QColor(255, 255, 255, 18))
        highlight.setColorAt(0.45, QColor(255, 255, 255, 7))
        highlight.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillRect(0, 0, rect.width(), highlight_height, highlight)

        painter.setPen(QPen(QColor(255, 255, 255, 88), 1))
        painter.drawLine(rect.width() - 1, 0, rect.width() - 1, rect.height())
        painter.end()


class SidebarButtonSlideSlot(QWidget):
    def __init__(self, button, parent=None):
        super().__init__(parent)
        self._button = button
        self._slide_offset = 0
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        button.setParent(self)
        button.setGeometry(self.rect())

    @Property(int)
    def slideOffset(self):
        return self._slide_offset

    @slideOffset.setter
    def slideOffset(self, offset):
        self._slide_offset = offset
        self._position_button()

    def sizeHint(self):
        return self._button.sizeHint()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_button()

    def _position_button(self):
        self._button.setGeometry(
            self._slide_offset, 0, self.width(), self.height()
        )


def build_shared_dashboard_sidebar(dashboard):
    sidebar = AnimatedSidebar()
    sidebar.setObjectName("settingsSidebar")
    sidebar_layout = QVBoxLayout(sidebar)
    sidebar_layout.setContentsMargins(0, 0, 0, 0)
    sidebar_layout.setSpacing(0)
    sidebar._sidebar_top_gap = QSpacerItem(
        0, 0, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
    )
    sidebar_layout.addItem(sidebar._sidebar_top_gap)

    sidebar.sidebar_toggle = SidebarButton()
    sidebar.sidebar_toggle.setObjectName("settingsNav")
    sidebar.sidebar_toggle.setIcon(_font_glyph_icon("\uE700", "#25252a", 22))
    sidebar.sidebar_toggle.setIconSize(QSize(22, 22))
    sidebar.sidebar_toggle.setAccessibleName("折叠或展开侧边栏")
    sidebar.sidebar_toggle.setToolTip("折叠侧边栏")
    sidebar.sidebar_toggle.setToolButtonStyle(
        Qt.ToolButtonStyle.ToolButtonTextBesideIcon
    )
    sidebar.sidebar_toggle.setSizePolicy(
        QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
    )
    sidebar.sidebar_toggle.clicked.connect(dashboard._toggle_sidebar)
    sidebar.sidebar_toggle_slot = SidebarButtonSlideSlot(sidebar.sidebar_toggle)
    sidebar._button_slide_slots = [sidebar.sidebar_toggle_slot]

    sidebar.home_button = SidebarButton()
    sidebar.home_button.setObjectName("settingsNav")
    sidebar.home_button.setText("\u00a0\u00a0主页")
    sidebar.home_button.setIcon(_font_glyph_icon("\uE80F", "#25252a", 22))
    sidebar.home_button.setIconSize(QSize(22, 22))
    sidebar.home_button.setAccessibleName("主页")
    sidebar.home_button.setToolButtonStyle(
        Qt.ToolButtonStyle.ToolButtonTextBesideIcon
    )
    sidebar.home_button.setSizePolicy(
        QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
    )
    sidebar.home_button.clicked.connect(dashboard._show_home)
    sidebar.home_button_slot = SidebarButtonSlideSlot(sidebar.home_button)
    sidebar._button_slide_slots.append(sidebar.home_button_slot)

    sidebar.search = SearchLineEdit()
    sidebar.search.setObjectName("settingsSearch")
    sidebar.search.setPlaceholderText("查找项目和功能")
    sidebar.search.setClearButtonEnabled(True)
    sidebar.search.configure_responsive()
    sidebar.search.setSizePolicy(
        QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
    )
    sidebar.search_container = QWidget()
    search_layout = QHBoxLayout(sidebar.search_container)
    search_layout.setContentsMargins(0, 0, 0, 0)
    search_layout.addWidget(sidebar.search)

    sidebar.group_container = QWidget()
    group_layout = QHBoxLayout(sidebar.group_container)
    group_layout.setContentsMargins(0, 0, 0, 0)
    sidebar.group_label = QLabel("设置")
    sidebar.group_label.setObjectName("settingsGroupLabel")
    group_layout.addWidget(sidebar.group_label)

    sidebar.category_nav_stack = QStackedWidget()
    sidebar.category_nav_stack.setObjectName("settingsSidebarNavStack")
    skeleton_nav = QWidget()
    skeleton_nav.setObjectName("settingsSidebarScrollContent")
    skeleton_layout = QVBoxLayout(skeleton_nav)
    skeleton_layout.setContentsMargins(0, 0, 0, 0)
    skeleton_layout.setSpacing(0)
    sidebar._skeleton_rows = []
    for _ in range(5):
        row = QFrame()
        row.setObjectName("dashboardSidebarSkeletonRow")
        row.setFixedHeight(40)
        skeleton_layout.addWidget(row)
        sidebar._skeleton_rows.append(row)
    skeleton_layout.addStretch(1)
    sidebar._skeleton_nav = skeleton_nav
    sidebar.category_nav_stack.addWidget(skeleton_nav)

    sidebar_schema = (
        ("fixed", sidebar.sidebar_toggle_slot),
        ("fixed", sidebar.home_button_slot),
        ("fixed", sidebar.search_container),
        ("group", sidebar.group_container),
        ("categories", sidebar.category_nav_stack),
    )
    for kind, widget in sidebar_schema:
        if kind == "categories":
            sidebar_layout.addWidget(widget, 1)
        else:
            sidebar_layout.addWidget(widget)
    return sidebar


def build_standard_dashboard_page(page, categories):
    """构建共享侧边栏与页面专属内容区域"""
    page.setObjectName("settingsPage")
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)

    shared_sidebar = page.dashboard._shared_sidebar
    page.sidebar = shared_sidebar
    page._sidebar_top_gap = shared_sidebar._sidebar_top_gap
    page.sidebar_toggle = shared_sidebar.sidebar_toggle
    page.sidebar_toggle_slot = shared_sidebar.sidebar_toggle_slot
    page.home_button = shared_sidebar.home_button
    page.search = shared_sidebar.search
    page.search_container = shared_sidebar.search_container
    page.group_container = shared_sidebar.group_container
    page.group_label = shared_sidebar.group_label
    page.group_label.setText(page.SIDEBAR_GROUP_LABEL)
    page._nav_icons.extend([
        (page.sidebar_toggle, "\uE700"),
        (page.home_button, "\uE80F"),
    ])

    page.category_header = QWidget()
    page.category_header.setObjectName("settingsContentHeader")
    header_layout = QVBoxLayout(page.category_header)
    header_layout.setContentsMargins(0, 0, 0, 0)
    header_layout.setSpacing(0)
    page.category_title = QLabel()
    page.category_title.setObjectName("settingsPageTitle")
    page._align_label(page.category_title)
    header_layout.addWidget(page.category_title)
    page.category_description = QLabel()
    page.category_description.setObjectName("settingsPageDescription")
    page._align_label(page.category_description)
    page.category_description.setWordWrap(True)
    header_layout.addWidget(page.category_description)

    page.category_stack = QStackedWidget()
    page.category_stack.setObjectName("settingsCategoryStack")
    # 垂直方向不强制扩张，让高度跟随当前分类页面的 sizeHint，
    # 避免短页面被撑到视口高度从而滚动到空白区域
    page.category_stack.setSizePolicy(
        QSizePolicy.Policy.Expanding,
        QSizePolicy.Policy.Preferred,
    )

    # Create category controls/pages once, then place schema slots.
    category_widgets = []
    for category in categories:
        display_name = category["display_name"]
        content = category["content"]
        glyph = category.get("glyph", "")
        page._current_category_glyph = glyph
        page._current_category_index = len(page._categories)
        button = SidebarButton()
        button.setObjectName("settingsNav")
        button.setText("\u00a0\u00a0" + display_name)
        button.setIcon(_font_glyph_icon(glyph, "#25252a", 22))
        button.setIconSize(QSize(22, 22))
        button.setAccessibleName(display_name)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        button.setCheckable(True)
        button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        button.clicked.connect(
            lambda _checked=False, index=len(page._categories): page._select_category(index)
        )
        page._nav_icons.append((button, glyph))
        page._category_buttons.append((button, display_name, content))
        category_widgets.append(button)
        category_page = getattr(page, category["builder"])()
        page.category_stack.addWidget(category_page)
        page._categories.append((display_name, content, category_page))
        page._category_glyphs.append(glyph)

    page.category_nav_scroll = QScrollArea()
    page.category_nav_scroll.setObjectName("settingsSidebarScroll")
    page.category_nav_scroll.setFrameShape(QFrame.Shape.NoFrame)
    page.category_nav_scroll.setWidgetResizable(True)
    page.category_nav_scroll.setHorizontalScrollBarPolicy(
        Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    )
    page.category_nav_scroll.setVerticalScrollBarPolicy(
        Qt.ScrollBarPolicy.ScrollBarAsNeeded
    )
    page.category_nav_scroll.viewport().setObjectName(
        "settingsSidebarScrollViewport"
    )
    page.category_nav_scroll.viewport().setAutoFillBackground(False)
    page.category_nav_content = QWidget()
    page.category_nav_content.setObjectName("settingsSidebarScrollContent")
    page.category_nav_content.setAutoFillBackground(False)
    category_nav_layout = QVBoxLayout(page.category_nav_content)
    category_nav_layout.setContentsMargins(0, 0, 0, 0)
    category_nav_layout.setSpacing(0)
    for widget in category_widgets:
        button_slot = SidebarButtonSlideSlot(widget)
        shared_sidebar._button_slide_slots.append(button_slot)
        category_nav_layout.addWidget(button_slot)
    category_nav_layout.addStretch(1)
    page.category_nav_scroll.setWidget(page.category_nav_content)
    enable_auto_hide_scrollbars(page.category_nav_scroll)
    enable_touch_scrolling(page.category_nav_scroll)

    shared_sidebar.category_nav_stack.addWidget(page.category_nav_scroll)

    right = QWidget()
    right.setObjectName("settingsRight")
    right_layout = QVBoxLayout(right)
    right_layout.setContentsMargins(0, 0, 0, 0)
    right_layout.setSpacing(0)
    right_layout.addWidget(page.category_header)
    page.category_scroll = _ContentWidthScrollArea()
    page.category_scroll.setObjectName("settingsScroll")
    page.category_scroll.setFrameShape(QFrame.Shape.NoFrame)
    enable_touch_scrolling(page.category_scroll)
    page.category_scroll.setWidget(page.category_stack)
    enable_auto_hide_scrollbars(page.category_scroll)
    # 视口宽度变化时需要按当前分类页面重新锁定高度
    page.category_scroll.setHeightRefreshCallback(
        page._refresh_category_stack_height
    )
    right_layout.addWidget(page.category_scroll, 1)
    return layout, right, right_layout


def standard_dashboard_page_chrome_style(scale, search_pad_left, search_pad_right):
    """返回双栏标准中侧边栏和页面标题的统一外观"""
    return f"""
        QWidget#dashboardSchemaListCard {{
            background: transparent;
            border: 1px solid transparent;
            border-bottom: 1px solid #e5e5e5;
            color: #25252a;
            font-family: "Segoe UI", "Microsoft YaHei UI";
            font-size: {max(10, round(14 * scale))}px;
        }}
        QWidget#dashboardSchemaListCard:hover {{
            background: rgba(255, 255, 255, 100);
        }}
        QWidget#dashboardSchemaListCard[selected="true"] {{
            background: rgba(255, 255, 255, 180);
            color: #25252a;
            border: 1px solid #315E7D;
        }}
        QLabel#dashboardSchemaListEmpty {{
            color: #8a8f98;
            padding: {max(12, round(16 * scale))}px 0px;
        }}
        QWidget#settingsPage {{
            background: #315E7D;
            font-family: "Segoe UI", "Microsoft YaHei UI";
        }}
        QWidget#settingsSidebar {{
            background-color: transparent;
        }}
        QWidget#settingsRight, QScrollArea#settingsScroll,
        QWidget#settingsContentHeader {{
            background: #ffffff;
        }}
        QLabel#settingsPageTitle {{
            color: #201d24;
            font-size: {max(24, round(36 * scale))}px;
        }}
        QLabel#settingsPageDescription {{
            color: #4b4950;
            font-size: {max(11, round(15 * scale))}px;
        }}
        QToolButton#settingsNav {{
            text-align: left;
            color: #25252a;
            background: transparent;
            border: none;
            border-left: {round(3 * scale)}px solid transparent;
            min-height: {round(48 * scale)}px;
            padding-left: {round(14 * scale)}px;
            font-size: {max(10, round(16 * scale))}px;
        }}
        QToolButton#settingsNav:hover {{
            background: rgba(255, 255, 255, 48);
        }}
        QToolButton#settingsNav[sidebarCollapsed="true"] {{
            text-align: center;
            padding-left: 0px;
        }}
        QFrame#dashboardSidebarSkeletonRow {{
            background: rgba(255, 255, 255, 48);
            border: none;
            border-left: {round(3 * scale)}px solid transparent;
            margin: {round(6 * scale)}px {round(14 * scale)}px;
            min-height: {round(28 * scale)}px;
        }}
        QScrollArea#settingsSidebarScroll {{
            background: transparent;
            border: none;
        }}
        QWidget#settingsSidebarScrollViewport,
        QWidget#settingsSidebarScrollContent {{
            background: transparent;
        }}
        QToolButton#settingsNav:checked {{
            background: rgba(255, 255, 255, 64);
            border-left-color: #315E7D;
        }}
        QLabel#settingsGroupLabel {{
            color: #34343a;
            font-size: {max(10, round(14 * scale))}px;
            font-weight: 600;
            padding-top: {round(12 * scale)}px;
            padding-bottom: {round(4 * scale)}px;
        }}
        QLineEdit#settingsSearch {{
            background: #ffffff;
            border: none;
            border-radius: 0px;
            color: #25252a;
            padding: 0px {search_pad_right}px 0px {search_pad_left}px;
            font-size: {max(10, round(16 * scale))}px;
        }}
    """



class _TapOnlyActivation:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._tap_only = False
        self._tap_origin = None
        self._tap_started_at = 0.0

    def _set_tap_only(self, enabled):
        self._tap_only = bool(enabled)
        self._touch_active = False
        self._touch_valid = False
        self._touch_origin = None
        self._touch_started_at = 0.0
        if self._tap_only:
            self.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents, True)

    def _record_tap_press(self, event):
        if self._tap_only and event.button() == Qt.MouseButton.LeftButton:
            self._tap_origin = event.position().toPoint()
            self._tap_started_at = time.monotonic()

    def _is_valid_tap(self, event):
        if not self._tap_only:
            return True
        origin = self._tap_origin
        self._tap_origin = None
        if origin is None:
            return False
        moved = (event.position().toPoint() - origin).manhattanLength()
        held_ms = (time.monotonic() - self._tap_started_at) * 1000
        return (
            moved < QApplication.startDragDistance()
            and held_ms < QApplication.startDragTime()
        )

    def _handle_tap_touch(self, event):
        if not self._tap_only:
            return False
        event_type = event.type()
        if event_type == QEvent.Type.TouchBegin:
            points = event.points()
            if points:
                self._touch_active = True
                self._touch_valid = True
                self._touch_origin = points[0].position().toPoint()
                self._touch_started_at = time.monotonic()
            event.accept()
            return True
        if event_type in (QEvent.Type.TouchUpdate, QEvent.Type.TouchEnd):
            points = event.points()
            if self._touch_active and points and self._touch_origin is not None:
                moved = (points[0].position().toPoint() - self._touch_origin).manhattanLength()
                held_ms = (time.monotonic() - self._touch_started_at) * 1000
                self._touch_valid = self._touch_valid and (
                    moved < QApplication.startDragDistance()
                    and held_ms < QApplication.startDragTime()
                )
                if event_type == QEvent.Type.TouchEnd:
                    valid = self._touch_valid
                    self._touch_active = False
                    self._touch_origin = None
                    if valid:
                        self.clicked.emit()
            elif event_type == QEvent.Type.TouchEnd:
                self._touch_active = False
                self._touch_origin = None
            event.accept()
            return True
        if event_type == QEvent.Type.TouchCancel:
            self._touch_active = False
            self._touch_valid = False
            self._touch_origin = None
            event.accept()
            return True
        return False


class DashboardListTitle(_TapOnlyActivation, QLabel):
    clicked = Signal()

    def __init__(self, text="", parent=None, *, tap_only=False):
        super().__init__(text, parent)
        self._set_tap_only(tap_only)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event):
        if self._touch_active:
            event.accept()
            return
        self._record_tap_press(event)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self._touch_active:
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            if self._is_valid_tap(event):
                self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def event(self, event):
        if self._handle_tap_touch(event):
            return True
        return super().event(event)


class DashboardListCard(_TapOnlyActivation, QWidget):
    """整张名片可点击；内部按钮会自行接收鼠标事件，不会触发名片点击"""

    clicked = Signal()

    def __init__(self, parent=None, *, tap_only=False):
        super().__init__(parent)
        self._set_tap_only(tap_only)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event):
        if self._touch_active:
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._record_tap_press(event)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self._touch_active:
            event.accept()
            return
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.rect().contains(event.position().toPoint())
            and self._is_valid_tap(event)
        ):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def event(self, event):
        if self._handle_tap_touch(event):
            return True
        return super().event(event)


class DashboardSchemaList(QWidget):
    """声明式卡片列表：卡片直接平铺在自身垂直布局中，不自带滚动区

    高度随内容自然增长，由外层页面滚动区统一滚动，避免出现嵌套滚动
    和被人为截断的列表长度
    """

    selectionChanged = Signal(object)

    def __init__(self, schema, data=(), parent=None):
        super().__init__(parent)
        self.schema = schema
        self._data = list(data or [])
        self._selected_key = None
        self._selected_index = None
        self._expanded_index = None
        self._row_widgets = {}
        self._add_widget = None
        self._placeholder = None
        self._refreshing_height = False
        self._height_notify_pending = False
        self._last_flow_width = -1
        self._stack_base_height = None
        self._stack_base_actions = 0
        self._drag_source = None
        self._drag_target = None
        self._drag_start_position = None
        self._drag_global_position = None
        self._drag_active = False
        self._drop_indicator = QFrame(self)
        self._drop_indicator.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        self._drop_indicator.setStyleSheet(
            "background-color: #315E7D; border: none;"
        )
        self._drop_indicator.hide()
        self._drag_scroll_timer = QTimer(self)
        self._drag_scroll_timer.setInterval(45)
        self._drag_scroll_timer.timeout.connect(self._auto_scroll_drag)
        self._action_refresh_timer = QTimer(self)
        self._action_refresh_timer.setSingleShot(True)
        self._action_refresh_timer.setInterval(0)
        self._action_refresh_timer.timeout.connect(self._refresh_action_heights)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)
        self.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
        )
        self.set_data(self._data)

    def _key(self, data, index):
        field = self.schema.get("key")
        return data.get(field, index) if field else index

    def _value(self, data, field):
        if not field:
            return ""
        if isinstance(field, (list, tuple)):
            return " · ".join(str(data.get(f, "") or "") for f in field if data.get(f))
        return str(data.get(field, "") or "")

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.LeftButton:
                index = self._row_index_for_widget(watched)
                if index is not None:
                    self._drag_source = index
                    self._drag_target = index
                    self._drag_start_position = event.globalPosition().toPoint()
                    self._drag_global_position = self._drag_start_position
                    self._drag_active = False
            return super().eventFilter(watched, event)

        if event.type() == QEvent.Type.MouseMove and self._drag_source is not None:
            if event.buttons() & Qt.MouseButton.LeftButton:
                self._drag_global_position = event.globalPosition().toPoint()
                if (
                    not self._drag_active
                    and self._drag_start_position is not None
                    and (
                        self._drag_global_position
                        - self._drag_start_position
                    ).manhattanLength() >= QApplication.startDragDistance()
                ):
                    self._drag_active = True
                    self.select(self._drag_source)
                    self.setCursor(Qt.CursorShape.ClosedHandCursor)
                    self._drag_scroll_timer.start()
                if self._drag_active:
                    self._update_drop_target(self._drag_global_position)
                    return True

        if event.type() == QEvent.Type.MouseButtonRelease:
            if (
                self._drag_source is not None
                and event.button() == Qt.MouseButton.LeftButton
            ):
                dragging = self._drag_active
                if dragging:
                    self._drag_global_position = event.globalPosition().toPoint()
                    self._update_drop_target(self._drag_global_position)
                source = self._drag_source
                target = self._drag_target
                self._clear_drag_state()
                if dragging and target is not None:
                    self._reorder_data(source, target)
                    return True
                return super().eventFilter(watched, event)
        return super().eventFilter(watched, event)

    def _row_index_for_widget(self, widget):
        for index, (card, _action_host) in self._row_widgets.items():
            if widget is card or card.isAncestorOf(widget):
                return index
        return None

    def _find_scroll_area(self):
        widget = self.parentWidget()
        while widget is not None:
            if isinstance(widget, QScrollArea):
                return widget
            widget = widget.parentWidget()
        return None

    def _update_drop_target(self, global_position):
        if not self._data:
            self._drop_indicator.hide()
            self._drag_target = None
            return
        position = self.mapFromGlobal(global_position)
        target = len(self._data)
        indicator_y = self.height()
        for index in range(len(self._data)):
            info = self._row_widgets.get(index)
            if info is None:
                continue
            card = info[0]
            top = card.y()
            bottom = top + card.height()
            if position.y() < top:
                target = index
                indicator_y = top
                break
            if position.y() < bottom:
                if position.y() < top + card.height() / 2.0:
                    target = index
                    indicator_y = top
                else:
                    target = index + 1
                    indicator_y = bottom + 1
                break
        target = max(0, min(target, len(self._data)))
        self._drag_target = target
        height = max(2, round(2 * getattr(self.window(), "_scale", 1.0)))
        indicator_y = max(
            0, min(indicator_y - height // 2, max(0, self.height() - height))
        )
        self._drop_indicator.setGeometry(0, indicator_y, self.width(), height)
        self._drop_indicator.raise_()
        self._drop_indicator.show()

    def _auto_scroll_drag(self):
        if self._drag_global_position is None:
            return
        scale = getattr(self.window(), "_scale", 1.0)
        step = max(1, round(8 * scale))
        margin = max(18, round(24 * scale))
        area = self._find_scroll_area()
        if area is not None:
            viewport = area.viewport()
            y = viewport.mapFromGlobal(self._drag_global_position).y()
            bar = area.verticalScrollBar()
            if y < margin:
                bar.setValue(bar.value() - step)
            elif y > viewport.height() - margin:
                bar.setValue(bar.value() + step)
        self._update_drop_target(self._drag_global_position)

    def _clear_drag_state(self):
        self._drag_scroll_timer.stop()
        self._drop_indicator.hide()
        self.unsetCursor()
        self._drag_source = None
        self._drag_target = None
        self._drag_start_position = None
        self._drag_global_position = None
        self._drag_active = False

    def _reorder_data(self, source, target):
        count = len(self._data)
        if not (0 <= source < count):
            return
        order = list(range(count))
        moved_index = order.pop(source)
        if target > source:
            target -= 1
        target = max(0, min(target, len(order)))
        order.insert(target, moved_index)
        if order == list(range(count)):
            return

        old_data = list(self._data)
        expanded_index = self._expanded_index
        self._expanded_index = (
            order.index(expanded_index)
            if expanded_index is not None and expanded_index in order
            else None
        )
        reordered = [old_data[index] for index in order]
        self.set_data(reordered)

        callback = self.schema.get("reorder_callback")
        if callable(callback):
            callback(reordered, order)

    def _show_options(self, index, global_position):
        if not (0 <= index < len(self._data)):
            return
        expandable = self.schema.get("expandable") or {}
        actions = expandable.get("actions", [])
        if not actions:
            return
        record = self._data[index]
        # 与首页“退出”选单共用同一形式的菜单（Fluent 样式与弹出动画）
        dashboard = self.window()
        build_menu = getattr(dashboard, "_new_action_menu", None)
        menu = build_menu() if callable(build_menu) else QMenu(self)
        previous = getattr(self, "_options_menu", None)
        if previous is not None:
            previous.close()
        self._options_menu = menu
        menu.aboutToHide.connect(
            lambda current=menu:
            setattr(self, "_options_menu", None)
            if getattr(self, "_options_menu", None) is current else None
        )
        for action in actions:
            label = action.get("label", "操作")
            if callable(label):
                label = label(record)
            menu_action = menu.addAction(str(label))
            callback = action.get("callback")
            enabled = action.get("enabled")
            if callable(enabled):
                enabled = enabled(record)
            if enabled is not None:
                menu_action.setEnabled(bool(enabled))
            tool_tip = action.get("tool_tip", "")
            if callable(tool_tip):
                tool_tip = tool_tip(record)
            if tool_tip:
                menu_action.setToolTip(str(tool_tip))
            menu_action.triggered.connect(
                lambda _checked=False, cb=callback, rec=record, idx=index:
                cb(rec, idx) if callable(cb) else None
            )
        menu.popup(global_position)

    def _title_clicked(self, index):
        self.select(index)
        self.toggle_expanded(index)

    def selected_data(self):
        index = self._selected_index
        return self._data[index] if index is not None and 0 <= index < len(self._data) else None

    def selected_index(self):
        return self._selected_index if self._selected_index is not None else -1

    def select(self, index):
        if not (0 <= index < len(self._data)):
            self.clear_selection()
            return
        changed = index != self._selected_index
        self._selected_index = index
        self._selected_key = self._key(self._data[index], index)
        self._refresh_selection_styles()
        if changed:
            self.selectionChanged.emit(self.selected_data())

    def clear_selection(self):
        if self._selected_index is None and self._selected_key is None:
            return
        self._selected_index = None
        self._selected_key = None
        self._refresh_selection_styles()
        self.selectionChanged.emit(None)

    def _refresh_selection_styles(self):
        for index, (card, _action_host) in self._row_widgets.items():
            selected = index == self._selected_index
            if card.property("selected") == selected:
                continue
            card.setProperty("selected", selected)
            style = card.style()
            style.unpolish(card)
            style.polish(card)
            card.update()

    def _make_icon(self, icon_spec, record, size):
        if isinstance(icon_spec, dict):
            field = icon_spec.get("field", "enabled")
            icon_spec = icon_spec.get("enabled" if (record or {}).get(field, True) is not False else "disabled", "")
        if not icon_spec:
            return None
        # Icons are glyphs from Segoe MDL2 Assets, not ordinary text symbols.
        if isinstance(icon_spec, dict):
            glyph = icon_spec.get("glyph", "")
        else:
            glyph = str(icon_spec)
        if not glyph:
            return None
        size = max(1, round(size))
        icon_host = QWidget()
        icon_host.setObjectName("dashboardSchemaListIconHost")
        icon_host.setFixedSize(size, size)
        if isinstance(icon_spec, dict) and icon_spec.get("overlay"):
            base = QLabel(glyph, icon_host)
            base.setObjectName("dashboardSchemaListIcon")
            base.setAlignment(Qt.AlignmentFlag.AlignCenter)
            base.setGeometry(0, 0, size, size)
            base_font = QFont("Segoe MDL2 Assets")
            base_font.setPixelSize(max(1, round(size * 0.55)))
            base.setFont(base_font)
            overlay = QLabel(str(icon_spec["overlay"]), icon_host)
            overlay.setObjectName("dashboardSchemaListIconOverlay")
            overlay.setAlignment(Qt.AlignmentFlag.AlignCenter)
            overlay_offset = size // 2
            overlay_size = size - overlay_offset
            overlay.setGeometry(overlay_offset, overlay_offset, overlay_size, overlay_size)
            overlay_font = QFont("Segoe MDL2 Assets")
            overlay_font.setPixelSize(max(1, round(size * 0.32)))
            overlay.setFont(overlay_font)
        else:
            label = QLabel(glyph, icon_host)
            label.setObjectName("dashboardSchemaListIcon")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setGeometry(0, 0, size, size)
            font = QFont("Segoe MDL2 Assets")
            font.setPixelSize(max(1, round(size * 0.55)))
            label.setFont(font)
        return icon_host

    def _make_row(self, record, index, add_entry=False):
        spec = self.schema
        item_spec = spec.get("item", {})
        host = DashboardListCard(tap_only=add_entry)
        host.setObjectName("dashboardSchemaListCard")
        host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        host.setProperty("selected", False)
        host_layout = QVBoxLayout(host)
        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(0, 0, 0, 0)
        icon_spec = spec.get("add_icon") if add_entry else spec.get("icon")
        text_host = QWidget()
        text_layout = QVBoxLayout(text_host)
        text_layout.setContentsMargins(0, 0, 0, 0)
        title = DashboardListTitle(
            str(spec.get("add_title", "添加账户") if add_entry else self._value(record, item_spec.get("title"))),
            tap_only=add_entry,
        )
        title.setObjectName("settingsRowLabel")
        if add_entry:
            text_layout.addStretch(1)
        text_layout.addWidget(title)
        if add_entry:
            text_layout.addStretch(1)
        if not add_entry:
            # The standardized list permits exactly one subtitle line; cards
            # without a subtitle keep an empty line so all cards share a height.
            val = self._value(record, item_spec.get("subtitle"))
            lbl = QLabel(val or " ")
            lbl.setObjectName("settingsRowDescription")
            text_layout.addWidget(lbl)

        # 所有名片内部尺寸均由最终字体的行高推导，不用固定像素限制文字
        line_height = title.fontMetrics().height()
        text_gap = max(1, round(line_height * 0.2))
        card_margin = max(1, round(line_height * 0.5))
        text_layout.setSpacing(text_gap)
        host_layout.setContentsMargins(card_margin, card_margin, card_margin, card_margin)
        # 头部与动作区之间不留布局间距，间隔完全由动作区的上边距承担，这样
        # 动作区显隐时整张名片的高度只由可动画的 maximumHeight 决定，不会瞬跳
        host_layout.setSpacing(0)
        header_layout.setSpacing(max(1, round(line_height * 0.6)))
        if add_entry:
            text_host.setMinimumHeight(line_height * 2 + text_gap)

        # 右侧文字区域的总高度同时决定正方形图标区域和名片的自然高度
        text_height = text_host.sizeHint().height()
        icon = self._make_icon(icon_spec, record, text_height)
        if icon:
            header_layout.addWidget(icon, 0, Qt.AlignmentFlag.AlignVCenter)
        header_layout.addWidget(text_host, 1, Qt.AlignmentFlag.AlignVCenter)
        host_layout.addLayout(header_layout)

        action_host = None
        expandable = spec.get("expandable") or {}
        if not add_entry and expandable.get("actions"):
            action_host = _ActionFlowHost(host, header_layout.spacing())
            action_layout = action_host.flow
            text_offset = (icon.width() if icon else 0) + header_layout.spacing()
            action_layout.setContentsMargins(text_offset, text_gap * 3, 0, 0)
            action_layout.setSpacing(header_layout.spacing())
            for action in expandable["actions"]:
                if action.get("menu_only"):
                    continue
                action_label = action.get("label", "操作")
                if callable(action_label):
                    action_label = action_label(record)
                btn = DashboardColorButton(str(action_label), parent=action_host)
                if action.get("color"):
                    btn.setColor(action["color"])
                btn.setObjectName("dashboardActionButton")
                btn.apply_scale(getattr(self.window(), "_scale", 1.0))
                callback = action.get("callback")
                enabled = action.get("enabled")
                if callable(enabled):
                    enabled = enabled(record)
                if enabled is not None:
                    btn.setEnabled(bool(enabled))
                tool_tip = action.get("tool_tip", "")
                if callable(tool_tip):
                    tool_tip = tool_tip(record)
                if tool_tip:
                    btn.setToolTip(str(tool_tip))
                if action.get("pass_button"):
                    btn.clicked.connect(
                        lambda checked=False, cb=callback, rec=record,
                        idx=index, button=btn:
                        cb(rec, idx, button) if callable(cb) else None
                    )
                else:
                    btn.clicked.connect(
                        lambda checked=False, cb=callback, rec=record, idx=index:
                        cb(rec, idx) if callable(cb) else None
                    )
                action_layout.addWidget(btn)
            host_layout.addWidget(action_host)
            # 展开/收起动画：动作区高度在 0（收起）与自然高度（展开）之间过渡
            action_host.setMinimumHeight(0)
            # 必须按列表当前可用宽度测量换行后的真实高度；宽度未知时
            # 先按自然 sizeHint 记录，随后由尺寸变化重新测量
            action_host._expanded_height = self._measure_action_height(
                host, action_host
            )
            action_host.setMaximumHeight(
                action_host._expanded_height if self._expanded_index == index else 0
            )
            action_host.setVisible(self._expanded_index == index)
        if add_entry:
            callback = self.schema.get("add_callback")
            if callable(callback):
                title.clicked.connect(callback)
                host.clicked.connect(callback)
        else:
            title.clicked.connect(lambda row=index: self._title_clicked(row))
            host.clicked.connect(lambda row=index: self._title_clicked(row))
            for watched in (host, *host.findChildren(QWidget)):
                if isinstance(watched, DashboardColorButton):
                    continue
                watched.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                watched.customContextMenuRequested.connect(
                    lambda position, widget=watched, row=index:
                    self._show_options(row, widget.mapToGlobal(position))
                )
                if (
                    action_host is None
                    or watched is not action_host
                    and not action_host.isAncestorOf(watched)
                ):
                    watched.installEventFilter(self)

        self._layout.addWidget(host)
        if add_entry:
            self._add_widget = host
        else:
            self._row_widgets[index] = (host, action_host)
            if action_host is not None:
                action_host.setHeightRefreshCallback(
                    lambda row=index: self._refresh_action_height(row)
                )
        return host

    def set_data(self, data):
        previous_key = self._selected_key
        previous_expanded = self._expanded_index
        self._data = list(data or [])
        self._expanded_index = previous_expanded if previous_expanded is not None and previous_expanded < len(self._data) else None
        self._clear_rows()
        if self.schema.get("add_entry"):
            self._make_row({}, -1, add_entry=True)
        self._selected_index = None
        if not self._data:
            self._make_placeholder()
            self._selected_key = None
        else:
            for index, record in enumerate(self._data):
                self._make_row(record, index)
            if previous_key is not None:
                for index, record in enumerate(self._data):
                    if self._key(record, index) == previous_key:
                        self._selected_index = index
                        break
            if self._selected_index is None and self.schema.get("selection") == "first":
                self._selected_index = 0
            if self._selected_index is not None:
                self._selected_key = self._key(
                    self._data[self._selected_index], self._selected_index
                )
            else:
                self._selected_key = None
            self._refresh_selection_styles()
        self._layout.activate()
        self.updateGeometry()
        self._notify_height_changed()
        # 列表构建时宽度可能还未知，等布局落定后再按真实宽度校正一次
        self._action_refresh_timer.start()

    def _clear_rows(self):
        self._row_widgets = {}
        self._add_widget = None
        self._placeholder = None
        while self._layout.count():
            entry = self._layout.takeAt(0)
            widget = entry.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _make_placeholder(self):
        placeholder = QLabel(str(self.schema.get("empty_text", "暂无项目")))
        placeholder.setObjectName("dashboardSchemaListEmpty")
        placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._layout.addWidget(placeholder)
        self._placeholder = placeholder

    def refresh(self):
        self.set_data(self._data)

    def toggle_expanded(self, index):
        if not (0 <= index < len(self._data)):
            return
        self._expanded_index = None if self._expanded_index == index else index
        stack = self._category_stack()
        if stack is not None:
            self._stack_base_height = stack.height()
            self._stack_base_actions = self._total_action_height()
        for row, (_card, action_host) in self._row_widgets.items():
            if action_host is None:
                continue
            target = (
                action_host._expanded_height
                if row == self._expanded_index
                else 0
            )
            # 已经处于目标高度的行不再创建动画，否则每次展开都会同时
            # 驱动全部行的动画并逐帧同步容器高度，行数越多越容易掉帧
            if action_host.maximumHeight() == target:
                action_host.setVisible(target > 0)
                continue
            self._animate_row_height(action_host, target)
        self._sync_container_height()

    def _animate_row_height(self, action_host, target):
        """动作区高度在 0（收起）与自然高度（展开）间过渡

        展开先快后慢（OutCubic），收起先慢后快（InCubic）；只改变
        maximumHeight，交由 Qt 在下一轮事件循环统一重排，避免逐帧强制
        activate() 触发重复布局
        """
        previous = getattr(action_host, "_height_animation", None)
        if previous is not None:
            previous.stop()
        if target > 0:
            action_host.setVisible(True)
        animation = QPropertyAnimation(action_host, b"maximumHeight", action_host)
        animation.setDuration(200)
        animation.setStartValue(action_host.maximumHeight())
        animation.setEndValue(target)
        animation.setEasingCurve(
            QEasingCurve.Type.OutCubic
            if target > 0
            else QEasingCurve.Type.InCubic
        )

        def finish():
            if target == 0:
                action_host.setVisible(False)
            self._notify_height_changed()

        animation.valueChanged.connect(self._sync_container_height)
        animation.finished.connect(finish)
        action_host._height_animation = animation
        animation.start()

    def _category_stack(self):
        host = self._height_host()
        return getattr(host, "category_stack", None) if host is not None else None

    def _total_action_height(self):
        total = 0
        for _card, action_host in self._row_widgets.values():
            if action_host is None:
                continue
            total += action_host.maximumHeight()
        return total

    def _sync_container_height(self):
        """按各卡片动作区的实时高度同步外层分类容器高度

        逐帧读取实际展开高度，而非另设一条插值动画，因此展开/收起
        使用不同缓动曲线时容器仍能精确跟随，且不会逐帧重算整页
        sizeHint
        """
        if self._stack_base_height is None:
            return
        stack = self._category_stack()
        if stack is None:
            return
        height = self._stack_base_height + self._total_action_height() - self._stack_base_actions
        stack.setFixedHeight(round(height))

    def _action_layout_width(self, card):
        """名片内动作区可用的宽度"""
        width = self.width()
        layout = card.layout() if card is not None else None
        if layout is not None:
            margins = layout.contentsMargins()
            width -= margins.left() + margins.right()
        return width

    def _measure_action_height(self, card, action_host):
        """按当前可用宽度测量动作区换行后的高度；宽度未知时退回自然高度"""
        width = self._action_layout_width(card)
        if width <= 0:
            return action_host.sizeHint().height()
        return action_host.flow.heightForWidth(width)

    def _refresh_action_height(self, index, activate=True):
        """按列表可视宽度重算换行后的展开高度与卡片高度"""
        if self._refreshing_height:
            return
        row_info = self._row_widgets.get(index)
        if row_info is None:
            return
        card, action_host = row_info
        if action_host is None:
            return
        width = self._action_layout_width(card)
        if width <= 0:
            return
        self._refreshing_height = True
        try:
            action_host._expanded_height = action_host.flow.heightForWidth(width)
            if self._expanded_index == index:
                animation = getattr(action_host, "_height_animation", None)
                if (
                    animation is None
                    or animation.state() != QPropertyAnimation.State.Running
                ):
                    action_host.setMaximumHeight(action_host._expanded_height)
        finally:
            self._refreshing_height = False
        if activate:
            layout = card.layout()
            if layout is not None:
                layout.activate()
            card.updateGeometry()
            self._layout.activate()
            self.updateGeometry()

    def _refresh_action_heights(self):
        """统一重算全部行的高度，最后只做一次布局激活"""
        for index in list(self._row_widgets):
            self._refresh_action_height(index, activate=False)
        self._layout.activate()
        self.updateGeometry()
        self._notify_height_changed()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = event.size().width()
        if width == self._last_flow_width:
            return
        self._last_flow_width = width
        self._refresh_action_heights()

    def _height_host(self):
        """向上查找持有 category_stack 的分类页面"""
        widget = self.parentWidget()
        while widget is not None:
            if callable(getattr(widget, "_refresh_category_stack_height", None)):
                return widget
            widget = widget.parentWidget()
        return None

    def _notify_height_changed(self):
        """内容高度变化后，通知外层页面重新锁定分类容器高度"""
        if self._height_notify_pending:
            return
        self._height_notify_pending = True
        QTimer.singleShot(0, self._apply_height_notify)

    def _apply_height_notify(self):
        self._height_notify_pending = False
        self.updateGeometry()
        host = self._height_host()
        if host is not None:
            host._refresh_category_stack_height()


def _load_builtin_document(filename):
    if getattr(sys, "frozen", False):
        from _hwm_builtin_components import DOCUMENTS

        return json.loads(DOCUMENTS[filename])
    return _read_archive_json(DASHBOARD_BUILTIN_DIR / filename)


def _load_dashboard_entries(filename, bindings=None):
    if bindings is None:
        bindings = {}
    path = DASHBOARD_PAGE_DIR / filename
    document = _load_builtin_document(f"pages/{filename}")
    version = document.get("version") if isinstance(document, dict) else None
    if type(version) is not int or version != 1:
        raise ValueError(f"{path.name}：不支持的仪表盘页面定义版本")
    entries = document.get("entries")
    if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
        raise ValueError(f"{path.name}：entries 必须是对象列表")

    def resolve(value):
        if isinstance(value, list):
            return [resolve(item) for item in value]
        if isinstance(value, dict):
            if "$binding" in value:
                name = value["$binding"]
                if len(value) != 1 or not isinstance(name, str) or name not in bindings:
                    raise ValueError(f"{path.name}：无效的页面绑定 {name!r}")
                return bindings[name]
            return {key: resolve(item) for key, item in value.items()}
        return value

    return resolve(entries)


def populate_dashboard_action_menu(menu, choices, scale):
    actions = []
    for choice in choices:
        action = menu.addAction(str(choice["label"]))
        if choice.get("icon"):
            action.setIcon(_font_glyph_icon(
                choice["icon"], "#25252a", max(15, round(16 * scale))
            ))
        callback = choice["callback"]
        action.triggered.connect(lambda _checked=False, run=callback: run())
        actions.append(action)
    return actions


def connect_dashboard_action(button, spec, page):
    callback = spec.get("callback")
    choices = spec.get("menu")
    if choices is None and callable(callback):
        button.clicked.connect(lambda _checked=False: callback())
        return
    if callback is not None or not isinstance(choices, list) or not choices:
        raise ValueError("按钮必须提供 callback 或非空 menu")

    def open_menu():
        dashboard = getattr(page, "dashboard", page)
        menu = dashboard._new_action_menu()
        populate_dashboard_action_menu(menu, choices, dashboard._scale)
        menu.aboutToHide.connect(menu.deleteLater)
        dashboard._popup_action_menu(menu, button)

    button.clicked.connect(open_menu)


def build_standard_dashboard_footer(page, entries):
    footer = QWidget(page)
    footer.setObjectName("settingsFooter")
    row = QHBoxLayout(footer)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(0)
    components = DashboardComponents()
    for spec in entries:
        kind = spec["type"]
        if kind == "text":
            widget = QLabel(str(spec.get("text", "")), footer)
            widget.setObjectName("settingsStatus")
            components.bind_text(spec, widget)
            row.addWidget(widget, 1)
        elif kind in ("secondary", "primary"):
            color = spec.get("color")
            if color is None:
                color = ACCENT if kind == "primary" else _standard_button_color()
            widget = DashboardColorButton(
                str(spec["label"]), color, footer,
                disabled_color=spec.get("disabled_color"),
                disabled_text_color=spec.get("disabled_text_color"),
            )
            if spec.get("object_name"):
                widget.setObjectName(spec["object_name"])
            if spec.get("accessible_name"):
                widget.setAccessibleName(spec["accessible_name"])
                widget.setToolTip(spec["accessible_name"])
            widget.setEnabled(spec.get("enabled", True))
            connect_dashboard_action(widget, spec, page)
            components.buttons.append(widget)
            row.addWidget(widget)
        else:
            raise ValueError(f"未知页底栏项目类型: {kind!r}")
        components.register(spec, widget)
    if not any(spec["type"] == "text" for spec in entries):
        row.insertStretch(0, 1)
    components.refresh()
    return footer, components


def build_page_content(content, entries, page=None, *, components=None):
    return _build_page_content(
        content,
        entries,
        page,
        components=components,
        color_button_class=DashboardColorButton,
        schema_list_class=DashboardSchemaList,
        action_connector=connect_dashboard_action,
        accent=ACCENT,
    )


class DashboardSettingsPage(QWidget):
    """设置页以内嵌双栏布局呈现，并直接编辑应用配置"""

    SIDEBAR_GROUP_LABEL = "设置"

    CATEGORY_DEFINITIONS = (
        {
            "display_name": "作业浮窗",
            "content": "亮度和颜色、缩放与布局、显示区域",
            "glyph": "\uE7F4",
            "id": "display",
            "builder": "_build_display_category",
        },
        {
            "display_name": "作业显示",
            "content": "标题、作业文字和显示样式",
            "glyph": "\uE790",
            "id": "appearance",
            "builder": "_build_appearance_category",
        },
        {
            "display_name": "信息",
            "content": "学校、班级",
            "glyph": "\uE77B",
            "id": "custom_info",
            "builder": "_build_custom_info_category",
        },
        {
            "display_name": "程序",
            "content": "启动、打开方式和窗口尺寸",
            "glyph": "\uE71D",
            "id": "preferences",
            "builder": "_build_preferences_category",
        },
        {
            "display_name": "仪表盘外观",
            "content": "调整现代仪表盘的外观",
            "glyph": "\uE790",
            "id": "dashboard_appearance",
            "builder": "_build_dashboard_appearance_category",
        },
    )

    OPEN_ACTIONS = (
        ("fluent_dashboard", "现代仪表盘"),
        ("assignment_edit", "编辑作业"),
        ("assignment_editor", "作业编辑器（旧版）"),
    )
    TRAY_ACTIONS = TRAY_MENU_ACTIONS + (("menu", "托盘菜单"),)

    def __init__(self, dashboard):
        super().__init__(dashboard)
        self.dashboard = dashboard
        self._scale = max(
            MIN_UI_SCALE,
            min(MAX_UI_SCALE, getattr(dashboard, "_scale", 1.0)),
        )
        self._loading = True
        self._dirty = False
        self._config = load_config(CONFIG_FILE)
        self._animation_params = {}
        self._title_theme_params = {}
        self._title_theme_params_link = None
        self._title_theme_params_link_spec = None
        self._tray_menu_prefs = None
        self._controls = {}
        self._category_buttons = []
        self._categories = []
        self._category_glyphs = []
        self._search_items = []
        self._nav_icons = []
        self._row_layouts = []
        self._row_text_layouts = []
        self._sidebar_width_animation = None
        self._sidebar_toggle_animation = None
        self._sidebar_button_slide_animation = None
        self._settings_footer = None
        self._category_components = {}
        self._additional_footer_buttons = []
        self._build_ui()
        self._load_values()
        self._loading = False
        self.apply_scale(self._scale)

    def _build_ui(self):
        layout, right, right_layout = build_standard_dashboard_page(
            self, self.CATEGORY_DEFINITIONS
        )

        entries = _load_dashboard_entries("settings/footer.json", {
            "show_cancel": self._show_cancel_menu,
            "cancel": self._cancel_changes,
            "save": self._save,
        })
        footer, widgets = build_standard_dashboard_footer(self, entries)
        self._settings_footer = footer
        self.status = widgets["status"]
        self.cancel_button = widgets["cancel"]
        self.save_button = widgets["save"]
        self.cancel_menu = AnimatedActionMenu(self.cancel_button)
        self.cancel_menu.setObjectName("settingsCancelMenu")
        self.cancel_confirm_action, = populate_dashboard_action_menu(
            self.cancel_menu, next(entry["choices"] for entry in entries if entry.get("id") == "cancel"), self._scale
        )
        right_layout.addWidget(footer)
        layout.addWidget(right, 1)
        self._select_category(0)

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

    def _new_form_layout(self):
        layout = QFormLayout()
        layout.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow
        )
        layout.setHorizontalSpacing(round(18 * self._scale))
        layout.setVerticalSpacing(round(12 * self._scale))
        return layout

    def _add_form_row(self, layout, label, control):
        title = QLabel(label)
        title.setObjectName("settingsRowLabel")
        self._align_label(title)
        layout.addRow(title, control)
        return title

    @staticmethod
    def _create_standard_control(spec):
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
        elif kind == "long_text":
            control = LongTextEdit()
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

    def refresh_category(self, index):
        page = self.category_stack.widget(index)
        components = self._category_components.get(page)
        if components is not None:
            components.refresh()

    # Settings rows, sections, links and controls are rendered exclusively by
    # build_page_content() from declarative entries. Legacy _add_* row builders
    # were removed to avoid parallel imperative construction paths.

    def _build_display_category(self):
        page, _ = self._new_category()
        entries = _load_dashboard_entries("settings/display.json", {
            "display_animation_choices": [
                (key, entry["label"]) for key, entry in DISPLAY_ANIMATION_REGISTRY.items()
            ],
            "edit_animation_parameters": self._edit_animation_parameters,
        })
        self._animation_params_link = None
        return self._render_schema(page, entries)

    def _build_appearance_category(self):
        page, _ = self._new_category()
        entries = _load_dashboard_entries("settings/appearance.json", {
            "title_theme_choices": [
                (key, spec["label"]) for key, spec in TITLE_THEME_REGISTRY.items()
            ],
            "edit_title_theme_parameters": self._edit_title_theme_parameters,
        })
        theme_params_link = next(
            item for entry in entries for item in entry.get("children", ())
            if item.get("id") == "title_theme_parameters"
        )
        self._render_schema(page, entries)
        self._title_theme_params_link_spec = theme_params_link
        self._title_theme_params_link = theme_params_link["widget"]
        self._controls["title_theme"].currentIndexChanged.connect(
            self._update_title_theme_parameters_link
        )
        self._update_title_theme_parameters_link()
        return page

    def _build_preferences_category(self):
        page, _ = self._new_category()
        entries = _load_dashboard_entries("settings/preferences.json", {
            "open_actions": self.OPEN_ACTIONS,
            "tray_actions": self.TRAY_ACTIONS,
            "edit_tray_menu": self._edit_tray_menu,
        })
        self._render_schema(page, entries)
        return page

    def _build_custom_info_category(self):
        page, _ = self._new_category()
        entries = _load_dashboard_entries("settings/custom_info.json")
        self._render_schema(page, entries)
        return page

    def _build_dashboard_appearance_category(self):
        page, _ = self._new_category()
        entries = _load_dashboard_entries("settings/dashboard_appearance.json")
        self._render_schema(page, entries)
        return page

    def _load_values(self):
        self._loading = True
        for key, control in self._controls.items():
            self._set_control_value(control, self._config.get(key))
        self._loading = False
        self._dirty = False
        self.cancel_button.setEnabled(False)
        self.save_button.setEnabled(False)
        self.status.setText("更改会在保存后生效")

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

    def _mark_dirty(self, _key):
        if self._loading:
            return
        self._dirty = True
        self.cancel_button.setEnabled(True)
        self.save_button.setEnabled(True)
        self.status.setText("有尚未保存的更改")

    def _show_cancel_menu(self):
        if not self._dirty:
            return
        self.cancel_menu.adjustSize()
        menu_size = self.cancel_menu.sizeHint()
        position = self.cancel_button.mapToGlobal(
            QPoint(
                self.cancel_button.width() - menu_size.width(),
                -menu_size.height() - max(2, round(4 * self._scale)),
            )
        )
        self.cancel_menu.popup(position)

    def _cancel_changes(self):
        if not self._dirty:
            return
        self.cancel_menu.close()
        self._animation_params.clear()
        self._title_theme_params.clear()
        self._tray_menu_prefs = None
        self._load_values()
        self.status.setText("更改已取消")

    def _edit_animation_parameters(self, _link=None):
        animation = self._controls["display_animation"].currentData()
        specification = DISPLAY_ANIMATION_REGISTRY.get(animation)
        if specification is None:
            self.dashboard.show_message_popup(
                "动画参数", "所选动画没有可编辑的参数"
            )
            return

        fields = specification["parameters"]
        if not fields:
            self.dashboard.show_message_popup(
                "动画参数", "该动画没有可调整的参数"
            )
            return

        try:
            params = dict(
                self._animation_params.get(animation)
                or load_display_animation_params(APPLICATION_DIR, animation)
            )
        except (OSError, TypeError, ValueError) as error:
            self.dashboard.show_message_popup("加载动画参数失败", str(error))
            return

        sliders = {}
        children = []
        for key in fields:
            ui = ANIMATION_PARAMETER_UI.get(key)
            if ui is None:
                raise KeyError("动画参数缺少界面配置: {}".format(key))
            label, minimum, maximum, suffix, note = ui
            try:
                current = int(params.get(key, minimum))
            except (TypeError, ValueError):
                current = minimum
            control = NumberSlider(minimum, maximum, suffix, self)
            control.apply_scale(self._scale)
            control.setValue(current)
            sliders[key] = control
            children.append({
                "type": "item",
                "label": label,
                "note": note,
                "control": control,
            })

        def commit():
            self._animation_params[animation] = {
                key: control.value() for key, control in sliders.items()
            }
            self._mark_dirty("display_animation")
            self.dashboard.close_popup_page()

        content_entries = _load_dashboard_entries("popup/settings/animation_parameters.json", {
            "label": specification['label'],
            "children": children,
            "close_popup_page": self.dashboard.close_popup_page,
            "commit": commit,
            "accent": ACCENT,
        })
        self.dashboard.show_top_level_popup(
            "动画参数",
            entries=content_entries,
        )

    def _update_title_theme_parameters_link(self, *_args):
        if self._title_theme_params_link is None:
            return
        theme = self._controls["title_theme"].currentData()
        specification = TITLE_THEME_REGISTRY.get(theme, {})
        enabled = bool(specification.get("parameters"))
        label = self._title_theme_params_link_spec["label"]
        color = ACCENT if enabled else "#99969d"
        self._title_theme_params_link.setEnabled(enabled)
        self._title_theme_params_link.setText(
            '<a href="page-action" style="color: {}; text-decoration: underline;">{}</a>'.format(
                color, html.escape(label)
            )
        )

    def _edit_title_theme_parameters(self, _link=None):
        theme = self._controls["title_theme"].currentData()
        specification = TITLE_THEME_REGISTRY.get(theme)
        if specification is None or not specification["parameters"]:
            return

        try:
            params = self._title_theme_params.get(theme)
            if params is None:
                params = load_title_theme_params(APPLICATION_DIR, theme)
            params = dict(params)
        except (OSError, TypeError, ValueError) as error:
            self.dashboard.show_message_popup("加载标题主题参数失败", str(error))
            return

        controls = {}
        children = []
        for key, label, kind in specification["parameters"]:
            value = params.get(key, specification["defaults"][key])
            if kind == "color":
                control = SettingsColorButton(str(value), self)
                control.apply_scale(self._scale)
            else:
                ui = TITLE_THEME_PARAMETER_UI.get(key)
                if ui is None:
                    raise KeyError("标题主题参数缺少界面配置: {}".format(key))
                minimum, maximum, suffix, note = ui[1:]
                try:
                    current = int(value)
                except (TypeError, ValueError):
                    current = minimum
                control = NumberSlider(minimum, maximum, suffix, self)
                control.apply_scale(self._scale)
                control.setValue(current)
            controls[key] = control
            children.append({
                "type": "item",
                "label": label,
                "note": (
                    TITLE_THEME_PARAMETER_UI[key][4]
                    if kind != "color" else "点击色块选择颜色"
                ),
                "control": control,
            })

        def commit():
            self._title_theme_params[theme] = {
                key: (
                    control.color()
                    if isinstance(control, SettingsColorButton)
                    else control.value()
                )
                for key, control in controls.items()
            }
            self._mark_dirty("title_theme")
            self.dashboard.close_popup_page()

        content_entries = _load_dashboard_entries("popup/settings/title_theme_parameters.json", {
            "label": specification['label'],
            "children": children,
            "close_popup_page": self.dashboard.close_popup_page,
            "commit": commit,
            "accent": ACCENT,
        })
        self.dashboard.show_top_level_popup(
            "标题主题参数",
            entries=content_entries,
        )

    def _edit_tray_menu(self, _link=None):
        if self._tray_menu_prefs is not None:
            order, visible = self._tray_menu_prefs
            order = list(order)
            visible = set(visible)
        else:
            order, visible = normalize_tray_menu_preferences(self._config)
            order = list(order)
            visible = set(visible)
        action_labels = dict(TRAY_MENU_ACTIONS)

        def commit():
            self._tray_menu_prefs = (
                list(order), [key for key in order if key in visible]
            )
            self._mark_dirty("tray_menu")
            self.dashboard.close_popup_page()

        def set_visibility(key, checked):
            if checked:
                visible.add(key)
            else:
                visible.discard(key)

        def move(key, offset):
            position = order.index(key)
            target = position + offset
            if target < 0 or target >= len(order):
                return
            order[position], order[target] = order[target], order[position]
            rebuild()

        def build_entries():
            entries = []
            for key in order:
                position = order.index(key)
                row = QWidget()
                row_layout = QHBoxLayout(row)
                row_layout.setContentsMargins(0, 0, 0, 0)
                row_layout.setSpacing(round(4 * self._scale))
                up_button = DashboardColorButton("\u2191", parent=row)
                up_button.apply_scale(self._scale)
                up_button.setFixedSize(round(28 * self._scale), round(28 * self._scale))
                up_button.setEnabled(position > 0)
                up_button.clicked.connect(
                    lambda _=False, action_key=key: move(action_key, -1)
                )
                row_layout.addWidget(up_button)
                down_button = DashboardColorButton("\u2193", parent=row)
                down_button.apply_scale(self._scale)
                down_button.setFixedSize(round(28 * self._scale), round(28 * self._scale))
                down_button.setEnabled(position < len(order) - 1)
                down_button.clicked.connect(
                    lambda _=False, action_key=key: move(action_key, 1)
                )
                row_layout.addWidget(down_button)
                switch = SettingsSwitch(row)
                switch.apply_scale(self._scale)
                switch.setChecked(key in visible)
                switch.toggled.connect(
                    lambda checked, action_key=key: set_visibility(action_key, checked)
                )
                row_layout.addWidget(switch)
                entries.append({
                    "type": "item",
                    "label": action_labels[key],
                    "control": row,
                })
            actions = _load_dashboard_entries("popup/settings/tray_menu.json", {
                "close": self.dashboard.close_popup_page,
                "commit": commit,
                "accent": ACCENT,
            })
            return [*entries, *actions]

        def rebuild():
            popup = self.dashboard._popup_layer
            if popup is not None:
                popup.replace_current_page(
                    "托盘菜单",
                    build_entries(),
                    "调整托盘菜单项的顺序和显示状态",
                )

        self.dashboard.show_top_level_popup(
            "托盘菜单",
            entries=build_entries(),
            description="调整托盘菜单项的顺序和显示状态",
        )

    def _refresh_category_stack_height(self):
        """按当前分类页面的内容高度锁定 category_stack 的高度"""
        page_widget = self.category_stack.currentWidget()
        if page_widget is None:
            return
        self.category_stack.layout().activate()
        page_margins = self.category_stack.contentsMargins()
        self.category_stack.setFixedHeight(
            page_widget.sizeHint().height()
            + page_margins.top()
            + page_margins.bottom()
        )

    def _select_category(self, index, record=True):
        current = self.category_stack.currentIndex()
        if (
            record
            and index != current
            and self.dashboard._active_page is self
        ):
            self.dashboard._remember_view()
        self.category_stack.setCurrentIndex(index)
        self.refresh_category(index)
        self._refresh_category_stack_height()
        self.category_scroll.verticalScrollBar().setValue(0)
        title, description, _page = self._categories[index]
        self.category_title.setText(title)
        self.category_description.setText(description)
        for button_index, (button, _title, _description) in enumerate(self._category_buttons):
            button.setChecked(button_index == index)

    def _toggle_sidebar(self):
        if self.dashboard._sidebar_transitioning:
            return

        collapsed = not self.dashboard._sidebar_collapsed
        self.dashboard._sidebar_collapsed = collapsed
        self.dashboard._sidebar_transitioning = True
        self._set_expanded_sidebar_button_widths()

        start_width = self.sidebar.width()
        if collapsed:
            target_width = max(1, round(CAPTION_BUTTON_WIDTH * self._scale))
            slide_out = -start_width
            easing = QEasingCurve.Type.OutCubic
        else:
            target_width = max(
                210,
                min(
                    round(330 * self._scale),
                    round(self.dashboard._stack.width() * 0.36),
                ),
            )
            slide_out = self.sidebar_toggle_slot.width()
            easing = QEasingCurve.Type.InCubic

        self._sidebar_width_animation = QPropertyAnimation(
            self.sidebar, b"animatedWidth", self
        )
        self._sidebar_width_animation.setDuration(260)
        self._sidebar_width_animation.setStartValue(start_width)
        self._sidebar_width_animation.setEndValue(target_width)
        self._sidebar_width_animation.setEasingCurve(easing)
        self._sidebar_width_animation.finished.connect(
            lambda: self._finish_sidebar_transition(collapsed, easing)
        )

        self._sidebar_toggle_animation = QPropertyAnimation(
            self.sidebar_toggle_slot, b"slideOffset", self
        )
        self._sidebar_toggle_animation.setDuration(90)
        self._sidebar_toggle_animation.setStartValue(
            self.sidebar_toggle_slot.slideOffset
        )
        self._sidebar_toggle_animation.setEndValue(slide_out)
        self._sidebar_toggle_animation.setEasingCurve(easing)

        self._sidebar_width_animation.start()
        self._sidebar_toggle_animation.start()

    def _finish_sidebar_transition(self, collapsed, easing):
        self._apply_sidebar_mode(collapsed)
        self.apply_sidebar_width(
            self.dashboard._stack.width(), force=True
        )
        self.dashboard._sync_settings_titlebar()

        if not collapsed:
            sidebar_layout = self.sidebar.layout()
            if sidebar_layout is not None:
                sidebar_layout.activate()
            nav_stack_layout = self.sidebar.category_nav_stack.layout()
            if nav_stack_layout is not None:
                nav_stack_layout.activate()
            nav = self.sidebar.category_nav_stack.currentWidget()
            nav_layout = nav.layout() if nav is not None else None
            if nav_layout is not None:
                nav_layout.activate()

            animation = QParallelAnimationGroup(self)
            for slot in self.sidebar._button_slide_slots:
                slot.slideOffset = -slot.width()
                button_animation = QPropertyAnimation(
                    slot, b"slideOffset", animation
                )
                button_animation.setDuration(80)
                button_animation.setStartValue(-slot.width())
                button_animation.setEndValue(0)
                button_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
                animation.addAnimation(button_animation)
            animation.finished.connect(self._complete_sidebar_transition)
            self._sidebar_button_slide_animation = animation
            animation.start()
            return

        slide_in = (
            self.sidebar_toggle_slot.width()
        )
        self.sidebar_toggle_slot.slideOffset = slide_in
        self._sidebar_toggle_animation = QPropertyAnimation(
            self.sidebar_toggle_slot, b"slideOffset", self
        )
        self._sidebar_toggle_animation.setDuration(90)
        self._sidebar_toggle_animation.setStartValue(slide_in)
        self._sidebar_toggle_animation.setEndValue(0)
        self._sidebar_toggle_animation.setEasingCurve(easing)
        self._sidebar_toggle_animation.finished.connect(
            self._complete_sidebar_transition
        )
        self._sidebar_toggle_animation.start()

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
            button.setProperty("sidebarCollapsed", collapsed)
            button.style().unpolish(button)
            button.style().polish(button)
            button.update()

        self.search_container.setVisible(not collapsed)
        self.group_container.setVisible(not collapsed)
        self.sidebar_toggle.setToolTip(
            "展开侧边栏" if collapsed else "折叠侧边栏"
        )

    def _complete_sidebar_transition(self):
        self.dashboard._sidebar_transitioning = False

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

    def global_search_entries(self):
        entries = []
        for index, (title, description, _page) in enumerate(self._categories):
            entries.append(
                {
                    "title": title,
                    "description": description,
                    "glyph": self._category_glyphs[index],
                    "target": ("settings", index, None),
                }
            )
        for item in self._search_items:
            category_title = self._categories[item["category_index"]][0]
            entries.append(
                {
                    "title": item["title"],
                    "description": f'{category_title} · {item["description"]}',
                    "glyph": item["glyph"],
                    "target": (
                        "settings",
                        item["category_index"],
                        item["row"],
                    ),
                }
            )
        return entries

    def show_search_result(self, index, row=None):
        self._select_category(index, record=False)
        if row is not None:
            self.category_stack.layout().activate()
            self.category_scroll.ensureWidgetVisible(
                row, 0, max(40, round(80 * self._scale))
            )

    def _save(self):
        updated = dict(self._config)
        for key, control in self._controls.items():
            updated[key] = self._control_value(control)

        if self._tray_menu_prefs is not None:
            order, visible = self._tray_menu_prefs
            updated["tray_menu_action_order"] = list(order)
            updated["tray_menu_visible_actions"] = list(visible)

        if updated["display_range_left_percent"] >= updated["display_range_right_percent"]:
            self._show_validation_error("显示区域的左侧必须小于右侧")
            return
        if updated["display_range_top_percent"] >= updated["display_range_bottom_percent"]:
            self._show_validation_error("显示区域的顶部必须小于底部")
            return
        for key in ("assignment_font_color", "secondary_assignment_font_color"):
            if not QColor(str(updated[key])).isValid():
                self._show_validation_error("{}不是有效的颜色值".format(
                    "作业字体颜色" if key == "assignment_font_color" else "次要作业颜色"
                ))
                return

        try:
            if self._animation_params or self._title_theme_params:
                create_custom_backup(APPLICATION_DIR)
                for name, params in self._animation_params.items():
                    save_display_animation_params(APPLICATION_DIR, name, params)
                for name, params in self._title_theme_params.items():
                    save_title_theme_params(APPLICATION_DIR, name, params)
            if CONFIG_FILE.is_file():
                ensure_backup_layout(APPLICATION_DIR)
                backup = next_backup_path(
                    backup_directory(APPLICATION_DIR, "config"),
                    ".json.bak",
                    automatic=True,
                )
                shutil.copy2(CONFIG_FILE, backup)
            save_config(CONFIG_FILE, updated)
            update_display_startup(updated["auto_start_display"])
        except (OSError, TypeError, ValueError) as error:
            self.dashboard.show_message_popup("保存失败", str(error))
            self.status.setText("保存失败")
            return

        restart_required = any(
            self._config.get(key) != updated.get(key)
            for key in RESTART_REQUIRED_CONFIG_KEYS
        )
        self._config = updated
        self._animation_params.clear()
        self._title_theme_params.clear()
        self._tray_menu_prefs = None
        self._dirty = False
        self.cancel_button.setEnabled(False)
        self.save_button.setEnabled(False)
        self.status.setText("设置已保存")
        try:
            update_stats(APPLICATION_DIR, settings_saved=1)
        except OSError:
            pass
        notify_config_saved()
        if restart_required:
            show_restart_notification()
        else:
            show_windows_notification("已保存 Homework Manager 配置", "保存完成")

    def _show_validation_error(self, message):
        self.dashboard.show_message_popup("设置无效", message)

    def apply_sidebar_width(self, width=None, force=False):
        if self.dashboard._sidebar_transitioning and not force:
            return
        width = self.width() if width is None else width
        if self.dashboard._sidebar_collapsed:
            width = max(1, round(CAPTION_BUTTON_WIDTH * self._scale))
            self.sidebar.setFixedWidth(width)
            for button, _title, _description in self._category_buttons:
                button.setFixedSize(width, width)
            self.home_button.setFixedSize(width, width)
            self.sidebar_toggle.setFixedSize(width, width)
            return
        self.sidebar.setFixedWidth(
            max(210, min(round(330 * self._scale), round(width * 0.36)))
        )
        self._set_expanded_sidebar_button_widths()

    def apply_scale(self, scale):
        self._scale = scale
        self.apply_sidebar_width(self.dashboard._stack.width())
        combo_width = round(260 * scale)
        for control in self._controls.values():
            if isinstance(control, SettingsComboBox):
                control.setFixedWidth(combo_width)
                control.apply_scale(scale)
            elif isinstance(control, SettingsLineEdit):
                control.setFixedWidth(round(260 * scale))
                control.set_border_width(control.BORDER_WIDTH * scale)
            elif isinstance(control, SettingsColorButton):
                control.apply_scale(scale)
        self.cancel_button.apply_scale(scale)
        cancel_size = max(32, round(36 * scale))
        self.cancel_button.setFixedSize(cancel_size, cancel_size)
        cancel_icon_size = max(15, round(16 * scale))
        self.cancel_button.setIconSize(QSize(cancel_icon_size, cancel_icon_size))
        self.save_button.apply_scale(scale)
        self.save_button.setMinimumWidth(round(92 * scale))
        self.save_button.setFixedHeight(round(36 * scale))
        for button in self._additional_footer_buttons:
            button.apply_scale(scale)
            button.setFixedHeight(round(36 * scale))
        cancel_font = QFont(self.font())
        cancel_font.setFamilies(["Segoe UI", "Microsoft YaHei UI"])
        cancel_font.setPixelSize(max(9, round(14 * scale)))
        self.cancel_menu.setFont(cancel_font)
        self.cancel_menu.setMinimumWidth(self.cancel_button.width())
        cancel_icon_size = max(15, round(16 * scale))
        self.cancel_confirm_action.setIcon(
            _font_glyph_icon("\uE73E", "#25252a", cancel_icon_size)
        )
        self.status.setContentsMargins(round(10 * scale), 0, 0, 0)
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
        self.category_stack.setContentsMargins(
            round(24 * scale),
            round(4 * scale),
            round(30 * scale),
            round(22 * scale),
        )
        icon_size = max(14, round(22 * scale))
        search_size = max(10, round(16 * scale))
        card_description_size = max(9, round(14 * scale))
        search_pad_left = max(6, round(12 * scale))
        search_pad_right = max(10, round(24 * scale))
        for button, glyph in self._nav_icons:
            button.setIcon(_font_glyph_icon(glyph, "#25252a", icon_size))
            button.setIconSize(QSize(icon_size, icon_size))
        for text_layout in self._row_text_layouts:
            text_layout.setSpacing(max(3, round(6 * scale)))
        row_padding = round(12 * scale)
        for row_layout in self._row_layouts:
            row_layout.setContentsMargins(0, row_padding, 0, row_padding)
        for control in self._controls.values():
            if isinstance(control, (NumberSlider, SettingsSwitch)):
                control.apply_scale(scale)
        self.category_stack.setStyleSheet(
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
                padding-top: {round(22 * scale)}px;
                padding-bottom: {round(8 * scale)}px;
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
            QLineEdit#settingsControl, QDoubleSpinBox#settingsControl {{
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
            QLineEdit#settingsValueEditor {{
                background: #ffffff;
                border: none;
                color: #242328;
                font-size: {max(9, round(14 * scale))}px;
                padding: 0px {round(4 * scale)}px;
            }}
            """
        )
        self.setStyleSheet(
            standard_dashboard_page_chrome_style(
                scale, search_pad_left, search_pad_right
            )
            + f"""
            QWidget#settingsFooter {{
                background: #ffffff;
                border-top: 1px solid #e8e8e8;
                padding: {round(10 * scale)}px {round(30 * scale)}px;
            }}
            QLabel#settingsStatus {{
                color: #77747b;
                font-size: {max(9, round(12 * scale))}px;
            }}
            QLabel#settingsLink {{
                font-size: {card_description_size}px;
            }}
            QMenu#settingsCancelMenu {{
                background: #f2f2f2;
                color: #242328;
                border: 1px solid #7a7a7a;
                padding: {max(2, round(3 * scale))}px 0px;
            }}
            QMenu#settingsCancelMenu::item {{
                background: transparent;
                padding: {max(6, round(8 * scale))}px {max(18, round(24 * scale))}px {max(6, round(8 * scale))}px {max(14, round(20 * scale))}px;
            }}
            QMenu#settingsCancelMenu::icon {{
                left: {max(14, round(20 * scale))}px;
            }}
            QMenu#settingsCancelMenu::item:selected {{
                background: #d8d8d8;
                color: #242328;
            }}
            """
        )
        # scale 改变后 margins / 字号都变了，等事件循环空闲后 layout 重算完
        # 再按新的 sizeHint 锁定 category_stack 高度
        QTimer.singleShot(0, self._refresh_category_stack_height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._scale:
            self.apply_sidebar_width(self.dashboard._stack.width())
            self.dashboard._sync_settings_titlebar()


ASSIGNMENT_SUBJECT_NAMES = {
    "chinese": "语文", "maths": "数学", "english": "外语", "history": "历史",
    "politics": "政治", "physics": "物理", "chemistry": "化学",
    "biology": "生物", "geography": "地理", "it": "信息", "pe": "体育",
    "music": "音乐", "art": "美术", "other": "其他",
}
ASSIGNMENT_SUBJECT_GLYPHS = {
    "chinese": "\uE982", "maths": "\uE8EF", "english": "\uE774",
    "history": "\uE81C", "politics": "\uE825", "physics": "\uE781",
    "chemistry": "\uE71C", "biology": "\uE8BE", "geography": "\uE909",
    "it": "\uE99A", "pe": "\uE805", "music": "\uE8D6",
    "art": "\uE771", "other": "\uECA5",
}


class DashboardAssignmentPage(DashboardSettingsPage):
    """Subject-based assignment editor embedded in the modern dashboard."""

    SIDEBAR_GROUP_LABEL = "编辑"

    def __init__(self, dashboard):
        self.assignments = self._load_assignments()
        self._assignment_lists = {}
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
        super().__init__(dashboard)
        self.group_label.setText(self.SIDEBAR_GROUP_LABEL)
        self.search.setPlaceholderText("查找项目和功能")
        self._settings_footer.hide()
        self.status.setText("更改会立即保存")
        self.cancel_button.hide()
        self.save_button.hide()
        self._refresh_assignment_views()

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
                if not isinstance(subject, str) or not subject.strip():
                    raise ValueError("科目名称必须是非空字符串")
                if not isinstance(entries, list):
                    raise ValueError("科目作业必须是 JSON 数组")
                normalized = []
                for entry in entries:
                    if isinstance(entry, str) and entry.strip():
                        normalized.append({"assignment": entry.strip(), "hide": False})
                    elif isinstance(entry, dict):
                        text = entry.get("assignment")
                        if not isinstance(text, str) or not text.strip():
                            raise ValueError("作业项必须是非空字符串")
                        item = dict(entry)
                        item["assignment"] = text.strip()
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
                self._refresh_assignment_views()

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
        build_page_content(layout, entries, components=components)
        assignment_list = components["assignments"]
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
            record["_dashboard_status"] = " · ".join(details)
            data.append(record)
        return data

    def _refresh_assignment_views(self):
        for key, assignment_list in self._assignment_lists.items():
            _category_index, subject = key
            assignment_list.set_data(self._assignment_card_data(subject))
        self._refresh_category_stack_height()

    def apply_scale(self, scale):
        super().apply_scale(scale)
        for assignment_list in self._assignment_lists.values():
            assignment_list.refresh()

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
        if self._persist_assignments():
            self._refresh_assignment_views()

    def _remove_assignment(self, subject, index):
        del self.assignments[subject][index]
        if self._persist_assignments():
            self._refresh_assignment_views()

    def _copy_assignment(self, subject, index):
        duplicate = copy.deepcopy(self.assignments[subject][index])
        duplicate["date_modified"] = datetime.now().isoformat(timespec="seconds")
        self.assignments[subject].insert(index + 1, duplicate)
        if self._persist_assignments():
            self._refresh_assignment_views()

    def _move_assignment(self, subject, index):
        targets = [key for key in self._assignment_subjects if key != subject]
        if not targets:
            self.dashboard.show_message_popup("无法移动", "没有其他科目可供移动")
            return
        content = QWidget()
        form = QVBoxLayout(content)
        label = QLabel("移动到科目")
        label.setObjectName("settingsRowLabel")
        form.addWidget(label)
        selector = SettingsComboBox()
        selector.apply_scale(self._scale)
        selector.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        selector.setFixedHeight(max(28, round(36 * self._scale)))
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
                self._refresh_assignment_views()

        confirm.clicked.connect(commit)
        self.dashboard.show_top_level_popup("移动作业", custom_content=content)

    def _open_assignment_editor(self, subject, index=None):
        editing = index is not None
        original = dict(self.assignments[subject][index]) if editing else {}
        content = QWidget()
        form = QVBoxLayout(content)
        assignment_label = QLabel("作业内容")
        assignment_label.setObjectName("settingsRowLabel")
        form.addWidget(assignment_label)

        clipboard_scroll = QScrollArea()
        clipboard_scroll.setObjectName("assignmentClipboardScroll")
        clipboard_scroll.setFrameShape(QFrame.Shape.NoFrame)
        clipboard_scroll.setWidgetResizable(True)
        clipboard_scroll.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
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
        clipboard_scroll.setFixedHeight(max(48, round(54 * self._scale)))
        clipboard_host = QWidget()
        clipboard_host.setObjectName("assignmentClipboardHost")
        clipboard_layout = QHBoxLayout(clipboard_host)
        clipboard_layout.setContentsMargins(0, 0, 0, 0)
        clipboard_scroll.setWidget(clipboard_host)

        text_editor = LongTextEdit(original.get("assignment", ""))
        text_editor.apply_scale(self._scale)
        form.addWidget(text_editor, 1)
        form.addWidget(clipboard_scroll)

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
            name_label = QLabel("显示名称")
            name_label.setObjectName("settingsRowLabel")
            page_layout.addWidget(name_label)
            name_input = SettingsLineEdit(initial.get("display_name", ""))
            name_input.apply_scale(self._scale)
            page_layout.addWidget(name_input)
            content_label = QLabel("内容")
            content_label.setObjectName("settingsRowLabel")
            page_layout.addWidget(content_label)
            content_input = LongTextEdit(initial.get("content", ""))
            content_input.apply_scale(self._scale)
            content_input.setMinimumHeight(round(120 * self._scale))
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
                updated = {"display_name": display_name, "content": value}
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
            self.dashboard._popup_action_menu(menu, button)

        def refresh_clipboard_buttons():
            while clipboard_layout.count():
                item = clipboard_layout.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()
            total_width = 0
            button_heights = []
            for button_index, item in load_clipboard_buttons():
                button = DashboardColorButton(item["display_name"])
                button.apply_scale(self._scale)
                button_height = button.sizeHint().height()
                button.setFixedHeight(button_height)
                button_heights.append(button_height)
                button.setFixedWidth(
                    button.fontMetrics().horizontalAdvance(button.text())
                    + round(20 * self._scale)
                )
                button.clicked.connect(
                    lambda _checked=False, value=item["content"]:
                    append_clipboard_content(value)
                )
                button.setContextMenuPolicy(
                    Qt.ContextMenuPolicy.CustomContextMenu
                )
                button.customContextMenuRequested.connect(
                    lambda _position, target=button, index=button_index,
                    record=item:
                    show_clipboard_button_menu(target, index, record)
                )
                clipboard_layout.addWidget(button)
                total_width += button.width()
            add_button = DashboardColorButton("+", ACCENT)
            add_button.apply_scale(self._scale)
            add_height = add_button.sizeHint().height()
            add_button.setFixedSize(
                max(round(36 * self._scale), add_button.sizeHint().width()),
                add_height,
            )
            button_heights.append(add_height)
            add_button.clicked.connect(
                lambda _checked=False: open_clipboard_button_editor()
            )
            clipboard_layout.addWidget(add_button)
            total_width += add_button.width()
            clipboard_layout.setSpacing(
                max(1, round(add_button.fontMetrics().height() * 0.6))
            )
            if clipboard_layout.count() > 1:
                total_width += clipboard_layout.spacing() * (
                    clipboard_layout.count() - 1
                )
            clipboard_layout.addStretch(1)
            clipboard_host.setMinimumWidth(total_width)
            row_height = max(button_heights)
            clipboard_host.setFixedHeight(row_height)
            clipboard_scroll.setFixedHeight(row_height + max(4, round(8 * self._scale)))

        refresh_clipboard_buttons()

        properties = QHBoxLayout()
        hide = SettingsSwitch("隐藏", show_state_text=False)
        hide.apply_scale(self._scale)
        hide.setChecked(original.get("hide", False))
        ignore_prefix = SettingsSwitch("忽略前缀", show_state_text=False)
        ignore_prefix.apply_scale(self._scale)
        ignore_prefix.setChecked(original.get("ignore_prefix", False))
        ignore_suffix = SettingsSwitch("忽略后缀", show_state_text=False)
        ignore_suffix.apply_scale(self._scale)
        ignore_suffix.setChecked(original.get("ignore_suffix", False))
        secondary = SettingsSwitch("次要作业", show_state_text=False)
        secondary.apply_scale(self._scale)
        secondary.setChecked(original.get("secondary", False))
        for control in (hide, ignore_prefix, ignore_suffix, secondary):
            properties.addWidget(control)
        form.addLayout(properties)

        schedule_box = QGroupBox("计划")
        schedule_layout = self._new_form_layout()
        schedule_box.setLayout(schedule_layout)
        schedule_type = SettingsComboBox()
        schedule_type.apply_scale(self._scale)
        schedule_type.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        schedule_type.setFixedHeight(max(28, round(36 * self._scale)))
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
        weekday_label = self._add_form_row(
            schedule_layout, "星期", weekday_host
        )
        selected_days = set(
            current_schedule.get("weekdays", [])
            if current_schedule and current_schedule.get("type") == "weekly"
            else []
        )
        for name, day in WEEKDAYS:
            check = SettingsSwitch(
                name, show_state_text=False, compact=True
            )
            check.apply_scale(self._scale)
            check.setChecked(day in selected_days)
            weekday_checks[day] = check
            weekday_layout.addWidget(check)
        all_day = SettingsSwitch("全天", show_state_text=False)
        all_day.apply_scale(self._scale)
        all_day.setChecked(
            current_schedule.get("all_day", True)
            if current_schedule and current_schedule.get("type") == "weekly"
            else True
        )
        schedule_layout.addRow("", all_day)
        start_time = SettingsLineEdit(
            current_schedule.get("start_time", "08:00")
            if current_schedule and current_schedule.get("type") == "weekly"
            else "08:00"
        )
        end_time = SettingsLineEdit(
            current_schedule.get("end_time", "17:00")
            if current_schedule and current_schedule.get("type") == "weekly"
            else "17:00"
        )
        for field in (start_time, end_time):
            field.apply_scale(self._scale)
            field.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
            )
            field.setMinimumWidth(0)
        weekly_times = QWidget()
        weekly_times_layout = QHBoxLayout(weekly_times)
        weekly_times_layout.setContentsMargins(0, 0, 0, 0)
        weekly_times_layout.addWidget(QLabel("开始"))
        weekly_times_layout.addWidget(start_time)
        weekly_times_layout.addWidget(QLabel("结束"))
        weekly_times_layout.addWidget(end_time)
        weekly_times_label = self._add_form_row(
            schedule_layout, "时间（HH:MM）", weekly_times
        )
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
            schedule_layout, "开始日期（可留空）", range_start
        )
        range_end_label = self._add_form_row(
            schedule_layout, "结束日期（可留空）", range_end
        )
        form.addWidget(schedule_box)

        date_format_hint = QLabel("日期格式：YYYY-MM-DD HH:MM")

        def update_schedule_controls():
            kind = schedule_type.currentData()
            is_weekly = kind == "weekly"
            is_date_time = kind == "date_time"
            weekday_host.setVisible(is_weekly)
            weekday_label.setVisible(is_weekly)
            all_day.setVisible(is_weekly)
            weekly_times.setVisible(is_weekly)
            weekly_times_label.setVisible(is_weekly)
            start_time.setEnabled(is_weekly and not all_day.isChecked())
            end_time.setEnabled(is_weekly and not all_day.isChecked())
            range_start.setVisible(is_date_time)
            range_start_label.setVisible(is_date_time)
            range_end.setVisible(is_date_time)
            range_end_label.setVisible(is_date_time)
            date_format_hint.setVisible(is_date_time)
            hide.setEnabled(kind == "none")

        schedule_type.currentIndexChanged.connect(update_schedule_controls)
        all_day.toggled.connect(update_schedule_controls)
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

        def commit():
            text = text_editor.toPlainText().strip()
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
                        "all_day": all_day.isChecked(),
                        "start_time": start_time.text().strip(),
                        "end_time": end_time.text().strip(),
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
            changed.update({
                "assignment": text,
                "hide": (
                    not schedule_is_active(schedule)
                    if schedule is not None else hide.isChecked()
                ),
                "ignore_prefix": ignore_prefix.isChecked(),
                "ignore_suffix": ignore_suffix.isChecked(),
                "secondary": secondary.isChecked(),
                "date_modified": datetime.now().isoformat(timespec="seconds"),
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
                self._refresh_assignment_views()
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


class DashboardPushSignals(QObject):
    smtp_checked = Signal(object)
    push_finished = Signal(object)


class DashboardPushPage(DashboardSettingsPage):
    """Native dashboard UI for email and DingTalk push channels."""

    SIDEBAR_GROUP_LABEL = "推送"
    PUSH_CATEGORIES = (
        ("定时推送", "设置每日自动推送", "\uE121"),
        ("邮件", "管理收件邮箱和发件邮箱", "\uE715"),
        ("钉钉", "管理钉钉接收群组", "\uE902"),
        ("格式", "编辑消息格式", "\uE790"),
    )
    CATEGORY_DEFINITIONS = tuple(
        {
            "display_name": title,
            "content": description,
            "glyph": glyph,
            "id": category,
            "builder": builder,
        }
        for (title, description, glyph), category, builder in zip(
            PUSH_CATEGORIES,
            ("schedule", "mail", "dingtalk", "format"),
            ("_build_schedule", "_build_subscribers",
             "_build_dingtalk_subscribers", "_build_format"),
        )
    )
    SALUTATIONS = ("无", "同学", "妈妈", "爸爸", "爷爷", "奶奶", "家长", "老师", "自定义")

    def __init__(self, dashboard):
        self._animation_link_gap = QSpacerItem(
            0, 0, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
        )
        self._tray_link_gap = QSpacerItem(
            0, 0, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
        )
        self._push_footer_components = None
        from subscriptionService import load_settings
        self.push_settings = load_settings()
        self._source_vars = {}
        self.security = None
        self.smtp_status_label = None
        self._component_controls = []
        self._smtp_check_generation = 0
        self._push_in_progress = False
        super().__init__(dashboard)
        self.search.setPlaceholderText("查找项目和功能")
        self.group_label.setText(self.SIDEBAR_GROUP_LABEL)
        self._settings_footer.hide()
        entries = _load_dashboard_entries("push/footer.json", {
            "save_schedule": self._save_schedule,
            "send_push": self._show_send_push_confirm,
            "dingtalk_message": self._open_dingtalk_message_popup,
            "send_dingtalk": self._show_send_dingtalk_confirm,
            "edit_settings": self._open_settings_file,
            "save_format": self._save_format,
        })
        footer, widgets = build_standard_dashboard_footer(self, entries)
        footer_layout = self._settings_footer.parentWidget().layout()
        footer_layout.insertWidget(footer_layout.indexOf(self._settings_footer) + 1, footer)
        self._push_footer_components = widgets
        self.status = widgets["status"]
        self.save_schedule_button = widgets["save_schedule"]
        self.send_push_button = widgets["send_push"]
        self.dingtalk_message_button = widgets["dingtalk_message"]
        self.send_dingtalk_button = widgets["send_dingtalk"]
        self.edit_settings_button = widgets["edit_settings"]
        self.save_format_button = widgets["save_format"]
        self._update_send_push_button()
        self._select_category(
            self.category_stack.currentIndex(), record=False
        )
        self._push_signals = DashboardPushSignals(self)
        self._push_signals.smtp_checked.connect(self._show_smtp_result)
        self._push_signals.push_finished.connect(self._show_push_result)

    def _select_category(self, index, record=True):
        super()._select_category(index, record)
        if self._push_footer_components is not None:
            self._push_footer_components.select_category(index)

    def _configure_component(self, control, track=True):
        scale = self._scale
        if isinstance(control, SettingsLineEdit):
            control.apply_scale(scale)
            control.setFixedWidth(round(260 * scale))
            control.setSizePolicy(
                QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
            )
        elif isinstance(control, SettingsComboBox):
            control.apply_scale(scale)
            control.setFixedWidth(round(260 * scale))
            control.setFixedHeight(max(28, round(36 * scale)))
            control.setSizePolicy(
                QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
            )
        elif isinstance(control, LongTextEdit):
            control.apply_scale(scale)
        elif isinstance(control, SettingsSwitch):
            control.apply_scale(scale)
        if track and control not in self._component_controls:
            self._component_controls.append(control)
        return control

    def _build_subscribers(self):
        page, _ = self._new_category()
        entries = _load_dashboard_entries("push/mail_subscribers.json", {
            "subscribers": self.push_settings.get("subscribers", []),
            "add_subscriber": lambda: self._open_subscriber_editor(),
            "reorder_subscribers": self._reorder_subscriber_cards,
            "edit_subscriber": self._edit_subscriber,
            "remove_subscriber": self._remove_subscriber,
            "subscriber_toggle_label": lambda record:
                "启用" if record.get("enabled", True) is False else "禁用",
            "toggle_subscriber": self._toggle_subscriber,
            "move_subscriber_up": lambda record, index: self._move_subscriber(index, -1),
            "move_subscriber_down": lambda record, index: self._move_subscriber(index, 1),
            "open_smtp_settings": self._open_smtp_popup,
        })
        self._render_schema(page, entries)
        self.subscriber_list = self._category_components[page]["subscribers"]
        self._update_send_push_button()
        return page

    def _save_push_settings(self):
        from subscriptionService import save_settings
        try:
            save_settings(self.push_settings)
        except (OSError, ValueError, TypeError) as error:
            self.status.setText("保存失败：{}".format(error))
            return False
        self.status.setText("推送设置已保存")
        self._update_send_push_button()
        return True

    def _update_send_push_button(self):
        button = getattr(self, "send_push_button", None)
        has_recipients = any(
            person.get("enabled", True) is not False
            for person in self.push_settings.get("subscribers", [])
        )
        if button is not None:
            button.setEnabled(has_recipients and not self._push_in_progress)
        dingtalk_button = getattr(self, "send_dingtalk_button", None)
        has_dingtalk = any(
            subscriber.get("enabled", True) is not False
            for subscriber in self.push_settings.get("dingtalk_subscribers", [])
        )
        if dingtalk_button is not None:
            dingtalk_button.setEnabled(has_dingtalk and not self._push_in_progress)
        message_button = getattr(self, "dingtalk_message_button", None)
        if message_button is not None:
            message_button.setEnabled(
                has_dingtalk
                and not self._push_in_progress
            )

    def _show_send_push_confirm(self):
        if self._push_in_progress:
            return
        self.dashboard.show_confirmation_menu(
            self.send_push_button,
            "\u00a0\u00a0确定推送作业（邮件）",
            self._send_push_now,
            icon="\uE73E",
        )

    def _send_push_now(self):
        recipients = [
            dict(person)
            for person in self.push_settings.get("subscribers", [])
            if person.get("enabled", True) is not False
        ]
        if not recipients or self._push_in_progress:
            self._update_send_push_button()
            return
        self._start_push_worker("email", recipients)

    def _send_dingtalk_now(self):
        recipients = [
            dict(subscriber)
            for subscriber in self.push_settings.get("dingtalk_subscribers", [])
            if subscriber.get("enabled", True) is not False
        ]
        if not recipients or self._push_in_progress:
            self._update_send_push_button()
            return
        self._start_push_worker("dingtalk", recipients)

    def _start_push_worker(self, channel, recipients, manual=False, text=None):
        settings = dict(self.push_settings)
        settings["source"] = dict(self.push_settings.get("source", {}))
        settings["subscribers"] = list(self.push_settings.get("subscribers", []))
        settings["dingtalk_subscribers"] = list(
            self.push_settings.get("dingtalk_subscribers", [])
        )
        self._push_in_progress = True
        self._update_send_push_button()
        status = (
            "正在发送邮件…" if channel == "email" else "正在发送钉钉消息…"
        )
        self.status.setText(status)

        def worker():
            try:
                if channel == "email":
                    from subscriptionService import send_push
                    result = (channel, True, send_push(
                        settings, recipients=recipients
                    ), [])
                elif manual:
                    from subscriptionService import send_dingtalk_message
                    send_dingtalk_message(recipients[0], text)
                    result = ("dingtalk_manual", True, 1, [])
                else:
                    from subscriptionService import send_dingtalk
                    outcome = send_dingtalk(settings, recipients=recipients)
                    result = (
                        channel, not outcome["errors"], outcome["sent"],
                        outcome["errors"],
                    )
            except Exception as error:
                result = (
                    "dingtalk_manual" if manual else channel,
                    False, 0, [str(error)],
                )
            self._emit_worker_signal("push_finished", result)

        threading.Thread(target=worker, daemon=True).start()

    def _show_push_result(self, result):
        channel, succeeded, count, errors = result
        self._push_in_progress = False
        self._update_send_push_button()
        if count and channel != "dingtalk_manual":
            try:
                update_stats(
                    APPLICATION_DIR,
                    push_count=1,
                    push_emails=count if channel == "email" else 0,
                    push_dingtalks=count if channel.startswith("dingtalk") else 0,
                )
            except OSError:
                pass
        if channel == "email" and succeeded:
            self.status.setText("邮件已发送至 {} 个订阅账户".format(count))
        elif channel == "dingtalk_manual" and succeeded:
            self.status.setText("钉钉消息已发送")
        elif channel == "dingtalk" and not errors:
            self.status.setText("钉钉消息已发送至 {} 个接收群组".format(count))
        elif count and errors:
            self.status.setText(
                "{} 个目标发送成功，{} 个失败：{}".format(
                    count, len(errors), "；".join(errors)
                )
            )
        else:
            self.status.setText("发送失败：{}".format("；".join(errors)))

    def _subscriber_index(self, record):
        email = record.get("email")
        return next(
            (
                index for index, person in enumerate(
                    self.push_settings.get("subscribers", [])
                )
                if person.get("email") == email
            ),
            None,
        )

    def _edit_subscriber(self, record, _index):
        index = self._subscriber_index(record)
        if index is not None:
            self._open_subscriber_editor(index)

    def _open_subscriber_editor(self, account_index=None):
        editing = account_index is not None
        original = (
            dict(self.push_settings["subscribers"][account_index])
            if editing else {}
        )
        nickname = self._configure_component(
            SettingsLineEdit(str(original.get("nickname", ""))), track=False
        )
        salutation = self._configure_component(
            SettingsComboBox(), track=False
        )
        salutation.addItems(self.SALUTATIONS)
        current_greeting = str(original.get("salutation", ""))
        if current_greeting in self.SALUTATIONS:
            preset = current_greeting
        elif current_greeting:
            preset = "自定义"
        else:
            preset = "同学"
        salutation.setCurrentText(preset)
        custom_salutation = self._configure_component(
            SettingsLineEdit(
                "" if preset != "自定义" else current_greeting
            ),
            track=False,
        )
        address = self._configure_component(
            SettingsLineEdit(str(original.get("email", ""))), track=False
        )
        custom_entry = {
            "type": "item",
            "label": "自定义称呼",
            "control": custom_salutation,
        }

        def sync_custom_row():
            row = custom_entry.get("row")
            if row is not None:
                row.setVisible(salutation.currentText() == "自定义")

        salutation.currentTextChanged.connect(sync_custom_row)

        def commit():
            name = nickname.text().strip()
            email = address.text().strip()
            greeting = (
                custom_salutation.text().strip()
                if salutation.currentText() == "自定义"
                else ("" if salutation.currentText() == "无" else salutation.currentText())
            )
            if not name or (salutation.currentText() == "自定义" and not greeting) or "@" not in email:
                self.dashboard.show_message_popup(
                    "信息不完整", "请填写昵称、称呼和有效的电子邮箱地址"
                )
                return
            for index, person in enumerate(self.push_settings.get("subscribers", [])):
                if index != account_index and person.get("email", "").casefold() == email.casefold():
                    self.dashboard.show_message_popup(
                        "账户已存在", "该电子邮箱已添加"
                    )
                    return
            person = {
                "nickname": name,
                "salutation": greeting,
                "email": email,
                "enabled": original.get("enabled", True),
            }
            subscribers = self.push_settings.setdefault("subscribers", [])
            if editing:
                subscribers[account_index] = person
            else:
                subscribers.append(person)
            if self._save_push_settings():
                self.subscriber_list.set_data(subscribers)
                self.status.setText(
                    "已{}订阅账户：{}".format("编辑" if editing else "添加", name)
                )
                self.dashboard.close_popup_page()
            elif editing:
                subscribers[account_index] = original
            else:
                subscribers.pop()

        entries = _load_dashboard_entries("popup/push/mail_subscriber.json", {
            "nickname": nickname,
            "salutation": salutation,
            "custom_entry": custom_entry,
            "address": address,
            "close_popup_page": self.dashboard.close_popup_page,
            "commit": commit,
            "accent": ACCENT,
        })
        self.dashboard.show_top_level_popup(
            "编辑收件邮箱" if editing else "添加收件邮箱",
            entries=entries,
        )
        sync_custom_row()

    def _toggle_subscriber(self, record, _index):
        index = self._subscriber_index(record)
        if index is None:
            return
        person = self.push_settings["subscribers"][index]
        previous = person.get("enabled", True)
        person["enabled"] = previous is False
        if self._save_push_settings():
            self.subscriber_list.set_data(self.push_settings["subscribers"])
        else:
            person["enabled"] = previous

    def _remove_subscriber(self, record, _index, button=None):
        index = self._subscriber_index(record)
        if index is None:
            return
        if button is None:
            button = self.subscriber_list
        self.dashboard.show_confirmation_menu(
            button,
            "\u00a0\u00a0确定移除收件邮箱",
            lambda: self._confirm_remove_subscriber(index),
            icon="\uE73E",
        )

    def _confirm_remove_subscriber(self, index):
        subscribers = self.push_settings.get("subscribers", [])
        if not 0 <= index < len(subscribers):
            return
        removed = self.push_settings["subscribers"].pop(index)
        if self._save_push_settings():
            self.subscriber_list.set_data(self.push_settings["subscribers"])
        else:
            self.push_settings["subscribers"].insert(index, removed)

    def _move_subscriber(self, index, offset):
        subscribers = self.push_settings.get("subscribers", [])
        target = index + offset
        if not (0 <= index < len(subscribers) and 0 <= target < len(subscribers)):
            return
        subscribers[index], subscribers[target] = subscribers[target], subscribers[index]
        if self._save_push_settings():
            self.subscriber_list.set_data(subscribers)
            self.subscriber_list.select(target)
        else:
            subscribers[index], subscribers[target] = subscribers[target], subscribers[index]

    def _reorder_subscriber_cards(self, _records, order):
        subscribers = self.push_settings.get("subscribers", [])
        if sorted(order) != list(range(len(subscribers))):
            return
        original = list(subscribers)
        reordered = [original[index] for index in order]
        self.push_settings["subscribers"] = reordered
        if self._save_push_settings():
            self.subscriber_list.set_data(reordered)
        else:
            self.push_settings["subscribers"] = original
            self.subscriber_list.set_data(original)

    def _dingtalk_subscriber_index(self, record):
        webhook = record.get("webhook")
        return next(
            (
                index for index, subscriber in enumerate(
                    self.push_settings.get("dingtalk_subscribers", [])
                )
                if subscriber.get("webhook") == webhook
            ),
            None,
        )

    def _build_dingtalk_subscribers(self):
        page, _ = self._new_category()
        entries = _load_dashboard_entries("push/dingtalk_subscribers.json", {
            "add_subscriber": lambda: self._open_dingtalk_editor(),
            "reorder_dingtalk_cards": self._reorder_dingtalk_cards,
            "edit_dingtalk_subscriber": self._edit_dingtalk_subscriber,
            "remove_dingtalk_subscriber": self._remove_dingtalk_subscriber,
            "toggle_label": lambda record: '启用' if record.get('enabled', True) is False else '禁用',
            "toggle_dingtalk_subscriber": self._toggle_dingtalk_subscriber,
            "move_up": lambda record, index: self._move_dingtalk_subscriber(index, -1),
            "move_down": lambda record, index: self._move_dingtalk_subscriber(index, 1),
            "subscribers": self.push_settings.get('dingtalk_subscribers', []),
        })
        self._render_schema(page, entries)
        self.dingtalk_list = self._category_components[page]["subscribers"]
        self._update_send_push_button()
        return page

    def _edit_dingtalk_subscriber(self, record, _index):
        index = self._dingtalk_subscriber_index(record)
        if index is not None:
            self._open_dingtalk_editor(index)

    def _open_dingtalk_editor(self, subscriber_index=None):
        editing = subscriber_index is not None
        original = (
            dict(self.push_settings["dingtalk_subscribers"][subscriber_index])
            if editing else {}
        )
        name = self._configure_component(
            SettingsLineEdit(str(original.get("name", ""))), track=False
        )
        webhook = self._configure_component(
            SettingsLineEdit(str(original.get("webhook", ""))), track=False
        )
        webhook.setEchoMode(QLineEdit.EchoMode.Password)
        secret = self._configure_component(
            SettingsLineEdit(str(original.get("secret", ""))), track=False
        )
        secret.setEchoMode(QLineEdit.EchoMode.Password)

        def commit():
            from subscriptionService import validate_dingtalk_subscriber
            subscriber = {
                "name": name.text().strip(),
                "webhook": webhook.text().strip(),
                "secret": secret.text().strip(),
                "enabled": original.get("enabled", True),
            }
            if not subscriber["name"]:
                self.dashboard.show_message_popup(
                    "信息不完整", "请填写接收群组名称"
                )
                return
            try:
                validate_dingtalk_subscriber(subscriber)
            except ValueError as error:
                self.dashboard.show_message_popup("Webhook 无效", str(error))
                return
            for index, existing in enumerate(
                self.push_settings.get("dingtalk_subscribers", [])
            ):
                if index == subscriber_index:
                    continue
                if existing.get("webhook", "").casefold() == subscriber["webhook"].casefold():
                    self.dashboard.show_message_popup(
                        "接收群组已存在", "该自定义机器人 Webhook 已添加"
                    )
                    return
            subscribers = self.push_settings.setdefault(
                "dingtalk_subscribers", []
            )
            if editing:
                subscribers[subscriber_index] = subscriber
            else:
                subscribers.append(subscriber)
            if self._save_push_settings():
                self.dingtalk_list.set_data(subscribers)
                self._update_send_push_button()
                self.status.setText(
                    "已{}接收群组：{}".format(
                        "编辑" if editing else "添加", subscriber["name"]
                    )
                )
                self.dashboard.close_popup_page()
            elif editing:
                subscribers[subscriber_index] = original
            else:
                subscribers.pop()

        self.dashboard.show_top_level_popup(
            "编辑接收群组" if editing else "添加接收群组",
            description="自定义机器人 Webhook 和加签密钥会加密保存在本机配置中",
            entries=_load_dashboard_entries("popup/push/dingtalk_subscriber.json", {
                "name": name,
                "webhook": webhook,
                "secret": secret,
                "close_popup_page": self.dashboard.close_popup_page,
                "commit": commit,
                "accent": ACCENT,
            }),
        )

    def _toggle_dingtalk_subscriber(self, record, _index):
        index = self._dingtalk_subscriber_index(record)
        if index is None:
            return
        subscriber = self.push_settings["dingtalk_subscribers"][index]
        previous = subscriber.get("enabled", True)
        subscriber["enabled"] = previous is False
        if self._save_push_settings():
            self.dingtalk_list.set_data(
                self.push_settings["dingtalk_subscribers"]
            )
            self._update_send_push_button()
        else:
            subscriber["enabled"] = previous

    def _remove_dingtalk_subscriber(self, record, _index, button=None):
        index = self._dingtalk_subscriber_index(record)
        if index is None:
            return
        self.dashboard.show_confirmation_menu(
            button or self.dingtalk_list,
            "\u00a0\u00a0确定移除接收群组",
            lambda: self._confirm_remove_dingtalk_subscriber(index),
            icon="\uE73E",
        )

    def _confirm_remove_dingtalk_subscriber(self, index):
        subscribers = self.push_settings.get("dingtalk_subscribers", [])
        if not 0 <= index < len(subscribers):
            return
        removed = subscribers.pop(index)
        if self._save_push_settings():
            self.dingtalk_list.set_data(subscribers)
            self._update_send_push_button()
        else:
            subscribers.insert(index, removed)

    def _move_dingtalk_subscriber(self, index, offset):
        subscribers = self.push_settings.get("dingtalk_subscribers", [])
        target = index + offset
        if not (0 <= index < len(subscribers) and 0 <= target < len(subscribers)):
            return
        subscribers[index], subscribers[target] = subscribers[target], subscribers[index]
        if self._save_push_settings():
            self.dingtalk_list.set_data(subscribers)
            self.dingtalk_list.select(target)
        else:
            subscribers[index], subscribers[target] = subscribers[target], subscribers[index]

    def _reorder_dingtalk_cards(self, _records, order):
        subscribers = self.push_settings.get("dingtalk_subscribers", [])
        if sorted(order) != list(range(len(subscribers))):
            return
        original = list(subscribers)
        reordered = [original[index] for index in order]
        self.push_settings["dingtalk_subscribers"] = reordered
        if self._save_push_settings():
            self.dingtalk_list.set_data(reordered)
        else:
            self.push_settings["dingtalk_subscribers"] = original
            self.dingtalk_list.set_data(original)

    def _show_send_dingtalk_confirm(self):
        if self._push_in_progress:
            return
        self.dashboard.show_confirmation_menu(
            self.send_dingtalk_button,
            "\u00a0\u00a0确定发送钉钉",
            self._send_dingtalk_now,
            icon="\uE73E",
        )

    def _open_dingtalk_message_popup(self):
        if self._push_in_progress:
            return
        subscriber = self.dingtalk_list.selected_data()
        if subscriber is None:
            self.dashboard.show_message_popup(
                "尚未选择接收群组", "请先选择一个接收群组"
            )
            return
        message = self._configure_component(LongTextEdit(), track=False)

        def commit():
            text = message.toPlainText().strip()
            if not text:
                self.dashboard.show_message_popup(
                    "消息为空", "请输入要发送的消息内容"
                )
                return
            self.dashboard.close_popup_page()
            self._start_push_worker(
                "dingtalk", [dict(subscriber)], manual=True, text=text
            )

        self.dashboard.show_top_level_popup(
            "发送钉钉消息",
            description="消息将以 Markdown 格式发送至所选的接收群组",
            entries=_load_dashboard_entries("popup/push/dingtalk_message.json", {
                "message": message,
                "close_popup_page": self.dashboard.close_popup_page,
                "commit": commit,
                "accent": ACCENT,
            }),
        )

    def _build_schedule(self):
        page, _ = self._new_category()
        schedule_channels = self.push_settings.get("schedule_channels", ["email"])
        values = {
            "schedule_enabled": self.push_settings.get("schedule_enabled", False),
            "schedule_email_enabled": "email" in schedule_channels,
            "schedule_dingtalk_enabled": "dingtalk" in schedule_channels,
            "schedule_notification": self.push_settings.get("schedule_notification_enabled", True),
            "schedule_time": self.push_settings.get("schedule_time", "18:00:00"),
        }
        self._render_schema(page, _load_dashboard_entries("push/schedule.json", values))
        controls = self._category_components[page]
        self.schedule_enabled = self._configure_component(controls["schedule_enabled"])
        self.schedule_email_enabled = self._configure_component(controls["schedule_email_enabled"])
        self.schedule_dingtalk_enabled = self._configure_component(controls["schedule_dingtalk_enabled"])
        self.schedule_notification = self._configure_component(controls["schedule_notification"])
        self.schedule_time = self._configure_component(controls["schedule_time"])
        self.schedule_enabled.toggled.connect(
            self._update_schedule_controls_enabled
        )
        self._update_schedule_controls_enabled()
        return page

    def _update_schedule_controls_enabled(self, _enabled=None):
        enabled = self.schedule_enabled.isChecked()
        for control in (
            self.schedule_email_enabled,
            self.schedule_dingtalk_enabled,
            self.schedule_notification,
            self.schedule_time,
        ):
            control.setEnabled(enabled)
        if not enabled:
            # 关闭总开关时同时关闭两个推送渠道，避免保留隐藏的启用状态
            for channel in (
                self.schedule_email_enabled,
                self.schedule_dingtalk_enabled,
            ):
                channel.setChecked(False)

    def _save_schedule(self):
        from subscriptionService import normalize_schedule_time
        try:
            value = self.schedule_time.text().strip()
            normalized = normalize_schedule_time(value)
            if value != normalized:
                raise ValueError("请使用 HH:MM:SS 格式（例如 18:30:00）")
            enabled = self.schedule_enabled.isChecked()
            channels = []
            if self.schedule_email_enabled.isChecked():
                channels.append("email")
            if self.schedule_dingtalk_enabled.isChecked():
                channels.append("dingtalk")
            if enabled and not channels:
                raise ValueError("启用定时推送时至少选择一个推送渠道")
            if enabled and (
                not self.push_settings.get("schedule_enabled")
                or self.push_settings.get("schedule_time") != value
                or self.push_settings.get("schedule_channels", ["email"]) != channels
            ):
                self.dashboard.show_confirmation_menu(
                    self.save_schedule_button,
                    "\u00a0\u00a0确定启用或更新定时推送",
                    lambda: self._commit_schedule(enabled, normalized, channels),
                    icon="\uE73E",
                )
                return
            self._commit_schedule(enabled, normalized, channels)
        except (OSError, ValueError, TypeError) as error:
            self.dashboard.show_message_popup("保存失败", str(error))

    def _commit_schedule(self, enabled, normalized, channels):
        old = {
            key: self.push_settings.get(key)
            for key in (
                "schedule_enabled", "schedule_time",
                "schedule_channels", "schedule_notification_enabled",
            )
        }
        self.push_settings["schedule_enabled"] = enabled
        self.push_settings["schedule_time"] = normalized
        self.push_settings["schedule_channels"] = channels
        self.push_settings["schedule_notification_enabled"] = (
            self.schedule_notification.isChecked()
        )
        if not self._save_push_settings():
            self.push_settings.update(old)
            return
        request_main_action("schedule")
        show_windows_notification("已保存定时推送配置", "保存成功")

    def _open_smtp_popup(self):
        source = self.push_settings.get("source", {})
        self._source_vars = {}
        for key in ("host", "port", "email", "username", "password"):
            field = self._configure_component(
                SettingsLineEdit(str(source.get(key, ""))), track=False
            )
            if key == "password":
                field.setEchoMode(QLineEdit.EchoMode.Password)
            self._source_vars[key] = field
        self.security = self._configure_component(SettingsComboBox(), track=False)
        self.security.addItems(("SSL", "STARTTLS", "无加密"))
        self.security.setCurrentText(str(source.get("security", "SSL")))
        self.smtp_status_label = QLabel("尚未检测")
        self.smtp_status_label.setObjectName("settingsRowDescription")
        entries = _load_dashboard_entries("popup/push/smtp.json", {
            **self._source_vars,
            "security": self.security,
            "status": self.smtp_status_label,
            "check_smtp_connection": self._check_smtp_connection,
            "save_smtp": self._save_smtp,
            "accent": ACCENT,
        })
        popup = self.dashboard.show_top_level_popup(
            "邮件发件服务",
            description="配置并检测 SMTP 发件服务",
            entries=entries,
        )
        popup.closed.connect(self._reset_smtp_popup)
        self._check_smtp_connection()

    def _reset_smtp_popup(self):
        # 浮窗关闭后控件会被销毁，清空引用避免后台检测继续写已删除控件
        self._smtp_check_generation += 1
        self._source_vars = {}
        self.security = None
        self.smtp_status_label = None

    def _read_smtp_source(self):
        source = {
            key: field.text().strip()
            for key, field in self._source_vars.items()
        }
        source["port"] = int(source["port"] or 465)
        source["security"] = self.security.currentText()
        return source

    def _save_smtp(self):
        try:
            source = self._read_smtp_source()
            previous = self.push_settings.get("source", {})
            self.push_settings["source"] = source
            if not self._save_push_settings():
                self.push_settings["source"] = previous
                return
            self._check_smtp_connection()
        except (ValueError, TypeError) as error:
            self.dashboard.show_message_popup("SMTP 配置无效", str(error))

    def _check_smtp_connection(self):
        from subscriptionService import check_smtp_connection
        if not self._source_vars or self.smtp_status_label is None:
            return
        self._smtp_check_generation += 1
        generation = self._smtp_check_generation
        try:
            source = self._read_smtp_source()
        except (ValueError, TypeError):
            source = {
                key: field.text().strip()
                for key, field in self._source_vars.items()
            }
            source["port"] = ""
            source["security"] = self.security.currentText()
        self.smtp_status_label.setText("正在检测 SMTP 连接…")
        self.smtp_status_label.setStyleSheet("color: #77747b")

        def worker():
            started = time.monotonic()
            result = check_smtp_connection(source)
            elapsed = time.monotonic() - started
            self._emit_worker_signal(
                "smtp_checked", (generation, result, elapsed)
            )

        threading.Thread(target=worker, daemon=True).start()

    def _emit_worker_signal(self, signal_name, result):
        try:
            getattr(self._push_signals, signal_name).emit(result)
        except RuntimeError:
            # The dashboard can be closed while a network operation is running.
            return

    def _show_smtp_result(self, result):
        generation, state, elapsed = result
        if generation != self._smtp_check_generation:
            return
        suffix = "（{:.1f} 秒）".format(elapsed)
        labels = {
            "connected": ("已连接到 SMTP 服务器", "#187A3D"),
            "timeout": ("连接超时", "#B3261E"),
            "offline": ("无网络连接", "#B3261E"),
            "invalid": ("请填写完整 SMTP 配置", "#B3261E"),
        }
        text, color = labels.get(state, ("无法连接到 SMTP 服务器", "#B3261E"))
        label = self.smtp_status_label
        if label is None:
            return
        try:
            label.setText(text + " " + suffix)
            label.setStyleSheet("color: {}".format(color))
        except RuntimeError:
            # 浮窗已关闭，控件已被销毁
            return

    def _build_format(self):
        page, _ = self._new_category()
        from subscriptionService import DEFAULTS
        entries = _load_dashboard_entries("push/format.json", {
            "title_template": self.push_settings.get("title_template", DEFAULTS["title_template"]),
            "body_template": self.push_settings.get("body_template", DEFAULTS["body_template"]),
            "open_push_preview": self._open_push_preview,
            "dingtalk_template": self.push_settings.get("dingtalk_template", DEFAULTS["dingtalk_template"]),
            "open_dingtalk_preview": self._open_dingtalk_preview,
            "open_custom_info_settings": self._open_custom_info_settings,
        })
        self._render_schema(page, entries)
        controls = self._category_components[page]
        self.title_template = self._configure_component(controls["title_template"])
        self.body_template = self._configure_component(controls["body_template"])
        self.dingtalk_template = self._configure_component(controls["dingtalk_template"])
        return page

    def _open_custom_info_settings(self):
        self.dashboard.open_page("settings", "custom_info")

    def _save_format(self):
        from subscriptionService import DEFAULTS
        previous = {
            key: self.push_settings.get(key, DEFAULTS[key])
            for key in (
                "title_template", "body_template", "dingtalk_template",
            )
        }
        self.push_settings.update({
            key: self._control_value(getattr(self, key)) for key in previous
        })
        if not self._save_push_settings():
            self.push_settings.update(previous)

    def _open_settings_file(self):
        from subscriptionService import load_settings, save_settings
        path = data_directory(APPLICATION_DIR) / "subscriptions.json"
        try:
            persisted_settings = load_settings()
            if not path.is_file():
                save_settings(persisted_settings)
            original_text = path.read_text(encoding="utf-8")
            original_data = json.loads(original_text)
            if not isinstance(original_data, dict):
                raise ValueError("配置文件顶层必须是 JSON 对象")
            editor = self._configure_component(
                LongTextEdit(), track=False
            )
            editor.setPlainText(original_text)

            def commit():
                try:
                    document = json.loads(editor.toPlainText())
                    if not isinstance(document, dict):
                        raise ValueError("配置文件顶层必须是 JSON 对象")
                    source = document.get("source")
                    if not isinstance(source, dict):
                        raise ValueError("source 必须是 JSON 对象")
                    if not isinstance(source.get("password", ""), str):
                        raise ValueError("SMTP 密码必须是字符串")
                    if not isinstance(document.get("subscribers", []), list):
                        raise ValueError("subscribers 必须是 JSON 数组")
                    subscribers = document.get("subscribers", [])
                    if any(not isinstance(person, dict) for person in subscribers):
                        raise ValueError("每个订阅账户必须是 JSON 对象")
                    if not isinstance(document.get("dingtalk_subscribers", []), list):
                        raise ValueError("dingtalk_subscribers 必须是 JSON 数组")
                    dingtalk_subscribers = document.get(
                        "dingtalk_subscribers", []
                    )
                    if any(
                        not isinstance(subscriber, dict)
                        for subscriber in dingtalk_subscribers
                    ):
                        raise ValueError("每个接收群组必须是 JSON 对象")
                    original_source = original_data.get("source", {})
                    original_password = (
                        original_source.get("password", "")
                        if isinstance(original_source, dict) else ""
                    )
                    password = source.get("password", "")
                    if password == original_password:
                        source["password"] = persisted_settings.get(
                            "source", {}
                        ).get("password", "")
                    elif password.startswith("dpapi:"):
                        raise ValueError(
                            "修改 SMTP 密码时请填写明文密码，"
                            "或保留原密文并在 SMTP 页面更新密码"
                        )
                    original_dingtalk = original_data.get(
                        "dingtalk_subscribers", []
                    )
                    persisted_dingtalk = persisted_settings.get(
                        "dingtalk_subscribers", []
                    )
                    for subscriber in dingtalk_subscribers:
                        if not isinstance(subscriber.get("webhook", ""), str):
                            raise ValueError("钉钉 Webhook 必须是字符串")
                        if not isinstance(subscriber.get("secret", ""), str):
                            raise ValueError("钉钉加签密钥必须是字符串")
                        original_index = next(
                            (
                                index for index, item in enumerate(original_dingtalk)
                                if isinstance(item, dict) and (
                                    item.get("webhook") == subscriber.get("webhook")
                                    or (
                                        subscriber.get("secret")
                                        and item.get("secret") == subscriber.get("secret")
                                    )
                                    or item.get("name") == subscriber.get("name")
                                )
                            ),
                            None,
                        )
                        original_subscriber = (
                            original_dingtalk[original_index]
                            if original_index is not None else {}
                        )
                        persisted_subscriber = (
                            persisted_dingtalk[original_index]
                            if original_index is not None
                            and original_index < len(persisted_dingtalk)
                            else {}
                        )
                        for key in ("webhook", "secret"):
                            value = subscriber.get(key, "")
                            if value == original_subscriber.get(key, ""):
                                subscriber[key] = persisted_subscriber.get(key, "")
                            elif value.startswith("dpapi:"):
                                raise ValueError(
                                    "修改钉钉凭据时请填写明文，"
                                    "或保留原密文并在接收群组页面更新"
                                )
                    if "schedule_channels" in document and not isinstance(
                        document["schedule_channels"], list
                    ):
                        raise ValueError("schedule_channels 必须是 JSON 数组")
                    save_settings(document)
                    self.push_settings = load_settings()
                except (OSError, TypeError, ValueError, KeyError) as error:
                    self.dashboard.show_message_popup(
                        "保存配置失败", str(error)
                    )
                    return

                self.subscriber_list.set_data(
                    self.push_settings.get("subscribers", [])
                )
                self.dingtalk_list.set_data(
                    self.push_settings.get("dingtalk_subscribers", [])
                )
                self._update_send_push_button()
                self.schedule_enabled.setChecked(
                    bool(self.push_settings.get("schedule_enabled"))
                )
                self.schedule_notification.setChecked(
                    bool(self.push_settings.get("schedule_notification_enabled", True))
                )
                self.schedule_time.setText(
                    str(self.push_settings.get("schedule_time", "18:00:00"))
                )
                schedule_channels = self.push_settings.get(
                    "schedule_channels", ["email"]
                )
                self.schedule_email_enabled.setChecked(
                    "email" in schedule_channels
                )
                self.schedule_dingtalk_enabled.setChecked(
                    "dingtalk" in schedule_channels
                )
                self._update_schedule_controls_enabled()
                if self._source_vars and self.security is not None:
                    for key, field in self._source_vars.items():
                        field.setText(
                            str(
                                self.push_settings.get("source", {}).get(key, "")
                            )
                        )
                    self.security.setCurrentText(
                        str(
                            self.push_settings.get("source", {}).get(
                                "security", "SSL"
                            )
                        )
                    )
                self.title_template.setText(
                    self.push_settings.get("title_template", "")
                )
                self.body_template.setPlainText(
                    self.push_settings.get("body_template", "")
                )
                self.dingtalk_template.setPlainText(
                    self.push_settings.get("dingtalk_template", "")
                )
                self.status.setText("推送配置文件已保存")
                self.dashboard.close_popup_page()

            entries = _load_dashboard_entries("popup/push/settings_file.json", {
                "editor": editor,
                "close_popup_page": self.dashboard.close_popup_page,
                "commit": commit,
                "accent": ACCENT,
            })
            self.dashboard.show_top_level_popup(
                "编辑订阅配置",
                description=(
                    "密码密文保持不变时会沿用当前密码；"
                    "如需更改密码，可填写明文后保存"
                ),
                entries=entries,
            )
        except (OSError, TypeError, ValueError) as error:
            self.dashboard.show_message_popup("无法查看配置文件", str(error))

    def _open_push_preview(self):
        from subscriptionService import render_push_content
        person = self.subscriber_list.selected_data()
        if person is None:
            person = next(
                (
                    item for item in self.push_settings.get("subscribers", [])
                    if item.get("enabled", True) is not False
                ),
                {"nickname": "预览", "salutation": "您好", "email": ""},
            )
        preview_person = dict(person)
        preview_person["nickname"] = "（昵称）"
        preview_person["salutation"] = "（称呼）"
        preview_settings = dict(self.push_settings)
        preview_settings["title_template"] = self.title_template.text()
        preview_settings["body_template"] = self.body_template.toPlainText()
        try:
            title, _body, html_body = render_push_content(
                preview_settings, preview_person
            )
            safe_title = html.escape(title.replace("\r", " ").replace("\n", " "))
            document = (
                "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
                "<title>{0}</title></head><body>"
                "<div style=\"font-family:Arial,'Microsoft YaHei',sans-serif;"
                "margin:0 0 1em;padding-bottom:.75em;border-bottom:1px solid #ccc\">"
                "<strong>主题：</strong>{0}</div>{1}</body></html>"
            ).format(safe_title, html_body)
            preview_file = (
                Path(tempfile.gettempdir()) / "homework-manager-push-preview.html"
            )
            preview_file.write_text(document, encoding="utf-8")
            if not webbrowser.open(preview_file.as_uri()):
                raise OSError("未能调起默认浏览器")
            self.status.setText("已在默认浏览器中打开推送预览")
        except (OSError, ValueError, TypeError, KeyError) as error:
            self.dashboard.show_message_popup("无法打开推送预览", str(error))

    def _open_dingtalk_preview(self):
        from subscriptionService import render_dingtalk_content
        preview_settings = dict(self.push_settings)
        preview_settings["dingtalk_template"] = (
            self.dingtalk_template.toPlainText()
        )
        try:
            text = render_dingtalk_content(preview_settings)
        except (OSError, ValueError, TypeError, KeyError) as error:
            self.dashboard.show_message_popup("无法生成钉钉预览", str(error))
            return
        self.dashboard.show_top_level_popup(
            "钉钉消息预览",
            description="以下为钉钉消息的 Markdown 原文",
            entries=_load_dashboard_entries("popup/push/dingtalk_preview.json", {
                "text": text or '（消息为空）',
                "close_popup_page": self.dashboard.close_popup_page,
                "accent": ACCENT,
            }),
        )

    def global_search_entries(self):
        return [
            {
                "title": title,
                "description": description,
                "glyph": glyph,
                "target": ("push", index, None),
            }
            for index, (title, description, glyph)
            in enumerate(self.PUSH_CATEGORIES)
        ]

    def apply_scale(self, scale):
        super().apply_scale(scale)
        for control in self._component_controls:
            self._configure_component(control, track=False)
        if self._push_footer_components is not None:
            for button in self._push_footer_components.buttons:
                button.apply_scale(scale)
                button.setFixedHeight(round(36 * scale))
        settings_page = getattr(self.dashboard, "_settings_page", None)
        if settings_page is not None:
            margins = settings_page.search_container.layout().contentsMargins()
            self.search_container.layout().setContentsMargins(
                margins.left(), margins.top(), margins.right(), margins.bottom()
            )
            self.apply_sidebar_width(self.dashboard._stack.width())
        self.subscriber_list.refresh()


class DashboardDataPage(DashboardSettingsPage):
    """数据页：使用统计与档案管理"""

    SIDEBAR_GROUP_LABEL = "数据"
    BACKUP_TYPES = (
        ("config", "配置"),
        ("custom", "自定义数据"),
        ("assignment", "作业"),
    )
    CATEGORY_DEFINITIONS = (
        {
            "display_name": "概览",
            "content": "使用统计",
            "glyph": "\uE9D9",
            "id": "overview",
            "builder": "_build_overview_category",
        },
        {
            "display_name": "档案",
            "content": "创建、导入、应用或删除档案",
            "glyph": "\uE777",
            "id": "backup",
            "builder": "_build_backup_category",
        },
    )

    def __init__(self, dashboard):
        self._backup_type = "config"
        self._backup_type_combo = None
        self._backup_list = None
        super().__init__(dashboard)
        self.search.setPlaceholderText("查找项目和功能")
        self.group_label.setText(self.SIDEBAR_GROUP_LABEL)
        self._settings_footer.hide()
        self._select_category(self.category_stack.currentIndex(), record=False)

    def _backup_type_label(self):
        return dict(self.BACKUP_TYPES)[self._backup_type]

    def _build_overview_category(self):
        page, _ = self._new_category()
        entries = _load_dashboard_entries("data/overview.json", {
            "stats": self._overview_stats,
        })
        return self._render_schema(page, entries)

    def _overview_stats(self):
        stats = load_stats(APPLICATION_DIR)
        return {
            "first_launch_at": stats.get("first_launch_at") or "尚未记录",
            "settings_saved_count": stats.get("settings_saved_count", 0),
            "push_count": stats.get("push_count", 0),
            "push_email_count": stats.get("push_email_count", 0),
            "push_dingtalk_count": stats.get("push_dingtalk_count", 0),
        }

    def _build_backup_category(self):
        page, _ = self._new_category()
        entries = _load_dashboard_entries("data/backup.json", {
            "backup_types": self.BACKUP_TYPES,
            "backup_type": self._backup_type,
            "create_backup": self._create_backup,
            "refresh_backups": lambda *_args: self._refresh_backups(),
            "export_backup": self._export_backup,
            "restore_backup": self._restore_backup,
            "delete_backup": self._delete_backup,
            "reset_config": self._reset_config,
        })
        self._render_schema(page, entries)
        components = self._category_components[page]
        self._backup_list = components["backups"]
        self._backup_type_combo = components["backup_type"]
        self._configure_backup_combo(self._scale)
        self._backup_type_combo.currentIndexChanged.connect(self._on_backup_type_changed)
        self._refresh_backups()
        return page

    def _export_backup(self, record, index):
        if self._backup_type != "assignment":
            export_type = "tar" if self._backup_type == "custom" else "json"
            self._export_backup_file(record, export_type)
            return
        self.dashboard.show_top_level_popup(
            "导出作业",
            entries=_load_dashboard_entries("popup/data/export.json", {
                "callback": lambda: self._export_backup_file(record, 'json'),
                "callback_2": lambda: self._export_backup_file(record, 'uaf'),
                "close_popup_page": self.dashboard.close_popup_page,
            }),
        )

    def _export_backup_file(self, record, export_type):
        source = Path(record["path"])
        suffix, file_filter = {
            "json": (".json", "JSON 文件 (*.json)"),
            "tar": (".tar", "TAR 文件 (*.tar)"),
            "uaf": (".pdf", "UAF PDF (*.pdf)"),
        }[export_type]
        stem = source.name.removesuffix(BACKUP_EXTENSIONS[self._backup_type])
        path, _ = QFileDialog.getSaveFileName(
            self.dashboard, f"导出{self._backup_type_label()}档案",
            str(source.with_name(stem + suffix)), file_filter,
        )
        if not path:
            return
        try:
            if export_type == "uaf":
                raw = _read_archive_json(source)
                backup_date = datetime.fromtimestamp(source.stat().st_mtime).date()
                export_uaf_pdf(raw, Path(path), backup_date)
            else:
                copy_archive_file(source, path)
        except (OSError, ValueError, TypeError) as error:
            self.dashboard.show_message_popup("导出失败", str(error))
            return
        if self._backup_type == "assignment":
            self.dashboard.close_popup_page()
        show_windows_notification("档案已导出", "导出完成")

    def _refresh_backups(self):
        if self._backup_list is None:
            return
        try:
            paths = list_backups(APPLICATION_DIR, self._backup_type)
        except (OSError, ValueError):
            paths = []
        self._backup_list.set_data([
            {
                "path": str(path),
                "title": backup_display_name(path),
                "subtitle": "最后修改：{}".format(backup_modified_time(path)),
            }
            for path in paths
        ])

    def _on_backup_type_changed(self, index):
        value = self._backup_type_combo.itemData(index)
        if not value:
            return
        self._backup_type = value
        self._refresh_backups()

    def _create_backup(self):
        backup_type = self._backup_type
        name_control = SettingsLineEdit()
        name_control.setObjectName("settingsControl")
        name_control.apply_scale(self._scale)
        name_control.setFixedWidth(round(260 * self._scale))
        name_control.set_border_width(name_control.BORDER_WIDTH * self._scale)

        def commit():
            try:
                backup = create_manual_backup(
                    APPLICATION_DIR, backup_type, name_control.text()
                )
            except (OSError, ValueError, tarfile.TarError) as error:
                self.dashboard.show_message_popup("创建档案失败", str(error))
                return
            self.dashboard.close_popup_page()
            self._refresh_backups()
            show_windows_notification(
                "已创建档案：{}".format(backup_display_name(backup)),
                "备份完成",
            )

        format_note = {
            "assignment": "支持作业 JSON 和 UAF PDF",
            "config": "支持原始配置 JSON",
            "custom": "支持自定义数据 TAR",
        }[backup_type]
        entries = _load_dashboard_entries("popup/data/create.json", {
            "name": name_control,
            "commit": commit,
            "accent": ACCENT,
            "import_note": format_note + "，校验通过后加入档案列表",
            "import_archive": lambda: self._import_archive(backup_type, name_control.text()),
            "close": self.dashboard.close_popup_page,
        })
        self.dashboard.show_top_level_popup(
            "创建档案 - {}".format(self._backup_type_label()), entries=entries,
        )

    def _import_archive(self, backup_type, name):
        file_filter, extensions = {
            "assignment": (
                "作业档案 (*.pdf *.json *.json.bak);;UAF PDF (*.pdf);;作业 JSON (*.json *.json.bak)",
                (".pdf", ".json", ".json.bak"),
            ),
            "config": ("配置 JSON (*.json *.json.bak)", (".json", ".json.bak")),
            "custom": ("自定义数据 TAR (*.tar)", (".tar",)),
        }[backup_type]
        path, _ = QFileDialog.getOpenFileName(
            self.dashboard, f"导入{dict(self.BACKUP_TYPES)[backup_type]}档案", "", file_filter,
        )
        if not path:
            return
        source = Path(path)
        try:
            filename = source.name.lower()
            if not filename.endswith(extensions):
                raise ValueError("此档案类别支持的扩展名为 " + "、".join(extensions))
            stem = source.name[:-len(".json.bak")] if filename.endswith(".json.bak") else source.stem
            destination = next_backup_path(
                backup_directory(APPLICATION_DIR, backup_type),
                BACKUP_EXTENSIONS[backup_type], name=name.strip() or f"导入 {stem}",
            )
            if backup_type == "assignment":
                archive = _read_uaf_archive(source) if filename.endswith(".pdf") else _read_json_archive(source)
                save_assignment_data(destination, archive)
            else:
                validate = validate_custom_archive if backup_type == "custom" else _validate_config_archive
                copy_archive_file(source, destination, validate=validate)
        except (OSError, ValueError, TypeError, RecursionError, NotImplementedError, tarfile.TarError) as error:
            self.dashboard.show_message_popup("导入档案失败", str(error))
            return
        self.dashboard.close_popup_page()
        self._refresh_backups()
        show_windows_notification(
            f"已导入档案：{backup_display_name(destination)}", "导入完成",
        )

    def _restore_backup(self, record, index):
        backup_type = self._backup_type
        message = f"确定恢复{self._backup_type_label()}档案“{record['title']}”吗？"
        if backup_type == "custom":
            message += "档案中的文件会覆盖当前同路径的自定义数据"
        else:
            message += "当前数据会先自动备份，然后被此档案覆盖"

        def confirm():
            try:
                restore_backup(
                    APPLICATION_DIR, backup_type, record["path"]
                )
            except (
                OSError, ValueError, tarfile.TarError, json.JSONDecodeError,
            ) as error:
                self.dashboard.show_message_popup("恢复失败", str(error))
                return
            self.dashboard.close_popup_page()
            self._after_restore()

        self.dashboard.show_top_level_popup(
            "恢复档案",
            entries=_load_dashboard_entries("popup/data/restore.json", {
                "message": message,
                "close_popup_page": self.dashboard.close_popup_page,
                "confirm": confirm,
                "accent": ACCENT,
            }),
        )

    def _delete_backup(self, record, index):
        def confirm():
            try:
                Path(record["path"]).unlink()
            except OSError as error:
                self.dashboard.show_message_popup("删除失败", str(error))
                return
            self.dashboard.close_popup_page()
            self._refresh_backups()

        self.dashboard.show_top_level_popup(
            "删除档案",
            entries=_load_dashboard_entries("popup/data/delete.json", {
                "text": '确定删除档案“{}”吗？此操作不可恢复'.format(record['title']),
                "close_popup_page": self.dashboard.close_popup_page,
                "confirm": confirm,
                "accent": ACCENT,
            }),
        )

    def _reset_config(self):
        def confirm():
            config = dict(DEFAULT_CONFIG)
            current = load_config(CONFIG_FILE)
            for key in ("school", "class"):
                config[key] = current.get(key, config[key])
            try:
                create_config_backup(APPLICATION_DIR)
                save_config(CONFIG_FILE, config)
                update_display_startup(
                    bool(config.get("auto_start_display", True))
                )
            except (OSError, ValueError) as error:
                self.dashboard.show_message_popup("恢复失败", str(error))
                return
            self.dashboard.close_popup_page()
            self._after_restore()
            show_windows_notification("已恢复默认配置", "恢复完成")

        self.dashboard.show_top_level_popup(
            "恢复默认配置",
            entries=_load_dashboard_entries("popup/data/reset_config.json", {
                "close_popup_page": self.dashboard.close_popup_page,
                "confirm": confirm,
                "accent": ACCENT,
            }),
        )

    def _after_restore(self):
        notify_config_saved()
        settings_page = getattr(self.dashboard, "_settings_page", None)
        if settings_page is not None:
            settings_page._config = load_config(CONFIG_FILE)
            settings_page._animation_params.clear()
            settings_page._title_theme_params.clear()
            settings_page._tray_menu_prefs = None
            settings_page._load_values()
        if self._backup_type == "config":
            config = load_config(CONFIG_FILE)
            try:
                update_display_startup(
                    bool(config.get("auto_start_display", True))
                )
            except OSError:
                pass
        elif self._backup_type == "assignment":
            data = load_assignment_data(
                data_directory(APPLICATION_DIR) / "assignment.json", CONFIG_FILE
            )
            try:
                from runtime import notify_display_assignments_updated
                notify_display_assignments_updated(data)
            except (OSError, TimeoutError, ValueError):
                pass
        self._refresh_backups()
        show_windows_notification(
            "已恢复{}档案".format(self._backup_type_label()), "恢复完成"
        )

    def _select_category(self, index, record=True):
        super()._select_category(index, record)
        if index == 1:
            self._refresh_backups()

    def _configure_backup_combo(self, scale):
        if self._backup_type_combo is None:
            return
        self._backup_type_combo.apply_scale(scale)
        self._backup_type_combo.setFixedWidth(round(260 * scale))
        self._backup_type_combo.setFixedHeight(
            max(24, self._backup_type_combo.fontMetrics().height()
                + round(12 * scale))
        )
        self._backup_type_combo.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )

    def apply_scale(self, scale):
        super().apply_scale(scale)
        self._configure_backup_combo(scale)
        if self._backup_list is not None:
            self._backup_list.refresh()


class DashboardAppSignals(QObject):
    releases_ready = Signal(object)
    releases_failed = Signal(str)


class DashboardAppPage(DashboardSettingsPage):
    """应用页：关于信息与 GitHub 版本更新检查"""

    SIDEBAR_GROUP_LABEL = "应用"
    CATEGORY_DEFINITIONS = (
        {
            "display_name": "关于",
            "content": "版本信息、许可与项目链接",
            "glyph": "\uE946",
            "id": "about",
            "builder": "_build_about_category",
        },
        {
            "display_name": "更新",
            "content": "检查正式版本和预发布版本",
            "glyph": "\uE896",
            "id": "update",
            "builder": "_build_update_category",
        },
        {
            "display_name": "组件",
            "content": "查看内置组件和管理第三方组件包",
            "glyph": "\uE74C",
            "id": "components",
            "builder": "_build_components_category",
        },
    )
    REQUEST_TIMEOUT = 15
    MAX_RELEASE_NOTES = 2000

    def __init__(self, dashboard):
        self._updating = False
        self._releases_loaded = False
        self._releases = []
        self._stable_host = None
        self._prerelease_host = None
        self._status_label = None
        super().__init__(dashboard)
        self._signals = DashboardAppSignals(self)
        self.search.setPlaceholderText("查找项目和功能")
        self.group_label.setText(self.SIDEBAR_GROUP_LABEL)
        self._settings_footer.hide()
        self.status.setText("关于与更新")
        footer, components = build_standard_dashboard_footer(self, [{
            "type": "primary",
            "id": "restart",
            "label": "重启程序",
            "menu": [{
                "label": "\u00a0\u00a0确定重启程序",
                "icon": "\uE73E",
                "callback": lambda: request_main_action("restart"),
            }],
        }])
        footer_layout = self._settings_footer.parentWidget().layout()
        footer_layout.insertWidget(footer_layout.indexOf(self._settings_footer) + 1, footer)
        self._components_footer = footer
        restart_button = components["restart"]
        self._additional_footer_buttons.append(restart_button)
        restart_button.apply_scale(self._scale)
        restart_button.setFixedHeight(round(36 * self._scale))
        footer.setVisible(self.category_stack.currentWidget() is self._components_page)
        self.cancel_button.hide()
        self.save_button.hide()
        self._signals.releases_ready.connect(self._apply_releases)
        self._signals.releases_failed.connect(self._show_release_error)
        self._select_category(self.category_stack.currentIndex(), record=False)

    def _build_components_category(self):
        page, _ = self._new_category()
        self._components_page = page
        self._refresh_components()
        return page

    def _refresh_components(self):
        self._components_list = None
        content = self._components_page.layout()
        while content.count():
            item = content.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        dashboard = self.dashboard
        builtin = dashboard._builtin_component
        packages, enabled, error = dashboard.scan_component_packages()
        def package_card(name, detail, icon="\uE74C", actions=(), data=None):
            schema = {
                "item": {"title": "name", "subtitle": "detail"},
                "icon": icon,
            }
            if actions:
                schema["expandable"] = {"actions": list(actions)}
            return {
                "type": "list", "schema": schema,
                "data": data if data is not None else [{"name": name, "detail": detail}],
            }

        entries = [
            {"type": "title", "label": "内置组件"},
            package_card(
                builtin["name"],
                f"{builtin['description']} ({APP_VERSION})",
                actions=[{
                    "label": "详细信息",
                    "callback": lambda *_args: self._show_component_details(),
                }],
            ),
            {
                "type": "title", "label": "第三方组件",
                "note": "将 ZIP 或含 manifest.json 的组件文件夹放入组件目录，启停将在重新打开仪表盘后生效",
            },
            {"type": "actions", "buttons": [
                {"label": "打开组件目录", "callback": dashboard.open_component_directory},
                {"label": "重新扫描", "callback": self._refresh_components},
            ]},
        ]
        if error:
            entries.append({"type": "text", "text": error})
        elif not packages:
            entries.append({"type": "text", "text": "未发现第三方组件包"})
        component_records = []
        for package in packages:
            actions = [
                {
                    "label": "详细信息",
                    "callback": lambda *_args, item=package: self._show_component_details(item),
                },
                {
                    "label": "删除",
                    "callback": lambda *_args, item=package: self._confirm_component_removal(item),
                },
            ]
            if package.error:
                detail = package.error.replace("<", "‹").replace(">", "›")
                entries.append(package_card(
                    package.filename, f"无法加载：{detail}", actions=actions,
                ))
                continue
            selected = package.id in enabled
            active = package.id in dashboard._active_component_ids
            status = "已启用" if active else "已停用"
            if selected != active:
                status = "重启后启用" if selected else "重启后停用"
            title = package.name
            if status != "已启用":
                title += f"（{status}）"
            description = package.description
            if package.version:
                description += f" ({package.version})"
            record = {"name": title, "detail": description, "enabled": selected}
            component_records.append(record)
            if not error:
                actions.insert(0, {
                    "label": "停用" if selected else "启用",
                    "callback": lambda current, _index, key=package.id:
                        self._toggle_component_enabled(key, current),
                })
            entries.append(package_card(
                package.name, description, package.icon or "\uE74C", actions,
                data=[record],
            ))
        build_page_content(content, entries, self)
        lists = [entry["widget"] for entry in entries if entry.get("type") == "list"]
        self._components_list = lists[-len(component_records):] if component_records else []
        self._component_records = {
            record["name"]: record for record in component_records
        }
        content.addStretch(1)
        if self.category_stack.currentWidget() is self._components_page:
            self._refresh_category_stack_height()

    def _show_component_details(self, package=None, *, replace=False):
        dashboard = self.dashboard
        close = dashboard.close_popup_page
        can_disable = False
        if package is None:
            builtin = dashboard._builtin_component
            fields = [
                ("包名", builtin["name"]),
                ("包 ID", builtin["id"]),
                ("包说明", builtin["description"]),
                ("版本", APP_VERSION),
                ("包含页面", "、".join(
                    entry.title for entry in self.dashboard._builtin_page_registrations
                )),
            ]
        elif package.error:
            fields = [("组件来源", package.filename), ("加载错误", package.error)]
        else:
            _, enabled, error = dashboard.scan_component_packages()
            active = package.id in dashboard._active_component_ids
            selected = package.id in enabled
            can_disable = selected and not error
            status = "已启用" if active else "已停用"
            if not error and active != selected:
                status = "下次启动时启用" if selected else "下次启动时停用"
            fields = [
                ("包名", package.name),
                ("包 ID", package.id),
                ("包说明", package.description),
                ("版本", package.version),
                ("作者", package.author),
                ("网站", package.website),
                ("启用状态", status),
                ("所需权限", "、".join(package.permissions) if package.permissions else "无"),
                ("组件来源", package.filename),
            ]
        def disable():
            if self._set_component_enabled(package.id, False):
                self._refresh_components()
                close()

        buttons = []
        if package is not None:
            buttons.append({"label": "停用", "callback": disable, "enabled": can_disable})
            if not package.error:
                buttons.append({
                    "label": "管理权限",
                    "callback": lambda item=package: self._show_component_permissions(item),
                })
            buttons.append({
                "label": "打开所在位置",
                "callback": lambda: dashboard.open_component_location(package),
            })
            buttons.append({
                "label": "删除",
                "callback": lambda: self._confirm_component_removal(package, from_details=True),
            })
        buttons.append({"label": "取消", "callback": close})
        entries = _load_dashboard_entries("popup/app/component_details.json", {
            "details": "\n".join(f"{label}：{value}" for label, value in fields if value),
            "buttons": buttons,
        })
        if replace:
            dashboard._popup_layer.replace_current_page("组件详细信息", entries)
        else:
            dashboard.show_top_level_popup("组件详细信息", entries=entries)

    def _set_component_enabled(self, package_id, enabled):
        try:
            self.dashboard.set_component_enabled(package_id, enabled)
        except (OSError, ValueError) as error:
            self.dashboard.show_message_popup("组件设置未保存", str(error))
            return False
        return True

    def _component_permission_entries(self, package):
        labels = {
            "open": "打开网址、文件或邮件地址",
            "process": "启动外部程序并传递参数",
            "cmd": "运行组件包内的 CMD 脚本",
            "powershell": "运行组件包内的 PowerShell 脚本",
            "worker": "启动组件进程并通过 JSON 消息交互",
        }
        entries = [{
            "type": "text",
            "text": f"{package.name}（{package.id}）声明了自己需要用到这些权限：",
        }]
        if not package.permissions:
            entries.append({"type": "text", "text": "组件未声明需要外部权限"})
            return entries
        for permission in package.permissions:
            label = labels.get(permission, permission)
            control = SettingsSwitch(label, show_state_text=False)
            control.setChecked(
                self.dashboard._component_permission_granted(package, permission)
            )
            control.toggled.connect(
                lambda checked, item=package, key=permission, widget=control:
                    self._set_component_permission(item, key, checked, widget)
            )
            entries.append({"type": "checkbox", "label": label, "control": control})
        entries.append({
            "type": "text",
            "text": (
                "此文件夹位置获授权，后续编辑内容仍保留授权"
                if package.is_directory else
                "授权记录绑定 ZIP 文件指纹，组件包更改后需要重新授权"
            ),
        })
        return entries

    def _show_component_permissions(self, package):
        dashboard = self.dashboard
        entries = self._component_permission_entries(package)
        if dashboard._popup_layer is not None and dashboard._popup_layer.isVisible():
            dashboard._popup_layer.push_page("管理权限", entries)
        else:
            dashboard.show_top_level_popup("管理权限", entries=entries)

    def _set_component_permission(self, package, permission, allowed, control):
        try:
            self.dashboard._set_component_permission(package, permission, allowed)
        except (OSError, ValueError) as error:
            control.blockSignals(True)
            control.setChecked(not allowed)
            control.blockSignals(False)
            self.dashboard.show_message_popup("组件权限未保存", str(error))
            return
        if not allowed:
            self.dashboard._component_runtime.stop_permission(package.id, permission)
        self._refresh_components()

    def _confirm_component_removal(self, package, *, from_details=False):
        def remove():
            try:
                self.dashboard.remove_component_package(
                    package.filename,
                    delete_data=delete_data_checkbox.isChecked(),
                )
            except (OSError, ValueError) as error:
                self.dashboard.show_message_popup("删除组件失败", str(error))
                self._refresh_components()
                return
            self.dashboard.close_popup_page()
            self._refresh_components()

        source_kind = "组件文件夹" if package.is_directory else "组件包"
        message = f"确定删除{source_kind}“{package.filename}”吗？此操作不可恢复"
        if package.id in self.dashboard._active_component_ids:
            message += "\n当前已加载的页面将在重启现代仪表盘后移除"
        entries = _load_dashboard_entries("popup/app/remove_component.json", {
            "message": message,
            "close": (lambda: self._show_component_details(package, replace=True))
            if from_details else self.dashboard.close_popup_page,
            "remove": remove,
            "accent": ACCENT,
        })
        delete_data_checkbox = SettingsSwitch(
            "同时删除组件数据", show_state_text=False
        )
        delete_data_checkbox.setChecked(True)
        entries.insert(1, {
            "type": "checkbox",
            "label": "同时删除组件数据",
            "control": delete_data_checkbox,
        })
        if from_details:
            self.dashboard._popup_layer.replace_current_page("删除组件", entries)
        else:
            self.dashboard.show_top_level_popup("删除组件", entries=entries)

    def _toggle_component_enabled(self, package_id, record):
        enabled = not record.get("enabled", False)
        packages, _, error = self.dashboard.scan_component_packages()
        package = next(
            (
                package for package in packages
                if package.id == package_id and not package.error
            ),
            None,
        )
        if error or package is None:
            self._refresh_components()
            message = error or "组件包已移除或无法加载，组件列表已刷新"
            self.dashboard.show_message_popup("组件列表已更新", message)
            return
        if not self._set_component_enabled(package_id, enabled):
            return
        if not enabled:
            self.dashboard._component_runtime.stop_component(package_id)
        record["enabled"] = enabled
        active = package_id in self.dashboard._active_component_ids
        status = "已启用" if active else "已停用"
        if enabled != active:
            status = "重启后启用" if enabled else "重启后停用"
        title = package.name
        if status != "已启用":
            title += f"（{status}）"
        record["name"] = title
        detail = package.description
        if package.version:
            detail += f" ({package.version})"
        record["detail"] = detail
        # Refresh this package's one-card list so both its subtitle and action label
        # are rebuilt from the updated record without rebuilding the component page.
        for widget in self._components_list:
            if record in widget._data:
                widget.refresh()
                break

    def _build_about_category(self):
        page, _ = self._new_category()
        return self._render_schema(page, _load_dashboard_entries("app/about.json", {
            "name": self.dashboard._builtin_component["name"],
            "version": f"版本 {APP_VERSION}",
            "build": f"Build {APP_BUILD}",
            "open_project": lambda: self.dashboard.open_builtin_target(PROJECT_URL),
            "show_updates": lambda: self._select_category(1),
            "open_license": lambda: self._open_license_file("LICENSE.md"),
            "open_notices": lambda: self._open_license_file("THIRD_PARTY_NOTICES.md"),
            "open_license_folder": self._open_license_folder,
        }))

    def _build_update_category(self):
        page, content = self._new_category()
        entries = _load_dashboard_entries("app/update.json", {
            "check_updates": self._check_for_updates,
            "prerelease_notice": PRERELEASE_NOTICE,
            "open_releases": lambda: self.dashboard.open_builtin_target(PROJECT_URL + "/releases"),
        })
        self._stable_host = self._new_release_host()
        self._prerelease_host = self._new_release_host()
        components = DashboardComponents()
        for entry in entries:
            build_page_content(content, [entry], self, components=components)
            if entry.get("id") == "stable":
                content.addWidget(self._stable_host)
            elif entry.get("id") == "prerelease":
                content.addWidget(self._prerelease_host)
        self._status_label = components["status_text"]
        content.addStretch(1)
        self._render_placeholder(self._stable_host, "尚未获取正式版本信息")
        self._render_placeholder(self._prerelease_host, "尚未获取预发布版本信息")
        return page

    def _new_release_host(self):
        host = QWidget()
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(max(4, round(8 * self._scale)))
        return host

    def _select_category(self, index, record=True):
        super()._select_category(index, record)
        if index == 1 and not getattr(self, "_releases_loaded", False):
            if not getattr(self, "_updating", False):
                QTimer.singleShot(0, self._check_for_updates)
        if hasattr(self, "_components_footer"):
            self._components_footer.setVisible(
                self.category_stack.currentWidget() is self._components_page
            )

    def _check_for_updates(self):
        if self._updating:
            return
        self._updating = True
        self._set_status("正在从 GitHub 检查更新…")
        threading.Thread(
            target=self._fetch_releases,
            daemon=True,
            name="dashboard-release-check",
        ).start()

    def _fetch_releases(self):
        request = urllib.request.Request(
            GITHUB_RELEASES_API_URL,
            headers={
                "User-Agent": "Homework-Manager/{}".format(APP_VERSION),
                "Accept": "application/vnd.github+json",
            },
        )
        try:
            with urllib.request.urlopen(
                request, timeout=self.REQUEST_TIMEOUT
            ) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, ValueError) as error:
            self._emit_releases(self._signals.releases_failed, str(error))
            return
        if not isinstance(payload, list):
            self._emit_releases(
                self._signals.releases_failed,
                "GitHub 返回了无法解析的版本数据",
            )
            return
        releases = [
            item for item in payload
            if isinstance(item, dict) and not item.get("draft")
        ]
        self._emit_releases(self._signals.releases_ready, releases)

    @staticmethod
    def _emit_releases(signal, value):
        """后台线程回传结果；页面已销毁时静默放弃，避免句柄失效"""
        try:
            signal.emit(value)
        except RuntimeError:
            pass

    def _apply_releases(self, releases):
        self._updating = False
        self._releases_loaded = True
        self._releases = list(releases or [])
        stable = self._latest_release(prerelease=False)
        prerelease = self._latest_release(prerelease=True)
        self._render_release(self._stable_host, stable, False)
        self._render_release(self._prerelease_host, prerelease, True)
        self._set_status("\n".join((
            "当前版本：{}".format(APP_VERSION),
            "正式版本：{}".format(self._release_state(stable)),
            "预发布版本：{}".format(self._release_state(prerelease)),
        )))
        QTimer.singleShot(0, self._refresh_category_stack_height)

    def _show_release_error(self, message):
        self._updating = False
        self._set_status("检查更新失败：{}".format(message))
        if not self._releases_loaded:
            self._render_placeholder(
                self._stable_host, "无法从 GitHub 获取版本信息"
            )
            self._render_placeholder(
                self._prerelease_host, "无法从 GitHub 获取版本信息"
            )
        QTimer.singleShot(0, self._refresh_category_stack_height)

    def _latest_release(self, prerelease):
        for release in self._releases:
            if bool(release.get("prerelease")) == prerelease:
                return release
        return None

    def _release_state(self, release):
        if not release:
            return "未找到"
        tag = str(release.get("tag_name") or release.get("name") or "未知版本")
        comparison = _compare_release_versions(tag, APP_VERSION)
        if comparison > 0:
            return "{}（有新版本可用）".format(tag)
        if comparison == 0:
            return "{}（已是最新）".format(tag)
        return "{}（当前版本更新）".format(tag)

    def _set_status(self, text):
        if self._status_label is not None:
            self._status_label.setText(str(text))

    def _clear_host(self, host):
        if host is None:
            return None
        layout = host.layout()
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        return layout

    def _render_placeholder(self, host, text):
        layout = self._clear_host(host)
        if layout is None:
            return
        label = QLabel(str(text))
        label.setObjectName("settingsRowDescription")
        label.setWordWrap(True)
        DashboardSettingsPage._align_label(label)
        layout.addWidget(label)

    def _render_release(self, host, release, prerelease):
        if host is None:
            return
        if not release:
            self._render_placeholder(
                host, "未找到{}".format("预发布版本" if prerelease else "正式版本")
            )
            return
        layout = self._clear_host(host)
        scale = self._scale
        tag = str(release.get("tag_name") or "")
        name = str(release.get("name") or "").strip() or tag or "未命名版本"

        card = QWidget()
        card.setObjectName("appReleaseCard")
        card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        card_layout = QVBoxLayout(card)
        margin = max(8, round(14 * scale))
        card_layout.setContentsMargins(margin, margin, margin, margin)
        card_layout.setSpacing(max(4, round(8 * scale)))

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(max(4, round(8 * scale)))
        title = QLabel(name)
        title.setObjectName("settingsRowLabel")
        title.setWordWrap(True)
        header.addWidget(title, 1)
        if prerelease:
            badge = QLabel("预发布")
            badge.setObjectName("appReleaseBadge")
            header.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        card_layout.addLayout(header)

        meta_parts = []
        if tag:
            meta_parts.append("版本 {}".format(tag))
        published = self._format_release_date(
            release.get("published_at") or release.get("created_at")
        )
        if published:
            meta_parts.append("{} 发布".format(published))
        meta = QLabel(" · ".join(meta_parts) if meta_parts else "版本信息未知")
        meta.setObjectName("settingsRowDescription")
        card_layout.addWidget(meta)

        body = str(release.get("body") or "").strip()
        if len(body) > self.MAX_RELEASE_NOTES:
            body = body[: self.MAX_RELEASE_NOTES].rstrip() + "…"
        notes = QLabel(body or "该版本没有提供更新说明")
        notes.setObjectName("appReleaseNotes")
        notes.setWordWrap(True)
        notes.setTextFormat(Qt.TextFormat.PlainText)
        notes.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card_layout.addWidget(notes)

        url = str(release.get("html_url") or "")
        if url:
            link = QLabel()
            link.setObjectName("settingsLink")
            link.setText(
                '<a href="{}" style="color: {}; text-decoration: underline;">'
                "在 GitHub 上查看此版本</a>".format(
                    html.escape(url, quote=True), ACCENT
                )
            )
            link.setTextFormat(Qt.TextFormat.RichText)
            link.setOpenExternalLinks(True)
            link.setTextInteractionFlags(
                Qt.TextInteractionFlag.LinksAccessibleByMouse
                | Qt.TextInteractionFlag.TextSelectableByMouse
            )
            card_layout.addWidget(link)

        card.setStyleSheet(
            f"""
            QWidget#appReleaseCard {{
                background: #f7f9fb;
                border: 1px solid #e3e6ea;
                font-family: "Segoe UI", "Microsoft YaHei UI";
                font-size: {max(9, round(13 * scale))}px;
            }}
            QLabel#appReleaseBadge {{
                color: #8a5a00;
                background: #fbf0dc;
                border: 1px solid #ecd2a4;
                padding: {max(1, round(2 * scale))}px {max(4, round(7 * scale))}px;
                font-size: {max(8, round(11 * scale))}px;
            }}
            QLabel#appReleaseNotes {{
                color: #46434a;
                background: transparent;
                font-size: {max(9, round(13 * scale))}px;
            }}
            """
        )
        layout.addWidget(card)

    @staticmethod
    def _format_release_date(value):
        if not value:
            return ""
        text = str(value).strip()
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return text[:10]
        return parsed.strftime("%Y-%m-%d")

    def _open_license_file(self, filename):
        path = LICENSE_BUNDLE_DIR / filename
        if not path.is_file():
            self.dashboard.show_message_popup(
                "无法打开", "找不到许可文件：{}".format(path)
            )
            return
        self.dashboard.open_builtin_target(path.as_uri())

    def _open_license_folder(self):
        if not LICENSE_BUNDLE_DIR.is_dir():
            self.dashboard.show_message_popup("无法打开", "找不到内嵌许可文件目录")
            return
        self.dashboard.open_builtin_target(LICENSE_BUNDLE_DIR.as_uri())

    def global_search_entries(self):
        return [
            {
                "title": category["display_name"],
                "description": category["content"],
                "glyph": category["glyph"],
                "target": ("app", index, None),
            }
            for index, category in enumerate(self.CATEGORY_DEFINITIONS)
        ]

    def apply_scale(self, scale):
        super().apply_scale(scale)
        if self._releases_loaded:
            self._render_release(
                self._stable_host, self._latest_release(prerelease=False), False
            )
            self._render_release(
                self._prerelease_host, self._latest_release(prerelease=True), True
            )
        else:
            self._render_placeholder(
                self._stable_host, "尚未获取正式版本信息"
            )
            self._render_placeholder(
                self._prerelease_host, "尚未获取预发布版本信息"
            )
        self._refresh_category_stack_height()


class CloseSnapshot(QWidget):
    SCALE_DURATION = 60
    SCALE_RATIO = 0.8
    FADE_DELAY = 30
    FADE_DURATION = 120
    PRESENT_DELAY = 16
    finished = Signal()
    presented = Signal()

    def __init__(self, pixmap, geometry):
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._pixmap = pixmap
        self._progress = 0.0
        self._opacity = 1.0
        self.setGeometry(geometry)

        self._scale = QPropertyAnimation(self, b"scaleProgress", self)
        self._scale.setDuration(self.SCALE_DURATION)
        self._scale.setStartValue(0.0)
        self._scale.setEndValue(1.0)
        self._scale.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._fade = QPropertyAnimation(self, b"fadeOpacity", self)
        self._fade.setDuration(self.FADE_DURATION)
        self._fade.setStartValue(1.0)
        self._fade.setEndValue(0.0)
        self._fade.setEasingCurve(QEasingCurve.Type.Linear)

        # 缩放一开始就播放，渐隐延后 30ms 再开始，两段动画并行重叠
        delayed_fade = QSequentialAnimationGroup(self)
        delayed_fade.addAnimation(QPauseAnimation(self.FADE_DELAY, self))
        delayed_fade.addAnimation(self._fade)

        self._animation = QParallelAnimationGroup(self)
        self._animation.addAnimation(self._scale)
        self._animation.addAnimation(delayed_fade)
        self._animation.finished.connect(self._finish)

    def _get_scale_progress(self):
        return self._progress

    def _set_scale_progress(self, value):
        self._progress = value
        self.update()

    def _get_fade_opacity(self):
        return self._opacity

    def _set_fade_opacity(self, value):
        self._opacity = value
        self.update()

    scaleProgress = Property(float, _get_scale_progress, _set_scale_progress)
    fadeOpacity = Property(float, _get_fade_opacity, _set_fade_opacity)

    def start(self):
        self.show()
        self.raise_()
        self.repaint()
        QTimer.singleShot(self.PRESENT_DELAY, self._start_animation)

    def _start_animation(self):
        if not self.isVisible():
            return
        self.presented.emit()
        self._animation.start()

    def _finish(self):
        self.hide()
        self.finished.emit()
        self.deleteLater()

    def paintEvent(self, _event):
        ratio = 1.0 - (1.0 - self.SCALE_RATIO) * self._progress
        width = self.width() * ratio
        height = self.height() * ratio
        # 以控件中心为基准居中，中心始终不动
        target = QRectF(
            (self.width() - width) / 2,
            (self.height() - height) / 2,
            width,
            height,
        )
        painter = QPainter(self)
        painter.setOpacity(self._opacity)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawPixmap(target, self._pixmap, QRectF(self._pixmap.rect()))
        painter.end()


class _WindowBorderOverlay(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        _paint_pixel_border(
            self, painter, QColor(ACCENT), 1, force_single_pixel=True
        )
        painter.end()


class _WindowShell(QWidget):
    """窗口外壳：自绘主题色描边，避免用底色填充而影响半透明侧边栏"""

    def __init__(self):
        super().__init__()
        self._border_overlay = _WindowBorderOverlay(self)

    def raise_border(self):
        self._border_overlay.setGeometry(self.rect())
        self._border_overlay.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.raise_border()


def _set_acrylic_backdrop(hwnd, enabled=True, gradient_color=0x66F8FBFD):
    class AccentPolicy(ctypes.Structure):
        _fields_ = [
            ("accent_state", ctypes.c_int),
            ("accent_flags", ctypes.c_int),
            ("gradient_color", ctypes.c_uint),
            ("animation_id", ctypes.c_int),
        ]

    class WindowCompositionAttributeData(ctypes.Structure):
        _fields_ = [
            ("attribute", ctypes.c_int),
            ("data", ctypes.POINTER(AccentPolicy)),
            ("size", ctypes.c_size_t),
        ]

    policy = AccentPolicy(4 if enabled else 0, 0, gradient_color, 0)
    data = WindowCompositionAttributeData(
        19, ctypes.pointer(policy), ctypes.sizeof(policy)
    )
    set_attribute = ctypes.WinDLL("user32").SetWindowCompositionAttribute
    set_attribute.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(WindowCompositionAttributeData),
    ]
    set_attribute.restype = ctypes.c_int
    return bool(
        set_attribute(ctypes.c_void_p(int(hwnd)), ctypes.byref(data))
    )


class DashboardPackagePage(DashboardPackagePageMixin, DashboardSettingsPage):
    pass


@dataclass(frozen=True)
class DashboardPageRegistration:
    id: str
    factory: type
    title: str
    description: str
    glyph: str
    home_order: int
    prepare: Callable | None = None
    lazy_search: tuple = ()
    legacy_attribute: str | None = None
    home_card: bool = True

    def search_entries(self):
        if self.lazy_search:
            return [{
                "title": title,
                "description": self.description,
                "glyph": self.glyph,
                "target": (self.id, category, None),
            } for title, category in self.lazy_search]
        return [{
            "title": category["display_name"],
            "description": category["content"],
            "glyph": category["glyph"],
            "target": (self.id, category["id"], None),
        } for category in self.factory.CATEGORY_DEFINITIONS]


class FluentDashboard(QMainWindow):
    def __init__(self, initial_page=None, *, page_registrations=()):
        super().__init__()
        self._page_registry = {}
        self._page_instances = {}
        self._builtin_component = _load_builtin_document("manifest.json")
        self._home_card_specs = _load_dashboard_entries("home/cards.json")
        self._register_builtin_pages()
        self._builtin_page_registrations = tuple(self._page_registry.values())
        self._component_directory = APPLICATION_DIR / "components"
        self._component_state_path = data_directory(APPLICATION_DIR) / "components_enabled.json"
        self._component_grants_path = data_directory(APPLICATION_DIR) / "component_permissions.json"
        self._component_runtime = ComponentRuntimeManager(self, self._component_directory)
        self._component_startup_error = ""
        self._active_component_ids = set()
        self._component_home_cards = []
        self._register_component_packages()
        for registration in page_registrations:
            self.register_page(registration)
        self._initial_page = initial_page if initial_page in self._page_registry else None
        QApplication.setEffectEnabled(Qt.UIEffect.UI_AnimateCombo, False)
        self.setObjectName("fluentDashboard")
        self.setWindowTitle(WINDOW_TITLE)
        self.setContentsMargins(0, 0, 0, 0)
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinMaxButtonsHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._acrylic_enabled = bool(
            load_config(CONFIG_FILE).get("dashboard_full_acrylic", True)
        )
        self._acrylic_drag_fallback = False
        self._acrylic_drag_timer = QTimer(self)
        self._acrylic_drag_timer.setSingleShot(True)
        self._acrylic_drag_timer.setInterval(1200)
        self._acrylic_drag_timer.timeout.connect(
            self._restore_acrylic_after_move
        )
        self._shutdown_event = None
        self._shutdown_bridge = ShutdownBridge(self)
        self._shutdown_bridge.requested.connect(self.close)
        self._page_event = None
        self._page_bridge = PageRequestBridge(self)
        self._page_bridge.requested.connect(
            self._open_requested_page, Qt.ConnectionType.QueuedConnection
        )
        self._closing = False
        self._close_overlay = None
        self._popup_layer = None
        self._cards = []
        self._page_history = []
        self._lazy_build_pending = False
        self._home_initialized = False
        self._active_page = None
        self._sidebar_collapsed = False
        self._sidebar_transitioning = False
        self._page_reveal_callback = None
        self._scale = compute_ui_scale(_target_screen())
        self._screen_hooked = False
        self._build_ui()
        self._input_guard = InputGuard(self)
        self._input_lock_timer = QTimer(self)
        self._input_lock_timer.setSingleShot(True)
        self._input_lock_timer.timeout.connect(self._input_guard.hide)
        self._click_debouncer = _ClickDebouncer(QApplication.instance())
        if self._initial_page is not None:
            page = self._ensure_page(self._initial_page)
            self._active_page = page
            self._shared_sidebar.category_nav_stack.setCurrentWidget(
                page.category_nav_scroll
            )
            self._shared_sidebar.group_label.setText(page.SIDEBAR_GROUP_LABEL)
            self._page_stack.setCurrentWidget(page)
            self._stack.setCurrentWidget(self._page_shell)
            self._prepare_registered_page(self._initial_page, page)
        self._apply_scale(self._scale)

    def scan_component_packages(self):
        try:
            packages = discover_components(self._component_directory)
        except OSError as error:
            return (), set(), f"无法扫描组件目录：{error}"
        try:
            enabled = read_enabled_components(self._component_state_path)
        except (OSError, ValueError) as error:
            return packages, set(), f"无法读取组件启用配置：{error}"
        return packages, enabled, ""

    def _component_package_fingerprint(self, package):
        digest = hashlib.sha256()
        package_path = self._component_directory / package.filename
        if package.is_directory:
            if package_path.is_symlink() or getattr(
                package_path, "is_junction", lambda: False
            )():
                raise ValueError("文件夹组件不能是符号链接")
            for path in package_path.rglob("*"):
                if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
                    raise ValueError("文件夹组件不能包含符号链接")
            digest.update(b"folder-component\0")
            digest.update(str(package_path.resolve()).casefold().encode("utf-8"))
        else:
            with package_path.open("rb") as source:
                for block in iter(lambda: source.read(128 * 1024), b""):
                    digest.update(block)
        return digest.hexdigest()

    def _read_component_permission_grants(self):
        try:
            raw = self._component_grants_path.read_bytes()
        except FileNotFoundError:
            return {}
        if len(raw) > 256 * 1024:
            raise ValueError("组件权限记录过大")
        value = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(value, dict):
            raise ValueError("组件权限记录无效")
        return value

    def _component_permissions_granted(self, package):
        return all(
            self._component_permission_granted(package, permission)
            for permission in package.permissions
        )

    def _component_permission_granted(self, package, permission):
        if permission not in package.permissions:
            return False
        try:
            grants = self._read_component_permission_grants()
            record = grants.get(package.id, {})
            permissions = record.get("permissions", []) if isinstance(record, dict) else []
            return (
                isinstance(record, dict)
                and record.get("sha256") == self._component_package_fingerprint(package)
                and isinstance(permissions, list)
                and permission in permissions
            )
        except (OSError, ValueError, TypeError):
            return False

    def _set_component_permission(self, package, permission, allowed):
        if permission not in package.permissions:
            raise ValueError("组件未声明此权限")
        grants = self._read_component_permission_grants()
        fingerprint = self._component_package_fingerprint(package)
        current = grants.get(package.id, {})
        if not isinstance(current, dict) or current.get("sha256") != fingerprint:
            permissions = set()
        else:
            current_permissions = current.get("permissions", [])
            permissions = (
                set(current_permissions).intersection(package.permissions)
                if isinstance(current_permissions, list)
                and all(isinstance(value, str) for value in current_permissions)
                else set()
            )
        if allowed:
            permissions.add(permission)
        else:
            permissions.discard(permission)
        if permissions:
            grants[package.id] = {
                "sha256": fingerprint,
                "permissions": sorted(permissions),
            }
        else:
            grants.pop(package.id, None)
        self._write_component_permission_grants(grants)

    def _write_component_permission_grants(self, grants):
        self._component_grants_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self._component_grants_path.parent,
                prefix=".component-permissions-", suffix=".tmp", delete=False,
            ) as stream:
                temporary = stream.name
                json.dump(grants, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self._component_grants_path)
        finally:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)

    def _forget_component_permission_grant(self, package_id):
        grants = self._read_component_permission_grants()
        if package_id not in grants:
            return
        grants.pop(package_id)
        self._write_component_permission_grants(grants)

    def open_builtin_target(self, target):
        try:
            if "open" not in self._builtin_component["permissions"]:
                raise ValueError("内置组件未声明打开权限")
            self._component_runtime.open_target(target)
        except (OSError, ValueError) as error:
            self.show_message_popup("无法打开", str(error))

    def run_component_action(self, package, action, data_store):
        required_permission = {
            "open": "open",
            "process": "process",
            "cmd": "cmd",
            "powershell": "powershell",
            "worker": "worker",
        }.get(action.get("type"))
        if (required_permission is None
                or not self._component_permission_granted(package, required_permission)):
            def argument_description(specifications):
                values = []
                for item in specifications or []:
                    if isinstance(item, dict):
                        source = item.get("data", item.get("resource", "未知来源"))
                        kind = "数据键" if "data" in item else "资源"
                        values.append(f"{kind} {source}")
                    else:
                        values.append(str(item))
                return "，参数：" + " ".join(values) if values else ""

            operation_type, operation_content = {
                "open": ("打开", action.get("target", "未知目标")),
                "process": (
                    "启动外部程序",
                    action.get("program", "未知程序")
                    + argument_description(action.get("args")),
                ),
                "cmd": (
                    "运行 CMD 脚本",
                    action.get("script", "未知脚本")
                    + argument_description(action.get("args")),
                ),
                "powershell": (
                    "运行 PowerShell 脚本",
                    action.get("script", "未知脚本")
                    + argument_description(action.get("args")),
                ),
                "worker": (
                    "调用运行时动作",
                    action.get("action", "未知动作")
                    + argument_description(action.get("args")),
                ),
            }.get(action.get("type"), ("执行组件动作", "未知操作"))
            blocked_line = (
                f"{package.name}（{package.id}）试图{operation_type}："
                f"{operation_content}，但是被拦截了。"
            )
            entries = [
                {"type": "text", "text": blocked_line},
                {"type": "text", "text": "此操作需要外部权限，请在组件详细信息的“管理权限”中授权"},
                {
                    "type": "link",
                    "label": f"转到{package.name}（{package.id}）的详细信息",
                    "mode": "goto",
                    "action": lambda: self._open_component_details_from_permission(package),
                },
                {"type": "actions", "buttons": [{
                    "label": "确定",
                    "callback": self.close_popup_page,
                    "color": ACCENT,
                }]},
            ]
            self.show_top_level_popup("组件操作未授权", entries=entries)
            return
        try:
            self._component_runtime.run_action(package, action, data_store)
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.show_message_popup("组件运行失败", str(error))

    def _open_component_details_from_permission(self, package):
        app_page = self._ensure_page("app")
        self._select_registered_category(app_page, "components")
        self.open_page("app", "components")
        app_page._show_component_details(
            package, replace=self._popup_layer is not None
        )

    def set_component_enabled(self, package_id, enabled):
        packages, selected, error = self.scan_component_packages()
        if error:
            raise ValueError(error)
        if not any(package.id == package_id and not package.error for package in packages):
            raise ValueError("组件包已移除或无法加载")
        if enabled:
            selected.add(package_id)
        else:
            selected.discard(package_id)
        self._component_state_path.parent.mkdir(parents=True, exist_ok=True)
        write_enabled_components(self._component_state_path, selected)

    def remove_component_package(self, filename, *, delete_data=False):
        packages = discover_components(self._component_directory)
        package = next(
            (package for package in packages if package.filename == filename),
            None,
        )
        if package is None:
            raise ValueError("组件包已移除或无法访问")
        enabled = (
            read_enabled_components(self._component_state_path)
            if package.id else set()
        )
        was_enabled = package.id in enabled
        if was_enabled:
            enabled.remove(package.id)
            write_enabled_components(self._component_state_path, enabled)
        runtime_manager = getattr(self, "_component_runtime", None)
        if package.id and runtime_manager is not None:
            runtime_manager.stop_component(package.id)
        component_path = self._component_directory / filename
        try:
            if package.is_directory:
                shutil.rmtree(component_path)
            else:
                component_path.unlink()
        except FileNotFoundError:
            pass
        except OSError as removal_error:
            if was_enabled:
                enabled.add(package.id)
                try:
                    write_enabled_components(self._component_state_path, enabled)
                except OSError as rollback_error:
                    raise OSError(
                        f"删除组件失败：{removal_error}；恢复启用状态失败：{rollback_error}"
                    ) from rollback_error
            raise
        if delete_data and package.id:
            component_data_directory = component_custom_directory(
                APPLICATION_DIR, package.id
            )
            if component_data_directory.exists() or component_data_directory.is_symlink():
                shutil.rmtree(component_data_directory)
        forget_grant = getattr(self, "_forget_component_permission_grant", None)
        if package.id and callable(forget_grant):
            forget_grant(package.id)

    def open_component_location(self, package):
        try:
            directory = self._component_directory
            if package is not None and not (directory / package.filename).exists():
                raise FileNotFoundError("组件文件已移除")
            directory.mkdir(parents=True, exist_ok=True)
            if package is not None:
                target = (directory / package.filename).resolve()
                if package.is_directory:
                    subprocess.Popen(["explorer.exe", str(target)])
                else:
                    subprocess.Popen(["explorer.exe", "/select,", str(target)])
                return
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory.resolve()))):
                raise OSError(f"无法打开组件目录：{directory}")
        except OSError as error:
            self.show_message_popup("无法打开所在位置", str(error))

    def open_component_directory(self):
        try:
            self._component_directory.mkdir(exist_ok=True)
            if QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._component_directory))):
                return
        except OSError as error:
            self.show_message_popup("无法打开组件目录", str(error))
            return
        self.show_message_popup("无法打开组件目录", str(self._component_directory))

    def _register_component_packages(self):
        packages, enabled, error = self.scan_component_packages()
        self._component_startup_error = error
        if error:
            return
        for package in packages:
            if package.error or package.id not in enabled:
                continue
            data_store = ComponentDataStore(
                APPLICATION_DIR, package.id, package.data_defaults
            )
            for page in package.pages:
                page_id = package.route(page["id"])
                glyph = package.icon or "\uE74C"
                factory = type("PackageDashboardPage", (DashboardPackagePage,), {
                    "SIDEBAR_GROUP_LABEL": package.name,
                    "CATEGORY_DEFINITIONS": ({
                        "id": "content",
                        "display_name": page["title"],
                        "content": page["description"],
                        "glyph": glyph,
                        "builder": "_build_package_content",
                    },),
                    "package_entries": page["entries"],
                    "COMPONENT_PACKAGE": package,
                    "package_route": staticmethod(package.route),
                    "package_data_store": data_store,
                })
                self._register_page(DashboardPageRegistration(
                    page_id, factory, page["title"], page["description"], glyph,
                    len(self._page_registry) + 1,
                    prepare=lambda page: page.refresh_component_data(),
                    home_card=False,
                ), component=True)
            self._component_home_cards.extend(
                (card["title"], card["description"], package.icon or "\uE74C",
                 f"internal_{package.route(card['page'])}")
                for card in package.home_cards
            )
            self._active_component_ids.add(package.id)

    def register_page(self, registration):
        """Register a host-provided page before the dashboard UI is built."""
        if hasattr(self, "_home_features"):
            raise RuntimeError("页面必须在构建仪表盘前注册")
        self._register_page(registration)

    def _register_page(self, registration, *, component=False):
        page_id = registration.id
        if (
            not re.fullmatch(r"[a-z][a-z0-9_]*", page_id)
            or page_id in ("home", "component")
        ):
            raise ValueError(f"无效的页面 ID: {page_id!r}")
        if page_id.startswith(COMPONENT_ROUTE_PREFIX) != component:
            raise ValueError(
                f"页面 ID 前缀 {COMPONENT_ROUTE_PREFIX!r} "
                f"{'仅供第三方组件使用' if component else '保留给第三方组件'}"
            )
        if page_id in self._page_registry:
            raise ValueError(f"重复的页面 ID: {page_id!r}")
        self._page_registry[page_id] = registration

    def show_component_startup_error(self):
        if not self._component_startup_error:
            return
        error = self._component_startup_error
        self.show_message_popup("第三方组件未能加载", error)
        self._component_startup_error = ""

    def _register_builtin_pages(self):
        cards = {
            spec["page"]: (index, spec)
            for index, spec in enumerate(self._home_card_specs)
            if "page" in spec
        }
        factories = {
            "settings": DashboardSettingsPage,
            "assignment": DashboardAssignmentPage,
            "push": DashboardPushPage,
            "data": DashboardDataPage,
            "app": DashboardAppPage,
        }
        for page_id in self._builtin_component["pages"]:
            factory = factories[page_id]
            index, card = cards[page_id]
            self.register_page(DashboardPageRegistration(
                page_id, factory, card["title"], card["description"],
                card["glyph"], index,
                prepare=self._refresh_data_page if page_id == "data" else None,
                lazy_search=(("作业编辑", "overview"),) if page_id == "assignment" else (),
                legacy_attribute=f"_{page_id}_page",
            ))

    def _build_home_features(self):
        features = []
        featured_pages = set()
        for card in self._home_card_specs:
            if ("page" in card) == ("component" in card):
                raise ValueError("首页卡片必须指定一个页面或组件目标")
            if "page" in card:
                page_id = card["page"]
                if page_id not in self._page_registry or page_id in featured_pages:
                    raise ValueError(f"无效或重复的首页页面：{page_id}")
                featured_pages.add(page_id)
                component = f"internal_{page_id}"
            else:
                component = card["component"]
                if component not in ("assignment_preview", "assignment_editor"):
                    raise ValueError(f"未知的首页组件：{component}")
            features.append((card["title"], card["description"], card["glyph"], component))
        for entry in sorted(self._page_registry.values(), key=lambda entry: entry.home_order):
            if entry.home_card and entry.id not in featured_pages:
                features.append((entry.title, entry.description, entry.glyph, f"internal_{entry.id}"))
        features.extend(self._component_home_cards)
        return features

    def _build_ui(self):
        shell = _WindowShell()
        shell.setObjectName("windowShell")
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)

        self._stack = QStackedWidget()
        self._stack.setObjectName("dashboardStack")
        shell_layout.addWidget(self._stack)

        central = QWidget()
        central.setObjectName("central")
        scroll_area = QScrollArea()
        scroll_area.setObjectName("contentScroll")
        scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        scroll_area.setWidgetResizable(True)
        enable_auto_hide_scrollbars(scroll_area)
        enable_touch_scrolling(scroll_area)
        scroll_area.setWidget(central)
        self._stack.addWidget(scroll_area)
        self._home_scroll_area = scroll_area
        self._home_central = central

        self._page_shell = QWidget()
        self._page_shell.setObjectName("dashboardPageShell")
        page_shell_layout = QHBoxLayout(self._page_shell)
        page_shell_layout.setContentsMargins(0, 0, 0, 0)
        page_shell_layout.setSpacing(0)
        self._shared_sidebar = build_shared_dashboard_sidebar(self)
        page_shell_layout.addWidget(self._shared_sidebar)
        self._page_stack = QStackedWidget()
        self._page_stack.setObjectName("dashboardContentStack")
        page_shell_layout.addWidget(self._page_stack, 1)
        self._stack.addWidget(self._page_shell)

        self._loading_page = QWidget()
        self._loading_page.setObjectName("dashboardLoadingPage")
        self._loading_page.setAttribute(
            Qt.WidgetAttribute.WA_StyledBackground, True
        )
        loading_layout = QVBoxLayout(self._loading_page)
        loading_layout.setContentsMargins(0, 0, 0, 0)
        loading_layout.setSpacing(0)
        self._loading_header = QWidget()
        self._loading_header.setObjectName("dashboardLoadingHeader")
        self._loading_header.setFixedHeight(170)
        loading_layout.addWidget(self._loading_header)
        loading_body = QWidget()
        loading_body.setObjectName("dashboardLoadingBody")
        self._loading_body_layout = QVBoxLayout(loading_body)
        self._loading_body_layout.setContentsMargins(30, 12, 30, 28)
        self._loading_body_layout.setSpacing(18)
        self._loading_rows = []
        for _ in range(3):
            row = QFrame()
            row.setObjectName("dashboardLoadingRow")
            row.setFixedHeight(74)
            self._loading_body_layout.addWidget(row)
            self._loading_rows.append(row)
        self._loading_body_layout.addStretch(1)
        loading_layout.addWidget(loading_body, 1)
        self._page_stack.addWidget(self._loading_page)
        self.setCentralWidget(shell)
        shell.raise_border()
        self._content = central

        features = self._build_home_features()
        self._home_features = features
        self._feature_search_entries = [
            {
                "title": title,
                "description": description,
                "glyph": glyph,
                "target": ("component", component),
            }
            for title, description, glyph, component in features
        ]
        self._feature_search_entries.insert(
            0,
            {
                "title": "主页",
                "description": "现代仪表盘功能入口",
                "glyph": "\uE80F",
                "target": ("home",),
            },
        )

        if self._initial_page is None:
            self._build_home_page()

        search_sources = [self._shared_sidebar.search]
        if self._home_initialized:
            search_sources.append(self.search)
        self._global_search = GlobalSearchController(self, search_sources)
        self._reveal_overlay = PageRevealOverlay(self._stack)
        self._reveal_animation = QPropertyAnimation(
            self._reveal_overlay, b"revealScale", self
        )
        self._reveal_animation.setDuration(180)
        self._reveal_animation.finished.connect(self._finish_reveal)
        self._reveal_fade = QPropertyAnimation(
            self._reveal_overlay, b"revealOpacity", self
        )
        self._reveal_fade.setDuration(50)
        self._reveal_fade.setEasingCurve(QEasingCurve.Type.OutQuad)
        self._title_bar = TitleBar(self, self._stack)
        self._position_title_bar()
        self._resize_handler = WindowResizeHandler(self, shell)
        QApplication.instance().installEventFilter(self._global_search)

    def _build_home_page(self):
        central = self._home_central
        scroll_area = self._home_scroll_area
        page = QVBoxLayout(central)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(0)
        self._page = page

        heading = QLabel(WINDOW_TITLE)
        heading.setObjectName("pageTitle")
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_font = QFont()
        title_font.setFamilies(["Segoe UI Light", "Microsoft YaHei UI Light"])
        title_font.setWeight(QFont.Weight.Light)
        heading.setFont(title_font)
        page.addWidget(heading)

        line_height = self._base_line_height()
        self._title_gap = QSpacerItem(
            0, line_height * 2, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
        )
        page.addItem(self._title_gap)

        self.search = SearchLineEdit()
        self.search.setObjectName("searchBox")
        self.search.setPlaceholderText("查找项目和功能")
        self.search.setClearButtonEnabled(True)
        self.search.configure_responsive()
        self.search.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.search.setMinimumWidth(0)
        search_container = QWidget()
        search_container.setObjectName("homeSearchContainer")
        search_row = QHBoxLayout(search_container)
        search_row.setContentsMargins(0, 0, 0, 0)
        search_row.addWidget(self.search, 0, Qt.AlignmentFlag.AlignHCenter)
        page.addWidget(search_container)

        self._search_gap = QSpacerItem(
            0, line_height * 3, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
        )
        page.addItem(self._search_gap)

        self._flow = FlowLayout()
        for title, description, glyph, component in self._home_features:
            card = FeatureCard(title, description, glyph)
            card.clicked.connect(lambda _checked=False, target=component: self._open_component(target))
            self._cards.append((card, title, description))
            self._flow.addWidget(card)

        page.addLayout(self._flow)
        page.addStretch(1)

        self.home_exit_button = DashboardColorButton(
            "", "#FFFFFF", scroll_area, customizable_color=False
        )
        self.home_exit_button.setObjectName("homeExitButton")
        self.home_exit_button.setAccessibleName("退出")
        self.home_exit_button.setToolTip("退出")
        self.home_exit_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.home_exit_button.clicked.connect(self._show_home_exit_popup)
        self.home_exit_button.raise_()
        self._home_initialized = True
        if hasattr(self, "_global_search"):
            self._global_search.register_source(self.search)

    def _ensure_home_page(self):
        if self._home_initialized:
            return
        self._build_home_page()
        self._apply_scale(self._scale)

    def _ensure_page(self, page_id):
        """首次进入时构建页面，避免拖慢窗口启动"""
        registration = self._page_registry[page_id]
        page = self._page_instances.get(page_id)
        if page is not None:
            return page
        page = registration.factory(self)
        self._page_stack.addWidget(page)
        self._page_instances[page_id] = page
        if registration.legacy_attribute is not None:
            setattr(self, registration.legacy_attribute, page)
        if abs(page._scale - self._scale) >= 0.01:
            page.apply_scale(self._scale)
        page.setGeometry(self._page_stack.rect())
        if page.layout() is not None:
            page.layout().activate()
        page.apply_sidebar_width(self._stack.width())
        page.grab()
        self._global_search.register_source(page.search)
        self._resize_search()
        return page

    def _position_title_bar(self):
        if not hasattr(self, "_title_bar") or not hasattr(self, "_stack"):
            return
        self._title_bar.setGeometry(
            0, 0, self._stack.width(), self._title_bar.height()
        )
        self._title_bar.raise_()

    def _position_home_exit(self):
        if not hasattr(self, "home_exit_button"):
            return
        parent = self.home_exit_button.parentWidget()
        self.home_exit_button.move(
            0, max(0, parent.height() - self.home_exit_button.height())
        )
        self.home_exit_button.raise_()

    def _toggle_sidebar(self):
        if self._active_page is not None:
            self._active_page._toggle_sidebar()

    def _apply_shared_sidebar_width(self):
        if self._active_page is not None:
            self._active_page.apply_sidebar_width(self._stack.width())
            return
        if self._sidebar_collapsed:
            width = max(1, round(CAPTION_BUTTON_WIDTH * self._scale))
            self._shared_sidebar.setFixedWidth(width)
            self._shared_sidebar.home_button.setFixedSize(width, width)
            self._shared_sidebar.sidebar_toggle.setFixedSize(width, width)
            return
        self._shared_sidebar.setFixedWidth(
            max(
                210,
                min(round(330 * self._scale), round(self._stack.width() * 0.36)),
            )
        )

    def _apply_shared_sidebar_scale(self, scale):
        sidebar = self._shared_sidebar
        sidebar.layout().setContentsMargins(
            0, round(10 * scale), 0, round(14 * scale)
        )
        sidebar._sidebar_top_gap.changeSize(
            0, round(24 * scale),
            QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
        )
        sidebar.search.set_border_width(sidebar.search.BORDER_WIDTH * scale)
        sidebar.search.configure_responsive(scale)
        sidebar.search_container.layout().setContentsMargins(
            round(16 * scale), round(8 * scale),
            round(14 * scale), round(8 * scale)
        )
        sidebar.group_container.layout().setContentsMargins(
            round(16 * scale), 0, round(14 * scale), 0
        )
        for button in (sidebar.home_button, sidebar.sidebar_toggle):
            button.setMinimumWidth(0)
            button.setMaximumWidth(16777215)
            button.setMinimumSize(0, round(48 * scale))
            button.setMaximumHeight(16777215)
        icon_size = max(14, round(22 * scale))
        sidebar.sidebar_toggle.setIcon(
            _font_glyph_icon("\uE700", "#25252a", icon_size)
        )
        sidebar.sidebar_toggle.setIconSize(QSize(icon_size, icon_size))
        sidebar.home_button.setIcon(
            _font_glyph_icon("\uE80F", "#25252a", icon_size)
        )
        sidebar.home_button.setIconSize(QSize(icon_size, icon_size))
        sidebar.layout().invalidate()
        sidebar.layout().activate()

    def _show_home_exit_popup(self):
        menu = self._new_action_menu()
        populate_dashboard_action_menu(menu, [
            {"label": "\u00a0\u00a0退出", "icon": "\uE7E8",
             "callback": lambda: request_main_action("exit")},
            {"label": "\u00a0\u00a0重启", "icon": "\uE777",
             "callback": lambda: request_main_action("restart")},
        ], self._scale)
        self._popup_action_menu(menu, self.home_exit_button)

    def _base_line_height(self):
        font = QFont(self.font())
        font.setPixelSize(max(8, round(14 * self._scale)))
        return QFontMetrics(font).height()

    def _apply_scale(self, scale):
        """按屏幕分辨率统一刷新字体、间距、卡片与控件尺寸"""
        scale = max(MIN_UI_SCALE, min(MAX_UI_SCALE, scale))
        self._scale = scale
        self._apply_style()
        self._title_bar.apply_scale(scale)
        self._position_title_bar()
        self._apply_shared_sidebar_scale(scale)
        for row in self._shared_sidebar._skeleton_rows:
            row.setFixedHeight(max(30, round(40 * scale)))
        self._loading_header.setFixedHeight(max(120, round(170 * scale)))
        self._loading_body_layout.setContentsMargins(
            round(30 * scale),
            round(12 * scale),
            round(30 * scale),
            round(28 * scale),
        )
        self._loading_body_layout.setSpacing(round(18 * scale))
        for row in self._loading_rows:
            row.setFixedHeight(max(48, round(74 * scale)))

        margin_x = max(12, round(36 * scale))
        margin_top = max(10, round(24 * scale)) + self._title_bar.height()
        margin_bottom = max(10, round(26 * scale))
        if self._home_initialized:
            self._page.setContentsMargins(
                margin_x, margin_top, margin_x, margin_bottom
            )

            line_height = self._base_line_height()
            self._title_gap.changeSize(
                0, line_height * 2,
                QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
            )
            self._search_gap.changeSize(
                0, line_height * 3,
                QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
            )
            self._page.invalidate()

            self._flow.setSpacing(max(4, round(14 * scale)))
            self._flow.invalidate()
            for card, _title, _description in self._cards:
                card.apply_scale(scale)

            exit_icon_size = max(16, round(18 * scale))
            exit_button_size = max(32, round(40 * scale))
            self.home_exit_button.setFixedSize(exit_button_size, exit_button_size)
            self.home_exit_button.setIcon(
                _font_glyph_icon("\uE7E8", "#25252a", exit_icon_size)
            )
            self.home_exit_button.setIconSize(QSize(exit_icon_size, exit_icon_size))
            exit_font = QFont(self.font())
            exit_font.setFamilies(["Segoe UI", "Microsoft YaHei UI"])
            exit_font.setPixelSize(max(9, round(14 * scale)))
            self.home_exit_button.setFont(exit_font)
            self._position_home_exit()

        for page in self._page_instances.values():
            page.apply_scale(scale)
        if self._active_page is None:
            self._apply_shared_sidebar_width()
        if hasattr(self, "_settings_page"):
            self._sync_settings_titlebar()
        if self._home_initialized:
            self.search.set_border_width(self.search.BORDER_WIDTH * scale)
        self._resize_search()
        self._global_search.refresh()
        self._apply_window_limits(scale)

    def _apply_style(self):
        scale = self._scale
        base_size = max(9, round(14 * scale))
        title_size = max(12, round(20 * scale))
        search_size = max(10, round(16 * scale))
        card_title_size = max(11, round(16 * scale))
        card_description_size = max(9, round(14 * scale))
        search_pad_left = max(6, round(12 * scale))
        search_pad_right = max(10, round(24 * scale))
        self.setStyleSheet(
            f"""
            QWidget#windowShell {{
                background: transparent;
            }}
            QWidget#central {{
                background: #ffffff;
                color: #242328;
                font-family: "Segoe UI", "Microsoft YaHei UI";
                font-size: {base_size}px;
            }}
            QWidget#dashboardPageShell,
            QStackedWidget#dashboardStack {{
                background: transparent;
            }}
            QWidget#dashboardLoadingPage,
            QWidget#dashboardLoadingHeader,
            QWidget#dashboardLoadingBody {{
                background: #ffffff;
            }}
            QFrame#dashboardLoadingRow {{
                background: #f0f2f4;
                border: none;
                border-radius: 0px;
            }}
            QScrollArea#contentScroll {{
                background: #ffffff;
                border: none;
            }}
            QLabel#pageTitle {{
                color: #201d24;
                font-size: {title_size}px;
            }}
            QLineEdit#searchBox, QLineEdit#settingsSearch {{
                background: #ffffff;
                border: none;
                border-radius: 0px;
                padding: 0px {search_pad_right}px 0px {search_pad_left}px;
                font-size: {search_size}px;
            }}
            QPushButton#featureCard {{
                text-align: left;
                background: #ffffff;
                border: none;
                border-radius: 0px;
            }}
            QPushButton#featureCard:hover {{
                background: #f3f6f8;
            }}
            QPushButton#featureCard:pressed {{
                background: #e5f1f7;
            }}
            QLabel#featureIcon {{
                color: {ACCENT};
                background: transparent;
            }}
            QLabel#featureTitle {{
                color: #25222a;
                font-size: {card_title_size}px;
            }}
            QLabel#featureDescription {{
                color: #716d75;
                font-size: {card_description_size}px;
            }}
            QWidget#titleBar {{
                background: transparent;
            }}
            QWidget#titleBarLeading {{
                background: transparent;
            }}
            QLabel#captionTitle {{
                color: #1c1b20;
                background: transparent;
            }}
            QPushButton#settingsBackCaption {{
                background: transparent;
                border: none;
                border-radius: 0px;
                color: #1c1b20;
            }}
            QPushButton#settingsBackCaption:hover,
            QPushButton#settingsBackCaption:pressed {{
                background: #315E7D;
                color: #ffffff;
            }}
            QPushButton#captionButton {{
                background: transparent;
                border: none;
                border-radius: 0px;
                color: #1c1b20;
            }}
            QPushButton#captionButton:hover {{
                background: #315E7D;
                color: #ffffff;
            }}
            QPushButton#captionButton:pressed {{
                background: #315E7D;
                color: #ffffff;
            }}
            QPushButton#captionClose {{
                background: transparent;
                border: none;
                border-radius: 0px;
                color: #1c1b20;
            }}
            QPushButton#captionClose:hover {{
                background: #c42b1c;
                color: #ffffff;
            }}
            QPushButton#captionClose:pressed {{
                background: #b0241a;
                color: #ffffff;
            }}
            """
        )
        self._shared_sidebar.setStyleSheet(
            standard_dashboard_page_chrome_style(
                scale, search_pad_left, search_pad_right
            )
        )

    def _resize_search(self):
        if self._home_initialized:
            self.search.ensurePolished()
            height = self.search.fontMetrics().height() + round(12 * self._scale)
            self.search.configure_responsive(self._scale)
            home_available_width = max(1, self.search.parentWidget().width())
            self.search.setFixedWidth(
                min(
                    round(SearchLineEdit.MAX_WIDTH * self._scale),
                    home_available_width,
                )
            )
        self._shared_sidebar.search.ensurePolished()
        height = (
            self._shared_sidebar.search.fontMetrics().height()
            + round(12 * self._scale)
        )
        self._shared_sidebar.search.configure_responsive(self._scale)
        if hasattr(self, "_settings_page"):
            for control in self._settings_page._controls.values():
                if isinstance(control, (SettingsComboBox, SettingsLineEdit)):
                    control.setFixedHeight(height)
                elif isinstance(control, NumberSlider):
                    control._editor.setFixedHeight(height)

    def _apply_window_limits(self, scale):
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        bounds = screen.availableGeometry()
        edge = round(24 * scale)
        minimum_width = max(1, min(round(520 * scale), bounds.width() - edge))
        minimum_height = max(1, min(round(400 * scale), bounds.height() - edge))
        self.setMinimumSize(minimum_width, minimum_height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_home_exit()
        if getattr(self, "_input_guard", None) is not None:
            self._input_guard.setGeometry(self.rect())
        if self._popup_layer is not None:
            self._popup_layer._position_contents()
        self._apply_shared_sidebar_width()
        self._resize_search()

    def moveEvent(self, event):
        super().moveEvent(event)
        if (
            self._acrylic_enabled
            and sys.platform == "win32"
            and self.isActiveWindow()
            and not self._closing
        ):
            if not self._acrylic_drag_fallback:
                self._acrylic_drag_fallback = True
                self._animate_acrylic_fallback(1.0)
            self._acrylic_drag_timer.start()

    def _restore_acrylic_after_move(self):
        if not self._acrylic_drag_fallback:
            return
        self._acrylic_drag_fallback = False
        should_enable = bool(
            self._acrylic_enabled
            and self.isActiveWindow()
            and not self.isMinimized()
            and not self._closing
        )
        self._apply_native_acrylic(should_enable)
        if should_enable:
            self._animate_acrylic_fallback(0.0)

    def _animate_acrylic_fallback(self, target):
        sidebar = self._shared_sidebar
        previous = getattr(self, "_acrylic_fallback_animation", None)
        if previous is not None:
            previous.stop()
        animation = QPropertyAnimation(
            sidebar, b"dragFallbackProgress", self
        )
        animation.setDuration(180)
        animation.setStartValue(sidebar.dragFallbackProgress)
        animation.setEndValue(float(target))
        animation.setEasingCurve(QEasingCurve.Type.InOutQuad)
        if target >= 1.0:
            animation.finished.connect(
                lambda: self._apply_native_acrylic(False)
                if self._acrylic_drag_fallback
                else None
            )
        self._acrylic_fallback_animation = animation
        animation.start()

    def changeEvent(self, event):
        super().changeEvent(event)
        if not hasattr(self, "_title_bar"):
            return
        if event.type() == QEvent.Type.WindowStateChange:
            self._title_bar.set_maximized(self.isMaximized())
        if event.type() == QEvent.Type.ActivationChange:
            if self._acrylic_drag_fallback:
                return
            if self.isActiveWindow():
                self._apply_native_acrylic(
                    self._acrylic_enabled and not self.isMinimized()
                )
                if self._acrylic_enabled:
                    self._animate_acrylic_fallback(0.0)

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_native_acrylic(
            self._acrylic_enabled
            and self.isActiveWindow()
            and not self.isMinimized()
            and not self._acrylic_drag_fallback
        )
        handle = self.windowHandle()
        if handle is not None and not self._screen_hooked:
            handle.screenChanged.connect(self._on_screen_changed)
            self._screen_hooked = True

    def _apply_native_acrylic(self, enabled):
        if not self._acrylic_enabled or sys.platform != "win32":
            return
        try:
            self._native_backdrop_enabled = _set_acrylic_backdrop(
                self.winId(), bool(enabled)
            )
        except (
            AttributeError,
            OSError,
            TypeError,
            ValueError,
            ctypes.ArgumentError,
        ):
            self._native_backdrop_enabled = False

    def _on_screen_changed(self, screen):
        if screen is None:
            return
        scale = compute_ui_scale(screen)
        if abs(scale - self._scale) < 0.01:
            return
        self._apply_scale(scale)
        self._content.updateGeometry()
        self._content.update()

    def _global_search_entries(self):
        entries = list(self._feature_search_entries)
        for registration in self._page_registry.values():
            page = self._page_instances.get(registration.id)
            if page is None:
                entries.extend(registration.search_entries())
                continue
            for entry in page.global_search_entries():
                _, index, row = entry["target"]
                category = page.CATEGORY_DEFINITIONS[index]["id"]
                entries.append({**entry, "target": (registration.id, category, row)})
        return entries

    def _activate_search_entry(self, entry):
        if self._lazy_build_pending:
            return
        kind, *target = entry["target"]
        if kind == "home":
            self._show_home()
        elif kind == "component":
            self._open_component(target[0])
        elif kind in self._page_registry:
            self.open_page(kind, *target)

    def _current_view(self):
        """返回当前视图标识，供导航历史使用"""
        widget = self._active_page
        if widget is not None:
            for registration in self._page_registry.values():
                if widget is self._page_instances.get(registration.id):
                    index = widget.category_stack.currentIndex()
                    return (registration.id, widget.CATEGORY_DEFINITIONS[index]["id"])
        return ("home",)

    def _remember_view(self):
        """在离开当前视图前记录它，避免连续相同视图入栈"""
        view = self._current_view()
        if not self._page_history or self._page_history[-1] != view:
            self._page_history.append(view)

    def _navigate_back(self):
        """返回到上一页（刚刚浏览的页面），历史为空时回到主页"""
        if self._lazy_build_pending:
            return
        current = self._current_view()
        target = None
        while self._page_history:
            candidate = self._page_history.pop()
            if candidate != current:
                target = candidate
                break
        if target is None or target[0] == "home":
            self._show_home()
            return
        page_id, category = target
        page = self._ensure_page(page_id)
        self._select_registered_category(page, category)
        if self._active_page is not page:
            self._switch_page(
                page, entering=False,
                prepare=lambda: self._prepare_registered_page(page_id, page),
            )

    def _show_home(self):
        if self._lazy_build_pending:
            return
        self._ensure_home_page()
        self._page_history.clear()
        if self._stack.currentWidget() is self._page_shell:
            self._switch_page(self._stack.widget(0), entering=False)
        else:
            self._active_page = None
            self._stack.setCurrentIndex(0)
        self._title_bar._title.setText("仪表盘")
        self._title_bar.set_settings_mode(False)

    @staticmethod
    def _select_registered_category(page, category, row=None):
        if isinstance(category, str):
            category = next((
                index for index, definition in enumerate(page.CATEGORY_DEFINITIONS)
                if definition["id"] == category
            ), None)
        if category is not None and 0 <= category < page.category_stack.count():
            page.show_search_result(category, row)

    def open_page(self, page_id, category=None, row=None):
        """Open a registered page by ID and optionally select a category."""
        if self._lazy_build_pending:
            return
        page = self._page_instances.get(page_id)
        if page is None:
            self._start_lazy_page_build(page_id, category, row)
            return
        self._select_registered_category(page, category, row)
        if self._active_page is page:
            self._sync_settings_titlebar()
            return
        self._remember_view()
        self._switch_page(
            page, entering=True, prepare=lambda: self._prepare_registered_page(page_id, page)
        )

    def _start_lazy_page_build(self, page_id, category=None, row=None):
        """先播放进入空白页的转场，动画结束后再构建目标页并从空白页渐入"""
        if self._lazy_build_pending:
            return
        self._lazy_build_pending = True
        self._remember_view()
        self._apply_shared_sidebar_width()
        page_factory = self._page_registry[page_id].factory
        self._shared_sidebar.group_label.setText(
            page_factory.SIDEBAR_GROUP_LABEL
        )
        self._title_bar._title.setText("仪表盘")
        self._title_bar.set_settings_mode(
            True, self._shared_sidebar.width()
        )

        def build():
            if self._closing or self._close_overlay is not None:
                self._lazy_build_pending = False
                return
            self._input_guard.setGeometry(self.rect())
            self._input_guard.show()
            self._input_guard.raise_()
            page = None
            try:
                page = self._ensure_page(page_id)
                self._select_registered_category(page, category, row)
            finally:
                self._input_guard.hide()
                self._lazy_build_pending = False
            if page is not None and not self._closing and self._close_overlay is None:
                self._switch_page(
                    page,
                    entering=True,
                    prepare=lambda: self._prepare_registered_page(page_id, page),
                    fade_only=True,
                )

        # 等空白页的进入动画播放完毕后再开始构建，避免构建阻塞转场
        self._page_reveal_callback = build
        self._switch_page(self._loading_page, entering=True)

    @staticmethod
    def _refresh_data_page(page):
        page.refresh_category(0)
        page._refresh_backups()

    def _prepare_registered_page(self, page_id, page):
        page.apply_sidebar_width(self._stack.width())
        prepare = self._page_registry[page_id].prepare
        if prepare is not None:
            prepare(page)
        self._title_bar._title.setText("仪表盘")
        self._sync_settings_titlebar()

    def _lock_input(self, duration=INPUT_LOCK_MS):
        """切换/呼出页面后短暂屏蔽鼠标，避免入口与页面按钮位置重叠造成误触"""
        guard = self._input_guard
        guard.setGeometry(self.rect())
        guard.show()
        guard.raise_()
        self._input_lock_timer.start(duration)

    def _switch_page(self, page, entering, prepare=None, fade_only=False):
        self._lock_input()
        outgoing = self._capture_page_transition_frame(self._stack.currentWidget())
        self._stack.layout().activate()
        if page is self._home_scroll_area:
            self._active_page = None
            self._stack.setCurrentWidget(page)
        else:
            self._stack.setCurrentWidget(self._page_shell)
            self._page_stack.setCurrentWidget(page)
            self._page_stack.layout().activate()
            page.setGeometry(self._page_stack.rect())
            page_layout = page.layout()
            if page_layout is not None:
                page_layout.activate()
            if page is self._loading_page:
                self._active_page = None
                self._apply_shared_sidebar_width()
                self._shared_sidebar.category_nav_stack.setCurrentWidget(
                    self._shared_sidebar._skeleton_nav
                )
            else:
                self._active_page = page
                self._shared_sidebar.category_nav_stack.setCurrentWidget(
                    page.category_nav_scroll
                )
                self._shared_sidebar.group_label.setText(
                    page.SIDEBAR_GROUP_LABEL
                )
                page._apply_sidebar_mode()
                page.apply_sidebar_width(self._stack.width())
        if prepare is not None:
            prepare()
        self._play_page_transition(
            self._capture_page_transition_frame(self._stack.currentWidget()),
            outgoing,
            entering,
            fade_only,
        )

    def _capture_page_transition_frame(self, widget):
        if widget is not self._page_shell:
            return widget.grab()

        # 保留侧栏的材质和控件颜色，不向快照填入窗口底色
        dpr = widget.devicePixelRatioF()
        frame = QPixmap(widget.size() * dpr)
        frame.setDevicePixelRatio(dpr)
        frame.fill(Qt.GlobalColor.transparent)
        widget.render(frame, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
        return frame

    def _play_page_transition(self, incoming, outgoing, entering, fade_only=False):
        overlay = self._reveal_overlay
        overlay.setGeometry(self._stack.rect())
        overlay.set_images(outgoing, incoming)
        overlay.revealOpacity = 0.0
        start_scale = 1.0 if fade_only else (0.9 if entering else 1.1)
        overlay.revealScale = start_scale
        overlay.show()
        overlay.raise_()
        self._title_bar.raise_()
        self._reveal_animation.stop()
        self._reveal_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._reveal_animation.setStartValue(start_scale)
        self._reveal_animation.setEndValue(1.0)
        self._reveal_animation.start()
        self._reveal_fade.stop()
        self._reveal_fade.setDuration(180 if fade_only else 50)
        self._reveal_fade.setStartValue(0.0)
        self._reveal_fade.setEndValue(1.0)
        self._reveal_fade.start()

    def _finish_reveal(self):
        self._reveal_overlay.hide()
        self._reveal_overlay.clear_images()
        callback = self._page_reveal_callback
        self._page_reveal_callback = None
        if callback is not None:
            callback()

    def _sync_settings_titlebar(self):
        pages = list(self._page_instances.values())
        current = self._active_page
        if current is not None and current in pages:
            self._title_bar.set_settings_mode(True, current.sidebar.width())

    def show_top_level_popup(
        self, title, entries=None, description="", custom_content=None
    ):
        """Build a popup from standard entries or embed a custom body widget."""
        if self._popup_layer is not None and self._popup_layer.isVisible():
            self._popup_layer.push_page(
                title, entries, description, custom_content
            )
            self._popup_layer.raise_()
            self._lock_input()
            return self._popup_layer
        popup = DashboardPopupLayer(
            self, title, entries, description, custom_content
        )
        popup.closed.connect(self._popup_closed)
        self._popup_layer = popup
        popup.start()
        self._lock_input()
        return popup

    def _new_action_menu(self):
        scale = self._scale
        menu = AnimatedActionMenu(self)
        menu.setObjectName("settingsCancelMenu")
        font = QFont(self.font())
        font.setFamilies(["Segoe UI", "Microsoft YaHei UI"])
        font.setPixelSize(max(9, round(14 * scale)))
        menu.setFont(font)
        menu.setStyleSheet(
            f"""
            QMenu#settingsCancelMenu {{
                background: #f2f2f2;
                color: #242328;
                border: 1px solid #7a7a7a;
                padding: {max(2, round(3 * scale))}px 0px;
            }}
            QMenu#settingsCancelMenu::item {{
                background: transparent;
                padding: {max(6, round(8 * scale))}px {max(18, round(24 * scale))}px {max(6, round(8 * scale))}px {max(14, round(20 * scale))}px;
            }}
            QMenu#settingsCancelMenu::icon {{
                left: {max(14, round(20 * scale))}px;
            }}
            QMenu#settingsCancelMenu::item:selected {{
                background: #d8d8d8;
                color: #242328;
            }}
            """
        )
        return menu

    def _popup_action_menu(self, menu, anchor):
        previous = getattr(self, "_action_menu", None)
        if previous is not None:
            previous.close()
        self._action_menu = menu
        menu.aboutToHide.connect(
            lambda current=menu:
            setattr(self, "_action_menu", None)
            if getattr(self, "_action_menu", None) is current else None
        )
        menu.adjustSize()
        size = menu.sizeHint()
        position = anchor.mapToGlobal(
            QPoint(anchor.width() - size.width(), -size.height() - 4)
        )
        menu.popup(position)
        return menu

    def show_confirmation_menu(self, anchor, label, on_confirm, icon=""):
        menu = self._new_action_menu()
        action = menu.addAction(label)
        if icon:
            action.setIcon(
                _font_glyph_icon(
                    icon, "#25252a", max(15, round(16 * self._scale))
                )
            )
        action.triggered.connect(
            lambda _checked=False: on_confirm()
        )
        return self._popup_action_menu(menu, anchor)

    def show_message_popup(self, title, message):
        self.show_top_level_popup(
            title,
            entries=_load_dashboard_entries("popup/message.json", {
                "text": str(message),
                "close_popup_page": self.close_popup_page,
                "accent": ACCENT,
            }),
        )

    def _popup_closed(self):
        self._popup_layer = None

    def close_popup_page(self):
        if self._popup_layer is not None:
            self._popup_layer.go_back()

    def show_color_picker(self, initial_color, on_selected):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(
            round(12 * self._scale),
            round(12 * self._scale),
            round(12 * self._scale),
            round(12 * self._scale),
        )
        dialog = QColorDialog(QColor(initial_color), page)
        dialog.setWindowTitle("选择颜色")
        dialog.setWindowFlags(Qt.WindowType.Widget)
        dialog.setFont(QFont("Microsoft YaHei UI", 10))
        dialog.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog, True)
        translations = {
            "Hue": "色调", "Saturation": "饱和度", "Value": "明度",
            "Red": "红色", "Green": "绿色", "Blue": "蓝色",
            "Alpha": "不透明度", "HTML": "颜色代码", "Pick Screen Color": "屏幕取色",
            "Basic colors": "基本颜色", "Custom colors": "自定义颜色",
            "Add to Custom Colors": "添加到自定义颜色",
            "OK": "确定", "Cancel": "取消",
        }
        for button in dialog.findChildren(QPushButton):
            label = button.text().replace("&", "").strip()
            if label in translations:
                button.setText(translations[label])
        for label in dialog.findChildren(QLabel):
            text = label.text().replace("&", "").strip()
            if text in translations:
                label.setText(translations[text])
        layout.addWidget(dialog)

        def accept_color():
            color = dialog.currentColor()
            if color.isValid():
                on_selected(color)
            self.close_popup_page()

        dialog.accepted.connect(accept_color)
        dialog.rejected.connect(self.close_popup_page)
        self.show_top_level_popup(
            "选择颜色", custom_content=page
        )

    def _open_component(self, component):
        if self._lazy_build_pending:
            return
        page_id = component.removeprefix("internal_")
        if page_id != component and page_id in self._page_registry:
            self.open_page(page_id)
            return
        try:
            names = {
                "assignment_preview": "preview.py",
                "assignment_editor": "editor.py",
            }
            if getattr(sys, "frozen", False):
                command = [sys.executable, "--component", component]
            else:
                target = Path(__file__).resolve().parent / names[component]
                pythonw = Path(sys.executable).with_name("pythonw.exe")
                executable = pythonw if pythonw.exists() else Path(sys.executable)
                command = [str(executable), str(target)]
            subprocess.Popen(
                command,
                cwd=str(Path(__file__).resolve().parent),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, KeyError) as error:
            self.show_message_popup("启动失败", str(error))

    def set_page_event(self, event):
        self._page_event = event

    def start_page_watcher(self):
        """在事件循环启动后监听来自托盘或启动参数的页面切换请求。"""
        if self._page_event is None:
            return
        threading.Thread(
            target=self._wait_for_page_request,
            daemon=True,
            name="fluent-dashboard-page",
        ).start()

    def _wait_for_page_request(self):
        while wait_for_dashboard_page(self._page_event):
            self._page_bridge.requested.emit("assignment")

    def _open_requested_page(self, page):
        if page != "assignment" or self._lazy_build_pending:
            return
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.open_page(page)

    def set_shutdown_event(self, event):
        self._shutdown_event = event

    def start_shutdown_watcher(self):
        """在事件循环启动后再监听退出事件，避免窗口在进入 exec 前被关闭"""
        if self._shutdown_event is None:
            return
        threading.Thread(
            target=self._wait_for_shutdown,
            args=(self._shutdown_event,),
            daemon=True,
            name="fluent-dashboard-shutdown",
        ).start()

    def _wait_for_shutdown(self, event):
        if wait_for_shutdown(event):
            self._shutdown_bridge.requested.emit()

    def closeEvent(self, event):
        if self._close_overlay is not None:
            # 关闭动画仍在播放，等动画结束后由回调真正关闭
            event.ignore()
            return
        if not self._closing and self.isVisible() and not self.isMinimized():
            event.ignore()
            self._start_close_animation()
            return
        self._closing = True
        self._component_runtime.shutdown()
        QApplication.instance().removeEventFilter(self._global_search)
        self._global_search.popup.hide()
        self._resize_handler._update_resize_cursor(Qt.Edges())
        QApplication.instance().removeEventFilter(self._resize_handler)
        geometry = (
            self.normalGeometry()
            if self.isMaximized() or self.isMinimized()
            else self.frameGeometry()
        )
        if geometry.isValid():
            try:
                config = load_config(CONFIG_FILE)
                config["fluent_dashboard_geometry"] = {
                    "x": geometry.x(),
                    "y": geometry.y(),
                    "width": geometry.width(),
                    "height": geometry.height(),
                }
                save_config(CONFIG_FILE, config)
            except (OSError, TypeError, ValueError) as error:
                show_windows_notification(
                    "保存窗口位置失败：{}".format(error),
                    "保存窗口位置失败",
                )
        if self._shutdown_event is not None:
            close_shutdown_event(self._shutdown_event)
            self._shutdown_event = None
        event.accept()

    def _start_close_animation(self):
        """用窗口快照播放关闭动画；主窗口快照上屏后整体透明，避免挡在快照周围"""
        self._closing = True
        overlay = CloseSnapshot(self.grab(), self.geometry())
        overlay.finished.connect(self._finish_close_animation)
        self._close_overlay = overlay
        overlay.presented.connect(lambda: self.setWindowOpacity(0.0))
        overlay.start()

    def _finish_close_animation(self):
        self._close_overlay = None
        self.close()


class StartupSplash(QWidget):
    FADE_DURATION = 150
    BACKGROUND = ACCENT
    FOREGROUND = "#ffffff"
    # 淡出并隐藏后发出，通知主窗口接管前台
    faded = Signal()

    def __init__(self, geometry, asset_dir, background=None):
        super().__init__(None)
        # SplashScreen 只是无边框弹出窗口，并非置顶窗口：主窗口 show() 激活后会
        # 压到它上面，直到淡出前重新 raise 才回去，观感就是主界面闪一下再被盖住
        # 这里显式置顶，保证接管与淡出期间启动画面始终在主窗口之上
        self.setWindowFlags(
            Qt.WindowType.SplashScreen
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._scale = geometry["scale"]
        self._dpr = geometry["dpr"]
        self.setGeometry(
            geometry["x"], geometry["y"], geometry["width"], geometry["height"]
        )
        # 托盘侧已经把启动画面画成位图时直接复用，接管过程不会出现像素差异
        self._background = background
        if background is not None and not background.isNull():
            self._icon = QPixmap()
        else:
            self._icon = self._load_icon(asset_dir)

        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setStartValue(1.0)
        self._fade.setEndValue(0.0)
        self._fade.setDuration(self.FADE_DURATION)
        self._fade.setEasingCurve(QEasingCurve.Type.Linear)
        self._fade.finished.connect(self._finish_fade)

    def _load_icon(self, asset_dir):
        size = max(32, round(72 * self._scale))
        pixel = max(1, round(size * self._dpr))
        svg_path = asset_dir / "icon.svg"
        renderer = QSvgRenderer(str(svg_path))
        if renderer.isValid():
            pixmap = QPixmap(pixel, pixel)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            renderer.render(painter, QRectF(0, 0, pixel, pixel))
            painter.end()
        else:
            icon_path = asset_dir / "icon.ico"
            if not icon_path.is_file():
                return QPixmap()
            pixmap = QIcon(str(icon_path)).pixmap(QSize(pixel, pixel))
        pixmap.setDevicePixelRatio(self._dpr)
        return pixmap

    def finish(self):
        """淡出启动画面，淡出结束后销毁自身"""
        # 主窗口显示后会盖在同尺寸的启动画面上，淡出前必须重新提到最上层，
        # 否则渐变发生在被遮挡的窗口上，观感等同于瞬间消失
        if self.isVisible():
            self.raise_()
        self._fade.start()

    def _finish_fade(self):
        self.hide()
        # 启动画面是置顶窗口，收起时系统可能把前台交给其它置顶窗口
        self.faded.emit()
        self.deleteLater()

    def paintEvent(self, _event):
        painter = QPainter(self)
        if self._background is not None and not self._background.isNull():
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            painter.drawPixmap(
                QRectF(self.rect()),
                self._background,
                QRectF(self._background.rect()),
            )
            painter.end()
            return
        painter.fillRect(self.rect(), QColor(self.BACKGROUND))
        _paint_pixel_border(
            self, painter, QColor(ACCENT), 1, force_single_pixel=True
        )
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        scale = self._scale
        icon_size = max(32, round(72 * scale))
        title_size = max(12, round(20 * scale))
        icon_gap = max(10, round(20 * scale))

        title_font = QFont()
        title_font.setFamilies(["Segoe UI Light", "Microsoft YaHei UI Light"])
        title_font.setWeight(QFont.Weight.Light)
        title_font.setPixelSize(title_size)
        title_height = QFontMetrics(title_font).height()

        total = icon_size + icon_gap + title_height
        top = max(0.0, (self.height() - total) / 2)
        center_x = self.width() / 2

        if not self._icon.isNull():
            painter.drawPixmap(
                QRectF(center_x - icon_size / 2, top, icon_size, icon_size),
                self._icon,
                QRectF(self._icon.rect()),
            )

        title_top = top + icon_size + icon_gap
        painter.setFont(title_font)
        painter.setPen(QColor(self.FOREGROUND))
        painter.drawText(
            QRectF(0, title_top, self.width(), title_height),
            Qt.AlignmentFlag.AlignCenter,
            "Homework Manager",
        )
        painter.end()


def _dashboard_geometry(screen=None):
    """计算仪表盘窗口的最终位置与尺寸，供主窗口和启动画面共用"""
    screen = _target_screen() if screen is None else screen
    if screen is None:
        return None
    bounds = screen.availableGeometry()
    scale = compute_ui_scale(screen)

    edge = round(24 * scale)
    minimum_width = max(1, min(round(520 * scale), bounds.width() - edge))
    minimum_height = max(1, min(round(400 * scale), bounds.height() - edge))
    max_width = max(minimum_width, bounds.width() - edge)
    max_height = max(minimum_height, bounds.height() - edge)
    saved_geometry = load_config(CONFIG_FILE).get("fluent_dashboard_geometry")
    if (
        isinstance(saved_geometry, dict)
        and all(
            type(saved_geometry.get(key)) is int
            for key in ("x", "y", "width", "height")
        )
    ):
        width = min(max_width, max(minimum_width, saved_geometry["width"]))
        height = min(max_height, max(minimum_height, saved_geometry["height"]))
        x, y = saved_geometry["x"], saved_geometry["y"]
    else:
        width = min(
            max_width,
            max(minimum_width, min(round(680 * scale), round(bounds.width() * 0.66))),
        )
        height = min(
            max_height,
            max(minimum_height, min(round(480 * scale), round(bounds.height() * 0.62))),
        )
        x = y = None

    if x is None:
        frame = QRect(0, 0, width, height)
        frame.moveCenter(bounds.center())
        x, y = frame.x(), frame.y()
    x = min(max(bounds.left(), x), max(bounds.left(), bounds.right() - width + 1))
    y = min(max(bounds.top(), y), max(bounds.top(), bounds.bottom() - height + 1))

    return {
        "scale": scale,
        "dpr": screen.devicePixelRatio(),
        "minimum_width": minimum_width,
        "minimum_height": minimum_height,
        "width": width,
        "height": height,
        "x": x,
        "y": y,
    }


def _size_and_center_window(window):
    geometry = _dashboard_geometry()
    if geometry is None:
        return None
    if abs(geometry["scale"] - window._scale) >= 0.01:
        window._apply_scale(geometry["scale"])

    window.setMinimumSize(geometry["minimum_width"], geometry["minimum_height"])
    window.resize(geometry["width"], geometry["height"])
    window.move(geometry["x"], geometry["y"])



def _focus_dashboard_window(window):
    """把仪表盘提到前台；启动画面收起后需要显式接管前台"""
    window.raise_()
    window.activateWindow()


def _splash_image_from_args():
    """读取托盘传入的启动画面位图，直接使用时与托盘窗口像素一致"""
    if "--splash-image" not in sys.argv:
        return None
    index = sys.argv.index("--splash-image") + 1
    if index >= len(sys.argv):
        return None
    path = Path(sys.argv[index])
    if not path.is_file():
        return None
    pixmap = QPixmap(str(path))
    return None if pixmap.isNull() else pixmap


def _open_page_from_args():
    """读取启动参数中要求直接打开的页面"""
    if "--open-page" not in sys.argv:
        return None
    index = sys.argv.index("--open-page") + 1
    return sys.argv[index] if index < len(sys.argv) else None


def main():
    enable_high_dpi()
    if not acquire_single_instance("fluent_dashboard"):
        activate_window("Homework Manager 现代仪表盘")
        return

    # 尽早创建退出与页面切换事件，避免启动过程中收到的请求被漏掉
    shutdown_event = create_shutdown_event("fluent_dashboard")
    page_event = create_dashboard_page_event("assignment")
    app = QApplication(sys.argv)
    app.setApplicationName("Homework Manager")
    app.setStyle("windowsvista")
    asset_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    icon_path = asset_dir / "icon.ico"
    splash_background = _splash_image_from_args()

    # 主窗口构建期间先显示启动画面，避免这段时间屏幕没有任何反馈
    splash = None
    geometry = _dashboard_geometry()
    if geometry is not None:
        splash = StartupSplash(geometry, asset_dir, splash_background)
        splash.show()
        app.processEvents()
        # 首帧已经上屏，托盘可以撤下自己的同像素窗口了
        set_splash_event("fluent_dashboard")

    try:
        window = FluentDashboard(initial_page=_open_page_from_args())
    except (OSError, TypeError, ValueError) as error:
        if splash is not None:
            splash.close()
        message = "加载现代仪表盘失败：{}".format(error)
        print(message, file=sys.stderr)
        show_windows_notification(message, "加载现代仪表盘失败")
        close_shutdown_event(shutdown_event)
        close_shutdown_event(page_event)
        return 1
    if icon_path.is_file():
        window.setWindowIcon(QIcon(str(icon_path)))
        app.setWindowIcon(QIcon(str(icon_path)))

    _size_and_center_window(window)
    if shutdown_requested(shutdown_event):
        # 窗口尚未进入事件循环，直接释放退出事件并结束进程
        if splash is not None:
            splash.close()
        close_shutdown_event(shutdown_event)
        close_shutdown_event(page_event)
        return 0
    window.show()
    if splash is not None:
        # 主窗口的首次布局与重绘发生在 processEvents 内，先确认启动画面仍在上层，
        # 避免重绘期间露出主界面
        splash.raise_()
        # 启动画面是置顶且不激活的窗口，淡出收起后系统会把前台交给其它窗口，
        # 因此淡出结束时要显式把仪表盘提到前台
        splash.faded.connect(lambda: _focus_dashboard_window(window))
    app.processEvents()
    if splash is not None:
        splash.finish()
    window.show_component_startup_error()
    window.set_shutdown_event(shutdown_event)
    window.set_page_event(page_event)
    QTimer.singleShot(0, window.start_shutdown_watcher)
    QTimer.singleShot(0, window.start_page_watcher)
    return app.exec()


if __name__ == "__main__":
    main()
