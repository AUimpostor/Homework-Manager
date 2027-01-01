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
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from dashboard.components.packages import discover_components

ROOT = Path(__file__).resolve().parents[3]
SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20"><rect width="20" height="20" fill="#fff"/></svg>'
ICO = (ROOT / "icon.ico").read_bytes()


def package_files():
    manifest = {
        "id": "demo",
        "name": "Demo",
        "icon": "icon.svg",
        "permissions": ["worker"],
    }
    return {
        "pack.json": json.dumps(manifest),
        "assets/icon/icon.svg": SVG,
        "assets/icon/icon.ico": ICO,
        "components/data.json": json.dumps({"data": {"cards": [{"id": "a", "name": "A"}]}}),
        "components/pages/main.json": json.dumps({
            "title": "Main",
            "entries": [{
                "type": "list",
                "data_key": "cards",
                "schema": {
                    "key": "id",
                    "item": {"title": "name"},
                    "icon": "icon.ico",
                    "add_icon": "icon.svg",
                },
            }],
        }),
        "components/home_cards/0.json": json.dumps({
            "page": "demo:main",
            "title": "Demo",
            "description": "Demo card",
        }),
    }


class IconAssetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.directory = self.root / "components"
        self.directory.mkdir()

    def fresh_directory(self, name):
        self.directory = self.root / name
        self.directory.mkdir()

    def write_folder(self, files, name="demo"):
        folder = self.directory / name
        for relative, content in files.items():
            path = folder / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                path.write_bytes(content)
            else:
                path.write_text(content, encoding="utf-8")
        return folder

    def write_zip(self, files, name="demo"):
        archive = self.directory / f"{name}.zip"
        with ZipFile(archive, "w") as output:
            for relative, content in files.items():
                output.writestr(relative, content)
        return archive

    def discover(self):
        packages = list(discover_components(self.directory))
        self.assertEqual(len(packages), 1)
        return packages[0]

    def assert_resolved(self, package):
        self.assertEqual(package.error, "")
        self.assertEqual(package.icon, {"svg": SVG})
        entries = package.pages[0]["entries"]
        self.assertEqual(entries[0]["schema"]["icon"], {"ico": ICO})
        self.assertEqual(entries[0]["schema"]["add_icon"], {"svg": SVG})

    def test_folder_icon_assets(self):
        self.write_folder(package_files())
        self.assert_resolved(self.discover())

    def test_zip_icon_assets(self):
        self.write_zip(package_files())
        self.assert_resolved(self.discover())

    def test_shared_icons_and_dynamic_records(self):
        files = package_files()
        files["pack.json"] = json.dumps({"id": "demo", "name": "Demo", "icon": "shared:other.ico"})
        page = json.loads(files["components/pages/main.json"])
        schema = page["entries"][0]["schema"]
        schema.update(icon={"glyph_field": "icon"}, add_icon="hwm:icon-line.svg")
        files["components/pages/main.json"] = json.dumps(page)
        self.write_folder(files)
        self.write_zip({"pack.json": json.dumps({"id": "shared", "name": "Shared"}),
                        "assets/icon/other.ico": ICO}, name="zipped")
        demo, shared = discover_components(self.directory)
        self.assertFalse(demo.error or shared.error, (demo.error, shared.error))
        self.assertEqual(demo.icon, {"ico": ICO})
        schema = demo.pages[0]["entries"][0]["schema"]
        self.assertIn("svg", schema["add_icon"])
        icon = schema["icon"]
        self.assertEqual(icon({"icon": "e713"}), "\uE713")
        self.assertEqual(icon({"icon": "icon.svg"}), {"svg": SVG})
        self.assertEqual(icon({"icon": "shared:other.ico"}), demo.icon)
        for value in ("missing:icon.svg", "absent.ico", "../icon.svg", "\uE713"):
            self.assertEqual(icon({"icon": value}), "\uE9CE")

    def test_rejects_unsafe_icon_assets(self):
        cases = [
            {"assets/icon/icon.svg": SVG.replace("<rect", "<script>x</script><rect")},
            {"assets/icon/icon.svg": SVG.replace("<rect", '<rect onclick="x"')},
            {"assets/icon/icon.ico": b"not an icon"},
            {"assets/icon/icon.svg": "<svg>" + "a" * (256 * 1024 + 1) + "</svg>"},
        ]
        for index, override in enumerate(cases):
            self.fresh_directory(f"unsafe{index}")
            files = package_files()
            files.update(override)
            self.write_folder(files)
            package = self.discover()
            self.assertTrue(package.error, f"case {index} should fail")

    def test_rejects_invalid_icon_paths(self):
        paths = ["\uE713", {"glyph": "E713"}, {"file": "assets/icon/icon.svg"}, "hwm:../icon.svg", "icon.png", "../icon.svg", "components/icon.svg", "assets/missing.svg", "assets/icon/icon.png"]
        for index, icon_path in enumerate(paths):
            self.fresh_directory(f"paths{index}")
            files = package_files()
            files["assets/icon/icon.png"] = "png"
            manifest = json.loads(files["pack.json"])
            manifest["icon"] = icon_path
            files["pack.json"] = json.dumps(manifest)
            self.write_folder(files)
            package = self.discover()
            self.assertTrue(package.error, f"{icon_path} should fail")

    def test_rejects_invalid_schema_icon(self):
        files = package_files()
        page = json.loads(files["components/pages/main.json"])
        page["entries"][0]["schema"]["icon"] = {"file": "../escape.svg"}
        files["components/pages/main.json"] = json.dumps(page)
        self.write_folder(files)
        self.assertTrue(self.discover().error)

    def test_example_component_icons(self):
        packages = {package.id: package for package in discover_components(ROOT / "components")}
        package = packages["components_example"]
        self.assertEqual(package.error, "")
        self.assertEqual(package.icon, "\uE74C")
        cards = next(page for page in package.pages if page["id"] == "components_example:cards")
        icon = cards["entries"][1]["schema"]["icon"]
        self.assertIn("svg", icon["enabled"])
        self.assertEqual(icon["disabled"], "\uE711")


if __name__ == "__main__":
    unittest.main()
