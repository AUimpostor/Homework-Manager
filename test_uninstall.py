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

import shutil
import uuid
import unittest
from pathlib import Path
from unittest.mock import patch, call

import uninstall
import winreg


class UninstallTests(unittest.TestCase):
    def test_registration_removes_only_matching_startup(self):
        directory = Path(r'C:\Apps\Homework Manager')
        command = '"' + str(directory / 'Homework Manager.exe') + '" --autostart'
        with patch.object(winreg, 'DeleteKey') as delete_key, patch.object(
            winreg, 'OpenKey'
        ), patch.object(winreg, 'QueryValueEx', return_value=(command, winreg.REG_SZ)), patch.object(
            winreg, 'DeleteValue'
        ) as delete_value, patch.object(Path, 'unlink'):
            self.assertEqual(uninstall.remove_registration(directory), [])
            delete_value.assert_called_once()
            self.assertEqual(delete_key.call_count, 6)
        with patch.object(winreg, 'DeleteKey'), patch.object(winreg, 'OpenKey'), patch.object(
            winreg, 'QueryValueEx', return_value=('other.exe --autostart', winreg.REG_SZ)
        ), patch.object(winreg, 'DeleteValue') as delete_value, patch.object(Path, 'unlink'):
            self.assertEqual(uninstall.remove_registration(directory), [])
            delete_value.assert_not_called()

    def test_startup_command_uses_install_location(self):
        directory = Path(r'C:\Apps\Homework Manager')
        target = str(directory / 'Homework Manager.exe')
        self.assertTrue(uninstall.startup_command_matches('  "' + target.upper() + '"   --AUTOSTART ', directory))
        self.assertFalse(uninstall.startup_command_matches('"C:\\Other\\Homework Manager.exe" --autostart', directory))
        self.assertFalse(uninstall.startup_command_matches('"' + target + '" --autostart extra', directory))

    def test_shutdown_main_before_components(self):
        with patch.object(uninstall, 'request_application_shutdown') as request, patch.object(
            uninstall, 'wait_for_application_shutdown', return_value=True
        ) as wait:
            self.assertTrue(uninstall.shutdown_application())
        main = (uninstall.MAIN_CONTROL_EVENTS['exit'],)
        components = tuple(uninstall.SHUTDOWN_EVENTS.values())
        self.assertEqual(request.call_args_list, [call(main), call(components)])
        self.assertEqual(wait.call_args_list, [call(events=main), call(events=components)])

    def test_shutdown_stops_when_main_does_not_exit(self):
        with patch.object(uninstall, 'request_application_shutdown') as request, patch.object(
            uninstall, 'wait_for_application_shutdown', return_value=False
        ):
            self.assertFalse(uninstall.shutdown_application())
            self.assertEqual(request.call_count, 1)

    def test_shutdown_events_follow_runtime(self):
        self.assertEqual(
            set(uninstall.APPLICATION_EVENTS),
            {uninstall.MAIN_CONTROL_EVENTS["exit"], *uninstall.SHUTDOWN_EVENTS.values()},
        )

    def test_temporary_cleanup_preserves_unrelated_files(self):
        root = Path(__file__).parent / ("tmp-uninstall-" + uuid.uuid4().hex)
        root.mkdir()
        try:
            directory = root / "HomeworkManager" / "export-notifications"
            directory.mkdir(parents=True)
            token = directory / ("a" * 32 + ".json")
            other = directory / "other.json"
            splash = root / "homework-manager-splash.png"
            for path in (token, other, splash):
                path.write_text("test", encoding="utf-8")
            with patch.object(uninstall, "_export_location_directory", return_value=directory):
                self.assertEqual(uninstall.remove_temporary_files(), [])
            self.assertFalse(token.exists())
            self.assertFalse(splash.exists())
            self.assertTrue(other.exists())
        finally:
            shutil.rmtree(root)


if __name__ == "__main__":
    unittest.main()
