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

import runpy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from dashboard.components import packages


class BuiltinTests(unittest.TestCase):
    def test_single_required_package(self):
        components = packages.builtin_packages()
        self.assertEqual(list(components), ["hwm"])
        core = components["hwm"]
        self.assertTrue(core.required)
        self.assertEqual(
            [card.get("page") or card["component"] for card in core.home_cards],
            ["hwm:settings/display", "hwm:push/schedule", "assignment_preview", "desktop",
             "hwm:assignment/subject_list", "hwm:data/overview", "hwm:app/about"],
        )

    def test_reserved_ids_and_policy(self):
        for key in packages._RESERVED_IDS:
            with self.assertRaises(ValueError):
                packages.parse_component_manifest({"id": key, "name": "demo"})
        with self.assertRaises(ValueError):
            packages.parse_component_manifest({"id": "demo", "name": "demo", "required": True})

    def test_embedded_packages_match_source(self):
        from build import embed_builtin_components
        with tempfile.TemporaryDirectory() as directory:
            embed_builtin_components(Path(directory))
            documents = runpy.run_path(str(Path(directory) / "_hwm_builtin_components.py"))["DOCUMENTS"]
        source = packages.builtin_packages()
        with patch.object(packages.sys, "frozen", True, create=True), patch.dict(
            "sys.modules", {"_hwm_builtin_components": SimpleNamespace(DOCUMENTS=documents)}
        ):
            embedded = packages._read_builtin_packages()
            self.assertEqual(embedded, source)
            for package in embedded.values():
                self.assertTrue(package.builtin)
