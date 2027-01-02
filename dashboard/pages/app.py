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
import sys
import shutil
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QSignalBlocker, QTimer, Signal
from PySide6.QtWidgets import QFileDialog, QVBoxLayout, QWidget

from appInfo import (
    APP_VERSION, IS_BRANCH, UPSTREAM_BASE_VERSION, UPSTREAM_COMPATIBLE_VERSION, UPSTREAM_URL,
    application_dir, resource_dir,
)
from dashboard.widgets.text import MarkdownLabel
from dashboard.builtin_pages import _load_dashboard_entries, builtin_categories, builtin_group_title
from dashboard.constants import ACCENT, SENSITIVE_COMPONENT_PERMISSIONS
from dashboard.page_base import DashboardPage
from dashboard.page_layout import build_page_content, build_standard_dashboard_footer
from dashboard.releases import PROJECT_URL, fetch_releases, impact_summary, update_details_link
from updater import packages as updates
from dashboard.resources import LICENSE_BUNDLE_DIR
from dashboard.widgets.inputs import SettingsSwitch
from dashboard.page_renderer import DashboardComponents
from dashboard.components.packages import ITEM_GROUPS, granted_permissions
from runtime import request_main_action
from dashboard.widgets.lists import DashboardSchemaList


class DashboardAppSignals(QObject):
    upgrade_status = Signal(str)
    upgrade_ready = Signal(object)
    releases_ready = Signal(object)
    releases_failed = Signal(str)


