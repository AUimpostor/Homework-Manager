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

"""Headless component host for one Homework Manager session."""

import threading
import time
import uuid

from PySide6.QtCore import QFileSystemWatcher, QObject, QProcess, QTimer, Signal, Qt
from PySide6.QtGui import QGuiApplication

from runtime import create_shutdown_event, wait_for_shutdown, close_shutdown_event
from .data import ComponentDataStore
from .packages import lifecycle_actions, log_lifecycle
from .runtime import ComponentRuntimeManager


class LifecycleHost(QObject):
    exiting = Signal()
    abandoned = Signal()

    def __init__(self, root):
        super().__init__()
        self.root = root
        self.runtime = ComponentRuntimeManager(self, root / "components")
        self.runtime.completed.connect(self.finish)
        self.exiting.connect(self.shutdown)
        self.abandoned.connect(self.close)
        self.pending = {}
        self.running = {}
        self.deadline = None
        self.closed = False
        self.grant_signature = None
        self.watcher = QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(self._queue_grant_check)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.check_grants)

    def _queue_grant_check(self, *_):
        if self.running and not self.closed and not self.deadline:
            if not self.timer.isActive() or self.timer.remainingTime() > 50:
                self.timer.start(50)

    def report(self, *fields):
        log_lifecycle(self.root, *fields)

    def show_message_popup(self, title, text):
        # Worker output and exception details can contain private component data.
        self.report("-", "runtime", "-", "message")

    def open_page(self, page):
        self.report("-", "runtime", "-", "background_page_ignored")

    def run_component_action(self, package, action, store):
        # A worker message is not itself an authorized lifecycle action.
        self.report(package.id, "runtime", "-", "interactive_request_ignored")

    def check_grants(self, force=False):
        if not self.running:
            self.timer.stop()
            return
        if not self.deadline and not self.closed:
            watched = self.watcher.directories()
            for directory in (self.root / "data", self.root / "components"):
                if str(directory) not in watched and not self.watcher.addPath(str(directory)):
                    self.timer.start(750)
        try:
            paths = [self.root / "data" / name for name in ("components_enabled.json", "component_permissions.json")]
            paths.extend(self.root / "components" / package.filename for package, _ in self.running.values())
            signature = []
            for path in paths:
                try:
                    info = path.stat()
                    signature.append((path, info.st_ino, info.st_mtime_ns, info.st_size))
                except FileNotFoundError:
                    signature.append((path, None))
            if not force and signature == self.grant_signature:
                return
            self.grant_signature = signature
            active = {(package.id, item["id"]): (package, item)
                      for package, item in lifecycle_actions(self.root, "startup_items")}
        except (OSError, ValueError, TypeError):
            active = {}
        revoked = []
        for process, (package, items) in tuple(self.running.items()):
            if any(active.get((package.id, item["id"])) != (package, item) for item in items):
                self.running.pop(process, None)
                if process in self.runtime._processes:
                    revoked.append((process, self.runtime._processes[process]))
                    self.report(package.id, "startup_items", "-", "revoked")
        if revoked:
            self.runtime._stop_pending(revoked)

    def dispatch(self, group):
        if self.closed or (group == "startup_items" and self.deadline):
            return
        try:
            for package, item in lifecycle_actions(self.root, group, self.report):
                if self.deadline and time.monotonic() >= self.deadline:
                    self.report(package.id, group, item["id"], "timeout")
                    continue
                token = uuid.uuid4().hex
                action = item["run"]
                self.pending[token] = (package.id, group, item["id"], time.monotonic())
                try:
                    store = ComponentDataStore(self.root, package.id, package.data_defaults)
                    process = self.runtime.run_action(package, action, store, request_id=token)
                    if process is None:
                        self.finish(token, True)
                        continue
                    if not self.deadline and isinstance(process, QProcess):
                        self.running.setdefault(process, (package, []))[1].append(item)
                        self._queue_grant_check()
                        process.finished.connect(lambda *_, p=process: self.running.pop(p, None))
                        process.errorOccurred.connect(lambda error, p=process: self.running.pop(p, None)
                                                     if error == QProcess.ProcessError.FailedToStart else None)
                    if action["type"] != "worker":
                        process.errorOccurred.connect(lambda error, t=token: self.finish(t, False))
                        if action["type"] == "open_location":
                            if process.state() == QProcess.ProcessState.Running:
                                self.finish(token, True)
                            else:
                                process.started.connect(lambda t=token: self.finish(t, True))
                        else:
                            process.finished.connect(lambda code, status, t=token:
                                                     self.finish(t, code == 0 and status == QProcess.ExitStatus.NormalExit))
                    if self.deadline:
                        timeout = QTimer(self)
                        timeout.setSingleShot(True)
                        timeout.setTimerType(Qt.TimerType.PreciseTimer)
                        timeout.timeout.connect(lambda t=token: self.timeout(t))
                        timeout.start(5000)
                    else:
                        self.report(package.id, group, item["id"], "dispatched")
                except Exception as error:
                    self.pending.pop(token, None)
                    self.report(package.id, group, item["id"], type(error).__name__)
        except Exception as error:
            self.report("-", group, "-", type(error).__name__)

    def finish(self, token, success):
        entry = self.pending.pop(token, None)
        if entry:
            package, group, item, start = entry
            self.report(package, group, item, "ok" if success else "failed", int((time.monotonic()-start)*1000))
            if self.deadline:
                QTimer.singleShot(0, self.check_exit)

    def timeout(self, token):
        entry = self.pending.pop(token, None)
        if entry:
            self.report(*entry[:3], "timeout", int((time.monotonic()-entry[3])*1000))
            self.check_exit()

    def shutdown(self):
        if self.deadline or self.closed:
            return
        self.timer.stop()
        self.deadline = time.monotonic() + 10
        QTimer.singleShot(10000, self.close)
        self.check_grants(force=True)
        self.dispatch("shutdown_items")
        self.check_exit()

    def check_exit(self):
        if not any(entry[1] == "shutdown_items" for entry in self.pending.values()):
            self.close()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.timer.stop()
        for entry in self.pending.values():
            self.report(*entry[:3], "timeout" if entry[1] == "shutdown_items" else "stopped")
        self.pending.clear()
        self.runtime.shutdown()
        QGuiApplication.quit()


def run_host(root, parent_pid, exit_only, wait_parent):
    app = QGuiApplication([])
    app.setQuitOnLastWindowClosed(False)
    host = LifecycleHost(root)
    event = create_shutdown_event("component_lifecycle")

    def watch_shutdown():
        if wait_for_shutdown(event):
            host.exiting.emit()

    def watch_parent():
        wait_parent(parent_pid)
        host.abandoned.emit()

    threading.Thread(target=watch_parent, daemon=True).start()
    if not exit_only:
        threading.Thread(target=watch_shutdown, daemon=True).start()
    QTimer.singleShot(0, host.shutdown if exit_only else lambda: host.dispatch("startup_items"))
    try:
        app.exec()
    finally:
        host.close()
        close_shutdown_event(event)
