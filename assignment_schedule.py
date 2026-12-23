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
from datetime import datetime


WEEKDAYS = (
    ("周一", 0),
    ("周二", 1),
    ("周三", 2),
    ("周四", 3),
    ("周五", 4),
    ("周六", 5),
    ("周日", 6),
)


def _parse_time(value, field_name):
    if not isinstance(value, str) or re.fullmatch(r"\d{2}:\d{2}", value) is None:
        raise ValueError("{}必须使用 HH:MM 格式".format(field_name))
    try:
        return datetime.strptime(value, "%H:%M").time()
    except ValueError as error:
        raise ValueError("{}不是有效时间".format(field_name)) from error


def _parse_datetime(value, field_name):
    if not isinstance(value, str) or re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", value
    ) is None:
        raise ValueError("{}必须使用 YYYY-MM-DD HH:MM 格式".format(field_name))
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M")
    except ValueError as error:
        raise ValueError("{}不是有效日期时间".format(field_name)) from error


def normalize_schedule(schedule):
    if schedule is None:
        return None
    if not isinstance(schedule, dict):
        raise ValueError("计划必须是对象")

    schedule_type = schedule.get("type")
    if schedule_type == "always":
        return {"type": "always"}

    if schedule_type == "weekly":
        weekdays = schedule.get("weekdays")
        if (
            not isinstance(weekdays, list)
            or not weekdays
            or any(type(day) is not int or day < 0 or day > 6 for day in weekdays)
            or len(set(weekdays)) != len(weekdays)
        ):
            raise ValueError("每周计划必须至少选择一个有效星期")
        all_day = schedule.get("all_day")
        if not isinstance(all_day, bool):
            raise ValueError("每周计划的全天选项无效")
        normalized = {
            "type": "weekly",
            "weekdays": sorted(weekdays),
            "all_day": all_day,
        }
        if not all_day:
            start = _parse_time(schedule.get("start_time"), "开始时间")
            end = _parse_time(schedule.get("end_time"), "结束时间")
            if end <= start:
                raise ValueError("结束时间必须晚于开始时间")
            normalized["start_time"] = start.strftime("%H:%M")
            normalized["end_time"] = end.strftime("%H:%M")
        return normalized

    if schedule_type == "date_time":
        start_value = schedule.get("start")
        end_value = schedule.get("end")
        start = (
            _parse_datetime(start_value, "开始日期时间")
            if start_value not in (None, "") else None
        )
        end = (
            _parse_datetime(end_value, "结束日期时间")
            if end_value not in (None, "") else None
        )
        if start is not None and end is not None and end < start:
            raise ValueError("结束日期时间不能早于开始日期时间")
        if start is None and end is None:
            return {"type": "always"}
        normalized = {"type": "date_time"}
        if start is not None:
            normalized["start"] = start.isoformat(timespec="minutes")
        if end is not None:
            normalized["end"] = end.isoformat(timespec="minutes")
        return normalized

    raise ValueError("不支持的计划类型")


def schedule_is_active(schedule, now=None):
    normalized = normalize_schedule(schedule)
    if normalized is None or normalized["type"] == "always":
        return True
    now = now or datetime.now()

    if normalized["type"] == "weekly":
        if now.weekday() not in normalized["weekdays"]:
            return False
        if normalized["all_day"]:
            return True
        start = _parse_time(normalized["start_time"], "开始时间")
        end = _parse_time(normalized["end_time"], "结束时间")
        return start <= now.time() < end

    start = (
        _parse_datetime(normalized["start"], "开始日期时间")
        if "start" in normalized else None
    )
    end = (
        _parse_datetime(normalized["end"], "结束日期时间")
        if "end" in normalized else None
    )
    return (start is None or start <= now) and (end is None or now <= end)
