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
import importlib
import os
import subprocess
import sys
import tempfile
import threading
import time
import json
import uuid
import shutil
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

from config import (
    DESKTOP_RESTART_KEYS,
    backup_directory,
    data_directory,
    default_assignment_data,
    initialize_data_directory,
    load_config,
    load_storage,
    load_assignment_data,
    next_backup_path,
    record_first_launch,
    update_storage,
    save_assignment_data,
    update_stats,
    TRAY_MENU_ACTIONS,
    normalize_tray_menu_preferences,
)
from runtime import (
    read_dashboard_page_request,
    ComponentDirectoryWatch,
    ScheduleWakeup,
    activate_window,
    allow_foreground_window,
    set_desktop_icons_hidden,
    close_main_control_events,
    close_config_reload_event,
    create_config_reload_event,
    close_splash_event,
    component_running,
    create_main_control_events,
    create_splash_event,
    enable_high_dpi,
    request_main_action,
    request_dashboard_page,
    request_shutdown,
    stop_main_control_wait,
    SHUTDOWN_EVENTS,
    wait_for_main_action,
    wait_for_splash_event,
    show_windows_notification,
    update_display_startup,
    handle_export_location_notification,
)
from subscriptionService import SETTINGS_NAME, load_push_schedule, maybe_send_scheduled
from appIdentity import (
    APP_ID,
    is_app_registered,
    register_app,
    register_uninstall_entry,
    remove_app_registration,
    registered_app_version,
    registered_install_location_differs,
)
from appInfo import APP_NAME, APP_VERSION, application_dir
from app_icon import application_icon_path


APPLICATION_DIR = application_dir()
RESOURCE_DIR = APPLICATION_DIR
DATA_DIR = data_directory(RESOURCE_DIR)
CONFIG_FILE = DATA_DIR / "config.json"
TRAY_ICON_FILE = application_icon_path(RESOURCE_DIR)
DISPLAY_MUTEX_NAME = "Local\\displaySingleInstance"
MAIN_MUTEX_NAME = "Local\\HomeworkManagerMainInstance"
STORAGE_FILE = DATA_DIR / "storage.json"
STORAGE_WRITE_INTERVAL_SECONDS = 15 * 60
COMPONENT_PROCESSES = []
WORKER_SESSION = uuid.uuid4().hex

# 启动画面与仪表盘保持一致：底色、标题、图片落盘位置与缩放基准。
SPLASH_BACKGROUND = "#315E7D"
SPLASH_FOREGROUND = "#ffffff"
SPLASH_TITLE = APP_NAME
SPLASH_IMAGE_FILE = Path(tempfile.gettempdir()) / "homework-manager-splash.png"
REFERENCE_WIDTH = 1920
REFERENCE_HEIGHT = 1080
MIN_UI_SCALE = 0.9
MAX_UI_SCALE = 1.8


def create_assignment_backup(assignment_file, backup_dir):
    # 将作业文件备份为档案
    backup_dir.mkdir(parents=True, exist_ok=True)
    if assignment_file.is_file():
        backup_file = next_backup_path(
            backup_dir, ".json.bak", automatic=True
        )
        shutil.copy2(assignment_file, backup_file)
        return False
    show_windows_notification("活跃的作业文件意外丢失\n已将作业文件重置为空", "备份时出现错误")
    save_assignment_data(assignment_file, default_assignment_data(load_config(CONFIG_FILE)))
    return True


def reset_assignment_if_new_day():
    today = datetime.now().date()
    try:
        stored = load_storage(STORAGE_FILE)
        previous = datetime.fromisoformat(stored.get("last_run_date", "")).date()
    except (OSError, ValueError, TypeError, AttributeError):
        previous = None

    if previous is not None and previous < today:
        assignment_file = DATA_DIR / "assignment.json"
        assignment_missing = create_assignment_backup(
            assignment_file, backup_directory(RESOURCE_DIR, "assignment")
        )

        assignment = load_assignment_data(assignment_file)
        changed = False
        for subject in assignment:
            if not isinstance(subject, dict):
                continue
            for assignments in subject.values():
                if isinstance(assignments, list):
                    for index, entry in enumerate(assignments):
                        if isinstance(entry, dict) and entry.get("schedule") is None and entry.get("hide") is not True:
                            entry["hide"] = True
                            changed = True
                        elif isinstance(entry, str):
                            assignments[index] = {"assignment": entry, "hide": True}
                            changed = True
        if changed:
            save_assignment_data(assignment_file, assignment)
            if not assignment_missing:
                show_windows_notification("已隐藏无计划的作业", "重置完成")


