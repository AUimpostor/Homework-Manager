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

"""Email, DingTalk and QQ Bot delivery, subscription persistence and scheduling."""

import base64
import copy
import errno
import hashlib
import hmac
import html
from inline_markdown import inline_html, inline_parts
import json
import re
from credentials import Vault, VaultError, legacy_secret, transaction
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from assignment_schedule import visible_assignment_sections
from config import (
    ASSIGNMENT_SUBJECT_NAMES, assignment_marker, numbered_assignments, data_directory,
    load_config, load_assignment_data, subject_names, read_json_file, _save_json,
)
from appInfo import APP_ID, application_dir


APP_DIR = application_dir()

SETTINGS_NAME = "subscriptions.json"

DEFAULTS = {
    "source": {"host": "", "port": 465, "security": "SSL", "email": "", "username": "", "password": ""},
    "subscribers": [], "dingtalk_subscribers": [], "qq_bot_subscribers": [],
    "schedule_enabled": False, "schedule_time": "18:00:00",
    "schedule_channels": ["email"],
    "schedule_weekdays": list(range(7)),
    "schedule_notification_enabled": True,
    "title_template": "%date% Homework",
    "body_template": "<b>%n% %t%，你好。这是今天的作业：</b>\n<hr style='height:1px;border-width:0;color:gray;background-color:gray'><blockquote style='border-left: 3px solid #318CE7; padding-left: 12px; margin-left: 0;'>%asg%</blockquote>\n<div style='text-align: right;'><b>%s% %c%</b></div><hr style='height:2px;border-width:0;color:gray;background-color:gray'><div style='text-align: center;'><small>此邮件由 <a href='https://github.com/AUimpostor/Homework-Manager'>Homework Manager</a> 自动发送，请不要回复。\n%date% %time%</small></div>",
    "dingtalk_template": "**%date% Homework**\n\n%s% %c%\n\n%asg%",
    "qq_bot_template": "%date% 作业\n%asg%\n%s% %c%",
}

_schedule_lock = threading.Lock()
QQ_API = "https://api.sgroup.qq.com"


def normalize_schedule_weekdays(value):
    if (not isinstance(value, list) or not value
            or any(type(day) is not int or day not in range(7) for day in value)
            or len(set(value)) != len(value)):
        raise ValueError("请选择至少一个有效的推送日期")
    return sorted(value)


def normalize_schedule_time(value):
    """Return strict 24-hour HH:MM:SS."""
    text = str(value).strip()
    if not re.fullmatch(r"\d{2}:\d{2}:\d{2}", text):
        raise ValueError("定时推送时间请使用 HH:MM:SS 格式（例如 18:30:00）。")
    try:
        return datetime.strptime(text, "%H:%M:%S").strftime("%H:%M:%S")
    except ValueError as error:
        raise ValueError("定时推送时间无效，请输入有效的 24 小时时间。") from error

class PushSettings(dict):
    """Keep the disk snapshot out of JSON and reject stale dashboard writes."""
    locked = False
    snapshot = None


def _read(directory):
    try:
        return read_json_file(data_directory(directory) / SETTINGS_NAME)
    except FileNotFoundError:
        return {}


def _fields(settings):
    if not isinstance(settings, dict):
        raise VaultError("推送配置格式错误")
    source = settings.get("source", {})
    groups = settings.get("dingtalk_subscribers", [])
    qq_bot_subscribers = settings.get("qq_bot_subscribers", [])
    if not isinstance(source, dict) or not isinstance(groups, list) or not isinstance(qq_bot_subscribers, list):
        raise VaultError("推送配置格式错误")
    yield source, "password"
    for group in groups:
        if not isinstance(group, dict):
            raise VaultError("接收群组格式错误")
        yield group, "webhook"
        yield group, "secret"
    for subscriber in qq_bot_subscribers:
        if not isinstance(subscriber, dict):
            raise VaultError("QQ Bot 接收账户格式错误")
        yield subscriber, "app_secret"


def _values(settings):
    result = []
    for item, field in _fields(settings):
        value = item.get(field, "")
        if not isinstance(value, str):
            raise VaultError("凭据引用格式错误")
        result.append(value)
    return result


