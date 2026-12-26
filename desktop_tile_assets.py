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
import hashlib
import json
import os
import re
import struct
import subprocess
import uuid
from ctypes import wintypes
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import NamedTuple

from PySide6.QtCore import QFileInfo, QIODevice, QSaveFile, Qt
from PySide6.QtGui import QImage

from dashboard.resources import file_stamp


def registered_applications():
    script = r'''[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
$ErrorActionPreference = 'Stop'
$folder = (New-Object -ComObject Shell.Application).Namespace('shell:AppsFolder')
$apps = @($folder.Items() | Select-Object Name, Path)
ConvertTo-Json -InputObject $apps -Compress'''
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                            capture_output=True, check=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
    return {app["Path"]: app["Name"] for app in json.loads(result.stdout.decode("utf-8-sig"))
            if app.get("Path") and app.get("Name")}


def application_property_target(identifier):
    """Find a filesystem target for an AppsFolder entry, or identify a packaged app."""
    script = r'''[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
$ErrorActionPreference = 'Stop'
$id = $env:HWM_APPLICATION_ID
$shell = New-Object -ComObject Shell.Application
$folder = $shell.Namespace('shell:AppsFolder')
$item = $folder.ParseName($id)
if (-not $item) { $item = $folder.Items() | Where-Object { $_.Path -eq $id } | Select-Object -First 1 }
if ($null -eq $item) { throw 'Application not found' }
$family = [string]$item.ExtendedProperty('System.AppUserModel.PackageFamilyName')
if ($family) {
    @{ path = ''; packaged = $true } | ConvertTo-Json -Compress
    exit
}
$target = [string]$item.ExtendedProperty('System.Link.TargetParsingPath')
foreach ($candidate in @($target, $id)) {
    $filePath = [Environment]::ExpandEnvironmentVariables($candidate)
    if ([IO.File]::Exists($filePath)) {
        @{ path = $filePath; packaged = $false } | ConvertTo-Json -Compress
        exit
    }
}
$roots = @([Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('CommonPrograms'))
foreach ($root in $roots) {
    if (-not $root -or -not (Test-Path -LiteralPath $root)) { continue }
    foreach ($file in (Get-ChildItem -LiteralPath $root -File -Recurse -ErrorAction SilentlyContinue)) {
        if ($file.Extension -notin '.lnk', '.url') { continue }
        try {
            $link = $shell.Namespace($file.DirectoryName).ParseName($file.Name)
            $linkId = [string]$link.ExtendedProperty('System.AppUserModel.ID')
            $linkTarget = [string]$link.ExtendedProperty('System.Link.TargetParsingPath')
            if ($file.Extension -eq '.url') {
                $linkTarget = [string]$link.ExtendedProperty('System.Link.TargetUrl')
            }
        } catch { continue }
        if ($linkId -eq $id -or ($linkTarget -and -not $linkId -and $linkTarget -in $id, $target)) {
            @{ path = $file.FullName; packaged = $false } | ConvertTo-Json -Compress
            exit
        }
    }
}
@{ path = ''; packaged = $id.Contains('!') } | ConvertTo-Json -Compress'''
    env = os.environ.copy()
    env["HWM_APPLICATION_ID"] = identifier
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                            env=env, capture_output=True, check=True, timeout=20,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    return json.loads(result.stdout.decode("utf-8-sig"))


class _ShellFileInfo(ctypes.Structure):
    _fields_ = [("icon", ctypes.c_void_p), ("index", ctypes.c_int), ("attributes", ctypes.c_uint),
                ("name", ctypes.c_wchar * 260), ("type_name", ctypes.c_wchar * 80)]


def _shell_image(target, pixels):
    # Request an exact canvas: Windows can use different artwork for each size.
    iid = uuid.UUID("bcc18b79-ba16-442f-80c4-8a59c30c463b").bytes_le
    factory = ctypes.c_void_p()
    bitmap = ctypes.c_void_p()
    if ctypes.windll.shell32.SHCreateItemFromParsingName(target, None, iid, ctypes.byref(factory)) < 0:
        return QImage()
    table = ctypes.cast(factory, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])
    try:
        get_image = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.SIZE,
                                       ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p))(table[3])
        if get_image(factory, wintypes.SIZE(pixels, pixels), 4, ctypes.byref(bitmap)) < 0 or not bitmap:
            return QImage()
        # Qt's fromHBITMAP discards alpha. Read a top-down 32-bit DIB directly.
        gdi = ctypes.windll.gdi32
        metadata = ctypes.create_string_buffer(32)
        if not gdi.GetObjectW(bitmap, len(metadata), metadata):
            return QImage()
        width, height = struct.unpack_from("<ii", metadata, 4)
        header = struct.pack("<IiiHH6I", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        image = QImage(width, height, QImage.Format.Format_ARGB32)
        create_dc = ctypes.WINFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p)(("CreateCompatibleDC", gdi))
        dc = ctypes.c_void_p(create_dc(None))
        if not dc or image.isNull():
            if dc:
                gdi.DeleteDC(dc)
            return QImage()
        try:
            bits = ctypes.c_char.from_buffer(image.bits())
            if gdi.GetDIBits(dc, bitmap, 0, height, ctypes.byref(bits), header, 0) != height:
                return QImage()
            # The DIB contains straight alpha. Premultiply once before filtering.
            return image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        finally:
            gdi.DeleteDC(dc)
    finally:
        if bitmap:
            ctypes.windll.gdi32.DeleteObject(bitmap)
        release(factory)


