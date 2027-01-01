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

import ctypes
import json
import math
import sys
import threading
import time
from bisect import bisect_right
from collections import OrderedDict
from datetime import datetime

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontInfo, QFontMetricsF, QGuiApplication, QIcon, QPainter, QPen, QPixmap, QTextOption
from PySide6.QtWidgets import QApplication, QWidget

from assignment_schedule import ScheduleEvaluation, schedule_snapshot, visible_assignment_sections
from inline_markdown import formatted_text_layout
from appInfo import APP_NAME, application_dir, resource_dir


def wrapped_assignment_lines(text, font, width, right_aligned=False):
    """Lay out formatted text within the available display width."""
    metrics = QFontMetricsF(font)
    rows = []
    height = max(1, round(metrics.height()))
    for row in text.split("\n"):
        layout = formatted_text_layout(row, font)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        option.setAlignment(Qt.AlignmentFlag.AlignRight if right_aligned else Qt.AlignmentFlag.AlignLeft)
        layout.setTextOption(option)
        layout.beginLayout()
        count = 0
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(max(1.0, width))
            line.setPosition(QPointF(0, count * height))
            count += 1
        layout.endLayout()
        rows.append((layout, max(1, count)))
    return rows, height


def draw_assignment_lines(painter, x, baseline, text, font, right_aligned=False, width=None, prepared=None):
    """Draw wrapped lines at the requested baseline and alignment."""
    if width is None:
        width = max(1, painter.device().width() - 2)
    rows, height = prepared or wrapped_assignment_lines(text, font, width, right_aligned)
    left = x - width if right_aligned else x
    top = baseline - QFontMetricsF(font).ascent()
    for layout, count in rows:
        layout.draw(painter, QPointF(left, top))
        top += count * height
    return sum(count for _, count in rows) * height


def assignment_text(assignment, config, number):
    marker = assignment_marker(assignment, config, number)
    return (marker, assignment["assignment"], "") if config["assignment_marker_side"] == "left" else ("", assignment["assignment"], marker)


def marker_font(font, percent):
    result = QFont(font)
    if font.pointSizeF() > 0:
        result.setPointSizeF(max(0.1, font.pointSizeF() * percent / 100))
    else:
        result.setPixelSize(max(1, round(font.pixelSize() * percent / 100)))
    return result


def marker_widths(config, fonts, width, count):
    """Reserve shared columns even for assignments that hide a marker."""
    metrics = [QFontMetricsF(marker_font(font, config["assignment_marker_size_percent"]))
               for font in fonts]
    markers = (assignment_marker({}, config, number).replace("\n", " ")
               for number in range(1, max(1, count) + 1))
    marker_width = max(metric.horizontalAdvance(marker) for marker in markers for metric in metrics)
    limit = max(0.0, (width - 1) / 3)
    marker_width = min(limit, marker_width)
    return (marker_width, 0) if config["assignment_marker_side"] == "left" else (0, marker_width)


def draw_text_effects(painter, config, draw):
    """Paint the same shaped text behind its normal foreground."""
    def paint_ring(radius, color):
        steps = max(8, radius * 8)
        for index in range(steps):
            angle = 2 * math.pi * index / steps
            painter.save()
            painter.translate(radius * math.cos(angle), radius * math.sin(angle))
            draw(color)
            painter.restore()

    if config["display_text_shadow_enabled"]:
        radius = config["display_text_shadow_radius"]
        color = QColor(0, 0, 0, round(255 * config["display_text_shadow_strength"] / 100 / (radius * 8)))
        for distance in range(1, radius + 1):
            paint_ring(distance, color)
    if config["display_text_outline_enabled"]:
        color = QColor(config["display_text_outline_color"])
        for distance in range(1, config["display_text_outline_radius"] + 1):
            paint_ring(distance, color)
    draw(None)


def draw_assignment_item(painter, x, baseline, item, font, right_aligned, width, columns, marker_color, marker_percent, prepared=None, effect_color=None):
    left = x - width if right_aligned else x
    prefix, body, suffix = item
    left_width, right_width = columns
    body_width = max(1, width - left_width - right_width)
    mark_font = marker_font(font, marker_percent)
    painter.setFont(mark_font)
    metrics = QFontMetricsF(mark_font)
    body_metrics = QFontMetricsF(font)
    marker_baseline = baseline - body_metrics.ascent() + (body_metrics.height() - metrics.height()) / 2 + metrics.ascent()
    painter.save()
    painter.setPen(QColor(effect_color or marker_color))
    painter.setClipRect(QRectF(left, marker_baseline - metrics.ascent(), left_width, metrics.height()), Qt.ClipOperation.IntersectClip)
    painter.drawText(QPointF(left, marker_baseline), prefix.replace("\n", " "))
    painter.restore()
    painter.save()
    painter.setPen(QColor(effect_color or marker_color))
    painter.setClipRect(QRectF(left + width - right_width, marker_baseline - metrics.ascent(), right_width, metrics.height()), Qt.ClipOperation.IntersectClip)
    suffix = suffix.replace("\n", " ")
    painter.drawText(QPointF(left + width - metrics.horizontalAdvance(suffix), marker_baseline), suffix)
    painter.restore()
    painter.setFont(font)
    return draw_assignment_lines(painter, left + left_width + (body_width if right_aligned else 0),
                                 baseline, body, font, right_aligned, body_width, prepared)

