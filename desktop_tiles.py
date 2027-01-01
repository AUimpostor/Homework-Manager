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

"""User-pinned desktop tiles and persistent grid positions."""

import json
from pathlib import Path

from PySide6.QtCore import QIODevice, QSaveFile

from config import custom_directory
from dashboard.resources import APPLICATION_DIR


TILES_FILE = custom_directory(APPLICATION_DIR) / "desktop" / "tiles.json"
SIZES = {"small": (1, 1), "medium": (2, 2), "wide": (4, 2), "tall": (2, 4), "large": (4, 4)}
SIZE_LABELS = {"small": "小", "medium": "中", "wide": "宽", "tall": "高", "large": "大"}
ICON_SIZES = {"small": .6, "large": 1.5}
ICON_SIZE_LABELS = {"small": "很小", "standard": "标准", "large": "更大", "fill": "铺满"}
CELL = 52
APPS_FOLDER = "shell:AppsFolder\\"


def is_application(target):
    return (target.startswith(APPS_FOLDER) and len(target) > len(APPS_FOLDER)
            and "\0" not in target)


def supported(path):
    return path.is_absolute()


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
                    or not isinstance(item.get("path"), str)
                    or not (is_application(item["path"]) or supported(Path(item["path"])))
                    or not isinstance(item.get("size"), str) or item["size"] not in SIZES):
                raise ValueError("无效的磁贴")
    return board


def save_board(path, board):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(board, ensure_ascii=False, indent=2).encode("utf-8")
    output = QSaveFile(str(path))
    if (not output.open(QIODevice.OpenModeFlag.WriteOnly)
            or output.write(data) != len(data) or not output.commit()):
        raise OSError(output.errorString())


def group_tiles(group):
    add = group.get("add_tile")
    if add is False:
        return group["tiles"]
    if not isinstance(add, dict):
        add = group["add_tile"] = {}
    if not isinstance(add.get("size"), str) or add["size"] not in SIZES:
        add["size"] = "medium"
    return [*group["tiles"], add]


