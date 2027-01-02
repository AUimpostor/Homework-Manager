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

"""应用启动时的版本核对与首次欢迎全屏浮窗"""

import json
import os
import re
import subprocess
import time
import math
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, QTimer
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QWidget

from appIdentity import (
    is_app_registered,
    register_app,
    register_uninstall_entry,
    registered_app_version,
    registered_install_location,
    registered_install_location_differs,
    registered_uninstall_command,
)
from appInfo import APP_NAME, APP_VERSION
from config import (
    DEFAULT_CONFIG,
    DISPLAY_ANIMATION_REGISTRY,
    TRAY_MENU_ACTIONS,
    data_directory,
    default_assignment_data,
    initialize_custom_params,
    load_config,
    load_stats,
    save_assignment_data,
    save_config,
)
from dashboard.builtin_pages import _load_dashboard_entries
from dashboard.constants import ACCENT
from dashboard.popup import PopupHost
from dashboard.resources import APPLICATION_DIR, CONFIG_FILE, LICENSE_BUNDLE_DIR
from dashboard.scaling import _target_screen, compute_ui_scale
from dashboard.widgets.inputs import SensitiveLineEdit, SettingsComboBox, SettingsLineEdit, SettingsSwitch, SettingsTimeEdit
from dashboard.widgets.display_range import DisplayRangePicker
from dashboard.window_effects import InputGuard
from runtime import update_display_startup


class PromptHost(QWidget, PopupHost):
    """不创建完整仪表盘的轻量全屏浮窗宿主"""

    def __init__(self):
        super().__init__(None)
        self._target_screen = _target_screen()
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._scale = compute_ui_scale(self._target_screen)
        self._input_guard = InputGuard(self)
        self._popup_layer = None
        if self._target_screen is not None:
            self.setGeometry(self._target_screen.geometry())
            self._target_screen.geometryChanged.connect(self._sync_geometry)
        self.show()

    def _sync_geometry(self, *_args):
        if self._target_screen is not None:
            self.setGeometry(self._target_screen.geometry())

    def screen(self):
        if self._target_screen is not None:
            return self._target_screen
        return super().screen()