from runtime import (
    close_config_reload_event,
    close_shutdown_event,
    create_config_reload_event,
    create_assignment_event,
    create_shutdown_event,
    enable_high_dpi,
    wait_for_display_event,
    wake_display_listener,
)
from config import (
    ASSIGNMENT_SUBJECT_NAMES,
    assignment_marker,
    numbered_assignments,
    DEFAULT_CONFIG,
    DISPLAY_ANIMATION_DEFAULTS,
    DISPLAY_ANIMATION_REGISTRY,
    TITLE_THEME_DEFAULTS,
    data_directory,
    load_config,
    load_assignment_data,
    subject_names,
    load_display_animation_params,
    load_title_theme_params,
)


APPLICATION_DIR = application_dir()
RESOURCE_DIR = APPLICATION_DIR
DATA_DIR = data_directory(RESOURCE_DIR)
CONFIG_FILE = DATA_DIR / "config.json"
ASSIGNMENT_FILE = DATA_DIR / "assignment.json"
SUBJECT_NAMES = dict(ASSIGNMENT_SUBJECT_NAMES)

FONT_FAMILY = "Microsoft YaHei UI"
# 该颜色仅用于计算标题描边颜色的混色基准，窗口中不绘制任何不透明底色。
OUTLINE_BASE_COLOR = "#010203"


def acquire_single_instance():
    if sys.platform != "win32":
        return True

    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.GetLastError.restype = ctypes.c_ulong
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]

    mutex = kernel32.CreateMutexW(None, False, "Local\\displaySingleInstance")
    if not mutex:
        return True
    if kernel32.GetLastError() == 183:
        kernel32.CloseHandle(mutex)
        return False

    return mutex


def format_assignment(work_list, config=None, *, now=None, include_subject_id=False, evaluation=None):
    return visible_assignment_sections(
        work_list, subject_names(config or {}, SUBJECT_NAMES),
        now=now, strict=True, include_subject_id=include_subject_id, evaluation=evaluation,
    )


def load_document(assignment_data=None, *, include_sections=True):
    config = _load_display_config()
    data = assignment_data
    if data is None:
        data = load_assignment_data(ASSIGNMENT_FILE, config=config)
    sections = format_assignment(data, config) if include_sections else None
    return config, sections, data


def apply_scroll_settings(config):
    animation_name = config.get("display_animation", DEFAULT_CONFIG["display_animation"])
    animation_defaults = DISPLAY_ANIMATION_DEFAULTS.get(
        animation_name
    ) or next(iter(DISPLAY_ANIMATION_DEFAULTS.values()))
    config.update(load_display_animation_params(APPLICATION_DIR, animation_name))
    defaults = dict(animation_defaults)
    for spec in DISPLAY_ANIMATION_REGISTRY.values():
        defaults.update(spec["defaults"])

    for key in (
        "scroll_step_interval", "scroll_step_size", "scroll_end_pause", "restart_pause",
        "fade_interval", "seamless_step_interval", "seamless_step_size",
    ):
        try:
            config[key] = max(1, int(config[key]))
        except (TypeError, ValueError, KeyError):
            config[key] = defaults[key]
    try:
        config["seamless_loop_pause"] = max(0, int(config["seamless_loop_pause"]))
    except (TypeError, ValueError, KeyError):
        config["seamless_loop_pause"] = defaults["seamless_loop_pause"]
    try:
        config["seamless_loop_gap_permill"] = min(
            1000,
            max(0, int(config["seamless_loop_gap_permill"])),
        )
    except (TypeError, ValueError, KeyError):
        config["seamless_loop_gap_permill"] = defaults["seamless_loop_gap_permill"]
    try:
        fade_step = float(config["fade_step"])
        if 0 < fade_step < 1:
            fade_step *= 100
        config["fade_step"] = min(100, max(1, int(round(fade_step))))
    except (TypeError, ValueError, KeyError):
        config["fade_step"] = defaults["fade_step"]