def grid_columns(width):
    return max(2, (width + 4) // CELL)


def group_extent(group):
    """Minimum footprint in cells, including one row for the title."""
    width, rows = 2, 1
    for tile in group_tiles(group):
        w, h = SIZES[tile["size"]]
        x, y = tile.get("x"), tile.get("y")
        width = max(width, w + (x if type(x) is int and 0 <= x <= 100000 else 0))
        rows = max(rows, h + (y if type(y) is int and 0 <= y <= 100000 else 0))
    return width, rows + 1


def nearby_free_position(position, size, bounds, occupied, radius=2):
    """Find a free rectangle at or close to a requested grid position."""
    x, y = position
    width, height = size
    columns, rows = bounds
    if width > columns or height > rows:
        return None
    x = min(max(0, x), columns - width)
    y = min(max(0, y), rows - height)
    candidates = sorted(
        ((x + dx, y + dy) for dx in range(-radius, radius + 1)
         for dy in range(-radius, radius + 1) if abs(dx) + abs(dy) <= radius),
        key=lambda point: (abs(point[0] - x) + abs(point[1] - y), point[1], point[0]),
    )
    for left, top in candidates:
        if left < 0 or top < 0 or left + width > columns or top + height > rows:
            continue
        if all(left + width <= ox or ox + ow <= left or top + height <= oy or oy + oh <= top
               for ox, oy, ow, oh in occupied):
            return left, top
    return None


def group_layout(groups, columns, legacy_width=None):
    return board_layout(groups, columns, legacy_width)[0]


def board_layout(groups, columns, legacy_width=None):
    """Resolve group footprints without overwriting saved positions on narrow screens."""
    boxes = []
    tile_positions = []
    for group in groups:
        def number(key, default):
            value = group.get(key)
            return value if type(value) is int and 0 <= value <= 100000 else default

        minimum, _ = group_extent(group)
        width = min(columns, max(minimum, number("width", 8)))
        positions = layout_group(group, width * CELL - 4, legacy_width=legacy_width)
        tile_positions.append(positions)
        rows = max((y + SIZES[t["size"]][1] for (_, y), t in zip(positions, group_tiles(group))),
                   default=1)
        height = max(rows + 1, number("height", 0))
        x = min(number("x", 0), columns - width)
        y = number("y", 0)
        while True:
            blockers = [(left, top, w, h) for left, top, w, h in boxes
                        if left < x + width and x < left + w and top < y + height and y < top + h]
            if not blockers:
                break
            x = max(left + w for left, _, w, _ in blockers)
            if x + width > columns:
                x = 0
                y = min(top + h for _, top, _, h in boxes if top + h > y)
        boxes.append((x, y, width, height))
        if any(type(group.get(k)) is not int or not 0 <= group[k] <= 100000 for k in ("x", "y")):
            group.update(x=x, y=y)
    return boxes, tile_positions


def grid_positions(tiles, columns, moving=None):
    """Reserve saved rectangles first, then fill gaps without moving neighbours."""
    used = set()
    positions = [None] * len(tiles)

    def cells(x, y, w, h):
        return {(x + i, y + j) for i in range(w) for j in range(h)}

    for index, item in enumerate(tiles):
        x, y = item.get("x"), item.get("y")
        if (item is moving or type(x) is not int or type(y) is not int
                or not 0 <= x < columns or not 0 <= y <= 100000):
            continue
        w, h = SIZES[item["size"]]
        w = min(w, columns)
        area = cells(x, y, w, h)
        if x + w <= columns and used.isdisjoint(area):
            positions[index] = (x, y)
            used.update(area)

    starts = {}
    for index, item in enumerate(tiles):
        if positions[index] is not None:
            continue
        w, h = SIZES[item["size"]]
        w = min(w, columns)
        start = starts.get((w, h), 0)
        if item is moving:
            occupied = [(px, py, min(SIZES[tile["size"]][0], columns), SIZES[tile["size"]][1])
                        for tile, pos in zip(tiles, positions) if pos is not None
                        for px, py in (pos,)]
            nearby = nearby_free_position((item["x"], item["y"]), (w, h),
                                          (columns, 100001), occupied)
            if nearby is not None:
                positions[index] = nearby
                used.update(cells(*nearby, w, h))
                continue
            start = item["y"] * columns + min(item["x"], columns - w)
        while True:
            y, x = divmod(start, columns)
            start += 1
            if x + w <= columns and used.isdisjoint(area := cells(x, y, w, h)):
                positions[index] = (x, y)
                used.update(area)
                if item is not moving:
                    starts[w, h] = start
                break
    return positions


def layout_group(group, width, moving=None, legacy_width=None):
    tiles = group_tiles(group)
    if legacy_width and all("x" not in item and "y" not in item for item in tiles):
        # Preserve the original compact rows when opening a board without coordinates.
        columns = 2 * max(1, min(4, (legacy_width + 4) // 96))
        for item, (x, y) in zip(tiles, grid_positions(tiles, columns)):
            item.update(x=x, y=y)
    positions = grid_positions(tiles, grid_columns(width), moving)
    for item, (x, y) in zip(tiles, positions):
        if (item is moving or type(item.get("x")) is not int or type(item.get("y")) is not int
                or item["x"] < 0 or not 0 <= item["y"] <= 100000):
            item.update(x=x, y=y)
    return positions


def pack_tiles(tiles, width, positions=None):
    columns = grid_columns(width)
    unit = (width + 4) / columns
    for item, (x, y) in zip(tiles, positions or grid_positions(tiles, columns)):
        w, h = SIZES[item["size"]]
        w = min(w, columns)
        left, top = round(x * unit), round(y * unit)
        yield left, top, round((x + w) * unit) - left - 4, round((y + h) * unit) - top - 4
