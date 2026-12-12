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

from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication

from dashboard.constants import (
    MAX_UI_SCALE,
    MIN_UI_SCALE,
    REFERENCE_HEIGHT,
    REFERENCE_WIDTH,
)


def compute_ui_scale(screen):
    if screen is None:
        return 1.0
    resolution = screen.geometry()
    if resolution.width() <= 0 or resolution.height() <= 0:
        return 1.0
    # Scale from both axes while respecting usable screen area; the clamp keeps
    # compact displays legible and prevents oversized controls on 4K panels.
    ratio = min(resolution.width() / REFERENCE_WIDTH, resolution.height() / REFERENCE_HEIGHT)
    return max(MIN_UI_SCALE, min(MAX_UI_SCALE, ratio))


def _target_screen():
    return QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
