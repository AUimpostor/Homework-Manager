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
import json
from pathlib import Path
import tarfile

from PySide6.QtWidgets import QFileDialog

from config import (
    BACKUP_EXTENSIONS,
    backup_directory,
    backup_display_name,
    backup_created_at,
    backup_modified_time,
    copy_archive_file,
    copy_custom_archive,
    create_manual_backup,
    data_directory,
    list_backups,
    load_config,
    load_stats,
    next_backup_path,
    restore_backup,
    save_assignment_data,
    custom_archive_details,
)
from dashboard.archives import (
    _read_archive_json,
    _read_json_archive,
    _read_uaf_archive,
    _validate_config_archive,
    export_uaf_pdf,
)
from dashboard.builtin_pages import _load_dashboard_entries, builtin_categories, builtin_group_title
from dashboard.constants import ACCENT
from dashboard.page_base import DashboardPage
from dashboard.resources import APPLICATION_DIR, CONFIG_FILE
from dashboard.widgets.inputs import SensitiveLineEdit, SettingsBrowseEdit, SettingsLineEdit, SettingsSwitch
from subscriptionService import manage_vault, vault_state
from runtime import (
    notify_config_saved,
    request_main_action,
    show_export_completed_notification,
    show_windows_notification,
    update_display_startup,
)