def _legacy(settings):
    return any(v and not v.startswith("vault:") for v in _values(settings))


def _resolve(document, vault, *, migrate=False):
    for item, field in _fields(document):
        value = item.get(field, "")
        if not value:
            continue
        if value.startswith("vault:"):
            if vault.key is None:
                vault.unlock()
            item[field] = vault.get("hwm_push", field, value[6:])
        elif migrate:
            item[field] = legacy_secret(value)
        else:
            raise VaultError("旧推送配置或备份中的凭据需要在原电脑使用原 Windows 用户迁移")


def vault_state(directory=APP_DIR):
    with transaction(directory):
        raw = _read(directory)
        vault = Vault(directory)
        if vault.document is not None:
            try:
                vault.unlock()
            except VaultError:
                return "locked"
        if _legacy(raw):
            return "merge" if vault.document else "legacy"
        _resolve(raw, vault)
        return "ready" if vault.document else "empty"


def manage_vault(directory=APP_DIR, *, password=None, new=None, delete=False,
                 expected_id=None):
    with transaction(directory):
        vault = Vault(directory)
        raw = _read(directory)
        if expected_id is not None and (not vault.document or vault.document["id"] != expected_id):
            raise VaultError("凭据库已变化，请重新打开")
        if delete:
            if not vault.document or _legacy(raw) or vault.document["id"] != expected_id:
                raise VaultError("请先在原电脑使用原 Windows 用户迁移旧推送凭据")
            original = copy.deepcopy(raw)
            for item, field in _fields(raw):
                item[field] = ""
            _save_json(data_directory(directory) / SETTINGS_NAME, raw)
            try:
                vault.path.unlink()
            except OSError:
                _save_json(data_directory(directory) / SETTINGS_NAME, original)
                raise
            try:
                vault.local.unlink(missing_ok=True)
            except (OSError, VaultError):
                pass
            return
        if vault.document:
            if new is not None:
                if password is None:
                    raise VaultError("凭据库已存在，请重新打开")
                vault.change_password(password, new)
                return
            vault.unlock(password)
        plain = copy.deepcopy(raw)
        _resolve(plain, vault, migrate=True)
        if not vault.document:
            vault.create(new)
        if _legacy(raw):
            _persist(directory, plain, vault, raw)
        elif not vault.path.exists():
            vault.save()
        if password is not None:
            # Only non-secret metadata crosses the management UI boundary.
            counts = {"password": 0, "webhook": 0, "secret": 0, "app_secret": 0}
            for component, purpose, _ in vault.records.values():
                if component == "hwm_push" and purpose in counts:
                    counts[purpose] += 1
            return vault.document["id"], len(vault.records), counts


def _persist(directory, document, vault, original):
    # Copy on write. Until config replacement both generations remain readable.
    old = copy.deepcopy(original)
    _resolve(old, vault, migrate=True)
    known = {(field, value): ref for (_, field), value, ref in
             zip(_fields(old), _values(old), _values(original)) if ref.startswith("vault:")}
    pending = copy.deepcopy(document)
    changed = False
    for item, field in _fields(pending):
        value = item.get(field, "")
        if not value:
            continue
        ref = known.get((field, value))
        if not ref:
            if vault.key is None:
                vault.unlock()
            ref = "vault:" + vault.put("hwm_push", field, value)
            known[field, value] = ref
            changed = True
        item[field] = ref
    if changed or (vault.key and not vault.path.exists()):
        vault.save()
        check = copy.deepcopy(pending)
        _resolve(check, Vault(directory).unlock())
        if check != document:
            raise VaultError("新凭据验证失败，保留原推送配置")
    _save_json(data_directory(directory) / SETTINGS_NAME, pending, indent=2)
    if vault.key:
        try:
            vault.retain("hwm_push", {v[6:] for v in _values(pending) if v})
        except OSError:
            # A failed cleanup leaves only encrypted orphans. Retry on next save.
            pass
    return pending


