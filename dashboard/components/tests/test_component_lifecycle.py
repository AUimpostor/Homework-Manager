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

"""Lifecycle package, authorization and headless runtime integration tests."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QWidget

from dashboard.component_host import DashboardComponentHost
from dashboard.components import runtime
from dashboard.components.lifecycle import LifecycleHost
from dashboard.components.packages import discover_components, lifecycle_actions
from dashboard.pages.app import DashboardAppPage
from dashboard.widgets.lists import DashboardSchemaList


class LifecycleTests(unittest.TestCase):
    def test_component_list_refresh_preserves_expanded_identity(self):
        schema = {
            "key": "id",
            "item": {"title": "name"},
            "expandable": {"actions": []},
        }
        first = {"id": "a", "name": "A"}
        second = {"id": "b", "name": "B"}
        widget = DashboardSchemaList(schema, [first, second])
        widget._expanded_index = 1
        widget.set_data([second, first])
        self.assertEqual(widget._expanded_index, 0)
        widget.set_data([first])
        self.assertIsNone(widget._expanded_index)
        widget.deleteLater()

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.directory = self.root / "components"
        self.folder = self.directory / "demo"
        (self.folder / "scripts").mkdir(parents=True)
        (self.folder / "components").mkdir()
        (self.folder / "scripts/start.cmd").write_text("@echo started>started.txt\n")
        self.data = self.root / "data"
        self.data.mkdir()
        self.enabled = self.data / "components_enabled.json"
        self.enabled.write_text('["demo"]')
        self.host = DashboardComponentHost()
        self.host._component_directory = self.directory
        self.host._component_grants_path = self.data / "component_permissions.json"
        self.manifest = {"id": "demo", "name": "Demo", "permissions": ["cmd", "admin"],
                         "startup_items": [{"id": "test", "name": "Start", "run": {
                             "type": "cmd", "script": "scripts/start.cmd", "admin": True}}]}
        self.path = self.folder / "pack.json"

    def package(self):
        self.path.write_text(json.dumps(self.manifest))
        package, = discover_components(self.directory)
        return package

    def grant(self, package):
        self.assertFalse(package.error, package.error)
        self.host._save_component_items(package, {(group, "test"): True for group in
                                        ("startup_items", "shutdown_items") if getattr(package, group)})
        for permission in package.permissions:
            self.host._set_component_permission(package, permission, True)

    def actions(self):
        return list(lifecycle_actions(self.root, "startup_items"))

    def test_grants(self):
        package = self.package()
        self.assertFalse(self.actions())
        self.grant(package)
        self.assertEqual(len(self.actions()), 1)
        self.host._set_component_permission(package, "admin", False)
        self.assertFalse(self.actions())
        self.host._set_component_permission(package, "admin", True)
        self.assertTrue(self.actions())
        self.enabled.write_text("[]")
        self.assertFalse(self.actions())
        self.enabled.write_text('["demo"]')
        self.host._save_component_items(package, {("startup_items", "test"): False})
        self.assertFalse(self.actions())

    def test_independent_choices(self):
        self.manifest["shutdown_items"] = self.manifest["startup_items"]
        self.manifest["tray_items"] = [dict(self.manifest["startup_items"][0], default_enabled=True)]
        package = self.package()
        self.assertFalse(package.error)
        pages = []
        widget = QWidget()
        self.host._popup_layer = SimpleNamespace(stack=SimpleNamespace(currentWidget=lambda: widget))
        self.host.show_top_level_popup = lambda title, entries: pages.append(entries)
        self.host.close_popup_page = pages.pop
        page = SimpleNamespace(dashboard=self.host, _tray_action_description=lambda item:
                               DashboardAppPage._tray_action_description(None, item))
        items = {(group, "test"): getattr(package, group)[0]
                 for group in ("tray_items", "startup_items", "shutdown_items")}
        DashboardAppPage._show_item_permissions(page, package, items, lambda: None)
        spec = pages[-1][1]
        cards = DashboardSchemaList(spec["schema"], spec["data"], widget)
        self.assertEqual(len(cards._data), 3)
        spec["schema"]["expandable"]["actions"][0]["callback"](cards._data[1], 1)
        self.assertIn("管理员", pages[-1][2]["text"])
        pages[-1][-1]["buttons"][0]["callback"]()
        pages[-1][-1]["buttons"][1]["callback"]()
        self.assertEqual([self.host._component_tray_decision(package, key, group)
                          for group, key in items], [False, True, False])
        widget.deleteLater()

    def test_validation_and_zip(self):
        item = self.manifest["startup_items"][0]
        self.manifest["startup_items"].append(item)
        self.assertTrue(self.package().error)
        self.manifest["startup_items"].pop()
        item["default_enabled"] = True
        self.assertTrue(self.package().error)
        del item["default_enabled"]
        item["run"]["script"] = "../start.cmd"
        self.assertTrue(self.package().error)
        item["run"]["script"] = "scripts/start.cmd"
        self.manifest["permissions"].remove("admin")
        self.assertTrue(self.package().error)
        self.manifest["permissions"].append("admin")
        self.grant(self.package())
        archive = self.directory / "demo.zip"
        with ZipFile(archive, "w") as output:
            output.write(self.path, "pack.json")
            output.write(self.folder / "scripts/start.cmd", "scripts/start.cmd")
        self.folder.rename(self.root / "source")
        self.assertFalse(self.actions())
        self.grant(discover_components(self.directory)[0])
        self.assertTrue(self.actions())
        with ZipFile(archive, "a") as output:
            output.writestr("assets/change.txt", "changed")
        self.assertFalse(self.actions())

    @unittest.skipUnless(sys.platform == "win32", "Windows CMD")
    def test_script(self):
        self.manifest["shutdown_items"] = self.manifest.pop("startup_items")
        del self.manifest["shutdown_items"][0]["run"]["admin"]
        self.grant(self.package())
        host = LifecycleHost(self.root)
        QTimer.singleShot(0, host.shutdown)
        self.app.exec()
        self.assertTrue((self.directory / "started.txt").exists())
        self.assertFalse(host.runtime._processes)

    def worker(self):
        self.manifest["permissions"] = ["worker"]
        for group in ("startup_items", "shutdown_items"):
            self.manifest[group] = [{"id": "test", "name": group, "run": {"type": "worker", "action": group}}]
        (self.folder / "components/runtime.json").write_text(json.dumps({
            "program": sys.executable, "args": [{"resource": "scripts/worker.py"}]}))
        (self.folder / "scripts/worker.py").write_text("""