def _icon_sample(image):
    # Compare the visible artwork, including padding, at a common resolution.
    sample = image.scaled(16, 16, Qt.AspectRatioMode.IgnoreAspectRatio,
                          Qt.TransformationMode.SmoothTransformation)
    return bytes(sample.constBits())


def _sample_difference(first, second):
    return sum(abs(a - b) for a, b in zip(first, second)) / len(first)


def _tile_application_image(target, pixels):
    # The extra-large Shell icon is a reference for the intended icon layout.
    # Jumbo entries can be a small icon centered on an otherwise empty canvas.
    reference = _shell_image(target, 48)
    if not reference.isNull() and any(bytes(reference.constBits())[3::4]):
        if pixels <= 48:
            return reference
        large = _shell_image(target, pixels)
        if not large.isNull() and any(bytes(large.constBits())[3::4]):
            small_sample = _icon_sample(reference)
            large_sample = _icon_sample(large)
            if _sample_difference(small_sample, large_sample) <= 24:
                return large
            # When one size is a placeholder, use the independent HICON as a tie-breaker.
            native = _small_application_image(target)
            if not native.isNull():
                expected = _icon_sample(native.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied))
                if _sample_difference(expected, large_sample) < _sample_difference(expected, small_sample):
                    return large
        return reference
    return QImage()


def application_image(target, pixels=256):
    ole = ctypes.windll.ole32
    initialized = ole.CoInitializeEx(None, 2) >= 0
    try:
        if pixels:
            for _ in range(2):
                try:
                    image = _tile_application_image(target, pixels)
                    if not image.isNull():
                        return image
                except OSError:
                    continue
            return QImage()
        return _small_application_image(target)
    finally:
        if initialized:
            ole.CoUninitialize()


def _small_application_image(target):
    # Virtual AppsFolder entries have no filesystem icon source.
    shell = ctypes.windll.shell32
    pidl = ctypes.c_void_p()
    info = _ShellFileInfo()
    try:
        if shell.SHParseDisplayName(target, None, ctypes.byref(pidl), 0, None) == 0:
            # SHGFI_PIDL | SHGFI_ICON
            shell.SHGetFileInfoW(pidl, 0, ctypes.byref(info), ctypes.sizeof(info), 0x108)
            if info.icon:
                return QImage.fromHICON(info.icon)
        return QImage()
    finally:
        if info.icon:
            ctypes.windll.user32.DestroyIcon(ctypes.c_void_p(info.icon))
        ctypes.windll.ole32.CoTaskMemFree(pidl)


class ApplicationIcon(NamedTuple):
    path: Path
    image: QImage


class TileArtwork(NamedTuple):
    path: Path
    image: QImage
    background: str
    foreground: str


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


def _folder_icon(path, pixels):
    """Resolve the folder's own icon resource before Qt chooses a display size."""
    if os.name != "nt":
        return None
    ole = ctypes.windll.ole32
    # Tile assets are loaded on worker threads without a Qt event loop.
    if ole.CoInitializeEx(None, 2) < 0:  # COINIT_APARTMENTTHREADED
        return None
    try:
        info = _ShellFileInfo()
        if not ctypes.windll.shell32.SHGetFileInfoW(
                str(path), 0, ctypes.byref(info), ctypes.sizeof(info), 0x1000):  # SHGFI_ICONLOCATION
            return None
        source = Path(os.path.expandvars(info.name))
        if source.is_absolute():
            return _extract_icon(source, info.index, pixels)
    except OSError:
        return None
    finally:
        ole.CoUninitialize()
    return None


