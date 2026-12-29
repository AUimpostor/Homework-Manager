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

from functools import lru_cache
from pathlib import Path, PurePosixPath

from dashboard.components.packages import builtin_packages


def fallback_route_label(route):
    if route.startswith("hwm:"):
        return route[4:].replace("/", " › ")
    return route


def registered_page_card_details(config=None, application_dir=None):
    """Return registered page cards as (page_id, title, glyph) tuples."""
    from config import data_directory, load_config
    from dashboard.components.packages import (
        active_builtin_enabled,
        discover_components,
        active_external_components,
    )
    from dashboard.navigation import BUILTIN_PAGE_ROUTES
    from dashboard.resources import APPLICATION_DIR, CONFIG_FILE

    if config is None:
        config = load_config(CONFIG_FILE)
    base = Path(application_dir) if application_dir is not None else APPLICATION_DIR
    cards = []
    order = 0
    for package in builtin_packages().values():
        for card in package.home_cards:
            route = card.get("page")
            if isinstance(route, str) and route.startswith("hwm:"):
                target = BUILTIN_PAGE_ROUTES.get(route[4:])
                if target is not None:
                    page_id = target[0]
                    if active_builtin_enabled(config, f"hwm_{page_id}"):
                        cards.append((
                            order,
                            page_id,
                            card.get("title", page_id),
                            card.get("glyph", ""),
                        ))
            order += 1
    try:
        enabled = active_external_components(
            data_directory(base) / "components_enabled.json"
        )
    except (OSError, ValueError):
        enabled = set()
    if enabled:
        try:
            discovered = discover_components(base / "components")
        except OSError:
            discovered = ()
        for package in discovered:
            if package.error or package.id not in enabled:
                continue
            glyph = package.icon or "\uE74C"
            for page in package.pages:
                cards.append((
                    order,
                    package.route(page["id"]),
                    page.get("title", page["id"]),
                    glyph,
                ))
                order += 1
    result = []
    seen = set()
    for _order, page_id, title, glyph in sorted(
        cards, key=lambda entry: entry[0]
    ):
        if page_id not in seen:
            seen.add(page_id)
            result.append((page_id, title, glyph))
    return tuple(result)


def registered_page_cards(config=None, application_dir=None):
    """Return registered page cards as (page_id, title) pairs."""
    return tuple(
        (page_id, title)
        for page_id, title, _glyph in registered_page_card_details(
            config, application_dir
        )
    )


@lru_cache(maxsize=128)
def _page_template(location):
    # Only cache unbound built-in documents. resolve() copies every container.
    parts = location.split("/")
    key = f"hwm_{parts[2]}" if len(parts) > 3 else "hwm"
    return builtin_packages()[key].templates[location]


@lru_cache(maxsize=32)
def category_search_items(filename):
    document = _page_template(f"components/pages/{filename}")
    return tuple(
        (item.get("label", ""), item.get("note", ""))
        for entry in document["entries"]
        for item in (entry, *entry.get("children", ()))
        if item.get("type") == "item"
    )


def _load_dashboard_entries(filename, bindings=None):
    if bindings is None:
        bindings = {}
    path = PurePosixPath(filename)
    location = f"components/popups/{filename[6:]}" if filename.startswith("popup/") else f"components/pages/{filename}"
    document = _page_template(location)
    entries = document.get("entries")
    if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
        raise ValueError(f"{path.name}：entries 必须是对象列表")

    def resolve(value):
        if isinstance(value, list):
            return [resolve(item) for item in value]
        if isinstance(value, dict):
            if "$binding" in value:
                name = value["$binding"]
                if len(value) != 1 or not isinstance(name, str) or name not in bindings:
                    raise ValueError(f"{path.name}：无效的页面绑定 {name!r}")
                return bindings[name]
            return {key: resolve(item) for key, item in value.items()}
        return value

    return resolve(entries)
