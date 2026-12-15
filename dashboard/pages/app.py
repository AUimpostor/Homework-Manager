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

from datetime import datetime
import html
import json
import shutil
import threading
import urllib.error
import urllib.request
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from appInfo import APP_VERSION
from dashboard.widgets.text import MarkdownLabel
from dashboard.builtin_pages import _load_dashboard_entries
from dashboard.constants import ACCENT, SENSITIVE_COMPONENT_PERMISSIONS
from dashboard.theme import theme_stylesheet
from dashboard.page_base import DashboardPage
from dashboard.page_layout import build_page_content, build_standard_dashboard_footer
from dashboard.releases import (
    GITHUB_RELEASES_API_URL,
    PRERELEASE_NOTICE,
    PROJECT_URL,
    _compare_release_versions,
)
from dashboard.resources import LICENSE_BUNDLE_DIR
from dashboard.widgets.inputs import SettingsSwitch
from dashboard.page_renderer import DashboardComponents
from dashboard.components.packages import parse_component_manifest
from runtime import request_main_action
from dashboard.widgets.lists import DashboardSchemaList


class DashboardAppSignals(QObject):
    releases_ready = Signal(object)
    releases_failed = Signal(str)


class DashboardAppPage(DashboardPage):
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
            "content": "检查版本更新",
            "glyph": "\uE896",
            "id": "update",
            "builder": "_build_update_category",
        },
        {
            "display_name": "组件",
            "content": "管理 Homework Manager 组件",
            "glyph": "\uE74C",
            "id": "components",
            "builder": "_build_components_category",
        },
    )
    REQUEST_TIMEOUT = 15
    MAX_RELEASE_NOTES = 2000

    def __init__(self, dashboard, *, initial_category=None):
        self._updating = False
        self._releases_loaded = False
        self._releases = []
        self._stable_host = None
        self._prerelease_host = None
        self._status_label = None
        self._components_page = None
        super().__init__(dashboard, initial_category=initial_category)
        self._signals = DashboardAppSignals(self)
        self.search.setPlaceholderText("查找项目和功能")
        self.group_label.setText(self.SIDEBAR_GROUP_LABEL)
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
        self._footer_layout.addWidget(footer)
        self._components_footer = footer
        restart_button = components["restart"]
        self._additional_footer_buttons.append(restart_button)
        restart_button.apply_scale(self._scale)
        restart_button.setFixedHeight(round(36 * self._scale))
        footer.setVisible(self.category_stack.currentWidget() is self._components_page)
        self._signals.releases_ready.connect(self._apply_releases)
        self._signals.releases_failed.connect(self._show_release_error)
        self._select_category(self.category_stack.currentIndex(), record=False)

    def _build_components_category(self):
        page, _ = self._new_category()
        self._components_page = page
        builtin = self.dashboard._builtin_component
        entries = [
            {"type": "title", "label": "内置组件"},
            {"type": "list", "schema": {
                "item": {"title": "name", "subtitle": "detail"},
                "icon": "\uE74C",
                "expandable": {"actions": [{
                    "label": "详细信息",
                    "callback": lambda *_args: self._show_component_details(),
                }]},
            }, "data": [{"name": builtin["name"], "detail": builtin["description"]}]},
            {"type": "title", "label": "第三方组件"},
            {"type": "actions", "buttons": [
                {"label": "添加组件", "callback": self._add_component},
                {"label": "打开组件目录", "callback": self.dashboard.open_component_directory},
                {"label": "重新扫描", "callback": self._refresh_components},
            ]},
        ]
        content = page.layout()
        build_page_content(content, entries, self)
        self._third_party_layout = QVBoxLayout()
        self._third_party_layout.setContentsMargins(0, 0, 0, 0)
        self._third_party_layout.setSpacing(content.spacing())
        content.addLayout(self._third_party_layout)
        content.addStretch(1)
        self._refresh_components()
        return page

    def _add_component(self):
        self.dashboard.show_top_level_popup("添加组件", entries=[
            {"type": "text", "text": "选择 ZIP 组件包或含 pack.json 的组件文件夹"},
            {"type": "actions", "buttons": [
                {"label": "选择 ZIP 文件", "callback": self._add_component_archive},
                {"label": "选择文件夹", "callback": self._add_component_folder},
                {"label": "取消", "callback": self.dashboard.close_popup_page},
            ]},
        ])

    def _add_component_archive(self):
        path, _ = QFileDialog.getOpenFileName(
            self.dashboard,
            "选择组件 ZIP 文件",
            "",
            "组件 ZIP 包 (*.zip)",
        )
        if not path:
            return
        source = Path(path)
        try:
            destination_directory = self.dashboard._component_directory
            destination_directory.mkdir(parents=True, exist_ok=True)
            destination = destination_directory / source.name
            if destination.exists():
                raise FileExistsError("组件目录中已存在同名文件")
            shutil.copy2(source, destination)
        except OSError as error:
            self.dashboard.show_message_popup("添加组件失败", str(error))
            return
        self.dashboard.close_popup_page()
        self._refresh_components()

    def _add_component_folder(self):
        path = QFileDialog.getExistingDirectory(
            self.dashboard,
            "选择含 pack.json 的组件文件夹",
        )
        if not path:
            return
        source = Path(path)
        try:
            if not (source / "pack.json").is_file():
                raise ValueError("所选文件夹中没有 pack.json")
            destination_directory = self.dashboard._component_directory
            destination_directory.mkdir(parents=True, exist_ok=True)
            destination = destination_directory / source.name
            if destination.exists():
                raise FileExistsError("组件目录中已存在同名文件夹")
            shutil.copytree(source, destination, symlinks=True)
        except (OSError, ValueError) as error:
            self.dashboard.show_message_popup("添加组件失败", str(error))
            return
        self.dashboard.close_popup_page()
        self._refresh_components()

    def _refresh_components(self):
        self._components_list = None
        content = self._third_party_layout
        while content.count():
            item = content.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        dashboard = self.dashboard
        packages, enabled, error = dashboard.scan_component_packages()
        entries = []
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
                if "不支持" in package.error or "无法识别" in package.error:
                    status = "包含当前版本不支持的内容"
                else:
                    status = "组件包校验失败"
                component_records.append({
                    "name": package.filename, "detail": f"{status}：{detail}",
                    "icon": "\uE74C", "actions": actions,
                })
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
            record = {"name": title, "detail": description, "enabled": selected,
                      "icon": package.icon or "\uE74C", "actions": actions}
            component_records.append(record)
            if not error:
                actions.insert(0, {
                    "label": lambda current: (
                        "停用" if current.get("enabled") else "启用"
                    ),
                    "callback": lambda current, _index, key=package.id:
                        self._toggle_component_enabled(key, current),
                })
        if component_records:
            entries.append({
                "type": "list",
                "schema": {
                    "item": {"title": "name", "subtitle": "detail"},
                    "icon": lambda record: record["icon"],
                    "expandable": {"actions": lambda record: record["actions"]},
                },
                "data": component_records,
            })
        build_page_content(content, entries, self)
        lists = [entry["widget"] for entry in entries if entry.get("type") == "list"]
        self._components_list = lists
        self._component_records = {
            record["name"]: record for record in component_records
        }
        if self.category_stack.currentWidget() is self._components_page:
            self._refresh_category_stack_height()

    def _show_component_details(self, package=None, *, replace=False):
        dashboard = self.dashboard
        close = dashboard.close_popup_page
        can_toggle = False
        selected = False
        if package is None:
            builtin = parse_component_manifest(
                dashboard._builtin_component, allow_builtin=True
            )
            fields = [
                ("包名称", builtin["name"]),
                ("包 ID", builtin["id"]),
                ("包说明", builtin["description"]),
                ("详细说明", builtin["details"]),
                ("版本", builtin["version"]),
                ("作者", builtin["author"]),
                ("网站", builtin["website"]),
                ("状态", "已启用"),
                ("期望的权限", "、".join(builtin["permissions"]) if builtin["permissions"] else "无"),
                ("组件来源", "内置"),
            ]
        elif package.error:
            fields = [("组件来源", package.filename), ("加载错误", package.error)]
        else:
            _, enabled, error = dashboard.scan_component_packages()
            active = package.id in dashboard._active_component_ids
            selected = package.id in enabled
            can_toggle = not error
            status = "已启用" if active else "已停用"
            if not error and active != selected:
                status = "下次启动时启用" if selected else "下次启动时停用"
            fields = [
                ("包名称", package.name),
                ("包 ID", package.id),
                ("包说明", package.description),
                ("详细说明", package.details),
                ("版本", package.version),
                ("作者", package.author),
                ("网站", package.website),
                ("状态", status),
                ("期望的权限", "、".join(package.permissions) if package.permissions else "无"),
                ("组件来源", package.filename),
            ]
        def toggle_enabled():
            def finish():
                self._refresh_components()
                self._show_component_details(package, replace=self.dashboard._popup_layer is not None)
            self._request_component_enabled(package, not selected, finish)

        buttons = []
        if package is not None:
            if not package.error:
                buttons.append({
                    "label": "停用" if selected else "启用",
                    "callback": toggle_enabled,
                    "enabled": can_toggle,
                })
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
        buttons.append({"label": "确定", "callback": close, "color": ACCENT})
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

    def _tray_action_description(self, item):
        action = item["run"]
        kind = action.get("type")
        labels = {"open_web": "打开网页", "open_location": "打开或选中文件位置",
                  "open_file": "打开文件或运行程序", "cmd": "运行 CMD 脚本",
                  "powershell": "运行 PowerShell 脚本", "worker": "调用组件运行时"}
        target = action.get("target", action.get("script", action.get("action", "")))
        description = f"权限类型：{labels.get(kind, '组件操作')}\n操作目标：{target}"
        if action.get("select"):
            description += "\n操作方式：选中文件"
        if action.get("admin"):
            description += "\n使用管理员权限运行，需要系统确认"
        if action.get("args"):
            arguments = []
            for value in action["args"]:
                if isinstance(value, dict):
                    arguments.append("组件数据：" + str(value["data"]) if "data" in value else "组件资源：" + str(value.get("resource", "未知")))
                else:
                    arguments.append(str(value))
            description += "\n传递参数：" + "、".join(arguments)
        return description

    def _confirm_tray_permission(self, package, item, callback):
        self.dashboard.show_top_level_popup("确认托盘选项授权", entries=[
            {"type": "text", "text": f"允许 {package.name} 的托盘选项“{item['name']}”执行以下操作："},
            {"type": "text", "text": self._tray_action_description(item)},
            {"type": "text", "text": "从托盘执行此操作时，不再检查组件的其他权限"},
            {"type": "actions", "buttons": [
                {"label": "授权", "callback": callback},
                {"label": "取消", "callback": self.dashboard.close_popup_page, "color": ACCENT},
            ]},
        ])

    def _request_component_enabled(self, package, enabled, finished):
        def apply():
            if self._set_component_enabled(package.id, enabled):
                if not enabled:
                    self.dashboard._component_runtime.stop_component(package.id)
                finished()

        pending = [item for item in package.tray_items if self.dashboard._component_tray_decision(package, item['id']) is None]
        if not enabled or not pending:
            apply()
            return

        choices = {item['id']: False for item in pending}
        def toggle_choice(record, index):
            card_list = self.dashboard._popup_layer.findChild(DashboardSchemaList)
            def update():
                choices[record['id']] = not choices[record['id']]
                card_list.refresh()
            if choices[record['id']]:
                update()
                return
            item = next(item for item in pending if item['id'] == record['id'])
            def confirm():
                self.dashboard.close_popup_page()
                update()
            self._confirm_tray_permission(package, item, confirm)
        def decide():
            try:
                for item in pending:
                    self.dashboard._set_component_tray_permission(package, item['id'], choices[item['id']])
            except (OSError, ValueError) as error:
                self.dashboard.show_message_popup("组件权限未保存", str(error))
                return
            self.dashboard.close_popup_page()
            apply()

        self.dashboard.show_top_level_popup("允许添加托盘选项", entries=[
            {"type": "text", "text": f"{package.name}（{package.id}）请求在系统托盘中添加选项，请在列表中确认和授权："},
            {"type": "list", "schema": {"item": {"title": "name", "subtitle": "detail"}, "expandable": {"actions": [{"label": lambda record: "撤销" if choices[record['id']] else "授权", "callback": toggle_choice}]}}, "data": [{"id": item['id'], "name": item['name'], "detail": self._tray_action_description(item)} for item in pending]},
            {"type": "actions", "buttons": [
                {"label": "不保存并不要启用此组件", "callback": self.dashboard.close_popup_page},
                {"label": "保存并启用此组件", "callback": decide, "color": ACCENT},
            ]},
        ])

    def _component_permission_entries(self, package):
        labels = {
            "open_web": "打开网页",
            "open_location": "在文件资源管理器中打开位置或选中文件",
            "open_file": "打开文件或运行应用程序",
            "cmd": "运行组件包内的 CMD 脚本",
            "powershell": "运行组件包内的 PowerShell 脚本",
            "admin": "以管理员权限运行程序或脚本",
            "worker": "启动组件进程并通过 JSON 消息交互",
        }
        entries = [{
            "type": "text",
            "text": f"{package.name}（{package.id}）声明了自己期望获得这些权限授权：",
        }]
        if not package.permissions and not package.tray_items:
            entries.append({"type": "text", "text": "组件未声明自己期望获得任何授权"})
            return entries
        if package.tray_items:
            def show_tray_permissions():
                tray_choices = {item['id']: self.dashboard._component_tray_decision(package, item['id']) is True for item in package.tray_items}
                def refresh_tray(list_widget):
                    for record in list_widget._data:
                        record['enabled'] = tray_choices[record['id']]
                    list_widget.refresh()
                def set_tray(record, index):
                    item = next(item for item in package.tray_items if item['id'] == record['id'])
                    def toggle():
                        tray_choices[record['id']] = not tray_choices[record['id']]
                        refresh_tray(self.dashboard._popup_layer.findChild(DashboardSchemaList))
                    if tray_choices[record['id']]:
                        toggle()
                    else:
                        def confirm():
                            self.dashboard._popup_layer.go_back()
                            toggle()
                        self._confirm_tray_permission(package, item, confirm)
                def commit_tray():
                    try:
                        for item in package.tray_items:
                            self.dashboard._set_component_tray_permission(package, item['id'], tray_choices[item['id']])
                    except (OSError, ValueError) as error:
                        self.dashboard.show_message_popup("组件权限未保存", str(error))
                        return
                    self.dashboard.close_popup_page()
                tray_entries = [{"type": "text", "text": "逐项查看托盘操作并单独授权"}, {
                    "type": "list",
                    "schema": {"item": {"title": "name", "subtitle": "detail"}, "expandable": {"actions": [{"label": lambda record: "撤销授权" if tray_choices[record['id']] else "授权", "callback": set_tray}]}},
                    "data": [{"id": item['id'], "name": item['name'], "detail": self._tray_action_description(item), "enabled": tray_choices[item['id']]} for item in package.tray_items],
                }, {"type": "actions", "buttons": [
                    {"label": "取消", "callback": self.dashboard.close_popup_page},
                    {"label": "确定", "callback": commit_tray, "color": ACCENT},
                ]}]
                self.dashboard._popup_layer.push_page("托盘选项权限", tray_entries)
            entries.append({"type": "actions", "buttons": [{"label": "管理托盘选项权限", "callback": show_tray_permissions}]})
        permission_choices = {}
        for permission in package.permissions:
            label = labels.get(permission, permission)
            control = SettingsSwitch(label, show_state_text=False)
            control.blockSignals(True)
            control.setChecked(
                self.dashboard._component_permission_granted(package, permission)
            )
            permission_choices[permission] = control.isChecked()
            control.blockSignals(False)
            control.sync_checked_visual()
            control.toggled.connect(
                lambda checked, key=permission, widget=control:
                    self._stage_component_permission(package, key, checked, widget, permission_choices)
            )
            entries.append({"type": "checkbox", "label": label, "control": control})
        if package.permissions:
            def commit_permissions():
                try:
                    for permission, allowed in permission_choices.items():
                        self.dashboard._set_component_permission(package, permission, allowed)
                        if not allowed:
                            self.dashboard._component_runtime.stop_permission(package.id, permission)
                except (OSError, ValueError) as error:
                    self.dashboard.show_message_popup("组件权限未保存", str(error))
                    return
                self._refresh_components()
                self.dashboard.close_popup_page()
            controls = {entry['label']: entry['control'] for entry in entries if entry.get('type') == 'checkbox'}
            entries.append({"type": "actions", "buttons": [
                {"label": "取消", "callback": self.dashboard.close_popup_page},
                {"label": "确定", "callback": commit_permissions, "color": ACCENT},
            ]})
        return entries

    def _stage_component_permission(self, package, permission, allowed, control, choices):
        if not allowed or permission not in SENSITIVE_COMPONENT_PERMISSIONS:
            choices[permission] = allowed
            return
        label, explanation = SENSITIVE_COMPONENT_PERMISSIONS[permission]
        control.blockSignals(True)
        control.setChecked(False)
        control.blockSignals(False)
        control.sync_checked_visual()
        def confirm():
            choices[permission] = True
            control.blockSignals(True)
            control.setChecked(True)
            control.blockSignals(False)
            control.sync_checked_visual()
            self.dashboard._popup_layer.go_back()
        self.dashboard.show_top_level_popup("授权敏感权限", entries=[
            {"type": "text", "text": f"{package.name}（{package.id}）请求启用权限：{label}"},
            {"type": "text", "text": explanation},
            {"type": "text", "text": "请确认信任此组件后再授权"},
            {"type": "actions", "buttons": [
                {"label": "允许", "callback": confirm},
                {"label": "取消", "callback": self.dashboard.close_popup_page, "color": ACCENT},
            ]},
        ])

    def _show_component_permissions(self, package):
        dashboard = self.dashboard
        entries = self._component_permission_entries(package)
        if dashboard._popup_layer is not None and dashboard._popup_layer.isVisible():
            dashboard._popup_layer.push_page("管理权限", entries)
        else:
            dashboard.show_top_level_popup("管理权限", entries=entries)

    def _request_component_permission(self, package, permission, allowed, control):
        warnings = SENSITIVE_COMPONENT_PERMISSIONS
        if not allowed or permission not in warnings:
            self._set_component_permission(package, permission, allowed, control)
            return
        control.blockSignals(True)
        control.setChecked(False)
        control.blockSignals(False)
        control.sync_checked_visual()
        label, explanation = warnings[permission]

        def confirm():
            if self._set_component_permission(package, permission, True, control):
                control.blockSignals(True)
                control.setChecked(True)
                control.blockSignals(False)
                control.sync_checked_visual()
                self.dashboard.close_popup_page()

        self.dashboard.show_top_level_popup("授权敏感权限", entries=[
            {"type": "text", "text": f"{package.name}（{package.id}）会被启用权限：{label}"},
            {"type": "text", "text": explanation},
            {"type": "text", "text": "这是一项敏感权限，请在确认信任此组件后再启用！"},
            {"type": "actions", "buttons": [
                {"label": "启用", "callback": confirm},
                {"label": "取消", "callback": self.dashboard.close_popup_page, "color": ACCENT},
            ]},
        ])

    def _set_component_permission(self, package, permission, allowed, control):
        try:
            self.dashboard._set_component_permission(package, permission, allowed)
        except (OSError, ValueError) as error:
            control.blockSignals(True)
            control.setChecked(not allowed)
            control.blockSignals(False)
            control.sync_checked_visual()
            self.dashboard.show_message_popup("组件权限未保存", str(error))
            return False
        if not allowed:
            self.dashboard._component_runtime.stop_permission(package.id, permission)
        self._refresh_components()
        return True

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
            message += "\n当前已加载的页面将在重启仪表盘后移除"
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
        def finish():
            self._refresh_components()
        self._request_component_enabled(package, enabled, finish)

    def _build_about_category(self):
        page, _ = self._new_category()
        return self._render_schema(page, _load_dashboard_entries("app/about.json", {
            "name": self.dashboard._builtin_component["name"],
            "version": f"版本 {APP_VERSION}",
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
        label = MarkdownLabel(str(text))
        label.setObjectName("settingsRowDescription")
        label.setWordWrap(True)
        DashboardPage._align_label(label)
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
        title = MarkdownLabel(name)
        title.setObjectName("settingsRowLabel")
        title.setWordWrap(True)
        header.addWidget(title, 1)
        if prerelease:
            badge = MarkdownLabel("预发布")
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
        meta = MarkdownLabel(" ".join(meta_parts) if meta_parts else "版本信息未知")
        meta.setObjectName("settingsRowDescription")
        card_layout.addWidget(meta)

        body = str(release.get("body") or "").strip()
        if len(body) > self.MAX_RELEASE_NOTES:
            body = body[: self.MAX_RELEASE_NOTES].rstrip() + "…"
        notes = MarkdownLabel(body or "该版本没有提供更新说明")
        notes.setObjectName("appReleaseNotes")
        notes.setWordWrap(True)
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

        card.setStyleSheet(theme_stylesheet(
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
        ))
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
        if self._stable_host is None:
            return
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
