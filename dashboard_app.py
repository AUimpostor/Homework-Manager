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

"""Launch the modern dashboard and retain its shared entry points."""

from dashboard.archives import export_uaf_pdf
from dashboard.bootstrap import main
from dashboard.builtin_pages import _load_dashboard_entries
from dashboard.navigation import DashboardPageRegistration
from dashboard.resources import DASHBOARD_PAGE_DIR
from dashboard.widgets.inputs import (
    LongTextEdit,
    NumberSlider,
    SettingsComboBox,
    SettingsLineEdit,
    SettingsSwitch,
)
from dashboard.window import Dashboard


def __getattr__(name):
    if name == "DashboardAppPage":
        from dashboard.pages.app import DashboardAppPage
        return DashboardAppPage
    if name == "DashboardSettingsPage":
        from dashboard.pages.settings import DashboardSettingsPage
        return DashboardSettingsPage
    raise AttributeError(name)


if __name__ == "__main__":
    main()
