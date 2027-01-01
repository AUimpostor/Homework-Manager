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
import re
import secrets
import threading

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtWebSockets import QWebSocket

from subscriptionService import qq_gateway


class QQBinding(QObject):
    gateway_ready = Signal(object)

    def __init__(self, status, complete):
        super().__init__(status)
        self.status = status
        self.complete = complete
        self.code = None
        self.sequence = None
        self.socket = QWebSocket(parent=self)
        self.socket.textMessageReceived.connect(self.receive)
        self.socket.disconnected.connect(self.failed)
        self.socket.errorOccurred.connect(self.failed)
        self.heartbeat = QTimer(self)
        self.heartbeat.timeout.connect(self.pulse)
        self.deadline = QTimer(self)
        self.deadline.setSingleShot(True)
        self.deadline.timeout.connect(self.expire)
        self.gateway_ready.connect(self.open)

    def start(self, record):
        self.status.setText("正在连接 QQ 网关…")
        self.deadline.start(45000)

        def worker():
            try:
                result = qq_gateway(record)
            except ValueError as error:
                result = str(error)
            try:
                self.gateway_ready.emit(result)
            except RuntimeError:
                pass  # Editor already closed

        threading.Thread(target=worker, daemon=True).start()

    def open(self, result):
        if not self.deadline.isActive():
            return
        if isinstance(result, str):
            self.stop(result)
            return
        self.token, url = result
        self.socket.open(QUrl(url))

    def pulse(self):
        self.send(1, self.sequence)

    def expire(self):
        self.stop("绑定超时，请重试")

    def failed(self):
        self.stop("QQ 连接中断，请检查群消息订阅权限后重试")

    def stop(self, message="已取消绑定"):
        if self.deadline.isActive():
            self.deadline.stop()
            self.heartbeat.stop()
            self.socket.abort()
            self.status.setText(message)
            self.deleteLater()

    def send(self, op, data):
        self.socket.sendTextMessage(json.dumps({"op": op, "d": data}))

    def receive(self, raw):
        if not self.deadline.isActive():
            return
        try:
            event = json.loads(raw)
        except ValueError:
            return self.failed()
        if not isinstance(event, dict):
            return self.failed()
        op = event.get("op")
        data = event.get("d")
        if op in (7, 9):
            return self.failed()
        if not isinstance(data, dict):
            return
        if op == 10:
            interval = data.get("heartbeat_interval")
            if type(interval) is not int or not 1000 <= interval <= 120000:
                return self.failed()
            self.heartbeat.start(interval)
            self.send(2, {"token": "QQBot " + self.token, "intents": 1 << 25,
                          "shard": [0, 1], "properties": {}})
        elif op == 0:
            self.sequence = event.get("s", self.sequence)
            if event.get("t") == "READY":
                self.code = f"{secrets.randbelow(1000000):06d}"
                self.deadline.start(120000)
                self.status.setText(f"请在 2 分钟内在目标群 @机器人 发送 {self.code}")
            elif self.code and event.get("t") == "GROUP_AT_MESSAGE_CREATE":
                content = str(data.get("content", "")).strip()
                group = data.get("group_openid")
                if (re.fullmatch(r"(?:<@!?[A-Za-z0-9_-]+>\s*)?" + self.code, content)
                        and isinstance(group, str) and re.fullmatch(r"[A-Za-z0-9_-]+", group)):
                    self.stop("已收到群验证码")
                    self.complete(group)
