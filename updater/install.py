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

"""在安装目录内准备副本，按固定清单切换并保留可恢复的原件"""

import ctypes
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import time

from appInfo import APP_VERSION, resource_dir
from config import read_json_file
from runtime import request_main_action, request_shutdown, show_windows_notification
from uninstall_shared import SHUTDOWN_EVENTS
from updater.engine import load_rules, Migration, schema, stamp
from updater.packages import ARCHIVE, MAIN, PROGRAM, digest, extract, launch

PENDING = ".hwm-pending"
MANAGED = (*PROGRAM, "data")
LOCK = r"Local\HomeworkManagerUpgrade"
MAIN_MUTEX = r"Local\HomeworkManagerMainInstance"


def exists(name, event=False):
    api = ctypes.windll.kernel32
    function = api.OpenEventW if event else api.OpenMutexW
    function.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_wchar_p]
    function.restype = ctypes.c_void_p
    handle = function(0x00100000, False, name)
    if handle:
        api.CloseHandle(ctypes.c_void_p(handle))
        return True
    if api.GetLastError() != 2:
        raise ctypes.WinError()
    return False


def wait_stopped(recover=False):
    deadline = time.monotonic() + 60
    while True:
        main = exists(MAIN_MUTEX)
        active = [key for key, name in SHUTDOWN_EVENTS.items() if exists(name, True)]
        if not main and not active:
            return
        if time.monotonic() > deadline:
            raise TimeoutError("进程尚未全部退出，请关闭程序后重试")
        if recover and not main:
            for key in active:
                request_shutdown(key)
        time.sleep(0.2)


def pending(root):
    name = (root / PENDING).read_text(encoding="utf-8")
    if not re.fullmatch(r"\.hwm-update-[a-z0-9_]{8}", name):
        raise ValueError("升级恢复记录无效")
    job = root / name
    if job.resolve() != job or not job.is_dir():
        raise ValueError("升级备份目录无效")
    return job


def switch(root, job, names=MANAGED):
    backup = job / "backup"
    backup.mkdir()
    marker = job / "pending"
    marker.write_text(job.name, encoding="utf-8")
    marker.rename(root / PENDING)
    for name in names:
        if name == "Updater.exe":
            # 主程序的运行库切换期间也始终留有可启动的恢复入口
            temporary = job / "previous.exe"
            shutil.copy2(root / name, temporary)
            temporary.rename(backup / name)
            (job / "payload" / name).replace(root / name)
            continue
        (root / name).rename(backup / name)
        (job / "payload" / name).rename(root / name)


def restore(root, job):
    # 每个原件只移动一次，恢复本身中断也能继续
    failed = job / "failed"
    failed.mkdir(exist_ok=True)
    for name in reversed(MANAGED):
        original = job / "backup" / name
        if original.exists():
            if name == "Updater.exe":
                original.replace(root / name)
                continue
            if (root / name).exists():
                (root / name).rename(failed / name)
            original.rename(root / name)
    (root / PENDING).unlink()


