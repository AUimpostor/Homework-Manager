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

"""Full-screen assignment board and Windows shortcut launcher."""

import ctypes as ct
from ctypes import wintypes as wt
import json
import math
import os
import stat
import subprocess
import sys
import threading
import time
import weakref
from concurrent.futures import Future, ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import (
    QAbstractAnimation, QEasingCurve, QEvent, QFileInfo, QFileSystemWatcher, QMimeData, QPoint, QPointF, QRect, QRectF, QStandardPaths, Qt, QTimer, QVariantAnimation, Signal,
)
from PySide6.QtGui import (
    QColor, QCursor, QDrag, QFont, QFontMetricsF, QIcon, QImage, QLinearGradient, QPainter, QPen, QPixmap, QRadialGradient, QTextOption,
)
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFileIconProvider, QGraphicsEffect, QGraphicsOpacityEffect,
    QLabel, QMenu, QScrollArea, QScroller, QStyle, QStyleOptionSlider, QWidget,
)
from shiboken6 import isValid
from pypinyin import Style, lazy_pinyin

from appInfo import APP_NAME
from assignment_schedule import ScheduleEvaluation, schedule_snapshot
from desktop_window_rules import WindowRules
from config import (
    DESKTOP_DATE_TOKENS, DESKTOP_TIME_TOKENS, DESKTOP_INFO_SIZES, desktop_info_order,
    DESKTOP_EXIT_ACTIONS, desktop_exit_preferences, desktop_exit_needs_confirmation,
    backup_display_name, backup_modified_time, custom_directory, list_backups,
    DESKTOP_RESTART_KEYS, load_assignment_data, load_config,
    numbered_assignments,
)
from dashboard.archives import _read_json_archive
from dashboard.builtin_pages import fallback_route_label, registered_page_card_details
from dashboard.page_layout import populate_dashboard_action_menu
from dashboard.action_menu import AnimatedActionMenu
from dashboard.popup import PopupHost
from dashboard.search import matches_query
from dashboard.resources import APPLICATION_DIR, CONFIG_FILE, dashboard_icon_spec
from dashboard.theme import dashboard_colors
from dashboard.widgets.color_picker import ColorPicker
from dashboard.widgets.inputs import DashboardColorButton, SettingsBrowseEdit, SettingsLineEdit, SettingsSwitch
from dashboard.widgets.layouts import _ActionFlowHost
from dashboard.widgets.scrolling import (
    enable_touch_scrolling,
    kinetic_scroll_tail,
    refresh_touch_scrolling,
)
from dashboard.window_effects import InputGuard
from dashboard.widgets.painting import make_icon, paint_icon
from dashboard.window_chrome import _set_acrylic_backdrop
from desktop_tiles import (
    APPS_FOLDER, is_application,
    CELL, ICON_SIZES, ICON_SIZE_LABELS, SIZES, SIZE_LABELS, TILES_FILE, board_layout, grid_columns, grid_positions,
    group_extent, group_layout, group_tiles, layout_group, nearby_free_position, pack_tiles,
    read_board, save_board, supported,
)
from desktop_tile_assets import (
    application_image, application_property_target, registered_applications,
    ApplicationIcon, TileArtwork, cached_image, file_stamp, resolve_tile_assets, save_image, shortcut_batch,
)
from desktop_wallpaper import Wallpaper
from display import (
    AssignmentScroll, apply_scroll_settings,
    assignment_text, draw_assignment_item, format_assignment, marker_widths,
    wrapped_assignment_lines,
)
from inline_markdown import draw_inline_text, formatted_text_layout, inline_html, inline_layout
from runtime import (
    acquire_single_instance, activate_window, close_shutdown_event,
    close_config_reload_event, create_config_reload_event, create_assignment_event,
    create_shutdown_event, enable_high_dpi, request_main_action, request_shutdown,
    ask_window_elevation, show_windows_notification, wait_for_display_event,
)


TITLE = f"{APP_NAME} 桌面"
ASSIGNMENTS = CONFIG_FILE.with_name("assignment.json")
WORKSPACE = custom_directory(APPLICATION_DIR) / "desktop_workspace"
_WORKSPACE_LOCK = threading.Lock()


def _is_workspace_tile(path):
    if isinstance(path, str) and is_application(path):
        return False
    try:
        root = os.path.normcase(os.path.abspath(WORKSPACE))
        target = os.path.normcase(os.path.abspath(path))
        return target != root and os.path.commonpath((root, target)) == root
    except (OSError, TypeError, ValueError):
        return False


def _is_file_tile_path(path):
    if not isinstance(path, str) or is_application(path):
        return False
    target = Path(path)
    return target.is_absolute() and bool(target.name) and ".." not in target.parts


INFO_TILE = "\0desktop_info"
ALIGN = Qt.AlignmentFlag
INFO_ALIGNMENT = {"left": ALIGN.AlignLeft, "center": ALIGN.AlignHCenter, "right": ALIGN.AlignRight}
RAIL = 48
PANE = 256
TILE_ASSET_WORKERS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="tile-assets")
TILE_OPACITY = {"clear": 38, "frosted": 100, "dense": 180}
TILE_OPACITY_LABELS = {"clear": "清澈", "frosted": "朦胧", "dense": "密实", "opaque": "不透明"}
APP_LAUNCH_SUFFIXES = frozenset({".exe", ".lnk", ".bat", ".cmd", ".com"})
TILE_WIPE_DURATION = 720
TILE_WIPE_EASING = QEasingCurve(QEasingCurve.Type.BezierSpline)
TILE_WIPE_EASING.addCubicBezierSegment(QPointF(.05, .68), QPointF(.25, .88), QPointF(1, 1))
TILE_MOVE_DURATION = 320
TILE_MOVE_EASING = QEasingCurve(QEasingCurve.Type.BezierSpline)
TILE_MOVE_EASING.addCubicBezierSegment(QPointF(.42, 0), QPointF(.22, 1), QPointF(1, 1))
TILE_RESIZE_DURATION = 240
GRID_FADE_DURATION = 140
GROUP_HANDLE_EDGE = 8
GROUP_HANDLE_CORNER = 16
SCROLL_CACHE_PIXELS = 8 * 1024 * 1024  # 32 MiB at 32 bpp
DESKTOP_INPUT_EVENTS = frozenset((
    QEvent.Type.TouchBegin, QEvent.Type.TouchUpdate, QEvent.Type.TouchEnd,
    QEvent.Type.TouchCancel, QEvent.Type.Wheel, QEvent.Type.MouseButtonPress, QEvent.Type.ContextMenu,
))
PAGE_SWIPE_CM = 9.0
PAGE_SWIPE_MIN_RATIO = .10
PAGE_SWIPE_MAX_RATIO = .28
PAGE_SWIPE_COOLDOWN = .6
PAGE_WHEEL_STEP_RATIO = .06


def info_lines(config, timestamp, now):
    if not config["desktop_info_enabled"]:
        return []
    date, _, modified = timestamp.partition(" ")
    items = config["desktop_info_items"]
    values = {
        "date": date,
        "modified": modified,
        "clock": now.strftime("%H:%M:%S"),
        "custom": items["custom"]["text"].strip(),
    }
    lines = []
    for key in desktop_info_order(config.get("desktop_info_order")):
        value = values[key]
        item = items[key]
        if not item["enabled"]:
            continue
        if key != "custom":
            if value:
                tokens = DESKTOP_DATE_TOKENS if key == "date" else DESKTOP_TIME_TOKENS
                parts = value.split("-" if key == "date" else ":")
                value = item["value_format"]
                for token, part in zip(tokens, parts):
                    value = value.replace(token, part)
            else:
                value = "日期未知" if key == "date" else "时间未知"
        text = item["format"].replace("%value%", value).strip()
        if text:
            lines.append((text, DESKTOP_INFO_SIZES[item["size"]], item["alignment"]))
    return lines


def _tile_opacity(style):
    value = style.get("opacity", "clear")
    return value if value in (*TILE_OPACITY, "opaque") else "clear"


def _default_tile_color(dark, opacity, ink):
    return QColor("white")


def _opacity_menu(menu, current):
    submenu = AnimatedActionMenu.for_dashboard(menu)
    submenu.setTitle("磁贴透明度")
    menu.addMenu(submenu)
    actions = {}
    for value in (*TILE_OPACITY, "opaque"):
        action = submenu.addAction(TILE_OPACITY_LABELS[value])
        if value == current:
            _menu_icon(action, "\uE73E")
        actions[action] = value
    return actions


class _ShellFileOperation(ct.Structure):
    if ct.sizeof(ct.c_void_p) == 4:
        _pack_ = 1
    _fields_ = [
        ("owner", wt.HWND), ("operation", wt.UINT),
        ("sources", wt.LPCWSTR), ("destination", wt.LPCWSTR),
        ("flags", wt.WORD), ("aborted", wt.BOOL),
        ("mappings", ct.c_void_p), ("title", wt.LPCWSTR),
    ]


def _workspace_targets(paths, destination):
    # Reserve names within the batch too, so each tile points to its own file.
    targets = []
    reserved = set()
    for path in paths:
        target = destination / path.name
        index = 2
        while target in reserved or os.path.lexists(target):
            target = destination / f"{path.stem} ({index}){path.suffix}"
            index += 1
        reserved.add(target)
        targets.append(target)
    return targets


def _transfer_to_folder(owner, paths, destination, move, *, workspace=False):
    targets = []
    try:
        target = destination.resolve(strict=not workspace)
        if not workspace and not target.is_dir():
            raise NotADirectoryError(str(destination))
        for path in paths:
            source = path.resolve(strict=True)
            if source == target or source in target.parents:
                raise ValueError(f"不能将文件夹放入自身或其子目录：{path}")
            if path.parent.resolve(strict=True) == target:
                raise ValueError(f"项目已在目标目录中：{path.name}")

        # SHFileOperationW expects double-NUL terminated lists, including the destination
        sources = ct.create_unicode_buffer("\0".join(map(str, paths)) + "\0")
        flags = 0x0040  # FOF_ALLOWUNDO
        if workspace:
            target.mkdir(parents=True, exist_ok=True)
            targets = _workspace_targets(paths, target)
            flags |= 0x0001  # FOF_MULTIDESTFILES
            folder = ct.create_unicode_buffer("\0".join(map(str, targets)) + "\0")
        else:
            folder = ct.create_unicode_buffer(str(target) + "\0")
        request = _ShellFileOperation(
            owner, 1 if move else 2, ct.cast(sources, wt.LPCWSTR),
            ct.cast(folder, wt.LPCWSTR), flags,
        )
        result = ct.windll.shell32.SHFileOperationW(ct.byref(request))
        if result and not request.aborted:
            raise OSError(f"Windows 文件操作错误 0x{result:X}")
        if not workspace and not request.aborted:
            return paths
    except (OSError, ValueError, RuntimeError) as error:
        show_windows_notification(f"无法将项目放入 {destination}：{error}", "桌面")
    # A cancelled batch can still contain completed moves.
    return [path for path in targets if path.exists()]


def _open_with_tile(target, paths, name):
    try:
        arguments = " ".join(f'"{path}"' for path in paths)
        result = ct.windll.shell32.ShellExecuteW(None, "open", str(target), arguments, None, 1)
        if result <= 32:
            raise OSError(f"Windows 文件操作错误 0x{result:X}")
    except (OSError, ValueError, RuntimeError) as error:
        show_windows_notification(f"无法用 {name} 打开所选项目：{error}", "桌面")


@dataclass(eq=False)
class _FileOperation:
    action: str
    paths: tuple
    destination: Path | None = None
    placement: tuple | None = None
    slot: tuple | None = None
    original_path: str | None = None
    permanent: bool = False
    sync: bool = True
    cancelled: threading.Event = field(default_factory=threading.Event)


def _transfer_size_check(paths, cancelled=None):
    size = count = 0
    pending = list(paths)
    try:
        while pending:
            if cancelled and cancelled.is_set():
                return False, False
            path = pending.pop()
            info = path.lstat()
            # 不跟随符号链接和 Windows 目录联接，避免统计到目录树以外
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) == stat.IO_REPARSE_TAG_MOUNT_POINT:
                continue
            if stat.S_ISDIR(info.st_mode):
                with os.scandir(path) as entries:
                    for entry in entries:
                        if cancelled and cancelled.is_set():
                            return False, False
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(Path(entry.path))
                        else:
                            count += 1
                            size += entry.stat(follow_symlinks=False).st_size
                            if size >= 400 * 1024 * 1024 or count >= 10:
                                return True, False
        return False, False
    except (OSError, ValueError):
        return True, True


def _execute_file_operation(owner, job):
    paths, folder = job.paths, job.destination
    if job.action == "快捷方式":
        return paths if _create_folder_shortcuts(paths, folder) else []
    if job.slot is None:
        if job.placement is not None:
            with _WORKSPACE_LOCK:
                return _transfer_to_folder(owner, paths, folder, job.action == "移动", workspace=True)
        return _transfer_to_folder(owner, paths, folder, job.action == "移动")

    source = paths[0]
    if not os.path.lexists(source):
        raise FileNotFoundError(source)
    if job.action == "删除":
        sources = ct.create_unicode_buffer(str(source) + "\0")
        flags = 0x0010 if job.permanent else 0x0050
        request = _ShellFileOperation(owner, 3, ct.cast(sources, wt.LPCWSTR), None, flags)
        result = ct.windll.shell32.SHFileOperationW(ct.byref(request))
        if result:
            raise OSError(f"Windows 文件操作错误 0x{result:X}")
        if request.aborted:
            return []
        if os.path.lexists(source):
            raise OSError("无法确认文件已删除")
        return paths

    folder = folder.resolve(strict=True)
    target = folder / source.name
    if os.path.lexists(target):
        raise FileExistsError(target)
    if not _transfer_to_folder(owner, paths, folder, True):
        return []
    if os.path.lexists(source) or not os.path.lexists(target):
        raise OSError("无法确认文件已移动到目标文件夹")
    return [target]


def _create_folder_shortcuts(paths, destination):
    try:
        target = destination.resolve(strict=True)
        if not target.is_dir():
            raise NotADirectoryError(str(destination))
        sources = [str(path.absolute()) for path in paths]
        for source in sources:
            if not Path(source).exists():
                raise FileNotFoundError(source)
        script = r'''
$ErrorActionPreference = 'Stop'
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
$shell = New-Object -ComObject WScript.Shell
foreach ($source in $request.sources) {
    $name = [System.IO.Path]::GetFileName($source.TrimEnd('\'))
    if ($name.EndsWith(':')) { $name = $name.TrimEnd(':') }
    if (-not $name) { $name = '快捷方式' }
    if ($name.EndsWith('.lnk', [System.StringComparison]::OrdinalIgnoreCase)) {
        $name = [System.IO.Path]::GetFileNameWithoutExtension($name)
    }
    $base = "$name - 快捷方式"
    $number = 1
    while ($true) {
        $suffix = if ($number -eq 1) { '' } else { " ($number)" }
        $link = [System.IO.Path]::Combine($request.destination, "$base$suffix.lnk")
        try {
            $stream = [System.IO.File]::Open($link, [System.IO.FileMode]::CreateNew)
            $stream.Close()
            break
        } catch [System.IO.IOException] {
            if (-not [System.IO.File]::Exists($link)) { throw }
            $number++
        }
    }
    try {
        $shortcut = $shell.CreateShortcut($link)
        $shortcut.TargetPath = $source
        $shortcut.Save()
    } catch {
        [System.IO.File]::Delete($link)
        throw
    }
}
'''
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            input=json.dumps({"sources": sources, "destination": str(target)}, ensure_ascii=True).encode("ascii"),
            capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode:
            raise OSError(result.stderr.decode("gbk", errors="replace").strip() or "创建快捷方式失败")
        return True
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        show_windows_notification(f"无法在 {destination} 创建快捷方式：{error}", "桌面")
        return False


def _menu_icon(action, icon):
    action.setIcon(make_icon(icon, "#25252a", 16))
    return action


def _text_advance(text, face):
    """Measure visible inline text without style markers."""
    if inline_html(text) is None:
        return QFontMetricsF(face).horizontalAdvance(text)
    _, line = inline_layout(text.replace("\n", " "), face)
    return line.horizontalAdvance() if line.isValid() else 0.


def _paint_tile_label(painter, rect, text, face, max_lines):
    """Draw bottom-aligned inline text, wrapping to max_lines and eliding overflow."""
    layout = formatted_text_layout(text.replace("\n", " "), face)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    layout.beginLayout()
    spacing = round(QFontMetricsF(face).height())
    lines = []
    while len(lines) < max_lines:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(max(1.0, rect.width()))
        lines.append(line)
    if not lines:
        layout.endLayout()
        return
    top = rect.bottom() - spacing * len(lines)
    for index, line in enumerate(lines):
        line.setPosition(QPointF(rect.left(), top + index * spacing))
    layout.endLayout()
    overflow = bool(layout.text()[lines[-1].textStart() + lines[-1].textLength():].strip())
    painter.save()
    if not overflow:
        painter.setClipRect(rect)
        layout.draw(painter, QPointF(0, 0))
        painter.restore()
        return
    ellipsis = "…"
    ellipsis_width = QFontMetricsF(face).horizontalAdvance(ellipsis)
    if ellipsis_width >= rect.width():
        painter.restore()
        return
    last_top = top + (len(lines) - 1) * spacing
    if len(lines) > 1:
        painter.setClipRect(QRectF(rect.left(), top, rect.width(), last_top - top))
        layout.draw(painter, QPointF(0, 0))
    painter.setClipRect(QRectF(rect.left(), last_top, rect.width() - ellipsis_width, spacing))
    layout.draw(painter, QPointF(0, 0))
    painter.setClipRect(rect)
    painter.drawText(QPointF(rect.right() - ellipsis_width, last_top + QFontMetricsF(face).ascent()), ellipsis)
    painter.restore()


def _info_text_layout(text, face, width, alignment):
    """Wrap inline text anywhere for an info tile entry."""
    layout = formatted_text_layout(text.replace("\n", " "), face)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAnywhere)
    option.setAlignment(alignment)
    layout.setTextOption(option)
    layout.beginLayout()
    spacing = round(QFontMetricsF(face).height())
    height = 0
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(max(1.0, width))
        line.setPosition(QPointF(0, height))
        height += spacing
    layout.endLayout()
    return layout, height


class TileAssetCache:
    def __init__(self, workers, cache_dir=None):
        self.workers = workers
        self.cache_dir = cache_dir
        self.pending = {}
        self.entries = {}

    def request(self, paths):
        # Only the GUI thread schedules work. Each path has at most one worker.
        paths = dict.fromkeys(paths)
        for path in self.pending.keys() - paths.keys():
            if self.pending[path].done():
                del self.pending[path]
                self.entries.pop(path, None)
        jobs = {}
        for path in paths:
            if path not in self.pending or self.pending[path].done():
                jobs[path] = self.pending[path] = Future()
        items = list(jobs.items())
        for offset in range(0, len(items), 12):
            self.workers.submit(self._load, items[offset:offset + 12])
        return {path: self.pending[path] for path in paths}

    def _load(self, jobs):
        missing = []
        for path, future in jobs:
            try:
                stamp = file_stamp(path)
                entry = self.entries.get(path)
                if entry and stamp == entry[0] and file_stamp(entry[1].path) == entry[2]:
                    future.set_result(entry[1])
                    continue
                asset = cached_image(self.cache_dir, path, stamp)
                if asset:
                    self.entries[path] = stamp, asset, file_stamp(asset.path)
                    future.set_result(asset)
                else:
                    missing.append((path, future, stamp))
            except Exception as error:
                future.set_exception(error)

        shortcuts = [path for path, _, _ in missing if path.suffix.lower() == ".lnk"]
        try:
            details = shortcut_batch(shortcuts) if shortcuts else {}
        except (OSError, ValueError):
            details = {}
        for path, future, stamp in missing:
            try:
                asset = resolve_tile_assets(path, 512, details.get(str(path), {}))
                if isinstance(asset, tuple) and not isinstance(asset, ApplicationIcon):
                    source, background, foreground = asset
                    image = QImage(source)
                    asset = None if image.isNull() else TileArtwork(Path(source), image, background, foreground)
                # A timed-out Shell lookup may have missed a custom shortcut icon.
                resolved = path.suffix.lower() != ".lnk" or str(path) in details
                if resolved and isinstance(asset, (ApplicationIcon, TileArtwork)):
                    self.entries[path] = stamp, asset, file_stamp(asset.path)
                    save_image(self.cache_dir, path, stamp, asset)
                future.set_result(asset)
            except Exception as error:
                future.set_exception(error)


TILE_ASSET_CACHE = TileAssetCache(TILE_ASSET_WORKERS)


def font(size, family="Microsoft YaHei UI"):
    result = QFont(family)
    result.setPixelSize(size)
    return result


def tween(owner, key, start, end, duration, update, finish=None, *, easing=TILE_MOVE_EASING):
    previous = getattr(owner, key, None)
    if previous is not None:
        previous.stop()
        previous.deleteLater()
    animation = QVariantAnimation(owner)
    setattr(owner, key, animation)
    animation.setEasingCurve(easing)
    animation.setDuration(duration)
    animation.setStartValue(float(start))
    animation.setEndValue(float(end))
    animation.valueChanged.connect(update)
    if finish:
        animation.finished.connect(finish)
    update(start)
    animation.start()


def page_swipe_threshold(screen, height):
    """把越界滑动的物理距离换算成 Qt 逻辑像素，适配不同尺寸的显示器"""
    if height <= 0:
        return 0.
    geometry = screen.geometry() if screen is not None else None
    physical = screen.physicalSize() if screen is not None else None
    mm_per_pixel = None
    if geometry is not None and physical is not None and geometry.height() > 0:
        millimeters = physical.height()
        if millimeters <= 0 and geometry.width() > 0:
            millimeters = physical.width() * geometry.height() / geometry.width()
        if 40 <= millimeters <= 3000:
            mm_per_pixel = millimeters / geometry.height()
    if mm_per_pixel and .01 <= mm_per_pixel <= 10:
        threshold = PAGE_SWIPE_CM * 10 / mm_per_pixel
    else:
        threshold = height * .18
    return max(height * PAGE_SWIPE_MIN_RATIO,
               min(height * PAGE_SWIPE_MAX_RATIO, threshold))