class DashboardAppPage(DashboardPage):
    """应用页：关于信息与 GitHub 版本更新检查"""

    SIDEBAR_GROUP_LABEL = builtin_group_title("app")
    CATEGORY_DEFINITIONS = builtin_categories("app")
    REQUEST_TIMEOUT = 15

    def __init__(self, dashboard, *, initial_category=None):
        self._updating = False
        self._downloading = False
        self._releases_loaded = False
        self._releases = []
        self._branch_releases = []
        self._release_errors = {}
        self._branch_hosts = {}
        self._stable_host = None
        self._prerelease_host = None
        self._status_label = None
        self._components_page = None
        super().__init__(dashboard, initial_category=initial_category)
        self._signals = DashboardAppSignals(self)
        self._signals.upgrade_status.connect(self._set_status)
        self._signals.upgrade_ready.connect(self._upgrade_result)
        self.group_label.setText(self.SIDEBAR_GROUP_LABEL)
        footer, components = build_standard_dashboard_footer(self, _load_dashboard_entries(
            "app/footer.json", {"restart": lambda: request_main_action("restart")}))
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

    def _ready_components(self, page, entries):
        self._components_page = page
        self._refresh_components(reuse=True)

    def _add_component(self):
        self.dashboard.show_top_level_popup("添加组件", entries=_load_dashboard_entries(
            "popup/app/add_component.json", {
                "archive": self._add_component_archive,
                "folder": self._add_component_folder,
                "close": self.dashboard.close_popup_page,
            }))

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

    def _refresh_components(self, *, reuse=False):
        controls = self._category_components[self._components_page]
        dashboard = self.dashboard
        packages = dashboard._builtin_packages
        controls["builtin"].set_data(self._component_records(packages.values(), packages, ""))
        packages, enabled, error = dashboard.scan_component_packages(reuse=reuse)
        controls["external"].set_data(self._component_records(packages, enabled, error))
        controls["status"].setText(error or "")
        controls["status"].parentWidget().setVisible(bool(error))
        controls["external"].setVisible(not error)
        if self.category_stack.currentWidget() is self._components_page:
            self._refresh_category_stack_height()

    def _component_records(self, packages, enabled, error):
        dashboard = self.dashboard
        component_records = []
        for package in packages:
            actions = [{
                "label": "详细信息",
                "callback": self._component_details_action,
            }]
            if not package.builtin:
                actions.append({
                    "label": "删除",
                    "callback": self._component_remove_action,
                })
            if package.error:
                detail = package.error.replace("<", "‹").replace(">", "›")
                if "不支持" in package.error or "无法识别" in package.error:
                    status = "包含当前版本不支持的内容"
                else:
                    status = "组件包校验失败"
                component_records.append({
                    "name": package.filename, "detail": f"{status}：{detail}",
                    "icon": "\uE74C", "actions": actions,
                    "key": package.filename, "package": package,
                })
                continue
            selected = package.id in enabled
            active = package.id in dashboard._active_component_ids
            status = "已启用" if active else "已停用"
            if selected != active:
                status = "重启后启用" if selected else "重启后停用"
            title = package.name + ("（必要）" if package.required else "")
            if status != "已启用":
                title += f"（{status}）"
            description = package.description
            if package.version:
                description += f" ({package.version})"
            record = {"name": title, "detail": description, "enabled": selected,
                      "icon": package.icon or "\uE74C", "actions": actions,
                      "key": package.id, "package": package}
            component_records.append(record)
            if not error and not package.required:
                actions.insert(0, {
                    "label": self._component_toggle_label,
                    "callback": self._component_toggle_action,
                })
        return component_records

    @staticmethod
    def _component_toggle_label(record):
        return "停用" if record.get("enabled") else "启用"

    def _component_toggle_action(self, record, _index):
        self._toggle_component_enabled(record["package"].id, record)

    def _component_details_action(self, record, _index):
        self._show_component_details(record["package"])

    def _component_remove_action(self, record, _index):
        self._confirm_component_removal(record["package"])

    def _show_component_details(self, package, *, replace=False):
        dashboard = self.dashboard
        close = dashboard.close_popup_page
        can_toggle = False
        selected = False
        if package.error:
            fields = [("组件来源", package.filename), ("加载错误", package.error)]
        else:
            if package.builtin:
                enabled = dashboard._builtin_packages
                error = ""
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
                ("状态", "必要（始终启用）" if package.required else status),
                ("期望的权限", "、".join(package.permissions) if package.permissions else "无"),
                ("组件来源", "内置" if package.builtin else package.filename),
            ]
        def toggle_enabled():
            def finish():
                self._refresh_components()
                self._show_component_details(package, replace=self.dashboard._popup_layer is not None)
            self._request_component_enabled(package, not selected, finish)

        buttons = []
        if not package.error and not package.required:
            buttons.append({
                "label": "停用" if selected else "启用",
                "callback": toggle_enabled,
                "enabled": can_toggle,
            })
        if not package.builtin:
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
        entries = _load_dashboard_entries("popup/app/component_details.json", {
            "details": "\n".join(f"{label}：{value}" for label, value in fields if value),
            "buttons": buttons,
        })
        if not buttons:
            entries = [entry for entry in entries if entry.get("type") != "actions"]
        entries.extend(_load_dashboard_entries("popup/app/details_footer.json", {
            "close": close, "accent": ACCENT,
        }))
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

    def _show_item_permissions(self, package, items, apply=None, record=None):
        choices = {}
        rows = []
        if record is None:
            record = self.dashboard._component_grant_snapshot(package)
        permissions = granted_permissions(package, record)
        for (group, item_id), item in items.items():
            decisions = record.get(group)
            granted = decisions.get(item_id) if isinstance(decisions, dict) else None
            choices[group, item_id] = granted is True
            detail = self._tray_action_description(item)
            if group != "tray_items":
                action = item["run"]
                required = [action["type"]] + (["admin"] if action.get("admin") else [])
                missing = [p for p in required if p not in permissions]
                if missing:
                    detail += "\n缺少所需权限：" + "、".join(missing)
            rows.append({"group": group, "id": item_id, "name": item["name"],
                         "detail": detail, "status": "已授权" if granted is True else "未授权",
                         "timing": ITEM_GROUPS[group]})
        initial_choices = choices.copy()

        def key(record):
            return record["group"], record["id"]

        def toggle(record, index):
            page = self.dashboard._popup_layer.stack.currentWidget()
            card_list = page.findChild(DashboardSchemaList)
            identity = key(record)
            def update():
                choices[identity] = not choices[identity]
                for row in card_list._data:
                    if key(row) == identity:
                        row["status"] = "已授权" if choices[identity] else "未授权"
                card_list.refresh()
            if choices[identity]:
                update()
                return
            def confirm():
                self.dashboard.close_popup_page()
                update()
            tray = record["group"] == "tray_items"
            self.dashboard.show_top_level_popup("确认托盘选项授权" if tray else "确认自动运行授权", entries=_load_dashboard_entries(
                "popup/app/confirm_item_permission.json", {
                    "request": f"允许 {package.name} 执行以下操作？",
                    "item": f"{record['timing']} {record['name']}",
                    "detail": record["detail"],
                    "explanation": "从托盘执行此操作时，不再检查组件的其他权限" if tray else
                        "每次到达上述时机都会自动执行，仍需在管理权限中授权对应操作，管理员运行还需系统确认",
                    "confirm": confirm, "close": self.dashboard.close_popup_page, "accent": ACCENT,
                }))

        def save():
            try:
                changes = choices if apply else {key: value for key, value in choices.items()
                                                 if value != initial_choices[key]}
                if changes:
                    self.dashboard._save_component_items(package, changes)
            except (OSError, ValueError) as error:
                self.dashboard.show_message_popup("组件权限未保存", str(error))
                return
            self.dashboard.close_popup_page()
            if apply:
                apply()

        title = ITEM_GROUPS[rows[0]["group"]] + "权限"
        if apply:
            title = "允许添加托盘选项" if all(r["group"] == "tray_items" for r in rows) else "确认组件操作授权"
        self.dashboard.show_top_level_popup(title, entries=_load_dashboard_entries(
            "popup/app/item_permissions.json", {
                "request": f"{package.name}（{package.id}）请求以下操作，请逐项授权，未授权的操作不会执行",
                "rows": rows, "toggle_label": lambda r: "撤销授权" if choices[key(r)] else "授权",
                "toggle": toggle, "close": self.dashboard.close_popup_page,
                "save_label": "保存并启用此组件" if apply else "确定", "save": save, "accent": ACCENT,
            }))

    def _request_component_enabled(self, package, enabled, finished):
        def apply():
            if self._set_component_enabled(package.id, enabled):
                finished()

        record = self.dashboard._component_grant_snapshot(package) if enabled else {}
        pending = {(group, item["id"]): item for group in ITEM_GROUPS for item in getattr(package, group)
                   if enabled and (not isinstance(record.get(group), dict)
                                   or type(record[group].get(item["id"])) is not bool)}
        if pending:
            self._show_item_permissions(package, pending, apply, record)
        else:
            apply()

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
        if not package.permissions and not any(getattr(package, group) for group in ITEM_GROUPS):
            entries.append({"type": "text", "text": "组件未声明自己期望获得任何授权"})
            return entries
        for group, label in ITEM_GROUPS.items():
            items = {(group, item["id"]): item for item in getattr(package, group)}
            if items:
                entries.append({"type": "actions", "buttons": [{
                    "label": f"管理{label}权限",
                    "callback": lambda items=items: self._show_item_permissions(package, items),
                }]})
        record = self.dashboard._component_grant_snapshot(package)
        granted = granted_permissions(package, record)
        permission_choices = {}
        for permission in package.permissions:
            label = labels.get(permission, permission)
            control = SettingsSwitch(label, show_state_text=False)
            control.setChecked(permission in granted)
            permission_choices[permission] = control.isChecked()
            control.toggled.connect(
                lambda checked, key=permission, widget=control:
                    self._stage_component_permission(package, key, checked, widget, permission_choices)
            )
            entries.append({"type": "checkbox", "label": label, "control": control})
        initial_choices = permission_choices.copy()
        if package.permissions:
            def commit_permissions():
                try:
                    changes = {key: value for key, value in permission_choices.items()
                               if value != initial_choices[key]}
                    if changes:
                        self.dashboard._set_component_permissions(package, changes)
                except (OSError, ValueError) as error:
                    self.dashboard.show_message_popup("组件权限未保存", str(error))
                    return
                # 即使授权记录已失效，之前启动的进程也需要响应本次撤销
                for permission, allowed in changes.items():
                    if not allowed:
                        self.dashboard._component_runtime.stop_permission(package.id, permission)
                self._refresh_components()
                self.dashboard.close_popup_page()
            entries.append({"type": "actions", "footer": True, "buttons": [
                {"label": "取消", "callback": self.dashboard.close_popup_page},
                {"label": "确定", "callback": commit_permissions, "color": ACCENT},
            ]})
        return entries

    def _stage_component_permission(self, package, permission, allowed, control, choices):
        if not allowed or permission not in SENSITIVE_COMPONENT_PERMISSIONS:
            choices[permission] = allowed
            return
        label, explanation = SENSITIVE_COMPONENT_PERMISSIONS[permission]
        with QSignalBlocker(control):
            control.setChecked(False)

        def confirm():
            choices[permission] = True
            with QSignalBlocker(control):
                control.setChecked(True)
            self.dashboard._popup_layer.go_back()
        self.dashboard.show_top_level_popup("授权敏感权限", entries=_load_dashboard_entries(
            "popup/app/sensitive_permission.json", {
                "request": f"{package.name}（{package.id}）请求启用权限：{label}",
                "explanation": explanation, "confirm": confirm,
                "close": self.dashboard.close_popup_page, "accent": ACCENT,
            }))

    def _show_component_permissions(self, package):
        dashboard = self.dashboard
        entries = self._component_permission_entries(package)
        if dashboard._popup_layer is not None and dashboard._popup_layer.isVisible():
            dashboard._popup_layer.push_page("管理权限", entries)
        else:
            dashboard.show_top_level_popup("管理权限", entries=entries)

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
        if package_id in self.dashboard._builtin_packages:
            return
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

    def _bindings_components(self):
        return {
            "icon": lambda record: record["icon"],
            "actions": lambda record: record["actions"],
            "add": self._add_component,
            "open_directory": self.dashboard.open_component_directory,
            "refresh": self._refresh_components,
        }

    def _bindings_about(self):
        return {
            "name": self.dashboard._builtin_packages["hwm"].name,
            "version": f"{'分支版本' if IS_BRANCH else '版本'} {APP_VERSION}",
            "upstream_base_version": f"基于主分支版本：{UPSTREAM_BASE_VERSION}" if IS_BRANCH and UPSTREAM_BASE_VERSION else "",
            "upstream_compatible_version": f"兼容主分支版本：{UPSTREAM_COMPATIBLE_VERSION}" if IS_BRANCH and UPSTREAM_COMPATIBLE_VERSION else "",
            "open_project": lambda: self.dashboard.open_builtin_target(PROJECT_URL),
            "show_updates": lambda: self._select_category(self._category_index("update")),
            "open_license": lambda: self._open_license_file("LICENSE.md"),
            "open_notices": lambda: self._open_license_file("THIRD_PARTY_NOTICES.md"),
            "open_license_folder": self._open_license_folder,
        }

    def _bindings_update(self):
        return {
            "is_branch": IS_BRANCH,
            "check_updates": self._check_for_updates,
            "open_releases": lambda: self.dashboard.open_builtin_target(PROJECT_URL.rstrip("/") + "/releases"),
        }

    def _render_update(self, page, entries):
        content = page.layout()
        self._stable_host = self._new_release_host()
        self._prerelease_host = self._new_release_host()
        components = DashboardComponents()
        for entry in entries:
            build_page_content(content, [entry], self, components=components)
            if entry.get("id", "").startswith("branch_"):
                key = entry["id"].removeprefix("branch_")
                host = self._new_release_host()
                self._branch_hosts[key] = host
                content.addWidget(host)
                self._render_placeholder(host, "尚未获取版本信息")
            elif entry.get("id") == "stable":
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
        if self.CATEGORY_DEFINITIONS[index]["id"] == "update" and not getattr(self, "_releases_loaded", False):
            if not getattr(self, "_updating", False):
                QTimer.singleShot(0, self._check_for_updates)
        if hasattr(self, "_components_footer"):
            self._components_footer.setVisible(
                self.category_stack.currentWidget() is self._components_page
            )

    def _category_index(self, category_id):
        return next(index for index, category in enumerate(self.CATEGORY_DEFINITIONS)
                    if category["id"] == category_id)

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
        results = {}
        sources = [("main", PROJECT_URL)]
        if IS_BRANCH:
            sources.insert(0, ("branch", UPSTREAM_URL.strip()))
        for key, url in sources:
            if not url:
                results[key] = {"error": "未填写此分支的仓库地址"}
                continue
            try:
                results[key] = {"releases": fetch_releases(url, self.REQUEST_TIMEOUT)}
            except (OSError, ValueError) as error:
                results[key] = {"error": str(error)}
        self._emit_releases(self._signals.releases_ready, results)

    @staticmethod
    def _emit_releases(signal, value):
        """后台线程回传结果；页面已销毁时静默放弃，避免句柄失效"""
        try:
            signal.emit(value)
        except RuntimeError:
            pass

    def _apply_releases(self, results):
        self._updating = False
        self._releases_loaded = True
        self._releases = results.get("main", {}).get("releases", [])
        self._branch_releases = results.get("branch", {}).get("releases", [])
        self._release_errors = {key: value["error"] for key, value in results.items() if "error" in value}
        self._render_all_releases()
        lines = []
        for key, label, releases in (("branch", "此分支", self._branch_releases), ("main", "主分支", self._releases)):
            if key not in results:
                continue
            if key in self._release_errors:
                lines.append(f"{label}检查失败：{self._release_errors[key]}")
                continue
            for pre, suffix in ((False, "正式版本"), (True, "预发布版本")):
                lines.append(f"{label}的最新{suffix}：{self._release_state(self._latest_release(pre, releases))}")
        self._set_status("\n".join(lines))
        self._queue_category_height_refresh()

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
        self._queue_category_height_refresh()

    def _latest_release(self, prerelease, releases=None):
        for release in self._releases if releases is None else releases:
            if bool(release.get("prerelease")) == prerelease:
                return release
        return None

    def _render_all_releases(self):
        for key, releases, hosts in (
            ("main", self._releases, {"stable": self._stable_host, "prerelease": self._prerelease_host}),
            ("branch", self._branch_releases, self._branch_hosts),
        ):
            for kind, host in hosts.items():
                if key in self._release_errors:
                    self._render_placeholder(host, "无法从 GitHub 获取版本信息")
                else:
                    pre = kind == "prerelease"
                    self._render_release(host, self._latest_release(pre, releases), pre,
                                         own_source=key == ("branch" if IS_BRANCH else "main"))

    def _release_state(self, release):
        if not release:
            return "未找到"
        return str(release.get("tag_name") or release.get("name") or "未知版本")

    def _set_status(self, text):
        if self._status_label is not None:
            versions = [f"{'分支版本' if IS_BRANCH else '当前版本'}：{APP_VERSION}"]
            if IS_BRANCH and UPSTREAM_BASE_VERSION:
                versions.append(f"基于主分支版本：{UPSTREAM_BASE_VERSION}")
            if IS_BRANCH and UPSTREAM_COMPATIBLE_VERSION:
                versions.append(f"兼容主分支版本：{UPSTREAM_COMPATIBLE_VERSION}")
            lines = versions + str(text).splitlines()
            self._status_label.setText("\n\n".join(lines))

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

    def _show_release_notes(self, version, body):
        self.dashboard.show_top_level_popup(
            "更新日志", description=version, entries=_load_dashboard_entries(
                "popup/app/release_notes.json", {"body": body or "该版本没有提供更新日志"}),
        )

    def _render_release(self, host, release, prerelease, *, own_source):
        if host is None:
            return
        if not release:
            self._render_placeholder(
                host, "未找到{}".format("预发布版本" if prerelease else "正式版本")
            )
            return
        layout = self._clear_host(host)
        tag = str(release.get("tag_name") or "")
        name = str(release.get("name") or "").strip() or tag or "未命名版本"

        published = self._format_release_date(
            release.get("published_at") or release.get("created_at")
        )
        display_name = f"{name}（{published}）" if published else name
        body = str(release.get("body") or "").strip()
        buttons = []
        if own_source and updates.newer(tag):
            files = {item.get("name"): item for item in release.get("assets", []) if isinstance(item, dict)}
            assets = {key: item.get("browser_download_url") for key, item in files.items()}
            if not getattr(sys, "frozen", False):
                display_name += "\n源码运行时仅检查更新"
            elif not (resource_dir() / "update.pub").is_file():
                display_name += "\n当前构建未配置更新公钥，仅支持查看版本"
            elif not assets.get(updates.MANIFEST) or not assets.get(updates.ARCHIVE):
                display_name += "\n此版本未提供完整的升级资源"
            else:
                size = files[updates.ARCHIVE].get("size")
                if isinstance(size, int):
                    display_name += f"\n下载大小 {size / 1024**2:.1f} MiB"
                buttons.append({
                    "type": "primary", "label": "下载并检查升级",
                    "callback": lambda: self._download_upgrade(tag, assets),
                })
        url = str(release.get("html_url") or "")
        if url:
            buttons.append({
                "type": "primary", "label": "在 GitHub 上查看此版本",
                "callback": lambda: self.dashboard.open_builtin_target(url),
            })
        buttons.append({
            "type": "secondary", "label": "查看更新日志",
            "callback": lambda: self._show_release_notes(tag or name, body),
        })
        build_page_content(layout, _load_dashboard_entries("app/release.json", {
            "name": display_name, "buttons": buttons,
        }), self)

    def _download_upgrade(self, tag, assets):
        if self._downloading:
            return
        self._downloading = True
        self._set_status("正在验证更新清单")

        def download():
            try:
                result = updates.prepare(application_dir(), tag, assets, self._signals.upgrade_status.emit)
            except Exception as error:
                result = str(error) or "更新包无效"
            self._emit_releases(self._signals.upgrade_ready, (tag, result))

        threading.Thread(target=download, name="upgrade-download", daemon=True).start()

    def _upgrade_result(self, output):
        self._downloading = False
        tag, result = output
        if isinstance(result, str):
            self._set_status("升级检查失败")
            self.dashboard.show_message_popup("升级检查失败", result)
            return
        job, report, checksum, helper_digest = result
        self._set_status(f"{tag} 升级检查完成")
        impacts = report["impacts"]
        levels = {item["level"] for item in impacts}
        message = impact_summary(impacts)
        if "blocking" in levels:
            shutil.rmtree(job, ignore_errors=True)
            self.dashboard.show_message_popup("无法安全升级", message)
            return

        submitted = False

        def cleanup():
            if not submitted:
                shutil.rmtree(job, ignore_errors=True)

        def install():
            nonlocal submitted
            if submitted:
                return
            try:
                helper = job / "Updater.exe"
                if updates.digest(helper) != helper_digest:
                    raise ValueError("升级程序已变化，请重新下载")
                (job / "approved.json").write_text(updates.encode(report), encoding="utf-8")
                updates.launch([helper, "--install", checksum], cwd=job)
                submitted = True
            except (ValueError, OSError) as error:
                self.dashboard.show_message_popup("无法启动升级程序", str(error))
                return
            popup.close_popup()
            self._set_status("正在准备安装，若未能重启请重新检查更新")

        def confirm():
            destructive = "destructive" in levels
            self._upgrade_popup(
                "升级会导致数据丢失或功能移除" if destructive else "确认升级",
                f"将关闭程序，备份数据并升级至 {tag}\n请先保存所有编辑\n\n" + message,
                "我已了解，继续升级" if destructive else "立即升级",
                install, self.dashboard.close_popup_page,
            )

        popup = self._upgrade_popup(
            "升级前检查", f"{APP_VERSION} → {tag}\n预计执行 {report['changes']} 项变更\n\n"
            + (message or "未发现需要提醒的数据变更"), "继续升级", confirm, self.dashboard.close_popup_page,
            report=report,
        )
        popup.closed.connect(cleanup)

    def _upgrade_popup(self, title, message, label, action, cancel, *, report=None):
        return self.dashboard.show_top_level_popup(title, entries=[
            {"type": "text", "text": message},
            *([update_details_link(self.dashboard, report)] if report is not None else []),
            {"type": "actions", "footer": True, "buttons": [
                {"label": "取消", "callback": cancel},
                {"label": label, "callback": action, "color": ACCENT},
            ]},
        ])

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
                "description": category.get("content", ""),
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
            self._render_all_releases()
        else:
            self._render_placeholder(
                self._stable_host, "尚未获取正式版本信息"
            )
            self._render_placeholder(
                self._prerelease_host, "尚未获取预发布版本信息"
            )
            for host in self._branch_hosts.values():
                self._render_placeholder(host, "尚未获取版本信息")
        self._refresh_category_stack_height()