def _file_stamp(path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_ino, info.st_size, info.st_mtime_ns


def write_storage_timestamp():
    update_storage(STORAGE_FILE, {"last_run_date": datetime.now().date().isoformat()})


def acquire_mutex(name):
    if sys.platform != "win32":
        return True
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.GetLastError.restype = ctypes.c_ulong
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    mutex = kernel32.CreateMutexW(None, False, name)
    if not mutex:
        return True
    if kernel32.GetLastError() == 183:
        kernel32.CloseHandle(mutex)
        return False
    return mutex


def is_display_running():
    if sys.platform != "win32":
        return False
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenMutexW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    mutex = kernel32.OpenMutexW(0x00100000, False, DISPLAY_MUTEX_NAME)
    if not mutex:
        return False
    kernel32.CloseHandle(mutex)
    return True


def python_executable():
    executable = Path(sys.executable).with_name("pythonw.exe")
    return str(executable if executable.exists() else sys.executable)


def launch_component(component, extra_args=()):
    if component in ("assignment_preview", "desktop"):
        from dashboard.components.packages import active_builtin_enabled as builtin_enabled
        key = "hwm_desktop" if component == "desktop" else "hwm_preview"
        if not builtin_enabled(load_config(CONFIG_FILE), key):
            return None
    if getattr(sys, "frozen", False):
        command = [sys.executable] if component == "main" else [
            sys.executable, "--component", component
        ]
    else:
        names = {
            "display": "display.py",
            "dashboard": "dashboard_app.py",
            "assignment_preview": "preview.py",
            "desktop": "desktop.py",
            "main": "main.py",
        }
        target = APPLICATION_DIR / names[component]
        command = [python_executable(), str(target)]
    command = list(command) + list(extra_args)

    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    environment = None
    if component == "dashboard" or extra_args[:1] == ("--component-lifecycle",):
        environment = dict(os.environ, HWM_WORKER_SESSION=WORKER_SESSION)
    process = subprocess.Popen(
        command, cwd=str(APPLICATION_DIR), creationflags=creation_flags, env=environment
    )
    if component in ("dashboard", "desktop"):
        allow_foreground_window(process.pid)
    # 回收已退出的组件进程句柄，只保留仍在运行的对象。
    COMPONENT_PROCESSES[:] = [
        item for item in COMPONENT_PROCESSES if item.poll() is None
    ]
    COMPONENT_PROCESSES.append(process)
    return process


class _MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def _cursor_monitor():
    """返回鼠标所在显示器的物理矩形、工作区矩形与 DPI 缩放。"""
    if sys.platform != "win32":
        return None
    user32 = ctypes.windll.user32
    user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    user32.MonitorFromPoint.restype = wintypes.HANDLE
    point = wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(point)):
        return None
    monitor = user32.MonitorFromPoint(point, 2)  # MONITOR_DEFAULTTONEAREST
    info = _MonitorInfo()
    info.cbSize = ctypes.sizeof(_MonitorInfo)
    if not monitor or not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return None

    dpr = 1.0
    try:
        dpi_x = ctypes.c_uint()
        dpi_y = ctypes.c_uint()
        if ctypes.windll.shcore.GetDpiForMonitor(
            monitor, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)
        ) == 0 and dpi_x.value > 0:
            dpr = dpi_x.value / 96.0
    except (AttributeError, OSError):
        dpr = 1.0
    return info.rcMonitor, info.rcWork, dpr


def dashboard_splash_spec():
    """按仪表盘窗口同一套规则算出启动画面的物理像素矩形。"""
    monitor = _cursor_monitor()
    if monitor is None:
        return None
    monitor_rect, work_rect, dpr = monitor
    dip_width = (monitor_rect.right - monitor_rect.left) / dpr
    dip_height = (monitor_rect.bottom - monitor_rect.top) / dpr
    if dip_width <= 0 or dip_height <= 0:
        return None
    scale = min(dip_width / REFERENCE_WIDTH, dip_height / REFERENCE_HEIGHT)
    scale = max(MIN_UI_SCALE, min(MAX_UI_SCALE, scale))

    left = round(work_rect.left / dpr)
    top = round(work_rect.top / dpr)
    right = round(work_rect.right / dpr)
    bottom = round(work_rect.bottom / dpr)

    edge = round(24 * scale)
    minimum_width = max(1, min(round(520 * scale), right - left - edge))
    minimum_height = max(1, min(round(400 * scale), bottom - top - edge))
    max_width = max(minimum_width, right - left - edge)
    max_height = max(minimum_height, bottom - top - edge)
    saved = load_storage(STORAGE_FILE).get("dashboard_geometry")
    if (
        isinstance(saved, dict)
        and all(type(saved.get(key)) is int for key in ("x", "y", "width", "height"))
    ):
        width = min(max_width, max(minimum_width, saved["width"]))
        height = min(max_height, max(minimum_height, saved["height"]))
        x, y = saved["x"], saved["y"]
    else:
        width = min(
            max_width,
            max(minimum_width, min(round(680 * scale), round((right - left) * 0.66))),
        )
        height = min(
            max_height,
            max(minimum_height, min(round(480 * scale), round((bottom - top) * 0.62))),
        )
        x = left + ((right - left) - width) // 2
        y = top + ((bottom - top) - height) // 2
    x = min(max(left, x), max(left, right - width + 1))
    y = min(max(top, y), max(top, bottom - height + 1))

    return {
        "x": round(x * dpr),
        "y": round(y * dpr),
        "width": round(width * dpr),
        "height": round(height * dpr),
        "scale": scale,
        "dpr": dpr,
    }


