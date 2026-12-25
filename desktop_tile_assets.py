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

"""Resolve optional Windows Start tile artwork for a pinned shortcut."""

import json
import os
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

from PySide6.QtCore import QFileInfo


def _asset(root, value, pixels):
    if not value or value.lower().startswith("ms-resource:"):
        return None
    root = root.resolve()
    candidate = (root / value.replace("\\", "/")).resolve()
    if not candidate.is_relative_to(root):
        return None
    variants = [candidate] if candidate.is_file() else []
    if candidate.parent.is_dir():
        variants += list(candidate.parent.glob(candidate.stem + ".*" + candidate.suffix))
    variants = [p for p in variants if p.is_file() and p.resolve().is_relative_to(root)]
    if not variants:
        return None

    def rank(path):
        name = path.name.lower()
        target = re.search(r"targetsize-(\d+)", name)
        scale = re.search(r"scale-(\d+)", name)
        size = int(target.group(1)) if target else round(150 * int(scale.group(1)) / 100) if scale else 150
        return ("contrast-" in name, "altform-unplated" in name, abs(size - pixels), size < pixels)

    return str(min(variants, key=rank))


def _visual(root, element, pixels):
    attrs = {key.rsplit("}", 1)[-1].lower(): value for key, value in element.attrib.items()}
    image = None
    for key in ("square150x150logo", "square70x70logo", "square44x44logo", "logo"):
        image = _asset(root, attrs.get(key), pixels)
        if image:
            break
    if not image:
        return None
    return image, attrs.get("backgroundcolor", ""), attrs.get("foregroundtext", "")


def _manifest(path, app_id, pixels):
    try:
        root = ET.parse(path).getroot()
        if app_id:
            for app in root.iter():
                if app.tag.rsplit("}", 1)[-1] == "Application" and app.get("Id", "").lower() == app_id.lower():
                    for element in app.iter():
                        if element.tag.rsplit("}", 1)[-1] == "VisualElements":
                            return _visual(path.parent, element, pixels)
            return None
        for element in root.iter():
            if element.tag.rsplit("}", 1)[-1] == "VisualElements":
                return _visual(path.parent, element, pixels)
    except (OSError, ET.ParseError, ValueError):
        pass
    return None


def _packaged_shortcut(path):
    if os.name != "nt":
        return None
    script = r'''[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
$s = New-Object -ComObject Shell.Application
$p = $s.Namespace((Split-Path -LiteralPath $env:HWM_TILE_PATH)).ParseName((Split-Path -Leaf -LiteralPath $env:HWM_TILE_PATH))
$id = $p.ExtendedProperty('System.AppUserModel.ID')
if ($id -and $id.Contains('!')) {
  $parts = $id.Split('!', 2)
  $pkg = Get-AppxPackage | Where-Object { $_.PackageFamilyName -eq $parts[0] } | Select-Object -First 1
  if ($pkg) { @{ path = $pkg.InstallLocation; id = $parts[1] } | ConvertTo-Json -Compress }
}'''
    env = os.environ.copy()
    env["HWM_TILE_PATH"] = str(path)
    try:
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                                env=env, capture_output=True, timeout=3, creationflags=subprocess.CREATE_NO_WINDOW)
        data = json.loads(result.stdout.decode("utf-8-sig"))
        if isinstance(data, dict) and data.get("path") and data.get("id"):
            return Path(data["path"]), data["id"]
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def resolve_tile_assets(path, pixels):
    """Return image path, background and text color, or None for Shell fallback."""
    path = Path(path)
    if path.suffix.lower() == ".lnk":
        package = _packaged_shortcut(path)
        if package:
            result = _manifest(package[0] / "AppxManifest.xml", package[1], pixels)
            if result:
                return result
        target = QFileInfo(str(path)).symLinkTarget()
        if target:
            path = Path(target)
    if path.suffix.lower() == ".exe":
        return _manifest(path.with_name(path.stem + ".VisualElementsManifest.xml"), None, pixels)
    return None
