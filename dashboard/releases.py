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

import re
from urllib.parse import urlsplit

from appInfo import APP_URL, IS_BRANCH, UPSTREAM_URL


PROJECT_URL = APP_URL
RELEASES_PROJECT_URL = UPSTREAM_URL.strip() if IS_BRANCH else APP_URL

GITHUB_RELEASES_API_URL = (
    "https://api.github.com/repos/{}/releases".format(urlsplit(RELEASES_PROJECT_URL).path.strip("/"))
)

_VERSION_STAGE_RANK = {
    "dev": 0, "alpha": 1, "a": 1, "beta": 2, "b": 2,
    "pre": 3, "preview": 3, "rc": 4,
}


def _release_version_key(text):
    """把 1.6 Beta 5、v1.6.0-beta.5 等写法归一化为可比较的键"""
    value = str(text or "").strip().split("+", 1)[0]
    if value[:1].lower() == "v":
        value = value[1:]
    match = re.match(r"\d+(?:\.\d+)*", value)
    numbers = ()
    if match:
        numbers = tuple(int(part) for part in match.group(0).split("."))
        value = value[match.end():]
    prerelease = tuple(
        (word.lower(), int(number) if number else 0)
        for word, number in re.findall(r"([A-Za-z]+)\s*[.\-_ ]?\s*(\d*)", value)
    )
    return numbers, prerelease


def _compare_release_versions(left, right):
    """按版本号大小比较，返回 -1、0 或 1"""
    left_key = _release_version_key(left)
    right_key = _release_version_key(right)
    length = max(len(left_key[0]), len(right_key[0]))
    left_numbers = left_key[0] + (0,) * (length - len(left_key[0]))
    right_numbers = right_key[0] + (0,) * (length - len(right_key[0]))
    if left_numbers != right_numbers:
        return 1 if left_numbers > right_numbers else -1
    if left_key[1] == right_key[1]:
        return 0
    if not left_key[1]:
        return 1
    if not right_key[1]:
        return -1

    def stage(key):
        word, number = key[0]
        return _VERSION_STAGE_RANK.get(word, 5), number

    left_stage = stage(left_key[1])
    right_stage = stage(right_key[1])
    if left_stage == right_stage:
        return 0
    return 1 if left_stage > right_stage else -1
