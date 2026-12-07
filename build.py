#!/usr/bin/env python3
# Homework Manager build script
# Copyright (C) 2026 AUimpostor <auimpostor@outlook.com>
# SPDX-License-Identifier: GPL-3.0-or-later
# This script is distributed under the GNU GPL version 3 or (at your option) any later version.

from __future__ import annotations

import argparse
import importlib.metadata as metadata
import os
import re
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent

if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

APP_INFO_PATH = PROJECT_DIR / "appInfo.py"
BUILD_NUMBER_PATTERN = re.compile(r"^APP_BUILD[ \t]*=[ \t]*(\d+)[ \t]*$", re.MULTILINE)


def fail(message: str) -> "NoReturn":
    raise SystemExit(message)


def bump_build_number(source: str) -> "tuple[str, int]":
    """把 appInfo.py 原文中的 APP_BUILD 加一，返回更新后的原文与新的构建号。"""
    match = BUILD_NUMBER_PATTERN.search(source)
    if match is None:
        fail("appInfo.py 中找不到 APP_BUILD 定义，无法递增构建号")
    build_number = int(match.group(1)) + 1
    updated = source[: match.start()] + f"APP_BUILD = {build_number}" + source[match.end():]
    return updated, build_number


def run_pyinstaller(arguments: list[str], log_path: Path, append: bool) -> None:
    """执行 PyInstaller，同时把输出写入构建日志。"""
    command = [sys.executable, "-m", "PyInstaller", *arguments]
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    mode = "a" if append else "w"
    with log_path.open(mode, encoding="utf-8") as log:
        for line in process.stdout:
            sys.stdout.write(line)
            log.write(line)
    process.wait()
    if process.returncode != 0:
        fail(f"PyInstaller failed. See: {log_path}")


def prepare_tk_runtime(build_dir: Path) -> Path:
    """准备 Tcl/Tk 运行时资源。"""
    tk_runtime_dir = build_dir / "tk-runtime"
    tcl_root = Path(sys.prefix) / "tcl"
    tcl_zips = sorted(tcl_root.glob("libtcl*.zip"))
    tk_zips = sorted(tcl_root.glob("libtk*.zip"))
    if not tcl_zips or not tk_zips:
        fail("Python Tcl/Tk zip resources were not found. Install Python with tkinter.")

    print("Preparing Tcl/Tk runtime resources...")
    shutil.rmtree(tk_runtime_dir, ignore_errors=True)
    for name in ("tcl-temp", "tk-temp", "_tcl_data", "_tk_data"):
        (tk_runtime_dir / name).mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(tcl_zips[0]) as archive:
        archive.extractall(tk_runtime_dir / "tcl-temp")
    with zipfile.ZipFile(tk_zips[0]) as archive:
        archive.extractall(tk_runtime_dir / "tk-temp")

    shutil.copytree(tk_runtime_dir / "tcl-temp" / "tcl_library", tk_runtime_dir / "_tcl_data", dirs_exist_ok=True)
    shutil.copytree(tk_runtime_dir / "tk-temp" / "tk_library", tk_runtime_dir / "_tk_data", dirs_exist_ok=True)
    return tk_runtime_dir


def find_winotify_license() -> Path:
    distribution = metadata.distribution("winotify")
    for entry in distribution.files or []:
        candidate = Path(distribution.locate_file(entry))
        if candidate.name.lower() in ("license", "license.txt", "license.md") and candidate.is_file():
            return candidate
    fail("The installed winotify package license was not found.")


