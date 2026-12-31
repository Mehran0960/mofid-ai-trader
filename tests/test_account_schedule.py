import unittest
from datetime import datetime, timezone

from mofid.account_schedule import (
    in_account_snapshot_window,
    manual_readonly_preflight_enabled,
)


class AccountSnapshotScheduleTests(unittest.TestCase):
    def test_window_opens_at_1810_and_closes_at_2355_tehran(self):
        self.assertTrue(in_account_snapshot_window(datetime(2026, 12, 9, 18, 10)))
        self.assertTrue(in_account_snapshot_window(datetime(2026, 12, 9, 23, 55)))
        self.assertFalse(in_account_snapshot_window(datetime(2026, 12, 9, 18, 9, 59)))
        self.assertFalse(in_account_snapshot_window(datetime(2026, 12, 9, 23, 55, 1)))

    def test_all_tehran_trading_days_are_allowed_inside_the_window(self):
        for day in (5, 6, 7, 8, 9):
            with self.subTest(day=day):
                self.assertTrue(in_account_snapshot_window(datetime(2026, 12, day, 20, 0)))

    def test_window_is_closed_outside_the_tehran_trading_week(self):
        self.assertFalse(in_account_snapshot_window(datetime(2026, 12, 10, 20, 0)))
        self.assertFalse(in_account_snapshot_window(datetime(2026, 12, 11, 20, 0)))

    def test_aware_utc_time_is_converted_to_tehran(self):
        self.assertTrue(in_account_snapshot_window(datetime(2026, 12, 9, 14, 40, tzinfo=timezone.utc)))
        self.assertTrue(in_account_snapshot_window(datetime(2026, 12, 9, 20, 25, tzinfo=timezone.utc)))
        self.assertFalse(in_account_snapshot_window(datetime(2026, 12, 9, 14, 39, 59, tzinfo=timezone.utc)))
        self.assertFalse(in_account_snapshot_window(datetime(2026, 12, 9, 20, 25, 1, tzinfo=timezone.utc)))

    def test_manual_override_is_only_for_explicit_owner_triggered_events(self):
        self.assertTrue(manual_readonly_preflight_enabled("workflow_dispatch", "true"))
        self.assertTrue(manual_readonly_preflight_enabled("workflow_dispatch", "1"))
        self.assertTrue(manual_readonly_preflight_enabled("push", "true"))
        self.assertTrue(manual_readonly_preflight_enabled("push", "yes"))
        self.assertFalse(manual_readonly_preflight_enabled("schedule", "true"))
        self.assertFalse(manual_readonly_preflight_enabled("push", "false"))
        self.assertFalse(manual_readonly_preflight_enabled("workflow_dispatch", "false"))


if __name__ == "__main__":
    unittest.main()
