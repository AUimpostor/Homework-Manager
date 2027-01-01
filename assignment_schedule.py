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

import math
import re
from datetime import datetime, time, timedelta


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
    return schedule_state(schedule, now or datetime.now())[0]


class ScheduleEvaluation:
    """复用同一时刻对同一计划对象的计算结果"""

    def __init__(self, now):
        self.now = now
        self._states = {}

    def state(self, schedule):
        key = id(schedule)
        cached = self._states.get(key)
        if cached is not None and cached[0] is schedule:
            return cached[1]
        result = schedule_state(schedule, self.now)
        self._states[key] = (schedule, result)
        return result


def assignment_is_visible(entry, now=None, *, evaluation=None):
    """计划优先于旧档案中缓存的 hide，只有无计划作业使用手动隐藏状态"""
    schedule = entry.get("schedule")
    if schedule is None:
        return not entry.get("hide", False)
    return evaluation.state(schedule)[0] if evaluation is not None else schedule_is_active(schedule, now)


def visible_assignment_sections(groups, names, *, now=None, strict=False, include_subject_id=False, evaluation=None):
    """预览和推送跳过异常分组，作业浮窗严格检查分组结构"""
    now = now or datetime.now()
    sections = []
    for subject_work in groups:
        if not isinstance(subject_work, dict):
            if strict:
                raise ValueError("assignment.json 中的每个科目必须是 JSON 对象")
            continue

        for subject, entries in subject_work.items():
            if not isinstance(entries, list):
                if strict:
                    raise ValueError("科目作业必须是 JSON 数组")
                continue

            assignments = []
            for assignment in entries:
                if isinstance(assignment, str) and assignment.strip():
                    assignments.append({"assignment": assignment.strip()})
                elif isinstance(assignment, dict):
                    text = assignment.get("assignment")
                    has_text = isinstance(text, str) and text.strip()
                    # 浮窗先跳过空正文，预览和推送仍校验这些条目的计划
                    if strict and not has_text:
                        continue
                    if assignment_is_visible(assignment, now, evaluation=evaluation) and has_text:
                        assignments.append({
                            "assignment": text.strip(),
                            "hide_marker": assignment.get("hide_marker") is True,
                            "exclude_from_numbering": assignment.get("exclude_from_numbering") is True,
                            "secondary": assignment.get("secondary", False) is True,
                        })
            if assignments:
                subject_name = names.get(subject, subject)
                section = (subject_name, assignments)
                sections.append((*section, subject) if include_subject_id else section)

    return sections


def schedule_snapshot(groups, now, *, evaluation=None):
    """返回计划状态和下次检查的毫秒间隔，供浮窗和编辑器比较内存快照"""
    states = {}
    delay = None
    for group in groups:
        for subject, entries in group.items():
            for index, entry in enumerate(entries):
                if not isinstance(entry, dict) or entry.get("schedule") is None:
                    continue
                schedule = entry["schedule"]
                active, boundary = (evaluation.state(schedule) if evaluation is not None
                                    else schedule_state(schedule, now))
                if schedule["type"] == "always":
                    continue
                states[subject, index] = active
                # 休眠或系统时钟调整后最多等待 30 秒，临近边界时精确唤醒
                if delay is None:
                    delay = 30000
                if boundary is not None:
                    delay = min(delay, max(1, math.ceil((boundary - now).total_seconds() * 1000)))
    return states, delay


def schedule_state(schedule, now):
    """返回当前可见性和下一次需要检查的本地时间"""
    normalized = normalize_schedule(schedule)
    if normalized is None or normalized["type"] == "always":
        return True, None

    if normalized["type"] == "weekly":
        midnight = datetime.combine(now.date(), time.min)
        tomorrow = midnight + timedelta(days=1)
        if now.weekday() not in normalized["weekdays"]:
            return False, tomorrow
        if normalized["all_day"]:
            return True, tomorrow
        start = time.fromisoformat(normalized["start_time"])
        end = time.fromisoformat(normalized["end_time"])
        if now.time() < start:
            return False, datetime.combine(now.date(), start)
        if now.time() < end:
            return True, datetime.combine(now.date(), end)
        return False, tomorrow

    if "start" in normalized:
        start = datetime.fromisoformat(normalized["start"])
        if now < start:
            return False, start
    if "end" in normalized:
        end = datetime.fromisoformat(normalized["end"])
        if now > end:
            return False, None
        return True, end + timedelta(microseconds=1)
    return True, None