def _load_display_config():
    config = load_config(CONFIG_FILE)
    apply_scroll_settings(config)
    theme_name = config.get("title_theme", DEFAULT_CONFIG["title_theme"])
    theme_defaults = TITLE_THEME_DEFAULTS.get(theme_name)
    if theme_name == "none":
        theme_defaults = TITLE_THEME_DEFAULTS.get(
            DEFAULT_CONFIG["title_theme"], {}
        )
        config.update(theme_defaults)
    else:
        if theme_defaults is None:
            theme_name = DEFAULT_CONFIG["title_theme"]
            config["title_theme"] = theme_name
            theme_defaults = TITLE_THEME_DEFAULTS.get(theme_name, {})
        config.update(load_title_theme_params(APPLICATION_DIR, theme_name))
    defaults = dict(DEFAULT_CONFIG)
    defaults.update(theme_defaults)
    for key in (
        "title_font_size", "assignment_font_size", "secondary_assignment_font_size",
        "title_guide_line_width_permill",
        "display_range_left_percent", "display_range_right_percent", "display_range_top_percent",
        "display_range_bottom_percent",
        "section_spacing_permill",
    ):
        try:
            config[key] = max(1, int(config[key]))
        except (TypeError, ValueError, KeyError):
            config[key] = defaults[key]
    for key in ("display_range_left_percent", "display_range_right_percent", "display_range_top_percent", "display_range_bottom_percent"):
        config[key] = min(100, config[key])
    for key in (
        "title_guide_line_width_permill",
        "section_spacing_permill",
    ):
        try:
            config[key] = max(1, min(1000, int(config[key])))
        except (TypeError, ValueError, KeyError):
            config[key] = defaults[key]
    if config["display_range_right_percent"] <= config["display_range_left_percent"]:
        config["display_range_left_percent"] = DEFAULT_CONFIG["display_range_left_percent"]
        config["display_range_right_percent"] = DEFAULT_CONFIG["display_range_right_percent"]
    if config["display_range_bottom_percent"] <= config["display_range_top_percent"]:
        config["display_range_top_percent"] = DEFAULT_CONFIG["display_range_top_percent"]
        config["display_range_bottom_percent"] = DEFAULT_CONFIG["display_range_bottom_percent"]
    for key in ("assignment_marker",):
        if not isinstance(config.get(key), str):
            config[key] = DEFAULT_CONFIG[key]
    for key, maximum in (("display_text_shadow_radius", 8), ("display_text_shadow_strength", 100), ("display_text_outline_radius", 5)):
        try:
            config[key] = min(maximum, max(0 if key.endswith("strength") else 1, int(config[key])))
        except (TypeError, ValueError, KeyError):
            config[key] = defaults[key]
    for key in ("display_text_shadow_enabled", "display_text_outline_enabled"):
        if not isinstance(config.get(key), bool):
            config[key] = defaults[key]
    outline_color = config.get("display_text_outline_color")
    if not isinstance(outline_color, str) or not QColor(outline_color).isValid():
        config["display_text_outline_color"] = defaults["display_text_outline_color"]
    if config.get("assignment_marker_side") not in ("left", "right"):
        config["assignment_marker_side"] = DEFAULT_CONFIG["assignment_marker_side"]
    for key in ("title_font_color", "assignment_font_color", "secondary_assignment_font_color", "title_primary_color", "title_secondary_color", "assignment_marker_color"):
        if not isinstance(config.get(key), str) or not config[key].strip():
            config[key] = defaults[key]

    return config


def blend_color(color, opacity):
    """将标题颜色向透明基准色混合，得到与旧版 Tk 一致的描边颜色。"""
    if opacity <= 0:
        return None
    foreground = QColor(color)
    base = QColor(OUTLINE_BASE_COLOR)
    if not foreground.isValid():
        return None
    return QColor(
        round(base.red() + (foreground.red() - base.red()) * opacity),
        round(base.green() + (foreground.green() - base.green()) * opacity),
        round(base.blue() + (foreground.blue() - base.blue()) * opacity),
    )


class AssignmentScroll:
    def auto_scroll(self):
        self.generation += 1
        generation = self.generation
        self.alpha = self.max_alpha
        self.update()
        animation_name = self.config.get(
            "display_animation",
            DEFAULT_CONFIG["display_animation"],
        )
        if animation_name == "seamless_scroll":
            self.run_seamless_scroll(generation)
        else:
            self.run_fade_out(generation)

    def run_fade_out(self, generation):
        viewport = self.height()
        if self.block_height <= viewport:
            return
        limit = float(self.block_height - viewport)
        step = max(1, int(self.config["scroll_step_size"]))
        fade_step = self.config["fade_step"] / 100.0

        def scroll_step():
            if generation != self.generation:
                return
            if self.offset >= limit:
                if self.config.get("fast_rewind") is True:
                    self.schedule(self.config["scroll_end_pause"], rewind)
                else:
                    self.schedule(self.config["scroll_end_pause"], fade_out, self.alpha)
                return
            self.offset = min(self.offset + step, limit)
            self.update()
            self.schedule(self.config["scroll_step_interval"], scroll_step)

        def rewind(started=None):
            if generation != self.generation:
                return
            now = time.monotonic()
            if started is None:
                started = now
            progress = min(1.0, (now - started) / 0.35)
            self.offset = limit * (1.0 - progress) ** 2
            self.update()
            if progress < 1.0:
                self.schedule(16, rewind, started)
            else:
                self.schedule(self.config["restart_pause"], scroll_step)

        def fade_out(alpha):
            if generation != self.generation:
                return
            alpha -= fade_step
            if alpha <= 0:
                self.alpha = 0.0
                self.offset = 0.0
                self.update()
                self.schedule(self.config["restart_pause"], fade_in)
                return
            self.alpha = alpha
            self.update()
            self.schedule(self.config["fade_interval"], fade_out, alpha)

        def fade_in(alpha=0.0):
            if generation != self.generation:
                return
            alpha += fade_step
            if alpha >= self.max_alpha:
                self.alpha = self.max_alpha
                self.update()
                self.schedule(0, scroll_step)
                return
            self.alpha = alpha
            self.update()
            self.schedule(self.config["fade_interval"], fade_in, alpha)

        self.schedule(0, scroll_step)

    def run_seamless_scroll(self, generation):
        if self.block_height <= 0 or self.block_height <= self.height():
            return
        loop_start = float(self.loop_start)
        if loop_start <= 0:
            return
        step = max(1, int(self.config["seamless_step_size"]))
        self.offset = max(0.0, min(loop_start, self.offset))

        def scroll_step():
            if generation != self.generation:
                return
            next_position = self.offset + step
            if next_position >= loop_start:
                if self.config["seamless_loop_pause"] > 0:
                    self.schedule(self.config["seamless_loop_pause"], reset_to_start)
                else:
                    reset_to_start()
                return
            self.offset = next_position
            self.update()
            self.schedule(self.config["seamless_step_interval"], scroll_step)

        def reset_to_start():
            if generation != self.generation:
                return
            self.offset = 0.0
            self.update()
            self.schedule(self.config["seamless_step_interval"], scroll_step)

        self.schedule(0, scroll_step)


