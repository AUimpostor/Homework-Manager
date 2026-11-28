import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from assignment_schedule import normalize_schedule, schedule_is_active
import main


class AssignmentScheduleTests(unittest.TestCase):
    def test_weekly_all_day_is_active_only_on_selected_weekdays(self):
        schedule = {
            "type": "weekly",
            "weekdays": [0, 2],
            "all_day": True,
        }

        self.assertTrue(schedule_is_active(schedule, datetime(2024, 6, 3, 0, 0)))
        self.assertTrue(schedule_is_active(schedule, datetime(2024, 6, 5, 23, 59)))
        self.assertFalse(schedule_is_active(schedule, datetime(2024, 6, 4, 12, 0)))

    def test_weekly_time_range_includes_start_and_excludes_end(self):
        schedule = {
            "type": "weekly",
            "weekdays": [0],
            "all_day": False,
            "start_time": "08:30",
            "end_time": "15:00",
        }

        self.assertTrue(schedule_is_active(schedule, datetime(2024, 6, 3, 8, 30)))
        self.assertTrue(schedule_is_active(schedule, datetime(2024, 6, 3, 14, 59)))
        self.assertFalse(schedule_is_active(schedule, datetime(2024, 6, 3, 15, 0)))

    def test_date_time_interval_includes_both_endpoints(self):
        schedule = {
            "type": "date_time",
            "start": "2024-06-03T08:30",
            "end": "2024-06-03T15:00",
        }

        self.assertTrue(schedule_is_active(schedule, datetime(2024, 6, 3, 8, 30)))
        self.assertTrue(schedule_is_active(schedule, datetime(2024, 6, 3, 15, 0)))
        self.assertFalse(schedule_is_active(schedule, datetime(2024, 6, 3, 15, 0, 1)))

    def test_date_time_interval_supports_open_ended_boundaries(self):
        now = datetime(2024, 6, 3, 15, 0)
        self.assertTrue(schedule_is_active({"type": "date_time"}, now))
        self.assertTrue(schedule_is_active({
            "type": "date_time",
            "end": "2024-06-03T15:00",
        }, now))
        self.assertFalse(schedule_is_active({
            "type": "date_time",
            "end": "2024-06-03T14:59",
        }, now))
        self.assertTrue(schedule_is_active({
            "type": "date_time",
            "start": "2024-06-03T15:00",
        }, now))
        self.assertFalse(schedule_is_active({
            "type": "date_time",
            "start": "2024-06-03T15:01",
        }, now))

    def test_invalid_weekly_overnight_range_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "结束时间必须晚于开始时间"):
            normalize_schedule({
                "type": "weekly",
                "weekdays": [0],
                "all_day": False,
                "start_time": "22:00",
                "end_time": "02:00",
            })

    def test_invalid_date_time_range_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "结束日期时间不能早于开始日期时间"):
            normalize_schedule({
                "type": "date_time",
                "start": "2024-06-03T15:01",
                "end": "2024-06-03T15:00",
            })

    def test_runtime_persists_visibility_changes_and_notifies_once(self):
        source = {
            "maths": [
                {
                    "assignment": "Scheduled",
                    "hide": True,
                    "schedule": {
                        "type": "weekly",
                        "weekdays": [0],
                        "all_day": True,
                    },
                },
                {"assignment": "Manual", "hide": True},
            ]
        }
        with tempfile.TemporaryDirectory() as directory:
            assignment_file = Path(directory) / "assignment.json"
            assignment_file.write_text(json.dumps(source), encoding="utf-8")
            with patch.object(main, "ASSIGNMENT_FILE", assignment_file), patch.object(
                main, "notify_display_refresh"
            ) as notify:
                self.assertTrue(
                    main.update_scheduled_visibility(datetime(2024, 6, 3, 10, 0))
                )
                self.assertFalse(
                    main.update_scheduled_visibility(datetime(2024, 6, 3, 10, 0))
                )

            saved = json.loads(assignment_file.read_text(encoding="utf-8"))
            self.assertFalse(saved["maths"][0]["hide"])
            self.assertTrue(saved["maths"][1]["hide"])
            notify.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
