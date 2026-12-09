import unittest
from datetime import datetime, timezone

from mofid.account_schedule import (
    in_account_snapshot_window,
    manual_readonly_preflight_enabled,
)


class AccountSnapshotScheduleTests(unittest.TestCase):
    def test_window_opens_at_1205_and_closes_at_1220_tehran(self):
        self.assertTrue(in_account_snapshot_window(datetime(2026, 12, 9, 12, 5)))
        self.assertTrue(in_account_snapshot_window(datetime(2026, 12, 9, 12, 20)))
        self.assertFalse(in_account_snapshot_window(datetime(2026, 12, 9, 12, 4, 59)))
        self.assertFalse(in_account_snapshot_window(datetime(2026, 12, 9, 12, 20, 1)))

    def test_all_tehran_trading_days_are_allowed_inside_the_window(self):
        for day in (5, 6, 7, 8, 9):
            with self.subTest(day=day):
                self.assertTrue(in_account_snapshot_window(datetime(2026, 12, day, 12, 10)))

    def test_window_is_closed_outside_the_tehran_trading_week(self):
        self.assertFalse(in_account_snapshot_window(datetime(2026, 12, 10, 12, 10)))
        self.assertFalse(in_account_snapshot_window(datetime(2026, 12, 11, 12, 10)))

    def test_aware_utc_time_is_converted_to_tehran(self):
        self.assertTrue(in_account_snapshot_window(datetime(2026, 12, 9, 8, 40, tzinfo=timezone.utc)))
        self.assertFalse(in_account_snapshot_window(datetime(2026, 12, 9, 8, 55, tzinfo=timezone.utc)))

    def test_manual_override_is_only_for_explicit_workflow_dispatch(self):
        self.assertTrue(manual_readonly_preflight_enabled("workflow_dispatch", "true"))
        self.assertTrue(manual_readonly_preflight_enabled("workflow_dispatch", "1"))
        self.assertFalse(manual_readonly_preflight_enabled("schedule", "true"))
        self.assertFalse(manual_readonly_preflight_enabled("push", "true"))
        self.assertFalse(manual_readonly_preflight_enabled("workflow_dispatch", "false"))


if __name__ == "__main__":
    unittest.main()
