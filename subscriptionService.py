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

"""SMTP delivery, subscription persistence, and scheduled-push services."""

import base64
import ctypes
import errno
import hashlib
import hmac
import html
from inline_markdown import inline_html, inline_parts
import json
import re
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from assignment_schedule import assignment_is_visible
from config import assignment_marker, numbered_assignments, data_directory, load_config, load_assignment_data, subject_names
from appIdentity import APP_ID


APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent

SETTINGS_NAME = "subscriptions.json"

SUBJECT_NAMES = {
    "chinese": "语文", "maths": "数学", "foreign_language": "外语", "history": "历史",
    "politics": "政治", "physics": "物理", "chemistry": "化学", "biology": "生物",
    "geography": "地理", "it": "信息", "pe": "体育", "music": "音乐", "art": "美术", "other": "其他",
}

DEFAULTS = {
    "source": {"host": "", "port": 465, "security": "SSL", "email": "", "username": "", "password": ""},
    "subscribers": [], "dingtalk_subscribers": [],
    "schedule_enabled": False, "schedule_time": "18:00:00",
    "schedule_channels": ["email"],
    "schedule_weekdays": list(range(7)),
    "schedule_notification_enabled": True,
    "title_template": "%date% Homework",
    "body_template": "<b>%n% %t%，你好。这是今天的作业：</b>\n<hr style='height:1px;border-width:0;color:gray;background-color:gray'><blockquote style='border-left: 3px solid #318CE7; padding-left: 12px; margin-left: 0;'>%asg%</blockquote>\n<div style='text-align: right;'><b>%s% %c%</b></div><hr style='height:2px;border-width:0;color:gray;background-color:gray'><div style='text-align: center;'><small>此邮件由 <a href='https://github.com/AUimpostor/Homework-Manager'>Homework Manager</a> 自动发送，请不要回复。\n%date% %time%</small></div>",
    "dingtalk_template": "**%date% Homework**\n\n%s% %c%\n\n%asg%",
}

_schedule_lock = threading.Lock()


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

class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_ulong), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

def _protect(value, description="HWM SMTP password"):
    if not value:
        return ""
    if sys.platform != "win32":
        return base64.b64encode(value.encode("utf-8")).decode("ascii")
    raw = value.encode("utf-8")
    source = _Blob(len(raw), ctypes.cast(ctypes.create_string_buffer(raw), ctypes.POINTER(ctypes.c_ubyte)))
    result = _Blob()
    crypt32 = ctypes.windll.crypt32
    crypt32.CryptProtectData.argtypes = [ctypes.POINTER(_Blob), ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_Blob)]
    crypt32.CryptProtectData.restype = ctypes.c_bool
    if not crypt32.CryptProtectData(ctypes.byref(source), description, None, None, None, 1, ctypes.byref(result)):
        raise OSError("Windows 凭据加密失败")
    try:
        return "dpapi:" + base64.b64encode(ctypes.string_at(result.pbData, result.cbData)).decode("ascii")
    finally:
        ctypes.windll.kernel32.LocalFree(result.pbData)

def _unprotect(value, label="SMTP 密码"):
    if not value:
        return ""
    if not value.startswith("dpapi:"):
        try:
            return base64.b64decode(value).decode("utf-8")
        except Exception:
            return value
    raw = base64.b64decode(value[6:])
    source = _Blob(len(raw), ctypes.cast(ctypes.create_string_buffer(raw), ctypes.POINTER(ctypes.c_ubyte)))
    result = _Blob()
    crypt32 = ctypes.windll.crypt32
    crypt32.CryptUnprotectData.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_Blob)]
    crypt32.CryptUnprotectData.restype = ctypes.c_bool
    if not crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise OSError("无法解密{}；请在配置中重新输入".format(label))
    try:
        return ctypes.string_at(result.pbData, result.cbData).decode("utf-8")
    finally:
        ctypes.windll.kernel32.LocalFree(result.pbData)

def load_push_schedule(directory=APP_DIR):
    """Read only scheduling fields without decrypting delivery credentials."""
    path = data_directory(directory) / SETTINGS_NAME
    try:
        with path.open("r", encoding="utf-8") as stream:
            settings = json.load(stream)
    except FileNotFoundError:
        return None
    if not isinstance(settings, dict) or not settings.get("schedule_enabled"):
        return None
    days = normalize_schedule_weekdays(settings.get("schedule_weekdays", DEFAULTS["schedule_weekdays"]))
    scheduled = normalize_schedule_time(settings.get("schedule_time", DEFAULTS["schedule_time"]))
    return days, tuple(map(int, scheduled.split(":")))


