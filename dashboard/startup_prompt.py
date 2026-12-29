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
import subprocess
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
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
    data_directory,
    default_assignment_data,
    initialize_custom_params,
    load_config,
    save_assignment_data,
    save_config,
)
from dashboard.builtin_pages import _load_dashboard_entries
from dashboard.constants import ACCENT, VAULT_SETUP_DESCRIPTION
from dashboard.popup import PopupHost
from dashboard.resources import APPLICATION_DIR, CONFIG_FILE
from dashboard.scaling import _target_screen, compute_ui_scale
from dashboard.widgets.inputs import SensitiveLineEdit, SettingsLineEdit, SettingsSwitch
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
        config = load_config(CONFIG_FILE)
        missing_information = not all(
            isinstance(config.get(key), str) and config[key].strip()
            for key in ("school", "class")
        )
        if (registered_version == APP_VERSION and is_app_registered()
                and missing_information and registered_install_location_differs()):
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
        config = load_config(CONFIG_FILE)
        if all(
            isinstance(config.get(key), str) and config[key].strip()
            for key in ("school", "class")
        ):
            return False
        if is_app_registered() and not force:
            return False

        school = SettingsLineEdit(str(config.get("school", "")))
        class_name = SettingsLineEdit(str(config.get("class", "")))
        auto_start = SettingsSwitch()
        auto_start.setChecked(bool(config.get("auto_start_display", False)))

        def save():
            school_name = school.text().strip()
            class_value = class_name.text().strip()
            if not school_name or not class_value:
                self.window.show_message_popup("信息不完整", "学校和班级均为必填项")
                return
            self._save_welcome(
                config, school_name, class_value, auto_start.isChecked()
            )

        entries = _load_dashboard_entries("popup/welcome.json", {
            "school": school,
            "class_name": class_name,
            "auto_start": auto_start,
            "exit": lambda: self._finish("exit"),
            "save": save,
            "accent": ACCENT,
        })
        title = f"欢迎使用 {APP_NAME}"
        description = "坐和放宽，好东西就要来了，我们正在为你准备一切"
        width = round(720 * self.window._scale)
        height = round(760 * self.window._scale)
        layer = self.window._popup_layer
        if layer is not None and layer.isVisible():
            layer.replace_current_page(
                title, entries, description, width=width, height=height, animate=True
            )
        else:
            self._attach(self.window.show_top_level_popup(
                title,
                entries=entries,
                description=description,
                fullscreen=True,
                width=width,
                height=height,
            ))
        QTimer.singleShot(0, school.setFocus)
        return True

    def _save_welcome(self, config, school, class_name, auto_start):
        config = dict(config)
        config["school"] = school
        config["class"] = class_name
        config["auto_start_display"] = bool(auto_start)
        try:
            save_config(CONFIG_FILE, config)
            initialize_custom_params(APPLICATION_DIR)
            assignment_file = data_directory(APPLICATION_DIR) / "assignment.json"
            if not assignment_file.is_file():
                save_assignment_data(assignment_file, default_assignment_data(config))
            register_app()
            update_display_startup(bool(auto_start))
        except OSError as error:
            self.window.show_message_popup("保存或应用注册失败", str(error))
            return
        if (data_directory(APPLICATION_DIR) / "credentials.json").is_file():
            self._finish("continue")
        else:
            self._show_vault_setup()

    def _show_vault_setup(self):
        from subscriptionService import manage_vault

        password = SensitiveLineEdit()
        confirmation = SensitiveLineEdit()

        def save():
            if password.text() != confirmation.text():
                self.window.show_message_popup("无法保存", "两次输入的密码不一致")
                return
            try:
                manage_vault(APPLICATION_DIR, new=password.text())
            except (OSError, ValueError, TypeError) as error:
                self.window.show_message_popup("设置凭据库密码失败", str(error))
                return
            self._finish("continue")

        entries = [
            {"type": "item", "label": "新库密码", "control": password},
            {"type": "item", "label": "确认密码", "control": confirmation},
            {"type": "actions", "footer": True, "buttons": [
                {"label": "先不设置", "callback": lambda: self._finish("continue")},
                {"label": "保存", "callback": save, "color": ACCENT},
            ]},
        ]
        self.window._popup_layer.replace_current_page(
            "设置凭据库密码", entries,
            description=VAULT_SETUP_DESCRIPTION,
            width=round(700 * self.window._scale),
            height=round(620 * self.window._scale),
            animate=True,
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


def run_startup_prompt(result_file):
    app = QApplication.instance()
    host = PromptHost()
    prompt = StartupPrompt(host, result_file)
    prompt.start()
    if prompt.result is not None:
        return 0
    return app.exec()