class StartupPrompt:
    """用全屏顶层浮窗完成首次欢迎与注册表版本核对"""

    def __init__(self, window, result_file):
        self.window = window
        self.result_file = Path(result_file)
        self.result = None

    def start(self):
        registered_version = registered_app_version()
        if registered_version != APP_VERSION and not (
            registered_version is None and not is_app_registered()
        ):
            self._show_registry_mismatch(registered_version)
            return
        first_launch_pending = not load_stats(APPLICATION_DIR)["first_launch_at"]
        if (registered_version == APP_VERSION and is_app_registered()
                and first_launch_pending and registered_install_location_differs()):
            self._show_registry_mismatch(registered_version, same_version=True)
            return
        if not self._show_welcome(force=False):
            self._finish("continue")

    def _attach(self, popup):
        popup.closed.connect(self._popup_closed)
        return popup

    def _popup_closed(self):
        if self.result is None:
            self._finish("exit")

    def _show_registry_mismatch(self, registered_version, same_version=False):
        if same_version:
            message = (
                f"此电脑已注册另一个相同版本的 {APP_NAME}\n\n"
                "已注册位置：{}\n当前位置：{}\n\n"
                "请选择卸载之前的版本、覆写注册表数据或退出"
            ).format(registered_install_location(), APPLICATION_DIR)
        else:
            message = (
                f"此电脑已注册的 {APP_NAME} 版本与当前程序不同\n\n"
                "已注册版本：{}\n当前程序版本：{}\n\n"
                "请选择卸载之前的版本、覆写注册表数据或退出"
            ).format(registered_version or "未知（注册表版本值缺失）", APP_VERSION)
        entries = _load_dashboard_entries("popup/registry_mismatch.json", {
            "message": message,
            "exit": lambda: self._finish("exit"),
            "uninstall": self._uninstall_previous,
            "overwrite": self._overwrite_registry,
            "accent": ACCENT,
        })
        popup = self.window.show_top_level_popup(
            f"{APP_NAME} 有另一个相同版本" if same_version else f"{APP_NAME} 版本不一致",
            entries=entries,
            fullscreen=True,
            width=round(620 * self.window._scale),
            height=round(360 * self.window._scale),
        )
        self._attach(popup)

    def _overwrite_registry(self):
        try:
            register_uninstall_entry()
        except OSError as error:
            self._show_exit_error("注册表更新失败", str(error))
            return
        if not self._show_welcome(force=True):
            self._finish("continue")

    def _uninstall_previous(self):
        command = registered_uninstall_command()
        if not command:
            self._show_exit_error("无法卸载", "注册表中没有找到之前版本的卸载程序")
            return
        try:
            result = subprocess.run(command, cwd=str(APPLICATION_DIR), shell=False)
        except OSError as error:
            self._show_exit_error("无法启动卸载程序", str(error))
            return
        if result.returncode != 0:
            self._show_exit_error(
                "卸载未完成",
                "之前版本的卸载程序已退出，退出代码：{}".format(result.returncode),
            )
            return
        self._finish("exit")

    def _show_exit_error(self, title, message):
        entries = [
            {"type": "text", "text": message},
            {"type": "actions", "footer": True, "buttons": [
                {"label": "确定", "callback": lambda: self._finish("exit"), "color": ACCENT},
            ]},
        ]
        layer = self.window._popup_layer
        if layer is not None and layer.isVisible():
            layer.replace_current_page(title, entries, animate=True)
            return
        self._attach(self.window.show_top_level_popup(
            title,
            entries=entries,
            fullscreen=True,
            width=round(520 * self.window._scale),
            height=round(300 * self.window._scale),
        ))

    def _show_welcome(self, force):
        if load_stats(APPLICATION_DIR)["first_launch_at"]:
            return False
        config = load_config(CONFIG_FILE)
        self._guide_config = config
        self._guide_vault_password = None
        self._show_guide_start()
        return True

    def _show_guide_start(self):
        entries = _load_dashboard_entries("popup/welcome.json", {
            "license": self._open_guide_license,
            "exit": lambda: self._finish("exit"),
            "next": self._show_guide_program,
            "accent": ACCENT,
        })
        title = f"欢迎使用 {APP_NAME}"
        width = round(720 * self.window._scale)
        height = round(540 * self.window._scale)
        layer = self.window._popup_layer
        if layer is not None and layer.isVisible():
            layer.replace_current_page(
                title, entries, width=width, height=height, animate=True
            )
        else:
            self._attach(self.window.show_top_level_popup(
                title,
                entries=entries,
                fullscreen=True,
                width=width,
                height=height,
            ))

    def _open_guide_license(self):
        path = LICENSE_BUNDLE_DIR / "LICENSE.md"
        if not path.is_file():
            path = APPLICATION_DIR / "LICENSE.md"
        if not path.is_file() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.window.show_message_popup("无法打开", "无法打开本地许可证副本")

    def _show_guide_program(self):
        config = self._guide_config
        startup = SettingsSwitch()
        startup.setChecked(bool(config.get("auto_start_display", DEFAULT_CONFIG["auto_start_display"])))
        startup.toggled.connect(lambda value: config.update(auto_start_display=value))

        def combo(key, choices):
            control = SettingsComboBox()
            current = config.get(key, DEFAULT_CONFIG[key])
            for value, label in choices:
                control.addItem(label, value)
            if control.findData(current) < 0:
                control.addItem("Homework Manager 桌面" if current == "desktop" else str(current), current)
            control.setCurrentIndex(control.findData(current))
            control.currentIndexChanged.connect(lambda _index: config.update({key: control.currentData()}))
            return control

        open_action = combo("open_action", (("dashboard", "仪表盘"), ("assignment_edit", "编辑作业")))
        tray_action = combo("tray_click_action", tuple(item for item in TRAY_MENU_ACTIONS if item[0] != "desktop") + (("menu", "托盘菜单"),))
        entries = [
            {"type": "item", "label": "开机启动", "note": "随 Windows 启动 Homework Manager", "control": startup},
            {"type": "item", "label": "打开应用时", "control": open_action},
            {"type": "item", "label": "点击托盘图标时", "control": tray_action},
            {"type": "actions", "footer": True, "buttons": [
                {"label": "上一步", "callback": self.window._popup_layer.go_back},
                {"label": "下一步", "callback": self._show_guide_unattended, "color": ACCENT},
            ]},
        ]
        self.window._popup_layer.push_page(
            "设置程序", entries, width=round(720 * self.window._scale),
            height=round(540 * self.window._scale),
        )

    def _show_guide_unattended(self):
        config = self._guide_config
        enabled = SettingsSwitch()
        enabled.setChecked(config.get("auto_shutdown_enabled", DEFAULT_CONFIG["auto_shutdown_enabled"]) is True)
        enabled.toggled.connect(lambda value: config.update(auto_shutdown_enabled=value))
        shutdown_time = SettingsTimeEdit(self.window)
        shutdown_time.setText(str(config.get("auto_shutdown_time", DEFAULT_CONFIG["auto_shutdown_time"])))
        shutdown_time.textChanged.connect(lambda value: config.update(auto_shutdown_time=value))

        def next_page():
            if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", shutdown_time.text()):
                self.window.show_message_popup("设置无效", "自动关机时间请输入有效的小时和分钟，例如 23:30")
                return
            self._show_guide_display()

        entries = [
            {"type": "text", "text": "在设定时间显示关机提示，一分钟后自动关机，可在提示中取消"},
            {"type": "item", "label": "自动关机", "control": enabled},
            {"type": "item", "label": "自动关机时间", "control": shutdown_time},
            {"type": "actions", "footer": True, "buttons": [
                {"label": "上一步", "callback": self.window._popup_layer.go_back},
                {"label": "下一步", "callback": next_page, "color": ACCENT},
            ]},
        ]
        self.window._popup_layer.push_page(
            "设置无人值守", entries, width=round(720 * self.window._scale),
            height=round(540 * self.window._scale),
        )

    def _show_guide_display(self):
        config = self._guide_config
        animation = SettingsComboBox()
        for key, spec in DISPLAY_ANIMATION_REGISTRY.items():
            animation.addItem(spec["label"], key)
        index = animation.findData(config.get("display_animation", DEFAULT_CONFIG["display_animation"]))
        animation.setCurrentIndex(max(0, index))
        animation.currentIndexChanged.connect(
            lambda _index: config.update(display_animation=animation.currentData())
        )
        entries = [
            {"type": "text", "text": "作业浮窗将会常驻在桌面上用于展示作业信息\n\n选择作业浮窗在屏幕上的显示区域，以及作业超出区域时使用的转换动画\n之后可在设置中继续调整"},
            {"type": "actions", "buttons": [
                {"label": "选择显示区域", "callback": self._select_guide_range, "color": ACCENT},
            ]},
            {"type": "item", "label": "转换动画", "control": animation},
            {"type": "actions", "footer": True, "buttons": [
                {"label": "上一步", "callback": self.window._popup_layer.go_back},
                {"label": "下一步", "callback": self._show_guide_school, "color": ACCENT},
            ]},
        ]
        self.window._popup_layer.push_page(
            "设置作业浮窗", entries, width=round(720 * self.window._scale),
            height=round(540 * self.window._scale),
        )

    def _select_guide_range(self):
        keys = tuple(f"display_range_{side}_percent" for side in ("left", "right", "top", "bottom"))
        defaults = tuple(DEFAULT_CONFIG[key] for key in keys)
        bounds = tuple(self._guide_config.get(key, DEFAULT_CONFIG[key]) for key in keys)
        picker = DisplayRangePicker(bounds, defaults, self.window._scale, self.window)

        def finish(result):
            if result == picker.DialogCode.Accepted:
                self._guide_config.update(zip(keys, picker.bounds))
            picker.deleteLater()
            self.window.show()

        picker.finished.connect(finish)
        self.window.hide()
        picker.showFullScreen()
        picker.activateWindow()

    def _show_guide_finish(self):
        entries = [
            {"type": "text", "text": "**Homework Manager 准备就绪**\n\n刚刚你写入的内容将会被应用"},
            {"type": "actions", "footer": True, "buttons": [
                {"label": "上一步", "callback": self.window._popup_layer.go_back},
                {"label": "完成", "callback": self._complete_guide, "color": ACCENT},
            ]},
        ]
        self.window._popup_layer.push_page(
            "准备开始", entries, width=round(720 * self.window._scale),
            height=round(540 * self.window._scale),
        )

    def _show_guide_school(self):
        school = SettingsLineEdit(str(self._guide_config.get("school", "")))
        class_name = SettingsLineEdit(str(self._guide_config.get("class", "")))
        school.textChanged.connect(lambda value: self._guide_config.update(school=value.strip()))
        class_name.textChanged.connect(lambda value: self._guide_config.update({"class": value.strip()}))
        entries = [
            {"type": "text", "text": "学校和班级可以留空，之后可在设置中修改\n我们建议你现在填写，以免之后某些地方（如邮件格式）无法引用学校和班级"},
            {"type": "item", "label": "学校", "control": school},
            {"type": "item", "label": "班级", "control": class_name},
            {"type": "actions", "footer": True, "buttons": [
                {"label": "上一步", "callback": self.window._popup_layer.go_back},
                {"label": "下一步", "callback": self._show_guide_colors, "color": ACCENT},
            ]},
        ]
        self.window._popup_layer.push_page(
            "填写学校和班级", entries, width=round(720 * self.window._scale),
            height=round(540 * self.window._scale),
        )

    def _show_guide_colors(self):
        config = self._guide_config

        def combo(key, choices):
            control = SettingsComboBox()
            for value, label in choices:
                control.addItem(label, value)
            control.setCurrentIndex(control.findData(config.get(key, DEFAULT_CONFIG[key])))
            control.currentIndexChanged.connect(lambda _index: config.update({key: control.currentData()}))
            return control

        overall = combo("dashboard_color", (
            ("windows", "Windows（默认）"), ("light", "亮色"), ("dark", "深色"),
        ))
        accent_choices = [
            ("preset", "当前整体预设（默认）"), ("windows", "Windows"),
            ("light", "亮色"), ("dark", "深色"),
        ]
        if config.get("dashboard_accent") == "custom":
            accent_choices.append(("custom", "自定义"))
        accent = combo("dashboard_accent", accent_choices)
        entries = [
            {"type": "text", "text": "这些更改会在程序重启后生效\n之后可在设置中继续调整颜色"},
            {"type": "item", "label": "整体", "control": overall},
            {"type": "item", "label": "强调色", "control": accent},
            {"type": "actions", "footer": True, "buttons": [
                {"label": "上一步", "callback": self.window._popup_layer.go_back},
                {"label": "下一步", "callback": self._show_guide_vault, "color": ACCENT},
            ]},
        ]
        self.window._popup_layer.push_page(
            "设置颜色", entries, width=round(720 * self.window._scale),
            height=round(540 * self.window._scale),
        )

    def _show_guide_vault(self):
        entries = [
            {"type": "text", "text": "你可以提前设置密码以免之后受到打扰"},
            {"type": "title", "label": "凭据库密码", "children": []},
            {"type": "actions", "buttons": [
                {"label": "设置凭据库密码", "callback": self._show_vault_setup, "color": ACCENT},
            ]},
            {"type": "actions", "footer": True, "buttons": [
                {"label": "上一步", "callback": self.window._popup_layer.go_back},
                {"label": "下一步", "callback": self._show_guide_update, "color": ACCENT},
            ]},
        ]
        self.window._popup_layer.push_page(
            "设置密码", entries, width=round(720 * self.window._scale),
            height=round(540 * self.window._scale),
        )

    def _show_guide_update(self):
        config = self._guide_config
        channel = SettingsComboBox()
        for value, label in (("off", "关闭"), ("stable", "正式版"), ("preview", "正式版和预发布版")):
            channel.addItem(label, value)
        channel.setCurrentIndex(channel.findData(config.get("update_channel", DEFAULT_CONFIG["update_channel"])))
        channel.currentIndexChanged.connect(lambda _index: config.update(update_channel=channel.currentData()))
        entries = [
            {"type": "text", "text": "启动时检查所选渠道的新版本并发送通知，更新不会自动下载或安装"},
            {"type": "item", "label": "启动时检查更新", "control": channel},
            {"type": "actions", "footer": True, "buttons": [
                {"label": "上一步", "callback": self.window._popup_layer.go_back},
                {"label": "下一步", "callback": self._show_guide_finish, "color": ACCENT},
            ]},
        ]
        self.window._popup_layer.push_page(
            "设置自动更新", entries, width=round(720 * self.window._scale),
            height=round(540 * self.window._scale),
        )

    def _complete_guide(self):
        config = self._guide_config
        self._save_welcome(config, config.get("school", ""), config.get("class", ""),
                           config.get("auto_start_display", False))

    def _save_welcome(self, config, school, class_name, auto_start):
        config = dict(config)
        config["school"] = school
        config["class"] = class_name
        config["auto_start_display"] = bool(auto_start)
        try:
            if self._guide_vault_password is not None:
                from subscriptionService import manage_vault
                manage_vault(APPLICATION_DIR, new=self._guide_vault_password)
                self._guide_vault_password = None
            save_config(CONFIG_FILE, config)
            initialize_custom_params(APPLICATION_DIR)
            assignment_file = data_directory(APPLICATION_DIR) / "assignment.json"
            if not assignment_file.is_file():
                save_assignment_data(assignment_file, default_assignment_data(config))
            register_app()
            update_display_startup(bool(auto_start))
        except (OSError, ValueError, TypeError) as error:
            self.window.show_message_popup("保存或应用注册失败", str(error))
            return
        self._finish("continue")

    def _show_vault_setup(self):
        password = SensitiveLineEdit()
        confirmation = SensitiveLineEdit()

        def save():
            if password.text() != confirmation.text():
                self.window.show_message_popup("无法保存", "两次输入的凭据库密码不一致")
                return
            if not password.text():
                self.window.show_message_popup("无法保存", "凭据库密码不能为空")
                return
            self._guide_vault_password = password.text()
            self.window._popup_layer.go_back()

        entries = [
            {"type": "item", "label": "凭据库密码", "control": password},
            {"type": "item", "label": "确认凭据库密码", "control": confirmation},
            {"type": "actions", "footer": True, "buttons": [
                {"label": "取消", "callback": self.window._popup_layer.go_back},
                {"label": "确定", "callback": save, "color": ACCENT},
            ]},
        ]
        self.window._popup_layer.push_page(
            "设置凭据库密码", entries,
            width=round(720 * self.window._scale),
            height=round(540 * self.window._scale),
        )

    def _finish(self, result):
        if self.result is not None:
            return
        self.result = result
        self._write_result(result)
        layer = self.window._popup_layer
        if layer is not None and layer.isVisible():
            layer.closed.connect(QApplication.instance().quit)
            layer.close_popup()
            return
        QApplication.instance().quit()

    def _write_result(self, result):
        payload = json.dumps({"result": result}, ensure_ascii=False)
        temporary = self.result_file.with_name(self.result_file.name + ".tmp")
        try:
            self.result_file.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(payload, encoding="utf-8")
            os.replace(temporary, self.result_file)
        except OSError:
            try:
                temporary.unlink(missing_ok=True)
                self.result_file.write_text(payload, encoding="utf-8")
            except OSError:
                pass