def _splash_light_font():
    fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for name in ("segoeuil.ttf", "segoeui.ttf"):
        path = fonts / name
        if path.is_file():
            return path
    return None


def render_splash_bitmap(spec, path):
    """把启动画面渲染成位图，Tk 与 Qt 两侧都显示这一张。"""
    from PIL import Image, ImageDraw, ImageFont

    width, height = spec["width"], spec["height"]
    scale, dpr = spec["scale"], spec["dpr"]
    image = Image.new("RGB", (width, height), SPLASH_BACKGROUND)
    draw = ImageDraw.Draw(image)

    icon_size = max(32, round(72 * scale * dpr))
    title_size = max(12, round(20 * scale * dpr))
    gap = round(20 * scale * dpr)
    font_path = _splash_light_font()
    font = (
        ImageFont.truetype(str(font_path), title_size)
        if font_path is not None
        else ImageFont.load_default()
    )
    text_box = draw.textbbox((0, 0), SPLASH_TITLE, font=font)
    text_width = text_box[2] - text_box[0]
    text_height = text_box[3] - text_box[1]
    top = max(0, round((height - (icon_size + gap + text_height)) / 2))

    icon = Image.open(TRAY_ICON_FILE).convert("RGBA").resize(
        (icon_size, icon_size), Image.LANCZOS
    )
    image.paste(icon, (round((width - icon_size) / 2), top), icon)
    draw.text(
        (
            round((width - text_width) / 2) - text_box[0],
            top + icon_size + gap - text_box[1],
        ),
        SPLASH_TITLE,
        font=font,
        fill=SPLASH_FOREGROUND,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, "PNG")


def _run_splash_window(spec, image_path, splash_event, process):
    """在独立线程里显示 Tk 启动画面，等仪表盘首帧就绪后销毁。"""
    import tkinter as tk

    root = None
    try:
        root = tk.Tk()
        root.withdraw()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        # 启动画面只负责显示，避免显示或销毁时改变前台焦点
        root.attributes("-disabled", True)
        photo = tk.PhotoImage(file=str(image_path))
        label = tk.Label(root, image=photo, borderwidth=0, highlightthickness=0)
        label.image = photo
        label.pack()
        root.geometry(
            "{}x{}+{}+{}".format(
                spec["width"], spec["height"], spec["x"], spec["y"]
            )
        )
        root.update_idletasks()
        deadline = time.monotonic() + 8.0

        def check_dashboard_ready():
            if (
                wait_for_splash_event(splash_event, 0)
                or process.poll() is not None
                or time.monotonic() >= deadline
            ):
                root.quit()
                return
            root.after(16, check_dashboard_ready)

        if not wait_for_splash_event(splash_event, 0) and process.poll() is None:
            root.deiconify()
            root.after(0, check_dashboard_ready)
            root.mainloop()
    except (tk.TclError, OSError, RuntimeError):
        pass
    finally:
        if root is not None:
            try:
                root.destroy()
            except tk.TclError:
                pass
            # 释放轮询回调对 Tk 的引用，让解释器在创建它的线程中回收
            root = None
        close_splash_event(splash_event)


def open_dashboard_window(page=None):
    """先行显示托盘侧启动画面，再把同一张位图交给仪表盘接管。"""
    if page in ("assignment", "hwm:data/backup") or (isinstance(page, str) and page.startswith("hwm:assignment/subject:")):
        from dashboard.components.packages import active_builtin_enabled as builtin_enabled

        key = "hwm_data" if page == "hwm:data/backup" else "hwm_assignment"
        if not builtin_enabled(load_config(CONFIG_FILE), key):
            page = None
    if component_running("dashboard"):
        activate_window(f"{APP_NAME} 仪表盘", raise_on_denied=True)
        if page in ("assignment", "hwm:data/backup"):
            request_dashboard_page("archive" if page == "hwm:data/backup" else page)
        elif page:
            request_dashboard_page("route")
        return
    page_args = ["--open-page", page] if page else []
    spec = dashboard_splash_spec()
    if spec is None:
        launch_component("dashboard", page_args)
        return
    try:
        render_splash_bitmap(spec, SPLASH_IMAGE_FILE)
    except (OSError, ValueError):
        launch_component("dashboard", page_args)
        return

    splash_event = create_splash_event("dashboard")
    if splash_event is None:
        launch_component("dashboard", page_args)
        return
    try:
        process = launch_component(
            "dashboard",
            ["--splash-image", str(SPLASH_IMAGE_FILE)] + page_args,
        )
    except OSError:
        close_splash_event(splash_event)
        raise
    threading.Thread(
        target=_run_splash_window,
        args=(spec, SPLASH_IMAGE_FILE, splash_event, process),
        daemon=True,
    ).start()


def open_assignment_edit_page():
    """打开仪表盘的“编辑作业”页面。"""
    open_dashboard_window(page="assignment")


