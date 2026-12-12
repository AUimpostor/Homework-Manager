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

"""Copy the project to the desktop while honoring its .gitignore rules."""

from __future__ import annotations

import shutil
import subprocess
import sys
import re
from pathlib import Path


def ignored_paths(project_root: Path, paths: list[Path]) -> set[str]:
    """Return project-relative paths ignored by Git."""
    if not paths:
        return set()

    relative_paths = [path.relative_to(project_root).as_posix() for path in paths]
    input_data = b"\0".join(path.encode("utf-8", errors="surrogateescape") for path in relative_paths) + b"\0"
    try:
        result = subprocess.run(
            ["git", "-C", str(project_root), "check-ignore", "--no-index", "--stdin", "-z"],
            input=input_data,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
    except FileNotFoundError:
        return ignored_paths_without_git(project_root, relative_paths)

    if result.returncode not in (0, 1):
        message = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(message or "Git 无法读取 .gitignore 规则")
    return {
        path.decode("utf-8", errors="surrogateescape")
        for path in result.stdout.split(b"\0")
        if path
    }


def _glob_regex(pattern: str) -> re.Pattern[str]:
    """Translate the Git ignore wildcards used in a pattern into a regex."""
    parts = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "*":
            if index + 1 < len(pattern) and pattern[index + 1] == "*":
                index += 1
                if index + 1 < len(pattern) and pattern[index + 1] == "/":
                    parts.append("(?:.*/)?")
                    index += 1
                else:
                    parts.append(".*")
            else:
                parts.append("[^/]*")
        elif char == "?":
            parts.append("[^/]")
        elif char == "\\" and index + 1 < len(pattern):
            index += 1
            parts.append(re.escape(pattern[index]))
        else:
            parts.append(re.escape(char))
        index += 1
    return re.compile("^" + "".join(parts) + "$")


def ignored_paths_without_git(project_root: Path, paths: list[str]) -> set[str]:
    """Apply the project's root .gitignore patterns when Git is unavailable."""
    ignore_file = project_root / ".gitignore"
    if not ignore_file.is_file():
        raise RuntimeError("找不到 Git，也没有项目 .gitignore 文件")

    rules = []
    for raw_line in ignore_file.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.rstrip()
        if not line or line.startswith("#"):
            continue
        negated = line.startswith("!") and not line.startswith("\\!")
        if negated:
            line = line[1:]
        elif line.startswith("\\#") or line.startswith("\\!"):
            line = line[1:]
        directory_only = line.endswith("/")
        line = line.strip("/") if line.startswith("/") else line.rstrip("/")
        if not line:
            continue
        anchored = "/" in line
        rules.append((negated, directory_only, anchored, _glob_regex(line)))

    ignored = set()
    for path in paths:
        parts = path.split("/")
        is_ignored = False
        for end in range(1, len(parts) + 1):
            candidate = "/".join(parts[:end])
            is_directory = end < len(parts)
            for negated, directory_only, anchored, matcher in rules:
                if directory_only and not is_directory:
                    continue
                matched = bool(matcher.fullmatch(candidate)) if anchored else any(
                    matcher.fullmatch(part) for part in parts[:end]
                )
                if matched:
                    is_ignored = not negated
        if is_ignored:
            ignored.add(path)
    return ignored


def copy_project(project_root: Path, destination: Path) -> int:
    """Copy non-ignored files, preserving paths and existing destination extras."""
    project_root = project_root.resolve()
    destination = destination.resolve()
    if destination == project_root or project_root in destination.parents:
        raise ValueError("目标文件夹不能位于项目目录内")

    files = [
        path
        for path in project_root.rglob("*")
        if path.is_file() and not path.is_symlink() and ".git" not in path.relative_to(project_root).parts
    ]
    ignored = ignored_paths(project_root, files)
    copied = 0

    for source in files:
        relative = source.relative_to(project_root).as_posix()
        if relative in ignored:
            continue
        target = destination / source.relative_to(project_root)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        copied += 1

    return copied


def main() -> int:
    project_root = Path(__file__).resolve().parent
    destination = Path.home() / "Desktop" / "hwm copied"
    try:
        count = copy_project(project_root, destination)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"复制失败：{error}", file=sys.stderr)
        return 1

    print(f"已复制 {count} 个文件到：{destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
