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

import html
import json
from pathlib import Path
import tempfile
import threading
import time
import webbrowser

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QSizePolicy, QSpacerItem

from config import data_directory, update_stats
from assignment_schedule import WEEKDAYS
from dashboard.widgets.text import MarkdownLabel
from dashboard.builtin_pages import _load_dashboard_entries, builtin_categories, builtin_group_title
from dashboard.constants import ACCENT
from dashboard.theme import theme_color
from dashboard.page_base import DashboardPage
from dashboard.page_layout import build_standard_dashboard_footer
from dashboard.resources import APPLICATION_DIR
from dashboard.widgets.inputs import (
    LongTextEdit,
    SettingsComboBox,
    SettingsLineEdit,
    SensitiveLineEdit,
    SettingsSwitch,
)
from dashboard.widgets.lists import DashboardSchemaList
from runtime import request_main_action, show_windows_notification
from dashboard.pages.data import show_vault
from subscriptionService import enabled_subscribers, vault_state


class DashboardPushSignals(QObject):
    smtp_checked = Signal(object)
    push_finished = Signal(object)
    push_progress = Signal(str)


class DashboardPushPage(DashboardPage):
    """Native dashboard UI for email, DingTalk and QQ Bot push channels."""

    SIDEBAR_GROUP_LABEL = builtin_group_title("push")
    SEARCH_DIRECTORY = "push"
    CATEGORY_DEFINITIONS = builtin_categories("push")
    SALUTATIONS = ("无", "同学", "妈妈", "爸爸", "爷爷", "奶奶", "家长", "老师", "自定义")

    def __init__(self, dashboard, *, initial_category=None):
        self._animation_link_gap = QSpacerItem(
            0, 0, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
        )
        self._tray_link_gap = QSpacerItem(
            0, 0, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
        )
        self._push_footer_components = None
        from subscriptionService import load_settings
        self.push_settings = load_settings(allow_locked=True)
        self.schedule_weekdays = list(self.push_settings.get("schedule_weekdays", range(7)))
        self._source_vars = {}
        self.security = None
        self.smtp_status_label = None
        self._component_controls = []
        self._smtp_check_generation = 0
        self._push_in_progress = False
        super().__init__(dashboard, initial_category=initial_category)
        self.group_label.setText(self.SIDEBAR_GROUP_LABEL)
        self._update_send_push_button()
        self._update_save_format_button()
        self._push_signals = DashboardPushSignals(self)
        self._push_signals.smtp_checked.connect(self._show_smtp_result)
        self._push_signals.push_finished.connect(self._show_push_result)
        self._push_signals.push_progress.connect(self.status.setText)

    def reload_credentials(self):
        from subscriptionService import load_settings
        self.push_settings = load_settings(allow_locked=True)
        self.status.setText("")
        if hasattr(self, "subscriber_list"):
            self.subscriber_list.set_data(self.push_settings["subscribers"])
        if hasattr(self, "dingtalk_list"):
            self.dingtalk_list.set_data(self.push_settings["dingtalk_subscribers"])
        if hasattr(self, "qq_bot_list"):
            self.qq_bot_list.set_data(self.push_settings.get("qq_bot_subscribers", []))
            self.qq_bot_list.clear_selection()
        self._update_send_push_button()
        self._update_save_format_button()

    def _build_footer(self, layout):
        entries = _load_dashboard_entries("push/footer.json", {
            **{f'{category["id"]}_category': index
               for index, category in enumerate(self.CATEGORY_DEFINITIONS)},
            "save_schedule": self._save_schedule,
            "send_push": self._show_send_push_confirm,
            "dingtalk_message": self._open_dingtalk_message_popup,
            "send_dingtalk": self._show_send_dingtalk_confirm,
            "qq_bot_message": self._open_qq_bot_message_popup,
            "send_qq_bot": self._show_send_qq_bot_confirm,
            "edit_settings": self._open_settings_file,
            "save_format": self._save_format,
        })
        footer, widgets = build_standard_dashboard_footer(self, entries)
        layout.addWidget(footer)
        self._push_footer_components = widgets
        self.status = widgets["status"]
        self.save_schedule_button = widgets["save_schedule"]
        self.send_push_button = widgets["send_push"]
        self.dingtalk_message_button = widgets["dingtalk_message"]
        self.send_dingtalk_button = widgets["send_dingtalk"]
        self.qq_bot_message_button = widgets["qq_bot_message"]
        self.send_qq_bot_button = widgets["send_qq_bot"]
        self.edit_settings_button = widgets["edit_settings"]
        self.save_format_button = widgets["save_format"]
        self.save_format_button.setEnabled(False)

    def _select_category(self, index, record=True):
        super()._select_category(index, record)
        if self._push_footer_components is not None:
            self._push_footer_components.select_category(index)

    def _configure_component(self, control, track=True):
        self._scale_control(control, self._scale)
        if track and control not in self._component_controls:
            self._component_controls.append(control)
        return control

    def _bindings_mail(self):
        return {
            **self._subscriber_bindings(
                "subscribers", "email", self._open_subscriber_editor, "确定移除收件邮箱"
            ),
            "open_smtp_settings": self._open_smtp_popup,
        }

    def _ready_mail(self, page, entries):
        self.subscriber_list = self._category_components[page]["subscribers"]
        self._update_send_push_button()

    def _save_push_settings(self):
        from subscriptionService import save_settings
        try:
            save_settings(self.push_settings)
        except (OSError, ValueError, TypeError) as error:
            self.status.setText("保存失败：{}".format(error))
            return False
        self.status.setText("推送设置已保存")
        self._update_send_push_button()
        return True

    def _update_send_push_button(self):
        if self.push_settings.locked and hasattr(self, "status"):
            self.status.setText("请在仪表盘的 数据 - 安全 中解锁或迁移凭据库")
        button = getattr(self, "send_push_button", None)
        has_recipients = bool(enabled_subscribers(self.push_settings.get("subscribers", [])))
        if button is not None:
            button.setEnabled(has_recipients and not self._push_in_progress and not self.push_settings.locked)
        dingtalk_button = getattr(self, "send_dingtalk_button", None)
        has_dingtalk = bool(enabled_subscribers(self.push_settings.get("dingtalk_subscribers", [])))
        if dingtalk_button is not None:
            dingtalk_button.setEnabled(has_dingtalk and not self._push_in_progress and not self.push_settings.locked)
        message_button = getattr(self, "dingtalk_message_button", None)
        if message_button is not None:
            message_button.setEnabled(
                has_dingtalk
                and not self.push_settings.locked
                and not self._push_in_progress
            )
        has_qq_bot = bool(enabled_subscribers(self.push_settings.get("qq_bot_subscribers", [])))
        for name in ("send_qq_bot_button", "qq_bot_message_button"):
            button = getattr(self, name, None)
            if button is not None:
                button.setEnabled(has_qq_bot and not self._push_in_progress and not self.push_settings.locked)

    def _show_send_push_confirm(self):
        if self._push_in_progress:
            return
        self.dashboard.show_confirmation_menu(
            self.send_push_button,
            "\u00a0\u00a0确定推送作业（邮件）",
            lambda: self._send_push_now("email", "subscribers"),
            icon="\uE73E",
        )

    def _send_push_now(self, channel, key):
        recipients = [dict(item) for item in enabled_subscribers(self.push_settings.get(key, []))]
        if not recipients or self._push_in_progress:
            self._update_send_push_button()
            return
        self._start_push_worker(channel, recipients)

    def _start_push_worker(self, channel, recipients, manual=False, text=None):
        from subscriptionService import load_settings
        try:
            current = load_settings()
            if current != self.push_settings:
                self.reload_credentials()
                self.status.setText("推送配置已变化，请核对后重新发送")
                return
        except (ValueError, OSError, TypeError):
            self.status.setText("无法读取推送凭据，请在仪表盘的 数据 - 安全 中检查凭据库")
            return
        settings = dict(self.push_settings)
        settings["source"] = dict(self.push_settings.get("source", {}))
        settings["subscribers"] = list(self.push_settings.get("subscribers", []))
        settings["dingtalk_subscribers"] = list(
            self.push_settings.get("dingtalk_subscribers", [])
        )
        settings["qq_bot_subscribers"] = list(self.push_settings.get("qq_bot_subscribers", []))
        self._push_in_progress = True
        self._update_send_push_button()
        status = {"email": "正在发送邮件…", "dingtalk": "正在发送钉钉消息…", "qq_bot": "正在提交 QQ Bot 消息…"}[channel]
        self.status.setText(status)

        def worker():
            try:
                if channel == "email":
                    from subscriptionService import send_push
                    result = (channel, True, send_push(
                        settings, recipients=recipients
                    ), [])
                elif manual:
                    from subscriptionService import send_dingtalk_message, send_qq_bot_message
                    if channel == "qq_bot":
                        send_qq_bot_message(recipients[0], text, progress=lambda status: self._emit_worker_signal("push_progress", status))
                    else:
                        send_dingtalk_message(recipients[0], text)
                    result = (channel + "_manual", True, 1, [])
                else:
                    from subscriptionService import send_dingtalk, send_qq_bot
                    if channel == "qq_bot":
                        outcome = send_qq_bot(settings, recipients=recipients, progress=lambda status: self._emit_worker_signal("push_progress", status))
                    else:
                        outcome = send_dingtalk(settings, recipients=recipients)
                    result = (
                        channel, not outcome["errors"], outcome["sent"],
                        outcome["errors"],
                    )
            except Exception as error:
                result = (
                    channel + "_manual" if manual else channel,
                    False, 0, [str(error)],
                )
            self._emit_worker_signal("push_finished", result)

        threading.Thread(target=worker, daemon=True).start()

    def _show_push_result(self, result):
        channel, succeeded, count, errors = result
        self._push_in_progress = False
        self._update_send_push_button()
        if count and not channel.endswith("_manual"):
            try:
                update_stats(
                    APPLICATION_DIR,
                    push_count=1,
                    push_emails=count if channel == "email" else 0,
                    push_dingtalks=count if channel.startswith("dingtalk") else 0,
                    push_qq_bot_messages=count if channel == "qq_bot" else 0,
                )
            except OSError:
                pass
        if channel == "email" and succeeded:
            self.status.setText("邮件已发送至 {} 个订阅账户".format(count))
        elif channel == "dingtalk_manual" and succeeded:
            self.status.setText("钉钉消息已发送")
        elif channel == "dingtalk" and not errors:
            self.status.setText("钉钉消息已发送至 {} 个接收群组".format(count))
        elif channel == "qq_bot_manual" and succeeded:
            self.status.setText("QQ 群消息已提交")
        elif channel == "qq_bot" and not errors:
            self.status.setText("已向 QQ 群提交 {} 条消息".format(count))
        elif channel == "qq_bot" and count and errors:
            self.status.setText(
                "QQ Bot 已提交 {} 条，{} 条失败：{}".format(
                    count, len(errors), "；".join(errors)
                )
            )
        elif count and errors:
            self.status.setText(
                "{} 个目标发送成功，{} 个失败：{}".format(
                    count, len(errors), "；".join(errors)
                )
            )
        else:
            self.status.setText("发送失败：{}".format("；".join(errors)))

    def _subscriber_bindings(self, key, identity, editor, confirmation):
        def find(record, position):
            items = self.push_settings.get(key, [])
            if identity is None or not record.get(identity):
                if 0 <= position < len(items) and items[position] == record:
                    return position
                return None
            return next((
                index for index, item in enumerate(items)
                if item.get(identity) == record.get(identity)
            ), None)

        def edit(record, _index):
            index = find(record, _index)
            if index is not None:
                editor(index)

        def toggle(record, _index):
            index = find(record, _index)
            if index is not None:
                item = self.push_settings[key][index]
                self._save_subscriber(key, index, {**item, "enabled": item.get("enabled") is False})

        def remove(record, _index, button=None):
            def remove_record():
                index = find(record, _index)
                if index is not None:
                    items = list(self.push_settings[key])
                    DashboardSchemaList.remove_item(items, index)
                    return self._save_subscribers(key, items)
                return False

            def confirm():
                if key == "dingtalk_subscribers" and (record.get("webhook") or record.get("secret")):
                    show_vault(self.dashboard, action="credential", resume=remove_record)
                    return
                if key == "qq_bot_subscribers" and record.get("app_secret"):
                    show_vault(self.dashboard, action="credential", resume=remove_record)
                    return
                remove_record()

            if button is None:
                confirm()
            else:
                self.dashboard.show_confirmation_menu(
                    button, "\u00a0\u00a0" + confirmation, confirm, icon="\uE73E"
                )

        def reorder(_records, order):
            items = self.push_settings.get(key, [])
            if sorted(order) == list(range(len(items))):
                self._save_subscribers(key, [items[i] for i in order], reordered=True)

        return {
            "subscribers": self.push_settings.get(key, []),
            "add_subscriber": lambda: editor(),
            "edit_subscriber": edit,
            "remove_subscriber": remove,
            "toggle_subscriber": toggle,
            "subscriber_toggle_label": lambda item: "启用" if item.get("enabled") is False else "禁用",
            "reorder_subscribers": reorder,
        }

    def _save_subscriber(self, key, index, record):
        items = list(self.push_settings.get(key, []))
        if index is None:
            DashboardSchemaList.add_item(items, record)
        else:
            items[index] = record
        return self._save_subscribers(key, items)

    def _save_subscribers(self, key, items, *, reordered=False):
        view = getattr(self, {
            "subscribers": "subscriber_list",
            "dingtalk_subscribers": "dingtalk_list",
            "qq_bot_subscribers": "qq_bot_list",
        }[key])
        original = self.push_settings.get(key, [])
        self.push_settings[key] = items
        if not self._save_push_settings():
            self.push_settings[key] = original
            if reordered:
                view.set_data(original)
            return False
        if not reordered:
            view.set_data(items)
            if key == "qq_bot_subscribers":
                view.clear_selection()
        return True

    def _open_subscriber_editor(self, account_index=None):
        editing = account_index is not None
        original = (
            dict(self.push_settings["subscribers"][account_index])
            if editing else {}
        )
        nickname = self._configure_component(
            SettingsLineEdit(str(original.get("nickname", ""))), track=False
        )
        salutation = self._configure_component(
            SettingsComboBox(), track=False
        )
        salutation.addItems(self.SALUTATIONS)
        current_greeting = str(original.get("salutation", ""))
        if current_greeting in self.SALUTATIONS:
            preset = current_greeting
        elif current_greeting:
            preset = "自定义"
        else:
            preset = "同学"
        salutation.setCurrentText(preset)
        custom_salutation = self._configure_component(
            SettingsLineEdit(
                "" if preset != "自定义" else current_greeting
            ),
            track=False,
        )
        address = self._configure_component(
            SettingsLineEdit(str(original.get("email", ""))), track=False
        )
        custom_entry = {
            "type": "item",
            "label": "自定义称呼",
            "control": custom_salutation,
        }

        def sync_custom_row():
            row = custom_entry.get("row")
            if row is not None:
                row.setVisible(salutation.currentText() == "自定义")

        salutation.currentTextChanged.connect(sync_custom_row)

        def commit():
            name = nickname.text().strip()
            email = address.text().strip()
            greeting = (
                custom_salutation.text().strip()
                if salutation.currentText() == "自定义"
                else ("" if salutation.currentText() == "无" else salutation.currentText())
            )
            if not name or (salutation.currentText() == "自定义" and not greeting) or "@" not in email:
                self.dashboard.show_message_popup(
                    "信息不完整", "请填写昵称、称呼和有效的电子邮箱地址"
                )
                return
            for index, person in enumerate(self.push_settings.get("subscribers", [])):
                if index != account_index and person.get("email", "").casefold() == email.casefold():
                    self.dashboard.show_message_popup(
                        "账户已存在", "该电子邮箱已添加"
                    )
                    return
            person = {
                "nickname": name,
                "salutation": greeting,
                "email": email,
                "enabled": original.get("enabled", True),
            }
            if self._save_subscriber("subscribers", account_index, person):
                self.status.setText(
                    "已{}订阅账户：{}".format("编辑" if editing else "添加", name)
                )
                self.dashboard.close_popup_page()

        entries = _load_dashboard_entries("popup/push/mail_subscriber.json", {
            "nickname": nickname,
            "salutation": salutation,
            "custom_entry": custom_entry,
            "address": address,
            "close_popup_page": self.dashboard.close_popup_page,
            "commit": commit,
            "accent": ACCENT,
        })
        self.dashboard.show_top_level_popup(
            "编辑收件邮箱" if editing else "添加收件邮箱",
            entries=entries,
        )
        sync_custom_row()

    def _bindings_dingtalk(self):
        return {
            **self._subscriber_bindings(
                "dingtalk_subscribers", "webhook", self._open_dingtalk_editor, "确定移除接收群组"
            ),
        }

    def _ready_dingtalk(self, page, entries):
        self.dingtalk_list = self._category_components[page]["subscribers"]
        self._update_send_push_button()

    def _open_dingtalk_editor(self, subscriber_index=None, *, authorized=False):
        try:
            state = vault_state() if not authorized else None
        except (OSError, ValueError) as error:
            self.dashboard.show_message_popup("无法读取凭据库", str(error))
            return
        if state in ("empty", "legacy", "merge", "ready", "locked"):
            def open_verified():
                self.reload_credentials()
                self._open_dingtalk_editor(subscriber_index, authorized=True)
            show_vault(self.dashboard, action="credential", after_verify=open_verified)
            return
        if self.push_settings.locked:
            show_vault(self.dashboard)
            return
        editing = subscriber_index is not None
        original = (
            dict(self.push_settings["dingtalk_subscribers"][subscriber_index])
            if editing else {}
        )
        name = self._configure_component(
            SettingsLineEdit(str(original.get("name", ""))), track=False
        )
        webhook = self._configure_component(
            SensitiveLineEdit(str(original.get("webhook", ""))), track=False
        )
        secret = self._configure_component(
            SensitiveLineEdit(str(original.get("secret", ""))), track=False
        )

        def commit(resuming=False):
            from subscriptionService import validate_dingtalk_subscriber
            subscriber = {
                **original,
                "name": name.text().strip(),
                "webhook": webhook.text().strip(),
                "secret": secret.text().strip(),
                "enabled": original.get("enabled", True),
            }
            if not subscriber["name"]:
                self.dashboard.show_message_popup(
                    "信息不完整", "请填写接收群组名称"
                )
                return
            try:
                validate_dingtalk_subscriber(subscriber)
            except ValueError as error:
                self.dashboard.show_message_popup("Webhook 无效", str(error))
                return
            for index, existing in enumerate(
                self.push_settings.get("dingtalk_subscribers", [])
            ):
                if index == subscriber_index:
                    continue
                if existing.get("webhook", "").casefold() == subscriber["webhook"].casefold():
                    self.dashboard.show_message_popup(
                        "接收群组已存在", "该自定义机器人 Webhook 已添加"
                    )
                    return
            if not resuming:
                try:
                    state = vault_state()
                    changed = any(subscriber[key] != original.get(key, "") for key in ("webhook", "secret"))
                    if state == "empty" or (state == "ready" and changed and not authorized):
                        show_vault(self.dashboard, resume=lambda: commit(True),
                                   action="credential" if state == "ready" else None)
                        return
                except (OSError, ValueError) as error:
                    self.dashboard.show_message_popup("无法读取凭据库", str(error))
                    return
            if self._save_subscriber("dingtalk_subscribers", subscriber_index, subscriber):
                self.status.setText(
                    "已{}接收群组：{}".format(
                        "编辑" if editing else "添加", subscriber["name"]
                    )
                )
                if not resuming:
                    self.dashboard.close_popup_page()
                return True

        self.dashboard.show_top_level_popup(
            "编辑接收群组" if editing else "添加接收群组",
            description="自定义机器人 Webhook 和加签密钥会加密保存在凭据库中",
            entries=_load_dashboard_entries("popup/push/dingtalk_subscriber.json", {
                "name": name,
                "webhook": webhook,
                "secret": secret,
                "close_popup_page": self.dashboard.close_popup_page,
                "commit": commit,
                "accent": ACCENT,
            }),
        )

    def _show_send_dingtalk_confirm(self):
        if self._push_in_progress:
            return
        self.dashboard.show_confirmation_menu(
            self.send_dingtalk_button,
            "\u00a0\u00a0确定发送钉钉",
            lambda: self._send_push_now("dingtalk", "dingtalk_subscribers"),
            icon="\uE73E",
        )

    def _open_dingtalk_message_popup(self):
        if self._push_in_progress:
            return
        subscriber = self.dingtalk_list.selected_data()
        if subscriber is None:
            self.dashboard.show_message_popup(
                "尚未选择接收群组", "请先选择一个接收群组"
            )
            return
        message = self._configure_component(LongTextEdit(), track=False)

        def commit():
            text = message.toPlainText().strip()
            if not text:
                self.dashboard.show_message_popup(
                    "消息为空", "请输入要发送的消息内容"
                )
                return
            self.dashboard.close_popup_page()
            self._start_push_worker(
                "dingtalk", [dict(subscriber)], manual=True, text=text
            )

        self.dashboard.show_top_level_popup(
            "发送钉钉消息",
            description="消息将以 Markdown 格式发送至所选的接收群组",
            entries=_load_dashboard_entries("popup/push/dingtalk_message.json", {
                "message": message,
                "close_popup_page": self.dashboard.close_popup_page,
                "commit": commit,
                "accent": ACCENT,
            }),
        )

    def _bindings_qq_bot(self):
        return {
            **self._subscriber_bindings("qq_bot_subscribers", None, self._open_qq_bot_editor, "确定移除接收目标"),
        }

    def _ready_qq_bot(self, page, entries):
        self.qq_bot_list = self._category_components[page]["subscribers"]
        self._update_send_push_button()

    def _open_qq_bot_editor(self, subscriber_index=None, *, authorized=False):
        if not authorized:
            snapshot = self.push_settings.snapshot

            def open_verified():
                self.reload_credentials()
                if subscriber_index is not None and snapshot != self.push_settings.snapshot:
                    self.status.setText("推送配置已变化，请重新选择要编辑的接收目标")
                    return
                self._open_qq_bot_editor(subscriber_index, authorized=True)

            show_vault(self.dashboard, action="credential", after_verify=open_verified)
            return
        if self.push_settings.locked:
            show_vault(self.dashboard)
            return
        editing = subscriber_index is not None
        original = dict(self.push_settings["qq_bot_subscribers"][subscriber_index]) if editing else {}
        name = self._configure_component(SettingsLineEdit(str(original.get("name", ""))), track=False)
        from dashboard.qq_binding import QQBinding
        from subscriptionService import validate_qq_bot

        app_id = self._configure_component(SettingsLineEdit(str(original.get("app_id", ""))), track=False)
        secret = self._configure_component(SensitiveLineEdit(original.get("app_secret", "")), track=False)
        status = MarkdownLabel("已绑定" if original.get("group_openid") else "尚未绑定")
        snapshot = self.push_settings.snapshot

        def cancel():
            for binding in status.findChildren(QQBinding):
                binding.stop()

        for control in (name, app_id, secret):
            control.textChanged.connect(cancel)

        def commit():
            cancel()
            subscriber = {
                **original,
                "name": name.text().strip(),
                "app_id": app_id.text().strip(),
                "app_secret": secret.text().strip(),
                "enabled": original.get("enabled", True),
            }
            if not subscriber["name"]:
                status.setText("请填写接收目标名称")
                return
            try:
                validate_qq_bot(subscriber)
            except ValueError as error:
                status.setText(str(error))
                return

            def complete(group):
                if snapshot != self.push_settings.snapshot:
                    status.setText("推送配置已变化，请重新打开")
                    return
                for index, existing in enumerate(self.push_settings["qq_bot_subscribers"]):
                    if (index != subscriber_index and existing.get("app_id") == subscriber["app_id"]
                            and existing.get("group_openid") == group):
                        status.setText("该机器人已绑定此群")
                        return
                subscriber["group_openid"] = group
                if self._save_subscriber("qq_bot_subscribers", subscriber_index, subscriber):
                    self.status.setText("已绑定 QQ 群：{}".format(subscriber["name"]))
                    self.dashboard.close_popup_page()
                else:
                    status.setText(self.status.text())

            QQBinding(status, complete).start(subscriber)

        def close():
            cancel()
            self.dashboard.close_popup_page()

        self.dashboard.show_top_level_popup(
            "编辑接收目标" if editing else "添加接收目标",
            description="请先将机器人加入目标群，点击绑定后按提示发送验证码，验证成功后自动保存",
            entries=_load_dashboard_entries("popup/push/qq_bot_subscriber.json", {
                "name": name, "app_id": app_id, "app_secret": secret, "status": status,
                "close_popup_page": close, "commit": commit, "accent": ACCENT,
            }),
        )

    def _show_send_qq_bot_confirm(self):
        if not self._push_in_progress:
            self.dashboard.show_confirmation_menu(
                self.send_qq_bot_button, "\u00a0\u00a0确定发送 QQ Bot 作业",
                lambda: self._send_push_now("qq_bot", "qq_bot_subscribers"), icon="\uE73E",
            )

    def _open_qq_bot_message_popup(self):
        if self._push_in_progress:
            return
        subscriber = self.qq_bot_list.selected_data()
        if subscriber is None:
            self.dashboard.show_message_popup("尚未选择接收目标", "请先选择一个接收目标")
            return
        if subscriber.get("enabled") is False:
            self.dashboard.show_message_popup("接收目标已禁用", "请先启用所选的接收目标")
            return
        message = self._configure_component(LongTextEdit(), track=False)

        def commit():
            text = message.toPlainText().strip()
            if not text or len(text) > 1800:
                self.dashboard.show_message_popup("消息内容无效", "请输入 1 至 1800 个字符")
                return
            self.dashboard.close_popup_page()
            self._start_push_worker("qq_bot", [dict(subscriber)], manual=True, text=text)

        self.dashboard.show_top_level_popup(
            "发送 QQ Bot 消息",
            description="以纯文本发送给“{}”，最多 1800 个字符".format(subscriber.get("name", "所选目标")),
            entries=_load_dashboard_entries("popup/push/dingtalk_message.json", {
                "message": message, "close_popup_page": self.dashboard.close_popup_page,
                "commit": commit, "accent": ACCENT,
            }),
        )

    def _bindings_schedule(self):
        schedule_channels = self.push_settings.get("schedule_channels", ["email"])
        return {
            "schedule_enabled": self.push_settings.get("schedule_enabled", False),
            "schedule_email_enabled": "email" in schedule_channels,
            "schedule_dingtalk_enabled": "dingtalk" in schedule_channels,
            "schedule_qq_bot_enabled": "qq_bot" in schedule_channels,
            "schedule_notification": self.push_settings.get("schedule_notification_enabled", True),
            "schedule_time": self.push_settings.get("schedule_time", "18:00:00"),
            "select_schedule_weekdays": self._open_schedule_weekdays,
        }

    def _ready_schedule(self, page, entries):
        controls = self._category_components[page]
        self.schedule_enabled = self._configure_component(controls["schedule_enabled"])
        self.schedule_email_enabled = self._configure_component(controls["schedule_email_enabled"])
        self.schedule_dingtalk_enabled = self._configure_component(controls["schedule_dingtalk_enabled"])
        self.schedule_qq_bot_enabled = self._configure_component(controls["schedule_qq_bot_enabled"])
        self.schedule_notification = self._configure_component(controls["schedule_notification"])
        self.schedule_time = self._configure_component(controls["schedule_time"])
        self.schedule_weekdays_link = controls["schedule_weekdays_link"]
        self.schedule_enabled.toggled.connect(self._clear_disabled_channels)
        self._clear_disabled_channels()

    def _clear_disabled_channels(self, _enabled=None):
        if not self.schedule_enabled.isChecked():
            for channel in (
                self.schedule_email_enabled,
                self.schedule_dingtalk_enabled,
                self.schedule_qq_bot_enabled,
            ):
                channel.setChecked(False)

    def _open_schedule_weekdays(self):
        choices = {}
        entries = []
        for label, day in WEEKDAYS:
            control = SettingsSwitch(label, show_state_text=False)
            control.setChecked(day in self.schedule_weekdays)
            choices[day] = control
            entries.extend(_load_dashboard_entries("popup/push/weekday.json", {
                "label": label, "control": control,
            }))

        def confirm():
            selected = [day for day, control in choices.items() if control.isChecked()]
            if not selected:
                self.dashboard.show_message_popup("无法保存", "请至少选择一日")
                return
            self.schedule_weekdays = selected
            self.dashboard.close_popup_page()

        entries.extend(_load_dashboard_entries("popup/push/schedule_weekdays.json", {
            "close": self.dashboard.close_popup_page, "confirm": confirm, "accent": ACCENT,
        }))
        self.dashboard.show_top_level_popup("选择在每周的哪几日推送", entries=entries)

    def _save_schedule(self):
        from subscriptionService import normalize_schedule_time, normalize_schedule_weekdays
        try:
            weekdays = normalize_schedule_weekdays(self.schedule_weekdays)
            value = self.schedule_time.text().strip()
            normalized = normalize_schedule_time(value)
            if value != normalized:
                raise ValueError("请使用 HH:MM:SS 格式（例如 18:30:00）")
            enabled = self.schedule_enabled.isChecked()
            channels = []
            if self.schedule_email_enabled.isChecked():
                channels.append("email")
            if self.schedule_dingtalk_enabled.isChecked():
                channels.append("dingtalk")
            if self.schedule_qq_bot_enabled.isChecked():
                channels.append("qq_bot")
            if enabled and not channels:
                raise ValueError("启用定时推送时至少选择一个推送渠道")
            if enabled and (
                not self.push_settings.get("schedule_enabled")
                or self.push_settings.get("schedule_time") != value
                or self.push_settings.get("schedule_channels", ["email"]) != channels
                or self.push_settings.get("schedule_weekdays", list(range(7))) != weekdays
            ):
                self.dashboard.show_confirmation_menu(
                    self.save_schedule_button,
                    "\u00a0\u00a0确定启用或更新定时推送",
                    lambda: self._commit_schedule(enabled, normalized, channels, weekdays),
                    icon="\uE73E",
                )
                return
            self._commit_schedule(enabled, normalized, channels, weekdays)
        except (OSError, ValueError, TypeError) as error:
            self.dashboard.show_message_popup("保存失败", str(error))

    def _commit_schedule(self, enabled, normalized, channels, weekdays):
        old = {
            key: self.push_settings.get(key)
            for key in (
                "schedule_enabled", "schedule_time",
                "schedule_channels", "schedule_notification_enabled",
                "schedule_weekdays",
            )
        }
        self.push_settings["schedule_enabled"] = enabled
        self.push_settings["schedule_time"] = normalized
        self.push_settings["schedule_channels"] = channels
        self.push_settings["schedule_weekdays"] = weekdays
        self.push_settings["schedule_notification_enabled"] = (
            self.schedule_notification.isChecked()
        )
        if not self._save_push_settings():
            self.push_settings.update(old)
            return
        request_main_action("schedule")
        show_windows_notification("已保存定时推送配置", "保存成功")

    def _open_smtp_popup(self, *, authorized=False):
        try:
            state = vault_state() if not authorized else None
        except (OSError, ValueError) as error:
            self.dashboard.show_message_popup("无法读取凭据库", str(error))
            return
        if state in ("empty", "legacy", "merge", "ready", "locked"):
            def open_verified():
                self.reload_credentials()
                self._open_smtp_popup(authorized=True)
            show_vault(self.dashboard, action="credential", after_verify=open_verified)
            return
        if self.push_settings.locked:
            show_vault(self.dashboard)
            return
        source = self.push_settings.get("source", {})
        self._source_vars = {}
        self._smtp_authorized = authorized
        for key in ("host", "port", "email", "username", "password"):
            field_type = SensitiveLineEdit if key == "password" else SettingsLineEdit
            field = self._configure_component(
                field_type(str(source.get(key, ""))), track=False
            )
            self._source_vars[key] = field
        self.security = self._configure_component(SettingsComboBox(), track=False)
        self.security.addItems(("SSL", "STARTTLS", "无加密"))
        self.security.setCurrentText(str(source.get("security", "SSL")))
        self.smtp_status_label = MarkdownLabel("尚未检测")
        self.smtp_status_label.setObjectName("settingsRowDescription")
        entries = _load_dashboard_entries("popup/push/smtp.json", {
            **self._source_vars,
            "security": self.security,
            "status": self.smtp_status_label,
            "check_smtp_connection": self._check_smtp_connection,
            "save_smtp": self._save_smtp,
            "accent": ACCENT,
        })
        popup = self.dashboard.show_top_level_popup(
            "邮件发件服务",
            entries=entries,
        )
        popup.closed.connect(self._reset_smtp_popup)
        self._check_smtp_connection()

    def _reset_smtp_popup(self):
        # 浮窗关闭后控件会被销毁，清空引用避免后台检测继续写已删除控件
        self._smtp_check_generation += 1
        self._source_vars = {}
        self.security = None
        self.smtp_status_label = None

    def _read_smtp_source(self):
        source = {
            key: field.text().strip()
            for key, field in self._source_vars.items()
        }
        source["port"] = int(source["port"] or 465)
        source["security"] = self.security.currentText()
        return source

    def _save_smtp(self, resuming=False):
        try:
            source = self._read_smtp_source()
            previous = self.push_settings.get("source", {})
            if not resuming and not self._smtp_authorized and source["password"] != previous.get("password", ""):
                state = vault_state()
                if state in ("empty", "ready"):
                    show_vault(self.dashboard, resume=lambda: self._save_smtp(True),
                               action="credential" if state == "ready" else None)
                    return
            self.push_settings["source"] = {**previous, **source}
            if not self._save_push_settings():
                self.push_settings["source"] = previous
                return
            self._check_smtp_connection()
            return True
        except (ValueError, TypeError, OSError) as error:
            self.dashboard.show_message_popup("SMTP 配置无效", str(error))

    def _check_smtp_connection(self):
        from subscriptionService import check_smtp_connection
        if not self._source_vars or self.smtp_status_label is None:
            return
        self._smtp_check_generation += 1
        generation = self._smtp_check_generation
        try:
            source = self._read_smtp_source()
        except (ValueError, TypeError):
            source = {
                key: field.text().strip()
                for key, field in self._source_vars.items()
            }
            source["port"] = ""
            source["security"] = self.security.currentText()
        self.smtp_status_label.setText("正在检测 SMTP 连接…")
        self.smtp_status_label.setStyleSheet("color: {}".format(theme_color("#77747b")))

        def worker():
            started = time.monotonic()
            result = check_smtp_connection(source)
            elapsed = time.monotonic() - started
            self._emit_worker_signal(
                "smtp_checked", (generation, result, elapsed)
            )

        threading.Thread(target=worker, daemon=True).start()

    def _emit_worker_signal(self, signal_name, result):
        try:
            getattr(self._push_signals, signal_name).emit(result)
        except RuntimeError:
            # The dashboard can be closed while a network operation is running.
            return

    def _show_smtp_result(self, result):
        generation, state, elapsed = result
        if generation != self._smtp_check_generation:
            return
        suffix = "（{:.1f} 秒）".format(elapsed)
        labels = {
            "connected": ("已连接到 SMTP 服务器", "#187A3D"),
            "timeout": ("连接超时", "#B3261E"),
            "offline": ("无网络连接", "#B3261E"),
            "invalid": ("请填写完整 SMTP 配置", "#B3261E"),
        }
        text, color = labels.get(state, ("无法连接到 SMTP 服务器", "#B3261E"))
        label = self.smtp_status_label
        if label is None:
            return
        try:
            label.setText(text + " " + suffix)
            label.setStyleSheet("color: {}".format(color))
        except RuntimeError:
            # 浮窗已关闭，控件已被销毁
            return

    def _bindings_format(self):
        from subscriptionService import DEFAULTS
        return {
            "title_template": self.push_settings.get("title_template", DEFAULTS["title_template"]),
            "body_template": self.push_settings.get("body_template", DEFAULTS["body_template"]),
            "open_push_preview": self._open_push_preview,
            "dingtalk_template": self.push_settings.get("dingtalk_template", DEFAULTS["dingtalk_template"]),
            "open_dingtalk_preview": self._open_dingtalk_preview,
            "qq_bot_template": self.push_settings.get("qq_bot_template", DEFAULTS["qq_bot_template"]),
            "open_qq_bot_preview": self._open_qq_bot_preview,
            "open_custom_info_settings": self._open_custom_info_settings,
        }

    def _ready_format(self, page, entries):
        controls = self._category_components[page]
        self.title_template = self._configure_component(controls["title_template"])
        self.body_template = self._configure_component(controls["body_template"])
        self.dingtalk_template = self._configure_component(controls["dingtalk_template"])
        self.qq_bot_template = self._configure_component(controls["qq_bot_template"])
        common_tokens = ("%date%", "%time%", "%s%", "%c%", "%asg%")
        self.dingtalk_template.set_template_tokens(*common_tokens)
        self.qq_bot_template.set_template_tokens(*common_tokens)
        for editor in (self.title_template, self.body_template):
            editor.set_template_tokens(*common_tokens, "%n%", "%t%")
        for key in ("title_template", "body_template", "dingtalk_template", "qq_bot_template"):
            getattr(self, key).textChanged.connect(self._update_save_format_button)
        self._update_save_format_button()

    def _update_save_format_button(self, *_args):
        if not hasattr(self, "save_format_button") or not hasattr(self, "qq_bot_template"):
            return
        from subscriptionService import DEFAULTS
        self.save_format_button.setEnabled(any(
            self._control_value(getattr(self, key)) != self.push_settings.get(key, DEFAULTS[key])
            for key in ("title_template", "body_template", "dingtalk_template", "qq_bot_template")
        ))

    def _open_custom_info_settings(self):
        self.dashboard.open_page("settings", "custom_info")

    def _save_format(self):
        from subscriptionService import DEFAULTS
        previous = {
            key: self.push_settings.get(key, DEFAULTS[key])
            for key in (
                "title_template", "body_template", "dingtalk_template", "qq_bot_template",
            )
        }
        self.push_settings.update({
            key: self._control_value(getattr(self, key)) for key in previous
        })
        if not self._save_push_settings():
            self.push_settings.update(previous)
        self._update_save_format_button()

    def _open_settings_file(self):
        from subscriptionService import load_settings, save_settings
        path = data_directory(APPLICATION_DIR) / "subscriptions.json"
        try:
            persisted_settings = load_settings()
            if not path.is_file():
                save_settings(persisted_settings)
            original_data = persisted_settings.snapshot
            original_text = json.dumps(original_data, ensure_ascii=False, indent=2)
            if not isinstance(original_data, dict):
                raise ValueError("配置文件顶层必须是 JSON 对象")
            editor = self._configure_component(
                LongTextEdit(), track=False
            )
            editor.setPlainText(original_text)

            def commit():
                try:
                    document = json.loads(editor.toPlainText())
                    if not isinstance(document, dict):
                        raise ValueError("配置文件顶层必须是 JSON 对象")
                    source = document.get("source")
                    if not isinstance(source, dict):
                        raise ValueError("source 必须是 JSON 对象")
                    if not isinstance(source.get("password", ""), str):
                        raise ValueError("SMTP 密码必须是字符串")
                    if not isinstance(document.get("subscribers", []), list):
                        raise ValueError("subscribers 必须是 JSON 数组")
                    subscribers = document.get("subscribers", [])
                    if any(not isinstance(person, dict) for person in subscribers):
                        raise ValueError("每个订阅账户必须是 JSON 对象")
                    if not isinstance(document.get("dingtalk_subscribers", []), list):
                        raise ValueError("dingtalk_subscribers 必须是 JSON 数组")
                    dingtalk_subscribers = document.get(
                        "dingtalk_subscribers", []
                    )
                    if any(
                        not isinstance(subscriber, dict)
                        for subscriber in dingtalk_subscribers
                    ):
                        raise ValueError("每个接收群组必须是 JSON 对象")
                    if not isinstance(document.get("qq_bot_subscribers", []), list):
                        raise ValueError("qq_bot_subscribers 必须是 JSON 数组")
                    if any(not isinstance(item, dict) for item in document.get("qq_bot_subscribers", [])):
                        raise ValueError("每个 QQ Bot 接收目标必须是 JSON 对象")
                    # The editor handles references only, never resolved credentials.
                    if "schedule_channels" in document and not isinstance(
                        document["schedule_channels"], list
                    ):
                        raise ValueError("schedule_channels 必须是 JSON 数组")
                    save_settings(document, edited_snapshot=original_data)
                    self.push_settings = load_settings()
                except (OSError, TypeError, ValueError, KeyError) as error:
                    self.dashboard.show_message_popup(
                        "保存配置失败", str(error)
                    )
                    return

                if hasattr(self, "subscriber_list"):
                    self.subscriber_list.set_data(
                        self.push_settings.get("subscribers", [])
                    )
                if hasattr(self, "dingtalk_list"):
                    self.dingtalk_list.set_data(
                        self.push_settings.get("dingtalk_subscribers", [])
                    )
                if hasattr(self, "qq_bot_list"):
                    self.qq_bot_list.set_data(self.push_settings.get("qq_bot_subscribers", []))
                    self.qq_bot_list.clear_selection()
                self._update_send_push_button()
                if hasattr(self, "schedule_enabled"):
                    self.schedule_weekdays = list(self.push_settings.get("schedule_weekdays", range(7)))
                    self.schedule_enabled.setChecked(
                        bool(self.push_settings.get("schedule_enabled"))
                    )
                    self.schedule_notification.setChecked(
                        bool(self.push_settings.get("schedule_notification_enabled", True))
                    )
                    self.schedule_time.setText(
                        str(self.push_settings.get("schedule_time", "18:00:00"))
                    )
                    schedule_channels = self.push_settings.get(
                        "schedule_channels", ["email"]
                    )
                    self.schedule_email_enabled.setChecked(
                        "email" in schedule_channels
                    )
                    self.schedule_dingtalk_enabled.setChecked(
                        "dingtalk" in schedule_channels
                    )
                    self.schedule_qq_bot_enabled.setChecked("qq_bot" in schedule_channels)
                    self._clear_disabled_channels()
                if self._source_vars and self.security is not None:
                    for key, field in self._source_vars.items():
                        field.setText(
                            str(
                                self.push_settings.get("source", {}).get(key, "")
                            )
                        )
                    self.security.setCurrentText(
                        str(
                            self.push_settings.get("source", {}).get(
                                "security", "SSL"
                            )
                        )
                    )
                if hasattr(self, "title_template"):
                    self.title_template.setText(
                        self.push_settings.get("title_template", "")
                    )
                    self.body_template.setPlainText(
                        self.push_settings.get("body_template", "")
                    )
                    self.dingtalk_template.setPlainText(
                        self.push_settings.get("dingtalk_template", "")
                    )
                    self.qq_bot_template.setPlainText(self.push_settings.get("qq_bot_template", ""))
                self.status.setText("推送配置文件已保存")
                self.dashboard.close_popup_page()

            entries = _load_dashboard_entries("popup/push/settings_file.json", {
                "editor": editor,
                "close_popup_page": self.dashboard.close_popup_page,
                "commit": commit,
                "accent": ACCENT,
            })
            self.dashboard.show_top_level_popup(
                "编辑订阅配置",
                description=(
                    "保留原凭据 ID，请在邮件、钉钉或 QQ Bot 页面修改私密信息"
                ),
                entries=entries,
            )
        except (OSError, TypeError, ValueError) as error:
            self.dashboard.show_message_popup("无法查看配置文件", str(error))

    def _open_push_preview(self):
        from subscriptionService import render_push_content
        person = self.subscriber_list.selected_data() if hasattr(self, "subscriber_list") else None
        if person is None:
            person = next(
                iter(enabled_subscribers(self.push_settings.get("subscribers", []))),
                {"nickname": "预览", "salutation": "你好", "email": ""},
            )
        preview_person = dict(person)
        preview_person["nickname"] = "（昵称）"
        preview_person["salutation"] = "（称呼）"
        preview_settings = dict(self.push_settings)
        preview_settings["title_template"] = self.title_template.text()
        preview_settings["body_template"] = self.body_template.toPlainText()
        try:
            title, _body, html_body = render_push_content(
                preview_settings, preview_person
            )
            safe_title = html.escape(title.replace("\r", " ").replace("\n", " "))
            document = (
                "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
                "<title>{0}</title></head><body>"
                "<div style=\"font-family:Arial,'Microsoft YaHei',sans-serif;"
                "margin:0 0 1em;padding-bottom:.75em;border-bottom:1px solid #ccc\">"
                "<strong>主题：</strong>{0}</div>{1}</body></html>"
            ).format(safe_title, html_body)
            preview_file = (
                Path(tempfile.gettempdir()) / "homework-manager-push-preview.html"
            )
            preview_file.write_text(document, encoding="utf-8")
            if not webbrowser.open(preview_file.as_uri()):
                raise OSError("未能调起默认浏览器")
            self.status.setText("已在默认浏览器中打开推送预览")
        except (OSError, ValueError, TypeError, KeyError) as error:
            self.dashboard.show_message_popup("无法打开推送预览", str(error))

    def _open_dingtalk_preview(self):
        from subscriptionService import render_dingtalk_content
        preview_settings = dict(self.push_settings)
        preview_settings["dingtalk_template"] = (
            self.dingtalk_template.toPlainText()
        )
        try:
            text = render_dingtalk_content(preview_settings)
        except (OSError, ValueError, TypeError, KeyError) as error:
            self.dashboard.show_message_popup("无法生成钉钉预览", str(error))
            return
        self.dashboard.show_top_level_popup(
            "钉钉消息预览",
            entries=_load_dashboard_entries("popup/push/dingtalk_preview.json", {
                "text": text or '（消息为空）',
                "close_popup_page": self.dashboard.close_popup_page,
                "accent": ACCENT,
            }),
        )

    def _open_qq_bot_preview(self):
        from subscriptionService import render_qq_bot_content
        preview_settings = dict(self.push_settings)
        preview_settings["qq_bot_template"] = self.qq_bot_template.toPlainText()
        try:
            text = render_qq_bot_content(preview_settings)
        except (OSError, ValueError, TypeError, KeyError) as error:
            self.dashboard.show_message_popup("无法生成 QQ Bot 预览", str(error))
            return
        preview = self._configure_component(LongTextEdit(disable_rich_text=True), track=False)
        preview.setReadOnly(True)
        preview.setPlainText(text or "（消息为空）")
        self.dashboard.show_top_level_popup(
            "QQ Bot 消息预览",
            description="共 {} 个字符，最多 1800 个字符".format(len(text)),
            entries=_load_dashboard_entries("popup/push/qq_bot_preview.json", {
                "preview": preview,
                "close_popup_page": self.dashboard.close_popup_page,
                "accent": ACCENT,
            }),
        )

    def apply_scale(self, scale):
        changed = self._scale != scale
        super().apply_scale(scale)
        for control in self._component_controls:
            self._configure_component(control, track=False)
        if self._push_footer_components is not None:
            for button in self._push_footer_components.buttons:
                button.apply_scale(scale)
                button.setFixedHeight(round(36 * scale))
        settings_page = self.dashboard._page_instances.get("settings")
        if settings_page is not None:
            margins = settings_page.search_container.layout().contentsMargins()
            self.search_container.layout().setContentsMargins(
                margins.left(), margins.top(), margins.right(), margins.bottom()
            )
            self.apply_sidebar_width(self.dashboard._stack.width())
        if changed and hasattr(self, "subscriber_list"):
            self.subscriber_list.refresh()