def prepare_license_bundle(build_dir: Path, tk_runtime_dir: Path) -> Path:
    """准备随程序分发的许可证目录。"""
    license_dir = build_dir / "distribution-licenses"
    shutil.rmtree(license_dir, ignore_errors=True)
    for name in ("", "third_party_licenses", "tcl", "tk"):
        (license_dir / name).mkdir(parents=True, exist_ok=True)

    shutil.copy2(PROJECT_DIR / "LICENSE.md", license_dir)
    shutil.copy2(PROJECT_DIR / "THIRD_PARTY_NOTICES.md", license_dir)
    for item in (PROJECT_DIR / "third_party_licenses").iterdir():
        if item.is_file():
            shutil.copy2(item, license_dir / "third_party_licenses")

    shutil.copy2(find_winotify_license(), license_dir / "third_party_licenses" / "winotify-LICENSE")
    pypdf = metadata.distribution("pypdf")
    for entry in pypdf.files or []:
        if entry.name == "LICENSE" and entry.parts[0].endswith(".dist-info"):
            shutil.copy2(pypdf.locate_file(entry), license_dir / "third_party_licenses" / "pypdf-LICENSE")
            break
    else:
        fail("The installed pypdf package license was not found.")

    python_license = Path(sys.prefix) / "LICENSE.txt"
    if python_license.is_file():
        shutil.copy2(python_license, license_dir / "python-LICENSE.txt")

    for source, destination in (("_tcl_data", "tcl"), ("_tk_data", "tk")):
        for terms in (tk_runtime_dir / source).rglob("license.terms"):
            if terms.is_file():
                shutil.copy2(terms, license_dir / destination)
    return license_dir


def normalize_output(output_dir: Path) -> None:
    """清除产物上的沙箱权限痕迹：重置 ACL、恢复 Medium 完整性级别、删除 Internet 标记。"""
    if not output_dir.exists():
        return
    print("Normalizing output permissions...")
    for arguments in (
        ["icacls", str(output_dir), "/inheritance:e", "/T", "/C", "/Q"],
        ["icacls", str(output_dir), "/reset", "/T", "/C", "/Q"],
        ["icacls", str(output_dir), "/setintegritylevel", "(OI)(CI)M", "/T", "/C", "/Q"],
    ):
        subprocess.run(arguments, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)

    for path in output_dir.rglob("*"):
        if not path.is_file():
            continue
        try:
            os.remove(f"{path}:Zone.Identifier")
        except OSError:
            pass


