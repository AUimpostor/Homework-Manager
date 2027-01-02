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

"""发布与接收同一种签名更新清单"""

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import urllib.request
import zipfile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from packaging.version import Version, InvalidVersion

from appInfo import APP_ID, APP_NAME, APP_VERSION, resource_dir
from updater.engine import BASELINE, encode, safe_name

MAIN = APP_NAME + ".exe"
PROGRAM = (MAIN, "Uninstall.exe", "Updater.exe", "_internal")
ARCHIVE = "homework-manager-win64.zip"
MANIFEST = "update.json"
LIMIT = 2 * 1024**3


def newer(tag):
    try:
        return Version(tag) > Version(APP_VERSION)
    except (InvalidVersion, TypeError):
        return False


def digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            checksum.update(chunk)
    return checksum.hexdigest()


def publish(folder, key, schema_version):
    archive = folder.parent / ARCHIVE
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as output:
        for path in sorted(folder.rglob("*")):
            relative = path.relative_to(folder)
            if path.is_file() and relative.parts[0] in PROGRAM:
                output.write(path, relative.as_posix())
    info = {"app": APP_ID, "version": APP_VERSION, "minimum": BASELINE,
            "schema_version": schema_version, "archive": ARCHIVE,
            "size": archive.stat().st_size, "sha256": digest(archive)}
    info["signature"] = key.sign(encode(info).encode()).hex()
    (folder.parent / MANIFEST).write_text(encode(info), encoding="utf-8")


def verify(info, public_key, tag):
    info = dict(info)
    try:
        signature = bytes.fromhex(info.pop("signature"))
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature, encode(info).encode())
    except (InvalidSignature, KeyError, TypeError, ValueError) as error:
        raise ValueError("更新清单签名无效") from error
    if (info["app"] != APP_ID or info["version"] != tag or not newer(tag)
            or Version(info["minimum"]) > Version(APP_VERSION)
            or info["archive"] != ARCHIVE or not 0 < info["size"] <= LIMIT):
        raise ValueError("此更新包不适用于当前版本")
    return info


def extract(archive, folder, *, preview=False):
    seen = set()
    total = 0
    with zipfile.ZipFile(archive) as package:
        for entry in package.infolist():
            name = safe_name(entry.filename)
            total += entry.file_size
            if (name.casefold() in seen or len(seen) >= 30000 or total > LIMIT
                    or stat.S_ISLNK(entry.external_attr >> 16)
                    or not (name in PROGRAM[:3] or name.startswith("_internal/"))):
                raise ValueError(f"更新包文件无效 {name}")
            seen.add(name.casefold())
            if preview and name != "Updater.exe":
                continue
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with package.open(entry) as source, path.open("xb") as target:
                shutil.copyfileobj(source, target)
    if (not all(name.casefold() in seen for name in PROGRAM[:3])
            or not any(name.startswith("_internal/") for name in seen)):
        raise ValueError("更新包缺少程序文件")


def fetch(url, limit, stream=None, progress=None):
    if not url.startswith("https://github.com/"):
        raise ValueError("更新资源地址无效")
    with urllib.request.urlopen(url, timeout=30) as response:
        if not response.url.startswith("https://"):
            raise ValueError("更新下载连接不安全")
        if stream is None:
            raw = response.read(limit + 1)
            if len(raw) > limit:
                raise ValueError("更新清单过大")
            return json.loads(raw)
        size = 0
        while chunk := response.read(512 * 1024):
            size += len(chunk)
            if size > limit:
                raise ValueError("更新包超过声明的大小")
            stream.write(chunk)
            progress(f"正在下载更新包 {size * 100 // limit}%")
        if size != limit:
            raise ValueError("更新包下载不完整")


def launch(args, **kwargs):
    return subprocess.Popen(args, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                            env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}, **kwargs)


def prepare(root, tag, assets, progress):
    public = resource_dir() / "update.pub"
    if not public.is_file():
        raise ValueError("当前构建未配置更新公钥")
    info = verify(fetch(assets[MANIFEST], 65536), public.read_bytes(), tag)
    job = Path(tempfile.mkdtemp(prefix=".hwm-update-", dir=root))
    try:
        archive = job / ARCHIVE
        with archive.open("xb") as output:
            fetch(assets[ARCHIVE], info["size"], output, progress)
        progress("正在校验并解压更新包")
        if digest(archive) != info["sha256"]:
            raise ValueError("更新包完整性校验失败")
        extract(archive, job, preview=True)
        helper = job / "Updater.exe"
        progress("正在检查迁移影响")
        process = launch([helper, "--preview"], stdout=subprocess.PIPE)
        try:
            result = json.loads(process.communicate(timeout=120)[0])
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise ValueError("迁移检查超时") from None
        if "error" in result:
            raise ValueError(result["error"])
        if (process.returncode or result["version"] != tag
                or result["schema"] != info["schema_version"]):
            raise ValueError("升级程序与清单不匹配")
        check = result["report"]
        if not isinstance(check["changes"], int) or not isinstance(check["impacts"], list):
            raise ValueError("升级程序返回的迁移摘要无效")
        return job, result["report"], info["sha256"], digest(helper)
    except Exception:
        shutil.rmtree(job, ignore_errors=True)
        raise