import json, sys, os
for line in sys.stdin:
    msg = json.loads(line)
    with open("trace.txt", "a") as f:
        print(os.getpid(), msg.get("action", msg["type"]), file=f)
    if msg["type"] == "shutdown":
        break
    if "request_id" in msg:
        print(json.dumps({"type":"completed","request_id":msg["request_id"]}), flush=True)
""")
        self.grant(self.package())

    def test_worker(self):
        self.worker()
        host = LifecycleHost(self.root)
        host.dispatch("startup_items")
        QTimer.singleShot(150, host.shutdown)
        self.app.exec()
        trace = (self.directory / "trace.txt").read_text().splitlines()
        self.assertEqual([row.split()[1] for row in trace], ["startup_items", "shutdown_items", "shutdown"])
        self.assertIn("shutdown_items test ok", (self.data / "logs/component_runtime.log").read_text())
        self.assertFalse(host.runtime._processes)

    def test_missing_worker(self):
        self.worker()
        (self.folder / "components/runtime.json").write_text(json.dumps({
            "program": str(self.root / "missing.exe")}))
        host = LifecycleHost(self.root)
        QTimer.singleShot(0, host.shutdown)
        self.app.exec()
        self.assertFalse(host.runtime._processes)
        self.assertFalse(host.runtime._workers)
        log = (self.data / "logs/component_runtime.log").read_text()
        self.assertNotIn("timeout", log)
        self.assertRegex(log, "shutdown_items test (failed|OSError)")

    def test_revoke_running_worker(self):
        self.worker()
        host = LifecycleHost(self.root)
        host.dispatch("startup_items")
        self.assertIn("demo", host.runtime._workers)
        self.enabled.write_text("[]")
        host.check_grants()
        self.assertFalse(host.runtime._workers)
        host.close()

    def test_timeout(self):
        self.worker()
        script = self.folder / "scripts/worker.py"
        script.write_text(script.read_text().replace('if "request_id" in msg:', 'if False:'))
        host = LifecycleHost(self.root)
        QTimer.singleShot(0, host.shutdown)
        self.app.exec()
        self.assertIn("shutdown_items test timeout", (self.data / "logs/component_runtime.log").read_text())
        self.assertFalse(host.runtime._processes)

    def test_elevation_routing(self):
        self.grant(self.package())
        host = LifecycleHost(self.root)
        with patch.object(host.runtime, "_start_process", return_value=None) as launch:
            host.dispatch("startup_items")
            launch.assert_called_once()
            self.assertTrue(launch.call_args.kwargs["admin"])
            self.assertIn("--component-elevated", launch.call_args.args[3].value("HWM_ELEVATE_ARGUMENTS"))
            launch.call_args.args[4].cleanup()
        host.close()

    @unittest.skipUnless(sys.platform == "win32", "Windows events")
    def test_session_shutdown(self):
        import runtime as events
        self.worker()
        name = "Local\\hwm-test-" + uuid.uuid4().hex
        code = """
import sys, runtime
from pathlib import Path
from main import wait_for_process_exit
from dashboard.components.lifecycle import run_host
runtime.SHUTDOWN_EVENTS["component_lifecycle"] = sys.argv[2]
run_host(Path(sys.argv[1]), int(sys.argv[3]), False, wait_for_process_exit)
"""
        with patch.dict(events.SHUTDOWN_EVENTS, component_lifecycle=name):
            process = subprocess.Popen([sys.executable, "-c", code, str(self.root), name, str(os.getpid())])
            try:
                trace = self.directory / "trace.txt"
                deadline = time.monotonic() + 8
                while not trace.exists() and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(trace.exists())
                events.request_shutdown("component_lifecycle")
                self.assertEqual(process.wait(timeout=9), 0)
                self.assertEqual([r.split()[1] for r in trace.read_text().splitlines()],
                                 ["startup_items", "shutdown_items", "shutdown"])
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()

    def test_shared_worker(self):
        self.worker()
        with patch.object(runtime, "_SESSION", uuid.uuid4().hex):
            owner = LifecycleHost(self.root)
            owner.dispatch("startup_items")
            peer = LifecycleHost(self.root)
            QTimer.singleShot(150, peer.shutdown)
            self.app.exec()
            owner.close()
        trace = (self.directory / "trace.txt").read_text().splitlines()
        self.assertEqual(len({row.split()[0] for row in trace}), 1)
        self.assertEqual([row.split()[1] for row in trace], ["startup_items", "shutdown_items", "shutdown"])
        self.assertIn("shutdown_items test ok", (self.data / "logs/component_runtime.log").read_text())


if __name__ == "__main__":
    unittest.main()