def show_vault(dashboard, *, startup=False, resume=None, action=None, after_verify=None):
    try:
        state = vault_state()
        if state == "merge":
            manage_vault()
            page = dashboard._page_instances.get("push")
            if page is not None:
                page.reload_credentials()
            state = vault_state()
        if state in ("locked", "ready"):
            from credentials import Vault
            vault_id = Vault(APPLICATION_DIR).document["id"]
    except ValueError as error:
        dashboard.show_message_popup("无法读取凭据库", str(error))
        return
    except (OSError, TypeError):
        dashboard.show_message_popup("无法读取凭据库", "请恢复配套的推送配置和凭据库")
        return
    if startup:
        dashboard._unlock_card.setVisible(state in ("locked", "legacy"))
    if startup and state in ("ready", "empty"):
        return
    if resume and state == "ready" and action is None:
        resume()
        return
    if state == "ready" and action is None:
        page = dashboard._page_instances.get("push")
        if page is not None:
            page.reload_credentials()
        dashboard._unlock_card.hide()
        return
    if action == "manage" and state in ("empty", "legacy"):
        dashboard.show_message_popup("尚未创建凭据库", "请先在仪表盘的 数据 - 安全 中设置凭据库密码")
        return
    verify = state in ("locked", "ready") and action is not None
    titles = {"empty": "设置凭据库密码", "legacy": "迁移旧推送凭据",
              "ready": "更改凭据库密码", "locked": "解锁凭据库"}
    if verify:
        titles[state] = "验证凭据库密码"
    fields = {}
    if state in ("locked", "ready"):
        fields["password"] = SensitiveLineEdit()
        entries = _load_dashboard_entries("popup/data/vault_unlock.json", {
            **fields, "label": "凭据库密码",
        })
    else:
        fields = {key: SensitiveLineEdit() for key in ("new", "confirm")}
        entries = _load_dashboard_entries("popup/data/vault_setup.json", fields)

    def refresh():
        if not resume:
            page = dashboard._page_instances.get("push")
            if page is not None:
                page.reload_credentials()
        if hasattr(dashboard, "_unlock_card"):
            dashboard._unlock_card.hide()
        data_page = dashboard._page_instances.get("data")
        if data_page is not None:
            data_page.refresh_security()
        request_main_action("schedule")

    def finish():
        refresh()
        popup.go_back()

    def change_password(current):
        new = SensitiveLineEdit()
        confirm = SensitiveLineEdit()

        def discard():
            nonlocal current
            current = None

        def save():
            if new.text() != confirm.text():
                dashboard.show_message_popup("无法保存", "两次输入的新凭据库密码不一致")
                return
            try:
                manage_vault(password=current, new=new.text(), expected_id=vault_id)
            except (ValueError, OSError) as error:
                dashboard.show_message_popup("更改凭据库密码失败", str(error))
                return
            discard()
            finish()

        popup.closed.connect(discard)
        popup.replace_current_page("更改凭据库密码", _load_dashboard_entries("popup/data/vault_password.json", {
            "new": new, "confirm": confirm, "close": dashboard.close_popup_page,
            "save": save, "accent": ACCENT,
        }), animate=True)

    def database(total, counts):
        dashboard.show_top_level_popup("管理凭据库", _load_dashboard_entries("popup/data/vault_manage.json", {
            "note": "SMTP 密码 {password} 项，钉钉 Webhook {webhook} 项，加签密钥 {secret} 项，QQ Bot AppSecret {app_secret} 项".format(**counts),
            "close": dashboard.close_popup_page, "delete": confirm_delete,
        }), description=f"凭据库共保存 {total} 项加密凭据")

    def continue_after_verification():
        if popup._layer_below is not None:
            popup.go_back()
            popup._return_animation.finished.connect(after_verify)
        else:
            popup.closed.connect(after_verify)
            popup.close_popup()

    def submit():
        values = {key: field.text() for key, field in fields.items()}
        if "new" in values and values.pop("confirm") != values["new"]:
            dashboard.show_message_popup("无法保存", "两次输入的新凭据库密码不一致")
            return
        try:
            if state != vault_state():
                raise ValueError("凭据库状态已变化，请重新打开")
            if verify:
                if not values["password"]:
                    raise ValueError("请输入当前凭据库密码")
                _, total, counts = manage_vault(**values, expected_id=vault_id)
                fields["password"].clear()
                refresh()
                if action == "credential":
                    if after_verify is not None:
                        continue_after_verification()
                        return
                    if resume():
                        popup.go_back()
                    return
                if action == "manage":
                    popup.closed.connect(lambda: database(total, counts))
                    popup.close_popup()
                else:
                    change_password(values["password"])
                return
            manage_vault(**values)
        except (ValueError, OSError) as error:
            dashboard.show_message_popup("凭据库操作失败", str(error))
            return
        if after_verify is not None:
            refresh()
            continue_after_verification()
            return
        if resume and not resume():
            dashboard.close_popup_page()
            return
        finish()

    def erase():
        try:
            manage_vault(delete=True, expected_id=vault_id)
        except (ValueError, OSError) as error:
            dashboard.show_message_popup("删除失败", str(error))
            return
        refresh()
        dashboard.close_popup_page()

    def confirm_delete():
        def show_confirmation():
            dashboard.show_top_level_popup(
                "确认永久删除全部凭据密文",
                description="所有组件的凭据将无法恢复",
                entries=_load_dashboard_entries("popup/data/vault_delete.json", {
                    "close": dashboard.close_popup_page, "erase": erase,
                }),
            )

        if dashboard._popup_layer is popup and popup._fullscreen:
            if popup._layer_below is not None:
                popup.go_back()
                popup._return_animation.finished.connect(show_confirmation)
            else:
                popup.closed.connect(show_confirmation)
                popup.close_popup()
        else:
            show_confirmation()

    actions = _load_dashboard_entries("popup/data/vault_actions.json", {
        "close": dashboard.close_popup_page, "delete": confirm_delete,
        "can_delete": state == "locked" and not verify,
        "submit_label": "验证" if verify else "解锁" if state == "locked" else "保存",
        "submit": submit, "accent": ACCENT,
    })
    entries.extend(actions)
    width = round(700 * getattr(dashboard, "_scale", 1.0))
    height = round(620 * getattr(dashboard, "_scale", 1.0))
    previous = dashboard._popup_layer
    if previous is not None and previous.isVisible() and not previous._fullscreen:
        popup = dashboard._stack_fullscreen_popup(
            previous, titles[state], entries, "", width=width, height=height,
        )
    else:
        popup = dashboard.show_top_level_popup(
            titles[state], entries=entries, fullscreen=True,
            width=width, height=height,
        )