def _render_svg_icon(path, pixels):
    path = Path(path)
    if not path.is_file():
        return None
    try:
        from PySide6.QtCore import QByteArray, QRectF, Qt
        from PySide6.QtGui import QPainter
        from PySide6.QtSvg import QSvgRenderer

        renderer = QSvgRenderer(QByteArray(path.read_bytes()))
        if not renderer.isValid():
            return None
        side = max(16, min(256, pixels))
        image = QImage(side, side, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        with QPainter(image) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            view = renderer.viewBoxF()
            if view.width() > 0 and view.height() > 0:
                scale = min(side / view.width(), side / view.height())
                width, height = view.width() * scale, view.height() * scale
                target = QRectF((side - width) / 2, (side - height) / 2, width, height)
            else:
                target = QRectF(0, 0, side, side)
            renderer.render(painter, target)
        if image.isNull():
            return None
        return ApplicationIcon(path, image)
    except (OSError, ValueError):
        return None


def cached_image(cache_dir, path, stamp):
    """Validate both the pinned file and the actual icon or artwork source."""
    if not stamp or not cache_dir:
        return None
    image = QImage(str(cache_dir / cache_name(path)))
    if image.isNull():
        return None
    try:
        meta = json.loads(image.text("hwm"))
        source = Path(meta["source"])
        if (meta["pin"] != list(stamp) or not source.is_absolute()
                or not meta["stamp"] or tuple(meta["stamp"]) != file_stamp(source)):
            return None
        if meta["art"]:
            return TileArtwork(source, image, str(meta["background"]), str(meta["foreground"]))
        return ApplicationIcon(source, image)
    except (KeyError, TypeError, ValueError, OSError):
        return None


def cache_name(path):
    return hashlib.sha256(os.fsencode(os.path.normcase(str(path)))).hexdigest() + ".png"


def save_image(cache_dir, path, stamp, asset):
    if not cache_dir or not stamp or not isinstance(asset, (ApplicationIcon, TileArtwork)):
        return
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        output = QSaveFile(str(cache_dir / cache_name(path)))
        if not output.open(QIODevice.OpenModeFlag.WriteOnly):
            return
        image = QImage(asset.image)
        image.setText("hwm", json.dumps({
            "pin": stamp, "source": str(asset.path), "stamp": file_stamp(asset.path),
            "art": isinstance(asset, TileArtwork),
            "background": getattr(asset, "background", ""),
            "foreground": getattr(asset, "foreground", ""),
        }))
        if image.save(output, "PNG"):
            output.commit()
        else:
            output.cancelWriting()
    except OSError:
        pass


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


def shortcut_batch(paths):
    if os.name != "nt":
        return {}
    script = r'''[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
$s = New-Object -ComObject Shell.Application
$shell = New-Object -ComObject WScript.Shell
$packages = $null
$results = @{}
foreach ($path in (ConvertFrom-Json -InputObject $env:HWM_TILE_PATHS)) {
try {
$file = Get-Item -LiteralPath $path -Force -ErrorAction Stop
$p = $s.Namespace($file.DirectoryName).ParseName($file.Name)
$target = [string]$p.ExtendedProperty('System.Link.TargetParsingPath')
$details = @{}
$id = $p.ExtendedProperty('System.AppUserModel.ID')
if ($target -match '^(?:shell:AppsFolder\\)?([^\\/:!]+![^\\/:!]+)$') {
  $id = $Matches[1]
}
if ($id -and $id.Contains('!')) {
  $parts = $id.Split('!', 2)
  if ($null -eq $packages) {
    $packages = @{}
    Get-AppxPackage | ForEach-Object { $packages[$_.PackageFamilyName] = $_ }
  }
  $pkg = $packages[$parts[0]]
  if ($pkg) { $details.path = $pkg.InstallLocation; $details.id = $parts[1] }
} else {
  $details.target = $target
  $details.icon = $shell.CreateShortcut($file.FullName).IconLocation
}
$results[$path] = $details
} catch { continue }
}
$results | ConvertTo-Json -Depth 3 -Compress'''
    env = os.environ.copy()
    env["HWM_TILE_PATHS"] = json.dumps([str(path) for path in paths], ensure_ascii=False)
    try:
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                                env=env, capture_output=True, timeout=3, creationflags=subprocess.CREATE_NO_WINDOW)
        data = json.loads(result.stdout.decode("utf-8-sig"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return {}


def _shortcut_details(path):
    return shortcut_batch([path]).get(str(path), {})


def resolve_tile_assets(path, pixels, details=None):
    """Prefer tile artwork, then a centered application icon, then Shell fallback."""
    path = Path(path)
    if path.is_dir():
        return _folder_icon(path, pixels)
    if path.suffix.lower() == ".svg":
        icon = _render_svg_icon(path, pixels)
        if icon:
            return icon
    source = None
    index = 0
    if path.suffix.lower() == ".lnk":
        if details is None:
            details = _shortcut_details(path)
        if details.get("path") and details.get("id"):
            result = _manifest(Path(details["path"]) / "AppxManifest.xml", details["id"], pixels)
            if result:
                return result
        icon_value = details.get("icon") or ""
        location, separator, number = icon_value.rpartition(",")
        if not separator:
            location, number = icon_value, ""
        candidate = Path(os.path.expandvars(location.strip('"')))
        if candidate.is_absolute() and candidate.suffix.lower() in (".ico", ".exe", ".dll", ".svg"):
            source = candidate
            if candidate.suffix.lower() not in (".ico", ".svg") and re.fullmatch(r"-?\d{1,10}", number.strip()):
                index = int(number)
        target = QFileInfo(str(path)).symLinkTarget() or details.get("target")
        if target and Path(target).suffix.lower() == ".exe":
            path = Path(target)
        elif target and not source and Path(target).suffix.lower() == ".svg":
            source = Path(target)
    if path.suffix.lower() == ".exe":
        artwork = _manifest(path.with_name(path.stem + ".VisualElementsManifest.xml"), None, pixels)
        if artwork:
            return artwork
    if source:
        if source.suffix.lower() == ".svg":
            icon = _render_svg_icon(source, pixels)
        else:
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