def load_settings(directory=APP_DIR):
    path = data_directory(directory) / SETTINGS_NAME
    try:
        with path.open("r", encoding="utf-8") as stream:
            loaded = json.load(stream)
        result = dict(DEFAULTS)
        result.update(loaded)
        result["source"] = dict(DEFAULTS["source"], **loaded.get("source", {}))
        result["source"]["password"] = _unprotect(
            result["source"].get("password", ""), "SMTP 密码"
        )
        result["subscribers"] = loaded.get("subscribers", [])
        result["dingtalk_subscribers"] = loaded.get("dingtalk_subscribers", [])
        if not isinstance(result["dingtalk_subscribers"], list):
            raise ValueError("dingtalk_subscribers 必须是 JSON 数组")
        for subscriber in result["dingtalk_subscribers"]:
            if not isinstance(subscriber, dict):
                raise ValueError("每个接收群组必须是 JSON 对象")
            if not isinstance(subscriber.get("webhook", ""), str):
                raise ValueError("钉钉 Webhook 必须是字符串")
            if not isinstance(subscriber.get("secret", ""), str):
                raise ValueError("钉钉加签密钥必须是字符串")
            subscriber["webhook"] = _unprotect(
                subscriber.get("webhook", ""), "钉钉 Webhook"
            )
            subscriber["secret"] = _unprotect(
                subscriber.get("secret", ""), "钉钉加签密钥"
            )
        channels = result.get("schedule_channels", ["email"])
        if not isinstance(channels, list):
            channels = ["email"]
        result["schedule_channels"] = [
            channel for channel in channels
            if channel in ("email", "dingtalk")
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
    except FileNotFoundError:
        return dict(
            DEFAULTS,
            source=dict(DEFAULTS["source"]),
            subscribers=[],
            dingtalk_subscribers=[],
            schedule_channels=["email"],
        )

def save_settings(settings, directory=APP_DIR):
    path = data_directory(directory) / SETTINGS_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    value = dict(settings)
    value["schedule_weekdays"] = normalize_schedule_weekdays(
        value.get("schedule_weekdays", list(range(7)))
    )
    value.pop("last_sent_date", None)
    value["source"] = dict(settings["source"])
    value["source"]["password"] = _protect(value["source"].get("password", ""))
    value["dingtalk_subscribers"] = [
        dict(subscriber) for subscriber in settings.get("dingtalk_subscribers", [])
    ]
    for subscriber in value["dingtalk_subscribers"]:
        subscriber["webhook"] = _protect(
            subscriber.get("webhook", ""), "HWM Dingtalk webhook"
        )
        subscriber["secret"] = _protect(
            subscriber.get("secret", ""), "HWM Dingtalk secret"
        )
    temporary = path.with_suffix(path.suffix + ".{}.tmp".format(uuid.uuid4().hex))
    try:
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)

def assignment_text(directory=APP_DIR, *, now=None):
    now = now or datetime.now()
    data_dir = data_directory(directory)
    data = load_assignment_data(data_dir / "assignment.json")
    names = subject_names(load_config(data_dir / "config.json"), SUBJECT_NAMES)
    sections = []
    for item in data:
        if not isinstance(item, dict):
            continue
        for subject, assignments in item.items():
            visible = []
            for assignment in assignments if isinstance(assignments, list) else []:
                if isinstance(assignment, str) and assignment.strip():
                    visible.append({"assignment": assignment.strip()})
                elif isinstance(assignment, dict) and assignment_is_visible(assignment, now):
                    text = assignment.get("assignment", "")
                    if isinstance(text, str) and text.strip():
                        visible.append({
                            "assignment": text.strip(),
                            "hide_marker": assignment.get("hide_marker") is True,
                            "exclude_from_numbering": assignment.get("exclude_from_numbering") is True,
                            "secondary": assignment.get("secondary", False) is True,
                        })
            if visible:
                sections.append((names.get(subject, subject), visible))
    return sections


def render_push_content(settings, person, directory=APP_DIR):
    now = datetime.now()
    sections = assignment_text(directory, now=now)
    app_config = load_config(data_directory(directory) / "config.json")
    return _render_push_content(settings, person, sections, app_config, now)


def render_assignment_html(directory=APP_DIR):
    """Render the exact HTML fragment substituted for %asg% in push emails."""
    sections = assignment_text(directory)
    app_config = load_config(data_directory(directory) / "config.json")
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
            html_text = marker_html + body_html if app_config.get("assignment_marker_side") == "左侧" else body_html + marker_html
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