def load_push_schedule(directory=APP_DIR):
    """Read only scheduling fields without decrypting delivery credentials."""
    path = data_directory(directory) / SETTINGS_NAME
    try:
        settings = read_json_file(path)
    except FileNotFoundError:
        return None
    if not isinstance(settings, dict) or not settings.get("schedule_enabled"):
        return None
    days = normalize_schedule_weekdays(settings.get("schedule_weekdays", DEFAULTS["schedule_weekdays"]))
    scheduled = normalize_schedule_time(settings.get("schedule_time", DEFAULTS["schedule_time"]))
    return days, tuple(map(int, scheduled.split(":")))


def load_settings(directory=APP_DIR, *, allow_locked=False):
    with transaction(directory):
        raw = _read(directory)
        loaded = copy.deepcopy(raw)
        result = PushSettings(DEFAULTS)
        result.snapshot = raw
        try:
            _values(raw)
            _resolve(loaded, Vault(directory))
        except (VaultError, OSError):
            if not allow_locked:
                raise
            result.locked = True
            for item, field in _fields(loaded):
                item[field] = ""
        result.update(loaded)
        result["source"] = dict(DEFAULTS["source"], **loaded.get("source", {}))
        result["subscribers"] = loaded.get("subscribers", [])
        result["dingtalk_subscribers"] = loaded.get("dingtalk_subscribers", [])
        result["qq_bot_subscribers"] = loaded.get("qq_bot_subscribers", [])
        channels = result.get("schedule_channels", ["email"])
        if not isinstance(channels, list):
            channels = ["email"]
        result["schedule_channels"] = [
            channel for channel in channels
            if channel in ("email", "dingtalk", "qq_bot")
        ]
        result["schedule_weekdays"] = normalize_schedule_weekdays(
            result.get("schedule_weekdays", list(range(7)))
        )
        result.pop("last_sent_date", None)
        try:
            result["schedule_time"] = normalize_schedule_time(result.get("schedule_time", DEFAULTS["schedule_time"]))
        except ValueError:
            pass
        return result


def save_settings(settings, directory=APP_DIR, *, edited_snapshot=None):
    value = dict(settings)
    value["schedule_weekdays"] = normalize_schedule_weekdays(
        value.get("schedule_weekdays", list(range(7)))
    )
    value.pop("last_sent_date", None)
    with transaction(directory):
        raw = _read(directory)
        expected = getattr(settings, "snapshot", edited_snapshot)
        if expected is not None and expected != raw:
            raise VaultError("推送配置已经变化，请重新打开仪表盘")
        if _legacy(raw):
            raise VaultError("请先在原电脑迁移旧凭据")
        vault = Vault(directory)
        if edited_snapshot is not None:
            if _values(value) != _values(raw):
                raise VaultError("请在邮件、钉钉或 QQ Bot 页面修改凭据，配置编辑器只保留原 ID")
            _resolve(value, vault)
        if getattr(settings, "locked", False):
            # Allow schedule, templates and email recipients to change while locked.
            if any(_values(value)) or value["dingtalk_subscribers"] != [
                dict(group, webhook="", secret="") for group in raw.get("dingtalk_subscribers", [])
            ] or value.get("qq_bot_subscribers", []) != [
                dict(subscriber, app_secret="") for subscriber in raw.get("qq_bot_subscribers", [])
            ]:
                raise VaultError("请先在仪表盘的 数据 - 安全 中解锁凭据库")
            value["source"] = dict(value["source"], password=raw.get("source", {}).get("password", ""))
            value["dingtalk_subscribers"] = raw.get("dingtalk_subscribers", [])
            value["qq_bot_subscribers"] = raw.get("qq_bot_subscribers", [])
            _save_json(data_directory(directory) / SETTINGS_NAME, value)
            settings.snapshot = copy.deepcopy(value)
            return
        _values(value)
        snapshot = _persist(directory, value, vault, raw)
        if isinstance(settings, PushSettings):
            settings.snapshot = snapshot


def assignment_text(directory=APP_DIR, *, now=None, config=None):
    data_dir = data_directory(directory)
    if config is None:
        config = load_config(data_dir / "config.json")
    data = load_assignment_data(data_dir / "assignment.json", config=config)
    names = subject_names(config, ASSIGNMENT_SUBJECT_NAMES)
    return visible_assignment_sections(data, names, now=now)