def confirm_data_upgrade(report):
    from dashboard.releases import impact_summary, update_details_link

    app = QApplication.instance() or QApplication([])
    host = PromptHost()
    message = impact_summary(report["impacts"])
    destructive = any(item["level"] == "destructive" for item in report["impacts"])
    approved = False

    def approve():
        nonlocal approved
        approved = True
        popup.close_popup()

    def page(title, text, action, label):
        return host.show_top_level_popup(title, fullscreen=True, entries=[
            {"type": "text", "text": text},
            *([update_details_link(host, report)] if action is confirm else []),
            {"type": "actions", "footer": True, "buttons": [
                {"label": "取消", "callback": host.close_popup_page},
                {"label": label, "callback": action, "color": ACCENT},
            ]},
        ])

    def confirm():
        page("升级会导致数据丢失或功能移除" if destructive else "确认升级数据",
             "将备份原数据并迁移到当前版本，旧程序无法使用迁移后的数据\n\n" + message,
             approve, "我已了解，继续升级" if destructive else "立即升级")

    popup = page("我们发现了一些旧版本的数据", f"预计将会执行 {report['changes']} 项变更\n\n" + message, confirm, "继续升级")
    popup.closed.connect(app.quit)
    app.exec()
    host.close()
    return approved


def run_error_prompt(title, message):
    """主程序启动或退出失败时没有仪表盘可承载提示"""
    app = QApplication.instance() or QApplication([])
    host = PromptHost()
    popup = host.show_message_popup(title, message, fullscreen=True)
    popup.closed.connect(app.quit)
    return app.exec()


