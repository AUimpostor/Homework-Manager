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

"""User-pinned desktop tiles and compact Start-style grid packing."""

import json
from pathlib import Path

from PySide6.QtCore import QIODevice, QSaveFile

from config import custom_directory
from dashboard.resources import APPLICATION_DIR


TILES_FILE = custom_directory(APPLICATION_DIR) / "desktop" / "tiles.json"
SIZES = {"小": (1, 1), "中": (2, 2), "宽": (4, 2), "大": (4, 4)}


def supported(path):
    return path.is_absolute() and path.suffix.lower() in (".lnk", ".exe")


def read_board(path):
    try:
        board = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {"groups": [{"name": "应用", "tiles": []}]}
    if not isinstance(board, dict) or not isinstance(board.get("groups"), list) or not board["groups"]:
        raise ValueError("无效的磁贴布局")
    for group in board["groups"]:
        if not isinstance(group, dict) or not isinstance(group.get("name"), str) or not isinstance(group.get("tiles"), list):
            raise ValueError("无效的磁贴分组")
        for item in group["tiles"]:
            if (not isinstance(item, dict) or not isinstance(item.get("name"), str)
                    or not isinstance(item.get("path"), str) or not supported(Path(item["path"]))
                    or not isinstance(item.get("size"), str) or item["size"] not in SIZES):
                raise ValueError("无效的应用磁贴")
    return board


def save_board(path, board):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(board, ensure_ascii=False, indent=2).encode("utf-8")
    output = QSaveFile(str(path))
    if (not output.open(QIODevice.OpenModeFlag.WriteOnly)
            or output.write(data) != len(data) or not output.commit()):
        raise OSError(output.errorString())


def pack_tiles(tiles, width):
    """Yield rectangles in half-tile units, filling holes left by mixed sizes."""
    columns = 2 * max(1, min(4, (width + 4) // 96))
    unit = (width + 4) / columns
    used = set()
    starts = {}
    for item in tiles:
        w, h = SIZES[item["size"]]
        w = min(w, columns)
        pos = starts.get((w, h), 0)
        while True:
            y, x = divmod(pos, columns)
            pos += 1
            if x + w > columns:
                continue
            cells = {(x + i, y + j) for i in range(w) for j in range(h)}
            if used.isdisjoint(cells):
                used.update(cells)
                starts[w, h] = pos
                break
        left, top = round(x * unit), round(y * unit)
        yield left, top, round((x + w) * unit) - left - 4, round((y + h) * unit) - top - 4