def _assignment_snapshot(directory, now=None):
    config = load_config(data_directory(directory) / "config.json")
    return assignment_text(directory, now=now, config=config), config


def render_push_content(settings, person, directory=APP_DIR):
    now = datetime.now()
    sections, app_config = _assignment_snapshot(directory, now)
    return _render_push_content(settings, person, sections, app_config, now)


def render_assignment_html(directory=APP_DIR):
    """Render the exact HTML fragment substituted for %asg% in push emails."""
    sections, app_config = _assignment_snapshot(directory)
    return _render_assignment_html(sections, app_config)


def _render_assignment_html(sections, app_config):
    html_sections = []
    alignment = "left" if app_config.get("assignment_alignment") == "靠左" else "right"
    for name, assignments in sections:
        html_assignments = []
        for number, assignment in numbered_assignments(assignments):
            marker = assignment_marker(assignment, app_config, number)
            marker_html = html.escape(marker)
            source = assignment["assignment"].replace("\r\n", "\n").replace("\r", "\n")
            body_html = inline_html(source)
            if body_html is None:
                body_html = html.escape(source).replace("\n", "<br>")
            html_text = marker_html + body_html if app_config.get("assignment_marker_side") == "left" else body_html + marker_html
            font_size = "xx-small" if assignment.get("secondary", False) else "medium"
            # Use table rows: mail clients reliably retain row spacing, while
            # adjacent inline divs and repeated <br> elements may be collapsed.
            row_spacing = "12px" if assignment.get("secondary", False) else "0"
            html_assignments.append(
                '<table role="presentation" align="{}" cellpadding="0" cellspacing="0" '
                'style="border-collapse:collapse;width:100%;text-align:{}"><tr>'
                '<td align="{}" style="font-size:{};text-align:{};padding:0 0 {} 0">{}</td>'
                '</tr></table>'.format(
                    alignment, alignment, alignment, font_size, alignment,
                    row_spacing, html_text,
                )
            )
        html_sections.append(
            '<strong style="font-size: large">{}</strong><br>{}<br>'.format(
                html.escape(name), "".join(html_assignments)
            )
        )

    content = "".join(html_sections) if html_sections else "（今天没有作业）"
    return '<div style="text-align: {}">{}</div>'.format(alignment, content)


def _plain_assignments(sections, app_config):
    lines = []
    for name, assignments in sections:
        lines.append(name + "：")
        for number, assignment in numbered_assignments(assignments):
            marker = assignment_marker(assignment, app_config, number)
            body_text = "".join(part for part, _ in inline_parts(assignment["assignment"]))
            text = marker + body_text if app_config.get("assignment_marker_side") == "left" else body_text + marker
            lines.append("  " + text)
        lines.append("")
    return "\n".join(lines) if lines else "（今天没有作业）"


def _render_push_content(settings, person, sections, app_config, now):
    replacements = {
        "%date%": now.strftime("%Y-%m-%d"),
        "%time%": now.strftime("%H:%M"),
        "%n%": str(person.get("nickname", "")),
        "%t%": str(person.get("salutation", "")),
        "%s%": str(app_config.get("school", "")),
        "%c%": str(app_config.get("class", "")),
        "%asg%": _plain_assignments(sections, app_config),
    }
    title = str(settings.get("title_template", DEFAULTS["title_template"]))
    body_template = str(settings.get("body_template", DEFAULTS["body_template"]))
    if not person.get("salutation"):
        body_template = body_template.replace("%n% %t%，你好", "%n%，你好")
    body = body_template
    safe_body = body_template
    for token, value in replacements.items():
        title = title.replace(token, value)
        body = body.replace(token, value)
        if token != "%asg%":
            safe_body = safe_body.replace(token, html.escape(str(value)))
    asg_html = _render_assignment_html(sections, app_config)
    safe_body = safe_body.replace("%asg%", asg_html)
    # 163's reading-pane iframe forces white-space: normal !important
    # Preserve template line breaks with markup instead of relying on CSS.
    safe_body = safe_body.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>")
    html_body = (
        "<div style=\"font-family:Arial,'Microsoft YaHei',sans-serif;"
        "line-height:1.65\">{}</div>".format(safe_body)
    )
    return title, body, html_body