def run_auto_shutdown_prompt():
    """显示关机倒计时，仅向调度进程返回用户选择"""
    app = QApplication.instance() or QApplication([])
    host = PromptHost()
    body = {"type": "text", "text": ""}
    result = 0

    def finish(choice):
        nonlocal result
        if popup._closing_popup:
            return
        result = choice
        timer.stop()
        popup.close_popup()

    popup = host.show_top_level_popup(
        "打扰一下，呃，这里现在还有人吗？", fullscreen=True, entries=[
            body,
            {"type": "actions", "footer": True, "buttons": [
                {"label": "不要关机，并转到自动关机设置", "callback": lambda: finish(11)},
                {"label": "不要关机", "callback": lambda: finish(0)},
                {"label": "现在关机", "callback": lambda: finish(10), "color": ACCENT},
            ]},
        ],
    )
    popup.closed.connect(lambda: app.exit(result))
    deadline = time.monotonic() + 60
    timer = QTimer(host)
    timer.setInterval(200)

    def refresh():
        if popup._closing_popup:
            timer.stop()
            return
        remaining = max(0, math.ceil(deadline - time.monotonic()))
        body["widget"].setText(
            f"现在已经 {datetime.now():%H:%M} 了，我们将会在 {remaining} 秒后为你们自动关机"
        )
        if remaining == 0:
            finish(10)

    timer.timeout.connect(refresh)
    refresh()
    timer.start()
    result = app.exec()
    timer.stop()
    host.close()
    return result


def run_startup_prompt(result_file):
    app = QApplication.instance()
    host = PromptHost()
    prompt = StartupPrompt(host, result_file)
    prompt.start()
    if prompt.result is not None:
        return 0
    return app.exec()
