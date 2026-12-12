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

"""Copy project files to the desktop while honoring the root .gitignore."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path


def compile_pattern(pattern: str) -> re.Pattern[str]:
    """Translate the Git ignore wildcards used by .gitignore to a regex."""
    result = ["^"]
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "*":
            if index + 1 < len(pattern) and pattern[index + 1] == "*":
                index += 1
                if index + 1 < len(pattern) and pattern[index + 1] == "/":
                    result.append("(?:.*/)?")
                    index += 1
                else:
                    result.append(".*")
            else:
                result.append("[^/]*")
        elif char == "?":
            result.append("[^/]")
        elif char == "[":
            end = pattern.find("]", index + 1)
            if end == -1:
                result.append(r"\[")
            else:
                character_class = pattern[index + 1 : end]
                if character_class.startswith("!"):
                    character_class = "^" + character_class[1:]
                result.append("[" + character_class + "]")
                index = end
        else:
            result.append(re.escape(char))
        index += 1
    result.append("$")
    return re.compile("".join(result))


def read_ignore_rules(ignore_file: Path) -> list[tuple[bool, bool, bool, re.Pattern[str]]]:
    rules = []
    if not ignore_file.exists():
        return rules

    for raw_line in ignore_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.rstrip()
        if not line or line.startswith("#"):
            continue

        negated = line.startswith("!")
        if negated:
            line = line[1:]
        elif line.startswith(r"\!"):
            line = line[1:]

        directory_only = line.endswith("/")
        rooted = line.startswith("/")
        line = line.strip("/")
        if not line:
            continue

        rooted = rooted or "/" in line
        rules.append((negated, directory_only, rooted, compile_pattern(line)))
    return rules


def is_ignored(relative_path: str, is_directory: bool, rules: list) -> bool:
    parts = relative_path.split("/")
    ignored = False
    for part_count in range(1, len(parts) + 1):
        candidate = "/".join(parts[:part_count])
        candidate_is_directory = part_count < len(parts) or is_directory
        for negated, directory_only, rooted, matcher in rules:
            if directory_only and not candidate_is_directory:
                continue
            matched = bool(matcher.fullmatch(candidate)) if rooted else bool(
                matcher.fullmatch(parts[part_count - 1])
            )
            if matched:
                ignored = not negated
    return ignored


def main() -> None:
    source = Path(__file__).resolve().parent
    destination = Path.home() / "Desktop" / "hwm copied"
    rules = read_ignore_rules(source / ".gitignore")

    copied = 0
    destination.mkdir(parents=True, exist_ok=True)
    for current_root, directory_names, file_names in os.walk(source, followlinks=False):
        current = Path(current_root)
        relative_directory = current.relative_to(source).as_posix()
        if relative_directory == ".":
            relative_directory = ""

        directory_names[:] = [
            name
            for name in directory_names
            if name != ".git"
            and not (current / name).is_symlink()
            and not is_ignored(
                f"{relative_directory}/{name}".lstrip("/"), True, rules
            )
        ]

        for name in file_names:
            source_file = current / name
            if source_file.is_symlink():
                continue
            relative_path = f"{relative_directory}/{name}".lstrip("/")
            if is_ignored(relative_path, False, rules):
                continue

            destination_file = destination / relative_path
            destination_file.parent.mkdir(parents=True, exist_ok=True)
            if destination_file.is_symlink():
                raise RuntimeError(f"Refusing to write through destination symlink: {destination_file}")
            shutil.copy2(source_file, destination_file)
            copied += 1

    print(f"Copied {copied} files to: {destination}")


if __name__ == "__main__":
    main()