def wheel_swipe_delta(event, height):
    """把滚轮增量归一化为内容向底部移动的逻辑像素"""
    delta = event.pixelDelta().y()
    if not delta:
        delta = -event.angleDelta().y() / 120 * height * PAGE_WHEEL_STEP_RATIO
    return delta


class Sidebar(QWidget):
    def __init__(self, desk):
        # Keep the rail and pane on the same surface for their entire lifetime.
        flags = Qt.WindowType.Widget
        if QApplication.platformName() == "windows":
            flags = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                     | Qt.WindowType.WindowDoesNotAcceptFocus)
        super().__init__(desk, flags)
        if self.isWindow():
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.desk = desk
        self.progress = 0.
        self.selection_position = 1.
        self.native = False

    def apply_acrylic(self):
        if not self.isWindow():
            return
        if not self.desk.config.get("dashboard_full_acrylic", True):
            if self.native:
                _set_acrylic_backdrop(self.winId(), enabled=False)
                self.native = False
            self.update()
            return
        # Combine the former 49% base over 33% accent into one DWM tint (ABGR).
        base = self.desk.background_color().getRgb()
        accent = self.desk.accent.getRgb()
        tint = 168 << 24
        for i in range(3):
            tint |= (((3 * base[i] + accent[i] + 2) // 4) if self.desk.dark
                     else ((base[i] + accent[i] + 1) // 2)) << (8 * i)
        try:
            self.native = _set_acrylic_backdrop(self.winId(), gradient_color=tint)
        except (AttributeError, OSError):
            self.native = False

    def slide(self, expanded):
        def frame(value):
            if value == self.progress:
                return
            if not self.progress:
                self.apply_acrylic()
            elif not value and self.native:
                _set_acrylic_backdrop(self.winId(), enabled=False)
                self.native = False
            self.progress = value
            self.desk.place_sidebar()

        tween(self, "_slide", self.progress, int(expanded), 180 if expanded else 70,
              frame, easing=QEasingCurve.Type.OutCubic)

    @staticmethod
    def visible_width(side, progress):
        return round(side + (PANE - side) * progress)

    def paintEvent(self, event):
        separator = getattr(self, "separator_y", None)
        if not self.progress and not self.isWindow() and separator is None:
            return
        painter = QPainter(self)
        if self.native or not self.progress:
            # Fully transparent pixels in a layered window pass mouse clicks through.
            painter.fillRect(self.rect(), QColor(0, 0, 0, 1))
        elif self.progress:
            tint = self.desk.background_color()
            tint.setAlpha(242)
            painter.fillRect(self.rect(), tint)
            accent = QColor(self.desk.accent)
            accent.setAlpha(51 if self.desk.dark else 102)
            painter.fillRect(self.rect(), accent)
        if separator is not None:
            color = QColor(self.desk.ink)
            color.setAlpha(90)
            painter.setPen(color)
            margin = min(16, max(2, self.width() // 4))
            painter.drawLine(margin, separator, self.width() - margin, separator)
        painter.end()


class GridPreview(QWidget):
    def __init__(self, canvas, desk, opacity=0., primary=True):
        super().__init__(canvas)
        self._initializing = True
        self.desk = desk
        self.primary = primary
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setGeometry(canvas.rect())
        self.opacity = opacity
        self._fade_target = 1. if opacity else 0.
        self.hide()
        self._initializing = False

    def set_opacity(self, value):
        self.opacity = value
        self.update()

    def setVisible(self, visible):
        if getattr(self, "_initializing", False):
            super().setVisible(visible)
            return
        target = 1. if visible else 0.
        if visible:
            super().setVisible(True)
        elif self.isHidden() and self._fade_target == 0.:
            return
        # 常驻网格视图已显示时，临时预览层只负责目标框，不重复淡入淡出整套网格
        if not self.primary and getattr(self.desk, "grid_view_enabled", False):
            animation = getattr(self, "_grid_opacity", None)
            if animation is not None:
                animation.stop()
                animation.deleteLater()
                del self._grid_opacity
            self._fade_target = target
            self.set_opacity(target)
            if not visible:
                super().setVisible(False)
            return
        animation = getattr(self, "_grid_opacity", None)
        if self._fade_target == target and (self.opacity == target
                or animation is not None and animation.state() == QAbstractAnimation.State.Running):
            return
        self._fade_target = target
        tween(self, "_grid_opacity", self.opacity, target, GRID_FADE_DURATION,
              self.set_opacity, None if visible else self._finish_hide,
              easing=TILE_MOVE_EASING)

    def _finish_hide(self):
        self.opacity = 0.
        super().setVisible(False)

    def box(self, x, y, w, h):
        return QRect(self.desk.grid_left + x * CELL, 36 + y * CELL, w * CELL, h * CELL)

    def display(self, target, valid=True, boxes=None, exchange=None):
        self.exchange = exchange
        self.target, self.valid = target, valid
        self.boxes = boxes or self.desk.group_boxes
        self.raise_()
        self.setVisible(True)
        self.update()

    def paintEvent(self, event):
        if self.opacity <= 0.:
            return
        desk = self.desk
        painter = QPainter(self)
        painter.setOpacity(self.opacity)
        ink = QColor(desk.ink)
        ink.setAlpha(48)
        painter.setPen(QPen(ink, 1))
        if self.primary or not getattr(desk, "grid_view_enabled", False):
            left = desk.grid_left
            right = left + desk.grid_count * CELL
            clip = event.rect()
            for x in range(left, right + 1, CELL):
                painter.drawLine(x, 36, x, clip.bottom())
            for y in range(36 + max(0, (clip.top() - 36) // CELL) * CELL, clip.bottom() + 1, CELL):
                painter.drawLine(left, y, right, y)
            ink.setAlpha(155)
            border = QPen(ink, 1)
            border.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            painter.setPen(border)
            for box in self.boxes:
                painter.drawRect(QRectF(self.box(*box)))
        if self.target is not None:
            color = QColor(desk.accent if self.valid else "#d94141")
            border = QPen(color, 1)
            border.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            painter.setPen(border)
            color.setAlpha(75)
            painter.setBrush(color)
            painter.drawRect(QRectF(self.target))
            if self.exchange is not None:
                painter.drawRect(QRectF(self.exchange))
                painter.setPen(desk.ink)
                painter.drawText(self.target, ALIGN.AlignCenter, "交换" if self.valid else "空间不足")
        painter.end()


class GroupHeader(QLabel):
    EDGES = {
        "move": (),
        "width": ("right",),
        "height": ("bottom",),
        "both": ("right", "bottom"),
        "left": ("left",),
        "top": ("top",),
        "top-left": ("left", "top"),
        "top-right": ("right", "top"),
        "bottom-left": ("left", "bottom"),
    }
    CURSORS = {
        frozenset(): Qt.CursorShape.SizeAllCursor,
        frozenset(("left",)): Qt.CursorShape.SizeHorCursor,
        frozenset(("right",)): Qt.CursorShape.SizeHorCursor,
        frozenset(("top",)): Qt.CursorShape.SizeVerCursor,
        frozenset(("bottom",)): Qt.CursorShape.SizeVerCursor,
        frozenset(("left", "top")): Qt.CursorShape.SizeFDiagCursor,
        frozenset(("right", "bottom")): Qt.CursorShape.SizeFDiagCursor,
        frozenset(("right", "top")): Qt.CursorShape.SizeBDiagCursor,
        frozenset(("left", "bottom")): Qt.CursorShape.SizeBDiagCursor,
    }

    def __init__(self, parent, desktop, group, mode="move"):
        super().__init__(parent)
        self.desktop, self.group, self.mode = desktop, group, mode
        self.edges = self.EDGES[mode]
        self.origin = self.preview = None
        self.setCursor(self.CURSORS[frozenset(self.edges)])

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.origin = event.position().toPoint() + self.pos()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.origin is None:
            return
        point = event.position().toPoint() + self.pos()
        delta = point - self.origin
        if self.preview is None:
            if delta.manhattanLength() < QApplication.startDragDistance():
                return
            self.preview = self.desktop.grid_preview
        desk = self.desktop
        bar = desk.scroll.verticalScrollBar()
        cursor_y = self.parentWidget().mapTo(desk, point).y()
        if cursor_y < 32 or cursor_y > desk.height() - 32:
            bar.setValue(bar.value() + (-18 if cursor_y < 32 else 18))
        x, y, w, h = desk.group_boxes[self.group]
        dx, dy = round(delta.x() / CELL), round(delta.y() / CELL)
        if self.mode == "move":
            x = max(0, min(desk.grid_count - w, x + dx))
            y = max(0, y + dy)
        else:
            mw, mh = group_extent(desk.board["groups"][self.group])
            if "right" in self.edges:
                w = min(desk.grid_count - x, max(mw, w + dx))
            elif "left" in self.edges:
                right = x + w
                x = max(0, min(right - mw, x + dx))
                w = right - x
            if "bottom" in self.edges:
                h = max(mh, h + dy)
            elif "top" in self.edges:
                bottom = y + h
                y = max(0, min(bottom - mh, y + dy))
                h = bottom - y
        box = QRect(x, y, w, h)
        valid = not any(i != self.group and box.intersects(QRect(*other))
                        for i, other in enumerate(desk.group_boxes))
        self.target = box if valid else None
        self.preview.display(self.preview.box(x, y, w, h), valid)

    def mouseReleaseEvent(self, event):
        if self.origin is None or event.button() != Qt.MouseButton.LeftButton:
            return
        self.origin = None
        if self.preview is None:
            if self.mode == "move":
                self.desktop.rename_group(self.group)
            return
        self.preview.hide()
        self.preview = None
        if self.target is not None:
            board = deepcopy(self.desktop.board)
            group = board["groups"][self.group]
            x, y, w, h = self.target.getRect()
            group.update(x=x, y=y)
            if "left" in self.edges or "right" in self.edges:
                group["width"] = w
            if "top" in self.edges or "bottom" in self.edges:
                group["height"] = h
            self.desktop.commit(board, moved_group=self.group if self.mode == "move" else None,
                                resized=self.mode != "move")


class GroupNameEdit(SettingsLineEdit):
    finished = Signal()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.finished.emit()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.setProperty("cancelled", True)
            self.clearFocus()
            event.accept()
            return
        super().keyPressEvent(event)


class _FadingTile(QWidget):
    def __init__(self, parent, pixmap):
        super().__init__(parent)
        self.pixmap = pixmap
        self.opacity = 1.0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setOpacity(self.opacity)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(self.rect(), self.pixmap)
        painter.end()


class _TileEffect(QGraphicsEffect):
    # 按中心缩放、整体不透明度、强调色边框进度
    REST = (1., 1., 0.)
    ZOOM = 1.06

    def __init__(self, widget, accent):
        super().__init__(widget)
        self.accent = accent
        self.state = self.REST
        widget.setGraphicsEffect(self)

    def boundingRectFor(self, rect):
        return rect.adjusted(-.04 * rect.width(), -.04 * rect.height(),
                             .04 * rect.width(), .04 * rect.height())

    def animate(self, target, duration=180, finish=None):
        start = self.state
        self.setEnabled(True)

        def frame(t):
            self.state = target if t >= 1 else tuple(a + (b - a) * t for a, b in zip(start, target))
            tile = self.parent()
            if isinstance(tile, Tile) and tile.subject_header is not None:
                header = tile.subject_header
                inset = (1 - self.state[0]) / 2
                header.move(tile.x() + round(tile.width() * inset),
                            tile.y() - tile.header_offset + round(tile.height() * inset))
            self.update()
            if t >= 1 and target == self.REST:
                self.setEnabled(False)

        tween(self, "_transition", 0, 1, duration, frame, finish, easing=QEasingCurve.Type.OutCubic)

    def draw(self, painter):
        tile = self.parent()
        if isinstance(tile, Tile) and tile.desktop.fade.isEnabled():
            # 页面淡入期间 Qt 嵌套图形效果无法可靠地获取子控件的源图
            active = tile.action and (tile.underMouse() or tile.hasFocus())
            pixmap = tile._tile_pixmap(tile.press, tile.hover, active)
        else:
            pixmap = self.sourcePixmap(Qt.CoordinateSystem.LogicalCoordinates, QPoint(),
                                       self.PixmapPadMode.NoPad)
        scale, opacity, _ = self.state
        rect = self.sourceBoundingRect()
        center = rect.center()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.translate(center)
        painter.scale(scale, scale)
        painter.translate(-center)
        painter.setOpacity(opacity * painter.opacity())
        painter.drawPixmap(rect.topLeft(), pixmap)
        if isinstance(tile, Tile) and tile.press:
            tile.apply_press(painter, tile.press)
        self.paint_border(painter, rect)
        painter.restore()

    def paint_border(self, painter, rect):
        level = self.state[2]
        if level:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setOpacity(painter.opacity() * level)
            painter.fillRect(rect, QColor(255, 255, 255, 45))
            inset = 1.5 * level
            pen = QPen(self.accent, 2 * inset)
            pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect.adjusted(inset, inset, -inset, -inset))


class _TileEditButtons(QWidget):
    def __init__(self, tile):
        super().__init__(tile.parentWidget())
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.tile = tile
        self.level = 0.
        self.buttons = {}
        # 扩展到磁贴外侧，绘制和触摸命中共用同一组圆形区域
        radius = 20
        box = tile.geometry()
        center = box.center()
        box.setSize(box.size() * _TileEffect.ZOOM)
        box.moveCenter(center)
        bounds = self.parentWidget().rect().adjusted(radius, radius, -radius, -radius)
        workspace = tile.path and _is_workspace_tile(tile.path)
        right = min(box.right(), bounds.right())
        top = max(bounds.top(), box.top())
        if workspace:
            left = max(bounds.left(), box.left())
            right = max(right, left + 2 * radius + 1)
            box.setRight(max(box.right(), right))
        self.setGeometry(box.adjusted(-radius, -radius, radius, radius))

        def button(x, y):
            rect = QRect(0, 0, radius * 2, radius * 2)
            rect.moveCenter(self.mapFromParent(QPoint(x, y)))
            return rect

        self.remove_icon = "\uE74D" if workspace else "\uE77A"
        self.buttons["remove_add" if tile.slot[1] == -1 else "remove"] = button(right, top)
        if workspace:
            self.buttons["move"] = button(left, top)
        self.buttons["more"] = button(right, min(bounds.bottom(), box.bottom()))

    def button_at(self, global_point):
        point = self.mapFromGlobal(global_point)
        for name, rect in self.buttons.items():
            delta = point - rect.center()
            if QPoint.dotProduct(delta, delta) <= (rect.width() // 2) ** 2:
                return name

    def set_level(self, level):
        self.level = level
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setOpacity(self.level)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(0, 0, 0, 48), 1))
        painter.setBrush(QColor("white"))
        for name, rect in self.buttons.items():
            painter.drawEllipse(rect.adjusted(1, 1, -1, -1))
            icon = {"remove": self.remove_icon, "remove_add": "\uE74D", "move": "\uE8DE"}.get(name, "\uE712")
            paint_icon(painter, rect, icon, QColor("#25252a"), 18)
        painter.end()


class Tile(QWidget):
    assets_ready = Signal(object)

    def __init__(self, parent, desktop, label, action=None, glyph=None):
        super().__init__(parent)
        self.desktop = desktop
        self.label = label
        self.action = action
        self.glyph = glyph
        self.selected = self.pressed = False
        self._effect = None
        self.icon = None
        self.icon_source = None
        self.assets_pending = False
        self._asset = self._asset_future = None
        self.tile_art = None
        self.tile_background = None
        self.tile_foreground = None
        self.custom_color = None
        self.translucent = False
        self.opacity = "clear"
        self.hide_label = False
        self.icon_size = None
        self.subject = None
        self.subject_header = None
        self._wipe_colors = self._fade_opacities = None
        self._style_progress = 1.
        self.assets_ready.connect(self._set_assets)
        self.slot = self.path = None
        self.hover = self.press = 0.
        self._press_rising = False
        self._touch_feedback = False
        self.lines = []
        self._content_revision = 0
        self.setAccessibleName(label)
        if action:
            self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            self.setCursor(Qt.CursorShape.PointingHandCursor)

    def load_assets(self, future):
        if self._asset_future is future:
            return
        self._asset_future = future
        self.assets_pending = self.icon is None and self.tile_art is None
        tile_ref = weakref.ref(self)

        def finished(result):
            tile = tile_ref()
            if tile is None:
                return
            try:
                tile.assets_ready.emit(result)
            except RuntimeError:
                pass

        future.add_done_callback(finished)

    def _set_assets(self, future):
        if future is not self._asset_future:
            return
        self._content_revision += 1
        self.assets_pending = False
        try:
            assets = future.result() if future else None
        except Exception:
            assets = None
        if isinstance(self.path, str) and (not isinstance(assets, QImage) or assets.isNull()):
            if self.desktop.application_icons.get(self.path) is future:
                self.desktop.application_icons.pop(self.path)
            if self.icon is None:
                self.icon = self.desktop.application_icon(self.path)
                self.update()
                QTimer.singleShot(500, self, self._retry_application_icon)
            return
        if assets is not None and (assets is self._asset or isinstance(assets, Path) and assets == self._asset):
            return
        if not assets and (self.icon or self.tile_art):
            return
        self._asset = assets
        if isinstance(assets, QImage):
            self.icon = QIcon(QPixmap.fromImage(assets))
            self.update()
            return
        self.tile_art = self.tile_background = self.tile_foreground = None
        if isinstance(assets, (ApplicationIcon, Path)):
            self.icon_source = assets.path if isinstance(assets, ApplicationIcon) else assets
            self.icon = QIcon(QPixmap.fromImage(assets.image)) if isinstance(assets, ApplicationIcon) else None
            self.update()
            return
        if not assets:
            self.update()
            return
        _, image, background, foreground = assets
        self.tile_art = QPixmap.fromImage(image)
        color = QColor(background)
        if color.isValid() and color.alpha():
            self.tile_background = color
        if foreground.lower() in ("light", "dark"):
            self.tile_foreground = QColor("white" if foreground.lower() == "light" else "black")
        self.update()

    def _retry_application_icon(self):
        if not self.desktop.closing and self.desktop._app_canvas is self.parentWidget():
            self.load_assets(self.desktop.application_icon_future(self.path))

    def enterEvent(self, event):
        if self.action:
            tween(self, "_hover", self.hover, 1, 110, self.set_hover)

    def leaveEvent(self, event):
        if self.action:
            tween(self, "_hover", self.hover, 0, 110, self.set_hover)

    def set_hover(self, value):
        self.hover = value
        self.update()

    def animate_tile(self, target, start=None, finish=None):
        if self._effect is None:
            self._effect = _TileEffect(self, self.desktop.accent)
        if start is not None:
            self._effect.state = start
        self._effect.animate(target, finish=finish)

    def exec_context_menu(self, menu, point):
        self.desktop._focus_tiles(self)
        try:
            return menu.exec_at(point)
        finally:
            if isValid(self):
                self.desktop._focus_tiles(self, restore=True)

    def set_press(self, value):
        self.press = value
        self.update()

    def finish_press_rise(self):
        self._press_rising = False
        if not self.pressed and not self._touch_feedback:
            tween(self, "_press", self.press, 0, 180, self.set_press)

    def touch_feedback(self, active):
        if self._touch_feedback == active:
            return
        self._touch_feedback = active
        if active:
            self.pressed = False
            self._press_rising = True
            tween(self, "_press", self.press, 1, 110, self.set_press,
                  self.finish_press_rise)
        elif not self.pressed and not self._press_rising:
            tween(self, "_press", self.press, 0, 180, self.set_press)

    def mousePressEvent(self, event):
        if self.desktop._touch_origin is not None:
            event.accept()
            return
        if self.action and event.button() == Qt.MouseButton.LeftButton:
            self.pressed = True
            self.origin = event.position().toPoint()
            if not self._touch_feedback:
                self._press_rising = True
                tween(self, "_press", self.press, 1, 110, self.set_press,
                      self.finish_press_rise)

    def mouseMoveEvent(self, event):
        if (self.pressed and self.slot is not None and
                (event.position().toPoint() - self.origin).manhattanLength() >= QApplication.startDragDistance()):
            self._start_drag()

    def _start_drag(self):
        self.desktop._stop_touch()
        self.desktop._scroller.stop()
        self.pressed = False
        self._press_rising = False
        tween(self, "_press", self.press, 0, 130, self.set_press)
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData("application/x-hwm-tile", b"tile")
        drag.setMimeData(mime)
        blank = QPixmap(1, 1)
        blank.fill(Qt.GlobalColor.transparent)
        drag.setPixmap(blank)
        self.desktop._begin_tile_drag(self)
        try:
            drag.exec(Qt.DropAction.MoveAction)
        finally:
            self.desktop._end_tile_drag()
            drag.deleteLater()

    def mouseReleaseEvent(self, event):
        if self.pressed:
            self.pressed = False
            if not self._press_rising:
                tween(self, "_press", self.press, 0, 180, self.set_press)
            if self.rect().contains(event.position().toPoint()):
                self.action()

    def keyPressEvent(self, event):
        if self.action and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Space, Qt.Key.Key_Enter):
            self.action()
        else:
            super().keyPressEvent(event)

    def prepare_subject(self, entries, width, scale=1., compact=False, *, info=False):
        self._content_revision += 1
        config = self.desktop.config
        self.lines.clear()
        self.subject_scale = scale
        self.subject_compact = compact
        self.subject_width = math.floor(width / scale)
        self.padding = 8 if compact else 16
        inner = self.subject_width - 2 * self.padding
        self.info = info
        if info:
            self.info_compact = compact
            y = self.padding
            for text, size, alignment in entries:
                face = font(size)
                if inline_html(text) is None:
                    flags = Qt.TextFlag.TextWrapAnywhere | INFO_ALIGNMENT[alignment]
                    height = QFontMetricsF(face).boundingRect(
                        QRect(0, 0, inner, 0).toRectF(), flags, text
                    ).height()
                    rect = QRect(self.padding, y, inner, math.ceil(height))
                    self.lines.append((rect, face, flags, text, None))
                else:
                    layout, height = _info_text_layout(text, face, inner, INFO_ALIGNMENT[alignment])
                    rect = QRect(self.padding, y, inner, math.ceil(height))
                    self.lines.append((rect, face, None, text, layout))
                y += rect.height() + self.padding // 2
            self.resize(width, math.ceil((y + self.padding // 2) * scale))
            return
        fonts = (font(22), font(17))
        self.right = config.get("assignment_alignment") == "right"
        self.percent = config["assignment_marker_size_percent"]
        self.columns = marker_widths(config, fonts, inner, len(entries))
        y = 7 if compact else 14
        self.row_count = 0
        for number, entry in numbered_assignments(entries):
            face = fonts[bool(entry.get("secondary"))]
            text = assignment_text(entry, config, number)
            layout = wrapped_assignment_lines(text[1], face, inner - sum(self.columns), self.right)
            self.lines.append((y + QFontMetricsF(face).ascent(), face, text, layout))
            rows, height = layout
            lines = sum(count for _, count in rows)
            self.row_count += lines
            y += lines * height + (3 if compact else 7)
        height = y + 5 if compact else y + 8
        self.resize(width, math.ceil(height * scale))

    def _drag_pixmap(self):
        return self._tile_pixmap(0., 0., False)

    def _tile_pixmap(self, press, hover, active, *, include_highlight=False):
        ratio = self.devicePixelRatioF()
        pixmap = QPixmap(self.size() * ratio)
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        self._paint_tile(painter, press, hover, active)
        if include_highlight and self._effect is not None:
            painter = QPainter(pixmap)
            self._effect.paint_border(painter, QRectF(self.rect()))
            painter.end()
        return pixmap

    def paintEvent(self, event):
        active = self.action and (self.underMouse() or self.hasFocus())
        painter = QPainter(self)
        cache = getattr(self.desktop, "_scroll_tiles", None)
        if (cache is not None and not self.glyph and not active and not self.press
                and not self.hover
                and self._wipe_colors is None and self._fade_opacities is None):
            # 只复用本次滑动中的静态内容，动态反馈仍按原路径绘制
            ratio = self.devicePixelRatioF()
            key = (self._content_revision, self.size(), ratio, self.label,
                   self.custom_color, self.translucent, self.opacity, self.desktop.ink)
            cached = cache.get(self)
            if cached is not None and cached[0] == key:
                painter.drawPixmap(0, 0, cached[1])
                return
            pixels = round(self.width() * ratio) * round(self.height() * ratio)
            if pixels <= SCROLL_CACHE_PIXELS:
                if cached is not None:
                    self.desktop._scroll_pixels_left += cache.pop(self)[2]
                while pixels > self.desktop._scroll_pixels_left:
                    self.desktop._scroll_pixels_left += cache.pop(next(iter(cache)))[2]
                pixmap = self._tile_pixmap(0., 0., False)
                cache[self] = (key, pixmap, pixels)
                self.desktop._scroll_pixels_left -= pixels
                painter.drawPixmap(0, 0, pixmap)
                return
        self._paint_tile(painter, self.press, self.hover, active)

    def animate_style(self, old_color, old_opacity):
        # 颜色过渡优先，播放期间沿用当前透明度
        if old_color != self.custom_color:
            self._wipe_colors = tuple(
                QColor(color) if color is not None else None
                for color in (old_color, self.custom_color)
            )
            self._fade_opacities = None
        elif old_opacity != self.opacity and self._wipe_colors is None:
            self._fade_opacities = old_opacity, self.opacity
        else:
            return

        def set_progress(value):
            self._style_progress = value
            self.update()

        def finish():
            self._wipe_colors = self._fade_opacities = None
            set_progress(1.)

        tween(self, "_style_animation", 0, 1, TILE_WIPE_DURATION, set_progress, finish,
              easing=TILE_WIPE_EASING)

    def _tile_background_colors(self, custom_color, press, hover, opacity=None, translucent=None):
        desk = self.desktop
        opacity = self.opacity if opacity is None else opacity
        translucent = self.translucent if translucent is None else translucent
        background = custom_color or self.tile_background
        fill = QColor("white" if not self.glyph and background is None else desk.ink)
        base = 0 if self.glyph else 38 if background is None else 26
        if not self.glyph and background is None and (not translucent or opacity != "clear"):
            base = TILE_OPACITY[opacity] if translucent else 255
        hover_alpha = max(base, 38)
        fill.setAlpha(min(255, round(base + (hover_alpha - base) * hover + (58 if self.glyph else 38) * press)))
        if background is not None:
            background = QColor(background)
            if translucent:
                background.setAlpha(round(TILE_OPACITY[opacity] + (255 - TILE_OPACITY[opacity]) * 0.115 * hover))
                fill.setAlpha(max(0, fill.alpha() - base))
        return background, fill

    def _wipe_gradient(self, first, second, progress):
        band = max(16, min(56, self.height() * .25))
        edge = self.height() + band / 2 - progress * (self.height() + band)
        gradient = QLinearGradient(0, edge - band / 2, 0, edge + band / 2)
        gradient.setColorAt(0, QColor(first) if first is not None else QColor(Qt.GlobalColor.transparent))
        gradient.setColorAt(1, QColor(second) if second is not None else QColor(Qt.GlobalColor.transparent))
        return gradient

    def _fade_gradient(self, first, second, progress):
        cx, cy = self.width() / 2, self.height() / 2
        radius = math.hypot(cx, cy)
        band = max(16, min(56, radius * .25))
        outer = max(.5, progress * (radius + band))
        inner = max(0, outer - band)
        old = QColor(first) if first is not None else QColor(Qt.GlobalColor.transparent)
        new = QColor(second) if second is not None else QColor(Qt.GlobalColor.transparent)
        start = new if inner > 0 else self._lerp_color(old, new, max(0, (outer - .5) / band))
        gradient = QRadialGradient(cx, cy, outer)
        gradient.setColorAt(0, start)
        if inner > 0:
            gradient.setColorAt(inner / outer, new)
        gradient.setColorAt(1, old)
        return gradient

    def _tile_ink(self, custom_color, opacity=None, translucent=None):
        desk = self.desktop
        opacity = self.opacity if opacity is None else opacity
        translucent = self.translucent if translucent is None else translucent
        background = custom_color or self.tile_background
        if self.action and not self.path:
            if not translucent and background is not None:
                return QColor("black" if background.lightness() > 145 else "white")
            return QColor(desk.ink)
        if self.action:
            if custom_color is not None and not translucent:
                return QColor("black" if custom_color.lightness() > 145 else "white")
            if self.tile_foreground is not None:
                return QColor(self.tile_foreground)
            return QColor(desk.ink)
        if custom_color is not None and not translucent:
            return QColor("black" if custom_color.lightness() > 145 else "white")
        if not self.glyph and background is None and opacity in ("dense", "opaque"):
            return QColor("black")
        return QColor(desk.ink)

    @staticmethod
    def _lerp_color(first, second, progress):
        return QColor(round(first.red() + (second.red() - first.red()) * progress),
                      round(first.green() + (second.green() - first.green()) * progress),
                      round(first.blue() + (second.blue() - first.blue()) * progress),
                      round(first.alpha() + (second.alpha() - first.alpha()) * progress))

    def apply_press(self, painter, press):
        if press and not self.glyph:
            painter.translate(self.width() * .025 * press, self.height() * .025 * press)
            painter.scale(1 - .05 * press, 1 - .05 * press)

    def _paint_tile(self, painter, press, hover, active):
        desk = self.desktop
        painter.setPen(desk.ink)
        self.apply_press(painter, press)
        background = self.custom_color or self.tile_background
        wiping = self._wipe_colors is not None
        if wiping or self._fade_opacities is not None:
            progress = self._style_progress
            if wiping:
                old_color, new_color = self._wipe_colors
                old_opacity = new_opacity = self.opacity
                gradient = self._wipe_gradient
            else:
                old_color = new_color = self.custom_color
                old_opacity, new_opacity = self._fade_opacities
                gradient = self._fade_gradient
            old_translucent, new_translucent = old_opacity != "opaque", new_opacity != "opaque"
            old_bg, old_fill = self._tile_background_colors(old_color, press, hover, old_opacity, old_translucent)
            new_bg, new_fill = self._tile_background_colors(new_color, press, hover, new_opacity, new_translucent)
            if old_bg is not None or new_bg is not None:
                painter.fillRect(self.rect(), gradient(old_bg, new_bg, progress))
            painter.fillRect(self.rect(), gradient(old_fill, new_fill, progress))
            old_ink = self._tile_ink(old_color, old_opacity, old_translucent)
            new_ink = self._tile_ink(new_color, new_opacity, new_translucent)
            painter.setPen(self._lerp_color(old_ink, new_ink, progress))
        else:
            background, fill = self._tile_background_colors(self.custom_color, press, hover)
            if background is not None:
                painter.fillRect(self.rect(), background)
            painter.fillRect(self.rect(), fill)
            if not self.glyph and background is None and self.opacity in ("dense", "opaque"):
                painter.setPen(QColor("black"))
        if (active and self.hasFocus()) or (not self.glyph and hover):
            painter.save()
            scale = self.devicePixelRatioF()
            border = QPen(desk.accent if self.hasFocus() else desk.ink, 0)
            border.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            painter.setPen(border)
            painter.setOpacity(painter.opacity() * (.8 if self.hasFocus() else .48 * hover))
            painter.drawRect(QRectF(0, 0, self.width() - 1 / scale, self.height() - 1 / scale))
            painter.restore()
        if self.glyph:
            if self in desk.buttons[1:3]:
                top = desk.buttons[0].y() + round(desk.sidebar.selection_position * self.height()) - self.y()
                painter.fillRect(0, top, 4, self.height(), desk.accent)
            if self.selected:
                if not active:
                    painter.setOpacity(.4)
            box = QRect(0, 0, self.height(), self.height())
            # 字形与 SVG 统一比重，与托盘选单的图标设计保持一致
            paint_icon(painter, box, self.glyph, painter.pen().color(), 16)
            face = font(15)
            face.setBold(self is desk.buttons[0])
            painter.setFont(face)
            if desk.sidebar.progress:
                draw_inline_text(painter, self.rect().adjusted(self.height(), 0, 0, 0),
                                 ALIGN.AlignLeft | ALIGN.AlignVCenter, self.label)
        elif self.action and not self.path:
            if not wiping and not self.translucent and background is not None:
                painter.setPen(QColor("black" if background.lightness() > 145 else "white"))
            painter.setFont(font(28, "Segoe UI Light"))
            if self.height() < 70:
                painter.drawText(self.rect(), ALIGN.AlignCenter, "+")
                painter.end()
                return
            painter.drawText(self.rect().adjusted(0, 0, 0, -12), ALIGN.AlignCenter, "+")
            painter.setFont(font(12))
            if not self.hide_label:
                draw_inline_text(painter, self.rect().adjusted(0, 0, 0, -6),
                                 ALIGN.AlignHCenter | ALIGN.AlignBottom, self.label)
        elif self.action:
            if self.tile_art is not None:
                side = min(self.width(), self.height())
                if self.icon_size in ICON_SIZES:
                    side = min(round(side * ICON_SIZES[self.icon_size]), side)
                artwork = self.tile_art.scaled(round(side * self.devicePixelRatioF()),
                                               round(side * self.devicePixelRatioF()),
                                               Qt.AspectRatioMode.KeepAspectRatio,
                                               Qt.TransformationMode.SmoothTransformation)
                artwork.setDevicePixelRatio(self.devicePixelRatioF())
                painter.drawPixmap(QPoint(round((self.width() - artwork.deviceIndependentSize().width()) / 2),
                                          round((self.height() - artwork.deviceIndependentSize().height()) / 2)), artwork)
            elif not self.assets_pending:
                if self.icon is None:
                    self.icon = desk.icons.icon(QFileInfo(str(self.icon_source or self.path)))
                    if self.icon.isNull() and self.icon_source:
                        self.icon = desk.icons.icon(QFileInfo(str(self.path)))
                    if self.icon.isNull():
                        self.icon = desk.icons.icon(QFileIconProvider.IconType.File)
                side = min(64 if self.height() > 150 else 36, self.width() // 2)
                if self.icon_size == "fill":
                    side = min(self.width(), self.height())
                elif self.icon_size in ICON_SIZES:
                    side = round(side * ICON_SIZES[self.icon_size])
                self.icon.paint(painter, (self.width() - side) // 2, (self.height() - side) // 2, side, side)
            if self.height() < 70:
                painter.end()
                return
            painter.setFont(font(12))
            if not self.hide_label:
                if not wiping:
                    if self.custom_color is not None and not self.translucent:
                        painter.setPen(QColor("black" if self.custom_color.lightness() > 145 else "white"))
                    elif self.tile_foreground is not None:
                        painter.setPen(self.tile_foreground)
                face = painter.font()
                metrics = painter.fontMetrics()
                width = self.width() - 16
                label = self.label
                if inline_html(label) is None:
                    if self.height() >= CELL * 2 - 4 and metrics.horizontalAdvance(label) > width:
                        split = max((i for i, char in enumerate(label) if char == " "
                                     and metrics.horizontalAdvance(label[:i]) <= width), default=0)
                        if split:
                            painter.drawText(8, self.height() - 6 - metrics.descent() - metrics.height(), label[:split])
                            label = label[split + 1:]
                    label = metrics.elidedText(label, Qt.TextElideMode.ElideRight, width)
                    painter.drawText(self.rect().adjusted(8, 0, -8, -6), ALIGN.AlignBottom, label)
                else:
                    _paint_tile_label(painter, QRectF(8, 0, width, self.height() - 7), label, face,
                                      2 if self.height() >= CELL * 2 - 4 else 1)
        elif self.lines:
            painter.scale(self.subject_scale, self.subject_scale)
            ink = painter.pen().color() if wiping else desk.ink
            if not wiping and self.custom_color is not None and not self.translucent:
                ink = QColor("black" if self.custom_color.lightness() > 145 else "white")
            painter.setPen(ink)
            if self.info:
                for rect, face, flags, text, layout in self.lines:
                    painter.setFont(face)
                    if layout is None:
                        painter.drawText(rect, flags, text)
                    else:
                        layout.draw(painter, QPointF(rect.left(), rect.top()))
                painter.end()
                return
            x = self.subject_width - self.padding if self.right else self.padding
            for baseline, face, text, layout in self.lines:
                draw_assignment_item(painter, x, baseline, text, face, self.right,
                                     self.subject_width - 2 * self.padding,
                                     self.columns, ink, self.percent, layout)
        painter.end()


class _WindowPos(ct.Structure):
    _fields_ = [
        ("hwnd", wt.HWND), ("after", wt.HWND),
        ("x", ct.c_int), ("y", ct.c_int), ("cx", ct.c_int), ("cy", ct.c_int),
        ("flags", wt.UINT),
    ]


class DesktopLayer:
    """Keep the board immediately above Explorer and the sidebar above the board."""

    FOREGROUND = 0x0003
    MINIMIZE_START = 0x0016
    MINIMIZE_END = 0x0017
    REORDER = 0x8004

    def __init__(self, desk):
        self.desk = desk
        user = ct.WinDLL("user32")
        self.shell = ct.WINFUNCTYPE(wt.HWND)(("GetShellWindow", user))
        self.foreground = ct.WINFUNCTYPE(wt.HWND)(("GetForegroundWindow", user))
        self.find = ct.WINFUNCTYPE(wt.HWND, wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR)(
            ("FindWindowExW", user))
        self.neighbor = ct.WINFUNCTYPE(wt.HWND, wt.HWND, wt.UINT)(("GetWindow", user))
        self.visible = ct.WINFUNCTYPE(wt.BOOL, wt.HWND)(("IsWindowVisible", user))
        self.iconic = ct.WINFUNCTYPE(wt.BOOL, wt.HWND)(("IsIconic", user))
        self.show = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, ct.c_int)(("ShowWindow", user))
        self.style = ct.WINFUNCTYPE(wt.LONG, wt.HWND, ct.c_int)(("GetWindowLongW", user))
        self.position = ct.WINFUNCTYPE(
            wt.BOOL, wt.HWND, wt.HWND, ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.UINT
        )(("SetWindowPos", user))
        # Out-of-context hooks run on the installing thread (Qt's GUI thread).
        # Coalesce bursts and leave the native callback before moving windows.
        self.pending = QTimer(desk)
        self.pending.setSingleShot(True)
        self.pending.timeout.connect(self.sync)
        self.settled = QTimer(desk)
        self.settled.setSingleShot(True)
        self.settled.timeout.connect(self.sync)
        self.fallback = QTimer(desk)
        self.fallback.timeout.connect(self.sync)
        callback = ct.WINFUNCTYPE(
            None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG, wt.LONG, wt.DWORD, wt.DWORD)
        self._callback = callback(self._on_event)
        install = ct.WINFUNCTYPE(
            wt.HANDLE, wt.DWORD, wt.DWORD, wt.HMODULE, callback, wt.DWORD, wt.DWORD, wt.DWORD
        )(("SetWinEventHook", user))
        self._unhook = ct.WINFUNCTYPE(wt.BOOL, wt.HANDLE)(("UnhookWinEvent", user))
        self.hooks = []
        for first, last, flags in (
            (self.FOREGROUND, self.FOREGROUND, 0),
            (self.MINIMIZE_START, self.MINIMIZE_END, 0),
            (self.REORDER, self.REORDER, 2),  # WINEVENT_SKIPOWNPROCESS
        ):
            handle = install(first, last, None, self._callback, 0, 0, flags)
            if handle:
                self.hooks.append(handle)
        self.fallback.start(3000 if len(self.hooks) == 3 else 200)
        QApplication.instance().aboutToQuit.connect(self.stop)

    def _on_event(self, hook, event, hwnd, object_id, child_id, thread, timestamp):
        if event == self.REORDER and (object_id or child_id):
            return
        self.schedule()

    def schedule(self):
        if not self.fallback.isActive():
            return
        if not self.pending.isActive():
            self.pending.start(0)
        # Explorer may finish raising the desktop after the first notification.
        self.settled.start(80)

    def stop(self):
        self.fallback.stop()
        self.pending.stop()
        self.settled.stop()
        while self.hooks:
            self._unhook(self.hooks.pop())

    def desktop_host(self):
        # Explorer may move the icon view between Progman and WorkerW on restart.
        shell = self.shell()
        if not shell:
            return None
        if self.find(shell, None, "SHELLDLL_DefView", None):
            return shell
        worker = None
        while worker := self.find(None, worker, "WorkerW", None):
            if self.visible(worker) and self.find(worker, None, "SHELLDLL_DefView", None):
                return worker
        return shell

    def sync(self):
        desk = self.desk
        if desk.closing or desk.isHidden():
            return
        host = self.desktop_host()
        if not host or not self.visible(host):
            return
        hwnd = int(desk.winId())
        if self.iconic(hwnd):
            self.show(hwnd, 4)  # SW_SHOWNOACTIVATE, also restores owned windows
        sidebar = int(desk.sidebar.winId())
        if self.iconic(sidebar) and not desk.sidebar.isHidden():
            self.show(sidebar, 4)

        # Show Desktop can raise Explorer without minimizing either tool window.
        # Walk down from Explorer so the usual bottom-of-stack case is cheap.
        below = set()
        current = self.neighbor(host, 2)  # GW_HWNDNEXT
        while current and current not in below:
            below.add(current)
            if current == hwnd:
                break
            current = self.neighbor(current, 2)
        # Qt enforces WindowStaysOnBottomHint in WM_WINDOWPOSCHANGING, pushing
        # the board back under Explorer while the sidebar stays visible.
        # Skip that message only for this repair, keeping normal activation intact.
        SWP_NOSENDCHANGING = 0x0400
        # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_NOOWNERZORDER
        flags = 0x0013 | 0x0200 | SWP_NOSENDCHANGING
        # Undo Show Desktop can restore application windows between the board
        # and Explorer. Anchor to Explorer's predecessor in either direction.
        after = self.neighbor(host, 3)  # GW_HWNDPREV
        if after == sidebar:
            after = self.neighbor(sidebar, 3)
        if hwnd in below and self.foreground() not in (hwnd, sidebar):
            # tween applies its initial value synchronously, before Explorer
            # exposes the board. Never restart a fade or interrupt startup/exit.
            animation = getattr(desk, "_window", None)
            if animation is None or animation.state() == QVariantAnimation.State.Stopped:
                update = desk.set_desktop_opacity if sidebar in below else desk.setWindowOpacity
                tween(desk, "_window", 0, 1, 400, update, easing=QEasingCurve.Type.OutCubic)
        if after != hwnd:
            if after and self.style(after, -20) & 0x0008:  # WS_EX_TOPMOST
                after = None  # HWND_TOP, never inherit topmost status
            self.position(hwnd, after, 0, 0, 0, 0, flags)
        # The separately shown sidebar can be above another application even
        # when the board is already above Explorer. Keep it directly above the
        # board so both surfaces remain behind the same foreground windows.
        if not desk.sidebar.isHidden():
            after = self.neighbor(hwnd, 3)  # GW_HWNDPREV
            if after != sidebar:
                if after and self.style(after, -20) & 0x0008:
                    after = None
                self.position(sidebar, after, 0, 0, 0, 0, flags)


class DesktopScroll(AssignmentScroll):
    max_alpha = alpha = 1.
    fading = False
    generation = 0

    def __init__(self, desktop):
        self.desktop = desktop
        self.timer = QTimer(desktop)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.tick)

    def stop(self):
        self.timer.stop()
        self.generation += 1
        self.callback = None
        if self.fading:
            self.fading = False
            self.alpha = 1.
            self.desktop.fade.setEnabled(False)

    def restart(self):
        self.stop()
        board = self.desktop
        canvas = board.scroll.widget()
        if board.apps or not board.isVisible() or canvas is None or canvas.height() <= board.height():
            return
        self.config = board.config
        self.block_height = canvas.height()
        self.loop_start = self.block_height - board.height()
        self.schedule(100, self.auto_scroll)

    def height(self):
        return self.desktop.height()

    def schedule(self, delay, callback, *args):
        self.callback = callback, args
        self.timer.start(delay)

    def tick(self):
        board = self.desktop
        if (board._scroll_tiles is not None or board._touch_origin is not None
                or QApplication.activePopupWidget() or QApplication.mouseButtons()
                or board.scroll.verticalScrollBar().isSliderDown()):
            self.restart()
            return
        callback, args = self.callback
        if callback == self.auto_scroll:
            self.offset = board.scroll.verticalScrollBar().value()
        callback(*args)

    def update(self):
        board = self.desktop
        board.scroll.verticalScrollBar().setValue(round(self.offset))
        if self.alpha < 1.:
            self.fading = True
            board.fade.setOpacity(self.alpha)
            board.fade.setEnabled(True)
        elif self.fading:
            self.fading = False
            board.fade.setEnabled(False)


class Desktop(PopupHost, QWidget):
    property_ready = Signal(object)
    transfer_checked = Signal(object)
    transfer_done = Signal(object)
    shutdown = Signal()
    config_changed = Signal()
    assignments_changed = Signal()

    def __init__(self, config):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnBottomHint)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, True)
        self.wallpaper = Wallpaper(self)
        self.setWindowTitle(TITLE)
        self.config = config
        self.window_rules = WindowRules(notify=ask_window_elevation)
        self.window_check = QTimer(self)
        self.window_check.timeout.connect(self.window_rules.sync)
        QApplication.instance().aboutToQuit.connect(self.stop_window_rules)
        self.dark, color = dashboard_colors(config)
        self.accent = QColor(color)
        self._scale = 1.0
        self._input_guard = InputGuard(self)
        self.ink = QColor("#ffffff" if self.dark else "#151515")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAcceptDrops(True)
        self.closing = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.icons = QFileIconProvider()
        self.expanded = self.apps = False
        self._touch_tile = None
        self._page_swipe_delta = 0.
        self._page_swipe_direction = 0
        self._touch_origin = None
        self._dragging_tile = None
        self._drag_ghost = None
        self._drop_highlight = None
        self._pending_transfer = self._running_transfer = None
        self._transfer_popup = None
        self._touch_ghost = None
        self._touch_edit = None
        self._touch_button = None
        self._touch_hold = QTimer(self)
        self._touch_hold.setSingleShot(True)
        self._touch_hold.setTimerType(Qt.TimerType.PreciseTimer)
        self._touch_hold.timeout.connect(self._edit_touch_tile)
        self._last_tile_touch = None
        self._last_page_switch = 0.
        self.board = None
        self.grid_view_enabled = False
        self._app_canvas = self._app_layout = None
        self.application_icons = {}
        self.subject_file = TILES_FILE.with_name("subject_tiles.json")
        try:
            self.subject_styles = json.loads(self.subject_file.read_text(encoding="utf-8-sig"))
            if not isinstance(self.subject_styles, dict):
                self.subject_styles = None
        except FileNotFoundError:
            self.subject_styles = {}
        except (OSError, ValueError):
            self.subject_styles = None
        self.data = []
        self._checked_at = None
        self._check_at = None
        self._assignments = []
        self.sections = []
        self.error = ""
        self.stamp = None
        self.archive_path = None
        self.archive_time = ""
        self.scroll = QScrollArea(self)
        self.scroll.verticalScrollBar().valueChanged.connect(self._position_info)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet(
            "QScrollArea {background: transparent}"
            "QScrollBar:vertical {width: 10px; background: transparent; margin: 0}"
            "QScrollBar::handle:vertical {background: rgba(128,128,128,150); min-height: 30px}"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {height: 0}"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {background: transparent}"
        )
        self.scroll.viewport().setAutoFillBackground(False)
        self._scroll_tiles = None
        self._scroll_canvas = None
        # 触点移动直接驱动滚动条，QScroller 只负责松手后的短距离滑行
        self.scroll.viewport().setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents)
        self._scroller = enable_touch_scrolling(self.scroll, grab_gesture=False)
        self._scroller.stateChanged.connect(self._scroll_state_changed)
        self._watch_scrollbar()
        self.fade = QGraphicsOpacityEffect(self.scroll)
        self.fade.setOpacity(1)
        self.fade.setEnabled(False)
        self.scroll.setGraphicsEffect(self.fade)
        self.assignment_scroll = DesktopScroll(self)
        self.sidebar = Sidebar(self)
        self.desktop_layer = DesktopLayer(self) if QApplication.platformName() == "windows" else None
        QApplication.instance().installEventFilter(self)
        self.buttons = [
            Tile(self.sidebar, self, label, action, glyph)
            for label, glyph, action in (
                ("开始", "\ue700", self.toggle_menu),
                ("作业", "\ueca5", lambda: self.change_page(False)),
                ("应用", "\ue8fd", lambda: self.change_page(True)),
            )
        ]
        self.buttons.extend(self._sidebar_tile(item) for item in config["desktop_sidebar_items"])
        self.shutdown.connect(self.stop, Qt.ConnectionType.QueuedConnection)
        self.property_ready.connect(self._show_application_properties, Qt.ConnectionType.QueuedConnection)
        self.transfer_checked.connect(self._finish_transfer_check, Qt.ConnectionType.QueuedConnection)
        self.transfer_done.connect(self._finish_transfer, Qt.ConnectionType.QueuedConnection)
        self.config_changed.connect(self.reload_config, Qt.ConnectionType.QueuedConnection)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._tick)
        self.assignments_changed.connect(self._active_changed, Qt.ConnectionType.QueuedConnection)
        self.file_watcher = QFileSystemWatcher(self)
        self.directory_timer = QTimer(self)
        self.directory_timer.setSingleShot(True)
        self.directory_timer.setInterval(100)
        self.directory_timer.timeout.connect(self.refresh)
        self.file_watcher.directoryChanged.connect(self._directory_changed)
        self.refresh()
        QTimer.singleShot(0, self._prepare_apps)

    def _prepare_apps(self):
        if self.closing or self.apps:
            return
        if self.board is None:
            try:
                self.board = read_board(TILES_FILE)
            except (OSError, ValueError):
                return
        self._application_canvas(self.buttons[0].height())

    def application_icon_future(self, target):
        if target not in self.application_icons:
            self.application_icons[target] = TILE_ASSET_WORKERS.submit(application_image, target)
        return self.application_icons[target]

    def _application_canvas(self, left):
        layout = (self.width(), self.height(), left, self.dark, self.accent.name(), id(self.board))
        if self._app_layout != layout:
            if self._app_canvas is not None and self._app_canvas is not self.scroll.widget():
                self._app_canvas.deleteLater()
            self._app_canvas = self._build_canvas(left, True)
            self._app_layout = layout
            tiles = self._app_canvas.findChildren(Tile)
            self._app_tiles = [tile for tile in tiles if isinstance(tile.path, Path)]
            self._registered_tiles = [tile for tile in tiles if isinstance(tile.path, str)]
            pinned = {tile.path for tile in self._registered_tiles}
            for target in self.application_icons.keys() - pinned:
                del self.application_icons[target]
            for tile in self._app_tiles:
                previous = TILE_ASSET_CACHE.pending.get(tile.path)
                if previous and previous.done():
                    tile.load_assets(previous)
        for tile in self._registered_tiles:
            tile.load_assets(self.application_icon_future(tile.path))
        futures = TILE_ASSET_CACHE.request([tile.path for tile in self._app_tiles])
        for tile in self._app_tiles:
            tile.load_assets(futures[tile.path])
        return self._app_canvas

    def _tick(self):
        self.refresh(check_source=False)

    def _active_changed(self):
        if self.archive_path is None:
            self.refresh()

    def _directory_changed(self, _directory):
        # Coalesce temporary file creation and rename from external editors.
        if not self.directory_timer.isActive():
            self.directory_timer.start()

    def _watch_directory(self, source):
        directory = str(source.parent)
        watched = self.file_watcher.directories()
        for name in watched:
            if name != directory:
                self.file_watcher.removePath(name)
        if directory not in watched and not self.file_watcher.addPath(directory):
            # Retry only while the directory is missing or monitoring is unavailable.
            self.directory_timer.start(1000)
        else:
            self.directory_timer.setInterval(100)

    def _sidebar_tile(self, item):
        kind = item.get("type")
        path = None
        if kind == "exit":
            label, glyph = "退出", "\ue7e8"
            action = lambda: self._desktop_exit(tile, item)
        elif kind == "dashboard":
            label, glyph, action = "仪表盘", dashboard_icon_spec(), self.open_dashboard
        elif kind == "dashboard_page":
            route = item.get("page", "")
            label, glyph = self._registered_page_card(route)
            if label is None:
                label = self._dashboard_route_label(route)
            glyph = glyph or "\ue8a5"
            action = lambda route=route: self.open_dashboard_page(route)
        elif kind == "explorer":
            label, glyph, action = "文件资源管理器", "\uec50", self.open_explorer
        elif kind in ("file", "directory"):
            path = Path(item.get("path", ""))
            label = path.name or str(path)
            glyph = "\ue8b7" if kind == "directory" else "\ue7c3"
            action = lambda path=path, kind=kind: self.open_sidebar_location(path, kind)
        else:
            return None
        tile = Tile(self.sidebar, self, label, action, glyph)
        if kind == "exit":
            _, enabled = desktop_exit_preferences(item)
            if len(enabled) > 1:
                QTimer.singleShot(0, tile, lambda: self._prepare_exit_menu(tile, enabled, item))
        if path is not None:
            tile.path = path
        return tile

    def _desktop_exit(self, tile, item):
        _, enabled = desktop_exit_preferences(item)
        if len(enabled) == 1 and not desktop_exit_needs_confirmation(item, self.config, enabled[0]):
            self._run_exit_action(enabled[0])
            return
        menu = self._prepare_exit_menu(tile, enabled, item)
        menu.popup_above(tile, align_left=True)

    def _prepare_exit_menu(self, tile, enabled, item):
        needs_confirmation = lambda key: desktop_exit_needs_confirmation(item, self.config, key)
        menu_state = (tuple(enabled), tuple(needs_confirmation(key) for key in enabled))
        menu = getattr(tile, "_exit_menu", None)
        if menu is not None and getattr(tile, "_exit_menu_state", None) == menu_state:
            return menu
        if menu is not None:
            menu.deleteLater()
        menu = AnimatedActionMenu.for_dashboard(tile)
        tile._exit_menu = menu
        tile._exit_menu_state = menu_state
        icons = {"close": "\uE8BB", "exit": "\uE7E8", "restart": "\uE777",
                 "shutdown": "\uE7E8", "reboot": "\uE777", "hibernate": "\uE708"}
        for key in enabled:
            if needs_confirmation(key):
                target = menu
                if len(enabled) > 1:
                    target = AnimatedActionMenu.for_dashboard(menu)
                    target.setTitle(DESKTOP_EXIT_ACTIONS[key])
                    _menu_icon(menu.addMenu(target), icons[key])
                label = "确认" + DESKTOP_EXIT_ACTIONS[key]
            else:
                target = menu
                label = DESKTOP_EXIT_ACTIONS[key]
            populate_dashboard_action_menu(target, [{
                "label": label, "icon": icons[key],
                "callback": lambda key=key: self._run_exit_action(key),
            }])
        menu.adjustSize()
        return menu

    def _run_exit_action(self, key):
        if key == "close":
            self.close()
        elif key in ("exit", "restart"):
            if not request_main_action(key):
                show_windows_notification(f"无法请求{DESKTOP_EXIT_ACTIONS[key]}", "桌面")
        elif key in ("shutdown", "reboot", "hibernate"):
            executable = Path(os.environ["SystemRoot"]) / "System32" / "shutdown.exe"
            try:
                subprocess.run(
                    [str(executable), "/h"] if key == "hibernate" else
                    [str(executable), "/s" if key == "shutdown" else "/r", "/t", "0"],
                    creationflags=subprocess.CREATE_NO_WINDOW, check=True,
                )
            except (OSError, subprocess.CalledProcessError):
                show_windows_notification(f"无法执行{DESKTOP_EXIT_ACTIONS[key]}", "桌面")

    def _registered_page_card(self, route):
        application_dir = Path(CONFIG_FILE).parent.parent
        for page_id, title, glyph in registered_page_card_details(
            self.config, application_dir
        ):
            if page_id == route:
                return title, glyph
        return None, None

    def _dashboard_route_label(self, route):
        title, _glyph = self._registered_page_card(route)
        if title is not None:
            return title
        return fallback_route_label(route)

    def open_explorer(self):
        try:
            subprocess.Popen(["explorer.exe"])
        except OSError:
            show_windows_notification("无法打开文件资源管理器", "桌面")
            return
        if self.expanded:
            self.toggle_menu()

    def open_sidebar_location(self, path, kind):
        try:
            if not (path.is_dir() if kind == "directory" else path.is_file()):
                raise FileNotFoundError(path)
            arguments = ["explorer.exe"]
            if kind == "file":
                arguments.append("/select,")
            subprocess.Popen([*arguments, str(path.resolve())])
        except OSError:
            show_windows_notification(f"无法打开 {path.name}", "桌面")
            return
        if self.expanded:
            self.toggle_menu()

    def open_dashboard_page(self, route):
        if self.expanded:
            self.toggle_menu()
        if not route:
            self.open_dashboard()
            return
        try:
            request_file = CONFIG_FILE.with_name("dashboard_page_request.json")
            temporary = request_file.with_suffix(".tmp")
            temporary.write_text(
                json.dumps({"page": route, "time": time.time()}),
                encoding="utf-8",
            )
            os.replace(temporary, request_file)
            request_main_action("dashboard_page")
        except (OSError, ValueError):
            show_windows_notification("无法打开仪表盘页面", "桌面")

    def apply_window_rules(self):
        self.stop_window_rules()
        if not self.closing and self.config.get("desktop_hide_windows") is True:
            self.window_rules.configure(self.config.get("desktop_window_rules"))
            if self.window_rules.rules:
                self.window_rules.sync()
                self.window_check.start(2000)

    def stop_window_rules(self):
        self.window_check.stop()
        self.window_rules.stop()

    def reload_config(self):
        self.refresh(reload_config=True, check_source=False)

    def _assignment_sections(self, now, changed):
        # Clock ticks must not postpone the next schedule check. Recheck on clock rollback.
        if (changed or self.error or self._checked_at is None or now < self._checked_at
                or (self._check_at is not None and now >= self._check_at)):
            evaluation = ScheduleEvaluation(now)
            sections = format_assignment(self.data, self.config, now=now, include_subject_id=True,
                                         evaluation=evaluation)
            _, delay = schedule_snapshot(self.data, now, evaluation=evaluation)
            self._check_at = now + timedelta(milliseconds=delay) if delay is not None else None
            self._assignments = sections
        self._checked_at = now
        delay = None if self._check_at is None else math.ceil((self._check_at - now).total_seconds() * 1000)
        return self._assignments, delay

    def refresh(self, *_args, reload_config=False, check_source=True):
        acrylic_enabled = bool(self.config.get("dashboard_full_acrylic", True))
        try:
            source = self.archive_path or ASSIGNMENTS
            stamp = self.stamp
            if check_source:
                self._watch_directory(source)
                try:
                    info = source.stat()
                    stamp = (str(source), info.st_mtime_ns, info.st_ino, info.st_size)
                except FileNotFoundError:
                    stamp = (str(source), 0)
            changed = stamp != self.stamp or reload_config
            if reload_config:
                previous = self.config
                self.config = _load_desktop_config(previous)
                refresh_touch_scrolling(self.config)
                if any(previous.get(k) != self.config.get(k)
                       for k in ("desktop_hide_windows", "desktop_window_rules")):
                    self.apply_window_rules()
            if stamp != self.stamp:
                if self.archive_path:
                    raw = _read_json_archive(source)
                    self.data = [{subject: items} for subject, items in raw.items()]
                else:
                    self.data = load_assignment_data(source, config=self.config) if stamp[1] else []
                self.archive_time = backup_modified_time(source, info=info) if stamp[1] else ""
                self.stamp = stamp
            now = datetime.now()
            sections, delay = self._assignment_sections(now, changed)
            lines = info_lines(self.config, self.archive_time, now)
            if lines:
                sections = [("", lines, INFO_TILE), *sections]
                clock = self.config["desktop_info_items"]["clock"]
                if clock["enabled"] and "%value%" in clock["format"]:
                    seconds = 1 if "%ss%" in clock["value_format"] else 60 - now.second
                    tick = seconds * 1000 - now.microsecond // 1000
                    delay = tick if delay is None else min(delay, tick)
            if delay is None:
                self.timer.stop()
            else:
                self.timer.start(delay)
            error = ""
        except (ValueError, OSError, TypeError):
            self.archive_time = ""
            sections, error, changed = [], "无法读取作业", True
        if self.sidebar.progress and acrylic_enabled != bool(self.config.get("dashboard_full_acrylic", True)):
            self.sidebar.apply_acrylic()
            self.sidebar.update()
        previous = self.sections
        content_changed = sections != previous or error != self.error
        self.sections, self.error = sections, error
        # A clock tick normally needs only a repaint of the information tile.
        if (not changed and content_changed and not self.apps and previous and sections
                and previous[0][2] == sections[0][2] == INFO_TILE
                and previous[1:] == sections[1:]):
            tile = self.scroll.widget().findChild(Tile, "desktopInfoTile")
            if tile is not None:
                height = tile.height()
                tile.prepare_subject(sections[0][1], tile.width(), tile.subject_scale,
                                     tile.info_compact, info=True)
                if tile.height() == height:
                    tile.update()
                    return
        if changed or (content_changed and not self.apps):
            self.arrange()

    def toggle_menu(self):
        self.expanded = not self.expanded
        self.sidebar.slide(self.expanded)

    def _watch_scrollbar(self):
        # 鼠标拖动、滚轮和翻页键不会触发 QScroller 的状态信号
        bar = self.scroll.verticalScrollBar()
        self._scroll_idle = QTimer(self)
        self._scroll_idle.setSingleShot(True)
        self._scroll_idle.setInterval(150)
        self._scroll_idle.timeout.connect(self._finish_bar_scroll)
        bar.sliderPressed.connect(self._begin_bar_scroll)
        bar.sliderReleased.connect(self._finish_bar_scroll)
        bar.actionTriggered.connect(self._begin_bar_scroll)
        bar.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents)
        self._bar_touch = None
        self._touch_frame = QTimer(self)
        self._touch_frame.setSingleShot(True)
        self._touch_frame.setTimerType(Qt.TimerType.PreciseTimer)
        self._touch_frame.timeout.connect(self._flush_touch_position)

    def _begin_touch_frames(self, bar):
        self._touch_frame.stop()
        self._touch_target = bar.value()
        self._next_touch_frame = 0.
        rate = self.screen().refreshRate() or 60.
        self._touch_interval = 1. / rate

    def _queue_touch_position(self, bar, value):
        # 每次输入都更新目标位置，每帧只移动一次透明画布
        self._touch_target = max(bar.minimum(), min(bar.maximum(), value))
        delay = round((self._next_touch_frame - time.monotonic()) * 1000)
        if delay <= 0:
            self._flush_touch_position()
        elif not self._touch_frame.isActive():
            self._touch_frame.start(delay)

    def _flush_touch_position(self):
        self._touch_frame.stop()
        self._next_touch_frame = time.monotonic() + self._touch_interval
        bar = self.scroll.verticalScrollBar()
        if self._bar_touch is not None:
            bar.setSliderPosition(self._touch_target)
        else:
            bar.setValue(self._touch_target)

    def _scrollbar_touch(self, bar, event):
        kind = event.type()
        points = event.points()
        if kind == QEvent.Type.TouchBegin:
            if len(points) != 1 or self._touch_origin is not None or bar.isSliderDown():
                return False
            option = QStyleOptionSlider()
            bar.initStyleOption(option)
            style = bar.style()
            control = QStyle.ComplexControl.CC_ScrollBar
            handle = style.subControlRect(control, option, QStyle.SubControl.SC_ScrollBarSlider, bar)
            groove = style.subControlRect(control, option, QStyle.SubControl.SC_ScrollBarGroove, bar)
            span = groove.height() - handle.height()
            if span <= 0 or not handle.contains(points[0].position().toPoint()):
                return False
            self._scroller.stop()
            self._begin_touch_frames(bar)
            scale = (bar.maximum() - bar.minimum()) / span
            self._bar_touch = (points[0].globalPosition().y(), bar.value(),
                               -scale if option.upsideDown else scale)
            bar.setSliderDown(True)
            return True
        if self._bar_touch is None:
            return False
        if kind == QEvent.Type.TouchCancel or len(points) != 1:
            self._stop_touch()
            return True
        start, value, scale = self._bar_touch
        self._queue_touch_position(bar, value + round((points[0].globalPosition().y() - start) * scale))
        if kind == QEvent.Type.TouchEnd:
            self._flush_touch_position()
            self._stop_touch()
        return True

    def _begin_bar_scroll(self):
        if self._dragging_tile is not None:
            return
        self._scroll_state_changed(QScroller.State.Dragging)
        if self.scroll.verticalScrollBar().isSliderDown():
            self._scroll_idle.stop()
        else:
            self._scroll_idle.start()

    def _finish_bar_scroll(self):
        if (self._touch_origin is None and not self.scroll.verticalScrollBar().isSliderDown()
                and self._scroller.state() == QScroller.State.Inactive):
            self._scroll_state_changed(QScroller.State.Inactive)

    def _scroll_state_changed(self, state):
        if state == QScroller.State.Inactive:
            self.assignment_scroll.restart()
        else:
            self.assignment_scroll.stop()
        if state in (QScroller.State.Dragging, QScroller.State.Scrolling):
            if self._scroll_tiles is None:
                self._scroll_tiles = {}
                self._scroll_pixels_left = SCROLL_CACHE_PIXELS
                # Qt 移动透明画布时会重绘整个矩形，滑动期间排除右侧空白
                canvas = self.scroll.widget()
                if canvas is not None:
                    width = canvas.childrenRect().right() + 1
                    if 0 < width < canvas.width():
                        self._scroll_canvas = (canvas, canvas.width())
                        canvas.resize(width, canvas.height())
        else:
            self._scroll_tiles = None
            if self._scroll_canvas is not None:
                canvas, width = self._scroll_canvas
                self._scroll_canvas = None
                if isValid(canvas):
                    canvas.resize(width, canvas.height())

    def _edit_touch_tile(self):
        tile = self._touch_tile
        if (self._touch_edit is None and tile is not None and isValid(tile)
                and tile.slot is not None and tile.parentWidget() is self.scroll.widget()):
            tile.touch_feedback(False)
            self._focus_tiles(tile)
            self._touch_edit = _TileEditButtons(tile)
            tween(self._touch_edit, "_transition", 0, 1, 160, self._touch_edit.set_level)
            self._touch_edit.show()
            self._touch_edit.raise_()

    def _finish_touch_edit(self):
        edit = self._touch_edit
        self._touch_edit = None
        if edit is not None and isValid(edit):
            if self._dragging_tile is None:
                self._focus_tiles(edit.tile, restore=True)
            tween(edit, "_transition", edit.level, 0, 140, edit.set_level, edit.deleteLater)

    def _stop_touch(self, *, keep_cache=False):
        self._touch_hold.stop()
        self._touch_button = None
        if self._touch_ghost is not None:
            self._touch_ghost = None
            self._end_tile_drag()
            if self._touch_edit is not None:
                edit = self._touch_edit
                tween(edit, "_transition", edit.level, 1, 160, edit.set_level)
                self._touch_edit.raise_()
        self._touch_frame.stop()
        if self._bar_touch is not None:
            self._bar_touch = None
            self.scroll.verticalScrollBar().setSliderDown(False)
        tile = self._touch_tile
        self._touch_tile = self._touch_origin = None
        self._page_swipe_delta = 0.
        self._page_swipe_direction = 0
        if not keep_cache:
            self._scroll_state_changed(QScroller.State.Inactive)
        if tile is not None and isValid(tile):
            tile.touch_feedback(False)

    def _viewport_touch(self, event):
        kind = event.type()
        points = event.points()
        if (kind == QEvent.Type.TouchCancel or len(points) != 1
                or (self._dragging_tile is not None and self._touch_ghost is None)):
            self._stop_touch()
            return True
        point = points[0].globalPosition()
        now = event.timestamp()
        bar = self.scroll.verticalScrollBar()
        if kind == QEvent.Type.TouchBegin:
            if self._bar_touch is not None:
                return True
            self._stop_touch()
            self._last_tile_touch = None
            moving = self._scroller.state() != QScroller.State.Inactive
            self._scroller.stop()
            viewport = self.scroll.viewport()
            target = viewport.childAt(viewport.mapFromGlobal(point.toPoint()))
            # 首次点到其他磁贴只取消编辑，仍允许从该位置开始滚动
            editing = self._touch_edit is not None
            if editing:
                self._touch_button = self._touch_edit.button_at(point.toPoint())
                if self._touch_button:
                    target = self._touch_edit.tile
                elif target is not self._touch_edit.tile:
                    self._finish_touch_edit()
                    target = None
            elif isinstance(target, (GroupHeader, GroupNameEdit)) or self.expanded:
                return False
            self._touch_origin = self._touch_last = point
            self._begin_touch_frames(bar)
            self._touch_started = self._touch_time = now
            self._touch_velocity = self._touch_remainder = 0.
            self._touch_scrolling = False
            if (not moving or self._touch_button) and isinstance(target, Tile) and target.action:
                self._touch_tile = target
                if not editing:
                    target.touch_feedback(True)
                    if target.slot is not None:
                        self._touch_hold.start(QApplication.styleHints().mousePressAndHoldInterval())
            return True
        if self._touch_origin is None:
            return True
        tile = self._touch_tile
        if tile is not None and not isValid(tile):
            self._stop_touch()
            return True
        if tile and tile.slot is not None and kind == QEvent.Type.TouchEnd:
            self._last_tile_touch = (time.monotonic(), self._touch_origin.toPoint(), point.toPoint())
        if self._touch_button:
            if kind == QEvent.Type.TouchEnd:
                edit, button = self._touch_edit, self._touch_button
                self._stop_touch()
                if edit and edit.button_at(point.toPoint()) == button:
                    if button == "move":
                        path = str(tile.path)
                        if _is_workspace_tile(path) and self._file_tile_at(tile.slot, path) is not None:
                            self._finish_touch_edit()
                            self._request_file_tile("移动", tile.slot, path)
                    elif button == "remove":
                        item = self.board["groups"][tile.slot[0]]["tiles"][tile.slot[1]]
                        if _is_workspace_tile(item["path"]):
                            self._finish_touch_edit()
                            self._request_file_tile("删除", tile.slot, item["path"])
                        else:
                            self._unpin_tile(tile.slot)
                    elif button == "remove_add":
                        self._remove_add_tile(tile.slot[0])
                    else:
                        # 先让 Qt 完成 TouchEnd 分发，再进入菜单的嵌套事件循环
                        anchor = self.mapFromGlobal(point.toPoint())

                        def open_more():
                            if self._touch_edit is edit and self._touch_origin is None:
                                self.tile_menu(anchor, touch_tile=edit.tile)

                        QTimer.singleShot(0, edit, open_more)
            return True
        if self._touch_ghost is not None:
            self._update_touch_drag(point, kind == QEvent.Type.TouchEnd)
            return True
        elapsed = now - self._touch_time
        if not self._touch_scrolling:
            distance = (point - self._touch_origin).manhattanLength()
            held = now - self._touch_started
            if held >= QApplication.styleHints().mousePressAndHoldInterval():
                self._edit_touch_tile()
            if distance < QApplication.startDragDistance():
                if kind == QEvent.Type.TouchEnd:
                    self._stop_touch()
                    if (tile and self._touch_edit is None
                            and (tile.slot is None
                                 or held < QApplication.styleHints().mousePressAndHoldInterval() / 2)
                            and tile.rect().contains(tile.mapFromGlobal(point.toPoint()))):
                        QTimer.singleShot(0, tile, tile.action)
                return True
            self._touch_hold.stop()
            if tile and self._touch_edit is not None and kind == QEvent.Type.TouchUpdate:
                edit = self._touch_edit
                tween(edit, "_transition", edit.level, 0, 140, edit.set_level)
                tile.origin = tile.mapFromGlobal(self._touch_origin.toPoint())
                # Keep touch capture and logical tile dimensions outside native QDrag.
                tile.touch_feedback(False)
                self._begin_tile_drag(tile, point.toPoint())
                self._touch_ghost = self._drag_ghost
                self._update_touch_drag(point)
                return True
            if tile:
                tile.touch_feedback(False)
                self._touch_tile = None
            self._touch_scrolling = True
            self._scroll_state_changed(QScroller.State.Dragging)

        # 使用全局坐标，画布移动不会反向影响下一次触点位移
        delta = self._touch_last.y() - point.y()
        if delta:
            self._touch_last = point
            self._touch_time = now
            speed = delta / max(1, elapsed)
            self._touch_velocity = (speed if elapsed > 80 or speed * self._touch_velocity <= 0
                                    else .6 * self._touch_velocity + .4 * speed)
            total = self._touch_remainder + delta
            step = round(total)
            self._touch_remainder = total - step
            self._track_page_swipe(delta, self._touch_target)
            if self._touch_origin is None:
                return True
            self._queue_touch_position(bar, self._touch_target + step)
        if kind == QEvent.Type.TouchEnd:
            self._flush_touch_position()
            velocity = self._touch_velocity if now - self._touch_time < 50 else 0.
            # 速度单位为逻辑像素/毫秒，尾程与仪表盘共用同一套惯性参数
            tail = kinetic_scroll_tail(
                velocity, self._scroll_pixels_per_meter(), self.config
            )
            if tail is not None:
                travel, duration = tail
                if velocity < 0:
                    travel = -travel
                target = max(bar.minimum(), min(bar.maximum(), bar.value() + round(travel)))
                if target != bar.value():
                    self._scroller.scrollTo(QPointF(0, target), round(duration))
            self._stop_touch(keep_cache=self._scroller.state() == QScroller.State.Scrolling)
        return True

    def _tile_touch_event(self, watched, event):
        # Windows may deliver the long-press menu before or after TouchEnd.
        viewport = self.scroll.viewport()
        if not isinstance(watched, QWidget) or not (watched is viewport or viewport.isAncestorOf(watched)):
            return False
        menu = event.type() == QEvent.Type.ContextMenu
        if menu and event.reason() == event.Reason.Keyboard:
            return False
        tile = self._touch_tile
        if tile is not None and tile.slot is not None:
            if menu or event.button() == Qt.MouseButton.RightButton:
                self._edit_touch_tile()
                return True
            return event.source() != Qt.MouseEventSource.MouseEventNotSynthesized
        if self._last_tile_touch is None:
            return False
        ended, start, end = self._last_tile_touch
        if (time.monotonic() - ended) * 1000 > QApplication.doubleClickInterval():
            self._last_tile_touch = None
            return False
        if not menu and event.source() == Qt.MouseEventSource.MouseEventNotSynthesized:
            self._last_tile_touch = None
            return False
        point = event.globalPos() if menu else event.globalPosition().toPoint()
        return any((point - pos).manhattanLength() <= QApplication.startDragDistance() for pos in (start, end))

    def eventFilter(self, watched, event):
        event_type = event.type()
        if event_type not in DESKTOP_INPUT_EVENTS:
            return super().eventFilter(watched, event)
        if event_type in (QEvent.Type.ContextMenu, QEvent.Type.MouseButtonPress):
            if self._tile_touch_event(watched, event):
                event.accept()
                return True
            if (self._touch_edit is not None and isinstance(watched, QWidget)
                    and watched.window() in (self, self.sidebar)):
                self._finish_touch_edit()
        elif event_type != QEvent.Type.Wheel:
            if (event_type == QEvent.Type.TouchBegin and self._touch_edit is not None
                    and isinstance(watched, QWidget) and watched.window() in (self, self.sidebar)
                    and watched is not self.scroll.viewport()
                    and not self.scroll.viewport().isAncestorOf(watched)):
                self._finish_touch_edit()
            if ((watched is self.scroll.viewport() and self._viewport_touch(event))
                    or (watched is self.scroll.verticalScrollBar()
                        and self._scrollbar_touch(watched, event))):
                event.accept()
                return True
        if (event_type == QEvent.Type.Wheel and self._touch_origin is None
                and self._dragging_tile is None and isinstance(watched, QWidget)
                and watched.window() is self):
            self._track_page_swipe(wheel_swipe_delta(event, self.scroll.height()))
        if (self.expanded and self.isVisible()
                and event_type == QEvent.Type.MouseButtonPress
                and isinstance(watched, QWidget) and watched.window() is self
                and not self.sidebar.rect().contains(
                    self.sidebar.mapFromGlobal(event.globalPosition().toPoint()))):
            self.toggle_menu()
        return super().eventFilter(watched, event)

    def _scroll_pixels_per_meter(self):
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return 0.
        return screen.physicalDotsPerInch() / 0.0254

    def _track_page_swipe(self, delta, position=None):
        """在滚动边界累计同方向越界输入，超过物理距离阈值后切换页面"""
        if delta == 0 or self.expanded or not self.isVisible():
            return
        direction = 1 if delta > 0 else -1
        bar = self.scroll.verticalScrollBar()
        if position is None:
            position = bar.value()
        at_edge = (position >= bar.maximum() if direction > 0
                   else position <= bar.minimum())
        if not at_edge:
            self._page_swipe_delta = 0.
            self._page_swipe_direction = 0
            return
        if self._page_swipe_direction != direction:
            self._page_swipe_direction = direction
            self._page_swipe_delta = 0.
        self._page_swipe_delta += abs(delta)
        threshold = page_swipe_threshold(
            self.screen() or QApplication.primaryScreen(), self.scroll.height())
        if self._page_swipe_delta < threshold:
            return
        self._page_swipe_delta = 0.
        self._page_swipe_direction = 0
        if time.monotonic() - self._last_page_switch < PAGE_SWIPE_COOLDOWN:
            return
        scroller = QScroller.scroller(self.scroll.viewport())
        if scroller.state() != QScroller.State.Inactive:
            scroller.stop()
        self.change_page(not self.apps)

    def change_page(self, apps):
        if self.expanded:
            self.toggle_menu()
        if apps == self.apps and (not apps or self.board):
            return
        self._cancel_transfer(self._pending_transfer)
        self._stop_touch()
        self._finish_touch_edit()
        self._scroller.stop()
        self.apps = apps
        self._page_swipe_delta = 0.
        self._page_swipe_direction = 0
        self._last_page_switch = time.monotonic()
        def move_indicator(value):
            self.sidebar.selection_position = value
            for button in self.buttons[1:3]:
                button.update()

        tween(self.sidebar, "_selection", self.sidebar.selection_position,
              2 if apps else 1, 260, move_indicator, easing=QEasingCurve.Type.OutCubic)
        if apps and self.board is None:
            try:
                self.board = read_board(TILES_FILE)
            except (OSError, ValueError):
                self.board = None
        self.arrange()
        self.scroll.verticalScrollBar().setValue(0)
        tween(self, "_page", 0, 1, 260, self.page_frame,
              easing=QEasingCurve.Type.OutCubic)

    def page_frame(self, value):
        self.fade.setEnabled(value < 1.)
        self.fade.setOpacity(value)
        self.scroll.move(self.scroll.x(), round(self.scroll.height() * 0.04 * (1 - value)))

    def open_dashboard(self):
        if self.expanded:
            self.toggle_menu()
        if not request_main_action("dashboard"):
            from dashboard.constants import WINDOW_TITLE
            activate_window(WINDOW_TITLE, timeout=.1)

    def launch(self, path):
        try:
            os.startfile(path)
        except OSError:
            label = "应用" if isinstance(path, str) else path.stem
            show_windows_notification(f"无法打开 {label}", "桌面")

    def _tile_styles(self):
        canvas = self.scroll.widget()
        styles = {}
        if canvas is None:
            return styles
        for tile in canvas.findChildren(Tile):
            key = tile.slot if self.apps else tile.subject
            if key is not None:
                styles[key] = tile.custom_color, tile.opacity
        return styles

    def _animate_tile_styles(self, before):
        if not before:
            return
        canvas = self.scroll.widget()
        for tile in canvas.findChildren(Tile):
            key = tile.slot if self.apps else tile.subject
            if key in before:
                tile.animate_style(*before[key])

    def _canvas_geometries(self):
        canvas = self.scroll.widget()
        if canvas is None:
            return {}
        geometries = {tile.slot: tile.geometry() for tile in canvas.findChildren(Tile)
                      if tile.slot is not None}
        for handle in canvas.findChildren(GroupHeader):
            geometries[("header", handle.group, handle.mode)] = handle.geometry()
        return geometries

    def _animate_geometries(self, before):
        canvas = self.scroll.widget()
        if canvas is None:
            return
        widgets = [(tile.slot, tile) for tile in canvas.findChildren(Tile)
                   if tile.slot is not None and tile.slot in before]
        widgets += [(("header", handle.group, handle.mode), handle)
                    for handle in canvas.findChildren(GroupHeader)
                    if ("header", handle.group, handle.mode) in before]
        for key, widget in widgets:
            start, end = before[key], widget.geometry()
            if start == end:
                continue
            tween(widget, "_resize", 0, 1, TILE_RESIZE_DURATION,
                  lambda t, item=widget, a=start, b=end: item.setGeometry(
                      QRect(round(a.x() + (b.x() - a.x()) * t),
                            round(a.y() + (b.y() - a.y()) * t),
                            round(a.width() + (b.width() - a.width()) * t),
                            round(a.height() + (b.height() - a.height()) * t))),
                  easing=TILE_MOVE_EASING)

    def commit(self, board, *, moves=(), removed=None, restored=None, moved_group=None, resized=False,
               added=()):
        group_layout(board["groups"], self.grid_count)
        try:
            save_board(TILES_FILE, board)
        except OSError as error:
            show_windows_notification(f"无法保存磁贴布局：{error}", "桌面")
            return
        if not self.apps:
            # 后台文件操作可能在切回作业页后完成，下次显示应用页时重建磁贴
            self.board = board
            self._app_layout = None
            return
        self._finish_touch_edit()
        before_styles = self._tile_styles() if not moves else {}
        before_geometries = self._canvas_geometries() if resized else {}
        origins = {}
        snapshot = None
        group_origin = None
        if moved_group is not None:
            old_canvas = self.scroll.widget()
            header = self.group_headers[moved_group]
            group_origin = old_canvas.mapTo(self, header.pos())
        if moves or removed is not None:
            tiles = {tile.slot: tile for tile in self.scroll.widget().findChildren(Tile)}
            origins = {end: tiles[start].mapTo(self, QPoint()) for start, end in moves}
            if removed is not None:
                tile = tiles[removed]
                active = tile.action and (tile.underMouse() or tile.hasFocus())
                snapshot = (tile._tile_pixmap(tile.press, tile.hover, active, include_highlight=True),
                            tile.mapTo(self, QPoint()))
        states = {}
        moved_states = {}
        destinations = dict(moves)
        for tile in self.scroll.widget().findChildren(Tile):
            if tile._effect is not None and tile._effect.isEnabled():
                if tile.slot in destinations:
                    moved_states[destinations[tile.slot]] = tile._effect.state
                else:
                    states[tile.path or tile.slot] = tile._effect.state
        added_slots = set()
        for group, item in added:
            try:
                index = board["groups"][group]["tiles"].index(item)
            except ValueError:
                continue
            added_slots.add((group, index))
        self.board = board
        self.arrange()
        # 移动后同一槽位可能属于另一块磁贴，不能沿用该槽位的旧样式
        self._animate_tile_styles(before_styles)
        if resized:
            self._animate_geometries(before_geometries)
        canvas = self.scroll.widget()
        if added_slots:
            for tile in canvas.findChildren(Tile):
                if tile.slot in added_slots:
                    tile.animate_tile(_TileEffect.REST, start=(.6, 0., 0.))
        if group_origin is not None:
            header = self.group_headers[moved_group]
            offset = canvas.mapFrom(self, group_origin) - header.pos()
            if not offset.isNull():
                for widget in canvas.children():
                    belongs = (isinstance(widget, GroupHeader) and widget.group == moved_group
                               or isinstance(widget, Tile) and widget.slot is not None
                               and widget.slot[0] == moved_group)
                    if belongs:
                        end = widget.pos()
                        start = end + offset
                        tween(widget, "_group_move", 0, 1, TILE_MOVE_DURATION,
                              lambda t, item=widget, a=start, b=end: item.move(a + (b - a) * t),
                              easing=TILE_MOVE_EASING)
        if states or moved_states:
            for tile in canvas.findChildren(Tile):
                state = moved_states.get(tile.slot, states.get(tile.path or tile.slot))
                if state is not None:
                    tile.animate_tile(_TileEffect.REST, state)
        if origins:
            for tile in canvas.findChildren(Tile):
                if tile.slot in origins:
                    start = canvas.mapFrom(self, origins[tile.slot])
                    end = tile.pos()
                    tile.raise_()
                    tween(tile, "_move", 0, 1, TILE_MOVE_DURATION,
                          lambda t, widget=tile, a=start, b=end: widget.move(a + (b - a) * t),
                          easing=TILE_MOVE_EASING)
        if snapshot:
            pixmap, origin = snapshot
            ghost = _FadingTile(canvas, pixmap)
            rect = QRect(canvas.mapFrom(self, origin), pixmap.deviceIndependentSize().toSize())

            def shrink(t):
                dx, dy = round(rect.width() * t * .35), round(rect.height() * t * .35)
                ghost.setGeometry(rect.adjusted(dx, dy, -dx, -dy))
                ghost.opacity = 1 - t
                ghost.update()

            tween(ghost, "_shrink", 0, 1, 160, shrink, ghost.deleteLater,
                  easing=QEasingCurve.Type.InCubic)
            ghost.show()
        if restored is not None:
            tile = next((widget for widget in canvas.findChildren(Tile)
                         if widget.slot == restored), None)
            if tile is not None:
                pixmap = tile._tile_pixmap(0., 0., False)
                rect = QRect(tile.pos(), tile.size())
                ghost = _FadingTile(canvas, pixmap)
                tile.hide()

                def grow(t):
                    inset = 1 - t
                    dx, dy = round(rect.width() * inset * .35), round(rect.height() * inset * .35)
                    ghost.setGeometry(rect.adjusted(dx, dy, -dx, -dy))
                    ghost.opacity = t
                    ghost.update()

                def finish_grow():
                    if isValid(tile):
                        tile.show()
                    ghost.deleteLater()

                tween(ghost, "_grow", 0, 1, 160, grow, finish_grow,
                      easing=QEasingCurve.Type.OutCubic)
                ghost.show()
                ghost.raise_()

    def pin(self, group, paths, position=None, *, from_add=False, application_names=None, nearby=False):
        board = deepcopy(self.board)
        section = board["groups"][group]
        items = section["tiles"]
        template = section.get("add_tile") or {"size": "medium"}
        style = {key: template[key] for key in ("size", "color", "opacity", "hide_label", "icon_size") if key in template}
        existing = {item["path"] if is_application(item["path"]) else Path(item["path"]) for item in items}
        added = []
        for path in paths:
            if path in existing:
                continue
            if application_names and path in application_names and is_application(path):
                added.append({"path": path, "name": application_names[path], **style})
                existing.add(path)
            elif supported(path) and (path.is_file() or path.is_dir()):
                is_folder = path.is_dir()
                name = path.stem if path.suffix.lower() in (".exe", ".lnk") and not is_folder else path.name
                added.append({"path": str(path), "name": name,
                              **({"type": "folder"} if is_folder else {}), **style})
                existing.add(path)
        if added:
            if from_add and section.get("add_tile") is not False:
                tiles = group_tiles(section)
                columns = self.group_boxes[group][2]
                x, y = grid_positions(tiles, columns)[-1]
                add_tile = section["add_tile"]
                add_tile.pop("x", None)
                add_tile.pop("y", None)
                for item in added:
                    item.update(x=x, y=y)
                    items.append(item)
                    positions = grid_positions(group_tiles(section), columns, item)
                    x, y = positions[len(items) - 1]
                    item.update(x=x, y=y)
                    x += SIZES[item["size"]][0]
                    y += x // columns
                    x %= columns
                add_tile.update(x=x, y=y)
                positions = grid_positions(group_tiles(section), columns, add_tile)
                add_tile["x"], add_tile["y"] = positions[-1]
                self.commit(board, moves=[((group, -1), (group, -1))],
                            added=[(group, item) for item in added])
                return
            if position is not None and nearby:
                columns = self.group_boxes[group][2]
                rows = self.group_boxes[group][3] - 1
                for item in added:
                    tiles = group_tiles(section)
                    positions = grid_positions(tiles, columns)
                    occupied = [(x, y, *SIZES[tile["size"]])
                                for tile, (x, y) in zip(tiles, positions)]
                    size = SIZES[item["size"]]
                    target = nearby_free_position(position, size, (columns, rows), occupied)
                    if target is not None:
                        item.update(x=target[0], y=target[1])
                    items.append(item)
                    if target is None:
                        x, y = grid_positions(group_tiles(section), columns)[len(items) - 1]
                        item.update(x=x, y=y)
            else:
                items.extend(added)
                if position is not None:
                    self.place_dropped_tile(section, group, added[0], position)
            self.commit(board, added=[(group, item) for item in added])

    def choose(self, group, *, from_add=False, position=None):
        files, _ = QFileDialog.getOpenFileNames(self, "固定到桌面", "", "所有文件 (*)",
                                                options=QFileDialog.Option.DontResolveSymlinks)
        if files:
            self.pin(group, map(Path, files), position, from_add=from_add, nearby=position is not None)

    def choose_folder(self, group, *, from_add=False, position=None):
        folder = QFileDialog.getExistingDirectory(self, "固定文件夹到桌面")
        if folder:
            self.pin(group, [Path(folder)], position, from_add=from_add, nearby=position is not None)

    def _show_application_properties(self, future):
        if self.closing:
            return
        try:
            target = future.result()
            if target.get("packaged"):
                os.startfile("ms-settings:appsfeatures")
            elif not target.get("path"):
                show_windows_notification("未找到应用对应的快捷方式或程序文件", "桌面")
            elif not ct.windll.shell32.SHObjectProperties(None, 2, target["path"], None):
                raise OSError
        except (OSError, ValueError, subprocess.SubprocessError):
            show_windows_notification("无法打开应用的属性", "桌面")

    def application_icon(self, target):
        image = application_image(target, 0)
        if image.isNull():
            return self.icons.icon(QFileIconProvider.IconType.File)
        return QIcon(QPixmap.fromImage(image))

    def choose_application(self, group, *, from_add=False, position=None):
        try:
            applications = registered_applications()
        except (OSError, ValueError, subprocess.SubprocessError):
            show_windows_notification("无法读取 Windows 应用列表", "桌面")
            return
        if not applications:
            show_windows_notification("没有找到已注册的应用", "桌面")
            return
        pinned = {item["path"] for item in self.board["groups"][group]["tiles"]}
        sections = {key: [] for key in "ABCDEFGHIJKLMNOPQRSTUVWXYZ#"}
        for identifier, name in sorted(applications.items(), key=lambda pair: pair[1].casefold()):
            first = name.lstrip()[:1]
            if first.isascii() and first.isalpha():
                initial = first.upper()
            else:
                phonetic = lazy_pinyin(first, style=Style.FIRST_LETTER, errors=lambda value: list(value))
                initial = phonetic[0].upper() if phonetic else "#"
                if len(initial) != 1 or initial not in sections:
                    initial = "#"
            sections.get(initial, sections["#"]).append((APPS_FOLDER + identifier, name))

        search = SettingsLineEdit("")
        search.setPlaceholderText("搜索应用")
        entries = [{"type": "item", "control": search, "full_width": True}]
        selected = {}
        groups = []
        pending = []

        def accept():
            if selected:
                self.pin(group, selected.keys(), position, from_add=from_add,
                         application_names=selected, nearby=position is not None)
                self.close_popup_page()

        confirm = {"label": "固定", "color": self.accent, "callback": accept, "enabled": False}

        def toggle(button, target, name):
            if button.isChecked():
                selected[target] = name
            else:
                selected.pop(target, None)
            button.setColor(self.accent if button.isChecked() else button.property("originalColor"))
            confirm["button"].setEnabled(bool(selected))

        for letter, apps in sections.items():
            if not apps:
                continue
            host = _ActionFlowHost(alignment=ALIGN.AlignLeft)
            entry = {"type": "item", "label": letter, "control": host, "full_width": True}
            entries.append(entry)
            buttons = []
            groups.append((entry, buttons))
            for target, name in apps:
                button = DashboardColorButton(name, parent=host)
                button.setFixedWidth(248)
                button.setText(button.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, 204))
                button.setCheckable(True)
                button.setProperty("originalColor", button.color())
                if target in pinned:
                    button.setChecked(True)
                    button.setEnabled(False)
                    button.setColor(self.accent)
                button.clicked.connect(lambda checked=False, b=button, t=target, n=name: toggle(b, t, n))
                host.flow.addWidget(button)
                buttons.append((name.casefold(), button))
                pending.append((target, button))

        def filter_apps(text):
            query = text.strip()
            for entry, buttons in groups:
                for name, button in buttons:
                    button.setVisible(matches_query(query, name))
                entry["row"].setVisible(any(matches_query(query, name) for name, _ in buttons))

        entries.append({"type": "actions", "footer": True, "buttons": [
            {"label": "取消", "callback": self.close_popup_page}, confirm,
        ]})
        self.show_top_level_popup("选择应用", fullscreen=True, width=1100, height=820, entries=entries)
        search.textChanged.connect(filter_apps)
        search.setFocus()

        # Yield to the popup between Shell icon requests.
        pending.reverse()
        timer = QTimer(search)

        def load_icon():
            target, button = pending.pop()
            button.setIcon(self.application_icon(target))
            if not pending:
                timer.stop()

        timer.timeout.connect(load_icon)
        timer.start(1)

    def choose_tile_target(self, group, tile):
        menu = AnimatedActionMenu.for_dashboard(tile)
        files = _menu_icon(menu.addAction("文件"), "\uE7C3")
        folder = _menu_icon(menu.addAction("文件夹"), "\uE8B7")
        application = _menu_icon(menu.addAction("应用"), "\uECAA")
        selected = menu.exec_at(tile.mapToGlobal(tile.rect().bottomLeft()))
        menu.deleteLater()
        if selected == files:
            self.choose(group, from_add=True)
        elif selected == folder:
            self.choose_folder(group, from_add=True)
        elif selected == application:
            self.choose_application(group, from_add=True)

    def move_tile(self, source, target, position=None, *, preview=False):
        if source == target and position is None:
            return
        board = deepcopy(self.board)
        groups = board["groups"]
        section = groups[target[0]]
        if target[1] is not None and source != target:
            return self._exchange_tiles(board, source, target, preview)
        if source[1] == -1:
            if source[0] != target[0]:
                return
            item = section["add_tile"]
        else:
            item = groups[source[0]]["tiles"].pop(source[1])
            items = section["tiles"]
            items.append(item)
        if position is None:
            item.pop("x", None)
            item.pop("y", None)
        else:
            self.place_dropped_tile(section, target[0], item, position)
        if preview:
            self.preview_tile(board, target[0], item)
        else:
            destination = (target[0], -1 if source[1] == -1 else len(section["tiles"]) - 1)
            self.commit(board, moves=[(source, destination)])
        return True

    def _exchange_tiles(self, board, source, target, preview):
        groups = board["groups"]
        a, i = source
        b, j = target
        first, second = group_tiles(groups[a])[i], group_tiles(groups[b])[j]
        positions = {g: grid_positions(group_tiles(groups[g]), self.group_boxes[g][2])
                     for g in {a, b}}
        x1, y1 = positions[a][i]
        x2, y2 = positions[b][j]
        first.update(x=x2, y=y2)
        second.update(x=x1, y=y1)
        if a != b:
            groups[a]["tiles"][i], groups[b]["tiles"][j] = second, first
        else:
            positions[a][i], positions[a][j] = positions[a][j], positions[a][i]
        valid = all(grid_positions(group_tiles(groups[g]), self.group_boxes[g][2]) == expected
                    for g, expected in positions.items())
        if preview:
            def box(group, x, y, item):
                left, top, width, _ = self.group_boxes[group]
                w, h = SIZES[item["size"]]
                return self.grid_preview.box(left + x, top + 1 + y, min(width, w), h)

            self.grid_preview.display(box(b, x2, y2, first), valid, exchange=box(a, x1, y1, second))
        elif valid:
            moves = [(source, target), (target, source)] if a != b else [(source, source), (target, target)]
            self.commit(board, moves=moves)
        return valid

    def place_dropped_tile(self, section, group, item, position):
        left, top, width, height = self.group_boxes[group]
        x, y = position
        dx = min(left, max(0, -x))
        dy = min(top, max(0, -y))
        if dx:
            left -= dx
            width += dx
            section.update(x=left, width=width)
        if dy:
            section.update(y=top - dy, height=height + dy)
        if dx or dy:
            # Offset existing tiles to keep them in place when the group origin moves.
            for other in group_tiles(section):
                if other is not item and "x" in other and "y" in other:
                    other["x"] += dx
                    other["y"] += dy
        x, y = max(0, x + dx), max(0, y + dy)
        columns = min(self.grid_count - left, max(width, x + SIZES[item["size"]][0]))
        item.update(x=x, y=y)
        layout_group(section, columns * CELL - 4, item)

    def preview_tile(self, board, group, item):
        boxes = group_layout(board["groups"], self.grid_count)
        x, y, width, _ = boxes[group]
        w, h = SIZES[item["size"]]
        rect = self.grid_preview.box(x + item["x"], y + 1 + item["y"], min(w, width), h)
        self.grid_preview.display(rect, boxes=boxes)

    def name_dialog(self, title, on_selected, value=""):
        field = SettingsLineEdit(value)

        def accept():
            name = field.text().strip()
            if name:
                on_selected(name)
                self.close_popup_page()

        confirm = {"label": "确定", "color": self.accent, "callback": accept,
                   "enabled": bool(value.strip())}
        self.show_top_level_popup(title, fullscreen=True, width=480, height=300, entries=[
            {"type": "item", "label": "名称", "control": field, "full_width": True},
            {"type": "actions", "footer": True, "buttons": [
                {"label": "取消", "callback": self.close_popup_page}, confirm,
            ]},
        ])
        field.textChanged.connect(lambda text: confirm["button"].setEnabled(bool(text.strip())))
        field.returnPressed.connect(accept)
        field.setFocus()
        field.selectAll()

    def rename_file_dialog(self, item, board):
        path = Path(item["path"])
        field = SettingsLineEdit(path.name)
        switch = SettingsSwitch(show_state_text=False)
        switch.setChecked(True)

        def accept():
            name = field.text().strip()
            if not name:
                return
            target = path.with_name(name)
            if name != path.name:
                try:
                    if target.exists() and target != path:
                        raise FileExistsError(name)
                    path.rename(target)
                except OSError as error:
                    show_windows_notification(f"无法重命名 {path.name}：{error}", "桌面")
                    return
                item["path"] = str(target)
            if switch.isChecked():
                item["name"] = target.stem if target.suffix.lower() in (".exe", ".lnk") else target.name
            self.commit(board)
            self.close_popup_page()

        confirm = {"label": "确定", "color": self.accent, "callback": accept, "enabled": True}
        self.show_top_level_popup("重命名", fullscreen=True, width=480, height=360, entries=[
            {"type": "item", "label": "名称", "control": field, "full_width": True},
            {"type": "item", "label": "同时重命名磁贴", "control": switch},
            {"type": "actions", "footer": True, "buttons": [
                {"label": "取消", "callback": self.close_popup_page}, confirm,
            ]},
        ])
        field.textChanged.connect(lambda text: confirm["button"].setEnabled(bool(text.strip())))
        field.returnPressed.connect(accept)
        field.setFocus()
        field.selectAll()

    def choose_tile_color(self, initial, on_selected):
        self.show_top_level_popup(
            "选择磁贴颜色", fullscreen=True, width=680, height=640,
            custom_content=ColorPicker(self, initial, on_selected),
        )

    def rename_group(self, group):
        header = self.group_headers.get(group)
        if header is None or not self.board:
            return
        field = GroupNameEdit(self.board["groups"][group]["name"], header.parentWidget())
        field.setGeometry(header.geometry())
        header.hide()
        field.show()
        field.setFocus()
        field.selectAll()

        def finish():
            name = field.text().strip()
            cancelled = field.property("cancelled")
            field.hide()
            field.deleteLater()
            header.show()
            if not cancelled and name and name != self.board["groups"][group]["name"]:
                board = deepcopy(self.board)
                board["groups"][group]["name"] = name
                self.commit(board)

        field.finished.connect(finish)
        field.returnPressed.connect(field.clearFocus)

    def slot_at(self, point):
        canvas = self.scroll.widget()
        local = canvas.mapFrom(self, point)
        target = canvas.childAt(local)
        if isinstance(target, Tile) and target.slot:
            return target.slot
        for rect, group in self.group_rects:
            if rect.adjusted(0, -CELL, 4, 4).contains(local):
                return group, None
        def distance(entry):
            rect, _ = entry
            dx = max(rect.left() - local.x(), local.x() - rect.right(), 0)
            dy = max(rect.top() - CELL - local.y(), local.y() - rect.bottom(), 0)
            return dx * dx + dy * dy
        return min(self.group_rects, key=distance)[1], None

    def drop_position(self, point, group, offset):
        local = self.scroll.widget().mapFrom(self, point) - offset
        rect = self.group_rects[group][0]
        unit = CELL
        return (round((local.x() - rect.x()) / unit),
                round((local.y() - rect.y()) / unit))

    def subject_style(self, subject):
        style = (self.subject_styles or {}).get(subject)
        if not isinstance(style, dict):
            style = {}
        color = QColor(style["color"]) if isinstance(style.get("color"), str) else QColor()
        return color if color.isValid() else None, _tile_opacity(style)

    def subject_menu(self, subject, point, tile=None):
        if self.subject_styles is None:
            self.assignment_menu(point, subject=subject if subject != INFO_TILE else None, tile=tile)
            return
        color, opacity = self.subject_style(subject)
        menu = AnimatedActionMenu.for_dashboard(self)
        edit = _menu_icon(menu.addAction("在编辑中打开"), "\uE70F") if subject != INFO_TILE else None
        if edit:
            menu.addSeparator()
        opacity_actions = _opacity_menu(menu, opacity)
        choose = _menu_icon(menu.addAction("颜色"), "\uE790")
        clear = _menu_icon(menu.addAction("清除颜色"), "\uE75C") if color is not None else None
        selected = tile.exec_context_menu(menu, point) if tile is not None else menu.exec_at(point)
        menu.deleteLater()
        if edit is not None and selected == edit:
            self.open_dashboard_page("hwm:assignment/subject:" + subject)
            return
        if selected in opacity_actions:
            opacity = opacity_actions[selected]
        elif selected == choose:
            return self.choose_tile_color(
                color or _default_tile_color(self.dark, opacity, self.ink),
                lambda chosen: self._save_subject_style(subject, chosen, opacity),
            )
        elif clear is not None and selected == clear:
            color = None
        else:
            return
        self._save_subject_style(subject, color, opacity)

    def _save_subject_style(self, subject, color, opacity):
        styles = deepcopy(self.subject_styles)
        if not isinstance(styles.get(subject), dict):
            styles[subject] = {}
        styles[subject].pop("color", None)
        styles[subject].pop("opacity", None)
        if color is not None:
            styles[subject]["color"] = color.name()
        if opacity != "clear":
            styles[subject]["opacity"] = opacity
        try:
            save_board(self.subject_file, styles)
        except OSError as error:
            show_windows_notification(f"无法保存磁贴样式：{error}", "桌面")
            return
        self.subject_styles = styles
        before_styles = self._tile_styles() if not self.apps else {}
        self.arrange()
        self._animate_tile_styles(before_styles)

    def _add_archive_menu(self, menu):
        submenu = AnimatedActionMenu.for_dashboard(menu)
        submenu.setTitle("浏览作业档案")
        menu.addMenu(submenu)
        current = submenu.addAction("当前作业")
        actions = {current: None}
        if self.archive_path is None:
            _menu_icon(current, "\uE73E")
        try:
            paths = list_backups(APPLICATION_DIR, "assignment")
            for path in paths:
                action = submenu.addAction(f"{backup_display_name(path)}  {backup_modified_time(path)}")
                if path == self.archive_path:
                    _menu_icon(action, "\uE73E")
                actions[action] = path
        except OSError:
            unavailable = submenu.addAction("无法读取作业档案")
            unavailable.setEnabled(False)
        return actions

    def _select_archive(self, path):
        self.archive_path = path
        self.stamp = None
        self.refresh()

    def assignment_menu(self, point, subject=None, tile=None):
        menu = AnimatedActionMenu.for_dashboard(self)
        edit = _menu_icon(menu.addAction("在编辑中打开"), "\uE70F") if subject is not None else None
        actions = self._add_archive_menu(menu) if tile is None else {}
        if not edit and not actions:
            menu.deleteLater()
            return
        selected = tile.exec_context_menu(menu, point) if tile is not None else menu.exec_at(point)
        menu.deleteLater()
        if edit is not None and selected == edit:
            self.open_dashboard_page("hwm:assignment/subject:" + subject)
            return
        if selected in actions:
            self._select_archive(actions[selected])

    def _unpin_tile(self, slot):
        group, index = slot
        board = deepcopy(self.board)
        board["groups"][group]["tiles"].pop(index)
        self.commit(board, removed=slot)

    def _file_tile_at(self, slot, path):
        try:
            item = self.board["groups"][slot[0]]["tiles"][slot[1]]
        except (IndexError, KeyError, TypeError):
            return None
        return item if item.get("path") == path and _is_file_tile_path(path) else None

    def _request_file_tile(self, action, slot, path):
        if self._file_tile_at(slot, path) is not None:
            self._request_transfer(_FileOperation(action, (Path(path),), slot=slot, original_path=path))

    def _remove_add_tile(self, group):
        board = deepcopy(self.board)
        board["groups"][group]["add_tile"] = False
        self.commit(board, removed=(group, -1))

    def tile_menu(self, point, *, touch_tile=None):
        if not self.apps or not self.board:
            return
        if touch_tile is not None:
            tile = touch_tile
            group, index = tile.slot
        else:
            canvas = self.scroll.widget()
            target = canvas.childAt(canvas.mapFrom(self, point))
            tile = target if isinstance(target, Tile) and target.slot is not None else None
            if tile is not None:
                group, index = tile.slot
            else:
                local = canvas.mapFrom(self, point)
                group = next((group for rect, group in self.group_rects
                              if rect.adjusted(0, -CELL, 4, 4).contains(local)), None)
                index = None
        board = deepcopy(self.board)
        groups = board["groups"]
        section = groups[group] if group is not None else None
        menu = AnimatedActionMenu.for_dashboard(self)
        actions = {}
        if index is not None:
            item = group_tiles(section)[index]
            if index != -1:
                actions[_menu_icon(menu.addAction("打开"), "\uE8E5")] = ("open", None)
                actions[_menu_icon(menu.addAction("重命名磁贴"), "\uE8AC")] = ("rename", item)
                if _is_workspace_tile(item["path"]):
                    actions[_menu_icon(menu.addAction("删除"), "\uE74D")] = ("delete_file", None)
                    actions[_menu_icon(menu.addAction("移动"), "\uE8DE")] = ("move_file", None)
                elif touch_tile is None:
                    actions[_menu_icon(menu.addAction("取消固定"), "\uE77A")] = ("remove", None)
                more = AnimatedActionMenu.for_dashboard(menu)
                more.setTitle("更多")
                menu.addMenu(more)
                actions[_menu_icon(more.addAction("打开所在位置"), "\uE8B7")] = ("location", None)
                actions[_menu_icon(more.addAction("属性"), "\uE946")] = ("properties", None)
                if not is_application(item["path"]):
                    actions[_menu_icon(more.addAction("重命名"), "\uE8AC")] = ("rename_file", None)
                    if _is_file_tile_path(item["path"]) and not _is_workspace_tile(item["path"]):
                        actions[_menu_icon(more.addAction("删除"), "\uE74D")] = ("delete_file", None)
                        actions[_menu_icon(more.addAction("移动"), "\uE8DE")] = ("move_file", None)
                try:
                    path = Path(item["path"])
                    if not is_application(item["path"]) and path.is_file() and path.suffix.lower() not in {".lnk", ".url", ".exe"}:
                        actions[_menu_icon(more.addAction("打开方式"), "\uE8E5")] = ("open_with", None)
                except (OSError, TypeError, ValueError):
                    pass
                actions[_menu_icon(more.addAction("以管理员身份运行"), "\uE7EF")] = ("admin", None)
                menu.addSeparator()
            for action, opacity in _opacity_menu(menu, _tile_opacity(item)).items():
                actions[action] = ("opacity", opacity)
            actions[_menu_icon(menu.addAction("颜色"), "\uE790")] = ("color", None)
            if "color" in item:
                actions[_menu_icon(menu.addAction("清除颜色"), "\uE75C")] = ("clear_color", None)
            sizes = AnimatedActionMenu.for_dashboard(menu)
            sizes.setTitle("调整大小")
            menu.addMenu(sizes)
            for size, (w, h) in SIZES.items():
                action = sizes.addAction(f"{SIZE_LABELS[size]}  {w} × {h}")
                if size == item["size"]:
                    _menu_icon(action, "\uE73E")
                actions[action] = ("size", size)
            customize = AnimatedActionMenu.for_dashboard(menu)
            customize.setTitle("更多")
            menu.addMenu(customize)
            hide_label = customize.addAction("隐藏磁贴名")
            if item.get("hide_label"):
                _menu_icon(hide_label, "\uE73E")
            actions[hide_label] = ("hide_label", None)
            if index != -1:
                icon_sizes = AnimatedActionMenu.for_dashboard(customize)
                icon_sizes.setTitle("图标大小")
                customize.addMenu(icon_sizes)
                current = item.get("icon_size") if item.get("icon_size") in ICON_SIZE_LABELS else "standard"
                for value, label in ICON_SIZE_LABELS.items():
                    action = icon_sizes.addAction(label)
                    if current == value:
                        _menu_icon(action, "\uE73E")
                    actions[action] = ("icon_size", value)
            if index == -1 and touch_tile is None:
                actions[_menu_icon(menu.addAction("移除“添加”"), "\uE74D")] = ("remove_add", None)
        if index is None and group is not None:
            self._add_group_actions(menu, actions, section, groups)
        elif group is None:
            actions[_menu_icon(menu.addAction("新建分组"), "\uE710")] = ("new", None)
            self._add_grid_action(menu, actions)
        menu_point = self.mapToGlobal(point)
        if tile is not None and touch_tile is None:
            selected = tile.exec_context_menu(menu, menu_point)
        else:
            selected = menu.exec_at(menu_point)
        menu.deleteLater()
        if selected not in actions:
            return
        command, value = actions[selected]
        if command in {"open", "location", "properties", "open_with", "admin"}:
            self._finish_touch_edit()
        local = self.scroll.widget().mapFrom(self, point)
        group_position = (round((local.x() - self.grid_left) / CELL),
                          round((local.y() - 36) / CELL))
        tile_position = self.drop_position(point, group, QPoint()) if group is not None else None
        self._run_tile_command(command, value, board, group, index, tile,
                               group_position, tile_position)

    def _add_group_actions(self, menu, actions, section, groups):
        add = AnimatedActionMenu.for_dashboard(menu)
        add.setTitle("添加")
        menu.addMenu(add)
        actions[_menu_icon(add.addAction("文件"), "\uE7C3")] = ("add", None)
        actions[_menu_icon(add.addAction("文件夹"), "\uE8B7")] = ("add_folder", None)
        actions[_menu_icon(add.addAction("应用"), "\uECAA")] = ("add_application", None)
        if section.get("add_tile") is False:
            actions[_menu_icon(menu.addAction("恢复“添加”"), "\uE777")] = ("restore_add", None)
        actions[_menu_icon(menu.addAction("重命名分组"), "\uE8AC")] = ("rename_group", None)
        if not section["tiles"] and len(groups) > 1:
            actions[_menu_icon(menu.addAction("删除空分组"), "\uE74D")] = ("delete", None)
        self._add_grid_action(menu, actions)

    def _add_grid_action(self, menu, actions):
        grid_view = menu.addAction("网格和边界视图")
        if self.grid_view_enabled:
            _menu_icon(grid_view, "\uE73E")
        actions[grid_view] = ("grid_view", None)

    def _run_tile_command(self, command, value, board, group, index, tile,
                          group_position=None, tile_position=None):
        groups = board["groups"]
        section = groups[group] if group is not None else None
        if index is not None:
            item = group_tiles(section)[index]
        if command == "open":
            return self.launch(item["path"] if is_application(item["path"]) else Path(item["path"]))
        if command == "grid_view":
            self.grid_view_enabled = not self.grid_view_enabled
            self.grid_view.setVisible(self.grid_view_enabled)
            return
        if command == "location":
            if is_application(item["path"]):
                try:
                    subprocess.Popen(["explorer.exe", "/select,", item["path"]])
                except OSError:
                    show_windows_notification("无法打开应用所在位置", "桌面")
                return
            path = Path(item["path"])
            try:
                if not path.exists():
                    raise FileNotFoundError(path)
                subprocess.Popen(["explorer.exe", "/select,", str(path.absolute())])
            except OSError:
                show_windows_notification(f"无法打开 {path.name} 所在位置", "桌面")
            return
        if command in {"properties", "open_with"}:
            if is_application(item["path"]):
                identifier = item["path"][len(APPS_FOLDER):]

                future = TILE_ASSET_WORKERS.submit(application_property_target, identifier)
                future.add_done_callback(self.property_ready.emit)
                return
            path = Path(item["path"])
            try:
                if not path.exists():
                    raise FileNotFoundError(path)
                if command == "properties":
                    if not ct.windll.shell32.SHObjectProperties(None, 2, str(path.absolute()), None):
                        raise OSError
                else:
                    subprocess.Popen(["rundll32.exe", "shell32.dll,OpenAs_RunDLL", str(path.absolute())])
            except OSError:
                label = "属性" if command == "properties" else "打开方式"
                show_windows_notification(f"无法打开 {path.name} 的{label}", "桌面")
            return
        if command == "admin":
            if is_application(item["path"]):
                try:
                    os.startfile(item["path"], "runas")
                except OSError:
                    show_windows_notification("无法以管理员身份打开应用", "桌面")
                return
            path = Path(item["path"])
            if ct.windll.shell32.ShellExecuteW(None, "runas", str(path), None, None, 1) <= 32:
                show_windows_notification(f"无法以管理员身份打开 {path.name}", "桌面")
            return
        if command == "add":
            return self.choose(group, position=tile_position)
        if command == "add_folder":
            return self.choose_folder(group, position=tile_position)
        if command == "add_application":
            return self.choose_application(group, position=tile_position)
        if command == "rename_group":
            return self.rename_group(group)
        if command == "size":
            item["size"] = value
            layout_group(section, self.group_rects[group][0].width(), item)
        elif command == "opacity":
            item["opacity"] = value
        elif command == "color":
            initial = QColor(item.get("color") if isinstance(item.get("color"), str) else "")
            if not initial.isValid():
                initial = (QColor(tile.tile_background) if isinstance(tile, Tile) and tile.tile_background is not None
                           else _default_tile_color(self.dark, _tile_opacity(item), self.ink))
            def set_color(color):
                item["color"] = color.name()
                self.commit(board)

            return self.choose_tile_color(initial, set_color)
        elif command == "clear_color":
            item.pop("color", None)
        elif command == "hide_label":
            if item.pop("hide_label", None):
                pass
            else:
                item["hide_label"] = True
        elif command == "icon_size":
            item["icon_size"] = value
        elif command == "remove":
            return self._unpin_tile((group, index))
        elif command == "delete_file":
            return self._request_file_tile("删除", (group, index), item["path"])
        elif command == "move_file":
            return self._request_file_tile("移动", (group, index), item["path"])
        elif command == "remove_add":
            return self._remove_add_tile(group)
        elif command == "restore_add":
            section.pop("add_tile")
            return self.commit(board, restored=(group, -1))
        elif command == "delete":
            groups.pop(group)
        elif command == "new":
            def add_group(name):
                section = {"name": name, "tiles": []}
                width = min(self.grid_count, 8)
                height = group_extent(section)[1]
                position = nearby_free_position(group_position, (width, height),
                                                (self.grid_count, 100001), self.group_boxes)
                if position is not None:
                    section.update(x=position[0], y=position[1])
                groups.append(section)
                self.commit(board)

            return self.name_dialog("新建分组", add_group)
        elif command == "rename":
            def rename_tile(name):
                value["name"] = name
                self.commit(board)

            return self.name_dialog("重命名磁贴", rename_tile, value["name"])
        elif command == "rename_file":
            return self.rename_file_dialog(item, board)
        self.commit(board, resized=command == "size")

    def dragEnterEvent(self, event):
        self._accept_drag(event)
        if event.isAccepted() and self._drag_ghost is not None and event.source() is self._dragging_tile:
            self._drag_ghost.move(event.position().toPoint() - self._dragging_tile.origin)
            self._drag_ghost.effect.animate((_TileEffect.ZOOM, 1., 0.), 150)

    def _accept_drag(self, event):
        if self._pending_transfer or self._running_transfer or not self.apps or not self.board:
            event.ignore()
            return
        source = event.source()
        if isinstance(source, Tile) and source.desktop is self and source.slot is not None:
            event.setDropAction(Qt.DropAction.MoveAction)
        elif (event.possibleActions() & Qt.DropAction.CopyAction
              and any(url.isLocalFile() and supported(Path(url.toLocalFile()))
                      for url in event.mimeData().urls())):
            event.setDropAction(Qt.DropAction.CopyAction)
        else:
            event.ignore()
            return
        event.accept()

    def _focus_tiles(self, source, *, moving=False, restore=False):
        if not restore:
            source.raise_()
        tiles = source.parentWidget().findChildren(Tile)
        zoom, shrink = _TileEffect.ZOOM, .96
        if source.subject is not None:
            # 作业磁贴高度差异大，用最长边限制整页缩放幅度，给上下标题留出空间
            longest = max(max(tile.width(), tile.height()) for tile in tiles)
            delta = min(.025, 8 / max(1, longest))
            zoom, shrink = 1 + delta, 1 - delta / 2
        for tile in tiles:
            if restore:
                target = _TileEffect.REST
            elif tile is source:
                target = (zoom, .35, 0.) if moving else (zoom, 1., 1.)
            else:
                target = (shrink, .45 if moving else 1., 0.)
            tile.animate_tile(target)

    def _begin_tile_drag(self, source, global_point=None):
        self._dragging_tile = source
        self._focus_tiles(source, moving=True)
        ghost = self._drag_ghost = _FadingTile(self, source._drag_pixmap())
        ghost.resize(source.size())
        ghost.move(self.mapFromGlobal(QCursor.pos() if global_point is None else global_point) - source.origin)
        ghost.effect = _TileEffect(ghost, self.accent)
        ghost.effect.state = (source._effect.state[0], 0., 0.)
        ghost.effect.animate((_TileEffect.ZOOM, 1., 0.), 150)
        ghost.show()
        ghost.raise_()

    def _end_tile_drag(self):
        source, ghost = self._dragging_tile, self._drag_ghost
        self._dragging_tile = self._drag_ghost = None
        if isValid(source) and source.parentWidget() is self.scroll.widget():
            self._focus_tiles(source, restore=self._touch_edit is None)
        ghost.effect.animate((1., 0., 0.), 150, ghost.deleteLater)
        self.grid_preview.hide()

    def _update_touch_drag(self, global_point, finished=False):
        point = self.mapFromGlobal(global_point.toPoint())
        source = self._dragging_tile
        self._touch_ghost.move(point - source.origin)
        inside = self.rect().contains(point) and self.apps and self.board
        if finished:
            try:
                if inside:
                    self._tile_drop(source, point)
            finally:
                self._stop_touch()
        elif inside:
            self._scroll_drag_edge(point.y())
            self._tile_drop(source, point, preview=True)
        else:
            self.grid_preview.hide()

    def _tile_drop(self, source, point, preview=False):
        group, index = self.slot_at(point)
        if source.slot[0] != group and source.slot[1] == -1:
            if preview:
                self.grid_preview.display(self.group_rects[group][0], False)
            return False
        if source.slot[0] != group and index == -1:
            index = None
        return self.move_tile(source.slot, (group, index),
                              self.drop_position(point, group, source.origin), preview=preview)

    def _scroll_drag_edge(self, y):
        bar = self.scroll.verticalScrollBar()
        if y < 32 or y > self.height() - 32:
            bar.setValue(bar.value() + (-18 if y < 32 else 18))

    def _tile_item_at(self, point):
        canvas = self.scroll.widget()
        tile = canvas.childAt(canvas.mapFrom(self, point))
        if isinstance(tile, Tile) and tile.slot and tile.slot[1] >= 0:
            group, index = tile.slot
            return tile, self.board["groups"][group]["tiles"][index]
        return None

    def _folder_at(self, point):
        found = self._tile_item_at(point)
        if found and found[1].get("type") == "folder":
            return found[0], Path(found[1]["path"])
        return None

    def _app_tile_at(self, point):
        found = self._tile_item_at(point)
        if not found:
            return None
        tile, item = found
        if item.get("type") == "folder":
            return None
        target = item["path"]
        if not is_application(target) and Path(target).suffix.lower() not in APP_LAUNCH_SUFFIXES:
            return None
        return tile, item["name"], target

    def _choose_transfer(self, point, paths, destination, can_move, placement=None):
        menu = AnimatedActionMenu.for_dashboard(self)
        label = "桌面工作区" if placement is not None else f"“{destination.name or destination}”"
        copy = _menu_icon(menu.addAction(f"复制到{label}"), "\uE8C8")
        move = _menu_icon(menu.addAction(f"移动到{label}"), "\uE8DE")
        move.setEnabled(can_move)
        shortcut = _menu_icon(menu.addAction(f"在{label}创建快捷方式"), "\uE71B")
        menu.addSeparator()
        _menu_icon(menu.addAction("取消"), "\uE711")
        selected = menu.exec_at(point)
        menu.deleteLater()
        if selected in (copy, move):
            action = "移动" if selected == move else "复制"
            self._request_transfer(_FileOperation(action, tuple(paths), destination, placement))
        elif selected == shortcut and placement is not None:
            self._pin_drop(paths, placement)
        elif selected == shortcut:
            self._request_transfer(_FileOperation("快捷方式", tuple(paths), destination))
        else:
            self._clear_drop_highlight()

    def _pin_drop(self, paths, placement):
        group, position = placement
        if not self.board or self.closing:
            return
        if group >= len(self.board["groups"]):
            group, position = 0, None
        self.pin(group, paths, position)

    def _request_transfer(self, job):
        if self.closing:
            return
        if self._running_transfer or self._pending_transfer:
            show_windows_notification("请等待当前文件操作完成", "桌面")
            return
        self._pending_transfer = job
        if job.action == "快捷方式":
            self._start_transfer(job)
            return

        def check():
            result = _transfer_size_check(job.paths, job.cancelled)
            if not job.cancelled.is_set():
                try:
                    self.transfer_checked.emit((job, result))
                except RuntimeError:
                    pass

        threading.Thread(target=check, daemon=True).start()
        QTimer.singleShot(350, self, lambda: self._show_transfer_progress(job))

    def _cancel_transfer(self, job):
        if job is None or self._pending_transfer is not job:
            return
        job.cancelled.set()
        self._pending_transfer = None
        popup, self._transfer_popup = self._transfer_popup, None
        if popup is not None and popup is self._popup_layer and isValid(popup):
            popup.close_popup()
        if job.slot is None:
            self._clear_drop_highlight()

    def _transfer_current(self, job):
        if self._pending_transfer is not job:
            return False
        popup = self._transfer_popup
        if (self.closing or self._popup_layer is not popup
                or (popup is not None and (not isValid(popup) or popup._closing_popup or not popup.isVisible()))
                or (job.slot is not None and self._file_tile_at(job.slot, job.original_path) is None)):
            self._cancel_transfer(job)
            return False
        return True

    def _show_transfer_page(self, job, title, entries, submit=None, *, confirmation=False):
        nested = confirmation and job.slot is not None

        def cancel():
            if not self._transfer_current(job) or popup.stack.currentWidget() is not page:
                return
            if nested:
                popup.go_back()
            else:
                self._cancel_transfer(job)

        def accept():
            if self._transfer_current(job) and popup.stack.currentWidget() is page:
                submit()

        buttons = [{"label": "取消", "callback": cancel}]
        if submit:
            if confirmation:
                buttons[0]["color"] = self.accent
                buttons.insert(0, {"label": "继续", "callback": accept})
            else:
                buttons.append({"label": job.action, "color": self.accent, "callback": accept})
        entries.append({"type": "actions", "footer": True, "buttons": buttons})
        popup = self._transfer_popup
        if nested:
            popup.push_page(title, entries=entries)
        elif popup is not None:
            popup.replace_current_page(title, entries)
        else:
            popup = self.show_top_level_popup(title, entries=entries, fullscreen=True, width=560, height=420)
            self._transfer_popup = popup
            popup.closed.connect(lambda: self._cancel_transfer(job))
        page = popup.stack.currentWidget()

    def _show_transfer_progress(self, job):
        if self._transfer_popup is None and self._transfer_current(job):
            self._show_transfer_page(job, "正在检查", [{"type": "text", "text": "正在检查文件夹大小和文件数量"}])

    def _start_transfer(self, job):
        if not self._transfer_current(job):
            return
        self._pending_transfer = None
        self._running_transfer = job
        popup, self._transfer_popup = self._transfer_popup, None
        if popup is not None:
            popup.close_popup()
        owner = int(self.winId())

        def run():
            transferred, error = [], None
            try:
                transferred = _execute_file_operation(owner, job)
            except (OSError, ValueError, RuntimeError, ct.ArgumentError) as exc:
                error = str(exc)
            finally:
                try:
                    self.transfer_done.emit((job, transferred, error))
                except RuntimeError:
                    pass

        threading.Thread(target=run).start()

    def _clear_drop_highlight(self):
        self._drop_highlight = None
        preview = getattr(self, "grid_preview", None)
        if isValid(preview):
            preview.hide()

    def _folder_tile(self, destination):
        canvas = self.scroll.widget()
        if canvas is None or not self.apps or not self.board:
            return None
        for tile in canvas.findChildren(Tile):
            if tile.slot is None or tile.slot[1] < 0:
                continue
            group, index = tile.slot
            try:
                item = self.board["groups"][group]["tiles"][index]
            except (IndexError, KeyError, TypeError):
                continue
            if item.get("type") == "folder" and Path(item["path"]) == destination:
                return tile
        return None

    def _pulse_tile(self, tile):
        def settle():
            if isValid(tile):
                tile.animate_tile(_TileEffect.REST)

        tile.animate_tile((_TileEffect.ZOOM, 1., 1.), finish=settle)

    def _finish_transfer(self, result):
        job, transferred, error = result
        if self._running_transfer is not job:
            return
        self._running_transfer = None
        if self.closing:
            return
        if error:
            show_windows_notification(f"无法{job.action} {job.paths[0]}：{error}", "桌面")
        if job.slot is not None:
            if not transferred or self._file_tile_at(job.slot, job.original_path) is None:
                return
            if job.action == "删除" or not job.sync:
                self._unpin_tile(job.slot)
            else:
                group, index = job.slot
                board = deepcopy(self.board)
                board["groups"][group]["tiles"][index]["path"] = str(transferred[0])
                self.commit(board)
            return
        if job.placement is not None:
            if transferred:
                self._pin_drop(transferred, job.placement)
            return
        if self._drop_highlight == job.destination:
            self._clear_drop_highlight()
        if transferred:
            tile = self._folder_tile(job.destination)
            if tile is not None:
                self._pulse_tile(tile)

    def _choose_open_with(self, point, paths, tile_name, target):
        menu = AnimatedActionMenu.for_dashboard(self)
        label = (f"用“{tile_name}”打开“{paths[0].name or str(paths[0])}”"
                 if len(paths) == 1 else f"用“{tile_name}”打开 {len(paths)} 个项目")
        open_with = _menu_icon(menu.addAction(label), "\uE8E5")
        menu.addSeparator()
        _menu_icon(menu.addAction("取消"), "\uE711")
        selected = menu.exec_at(point)
        menu.deleteLater()
        if selected == open_with:
            _open_with_tile(target, paths, tile_name)

    def _finish_transfer_check(self, result):
        job, (warn, incomplete) = result
        if not self._transfer_current(job):
            return
        sources = "\n".join(path.name or path.drive for path in job.paths)

        def proceed():
            if not warn:
                self._start_transfer(job)
                return
            detail = ("无法完整检查所选文件夹的体积和文件数量" if incomplete else
                      "所选文件夹达到 400 MiB 或包含至少 10 个文件")
            if job.action == "删除":
                consequence = "将**彻底删除**以下项目及其中的**全部内容**：" if job.permanent else "将**删除**以下项目及其中的**全部内容**："
            else:
                target = "桌面工作区" if job.placement is not None else job.destination.name or job.destination.drive
                consequence = f"将以下项目及其中的**全部内容****{job.action}**到“{target}：”"
            self._show_transfer_page(job, f"确认{job.action}", [
                {"type": "text", "text": f"**{detail}**\n\n{consequence}\n{sources}\n\n你确定要继续吗？"},
            ], lambda: self._start_transfer(job), confirmation=True)

        if job.slot is None:
            proceed()
            return

        if job.action == "删除":
            message = f"你确定要删除“{sources}”并移除磁贴吗？"
        else:
            message = f"你确定要移动“{sources}”吗？"
        entries = [{"type": "text", "text": message}]
        if job.action == "删除":
            permanent = SettingsSwitch(show_state_text=False)
            entries.append({"type": "item", "label": "彻底删除而不要移动到回收站", "control": permanent})
        else:
            destination = SettingsBrowseEdit(title="选择移动目标文件夹", directory=True)
            sync = SettingsSwitch(show_state_text=False)
            sync.setChecked(True)
            entries.extend([
                {"type": "item", "label": "目标文件夹", "control": destination},
                {"type": "item", "label": "同时同步此磁贴的指向", "control": sync},
            ])

        def submit():
            if job.action == "删除":
                job.permanent = permanent.isChecked()
            else:
                folder = destination.text().strip()
                if not folder:
                    show_windows_notification("请选择目标文件夹", "桌面")
                    return
                job.destination = Path(folder)
                job.sync = sync.isChecked()
            proceed()

        self._show_transfer_page(job, job.action, entries, submit)

    def dragMoveEvent(self, event):
        self._scroll_drag_edge(event.position().y())
        self._accept_drag(event)
        if not event.isAccepted() or not self.apps or not self.board:
            return
        point = event.position().toPoint()
        source = event.source()
        if isinstance(source, Tile) and source.desktop is self and source.slot is not None:
            if self._drag_ghost is not None:
                self._drag_ghost.move(point - source.origin)
            self._tile_drop(source, point, preview=True)
        elif target := self._folder_at(point) or self._app_tile_at(point):
            self.grid_preview.display(target[0].geometry())
        else:
            group, _ = self.slot_at(point)
            board = deepcopy(self.board)
            section = board["groups"][group]
            position = self.drop_position(point, group, QPoint())
            item = dict(size=(section.get("add_tile") or {}).get("size", "medium"))
            section["tiles"].append(item)
            self.place_dropped_tile(section, group, item, position)
            self.preview_tile(board, group, item)

    def dragLeaveEvent(self, event):
        if self._drag_ghost is not None:
            self._drag_ghost.effect.animate((_TileEffect.ZOOM, 0., 0.), 120)
        self._clear_drop_highlight()
        event.accept()

    def dropEvent(self, event):
        if self._pending_transfer or self._running_transfer or not self.apps or not self.board:
            event.ignore()
            self._clear_drop_highlight()
            return
        point = event.position().toPoint()
        source = event.source()
        if isinstance(source, Tile) and source.desktop is self and source.slot is not None:
            self._clear_drop_highlight()
            if not self._tile_drop(source, point):
                event.ignore()
                return
            event.setDropAction(Qt.DropAction.MoveAction)
        elif event.possibleActions() & Qt.DropAction.CopyAction:
            urls = event.mimeData().urls()
            paths = [Path(url.toLocalFile()) for url in urls if url.isLocalFile()]
            if not paths or len(paths) != len(urls) or not all(map(supported, paths)):
                self._clear_drop_highlight()
                event.ignore()
                return
            folder = self._folder_at(point)
            app = None if folder else self._app_tile_at(point)
            position = self.mapToGlobal(point)
            # Finish the source drag first. Only the shell operation may remove originals.
            if app:
                self._clear_drop_highlight()
                _, tile_name, target = app
                QTimer.singleShot(0, self, lambda: self._choose_open_with(
                    position, paths, tile_name, target))
            else:
                can_move = bool(event.possibleActions() & Qt.DropAction.MoveAction)
                if folder:
                    destination = folder[1]
                    placement = None
                    # 菜单打开期间保留磁贴高亮，直到取消或传输完成
                    self._drop_highlight = destination
                    self.grid_preview.display(folder[0].geometry())
                else:
                    self._clear_drop_highlight()
                    destination = WORKSPACE
                    group, _ = self.slot_at(point)
                    placement = group, self.drop_position(point, group, QPoint())
                QTimer.singleShot(0, self, lambda: self._choose_transfer(
                    position, paths, destination, can_move, placement))
            event.setDropAction(Qt.DropAction.CopyAction)
        else:
            self._clear_drop_highlight()
            event.ignore()
            return
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            if self._pending_transfer is not None:
                self._cancel_transfer(self._pending_transfer)
                return
            if self._touch_ghost is not None:
                self._stop_touch()
                return
            if self._touch_edit is not None:
                self._finish_touch_edit()
                return
            if self._drop_highlight is not None:
                self._clear_drop_highlight()
                return
            if self.apps and not self.grid_preview.isHidden():
                for handle in self.scroll.widget().findChildren(GroupHeader):
                    if handle.preview is not None:
                        handle.origin = handle.preview = None
                        self.grid_preview.hide()
                        return
            if self.expanded:
                self.toggle_menu()
            else:
                self.close()
        else:
            super().keyPressEvent(event)

    def nativeEvent(self, event_type, message):
        layer = getattr(self, "desktop_layer", None)
        if layer and event_type == b"windows_generic_MSG":
            msg = wt.MSG.from_address(int(message))
            if msg.message == 0x0112 and (msg.wParam & 0xFFF0) == 0xF020:
                return True, 0  # WM_SYSCOMMAND / SC_MINIMIZE
            if msg.message == 0x0046:  # WM_WINDOWPOSCHANGING
                layer.schedule()
                # Clicking the restored board activates it. Keep its existing
                # slot instead of letting Qt push it behind Explorer first.
                pos = _WindowPos.from_address(msg.lParam)
                if (pos.flags & 0x000F) == 0x0003 and self.isVisible() and not self.closing:
                    # NOMOVE | NOSIZE, with activation and reordering requested.
                    host = layer.desktop_host()
                    if host and layer.neighbor(host, 3) == pos.hwnd:
                        pos.flags |= 0x0004  # SWP_NOZORDER
                        return True, 0
        return super().nativeEvent(event_type, message)

    def showEvent(self, event):
        super().showEvent(event)
        self.assignment_scroll.restart()
        self.wallpaper.start()
        if self.desktop_layer:
            self.desktop_layer.schedule()
        if not event.spontaneous():
            tween(self, "_window", 0, 1, 180, self.set_desktop_opacity)
        if self.sidebar.isWindow():
            self.place_sidebar()
            self.sidebar.show()

    def hideEvent(self, event):
        self._cancel_transfer(self._pending_transfer)
        self._stop_touch()
        self._finish_touch_edit()
        self._clear_drop_highlight()
        self._scroller.stop()
        self.assignment_scroll.stop()
        self.wallpaper.stop()
        if self.sidebar.isWindow():
            self.sidebar.hide()
        super().hideEvent(event)

    def set_desktop_opacity(self, opacity):
        self.setWindowOpacity(opacity)
        if self.sidebar.isWindow():
            self.sidebar.setWindowOpacity(opacity)

    def stop(self):
        self.closing = True
        self._cancel_transfer(self._pending_transfer)
        self.stop_window_rules()
        if self.desktop_layer:
            self.desktop_layer.stop()
        self.hide_popup_layers()
        for popup in self.findChildren(QFileDialog):
            popup.reject()
        for menu in self.findChildren(QMenu):
            menu.close()
        self.sidebar.hide()
        self.close()

    def closeEvent(self, event):
        if self.closing:
            self.wallpaper.stop()
            self.timer.stop()
            if hasattr(self.sidebar, "_slide"):
                self.sidebar._slide.stop()
            self.sidebar.hide()
            event.accept()
            return
        event.ignore()
        if self.expanded:
            self.toggle_menu()
        tween(self, "_window", self.windowOpacity(), 0, 160, self.set_desktop_opacity, self.stop)

    def background_color(self):
        return QColor(23, 23, 27, 172) if self.dark else QColor(222, 222, 226, 190)

    def paintEvent(self, event):
        painter = QPainter(self)
        self.wallpaper.paint(painter)
        painter.end()

    def moveEvent(self, event):
        if self.sidebar.isWindow():
            self.place_sidebar()

    def resizeEvent(self, event):
        self.arrange()

    def place_sidebar(self):
        total = len(self.buttons)
        lowered = bool(self.config.get("desktop_lower_start_sidebar", True))
        gap = min(12, max(0, self.height() - 4 - total)) if lowered else 0
        side = max(1, min(RAIL, (self.height() - 4 - gap) // max(5, total)))
        width = self.sidebar.visible_width(side, self.sidebar.progress)
        origin = self.mapToGlobal(QPoint()) if self.sidebar.isWindow() else QPoint()
        self.sidebar.setGeometry(origin.x(), origin.y(), width, self.height())
        self.sidebar.separator_y = self.height() - (total - 3) * side - gap // 2 if lowered else None
        self.sidebar.update()
        for index, button in enumerate(self.buttons):
            if index < 3:
                button.selected = index == (2 if self.apps else 1)
                y = (self.height() - total * side - gap if lowered else 4) + side * index
            else:
                button.selected = False
                y = self.height() - (total - index) * side
            button.setGeometry(0, y, width, side)
            button.update()

    def _fit_subjects(self, tiles, sections, available, margins=None):
        screen = self.screen()
        pixels = screen.geometry().height()
        physical = screen.physicalSize()
        mm = physical.height()
        # Estimate viewing distance from the diagonal, keeping a desk-distance floor.
        # Qt geometry already accounts for display scaling.
        if 100 <= mm <= 3000 and 100 <= physical.width() <= 6000 and pixels > 0:
            diagonal = math.hypot(mm, physical.width())
            # Large shared displays are typically viewed from farther away.
            distance = max(550, 1.1 * diagonal + .4 * max(0, diagonal - 700))
            size = distance * .0125 * pixels / mm
        else:
            size = pixels / 36
        anchor = max(26, min(64, round(size)))
        scale = anchor / 22
        preferred_width = round(18 * anchor * max(1., math.sqrt(available / (80 * anchor))))
        indices = range(len(tiles))
        measured = [None] * len(tiles)

        def pack(order):
            heights = [0] * count
            positions = [None] * len(tiles)
            for i in order:
                column = heights.index(min(heights))
                positions[i] = column, heights[column]
                heights[column] += sizes[i] + gutter
            return max(heights) - gutter, positions

        def prepare(i):
            tile = tiles[i]
            key = width, levels[grades[i]] / 22, compact
            if measured[i] != key:
                tile.prepare_subject(sections[i][1], *key)
                measured[i] = key
            return tile

        def measure(i):
            tile = prepare(i)
            sizes[i] = tile.height() + (header if sections[i][0] else 0)
            rows[i] = tile.row_count

        levels = [anchor, round(anchor * .92), max(22, round(anchor * .85))]
        best_score = None
        for compact in (False, True):
            header = math.ceil((26 if compact else 36) * scale)
            gutter = math.ceil((8 if compact else 20) * scale)
            gap = round((16 if compact else 32) * scale)
            # Compact tiles can use the smallest text level to fit another column.
            minimum = 220 * levels[-1] / 22 if compact else 280 * scale
            maximum = min(len(tiles), max(1, int((available + gap) / (minimum + gap))))
            for count in range(1, maximum + 1):
                width = min(2 * preferred_width, (available + gap) // count - gap)
                span = count * width + (count - 1) * gap
                limit = self.height() - (sum(margins(span)) if margins else 44)
                grades = [0] * len(tiles)
                rows = [0] * len(tiles)
                sizes = [0] * len(tiles)
                for i in indices:
                    measure(i)
                while True:
                    height, positions = pack(indices)
                    if height > limit and count > 1:
                        balanced = pack(sorted(indices, key=sizes.__getitem__, reverse=True))
                        if balanced[0] < height:
                            height, positions = balanced
                    # Prefer fewer wraps, then spread short subjects across the screen.
                    score = (max(0, height - limit), compact, sum(grades), sum(rows),
                             abs(width - preferred_width), -count)
                    if best_score is None or score < best_score:
                        best_score = score
                        best = height, positions, header, width, gap, count, grades.copy(), compact
                    if height <= limit or (best_score[0] == 0 and sum(grades) >= best_score[2]):
                        break
                    # Compact layouts may need to shrink several short subjects too.
                    tallest = max(indices, key=lambda i: positions[i][1] + sizes[i])
                    candidates = [i for i in indices if positions[i][0] == positions[tallest][0]
                                  and (compact or rows[i] >= 5) and grades[i] + 1 < len(levels)]
                    if not candidates:
                        break
                    index = max(candidates, key=lambda i: (sizes[i], -grades[i]))
                    grades[index] += 1
                    measure(index)
            if best_score[0] == 0:
                break

        height, positions, header, width, gap, count, grades, compact = best
        for i in indices:
            prepare(i)
        return height, positions, header, scale, count, width, gap

    def _position_info(self):
        canvas = self.scroll.widget()
        if self.apps or canvas is None:
            return
        tile = canvas.findChild(Tile, "desktopInfoTile")
        if tile is None:
            return
        corner = self.config["desktop_info_position"]
        y = self.height() - tile.height() - 12 if corner.startswith("bottom") else 12
        tile.move(tile.x(), self.scroll.verticalScrollBar().value() + max(0, y))

    def arrange(self):
        self.place_sidebar()
        left = self.buttons[0].height()
        self.scroll.setGeometry(left, 0, max(1, self.width() - left), self.height())
        canvas = self._application_canvas(left) if self.apps else self._build_canvas(left, False)
        if self.scroll.widget() is canvas:
            return
        if self._touch_tile is not None and self._touch_ghost is None:
            self._stop_touch()
        self._finish_touch_edit()
        bar = self.scroll.verticalScrollBar()
        position = bar.value()
        old = self.scroll.takeWidget()
        if old:
            old.hide()
            if old is self._app_canvas:
                old.setParent(self)
            else:
                old.deleteLater()
        self.scroll.setWidget(canvas)
        canvas.setAutoFillBackground(False)
        bar.setValue(position)
        self._position_info()
        self.assignment_scroll.restart()

    def _build_canvas(self, left, apps):
        width = max(160, self.width() - left - 14)
        available = max(120, self.width() - 2 * (left + min(32, width // 16)))
        if apps:
            gap = min(70, available // 16)
            columns = max(1, (available + gap) // (380 + gap))
            legacy_width = min(412, (available - (columns - 1) * gap) // columns)
            self.grid_count = grid_columns(available)
            group_width = self.grid_count * CELL
            board_groups = self.board["groups"] if self.board else []
            self.group_boxes, tile_positions = board_layout(board_groups, self.grid_count, legacy_width)
            margin = (self.width() - group_width) // 2 - left
        canvas = QWidget(self)
        canvas.hide()
        canvas.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        if apps:
            self.group_rects = []
            self.group_headers = {}
        height = 0 if apps else 48
        has_info = bool(not apps and self.sections and self.sections[0][2] == INFO_TILE)
        if has_info:
            badge = Tile(canvas, self, "信息磁贴")
            badge.setObjectName("desktopInfoTile")
            self._style_subject(badge, INFO_TILE)
            entries = self.sections[0][1]
            natural = max(_text_advance(text, font(size)) for text, size, _ in entries)
            badge_width = min(available, 320, math.ceil(natural) + 22)
            badge.prepare_subject(entries, badge_width, compact=True, info=True)
            corner = self.config["desktop_info_position"]
            badge.move(width - badge_width - 12 if corner.endswith("right") else 12, 0)

        def margins(span):
            # Use the same badge clearance when scoring columns and placing the canvas.
            start = (self.width() - span) // 2 - left
            if has_info and start + span > badge.x() - 8 and start <= badge.x() + badge_width + 8:
                clearance = badge.height() + 20
                return (8, clearance) if corner.startswith("bottom") else (max(36, clearance), 8)
            return 36, 8

        if apps:
            self.grid_left = margin
            groups = [(g["name"], group_tiles(g)) for g in board_groups]
            canvas.customContextMenuRequested.connect(lambda point: self.tile_menu(canvas.mapTo(self, point)))
        else:
            sections = self.sections[int(has_info):]
            groups = [(title, items) for title, items, _ in sections]
            canvas.customContextMenuRequested.connect(
                lambda point: self.assignment_menu(canvas.mapToGlobal(point))
            )
            if groups:
                tiles = [Tile(canvas, self, title) for title, _, _ in sections]
                height, positions, header_height, scale, columns, group_width, gap = self._fit_subjects(
                    tiles, sections, available, margins
                )
                span = columns * group_width + (columns - 1) * gap
                margin = (self.width() - span) // 2 - left
        if not groups:
            height = 48
            span = max(1, self.width() - 2 * left)
            message = "无法读取磁贴布局，请检查 tiles.json" if apps else self.error or "当前没有作业"
            empty = QLabel(message, canvas)
            empty.setFont(font(20))
            empty.setStyleSheet(f"color: {self.ink.name()}")
            empty.setAlignment(ALIGN.AlignCenter)
            empty.setGeometry(0, 0, span, 48)
        loop_start = 0
        if not apps and groups and self.config.get("display_animation") == "seamless_scroll":
            block = height + sum(margins(span))
            if block > self.height():
                loop_start = block + max(1, round(self.screen().geometry().height()
                                                  * self.config["seamless_loop_gap_permill"] / 1000))
        for index, (title, items) in enumerate(groups * 2 if loop_start else groups):
            group = index % len(groups)
            if apps:
                gx, gy, gw, gh = self.group_boxes[group]
                x, y = margin + gx * CELL, gy * CELL
                group_width = gw * CELL - 4
                group_bottom = y + gh * CELL
            else:
                column, y = positions[group]
                if index >= len(groups):
                    if y >= self.height():
                        continue
                    y += loop_start
                    original = tiles[group]
                    copy = Tile(canvas, self, title)
                    copy.prepare_subject(items, group_width, original.subject_scale, original.subject_compact)
                    tiles[group] = copy
                x = margin + column * (group_width + gap)
            if title or apps:
                header = GroupHeader(canvas, self, group) if apps else QLabel(canvas)
                if apps:
                    self.group_headers[group] = header
                header.setFont(font(16 if apps else max(20, round(16 * scale))))
                rich = inline_html(title)
                if rich is None:
                    header.setTextFormat(Qt.TextFormat.PlainText)
                    header.setText(header.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, group_width))
                else:
                    header.setTextFormat(Qt.TextFormat.RichText)
                    header.setText(rich)
                header.setStyleSheet(f"color: {self.ink.name()}")
                header.setGeometry(x, y + ((CELL - 24) // 2 if apps else 0), group_width,
                                   24 if apps else math.ceil(24 * scale))
                y += CELL if apps else header_height
            if apps:
                for index, (dx, dy, w, h) in enumerate(pack_tiles(items, group_width, tile_positions[group])):
                    item = items[index]
                    if item is self.board["groups"][group].get("add_tile"):
                        tile = Tile(canvas, self, "添加", lambda: None)
                        tile.action = lambda g=group, t=tile: self.choose_tile_target(g, t)
                        tile.slot = (group, -1)
                    else:
                        path = item["path"] if is_application(item["path"]) else Path(item["path"])
                        tile = Tile(canvas, self, item["name"], lambda p=path: self.launch(p))
                        tile.path = path
                        tile.slot = (group, index)
                    color = QColor(item.get("color") if isinstance(item.get("color"), str) else "")
                    tile.custom_color = color if color.isValid() else None
                    tile.opacity = _tile_opacity(item)
                    tile.translucent = tile.opacity != "opaque"
                    tile.hide_label = bool(item.get("hide_label"))
                    tile.icon_size = item.get("icon_size") if item.get("icon_size") in ICON_SIZE_LABELS else None
                    tile.setGeometry(x + dx, y + dy, w, h)
                self.group_rects.append((QRect(x, y, group_width, group_bottom - y - 4), group))
                group_top = y - CELL
                edge, corner = GROUP_HANDLE_EDGE, GROUP_HANDLE_CORNER
                GroupHeader(canvas, self, group, "width").setGeometry(
                    x + group_width + 4 - edge, group_top, edge, gh * CELL)
                GroupHeader(canvas, self, group, "height").setGeometry(
                    x, group_bottom - edge, group_width - 8, edge)
                GroupHeader(canvas, self, group, "both").setGeometry(
                    x + group_width + 4 - corner, group_bottom - corner, corner, corner)
                GroupHeader(canvas, self, group, "left").setGeometry(
                    x, group_top, edge, gh * CELL)
                GroupHeader(canvas, self, group, "top").setGeometry(
                    x, group_top, group_width - 8, edge)
                GroupHeader(canvas, self, group, "top-left").setGeometry(
                    x, group_top, corner, corner)
                GroupHeader(canvas, self, group, "top-right").setGeometry(
                    x + group_width + 4 - corner, group_top, corner, corner)
                GroupHeader(canvas, self, group, "bottom-left").setGeometry(
                    x, group_bottom - corner, corner, corner)
                height = max(group_bottom, height)
            else:
                tile = tiles[group]
                if title:
                    tile.subject_header = header
                    tile.header_offset = header_height
                self._style_subject(tile, sections[group][2])
                tile.move(x, y)
        top = max(36, (self.height() - height) // 2 - (self.height() // 21 if groups else 0))
        if apps and groups:
            top = 36
        bottom = 220 if apps else 8
        if has_info:
            badge.raise_()
            minimum_top, bottom = margins(span)
            top = max(minimum_top, min(top, self.height() - height - bottom))
        for child in canvas.children():
            child.move(child.x(), child.y() + top)
        canvas.resize(width, loop_start + self.height() if loop_start else max(self.height(), height + top + bottom))
        if apps:
            for rect, _ in self.group_rects:
                rect.translate(0, top)
            self.grid_view = GridPreview(canvas, self, 1. if self.grid_view_enabled else 0.)
            self.grid_view.target = None
            self.grid_view.boxes = self.group_boxes
            self.grid_view.lower()
            self.grid_view.setVisible(self.grid_view_enabled)
            self.grid_preview = GridPreview(canvas, self, primary=False)
        return canvas

    def _style_subject(self, tile, subject):
        tile.subject = subject
        tile.custom_color, tile.opacity = self.subject_style(subject)
        tile.translucent = tile.opacity != "opaque"
        tile.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tile.customContextMenuRequested.connect(
            lambda point: self.subject_menu(subject, tile.mapToGlobal(point), tile)
        )


def _load_desktop_config(startup=None):
    config = load_config(CONFIG_FILE)
    apply_scroll_settings(config)
    if startup is None:
        startup = json.loads(os.environ.get("HWM_DESKTOP_SETTINGS", "{}"))
    config.update({key: startup[key] for key in DESKTOP_RESTART_KEYS if key in startup})
    return config


def main():
    enable_high_dpi()
    config = _load_desktop_config()
    if not acquire_single_instance("desktop"):
        activate_window(TITLE)
        return
    app = QApplication(sys.argv)
    app.setApplicationName(TITLE)
    app.setApplicationDisplayName(TITLE)
    from dashboard.splash import SplashHost
    splash = SplashHost(app, "desktop")
    cache_root = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation)
    if cache_root:
        TILE_ASSET_CACHE.cache_dir = Path(cache_root) / "tile-icons-v1"
    event = create_shutdown_event("desktop")
    reload_event = create_config_reload_event("desktop")
    assignment_event = create_assignment_event("desktop")
    listener = tray = None
    try:
        window = Desktop(config)
        from dashboard.tray_menu import TrayMenuHost
        tray = TrayMenuHost(window, "desktop")
        app.aboutToQuit.connect(window.wallpaper.stop)
        if not reload_event or not event:
            window.file_watcher.directoryChanged.connect(window.reload_config)
        screen = app.screenAt(QCursor.pos()) or app.primaryScreen()
        window.setScreen(screen)
        window.setGeometry(screen.availableGeometry())
        screen.availableGeometryChanged.connect(window.setGeometry)
        screen.geometryChanged.connect(window.wallpaper.start)
        window.show()
        window.apply_window_rules()
        request_main_action("desktop_started")

        def listen():
            while True:
                changed = wait_for_display_event(event, reload_event, assignment_event,
                                                 splash.request, tray.request)
                if changed == event:
                    window.shutdown.emit()
                    return
                if changed == tray.request:
                    tray.requested.emit()
                elif changed == splash.request:
                    splash.requested.emit()
                elif changed == assignment_event:
                    window.assignments_changed.emit()
                else:
                    window.config_changed.emit()

        if event:
            listener = threading.Thread(target=listen, daemon=True)
            listener.start()
        app.exec()
    finally:
        TILE_ASSET_WORKERS.shutdown(wait=False, cancel_futures=True)
        if listener:
            request_shutdown("desktop")
            listener.join()
        if tray is not None:
            tray.stop()
        splash.stop()
        close_config_reload_event(reload_event)
        close_config_reload_event(assignment_event)
        close_shutdown_event(event)


if __name__ == "__main__":
    main()