def wait_for_children_exit(timeout=5.0):
    """等待本进程启动的组件退出，超时后结束残留进程。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        running = [process for process in COMPONENT_PROCESSES if process.poll() is None]
        if not running:
            return
        time.sleep(0.1)
    running = [process for process in COMPONENT_PROCESSES if process.poll() is None]
    for process in running:
        process.terminate()
    for process in running:
        try:
            process.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            process.kill()


def wait_for_process_exit(process_id):
    if sys.platform != "win32":
        while True:
            try:
                os.kill(process_id, 0)
            except OSError:
                return
            time.sleep(0.1)

    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_bool, ctypes.c_ulong]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    process = kernel32.OpenProcess(0x00100000, False, process_id)  # SYNCHRONIZE
    if not process:
        # ERROR_INVALID_PARAMETER means the old process has already exited.
        if ctypes.windll.kernel32.GetLastError() == 87:
            return
        raise ctypes.WinError()
    try:
        kernel32.WaitForSingleObject(process, 0xFFFFFFFF)
    finally:
        kernel32.CloseHandle(process)


def wait_for_components_exit():
    if sys.platform != "win32":
        return

    kernel32 = ctypes.windll.kernel32
    kernel32.OpenEventW.argtypes = [ctypes.c_ulong, ctypes.c_bool, ctypes.c_wchar_p]
    kernel32.OpenEventW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    while True:
        running_components = []
        for component, event_name in SHUTDOWN_EVENTS.items():
            event = kernel32.OpenEventW(0x00100000, False, event_name)  # SYNCHRONIZE
            if event:
                running_components.append(component)
                kernel32.CloseHandle(event)
        if not running_components:
            return
        time.sleep(0.1)


def start_restart_helper():
    process_id = os.getpid()
    if getattr(sys, "frozen", False):
        command = [sys.executable, "--restart-after", str(process_id)]
    else:
        command = [
            python_executable(), str(Path(__file__).resolve()),
            "--restart-after", str(process_id),
        ]
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(command, cwd=str(APPLICATION_DIR), creationflags=creation_flags)


def ensure_display_running():
    if not is_display_running():
        launch_component("display")


def sync_desktop_display(watching):
    """Keep watching until both the desktop and the old display have exited."""
    if component_running("desktop"):
        if is_display_running():
            request_shutdown("display")
        return True
    set_desktop_icons_hidden(False)
    if is_display_running():
        # A quick desktop close can precede the display releasing its mutex.
        return watching
    try:
        launch_component("display")
    except OSError as error:
        show_windows_notification(f"无法启动作业显示器：{error}", "桌面")
    return False


def load_tray_click_action():
    config = load_config(CONFIG_FILE)
    action = config.get("tray_click_action", "dashboard")
    if action == "desktop":
        from dashboard.components.packages import active_builtin_enabled as builtin_enabled
        return action if builtin_enabled(config, "hwm_desktop") else "dashboard"
    return action if action in (
        "dashboard", "assignment_edit", "menu"
    ) else "dashboard"


def load_open_action():
    config = load_config(CONFIG_FILE)
    action = config.get("open_action", "dashboard")
    if action == "desktop":
        from dashboard.components.packages import active_builtin_enabled as builtin_enabled
        return action if builtin_enabled(config, "hwm_desktop") else "dashboard"
    return action if action in (
        "dashboard", "assignment_edit"
    ) else "dashboard"


def startup_prompt_needed():
    """判断启动前是否需要仪表盘全屏浮窗完成版本核对或欢迎信息"""
    registered_version = registered_app_version()
    if registered_version != APP_VERSION and not (
        registered_version is None and not is_app_registered()
    ):
        return True
    config = load_config(CONFIG_FILE)
    if all(
        isinstance(config.get(key), str) and config[key].strip()
        for key in ("school", "class")
    ):
        return False
    return not is_app_registered() or (
        registered_version == APP_VERSION and registered_install_location_differs()
    )


def _startup_prompt_result(result_file):
    try:
        payload = json.loads(result_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    result = payload.get("result")
    return result if result in ("continue", "exit") else None


def _wait_startup_prompt(process, result_file):
    try:
        while True:
            result = _startup_prompt_result(result_file)
            if result is not None:
                return result
            if process.poll() is not None:
                return _startup_prompt_result(result_file)
            time.sleep(0.05)
    finally:
        try:
            result_file.unlink(missing_ok=True)
        except OSError:
            pass


def _stop_startup_prompt_process(process):
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()


def show_startup_prompt():
    """用独立全屏浮窗完成版本核对与首次欢迎信息填写"""
    if not startup_prompt_needed():
        return True
    result_file = Path(tempfile.gettempdir()) / (
        "homework-manager-startup-{}.json".format(uuid.uuid4().hex)
    )
    try:
        process = launch_component(
            "dashboard", ["--startup-prompt", str(result_file)]
        )
    except OSError:
        return False
    if process is None:
        return False
    result = _wait_startup_prompt(process, result_file)
    _stop_startup_prompt_process(process)
    return result == "continue"


def create_tray_image():
    from PIL import Image

    if TRAY_ICON_FILE.is_file():
        try:
            with Image.open(TRAY_ICON_FILE) as icon:
                return icon.convert("RGBA")
        except (OSError, ValueError):
            pass

    from PIL import ImageDraw

    image = Image.new("RGB", (64, 64), "#315E7D")
    draw = ImageDraw.Draw(image)
    draw.rectangle((8, 8, 56, 56), outline="#8ABBD2", width=3)
    draw.text((22, 14), "H", fill="#FFFFFF")
    return image


def launch_lifecycle_host(group):
    from dashboard.components.packages import lifecycle_actions, log_lifecycle

    def report(*fields):
        log_lifecycle(APPLICATION_DIR, *fields)
    try:
        if next(lifecycle_actions(APPLICATION_DIR, group, report), None):
            return launch_component("main", ("--component-lifecycle", str(os.getpid()), group))
    except Exception as error:
        report("-", group, "-", type(error).__name__)
    return None


def shutdown_components(host=None):
    if host is None or host.poll() is not None:
        host = launch_lifecycle_host("shutdown_items")
    if host is not None:
        # A cold Qt host may still be initializing its named event.
        deadline = time.monotonic() + 13
        while host.poll() is None:
            request_shutdown("component_lifecycle")
            try:
                host.wait(timeout=0.1)
            except subprocess.TimeoutExpired:
                if time.monotonic() >= deadline:
                    from dashboard.components.packages import log_lifecycle
                    log_lifecycle(APPLICATION_DIR, "-", "shutdown_items", "-", "host_timeout")
                    host.kill()
                    break
    for component in (
        "dashboard",
        "assignment_preview", "desktop", "window_helper", "display"
    ):
        request_shutdown(component)


_SCHEDULE_SERVICE_LOCK = threading.Lock()
_SCHEDULE_SERVICE_STOP = None
_SCHEDULE_SERVICE_THREADS = []


def scheduled_push_enabled():
    from dashboard.components.packages import active_builtin_enabled as builtin_enabled

    try:
        return (
            builtin_enabled(load_config(CONFIG_FILE), "hwm_push")
            and load_push_schedule(RESOURCE_DIR) is not None
        )
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return False


def _scheduled_push_loop(stop_event):
    path = DATA_DIR / SETTINGS_NAME
    stamp = schedule = None
    last_attempt = None
    retry = False
    while not stop_event.is_set():
        delay = 30
        try:
            now = datetime.now()
            if retry or stop_event.directory_changed:
                current = _file_stamp(path)
                if current != stamp:
                    schedule = load_push_schedule(RESOURCE_DIR)
                    stamp = current
                retry = False
            sent = None
            if schedule and now.weekday() in schedule[0]:
                target = now.replace(hour=schedule[1][0], minute=schedule[1][1],
                                     second=schedule[1][2], microsecond=0)
                if now < target:
                    delay = min(delay, (target - now).total_seconds())
                elif now.replace(microsecond=0) == target and target != last_attempt:
                    last_attempt = target
                    sent = maybe_send_scheduled(RESOURCE_DIR, now)
            if now.hour == 23 and now.minute == 59:
                delay = min(delay, 60 - now.second - now.microsecond / 1_000_000)
            if (
                isinstance(sent, dict)
                and (sent.get("email") or sent.get("dingtalk") or sent.get("qmsg"))
            ):
                try:
                    update_stats(
                        RESOURCE_DIR,
                        push_count=1,
                        push_emails=sent.get("email", 0),
                        push_dingtalks=sent.get("dingtalk", 0),
                        push_qmsgs=sent.get("qmsg", 0),
                    )
                except OSError:
                    pass
        except Exception as error:
            retry = True
            delay = 1
            try:
                with (RESOURCE_DIR / "push.log").open("a", encoding="utf-8") as log:
                    log.write("{} scheduled push failed: {}\n".format(
                        datetime.now().isoformat(timespec="seconds"), type(error).__name__
                    ))
            except OSError:
                pass
        stop_event.wait(delay)


def apply_scheduled_push_service():
    """按“启用定时推送”设置启动或终止常驻定时推送服务"""
    global _SCHEDULE_SERVICE_STOP
    enabled = scheduled_push_enabled()
    with _SCHEDULE_SERVICE_LOCK:
        running = _SCHEDULE_SERVICE_STOP is not None
        if enabled and not running:
            stop_event = ScheduleWakeup(DATA_DIR)
            _SCHEDULE_SERVICE_STOP = stop_event
            thread = threading.Thread(
                target=stop_event.run, args=(_scheduled_push_loop,), daemon=True
            )
            _SCHEDULE_SERVICE_THREADS[:] = [item for item in _SCHEDULE_SERVICE_THREADS if item.is_alive()]
            _SCHEDULE_SERVICE_THREADS.append(thread)
            thread.start()
        elif not enabled and running:
            _SCHEDULE_SERVICE_STOP.set()
            _SCHEDULE_SERVICE_STOP = None


def stop_scheduled_push_service():
    global _SCHEDULE_SERVICE_STOP
    with _SCHEDULE_SERVICE_LOCK:
        if _SCHEDULE_SERVICE_STOP is not None:
            _SCHEDULE_SERVICE_STOP.set()
            _SCHEDULE_SERVICE_STOP = None
        threads = _SCHEDULE_SERVICE_THREADS[:]
        _SCHEDULE_SERVICE_THREADS.clear()
    for thread in threads:
        thread.join()


def main():
    enable_high_dpi()
    main_mutex = acquire_mutex(MAIN_MUTEX_NAME)
    if main_mutex is False:
        # 已有实例在运行：按“打开 Homework Manager 时”的设置打开窗口。
        request_main_action("open")
        return
    if not show_startup_prompt():
        return
    pystray = importlib.import_module("pystray")
    main_control_events = create_main_control_events()
    if DATA_DIR.is_dir() and not is_app_registered():
        try:
            register_app()
        except OSError as error:
            from tkinter import messagebox
            messagebox.showerror("应用注册失败", str(error))
            return
    initialize_data_directory(RESOURCE_DIR)
    from dashboard.components.packages import builtin_registry, builtin_enabled, read_enabled_components
    config = load_config(CONFIG_FILE)
    # 同一轮应用运行中，从托盘或仪表盘重新打开桌面也沿用启动时的设置
    os.environ["HWM_DESKTOP_SETTINGS"] = json.dumps(
        {key: config[key] for key in DESKTOP_RESTART_KEYS}, ensure_ascii=False, separators=(",", ":")
    )
    os.environ["HWM_ACTIVE_BUILTINS"] = json.dumps(
        [key for key in builtin_registry() if builtin_enabled(config, key)]
    )
    try:
        active_components = read_enabled_components(DATA_DIR / "components_enabled.json")
    except (OSError, ValueError):
        active_components = set()
    os.environ["HWM_ACTIVE_COMPONENTS"] = json.dumps(sorted(active_components))
    try:
        register_uninstall_entry()
    except OSError:
        pass
    try:
        record_first_launch(RESOURCE_DIR)
    except OSError:
        pass
    reset_assignment_if_new_day()
    write_storage_timestamp()
    desktop_active = component_running("desktop")
    if not desktop_active:
        set_desktop_icons_hidden(False)
        ensure_display_running()
        if load_config(CONFIG_FILE).get("auto_start_desktop", False):
            try:
                launch_component("desktop")
            except OSError as error:
                show_windows_notification(f"无法启动桌面：{error}", "桌面")
    tray_click_action = load_tray_click_action()

    housekeeping_stop = threading.Event()
    erase_data = threading.Event()

    def housekeeping_loop():
        delay = STORAGE_WRITE_INTERVAL_SECONDS
        while not housekeeping_stop.wait(delay):
            try:
                write_storage_timestamp()
                delay = STORAGE_WRITE_INTERVAL_SECONDS
            except OSError:
                delay = 1

    housekeeping_thread = threading.Thread(target=housekeeping_loop, daemon=True)
    housekeeping_thread.start()
    apply_scheduled_push_service()

    lifecycle_host = launch_lifecycle_host("startup_items")
    stopping = threading.Lock()

    def open_dashboard(_icon=None, _item=None):
        open_dashboard_window()

    def open_assignment_edit(_icon=None, _item=None):
        open_assignment_edit_page()

    def open_assignment_preview(_icon=None, _item=None):
        launch_component("assignment_preview")

    def open_default_window():
        action = load_open_action()
        if action == "assignment_edit":
            open_assignment_edit_page()
        elif action == "desktop":
            launch_component("desktop")
        else:
            open_dashboard()

    def stop_hwm(icon, restart=False, erase=False):
        if not stopping.acquire(blocking=False):
            return
        if restart:
            start_restart_helper()
        if erase:
            erase_data.set()
        housekeeping_stop.set()
        housekeeping_thread.join()
        stop_scheduled_push_service()
        shutdown_components(lifecycle_host)
        if not erase:
            try:
                write_storage_timestamp()
            except OSError:
                pass
        icon.stop()

    def exit_hwm(icon, _item=None):
        stop_hwm(icon)

    def restart_hwm(icon, _item=None):
        stop_hwm(icon, restart=True)

    def wait_for_control_action():
        watching_desktop = desktop_active
        while True:
            action = (wait_for_main_action(main_control_events, 300) if watching_desktop
                      else wait_for_main_action(main_control_events))
            if not action or action == "stop":
                return
            if action == "exit":
                exit_hwm(icon)
                return
            if action == "erase_data":
                stop_hwm(icon, erase=True)
                return
            if action == "restart":
                restart_hwm(icon)
                return
            if action == "open":
                open_default_window()
            if action == "dashboard":
                open_dashboard()
            if action == "dashboard_page":
                page = read_dashboard_page_request(CONFIG_FILE)
                if page:
                    open_dashboard_window(page=page)
            if action == "schedule":
                apply_scheduled_push_service()
            if action in ("desktop_started", "timeout") and not stopping.locked():
                watching_desktop = sync_desktop_display(watching_desktop)

    def on_icon_stop(_icon):
        stop_main_control_wait(main_control_events)
        control_thread.join()
        close_main_control_events(main_control_events)

    menu_action_handlers = {
        "dashboard": open_dashboard,
        "assignment_edit": open_assignment_edit,
        "assignment_preview": open_assignment_preview,
        "desktop": lambda _icon, _item: launch_component("desktop"),
        "restart": restart_hwm,
        "exit": exit_hwm,
    }
    default_menu_actions = {
        "dashboard": tray_click_action == "dashboard",
        "assignment_edit": tray_click_action == "assignment_edit",
        "desktop": tray_click_action == "desktop",
    }
    def invoke_component_tray(package_id, item_id):
        path = None
        try:
            directory = DATA_DIR / "tray_requests"
            directory.mkdir(parents=True, exist_ok=True)
            path = directory / (uuid.uuid4().hex + ".json")
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps({"package": package_id, "item": item_id,
                                             "time": time.time()}), encoding="utf-8")
            os.replace(temporary, path)
            open_dashboard_window()
            def check_request():
                time.sleep(30)
                try:
                    if path.exists():
                        path.unlink()
                        show_windows_notification("仪表盘未能及时处理组件托盘操作", "组件操作失败")
                except OSError:
                    pass
            threading.Thread(target=check_request, daemon=True, name="tray-request-timeout").start()
        except (OSError, ValueError) as error:
            if path is not None:
                try:
                    path.unlink(missing_ok=True)
                    path.with_suffix(".tmp").unlink(missing_ok=True)
                except OSError:
                    pass
            show_windows_notification(f"无法执行组件托盘选项：{error}", "组件操作失败")

    def build_tray_menu(config):
        from dashboard.components.packages import available_tray_items, active_builtin_enabled as builtin_enabled

        components = available_tray_items(
            APPLICATION_DIR / "components", DATA_DIR / "components_enabled.json",
            DATA_DIR / "component_permissions.json",
        )
        order, visible = normalize_tray_menu_preferences(config, components)
        defaults = default_menu_actions.copy()
        if not builtin_enabled(config, "hwm_assignment"):
            order = [key for key in order if key != "assignment_edit"]
            if defaults["assignment_edit"]:
                defaults["dashboard"] = True
        if not builtin_enabled(config, "hwm_preview"):
            order = [key for key in order if key != "assignment_preview"]
        if not builtin_enabled(config, "hwm_desktop"):
            order = [key for key in order if key != "desktop"]
            if defaults["desktop"]:
                defaults["dashboard"] = True
        labels = dict(TRAY_MENU_ACTIONS)
        handlers = dict(menu_action_handlers)
        def component_handler(package_id, item_id):
            def handle(_icon, _item):
                invoke_component_tray(package_id, item_id)
            return handle
        for key, package, item in components:
            labels[key] = f"{package.name}：{item['name']}"
            handlers[key] = component_handler(package.id, item["id"])
        signature = tuple((key, labels[key], key in visible) for key in order)
        menu = pystray.Menu(*[
            pystray.MenuItem(labels[key], handlers[key],
                             default=defaults.get(key, False),
                             visible=key in visible)
            for key in order
        ])
        return menu, signature

    package_watch = ComponentDirectoryWatch(APPLICATION_DIR / "components")
    menu_reload = create_config_reload_event("tray")
    menu_config = load_config(CONFIG_FILE)

    def menu_inputs():
        paths = (
            DATA_DIR / "components_enabled.json", DATA_DIR / "component_permissions.json"
        )
        if not menu_reload:
            paths += (CONFIG_FILE,)
        return tuple(_file_stamp(path) for path in paths)

    try:
        package_watch.changed()
        menu_stamp = menu_inputs()
        menu, menu_signature = build_tray_menu(menu_config)
    except (OSError, ValueError, TypeError):
        menu_stamp = None
        menu = pystray.Menu(*[pystray.MenuItem(label, menu_action_handlers[key])
                              for key, label in TRAY_MENU_ACTIONS if key != "desktop"])
        menu_signature = None
    icon = pystray.Icon("HomeworkManager", create_tray_image(), APP_NAME, menu)

    def refresh_tray_menu(stop_event):
        nonlocal menu_signature, menu_stamp, menu_config
        reload_config = False
        # components 尚未创建时，监听上级目录以便在首次安装时接管
        parent_watch = ComponentDirectoryWatch(APPLICATION_DIR, recursive=False)
        try:
            while not stop_event.is_set():
                try:
                    if reload_config:
                        menu_config = load_config(CONFIG_FILE)
                        menu_stamp = None
                    if not package_watch.handle:
                        parent_watch.changed()
                    changed = package_watch.changed()
                    if package_watch.handle:
                        parent_watch.close()
                    stamp = menu_inputs()
                    if changed or stamp != menu_stamp:
                        if not menu_reload:
                            menu_config = load_config(CONFIG_FILE)
                        menu_stamp = None
                        new_menu, signature = build_tray_menu(menu_config)
                        if signature != menu_signature:
                            icon.menu = new_menu
                            menu_signature = signature
                        menu_stamp = stamp
                except (OSError, ValueError, TypeError):
                    menu_stamp = None
                handle = package_watch.handle or parent_watch.handle
                reload_config = stop_event.wait(
                    None if handle and menu_stamp is not None else 2,
                    extra_handle=handle, reload_event=menu_reload,
                )
        finally:
            close_config_reload_event(menu_reload)
            package_watch.close()
            parent_watch.close()

    if tray_click_action == "menu":
        try:
            from pystray._util import win32 as _pystray_win32
            original_notify = icon._message_handlers[_pystray_win32.WM_NOTIFY]

            def notify_showing_menu(wparam, lparam):
                if lparam == _pystray_win32.WM_LBUTTONUP:
                    lparam = _pystray_win32.WM_RBUTTONUP
                return original_notify(wparam, lparam)

            icon._message_handlers[_pystray_win32.WM_NOTIFY] = notify_showing_menu
        except (AttributeError, ImportError, KeyError):
            pass

    control_thread = threading.Thread(target=wait_for_control_action, daemon=True)
    control_thread.start()
    menu_stop = ScheduleWakeup(DATA_DIR)
    menu_thread = threading.Thread(target=menu_stop.run, args=(refresh_tray_menu,),
                                   daemon=True, name="tray-menu-refresh")
    menu_thread.start()
    if "--autostart" not in sys.argv:
        open_default_window()
    try:
        icon.run()
    finally:
        menu_stop.set()
        menu_thread.join()
        on_icon_stop(icon)
    wait_for_children_exit()
    if erase_data.is_set():
        wait_for_components_exit()
        try:
            update_display_startup(False)
            remove_app_registration()
            if DATA_DIR.exists():
                shutil.rmtree(DATA_DIR)
            for path in (RESOURCE_DIR / "push.log", RESOURCE_DIR / "crash.log", SPLASH_IMAGE_FILE):
                path.unlink(missing_ok=True)
        except (OSError, ValueError) as error:
            from tkinter import messagebox
            messagebox.showerror("移除数据失败", "部分数据可能已移除，请检查后重试\n{}".format(error))


def run_entry_point():
    if len(sys.argv) == 2:
        from runtime import handle_window_notification
        if handle_window_notification(sys.argv[1]):
            return
    if len(sys.argv) == 4 and sys.argv[1] == "--window-helper":
        from desktop_window_rules import run_window_helper
        enable_high_dpi()
        run_window_helper(sys.argv[2], sys.argv[3])
        return
    if len(sys.argv) == 4 and sys.argv[1] == "--component-lifecycle":
        if sys.argv[3] not in ("startup_items", "shutdown_items") or not os.environ.get("HWM_WORKER_SESSION"):
            return
        from dashboard.components.lifecycle import run_host
        run_host(APPLICATION_DIR, int(sys.argv[2]), sys.argv[3] == "shutdown_items", wait_for_process_exit)
        return
    archive_actions = {APP_ID.lower() + ":archive-open": "open", APP_ID.lower() + ":archive-ack": "ack", APP_ID.lower() + ":archive-restart": "restart", APP_ID.lower() + ":archive-later": "later"}
    for argument in sys.argv[1:]:
        action = argument.lower().rstrip("/")
        if action in archive_actions:
            if archive_actions[action] in ("open", "ack"):
                try:
                    update_storage(STORAGE_FILE, {"settings_archive_notice_shown": True})
                except (OSError, TypeError, ValueError):
                    pass
            if archive_actions[action] == "open":
                open_dashboard_window(page="hwm:data/backup")
            elif archive_actions[action] == "restart":
                request_main_action("restart")
            return
    if len(sys.argv) == 4 and sys.argv[1] == "--component-elevated":
        from dashboard.components.elevated import run_elevated
        raise SystemExit(run_elevated(sys.argv[2], sys.argv[3]))

    if len(sys.argv) == 2 and handle_export_location_notification(sys.argv[1]):
        return

    restart_action = APP_ID.lower() + ":restart"
    if any(argument.lower().rstrip("/") == restart_action for argument in sys.argv[1:]):
        request_main_action("restart")
        return

    if "--restart-after" in sys.argv:
        index = sys.argv.index("--restart-after")
        if index + 1 >= len(sys.argv):
            raise ValueError("缺少需要等待退出的进程编号")
        wait_for_process_exit(int(sys.argv[index + 1]))
        wait_for_components_exit()
        launch_component("main")
        return

    if getattr(sys, "frozen", False) and "--component" in sys.argv:
        component_index = sys.argv.index("--component")
        if component_index + 1 >= len(sys.argv):
            raise ValueError("缺少组件名称")
        component = sys.argv[component_index + 1]
        component_modules = {
            "display": "display",
            "dashboard": "dashboard_app",
            "assignment_preview": "preview",
            "desktop": "desktop",
        }
        if component not in component_modules:
            raise ValueError("未知组件: {}".format(component))
        module = importlib.import_module(component_modules[component])
        module.main()
    else:
        main()


if __name__ == "__main__":
    try:
        run_entry_point()
    except Exception:
        import traceback

        crash_log = RESOURCE_DIR / "crash.log"
        try:
            crash_log.write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        raise
