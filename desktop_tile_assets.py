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

import ctypes
import json
import os
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import NamedTuple

from PySide6.QtCore import QFileInfo
from PySide6.QtGui import QImage


class ApplicationIcon(NamedTuple):
    path: Path
    image: QImage


def _extract_icon(path, index, pixels):
    if os.name != "nt" or not path.is_file():
        return None
    handle = ctypes.c_void_p()
    try:
        side = min(256, pixels)
        count = ctypes.windll.user32.PrivateExtractIconsW(
            str(path), ctypes.c_int(index), side, side, ctypes.byref(handle), None, 1, 0)
        if count == 1 and handle.value:
            image = QImage.fromHICON(handle.value)
            if not image.isNull():
                return ApplicationIcon(path, image)
    except (AttributeError, OSError, OverflowError):
        pass
    finally:
        if handle.value:
            ctypes.windll.user32.DestroyIcon(handle)
    return None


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


def _shortcut_details(path):
    if os.name != "nt":
        return {}
    script = r'''[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
$s = New-Object -ComObject Shell.Application
$file = Get-Item -LiteralPath $env:HWM_TILE_PATH -Force
$p = $s.Namespace($file.DirectoryName).ParseName($file.Name)
$target = [string]$p.ExtendedProperty('System.Link.TargetParsingPath')
$details = @{}
$id = $p.ExtendedProperty('System.AppUserModel.ID')
if ($target -match '^(?:shell:AppsFolder\\)?([^\\/:!]+![^\\/:!]+)$') {
  $id = $Matches[1]
}
if ($id -and $id.Contains('!')) {
  $parts = $id.Split('!', 2)
  $pkg = Get-AppxPackage | Where-Object { $_.PackageFamilyName -eq $parts[0] } | Select-Object -First 1
  if ($pkg) { $details.path = $pkg.InstallLocation; $details.id = $parts[1] }
} else {
  $details.target = $target
  $details.icon = (New-Object -ComObject WScript.Shell).CreateShortcut($file.FullName).IconLocation
}
$details | ConvertTo-Json -Compress'''
    env = os.environ.copy()
    env["HWM_TILE_PATH"] = str(path)
    try:
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                                env=env, capture_output=True, timeout=3, creationflags=subprocess.CREATE_NO_WINDOW)
        data = json.loads(result.stdout.decode("utf-8-sig"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return {}


def resolve_tile_assets(path, pixels):
    """Prefer tile artwork, then a centered application icon, then Shell fallback."""
    path = Path(path)
    source = None
    index = 0
    if path.suffix.lower() == ".lnk":
        details = _shortcut_details(path)
        if details.get("path") and details.get("id"):
            result = _manifest(Path(details["path"]) / "AppxManifest.xml", details["id"], pixels)
            if result:
                return result
        location, _, number = (details.get("icon") or "").rpartition(",")
        candidate = Path(os.path.expandvars(location.strip('"')))
        if candidate.is_absolute() and candidate.suffix.lower() in (".ico", ".exe", ".dll"):
            source = candidate
            if candidate.suffix.lower() != ".ico" and re.fullmatch(r"-?\d{1,10}", number.strip()):
                index = int(number)
        target = QFileInfo(str(path)).symLinkTarget() or details.get("target")
        if target and Path(target).suffix.lower() == ".exe":
            path = Path(target)
    if path.suffix.lower() == ".exe":
        artwork = _manifest(path.with_name(path.stem + ".VisualElementsManifest.xml"), None, pixels)
        if artwork:
            return artwork
    if source:
        icon = _extract_icon(source, index, pixels)
        if icon:
            return icon
    if path.suffix.lower() == ".exe" and path.is_file():
        if path != source or index:
            icon = _extract_icon(path, 0, pixels)
            if icon:
                return icon
        return path
    return None
