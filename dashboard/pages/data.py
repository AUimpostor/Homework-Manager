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
    load_assignment_data,
    load_config,
    load_stats,
    next_backup_path,
    restore_backup,
    save_assignment_data,
    validate_custom_archive,
)
from dashboard.archives import (
    _read_archive_json,
    _read_json_archive,
    _read_uaf_archive,
    _validate_config_archive,
    export_uaf_pdf,
)
from dashboard.builtin_pages import _load_dashboard_entries
from dashboard.constants import ACCENT
from dashboard.page_base import DashboardPage
from dashboard.resources import APPLICATION_DIR, CONFIG_FILE
from dashboard.widgets.inputs import SettingsBrowseEdit, SettingsLineEdit, SettingsSwitch
from runtime import (
    notify_config_saved,
    request_main_action,
    show_export_completed_notification,
    show_windows_notification,
    update_display_startup,
)


class DashboardDataPage(DashboardPage):
    """数据页：使用统计与档案管理"""

    SIDEBAR_GROUP_LABEL = "数据"
    SEARCH_DIRECTORY = "data"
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
            "content": "管理档案",
            "glyph": "\uE777",
            "id": "backup",
            "builder": "_build_backup_category",
        },
    )

    def __init__(self, dashboard, *, initial_category=None):
        self._backup_type = "config"
        self._backup_type_combo = None
        self._backup_list = None
        super().__init__(dashboard, initial_category=initial_category)
        self.search.setPlaceholderText("查找项目和功能")
        self.group_label.setText(self.SIDEBAR_GROUP_LABEL)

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
        return page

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

    def _choose_custom_directories(self, source, operation, callback):
        try:
            directories = validate_custom_archive(source)
        except (OSError, ValueError, tarfile.TarError, NotImplementedError) as error:
            self.dashboard.show_message_popup(f"{operation}档案失败", str(error))
            return
        if not directories:
            self.dashboard.show_message_popup("自定义数据", f"档案中没有可{operation}的数据")
            return

        entries = [{"type": "text", "text": f"选择要{operation}的数据目录"}]
        controls = {}
        for directory in directories:
            label = "根目录下的文件" if directory == "." else directory
            control = SettingsSwitch(label, show_state_text=False)
            control.setChecked(True)
            controls[directory] = control
            entry = {"type": "checkbox", "control": control}
            if directory != ".":
                entry["link"] = {
                    "label": "查看数据所属组件的详细信息",
                    "action": lambda name=directory: self._show_data_component(name),
                }
            entries.append(entry)

        def confirm():
            selected = [name for name, control in controls.items() if control.isChecked()]
            if not selected:
                self.dashboard.show_message_popup("未选择数据", "请至少选择一个数据目录")
                return
            callback(selected)

        entries.append({"type": "actions", "footer": True, "buttons": [
            {"label": "取消", "callback": self.dashboard.close_popup_page},
            {"label": operation, "callback": confirm, "color": ACCENT},
        ]})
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
            "config": "Homework Manager 配置 JSON",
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
            data = load_assignment_data(
                data_directory(APPLICATION_DIR) / "assignment.json"
            )
            try:
                from runtime import notify_display_assignments_updated
                notify_display_assignments_updated(data)
            except (OSError, TimeoutError, ValueError):
                pass
        self._refresh_backups()
        show_windows_notification(
            "已应用{}档案".format(self._backup_type_label()), "应用完成"
        )

    def _select_category(self, index, record=True):
        super()._select_category(index, record)
        if index == 1 and self.dashboard._active_page is self:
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
