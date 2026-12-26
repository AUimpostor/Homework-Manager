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

from urllib.parse import urlsplit

from appInfo import APP_URL, IS_BRANCH, UPSTREAM_URL


PROJECT_URL = APP_URL
RELEASES_PROJECT_URL = UPSTREAM_URL.strip() if IS_BRANCH else APP_URL

GITHUB_RELEASES_API_URL = (
    "https://api.github.com/repos/{}/releases".format(urlsplit(RELEASES_PROJECT_URL).path.strip("/"))
)