class DashboardDataPage(DashboardPage):
    """数据页：使用统计、档案管理与凭据安全"""

    SIDEBAR_GROUP_LABEL = builtin_group_title("data")
    SEARCH_DIRECTORY = "data"
    BACKUP_TYPES = (
        ("config", "配置"),
        ("custom", "自定义数据"),
        ("assignment", "作业"),
    )
    CATEGORY_DEFINITIONS = builtin_categories("data")

    def __init__(self, dashboard, *, initial_category=None):
        self._backup_type = "config"
        self._backup_type_combo = None
        self._backup_list = None
        super().__init__(dashboard, initial_category=initial_category)
        self.group_label.setText(self.SIDEBAR_GROUP_LABEL)

    def _backup_type_label(self):
        return dict(self.BACKUP_TYPES)[self._backup_type]

    def prepare_page(self):
        index = self.category_stack.currentIndex()
        category = self.CATEGORY_DEFINITIONS[index]["id"]
        if category == "backup":
            self._refresh_backups()
        elif category == "overview":
            self.refresh_category(index)

    def _bindings_overview(self):
        return {
            "stats": self._overview_stats,
            "reset_config": self._reset_config,
        }

    def _overview_stats(self):
        stats = load_stats(APPLICATION_DIR)
        return {
            "first_launch_at": stats.get("first_launch_at") or "尚未记录",
            "settings_saved_count": stats.get("settings_saved_count", 0),
            "push_count": stats.get("push_count", 0),
            "push_email_count": stats.get("push_email_count", 0),
            "push_dingtalk_count": stats.get("push_dingtalk_count", 0),
            "push_qq_bot_count": stats.get("push_qq_bot_count", 0),
        }

    def _bindings_security(self):
        return {
            "manage_vault": lambda: show_vault(self.dashboard, action="manage"),
            "vault_password": lambda: show_vault(self.dashboard, action="password"),
        }

    def _ready_security(self, page, entries):
        self._security_controls = self._category_components[page]
        self.refresh_security()

    def refresh_security(self):
        if hasattr(self, "_security_controls"):
            exists = (data_directory(APPLICATION_DIR) / "credentials.json").is_file()
            self._security_controls.select_category(int(exists))
            self._security_controls["manage"].setEnabled(exists)

    def _bindings_backup(self):
        return {
            "backup_types": self.BACKUP_TYPES,
            "backup_type": self._backup_type,
            "create_backup": self._create_backup,
            "refresh_backups": lambda *_args: self._refresh_backups(),
            "export_backup": self._export_backup,
            "restore_backup": self._restore_backup,
            "delete_backup": self._delete_backup,
        }

    def _ready_backup(self, page, entries):
        components = self._category_components[page]
        self._backup_list = components["backups"]
        self._backup_type_combo = components["backup_type"]
        self._configure_backup_combo(self._scale)
        self._backup_type_combo.currentIndexChanged.connect(self._on_backup_type_changed)

    def _export_backup(self, record, index):
        if self._backup_type == "custom":
            self._choose_custom_directories(
                Path(record["path"]), "导出",
                lambda selected: self._export_backup_file(record, "tar", selected),
            )
            return
        if self._backup_type == "config":
            self._export_backup_file(record, "json")
            return
        self.dashboard.show_top_level_popup(
            "导出作业",
            entries=_load_dashboard_entries("popup/data/export.json", {
                "callback": lambda: self._export_backup_file(record, 'json'),
                "callback_2": lambda: self._export_backup_file(record, 'uaf'),
                "close_popup_page": self.dashboard.close_popup_page,
            }),
        )

    def _show_data_component(self, directory):
        dashboard = self.dashboard
        package = dashboard._builtin_packages.get(directory)
        if package is None:
            packages, _, _ = dashboard.scan_component_packages()
            package = next((item for item in packages if item.id == directory), None)
        if package is None:
            dashboard.show_message_popup(
                "组件详细信息", "未找到此目录对应的已安装组件，仍可选择该目录",
            )
            return
        dashboard._ensure_page("app", "components")._show_component_details(package)

    def _show_data_info(self, directory, descriptions, selected, refresh):
        controls = {}
        entries = []
        for path, text in descriptions.items():
            label = "根目录直属文件 (.)" if path == "." else path
            control = SettingsSwitch(label, show_state_text=False)
            control.setChecked(path in selected)
            controls[path] = control
            entries.append({"type": "checkbox", "control": control})
            if text:
                entries.append({"type": "text", "text": text})

        def confirm():
            selected.clear()
            selected.update(path for path, control in controls.items() if control.isChecked())
            refresh()
            self.dashboard.close_popup_page()

        header, footer = _load_dashboard_entries("popup/data/custom_directories.json", {
            "text": f"选择“{directory}”的数据目录", "close": self.dashboard.close_popup_page,
            "operation": "确定", "confirm": confirm, "accent": ACCENT,
        })
        self.dashboard.show_top_level_popup("数据信息", entries=[header, *entries, footer])

    def _bind_directory_selection(self, directory, control, descriptions, selected):
        def refresh():
            control.setChecked(len(selected) == len(descriptions))
            control.setText(f"{directory} 全选 ({len(selected)}/{len(descriptions)})")

        def select_all(checked):
            selected.clear()
            if checked:
                selected.update(descriptions)
            refresh()

        control.clicked.connect(select_all)
        refresh()
        return lambda: self._show_data_info(directory, descriptions, selected, refresh)

    def _choose_custom_directories(self, source, operation, callback):
        try:
            directories, descriptions = custom_archive_details(source)
        except (OSError, ValueError, tarfile.TarError, NotImplementedError) as error:
            self.dashboard.show_message_popup(f"{operation}档案失败", str(error))
            return
        if not directories:
            self.dashboard.show_message_popup("自定义数据", f"档案中没有可{operation}的数据")
            return

        entries = []
        controls = {}
        selections = {}
        for directory in directories:
            label = "根目录下的文件" if directory == "." else directory
            control = SettingsSwitch(label, show_state_text=False)
            control.setChecked(True)
            controls[directory] = control
            info = None
            if descriptions.get(directory):
                selections[directory] = set(descriptions[directory])
                info = self._bind_directory_selection(
                    directory, control, descriptions[directory], selections[directory],
                )
            filename = "custom_directory_root.json" if directory == "." else "custom_directory_component.json"
            entries.extend(_load_dashboard_entries(f"popup/data/{filename}", {
                "control": control,
                "has_info": info is not None,
                "info": info,
                "details": lambda name=directory: self._show_data_component(name),
            }))

        def confirm():
            selected = {}
            for name, control in controls.items():
                if name in selections:
                    if selections[name]:
                        selected[name] = selections[name].copy()
                elif control.isChecked():
                    selected[name] = None
            if not selected:
                self.dashboard.show_message_popup("未选择数据", "请至少选择一个数据目录")
                return
            callback(selected)

        template = _load_dashboard_entries("popup/data/custom_directories.json", {
            "text": f"选择要{operation}的数据目录", "close": self.dashboard.close_popup_page,
            "operation": operation, "confirm": confirm, "accent": ACCENT,
        })
        entries.insert(0, template[0])
        entries.append(template[1])
        self.dashboard.show_top_level_popup(f"{operation}自定义数据", entries=entries)

    def _export_backup_file(self, record, export_type, directories=None):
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
                export_uaf_pdf(raw, Path(path), backup_date, load_config(CONFIG_FILE),
                               now=backup_created_at(source))
            elif export_type == "tar":
                copy_custom_archive(source, path, directories)
            else:
                copy_archive_file(source, path)
        except (OSError, ValueError, TypeError, tarfile.TarError, NotImplementedError) as error:
            self.dashboard.show_message_popup("导出失败", str(error))
            return
        if self._backup_type != "config":
            self.dashboard.close_popup_page()
        show_export_completed_notification(Path(path))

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

    @staticmethod
    def _import_file_types(backup_type):
        return {
            "assignment": (
                "作业档案 (*.pdf *.json *.json.bak);;UAF PDF (*.pdf);;Homework Manager 作业原始 JSON (*.json *.json.bak)",
                (".pdf", ".json", ".json.bak"),
            ),
            "config": ("Homework Manager 配置 JSON (*.json *.json.bak)", (".json", ".json.bak")),
            "custom": ("Homework Manager 自定义数据 TAR (*.tar)", (".tar",)),
        }[backup_type]

    def _create_backup(self):
        backup_type = self._backup_type
        name_control = SettingsLineEdit()
        self._scale_control(name_control, self._scale)
        file_filter, _extensions = self._import_file_types(backup_type)
        import_browse = SettingsBrowseEdit(
            file_filter, title=f"导入{self._backup_type_label()}档案",
        )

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
            "assignment": "Homework Manager 作业原始 JSON 或 UAF PDF",
            "config": "配置档案不含推送配置和凭据库，迁移请复制整个 HWM 文件夹",
            "custom": "Homework Manager 自定义数据 TAR",
        }[backup_type]
        entries = _load_dashboard_entries("popup/data/create.json", {
            "name": name_control,
            "import_browse": import_browse,
            "commit": commit,
            "accent": ACCENT,
            "import_note": format_note,
            "import_archive": lambda: self._import_archive(
                backup_type, name_control.text(), import_browse.text()
            ),
            "close": self.dashboard.close_popup_page,
        })
        self.dashboard.show_top_level_popup(
            "创建档案 - {}".format(self._backup_type_label()), entries=entries,
        )

    def _import_archive(self, backup_type, name, path):
        path = path.strip()
        if not path:
            self.dashboard.show_message_popup("导入档案失败", "请选择要导入的档案文件")
            return
        _file_filter, extensions = self._import_file_types(backup_type)
        source = Path(path)
        filename = source.name.lower()
        if not filename.endswith(extensions):
            self.dashboard.show_message_popup(
                "导入档案失败", "此档案类别支持的扩展名为 " + "、".join(extensions),
            )
            return
        stem = source.name[:-len(".json.bak")] if filename.endswith(".json.bak") else source.stem
        name = name.strip() or f"导入 {stem}"
        if backup_type == "custom":
            self._choose_custom_directories(
                source, "导入",
                lambda selected: self._import_archive_file(source, backup_type, name, selected),
            )
            return
        self._import_archive_file(source, backup_type, name)

    def _import_archive_file(self, source, backup_type, name, directories=None):
        watermark_found = True
        try:
            destination = next_backup_path(
                backup_directory(APPLICATION_DIR, backup_type),
                BACKUP_EXTENSIONS[backup_type], name=name,
            )
            if backup_type == "custom":
                copy_custom_archive(source, destination, directories)
            elif backup_type == "assignment":
                if source.suffix.lower() == ".pdf":
                    archive, watermark_found = _read_uaf_archive(source, config=load_config(CONFIG_FILE))
                else:
                    archive = _read_json_archive(source)
                save_assignment_data(destination, archive)
            else:
                copy_archive_file(source, destination, validate=_validate_config_archive)
        except (OSError, ValueError, TypeError, RecursionError, NotImplementedError, tarfile.TarError) as error:
            self.dashboard.show_message_popup("导入档案失败", str(error))
            return
        if backup_type == "custom":
            self.dashboard._popup_layer.close_popup()
        else:
            self.dashboard.close_popup_page()
        self._refresh_backups()
        if not watermark_found:
            self.dashboard.show_message_popup(
                "作业数据已导入",
                "已从 PDF 附件导入作业数据，但无法通过文本确认每页都有标准水印，文件的完整 UAF 合规性尚未确认",
            )
            return
        show_windows_notification(
            f"已导入档案：{backup_display_name(destination)}", "导入完成",
        )

    def _restore_backup(self, record, index):
        backup_type = self._backup_type
        automatic_backup = None
        message = f"确定应用{self._backup_type_label()}档案“{record['title']}”吗？"
        if backup_type == "custom":
            message += "档案中的文件会覆盖当前同路径的自定义数据"
        elif backup_type == "config":
            message += "应用配置不会更改推送凭据，旧推送备份需在原电脑使用原 Windows 用户迁移"
        else:
            message += "此档案会覆盖当前数据"
        automatic_backup = SettingsSwitch(
            "应用前，自动备份当前的档案", show_state_text=False
        )
        automatic_backup.setChecked(True)

        def confirm():
            try:
                if backup_type == "assignment":
                    _read_json_archive(Path(record["path"]))
                elif backup_type == "config":
                    _validate_config_archive(Path(record["path"]))
                restore_backup(
                    APPLICATION_DIR, backup_type, record["path"],
                    create_automatic_backup=(
                        automatic_backup is None or automatic_backup.isChecked()
                    ),
                )
            except (
                OSError, ValueError, tarfile.TarError, json.JSONDecodeError,
            ) as error:
                self.dashboard.show_message_popup("应用失败", str(error))
                return
            self.dashboard.close_popup_page()
            self._after_restore()

        entries = _load_dashboard_entries("popup/data/restore.json", {
                "message": message,
                "close_popup_page": self.dashboard.close_popup_page,
                "confirm": confirm,
                "accent": ACCENT,
            })
        entries.insert(1, {
            "type": "checkbox",
            "label": "应用前，自动备份当前的档案",
            "control": automatic_backup,
        })
        self.dashboard.show_top_level_popup("应用档案", entries=entries)

    def _delete_backup(self, record, index, button=None):
        name = Path(record["path"]).name.split(".", 1)[0]
        automatic = name.startswith("auto_") and name[5:].isdigit()

        def confirm():
            try:
                Path(record["path"]).unlink()
            except OSError as error:
                self.dashboard.show_message_popup("删除失败", str(error))
                return
            if not automatic:
                self.dashboard.close_popup_page()
            self._refresh_backups()

        if automatic:
            if button is None:
                confirm()
                return
            self.dashboard.show_confirmation_menu(
                button, "\u00a0\u00a0确定删除档案", confirm, icon="\uE73E"
            )
            return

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
            self.dashboard.close_popup_page()
            request_main_action("erase_data")

        self.dashboard.show_top_level_popup(
            "移除所有数据",
            entries=_load_dashboard_entries("popup/data/reset_config.json", {
                "close_popup_page": self.dashboard.close_popup_page,
                "confirm": confirm,
                "accent": ACCENT,
            }),
        )

    def _after_restore(self):
        if self._backup_type == "custom":
            notify_config_saved()
        settings_page = self.dashboard._page_instances.get("settings")
        if settings_page is not None:
            settings_page._config = load_config(CONFIG_FILE)
            settings_page._animation_params.clear()
            settings_page._title_theme_params.clear()
            settings_page._tray_menu_prefs = None
            settings_page._load_values()
        if self._backup_type == "config":
            self.dashboard.invalidate_assignment_page()
            config = load_config(CONFIG_FILE)
            try:
                update_display_startup(
                    bool(config.get("auto_start_display", True))
                )
            except OSError:
                pass
        elif self._backup_type == "assignment":
            self.dashboard.invalidate_assignment_page()
        self._refresh_backups()
        show_windows_notification(
            "已应用{}档案".format(self._backup_type_label()), "应用完成"
        )

    def _select_category(self, index, record=True):
        super()._select_category(index, record)
        if self.CATEGORY_DEFINITIONS[index]["id"] == "backup" and self.dashboard._active_page is self:
            self._refresh_backups()

    def _configure_backup_combo(self, scale):
        if self._backup_type_combo is None:
            return
        self._scale_control(self._backup_type_combo, scale)

    def apply_scale(self, scale):
        changed = self._scale != scale
        super().apply_scale(scale)
        self._configure_backup_combo(scale)
        if changed and self._backup_list is not None:
            self._backup_list.refresh()
