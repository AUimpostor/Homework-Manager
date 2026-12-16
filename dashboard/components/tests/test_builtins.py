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

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from dashboard.components import packages


class BuiltinTests(unittest.TestCase):
    def test_policy(self):
        registry = packages.builtin_registry()
        for key, policy in registry.items():
            self.assertEqual(packages.builtin_enabled({}, key), policy["default_enabled"])
            self.assertTrue(packages.builtin_enabled({"builtin_components": {key: True}}, key))
            self.assertEqual(packages.builtin_enabled({"builtin_components": {key: False}}, key),
                             policy["required"])
            self.assertEqual(packages.builtin_enabled({"builtin_components": {key: "false"}}, key),
                             policy["default_enabled"])

    def test_reserved_ids_and_policy(self):
        for key in packages.builtin_registry():
            with self.assertRaises(ValueError):
                packages.parse_component_manifest({"id": key, "name": "demo"})
        with self.assertRaises(ValueError):
            packages.parse_component_manifest({"id": "demo", "name": "demo", "required": True})

    def test_preview_has_its_own_optional_component(self):
        components = packages.builtin_packages()
        preview = components["hwm_preview"]
        self.assertFalse(preview.required)
        self.assertTrue(packages.builtin_enabled({}, preview.id))
        self.assertEqual(preview.home_cards[0]["component"], "assignment_preview")
        self.assertFalse(any(
            card.get("component") == "assignment_preview"
            for key, component in components.items() if key != preview.id
            for card in component.home_cards
        ))

    def test_disabled_preview_is_removed_from_home(self):
        from dashboard.window import Dashboard

        components = packages.builtin_packages()
        active = set(components)
        active.remove("hwm_preview")
        dashboard = SimpleNamespace(
            _builtin_packages=components,
            _active_component_ids=active,
            _builtin_page_registrations={},
            _page_registry={},
        )
        Dashboard._filter_builtin_pages(dashboard)
        self.assertFalse(any(card.get("component") == "assignment_preview"
                             for card in dashboard._home_card_specs))
        active.add("hwm_preview")
        Dashboard._filter_builtin_pages(dashboard)
        self.assertTrue(any(card.get("component") == "assignment_preview"
                            for card in dashboard._home_card_specs))

    def test_disabling_preview_saves_state_and_closes_window(self):
        from dashboard.window import Dashboard

        components = packages.builtin_packages()
        active = set(components)
        dashboard = SimpleNamespace(
            _builtin_packages=components,
            _active_component_ids=active,
            _current_view=lambda: ("home",),
            _page_history=[],
            _home_initialized=False,
            _scale=1,
            _filter_builtin_pages=lambda: None,
            _refresh_home_features=lambda: None,
            _apply_scale=lambda scale: None,
        )
        config = {"builtin_components": {"hwm_push": False}}
        with patch("dashboard.window.load_config", return_value=config), \
             patch("dashboard.window.save_config") as save, \
             patch("dashboard.window.request_shutdown") as shutdown:
            Dashboard._set_builtin_enabled(dashboard, "hwm_preview", False)
        self.assertNotIn("hwm_preview", active)
        self.assertEqual(config["builtin_components"], {"hwm_push": False, "hwm_preview": False})
        save.assert_called_once()
        shutdown.assert_called_once_with("assignment_preview")

    def test_embedded_packages_match_source(self):
        root = packages._BUILTIN_ROOT
        documents = {path.relative_to(root).as_posix(): path.read_text(encoding="utf-8-sig")
                     for key in packages.builtin_registry() for path in (root / key).rglob("*.json")}
        documents["registry.json"] = (root / "registry.json").read_text(encoding="utf-8-sig")
        source = packages.builtin_packages()
        with patch.object(packages.sys, "frozen", True, create=True), patch.dict(
            "sys.modules", {"_hwm_builtin_components": SimpleNamespace(DOCUMENTS=documents)}
        ):
            for key, package in source.items():
                self.assertTrue(package.builtin)
                self.assertEqual(packages._read_package(root / key, builtin=True), package)