class AssignmentDisplay(QWidget, AssignmentScroll):
    LAYOUT_CACHE_LIMIT = 128
    reload_requested = Signal()
    assignment_snapshot_requested = Signal(object)
    shutdown_requested = Signal()

    def __init__(self, config, sections, assignment_data):
        super().__init__()
        self.config = config
        self.sections = sections
        self.assignment_data = assignment_data
        self.generation = 0
        self.offset = 0.0
        self.max_alpha = config["window_alpha"] * 0.01
        self.alpha = self.max_alpha
        self.block_height = 0
        self.loop_start = 0
        self._tiles = OrderedDict()
        self._layout_width = None
        self.assignment_positions = {}
        self._transition_suppressed = set()
        self._transition_items = []
        self._transition_leaving_items = []
        self._transition_entering_items = []
        self._transition_phase = None
        self._transition_started = 0.0
        self._pending_assignment_snapshot = None
        self._pending = None
        self._drag_origin_y = None
        self._drag_last_y = None
        self._dragging = False

        self.setWindowTitle("今日作业")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._run_pending)
        self._visibility_timer = QTimer(self)
        self._visibility_timer.setSingleShot(True)
        self._visibility_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._visibility_timer.timeout.connect(self._check_visibility)
        now = datetime.now()
        evaluation = ScheduleEvaluation(now)
        self._track_visibility(assignment_data, now, evaluation)
        if sections is None or self._schedule_states:
            self.sections = format_assignment(assignment_data, config, now=now, evaluation=evaluation)
        self._transition_timer = QTimer(self)
        self._transition_timer.setInterval(16)
        self._transition_timer.timeout.connect(self._advance_assignment_transition)

        self.reload_requested.connect(self.reload)
        self.assignment_snapshot_requested.connect(self.apply_assignment_snapshot)
        self.shutdown_requested.connect(self.close)

        self.apply_geometry()
        self.build_content()
        self.schedule(100, self.auto_scroll)

    # --- 窗口与排版 ---------------------------------------------------
    def screen_size(self):
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return QSize(1920, 1080)
        return screen.size()

    def permill_x(self, value):
        return max(1, round(self.screen_size().width() * value / 1000))

    def permill_y(self, value):
        return max(1, round(self.screen_size().height() * value / 1000))

    def apply_geometry(self):
        config = self.config
        size = self.screen_size()
        screen_width = size.width()
        screen_height = size.height()
        left = int(screen_width * config["display_range_left_percent"] / 100)
        right = int(screen_width * config["display_range_right_percent"] / 100)
        top = int(screen_height * config["display_range_top_percent"] / 100)
        bottom = int(screen_height * config["display_range_bottom_percent"] / 100)
        self.setGeometry(
            left,
            top,
            max(1, right - left),
            max(1, bottom - top),
        )

    def make_font(self, size, bold=False):
        font = QFont(FONT_FAMILY)
        font.setPointSize(max(1, int(size)))
        font.setBold(bold)
        return font

    def build_content(self, *, reuse_layout=False):
        config = self.config
        width = max(1, self.width())
        header_font = self.make_font(config["title_font_size"], bold=True)
        assignment_font = self.make_font(config["assignment_font_size"])
        secondary_font = self.make_font(config["secondary_assignment_font_size"])
        header_metrics = QFontMetricsF(header_font)

        title_is_left = config["title_alignment"] == "left"
        assignment_is_left = config["assignment_alignment"] == "left"
        title_background_enabled = (
            config.get("title_theme", DEFAULT_CONFIG["title_theme"]) != "none"
        )
        title_padding = max(2, round(header_metrics.height() / 4))
        header_em = max(1, QFontInfo(header_font).pixelSize())
        title_vertical_padding = max(1, round(header_em / 4))
        header_height = header_em + title_vertical_padding * 2
        header_block = header_height + title_vertical_padding
        guide_width = (
            self.permill_x(
                config.get("title_guide_line_width_permill", 10)
            )
            if title_background_enabled else 0
        )
        spacing = self.permill_y(config["section_spacing_permill"])

        text_width = max(1, width - 2)
        self._marker_columns = marker_widths(config, (assignment_font, secondary_font), text_width,
                                            max((len(items) for _, items in self.sections), default=0))
        body_width = max(1, text_width - sum(self._marker_columns))
        # Snapshot updates can reuse unchanged text unless numbering widened the gutter.
        previous = self._layout_heights if reuse_layout and self._body_width == body_width else {}
        self._body_width = body_width
        self._layout_heights = {}
        if not previous:
            self._layouts = OrderedDict()
        self._layout_width = width
        self._tiles.clear()
        self.assignment_positions = {}
        self._items = []
        self._ends = []
        occurrence_counts = {}
        if title_background_enabled:
            opacity = max(
                0,
                min(100, int(config.get("title_outline_opacity", 25))),
            ) / 100.0
            primary_color = QColor(config["title_primary_color"])
            secondary_color = QColor(config["title_secondary_color"])
            primary_outline = blend_color(
                config["title_primary_color"], opacity
            )
            secondary_outline = blend_color(
                config["title_secondary_color"], opacity
            )

        def draw_header(painter, y, subject_name):
            advance = header_metrics.horizontalAdvance(subject_name)
            main_width = min(
                advance + title_padding * 2,
                max(1, width - guide_width),
            )
            main_x = 0 if title_is_left else width - main_width - guide_width
            primary_rect = QRectF(main_x, y, main_width, header_height)
            guide_rect = QRectF(main_x + main_width, y, guide_width, header_height)
            if title_background_enabled:
                painter.fillRect(primary_rect, primary_color)
                painter.fillRect(guide_rect, secondary_color)
                if primary_outline is not None:
                    painter.setPen(QPen(primary_outline, 1))
                    painter.drawRect(primary_rect)
                if secondary_outline is not None:
                    painter.setPen(QPen(secondary_outline, 1))
                    painter.drawRect(guide_rect)

            painter.setFont(header_font)
            glyph_bounds = header_metrics.tightBoundingRect(subject_name)
            if glyph_bounds.isEmpty():
                baseline = y + header_height / 2 + (
                    header_metrics.ascent() - header_metrics.descent()
                ) / 2
            else:
                baseline = y + header_height / 2 - (
                    glyph_bounds.top() + glyph_bounds.bottom()
                ) / 2
            text_x = (
                main_x + title_padding
                if title_is_left
                else main_x + main_width - title_padding - advance
            )

            def draw_title(effect_color):
                painter.setPen(effect_color or QColor(config["title_font_color"]))
                painter.drawText(QPointF(text_x, baseline), subject_name)

            draw_text_effects(painter, config, draw_title)

        self._draw_header = draw_header
        styles = {}
        for secondary, font in ((False, assignment_font), (True, secondary_font)):
            metrics = QFontMetricsF(font)
            mark_metrics = QFontMetricsF(marker_font(font, config["assignment_marker_size_percent"]))
            color = QColor(config["secondary_assignment_font_color" if secondary else "assignment_font_color"])
            extra = max(0, round(mark_metrics.height() - metrics.height()))
            styles[secondary] = (font, color, max(metrics.ascent(), mark_metrics.ascent()), extra)
        text_x = 1 if assignment_is_left else width - 1
        y = 0
        for subject_name, assignments in self.sections:
            self._items.append((y, None, subject_name))
            cursor = y + header_block
            self._ends.append(cursor)
            for number, assignment in numbered_assignments(assignments):
                is_secondary = assignment.get("secondary", False)
                font, color, ascent, extra = styles[is_secondary]
                text = assignment_text(assignment, config, number)
                occurrence_key = (subject_name, text)
                occurrence = occurrence_counts.get(occurrence_key, 0)
                occurrence_counts[occurrence_key] = occurrence + 1
                assignment_key = (subject_name, text, occurrence)
                self.assignment_positions[assignment_key] = (
                    text_x, cursor + 4 + ascent, text, font, color
                )
                layout_key = (text[1], is_secondary)
                height = self._layout_heights.get(layout_key, previous.get(layout_key))
                if height is None:
                    rows, line_height = self._text_layout(layout_key, font, measuring=True)
                    height = line_height * sum(count for _, count in rows)
                self._layout_heights[layout_key] = height
                self._items.append((cursor, assignment_key, layout_key))
                cursor += 4 + height + extra
                self._ends.append(cursor)
            y = cursor + spacing
        for key in self._layouts.keys() - self._layout_heights.keys():
            del self._layouts[key]
        self.block_height = y
        self.loop_start = y + self.permill_y(config.get("seamless_loop_gap_permill", 0))
        # Include glyph overhang and title outlines on both sides of tile boundaries.
        self._padding = max(QFontMetricsF(f).height() for f in (header_font, assignment_font, secondary_font)) + max(config["display_text_shadow_radius"], config["display_text_outline_radius"]) + 2

    def _text_layout(self, key, font, *, measuring=False):
        # 测量全文只保留高度，优先缓存首屏；绘制时按最近使用顺序回收
        if key in self._layouts:
            self._layouts.move_to_end(key)
            return self._layouts[key]
        prepared = wrapped_assignment_lines(
            key[0], font, self._body_width, self.config["assignment_alignment"] != "left"
        )
        if len(self._layouts) >= self.LAYOUT_CACHE_LIMIT:
            if measuring:
                return prepared
            self._layouts.popitem(last=False)
        self._layouts[key] = prepared
        return prepared

    def _render_tile(self, start, height, ratio):
        pixmap = QPixmap(max(1, round(self.width() * ratio)), height)
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            painter.translate(0, -start / ratio)
            first = bisect_right(self._ends, start / ratio - self._padding)
            bottom = (start + height) / ratio + self._padding
            config = self.config
            for index in range(first, len(self._items)):
                y, key, payload = self._items[index]
                if y > bottom:
                    break
                if key is None:
                    self._draw_header(painter, y, payload)
                elif key not in self._transition_suppressed:
                    x, baseline, text, font, color = self.assignment_positions[key]
                    prepared = self._text_layout(payload, font)
                    def draw_item(effect_color):
                        painter.setPen(effect_color or color)
                        draw_assignment_item(
                            painter, x, baseline, text, font, config["assignment_alignment"] != "left",
                            max(1, self.width() - 2), self._marker_columns, config["assignment_marker_color"],
                            config["assignment_marker_size_percent"], prepared, effect_color,
                        )
                    draw_text_effects(painter, config, draw_item)
        finally:
            painter.end()
        return pixmap

    def _paint_tiles(self, painter, origin, ratio):
        # Physical pixel boundaries keep adjacent tiles aligned at fractional DPI.
        step = 512
        top = round(origin * ratio)
        viewport = round(self.height() * ratio)
        end = min(round(self.block_height * ratio), viewport - top)
        first = max(0, -top) // step * step
        for start in range(first, end, step):
            if start not in self._tiles:
                height = min(step, round(self.block_height * ratio) - start)
                self._tiles[start] = self._render_tile(start, height, ratio)
            self._tiles.move_to_end(start)
            painter.drawPixmap(QPointF(0, (top + start) / ratio), self._tiles[start])
        while len(self._tiles) > viewport // step + 3:
            self._tiles.popitem(last=False)

    def _track_visibility(self, data, now, evaluation=None):
        states, delay = schedule_snapshot(data, now, evaluation=evaluation)
        self._schedule_states = states
        if delay is None:
            self._visibility_timer.stop()
        else:
            self._visibility_timer.start(delay)

    def _check_visibility(self):
        # 离场期间新快照尚未排版，必须按最新数据判断
        pending = self._pending_assignment_snapshot
        data = pending[0] if pending else self.assignment_data
        previous = self._schedule_states
        now = datetime.now()
        evaluation = ScheduleEvaluation(now)
        self._track_visibility(data, now, evaluation)
        if previous != self._schedule_states:
            self.apply_assignment_snapshot(data, now=now, evaluation=evaluation, tracked=True)

    def apply_assignment_snapshot(self, data, *, now=None, evaluation=None, tracked=False):
        try:
            now = now or datetime.now()
            evaluation = evaluation or ScheduleEvaluation(now)
            new_sections = format_assignment(data, self.config, now=now, evaluation=evaluation)
            if not tracked:
                self._track_visibility(data, now, evaluation)
        except (TypeError, ValueError) as error:
            print("接收作业更新失败：{}".format(error))
            return

        self._transition_timer.stop()
        self._transition_suppressed.clear()
        self._transition_items.clear()
        self._transition_leaving_items.clear()
        self._transition_entering_items.clear()
        self._transition_phase = None
        self._tiles.clear()
        self._pending_assignment_snapshot = None
        old_positions = self.assignment_positions
        old_keys = set(old_positions)
        new_keys = self._assignment_keys_for_sections(new_sections)
        leaving = old_keys - new_keys

        self.generation += 1
        self.cancel_schedule()
        self.offset = 0.0
        self.alpha = self.max_alpha
        if leaving:
            self._pending_assignment_snapshot = (data, new_sections)
            self._transition_suppressed = leaving
            self._transition_leaving_items = [
                old_positions[key] for key in leaving
            ]
            self._transition_phase = "leaving"
            self._transition_items = list(self._transition_leaving_items)
            self._transition_started = time.monotonic()
            self._transition_timer.start()
            self.update()
            return

        self._begin_assignment_layout_transition(
            data, new_sections, old_positions
        )

    def _assignment_keys_for_sections(self, sections):
        occurrence_counts = {}
        keys = set()
        for subject_name, assignments in sections:
            for number, assignment in numbered_assignments(assignments):
                text = assignment_text(assignment, self.config, number)
                occurrence_key = (subject_name, text)
                occurrence = occurrence_counts.get(occurrence_key, 0)
                occurrence_counts[occurrence_key] = occurrence + 1
                keys.add((subject_name, text, occurrence))
        return keys

    def _begin_assignment_layout_transition(
        self, data, new_sections, old_positions
    ):
        self.assignment_data = data
        self.sections = new_sections
        self._transition_suppressed = set()
        self.build_content(reuse_layout=True)
        new_positions = self.assignment_positions
        entering = set(new_positions) - set(old_positions)
        self._transition_entering_items = [
            new_positions[key] for key in entering
        ]
        self._transition_suppressed = entering
        if self._transition_entering_items:
            self._transition_phase = "entering"
            self._transition_items = list(
                self._transition_entering_items
            )
            self._transition_started = time.monotonic()
            self._transition_timer.start()
        else:
            self._transition_phase = None
            self._transition_timer.stop()
        self.update()
        if not self._transition_entering_items:
            self.schedule(100, self.auto_scroll)

    def _advance_assignment_transition(self):
        duration = 0.7 if self._transition_phase == "leaving" else 0.5
        if time.monotonic() - self._transition_started >= duration:
            if (
                self._transition_phase == "leaving"
                and self._pending_assignment_snapshot is not None
            ):
                data, sections = self._pending_assignment_snapshot
                self._pending_assignment_snapshot = None
                old_positions = self.assignment_positions
                self._transition_items.clear()
                self._transition_leaving_items.clear()
                self._transition_phase = None
                self._transition_suppressed.clear()
                self._begin_assignment_layout_transition(
                    data, sections, old_positions
                )
                return
            self._transition_timer.stop()
            self._transition_items.clear()
            self._transition_leaving_items.clear()
            self._transition_entering_items.clear()
            self._transition_phase = None
            self._transition_suppressed.clear()
            self._tiles.clear()
            self.update()
            self.schedule(100, self.auto_scroll)
            return
        self.update()

    # --- 动画调度 -----------------------------------------------------
    def schedule(self, delay_ms, callback, *args):
        self._pending = (callback, args)
        self._timer.start(max(0, int(delay_ms)))

    def cancel_schedule(self):
        self._timer.stop()
        self._pending = None

    def _run_pending(self):
        pending = self._pending
        self._pending = None
        if pending is not None:
            callback, args = pending
            callback(*args)

    def scroll_limit(self):
        viewport = self.height()
        if self.block_height <= viewport:
            return 0.0
        if self.config.get("display_animation", DEFAULT_CONFIG["display_animation"]) == "seamless_scroll":
            return float(self.loop_start)
        return float(self.block_height - viewport)

    # --- 绘制 ---------------------------------------------------------
    def paintEvent(self, _event):
        if self._layout_width is None:
            return
        ratio = self.devicePixelRatioF() or 1.0

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        painter.setOpacity(max(0.0, min(1.0, self.alpha)))
        self._paint_tiles(painter, -self.offset, ratio)
        if self._transition_items:
            elapsed = max(0.0, time.monotonic() - self._transition_started)
            leaving = self._transition_phase == "leaving"
            duration = 0.7 if leaving else 0.5
            progress = min(1.0, elapsed / duration)
            eased = progress * progress * progress
            opacity = 1.0 - eased if leaving else eased
            for x, baseline, text, font, color in self._transition_items:
                painter.save()
                painter.setOpacity(max(0.0, min(1.0, self.alpha * opacity)))
                if leaving:
                    italic_font = QFont(font)
                    italic_font.setItalic(True)
                    scale = 1.0 - eased * 0.5
                    painter.translate(x, baseline - self.offset)
                    painter.scale(scale, scale)
                    item_x, item_y, item_font = 0.0, 0.0, italic_font
                else:
                    slide_offset = (1.0 - eased) * 18
                    item_x, item_y, item_font = x, baseline - self.offset + slide_offset, font
                def draw_item(effect_color):
                    painter.setPen(effect_color or color)
                    draw_assignment_item(painter, item_x, item_y, text, item_font, self.config["assignment_alignment"] != "left", max(1, self.width() - 2), self._marker_columns, self.config["assignment_marker_color"], self.config["assignment_marker_size_percent"], effect_color=effect_color)
                draw_text_effects(painter, self.config, draw_item)
                painter.restore()
        if (
            self.config.get("display_animation", DEFAULT_CONFIG["display_animation"]) == "seamless_scroll"
            and self.loop_start > 0
        ):
            self._paint_tiles(painter, self.loop_start - self.offset, ratio)
        painter.end()

    # --- 交互 ---------------------------------------------------------
    def manual_scroll(self, steps):
        self.generation += 1
        self.cancel_schedule()
        unit = self.height() * 0.1
        self.offset = max(
            0.0,
            min(self.offset + steps * unit, self.scroll_limit()),
        )
        self.update()
        self.schedule(0, self.auto_scroll)

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta == 0:
            event.ignore()
            return
        self.manual_scroll(-3 if delta > 0 else 3)
        event.accept()

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.close()
            return
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.manual_scroll(-3 if key == Qt.Key.Key_Up else 3)
            event.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_origin_y = event.position().y()
            self._drag_last_y = self._drag_origin_y
            self._dragging = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_origin_y is None:
            super().mouseMoveEvent(event)
            return
        position_y = event.position().y()
        if not self._dragging and abs(position_y - self._drag_origin_y) >= 2:
            self.generation += 1
            self.cancel_schedule()
            self._dragging = True
        if self._dragging:
            delta = position_y - self._drag_last_y
            self._drag_last_y = position_y
            self.offset = max(
                0.0,
                min(self.offset - delta, self.scroll_limit()),
            )
            self.update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._drag_origin_y is not None:
            was_dragged = self._dragging
            self._drag_origin_y = None
            self._drag_last_y = None
            self._dragging = False
            if was_dragged:
                self.schedule(0, self.auto_scroll)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    # --- 刷新与退出 ---------------------------------------------------
    def reload(self):
        try:
            config = _load_display_config()
            pending = self._pending_assignment_snapshot
            changed = config != self.config or pending is not None
            if changed:
                data = pending[0] if pending else self.assignment_data
                if config["assignment_subjects"] != self.config["assignment_subjects"]:
                    data = load_assignment_data(ASSIGNMENT_FILE, config=config)
                now = datetime.now()
                evaluation = ScheduleEvaluation(now)
                sections = format_assignment(data, config, now=now, evaluation=evaluation)
                self._track_visibility(data, now, evaluation)
        except (OSError, json.JSONDecodeError, ValueError) as error:
            print("刷新作业列表失败：{}".format(error))
            return
        if self._transition_suppressed:
            self._tiles.clear()
        self._transition_timer.stop()
        self._transition_suppressed.clear()
        self._transition_items.clear()
        self._transition_leaving_items.clear()
        self._transition_entering_items.clear()
        self._transition_phase = None
        self._pending_assignment_snapshot = None
        self.generation += 1
        self.cancel_schedule()
        if changed:
            self.config = config
            self.assignment_data = data
            self.sections = sections
        self.max_alpha = config["window_alpha"] * 0.01
        self.alpha = self.max_alpha
        self.offset = 0.0
        self.apply_geometry()
        if changed:
            self.build_content()
        self.update()
        self.schedule(100, self.auto_scroll)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "_layout_width", None) is not None:
            if self.width() != self._layout_width:
                self.build_content()
            self.offset = min(self.offset, self.scroll_limit())
            self.update()
            if self._transition_phase is None:
                self.generation += 1
                self.cancel_schedule()
                self.schedule(100, self.auto_scroll)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.DevicePixelRatioChange:
            self.build_content()
            self.update()
        super().changeEvent(event)

    def closeEvent(self, event):
        self._visibility_timer.stop()
        self.generation += 1
        self.cancel_schedule()
        self._transition_timer.stop()
        self._transition_suppressed.clear()
        self._transition_items.clear()
        self._transition_leaving_items.clear()
        self._transition_entering_items.clear()
        self._transition_phase = None
        self._pending_assignment_snapshot = None
        super().closeEvent(event)


