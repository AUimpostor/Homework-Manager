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

"""Application metadata shared by application components."""

import sys
from pathlib import Path

APP_NAME = "Homework Manager" # 应用名
APP_ID = "AUimpostor.HomeworkManager" # 应用 ID，将会用于注册信息，如果是分支，先修改这个
APP_PUBLISHER = "AUimpostor" # 发行者，如果是分支，这里填你自己
APP_URL = "https://github.com/AUimpostor/Homework-Manager" # 主分支仓库，不要更改！
APP_VERSION = "v1.7-Beta-2" # 如果是分支，你的分支的自有版本（按你自己的版本来算，不需要参考主分支版本）
IS_BRANCH = False # 声明这是否是一个分支，如果是分支，先修改这个
UPSTREAM_URL = "你的分支仓库"
UPSTREAM_BASE_VERSION = "你的分支基于哪个主分支版本"
UPSTREAM_COMPATIBLE_VERSION = "你的分支兼容哪个主分支版本"


def application_dir():
    """应用安装目录，源码运行时为项目根目录"""
    source = sys.executable if getattr(sys, "frozen", False) else __file__
    return Path(source).resolve().parent


def resource_dir():
    """随程序打包的只读资源目录"""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return application_dir()
