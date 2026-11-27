import unittest
from datetime import datetime

from codex.services.natural_schedule import parse_natural_task_schedule


class NaturalTaskScheduleTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 27, 7, 30)

    def test_tomorrow_uses_eight_am_and_removes_the_phrase(self):
        result = parse_natural_task_schedule("Pay the bill tomorrow", now=self.now)

        self.assertEqual(result["task_name"], "Pay the bill")
        self.assertEqual(result["schedule_action"], "once")
        self.assertEqual(result["schedule_at"], "2026-11-28T08:00")

    def test_relative_days_and_explicit_time_are_combined(self):
        result = parse_natural_task_schedule(
            "Submit report in 5 days at 3:15 pm", now=self.now
        )

        self.assertEqual(result["task_name"], "Submit report")
        self.assertEqual(result["schedule_at"], "2026-12-02T15:15")

    def test_relative_days_without_a_time_use_eight_am(self):
        result = parse_natural_task_schedule("Submit report in 5 days", now=self.now)

        self.assertEqual(result["schedule_at"], "2026-12-02T08:00")

    def test_relative_hours_preserve_the_relative_time(self):
        result = parse_natural_task_schedule("Check in 2 hours", now=self.now)

        self.assertEqual(result["task_name"], "Check")
        self.assertEqual(result["schedule_at"], "2026-11-27T09:30")

    def test_absolute_date_and_time_are_matched(self):
        result = parse_natural_task_schedule(
            "Review notes on December 4 at 4pm", now=self.now
        )

        self.assertEqual(result["task_name"], "Review notes")
        self.assertEqual(result["schedule_at"], "2026-12-04T16:00")

    def test_weekday_recurrence_selects_its_next_occurrence(self):
        result = parse_natural_task_schedule(
            "Review report every Monday, Wednesday and Friday at 9am",
            now=datetime(2026, 11, 27, 10, 0),
        )

        self.assertEqual(result["task_name"], "Review report")
        self.assertEqual(result["schedule_action"], "recurring")
        self.assertEqual(result["schedule_at"], "2026-11-30T09:00")
        self.assertEqual(result["recurrence_kind"], "weekly")
        self.assertEqual(result["weekdays"], [0, 2, 4])

    def test_every_weekday_includes_its_starting_day_if_time_is_upcoming(self):
        result = parse_natural_task_schedule(
            "Water plants every weekday at 8am", now=self.now
        )

        self.assertEqual(result["schedule_at"], "2026-11-27T08:00")
        self.assertEqual(result["weekdays"], [0, 1, 2, 3, 4])

    def test_multiple_date_phrases_are_not_guessed(self):
        result = parse_natural_task_schedule(
            "Call Alex tomorrow or Friday", now=self.now
        )

        self.assertIsNone(result)

    def test_date_only_uses_eight_am(self):
        result = parse_natural_task_schedule(
            "Pick up groceries 12/01", now=self.now
        )

        self.assertEqual(result["schedule_at"], "2026-12-01T08:00")


if __name__ == "__main__":
    unittest.main()