def main():
    instance_mutex = acquire_single_instance()
    if instance_mutex is False:
        from runtime import activate_window
        activate_window("今日作业")
        return

    enable_high_dpi()
    # 尽早创建退出事件，避免启动过程中收到的退出请求被漏掉。
    shutdown_event = create_shutdown_event("display")
    assignment_event = None
    reload_event = None
    listener = splash = tray = None
    closing = threading.Event()
    try:
        reload_event = create_config_reload_event()
        assignment_event = create_assignment_event("display")
        config, sections, assignment_data = load_document(include_sections=False)
        app = QApplication(sys.argv)
        app.setApplicationName(APP_NAME)
        from dashboard.splash import SplashHost
        splash = SplashHost(app, "display")

        window = AssignmentDisplay(config, sections, assignment_data)
        from dashboard.tray_menu import TrayMenuHost
        tray = TrayMenuHost(window, "display")
        del config, sections, assignment_data
        # 浮窗是 Qt.Tool 窗口，默认不触发“最后一个窗口关闭即退出”，
        # 关闭后进程会留在后台，因此此处显式声明随窗口退出。
        window.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, True)
        icon_path = resource_dir() / "icon.ico"
        if icon_path.is_file():
            window.setWindowIcon(QIcon(str(icon_path)))
        window.show()

        def listen():
            while not closing.is_set():
                event = wait_for_display_event(shutdown_event, reload_event, assignment_event,
                                               splash.request, tray.request)
                if closing.is_set() or event is None:
                    return
                if event == shutdown_event:
                    window.shutdown_requested.emit()
                    return
                if event == tray.request:
                    tray.requested.emit()
                    continue
                if event == splash.request:
                    splash.requested.emit()
                    continue
                if event == reload_event:
                    window.reload_requested.emit()
                    continue
                try:
                    data = load_assignment_data(ASSIGNMENT_FILE)
                except (OSError, TimeoutError, ValueError) as error:
                    print("读取作业 IPC 更新失败：{}".format(error))
                else:
                    window.assignment_snapshot_requested.emit(data)

        # 事件循环开始后再监听，避免窗口在进入 exec 之前被关闭导致进程无法退出。
        listener = threading.Thread(target=listen, daemon=True, name="display-events")
        QTimer.singleShot(0, listener.start)
        return app.exec()
    finally:
        closing.set()
        if listener is not None and listener.is_alive():
            wake_display_listener(shutdown_event or reload_event or assignment_event)
            listener.join()
        if tray is not None:
            tray.stop()
        if splash is not None:
            splash.stop()
        close_config_reload_event(reload_event)
        close_config_reload_event(assignment_event)
        close_shutdown_event(shutdown_event)


if __name__ == "__main__":
    main()