def _render_push_content(settings, person, sections, app_config, now):
    lines = []
    for name, assignments in sections:
        lines.append(name + "：")
        for number, assignment in numbered_assignments(assignments):
            marker = assignment_marker(assignment, app_config, number)
            body_text = "".join(part for part, _ in inline_parts(assignment["assignment"]))
            text = marker + body_text if app_config.get("assignment_marker_side") == "左侧" else body_text + marker
            lines.append("  " + text)
        lines.append("")

    replacements = {
        "%date%": now.strftime("%Y-%m-%d"),
        "%time%": now.strftime("%H:%M"),
        "%n%": str(person.get("nickname", "")),
        "%t%": str(person.get("salutation", "")),
        "%s%": str(app_config.get("school", "")),
        "%c%": str(app_config.get("class", "")),
        "%asg%": "\n".join(lines) if lines else "（今天没有作业）",
    }
    title = str(settings.get("title_template", DEFAULTS["title_template"]))
    body_template = str(settings.get("body_template", DEFAULTS["body_template"]))
    if not person.get("salutation"):
        body_template = body_template.replace("%n% %t%，您好", "%n%，您好")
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


def send_push(settings, directory=APP_DIR, recipients=None, *, now=None):
    from email.message import EmailMessage

    source = settings["source"]
    required = ("host", "port", "email", "username", "password")
    if any(not str(source.get(key, "")).strip() for key in required):
        raise ValueError("请先完整填写推送源 SMTP 配置。")
    targets = recipients if recipients is not None else settings.get("subscribers", [])
    targets = [person for person in targets if person.get("enabled", True) is not False]
    if not targets:
        raise ValueError("没有可发送的订阅账户。")
    now = now or datetime.now()
    sections = assignment_text(directory, now=now)
    app_config = load_config(data_directory(directory) / "config.json")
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
    app_config = load_config(data_directory(directory) / "config.json")
    sections = assignment_text(directory, now=now)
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
    targets = [
        subscriber for subscriber in targets
        if subscriber.get("enabled", True) is not False
    ]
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
        settings = load_settings(directory)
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
        results = {"email": 0, "dingtalk": 0}
        errors = []
        email_subscribers = [
            person for person in settings.get("subscribers", [])
            if person.get("enabled", True) is not False
        ]
        dingtalk_subscribers = [
            person for person in settings.get("dingtalk_subscribers", [])
            if person.get("enabled", True) is not False
        ]
        if "email" in channels and email_subscribers:
            try:
                results["email"] = send_push(
                    settings, directory, recipients=email_subscribers, now=now
                )
            except Exception as error:
                errors.append("email: {}".format(error))
        if "dingtalk" in channels and dingtalk_subscribers:
            try:
                dingtalk_result = send_dingtalk(
                    settings, directory, recipients=dingtalk_subscribers, now=now
                )
                results["dingtalk"] = dingtalk_result["sent"]
                errors.extend(
                    "dingtalk: {}".format(error)
                    for error in dingtalk_result["errors"]
                )
            except ValueError as error:
                errors.append("dingtalk: {}".format(error))
        if errors:
            with (Path(directory) / "push.log").open("a", encoding="utf-8") as log:
                for error in errors:
                    log.write("{} scheduled push failed: {}\n".format(
                        now.isoformat(timespec="seconds"), error
                    ))
        if not results["email"] and not results["dingtalk"]:
            return 0
        if settings.get("schedule_notification_enabled", True):
            _show_scheduled_push_notification(directory, results, now)
        with (Path(directory) / "push.log").open("a", encoding="utf-8") as log:
            log.write(
                "{} scheduled push sent to {} email addresses and {} dingtalk groups\n".format(
                    now.isoformat(timespec="seconds"),
                    results["email"], results["dingtalk"],
                )
            )
        return results
    finally:
        _schedule_lock.release()


def _show_scheduled_push_notification(directory, results, sent_at):
    """Display a distinct, persistent Toast for each scheduled delivery day."""
    try:
        from winotify import Notification

        notification = Notification(
            app_id=APP_ID,
            title="推送完成",
            msg="邮件 {} 封，钉钉 {} 个群".format(
                results["email"], results["dingtalk"]
            ),
            duration="long",
        )
        notification.group = "scheduled-push"
        notification.tag = "asg-{}".format(sent_at.strftime("%Y%m%d"))
        notification.show()
    except Exception:
        # A Toast failure must not make scheduled delivery fail.
        pass