def enabled_subscribers(subscribers):
    return [item for item in subscribers if item.get("enabled", True) is not False]


def send_push(settings, directory=APP_DIR, recipients=None, *, now=None):
    from email.message import EmailMessage

    source = settings["source"]
    required = ("host", "port", "email", "username", "password")
    if any(not str(source.get(key, "")).strip() for key in required):
        raise ValueError("请先完整填写推送源 SMTP 配置。")
    targets = recipients if recipients is not None else settings.get("subscribers", [])
    targets = enabled_subscribers(targets)
    if not targets:
        raise ValueError("没有可发送的订阅账户。")
    now = now or datetime.now()
    sections, app_config = _assignment_snapshot(directory, now)
    for person in targets:
        msg = EmailMessage()
        title, body, html_body = _render_push_content(settings, person, sections, app_config, now)
        msg["Subject"] = title.replace("\r", " ").replace("\n", " ")
        msg["From"] = source["email"]
        msg["To"] = person["email"]
        msg.set_content(body)
        msg.add_alternative(html_body, subtype="html")
        with _smtp_session(source, timeout=30) as server:
            server.send_message(msg)
    return len(targets)


def render_dingtalk_content(settings, directory=APP_DIR, now=None):
    now = now or datetime.now()
    sections, app_config = _assignment_snapshot(directory, now)
    # %asg% 使用 Markdown 结构：科目加粗、作业以列表项呈现，
    # 各科目之间用水平分隔线隔开
    blocks = []
    for name, assignments in sections:
        items = "\n\n".join(
            "- {}".format(assignment["assignment"])
            for assignment in assignments
        )
        blocks.append("---\n\n**{}**：\n\n{}".format(name, items))
    if blocks:
        assignment_body = "\n\n".join(blocks) + "\n\n---"
    else:
        assignment_body = "（今天没有作业）"
    school = str(app_config.get("school", "")).strip()
    class_name = str(app_config.get("class", "")).strip()
    replacements = {
        "%date%": now.strftime("%Y-%m-%d"),
        "%time%": now.strftime("%H:%M"),
        "%s%": school,
        "%c%": class_name,
        "%asg%": assignment_body,
    }
    text = str(settings.get(
        "dingtalk_template", DEFAULTS["dingtalk_template"]
    ))
    for token, value in replacements.items():
        text = text.replace(token, value)
    return text.strip()


def _dingtalk_message_title(text):
    """从整条消息中取首行作为钉钉会话列表标题"""
    for line in str(text).splitlines():
        candidate = re.sub(r"^[#>\-\s]+", "", line.strip())
        candidate = re.sub(r"[*`]", "", candidate).strip()
        if candidate:
            return candidate[:32]
    return "作业提醒"


def _signed_dingtalk_webhook(webhook, secret, timestamp=None):
    if not isinstance(secret, str):
        raise ValueError("钉钉加签密钥必须是字符串")
    parts = urlsplit(str(webhook).strip())
    if (
        parts.scheme != "https"
        or parts.hostname != "oapi.dingtalk.com"
        or parts.path.rstrip("/") != "/robot/send"
        or not any(key == "access_token" and value for key, value in parse_qsl(parts.query))
    ):
        raise ValueError("请填写有效的钉钉自定义机器人 Webhook")
    if not secret:
        return parts.geturl()
    timestamp = int(timestamp if timestamp is not None else time.time() * 1000)
    signature = "{}\n{}".format(timestamp, secret).encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), signature, hashlib.sha256).digest()
    query = [
        (key, value) for key, value in parse_qsl(
            parts.query, keep_blank_values=True
        )
        if key not in ("timestamp", "sign")
    ]
    query.extend((
        ("timestamp", str(timestamp)),
        ("sign", base64.b64encode(digest).decode("ascii")),
    ))
    return urlunsplit((
        parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment
    ))


def validate_dingtalk_subscriber(subscriber):
    _signed_dingtalk_webhook(
        subscriber.get("webhook", ""), subscriber.get("secret", "")
    )


