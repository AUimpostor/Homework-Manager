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
import os
import shutil
import subprocess
import tempfile
import time

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

from config import component_custom_directory, read_shared_bytes, replace_with_retry
from dashboard.constants import ACCENT, SENSITIVE_COMPONENT_PERMISSIONS
from dashboard.navigation import DashboardPageRegistration
from dashboard.resources import APPLICATION_DIR
from dashboard.components.data import ComponentDataStore
from dashboard.components.packages import (
    discover_components,
    read_enabled_components,
    active_external_components,
    write_enabled_components,
    component_fingerprint,
    component_tray_decision,
    ITEM_GROUPS,
)


class DashboardComponentHost:
    """Connect dashboard component packages to the window and runtime."""

    def scan_component_packages(self, *, reuse=False, enabled_only=False):
        error_message = ""
        try:
            enabled = (active_external_components(self._component_state_path) if enabled_only
                       else read_enabled_components(self._component_state_path))
        except (OSError, ValueError) as error:
            enabled = set()
            error_message = f"无法读取组件启用配置：{error}"
        # 启动时没有启用项就无需解包，组件管理页仍会完整扫描
        if enabled_only and not enabled:
            return (), enabled, error_message
        try:
            if self._package_watch.changed() or not reuse or self._package_cache is None:
                self._package_cache = None
                self._package_cache = discover_components(self._component_directory)
            packages = self._package_cache
        except OSError as error:
            return (), set(), f"无法扫描组件目录：{error}"
        return packages, enabled, error_message

    def _component_package_fingerprint(self, package):
        return component_fingerprint(self._component_directory, package)

    def _component_tray_decision(self, package, item_id, group="tray_items"):
        return component_tray_decision(self._component_directory, self._component_grants_path, package, item_id, group)

    def _save_component_items(self, package, choices):
        grants = self._read_component_permission_grants()
        fingerprint = self._component_package_fingerprint(package)
        record = grants.get(package.id, {})
        if not isinstance(record, dict) or record.get("sha256") != fingerprint:
            record = {"sha256": fingerprint, "permissions": []}
        for (group, item_id), allowed in choices.items():
            if group not in ITEM_GROUPS or item_id not in {item["id"] for item in getattr(package, group)}:
                raise ValueError("组件未声明此操作")
            if not isinstance(record.get(group), dict):
                record[group] = {}
            record[group][item_id] = bool(allowed)
        grants[package.id] = record
        self._write_component_permission_grants(grants)

    def _read_component_permission_grants(self):
        try:
            raw = read_shared_bytes(self._component_grants_path, 256 * 1024 + 1)
        except FileNotFoundError:
            return {}
        if len(raw) > 256 * 1024:
            raise ValueError("组件权限记录过大")
        value = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(value, dict):
            raise ValueError("组件权限记录无效")
        return value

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
        items = {key: current[key] for key in ITEM_GROUPS
                 if isinstance(current, dict) and current.get("sha256") == fingerprint
                 and isinstance(current.get(key), dict)}
        if permissions or items:
            grants[package.id] = {
                "sha256": fingerprint,
                "permissions": sorted(permissions),
                **items,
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
            replace_with_retry(temporary, self._component_grants_path)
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
            permission = "open_web" if QUrl(target).scheme().lower() in ("http", "https") else "open_file"
            if permission not in self._builtin_packages["hwm"].permissions:
                raise ValueError("内置组件未声明打开权限")
            self._component_runtime.open_target(target)
        except (OSError, ValueError) as error:
            self.show_message_popup("无法打开", str(error))

    def run_component_action(self, package, action, data_store):
        required_permission = {
            "open_web": "open_web",
            "open_location": "open_location",
            "open_file": "open_file",
            "cmd": "cmd",
            "powershell": "powershell",
            "worker": "worker",
        }.get(action.get("type"))
        permission_names = {
            "open_web": "打开网页", "open_location": "在文件资源管理器中打开位置或选中文件",
            "open_file": "打开文件或运行应用程序", "cmd": "运行组件包内的 CMD 脚本",
            "powershell": "运行组件包内的 PowerShell 脚本", "worker": "启动组件进程并通过 JSON 消息交互",
            "admin": "以管理员权限运行程序或脚本",
        }
        required = ([required_permission] if required_permission else []) + (["admin"] if action.get("admin") else [])
        missing = [permission for permission in required
                   if not self._component_permission_granted(package, permission)]
        if required_permission is None or missing:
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
                "open_web": ("打开网页", action.get("target", "未知目标")),
                "open_location": ("打开位置", action.get("target", "未知目标")),
                "open_file": (
                    "打开文件",
                    action.get("target", "未知文件")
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
                f"{operation_content}，但是被拦截了"
            )
            def execute_once():
                self.close_popup_page()
                try:
                    self._component_runtime.run_action(package, action, data_store)
                except (OSError, ValueError, KeyError, TypeError) as error:
                    self.show_message_popup("组件运行失败", str(error))

            def execute_without_admin():
                non_admin_action = dict(action)
                non_admin_action.pop("admin", None)
                self.close_popup_page()
                try:
                    self._component_runtime.run_action(package, non_admin_action, data_store)
                except (OSError, ValueError, KeyError, TypeError) as error:
                    self.show_message_popup("组件运行失败", str(error))

            def ask_admin_once():
                if "admin" not in missing:
                    execute_once()
                    return

                def confirm_admin():
                    self.close_popup_page()
                    execute_once()

                confirmation = [
                    {"type": "text", "text": f"{package.name}（{package.id}）已获准执行此操作，现请求本次以管理员身份运行"},
                    {"type": "text", "text": SENSITIVE_COMPONENT_PERMISSIONS["admin"][1]},
                    {"type": "text", "text": "这是一项敏感权限，请在确认信任此组件后再授权！"},
                    {"type": "actions", "footer": True, "buttons": [
                        {"label": "允许管理员运行", "callback": confirm_admin},
                        {"label": "以普通权限运行", "callback": execute_without_admin, "color": ACCENT},
                    ]},
                ]
                self.show_top_level_popup("授权一次敏感权限", entries=confirmation)

            def allow_once():
                operation_missing = [key for key in missing if key != "admin"]
                sensitive = [key for key in operation_missing if key in SENSITIVE_COMPONENT_PERMISSIONS]
                if not sensitive:
                    ask_admin_once()
                    return

                def confirm_operation():
                    self.close_popup_page()
                    ask_admin_once()

                labels = "、".join(SENSITIVE_COMPONENT_PERMISSIONS[key][0] for key in sensitive)
                confirmation = [
                    {"type": "text", "text": f"{package.name}（{package.id}）会被授权一次操作权限：{labels}"},
                    *[{"type": "text", "text": SENSITIVE_COMPONENT_PERMISSIONS[key][1]} for key in sensitive],
                    {"type": "text", "text": "这是一项敏感权限，请在确认信任此组件后再授权！"},
                    {"type": "actions", "footer": True, "buttons": [
                        {"label": "允许此操作", "callback": confirm_operation},
                        {"label": "取消", "callback": self.close_popup_page, "color": ACCENT},
                    ]},
                ]
                self.show_top_level_popup("授权一次敏感权限", entries=confirmation)

            buttons = []
            if required_permission is not None and missing and all(
                permission in package.permissions for permission in required
            ):
                buttons.append({"label": "允许一次", "callback": allow_once})
            buttons.append({
                "label": "确定", "callback": self.close_popup_page, "color": ACCENT,
            })
            entries = [
                {"type": "text", "text": blocked_line},
                {"type": "text", "text": "缺少权限：" + ("、".join(permission_names[permission] for permission in missing) if missing else "未知动作")},
                {"type": "text", "text": "请在组件详细信息的“管理权限”中授权"},
                {
                    "type": "link",
                    "label": f"转到{package.name}（{package.id}）的详细信息",
                    "mode": "goto",
                    "action": lambda: self._open_component_details_from_permission(package),
                },
                {"type": "actions", "footer": True, "buttons": buttons},
            ]
            self.show_top_level_popup("组件操作未授权", entries=entries)
            return
        try:
            self._component_runtime.run_action(package, action, data_store)
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.show_message_popup("组件运行失败", str(error))

    def _open_component_details_from_permission(self, package):
        app_page = self._ensure_page("app", "components")
        self._select_registered_category(app_page, "components")
        self.open_page("app", "components")
        app_page._show_component_details(
            package, replace=self._popup_layer is not None
        )

    def _watch_tray_requests(self):
        # The tray creates the directory on first use and publishes by rename.
        directory = self._component_state_path.parent / "tray_requests"
        target = str(directory if directory.is_dir() else directory.parent)
        watched = self._tray_watcher.directories()
        if target not in watched:
            if watched:
                self._tray_watcher.removePaths(watched)
            if not self._tray_watcher.addPath(target):
                self._tray_request_timer.setSingleShot(False)
                self._tray_request_timer.start()
                return
        self._tray_request_timer.setSingleShot(True)
        if directory.is_dir() and not self._tray_request_timer.isActive():
            self._tray_request_timer.start()

    def _process_component_tray_requests(self):
        directory = self._component_state_path.parent / "tray_requests"
        try:
            requests = sorted(directory.glob("*.json"))[:32]
        except OSError:
            return
        scan = None
        if len(requests) == 32:
            self._tray_request_timer.start()
        for path in requests:
            try:
                if path.is_symlink() or path.stat().st_size > 4096:
                    continue
                request = json.loads(path.read_text(encoding="utf-8"))
                timestamp = request.get("time")
                if type(timestamp) not in (int, float) or not 0 <= time.time() - timestamp <= 30:
                    continue
                if scan is None:
                    scan = self.scan_component_packages(enabled_only=True)
                packages, active, error = scan
                if error:
                    raise ValueError(error)
                package = next((item for item in packages if not item.error and item.id == request.get("package") and item.id in active), None)
                if package is None or self._component_tray_decision(package, request.get("item")) is not True:
                    continue
                item = next((item for item in package.tray_items if item["id"] == request.get("item")), None)
                if item is not None:
                    self._component_runtime.run_action(package, item["run"], ComponentDataStore(
                        APPLICATION_DIR, package.id, package.data_defaults
                    ))
            except (OSError, ValueError, TypeError, AttributeError) as error:
                self.show_message_popup("组件托盘操作失败", str(error))
            finally:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass

    def set_component_enabled(self, package_id, enabled):
        if package_id in self._builtin_packages:
            return self._set_builtin_enabled(package_id, enabled)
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
        packages, enabled, error = self.scan_component_packages(enabled_only=True)
        self._component_startup_error = error
        if error:
            return
        for package in packages:
            if package.error or package.id not in enabled:
                continue
            from dashboard.pages.component import DashboardPackagePage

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

    def show_component_startup_error(self):
        if not self._component_startup_error:
            return
        error = self._component_startup_error
        self.show_message_popup("外部组件未能加载", error)
        self._component_startup_error = ""