def verify_output(output_dir: Path) -> None:
    """检查产物是否残留低完整性级别或非本机账户的 ACL 条目。"""
    if not output_dir.exists():
        return
    problems: list[str] = []
    for path in output_dir.rglob("*"):
        listing = subprocess.run(
            ["icacls", str(path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        ).stdout
        if "Low Mandatory Level" in listing:
            problems.append(f"low integrity: {path}")
        for line in listing.splitlines():
            stripped = line.strip()
            if stripped.startswith("S-1-4-") or stripped.startswith("S-1-5-21-"):
                problems.append(f"foreign sid: {path} -> {stripped.split()[0]}")
    if problems:
        print("WARNING: output still contains sandbox permission traces:")
        for item in problems[:20]:
            print(f"  {item}")
    else:
        print("Output permission check passed: no low integrity label, no foreign SIDs.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Homework Manager with PyInstaller.")
    parser.add_argument("--output-directory", "-o", default="release", help="输出目录（相对项目根目录，默认 release）")
    options = parser.parse_args()

    version_check = subprocess.run([sys.executable, "-m", "PyInstaller", "--version"])
    if version_check.returncode != 0:
        fail("当前 Python 没有安装 PyInstaller，请先执行: python -m pip install pyinstaller")

    # 打包过程中 appInfo.py 需要已是新构建号才能被一起打入，因此先写入；
    # 打包失败时回滚，保证构建号只在打包完成后才真正 +1
    original_source = APP_INFO_PATH.read_text(encoding="utf-8")
    updated_source, build_number = bump_build_number(original_source)
    APP_INFO_PATH.write_text(updated_source, encoding="utf-8")
    print(f"Build number: {build_number}")

    try:
        build_project(options, build_number)
    except BaseException:
        APP_INFO_PATH.write_text(original_source, encoding="utf-8")
        print("Build failed, build number reverted")
        raise


def build_project(options: argparse.Namespace, build_number: int) -> None:
    from appInfo import APP_NAME, APP_VERSION

    app_dir_name = APP_NAME
    release_dir_name = f"homework_manager_{APP_VERSION}_win64({build_number})"

    output_dir = (PROJECT_DIR / options.output_directory).resolve()
    build_dir = PROJECT_DIR / "build"
    build_log = PROJECT_DIR / "build.log"

    tk_runtime_dir = prepare_tk_runtime(build_dir)
    license_dir = prepare_license_bundle(build_dir, tk_runtime_dir)

    print("Cleaning the old output directory...")
    shutil.rmtree(output_dir, ignore_errors=True)

    separator = os.pathsep
    pyinstaller_arguments = [
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--icon", str(PROJECT_DIR / "icon.ico"),
        "--add-data", f"{PROJECT_DIR / 'icon.ico'}{separator}.",
        "--add-data", f"{PROJECT_DIR / 'icon.svg'}{separator}.",
        "--add-data", f"{tk_runtime_dir / '_tcl_data'}{separator}_tcl_data",
        "--add-data", f"{tk_runtime_dir / '_tk_data'}{separator}_tk_data",
        "--add-data", f"{license_dir}{separator}distribution-licenses",
        "--hidden-import", "display",
        "--hidden-import", "editor",
        "--hidden-import", "fluentDashboard",
        "--hidden-import", "PySide6.QtSvg",
        "--hidden-import", "pymupdf",
        "--hidden-import", "pypdf",
        "--hidden-import", "appIdentity",
        "--hidden-import", "appInfo",
        "--hidden-import", "preview",
        "--hidden-import", "subscriptionService",
        "--hidden-import", "assignment_schedule",
        "--hidden-import", "config",
        "--hidden-import", "runtime",
        "--hidden-import", "pystray",
        "--hidden-import", "winotify",
        "--name", app_dir_name,
        "--distpath", str(output_dir),
        "--workpath", str(build_dir / "onefile"),
        "--specpath", str(build_dir),
        str(PROJECT_DIR / "main.py"),
    ]

    print("Building Homework Manager.exe...")
    run_pyinstaller(pyinstaller_arguments, build_log, append=False)

    built_app_dir = output_dir / app_dir_name
    if not (built_app_dir / f"{app_dir_name}.exe").is_file():
        fail(f"Build completed but the executable was not found: {built_app_dir / f'{app_dir_name}.exe'}")

    main_app_dir = output_dir / release_dir_name
    shutil.rmtree(main_app_dir, ignore_errors=True)
    built_app_dir.rename(main_app_dir)

    executable = main_app_dir / f"{app_dir_name}.exe"
    if not executable.is_file():
        fail(f"Renamed the output directory but the executable was not found: {executable}")

    # --- 卸载程序（与主程序并列的单文件版本） ---
    uninstaller_work_dir = build_dir / "uninstall-onefile"
    shutil.rmtree(uninstaller_work_dir, ignore_errors=True)

    uninstaller_arguments = [
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--icon", str(PROJECT_DIR / "icon.ico"),
        "--add-data", f"{PROJECT_DIR / 'icon.ico'}{separator}.",
        "--add-data", f"{tk_runtime_dir / '_tcl_data'}{separator}_tcl_data",
        "--add-data", f"{tk_runtime_dir / '_tk_data'}{separator}_tk_data",
        "--name", "Uninstall",
        "--distpath", str(main_app_dir),
        "--workpath", str(uninstaller_work_dir),
        "--specpath", str(build_dir),
        str(PROJECT_DIR / "uninstall.py"),
    ]

    print("Building Uninstall.exe (onefile)...")
    run_pyinstaller(uninstaller_arguments, build_log, append=True)

    uninstaller = main_app_dir / "Uninstall.exe"
    if not uninstaller.is_file():
        fail(f"Uninstaller build completed but Uninstall.exe was not found: {uninstaller}")

    normalize_output(output_dir)
    verify_output(output_dir)

    (output_dir / "build-version.txt").write_text(
        "Built: {0}\nBuild: {1}\nSource: {2}\nExecutable: {3}\nUninstaller: {4}\n".format(
            datetime.now().astimezone().isoformat(),
            build_number,
            PROJECT_DIR,
            executable,
            uninstaller,
        ),
        encoding="utf-8",
    )

    print("")
    print(f"Build completed: {executable}")
    print(f"Uninstaller: {uninstaller}")
    print(f"Config file: {main_app_dir / 'data' / 'config.json'}")
    print(f"Assignment file: {main_app_dir / 'data' / 'assignment.json'}")


if __name__ == "__main__":
    main()