def redirected(path):
    return path.is_symlink() or bool(
        getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def check_data(path):
    if redirected(path) or not path.is_dir():
        raise ValueError("数据目录无效")
    size = 0
    for folder, dirs, files in os.walk(path, onerror=raise_error):
        for name in dirs + files:
            item = Path(folder) / name
            if redirected(item):
                raise ValueError("数据目录包含链接，无法安全备份")
            size += item.stat().st_size
    if shutil.disk_usage(path).free < size + 16 * 1024**2:
        raise ValueError("磁盘空间不足，无法备份数据")


def raise_error(error):
    raise error


def start(root, *args):
    return launch([root / MAIN, *args], cwd=root)


def install(job, checksum):
    root = job.parent
    archive = job / ARCHIVE
    if (not re.fullmatch(r"\.hwm-update-[a-z0-9_]{8}", job.name)
            or (root / PENDING).exists() or digest(archive) != checksum):
        raise ValueError("请先恢复未完成的升级或重新下载更新包")
    approved = read_json_file(job / "approved.json")
    payload = job / "payload"
    payload.mkdir()
    extract(archive, payload)
    archive.unlink()
    rules = load_rules()
    check_data(root / "data")
    if Migration(root / "data", rules).report() != approved:
        raise ValueError("数据已变化，请重新检查更新并确认")
    if not request_main_action("exit"):
        raise ValueError("无法通知主程序退出")
    wait_stopped()
    try:
        data = payload / "data"
        check_data(root / "data")
        shutil.copytree(root / "data", data)
        Migration(data, rules).commit(data, approved)
        switch(root, job)
        process = start(root, "--update-start", job.name)
        deadline = time.monotonic() + 90
        while True:
            if process.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("新版本启动失败")
            if (job / "ready").exists():
                break
            time.sleep(0.2)
        (root / PENDING).unlink()
    except Exception as error:
        if (root / PENDING).exists():
            request_main_action("exit")
            wait_stopped(recover=True)
            restore(root, job)
        start(root, "--update-rollback", str(error)[:500])
        raise
    show_windows_notification(f"已升级至 {APP_VERSION}\n备份位于 {job / 'backup'}", "升级成功")


def entry():
    helper = Path(sys.executable).resolve()
    job = helper.parent
    if sys.argv[1:] == ["--preview"]:
        try:
            rules = load_rules()
            report = Migration(job.parent / "data", rules).report()
            result = {"version": APP_VERSION, "schema": len(rules), "report": report}
        except Exception as error:
            result = {"error": str(error)}
        print(json.dumps(result))
        return
    if (job / PENDING).is_file() and helper == job / "Updater.exe":
        if not exists(LOCK):
            copy = pending(job) / "Recovery.exe"
            shutil.copyfile(helper, copy)
            launch([copy, "--recover"])
        return
    api = ctypes.windll.kernel32
    api.CreateMutexW.restype = ctypes.c_void_p
    handle = api.CreateMutexW(None, False, LOCK)
    if not handle:
        raise ctypes.WinError()
    try:
        if api.GetLastError() == 183:
            return
        if len(sys.argv) == 3 and sys.argv[1] == "--install":
            install(job, sys.argv[2])
        elif sys.argv[1:] == ["--recover"]:
            root = job.parent
            if pending(root) != job:
                raise ValueError("恢复目录不匹配")
            wait_stopped(recover=True)
            restore(root, job)
            start(root, "--update-rollback")
    except Exception as error:
        show_windows_notification(str(error), "升级未完成")
        raise
    finally:
        api.CloseHandle(ctypes.c_void_p(handle))


def migrate_local(root, confirm):
    """旧版未配备升级器，新版首次启动时只切换数据目录"""
    from dashboard.releases import impact_summary

    data = root / "data"
    rules = load_rules()
    check_data(data)
    report = Migration(data, rules).report()
    if any(item["level"] == "blocking" for item in report["impacts"]):
        raise ValueError(impact_summary(report["impacts"]))
    if not confirm(report):
        return False
    job = Path(tempfile.mkdtemp(prefix=".hwm-update-", dir=root))
    copy = job / "payload" / "data"
    try:
        check_data(data)
        shutil.copytree(data, copy)
        Migration(copy, rules).commit(copy, report)
        (job / "local").touch()
        switch(root, job, ("data",))
    except Exception:
        if (root / PENDING).exists() and pending(root) == job:
            restore(root, job)
        shutil.rmtree(job, ignore_errors=True)
        raise
    return True


def startup(root):
    """返回 False 阻止常规启动，避免未完成的事务或不兼容的数据被写入"""
    from appIdentity import register_uninstall_entry, registered_install_location_differs

    if (root / PENDING).exists():
        job = pending(root)
        if (job / "local").exists() and not exists(LOCK):
            restore(root, job)
        elif not exists(LOCK):
            launch([root / "Updater.exe"])
            return False
        elif sys.argv[1:] != ["--update-start", job.name]:
            return False
    elif sys.argv[1:2] == ["--update-start"] or (exists(LOCK) and sys.argv[1:2] != ["--update-rollback"]):
        return False

    data = root / "data"
    current = read_json_file(resource_dir() / "updater/migrations/manifest.json")["schema_version"]
    if data.exists() and any(data.iterdir()) and schema(data) != current:
        if (root / PENDING).exists() or schema(data) > current:
            raise ValueError("数据版本与当前程序不匹配，无法安全启动")
        from dashboard.startup_prompt import confirm_data_upgrade
        if not migrate_local(root, confirm_data_upgrade):
            return False
        if not registered_install_location_differs():
            register_uninstall_entry()
    if sys.argv[1:2] in (["--update-start"], ["--update-rollback"]):
        if registered_install_location_differs():
            raise ValueError("已注册的程序位于其他目录")
        register_uninstall_entry()
    return True


def ready(root):
    data = root / "data"
    if not (data / "schema.json").exists():
        version = read_json_file(resource_dir() / "updater/migrations/manifest.json")["schema_version"]
        stamp(data, version)
    if sys.argv[1:2] == ["--update-start"] and (root / PENDING).exists():
        (pending(root) / "ready").touch()
    elif (root / PENDING).exists() and (pending(root) / "local").exists():
        job = pending(root)
        (root / PENDING).unlink()
        show_windows_notification(f"原数据备份位于 {job / 'backup'}", "数据升级完成")
    elif sys.argv[1:2] == ["--update-rollback"]:
        reason = sys.argv[2] if len(sys.argv) == 3 else "上次安装意外中断"
        show_windows_notification(f"已恢复原版本\n{reason}", "升级回滚")


if __name__ == "__main__":
    entry()