def _post_dingtalk_message(subscriber, title, text, timeout=15):
    from urllib.error import URLError
    from urllib.request import Request, urlopen

    url = _signed_dingtalk_webhook(
        subscriber.get("webhook", ""), subscriber.get("secret", "")
    )
    payload = {
        "msgtype": "markdown",
        "markdown": {
            "title": title,
            "text": text,
        },
    }
    request = Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            result = json.loads(response.read().decode("utf-8"))
    except (OSError, URLError, TimeoutError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("钉钉发送失败：{}".format(error)) from error
    if not isinstance(result, dict) or result.get("errcode") != 0:
        reason = result.get("errmsg", "钉钉机器人返回了无效响应") if isinstance(result, dict) else "钉钉机器人返回了无效响应"
        raise ValueError("钉钉发送失败：{}".format(reason))


def send_dingtalk(settings, directory=APP_DIR, recipients=None, *, now=None):
    targets = recipients if recipients is not None else settings.get("dingtalk_subscribers", [])
    targets = enabled_subscribers(targets)
    if not targets:
        raise ValueError("没有已启用的接收群组")
    text = render_dingtalk_content(settings, directory, now=now)
    title = _dingtalk_message_title(text)
    sent = 0
    errors = []
    for subscriber in targets:
        try:
            _post_dingtalk_message(subscriber, title, text)
            sent += 1
        except ValueError as error:
            errors.append("{}：{}".format(
                subscriber.get("name", "接收群组"), error
            ))
    return {"sent": sent, "errors": errors}


def send_dingtalk_message(subscriber, text):
    """向单个钉钉接收群组发送自定义文本消息"""
    message = str(text).strip()
    if not message:
        raise ValueError("钉钉消息内容不能为空")
    _post_dingtalk_message(
        subscriber, _dingtalk_message_title(message), message
    )


def render_qq_bot_content(settings, directory=APP_DIR, now=None):
    now = now or datetime.now()
    sections, app_config = _assignment_snapshot(directory, now)
    replacements = {
        "%date%": now.strftime("%Y-%m-%d"),
        "%time%": now.strftime("%H:%M"),
        "%s%": str(app_config.get("school", "")).strip(),
        "%c%": str(app_config.get("class", "")).strip(),
        "%asg%": _plain_assignments(sections, app_config),
    }
    text = str(settings.get("qq_bot_template", DEFAULTS["qq_bot_template"]))
    for token, value in replacements.items():
        text = text.replace(token, value)
    return text.strip()


def validate_qq_bot(subscriber):
    if not isinstance(subscriber.get("app_id"), str) or not re.fullmatch(r"[0-9]+", subscriber["app_id"]):
        raise ValueError("请填写数字 AppID 并绑定 QQ 群")
    if not isinstance(subscriber.get("app_secret"), str) or not subscriber["app_secret"].strip():
        raise ValueError("请填写 AppSecret")


def _qq_request(url, payload=None, token=None):
    from urllib.error import HTTPError
    from urllib.request import HTTPRedirectHandler, Request, build_opener

    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "QQBot " + token
    body = json.dumps(payload).encode() if payload is not None else None
    request = Request(url, data=body, headers=headers)
    try:
        with build_opener(NoRedirect()).open(request, timeout=15) as response:
            result = json.loads(response.read())
    except HTTPError as error:
        with error:
            try:
                result = json.loads(error.read(16384))
            except (ValueError, OSError):
                result = {}
        if not isinstance(result, dict):
            result = {}
        stage = "获取令牌" if not token else ("连接网关" if payload is None else "发送群消息")
        code = str(result.get("code", ""))
        detail = f"HTTP {error.code}"
        if re.fullmatch(r"[0-9]{1,12}", code):
            detail += f"，错误码 {code}"
        message = result.get("message") or result.get("msg")
        if isinstance(message, str):
            for private in (token, (payload or {}).get("clientSecret"), (payload or {}).get("content")):
                if private:
                    message = message.replace(private, "***")
            message = " ".join(message.split()).replace("。", " ").replace("·", " ").strip()[:160]
        else:
            message = ""
        if not message:
            message = "平台未返回错误说明"
        raise ValueError(f"QQ {stage}失败（{detail}），{message}") from None
    except (OSError, ValueError):
        raise ValueError("QQ 接口连接失败或响应异常") from None
    if not isinstance(result, dict):
        raise ValueError("QQ 接口响应格式异常")
    if result.get("code", 0) != 0:
        code = str(result["code"])
        detail = f"（错误码 {code}）" if re.fullmatch(r"[0-9]{1,12}", code) else ""
        raise ValueError(f"QQ 接口拒绝请求{detail}")
    return result


def _qq_token(subscriber):
    validate_qq_bot(subscriber)
    result = _qq_request("https://bots.qq.com/app/getAppAccessToken", {
        "appId": str(subscriber["app_id"]), "clientSecret": subscriber["app_secret"],
    })
    token = result.get("access_token")
    if not isinstance(token, str) or not token:
        raise ValueError("无法获取 QQ 访问令牌，请检查 AppID 和 AppSecret")
    return token


def qq_gateway(subscriber):
    token = _qq_token(subscriber)
    url = _qq_request(QQ_API + "/gateway", token=token).get("url")
    if not isinstance(url, str) or not re.fullmatch(r"wss://[a-zA-Z0-9.-]+\.qq\.com(?::443)?(?:/[^ ]*)?", url):
        raise ValueError("QQ 网关地址无效")
    return token, url


def _post_qq_bot_message(subscriber, text, *, progress=None, tokens=None):
    group = subscriber.get("group_openid")
    if not isinstance(group, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", group):
        raise ValueError("请编辑接收目标并重新绑定 QQ 群")
    if not text or len(text) > 1800:
        raise ValueError("QQ Bot 消息内容不能为空且不能超过 1800 个字符")
    if progress:
        progress("正在提交 QQ Bot 消息…")
    tokens = {} if tokens is None else tokens
    validate_qq_bot(subscriber)
    key = (subscriber["app_id"], subscriber["app_secret"])
    if key not in tokens:
        tokens[key] = _qq_token(subscriber)
    result = _qq_request(f"{QQ_API}/v2/groups/{group}/messages", {
        "msg_type": 0, "content": text,
    }, tokens[key])
    if not result.get("id"):
        raise ValueError("QQ Bot 未返回消息 ID，请检查群主动消息权限")


def send_qq_bot(settings, directory=APP_DIR, recipients=None, *, now=None, progress=None):
    targets = recipients if recipients is not None else settings.get("qq_bot_subscribers", [])
    targets = enabled_subscribers(targets)
    if not targets:
        raise ValueError("没有已启用的 QQ Bot 接收账户")
    text = render_qq_bot_content(settings, directory, now=now)
    sent = 0
    errors = []
    tokens = {}
    for subscriber in targets:
        try:
            _post_qq_bot_message(subscriber, text, tokens=tokens, progress=progress)
            sent += 1
        except ValueError as error:
            errors.append("{}：{}".format(subscriber.get("name", "QQ Bot 接收账户"), error))
    return {"sent": sent, "errors": errors}


def send_qq_bot_message(subscriber, text, directory=APP_DIR, *, progress=None):
    _post_qq_bot_message(subscriber, str(text).strip(), progress=progress)


@contextmanager
def _smtp_session(source, timeout):
    import smtplib
    import ssl

    server = None
    try:
        context = ssl.create_default_context()
        port = int(source["port"])
        if source.get("security", "SSL") == "SSL":
            server = smtplib.SMTP_SSL(source["host"], port, context=context, timeout=timeout)
        else:
            server = smtplib.SMTP(source["host"], port, timeout=timeout)
            server.ehlo()
            if source.get("security") == "STARTTLS":
                server.starttls(context=context)
                server.ehlo()
        server.login(source["username"], source["password"])
        yield server
    finally:
        if server is not None:
            try:
                server.quit()
            except Exception:
                pass


def check_smtp_connection(source, timeout=8):
    import socket

    required = ("host", "port", "email", "username", "password")
    if any(not str(source.get(key, "")).strip() for key in required):
        return "invalid"
    try:
        with _smtp_session(source, timeout):
            pass
        return "connected"
    except (socket.timeout, TimeoutError):
        return "timeout"
    except (socket.gaierror, OSError) as error:
        # Network unreachable / disconnected errors are distinct from SMTP refusal.
        if getattr(error, "errno", None) in (
            errno.ENETDOWN, errno.ENETUNREACH, errno.EHOSTUNREACH,
            10050, 10051, 10065,
        ):
            return "offline"
        return "failed"
    except Exception:
        return "failed"

def maybe_send_scheduled(directory=APP_DIR, now=None):
    now = now or datetime.now()
    if not _schedule_lock.acquire(False):
        return 0
    try:
        try:
            settings = load_settings(directory)
        except VaultError:
            return 0
        if not settings.get("schedule_enabled"):
            return 0
        if now.weekday() not in settings.get("schedule_weekdays", range(7)):
            return 0
        try:
            scheduled_time = datetime.strptime(
                normalize_schedule_time(settings.get("schedule_time", DEFAULTS["schedule_time"])),
                "%H:%M:%S",
            ).time()
        except (ValueError, TypeError):
            return 0
        if (now.hour, now.minute, now.second) != (
            scheduled_time.hour, scheduled_time.minute, scheduled_time.second
        ):
            return 0
        channels = settings.get("schedule_channels", ["email"])
        results = {"email": 0, "dingtalk": 0, "qq_bot": 0}
        errors = []
        email_subscribers = enabled_subscribers(settings.get("subscribers", []))
        dingtalk_subscribers = enabled_subscribers(settings.get("dingtalk_subscribers", []))
        qq_bot_subscribers = enabled_subscribers(settings.get("qq_bot_subscribers", []))
        if "email" in channels and email_subscribers:
            try:
                results["email"] = send_push(
                    settings, directory, recipients=email_subscribers, now=now
                )
            except Exception:
                errors.append("email")
        if "dingtalk" in channels and dingtalk_subscribers:
            try:
                dingtalk_result = send_dingtalk(
                    settings, directory, recipients=dingtalk_subscribers, now=now
                )
                results["dingtalk"] = dingtalk_result["sent"]
                if dingtalk_result["errors"]:
                    errors.append("dingtalk")
            except ValueError:
                errors.append("dingtalk")
        if "qq_bot" in channels and qq_bot_subscribers:
            try:
                qq_bot_result = send_qq_bot(settings, directory, recipients=qq_bot_subscribers, now=now)
                results["qq_bot"] = qq_bot_result["sent"]
                if qq_bot_result["errors"]:
                    errors.append("qq_bot")
            except ValueError:
                errors.append("qq_bot")
        if errors:
            with (Path(directory) / "push.log").open("a", encoding="utf-8") as log:
                for error in errors:
                    log.write("{} scheduled push failed: {}\n".format(
                        now.isoformat(timespec="seconds"), error
                    ))
        if settings.get("schedule_notification_enabled", True) and (any(results.values()) or "qq_bot" in errors):
            _show_scheduled_push_notification(directory, results, now, qq_failed="qq_bot" in errors)
        if not any(results.values()):
            return 0
        with (Path(directory) / "push.log").open("a", encoding="utf-8") as log:
            log.write(
                "{} scheduled push sent to {} email addresses, {} dingtalk groups and {} QQ Bot recipients\n".format(
                    now.isoformat(timespec="seconds"),
                    results["email"], results["dingtalk"], results["qq_bot"],
                )
            )
        return results
    finally:
        _schedule_lock.release()


def _show_scheduled_push_notification(directory, results, sent_at, *, qq_failed=False):
    """Display a distinct, persistent Toast for each scheduled delivery day."""
    try:
        from winotify import Notification

        notification = Notification(
            app_id=APP_ID,
            title="QQ Bot 群推送有失败，请检查绑定和主动消息权限" if qq_failed else "推送完成",
            msg="邮件 {} 封，钉钉 {} 个群，QQ Bot 已提交 {} 条".format(
                results["email"], results["dingtalk"], results.get("qq_bot", 0)
            ),
            duration="long",
        )
        notification.group = "scheduled-push"
        notification.tag = "asg-{}".format(sent_at.strftime("%Y%m%d"))
        notification.show()
    except Exception:
        # A Toast failure must not make scheduled delivery fail.
        pass
