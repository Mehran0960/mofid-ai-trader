import unittest

from mofid.auto_order_control import (
    AutomationControlError,
    run_control,
)


class FakeClient:
    def __init__(self):
        self.calls = []
    def status(self):
        self.calls.append(("status",))
        return {"active_filter_profile": {"profile_id": "main_filters", "version": 3}}
    def enable_continuous_automation(self, profile_id, version, *, reason, confirm):
        self.calls.append(("enable", profile_id, version, reason, confirm))
        return {
            "ok": True,
            "continuous_automation_enabled": True,
            "live_submission_enabled": False,
            "global_kill_switch_active": True,
        }
    def disable_continuous_automation(self, *, reason, confirm):
        self.calls.append(("disable", reason, confirm))
        return {
            "ok": True,
            "continuous_automation_enabled": False,
            "live_submission_enabled": False,
            "global_kill_switch_active": True,
            "broker_orders_cancelled": False,
        }


def owner_env(**overrides):
    env = {
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_ACTOR": "Mehran0960",
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_WORKFLOW_REF": "Mehran0960/mofid-ai-trader/.github/workflows/mofid-automatic-order-runner.yml@refs/heads/main",
        "MOFID_AUTOMATION_ACTION": "enable",
        "MOFID_AUTOMATION_CONFIRMATION": "ENABLE_CONTINUOUS_MOFID_AUTOMATION",
        "MOFID_AUTOMATION_PROFILE_ID": "main_filters",
        "MOFID_AUTOMATION_PROFILE_VERSION": "3",
    }
    env.update(overrides)
    return env


class AutoOrderControlTests(unittest.TestCase):
    def test_enable_requires_explicit_owner_manual_dispatch_and_active_profile(self):
        client = FakeClient()
        result = run_control(owner_env(), client=client)
        self.assertTrue(result["continuous_automation_enabled"])
        self.assertFalse(result["live_submission_enabled"])
        self.assertTrue(result["global_kill_switch_active"])
        self.assertFalse(result["first_order_submitted"])
        self.assertEqual(["status", "enable"], [call[0] for call in client.calls])

    def test_disable_is_fail_safe_and_restores_global_kill_switch(self):
        client = FakeClient()
        result = run_control(owner_env(
            MOFID_AUTOMATION_ACTION="disable",
            MOFID_AUTOMATION_CONFIRMATION="DISABLE_CONTINUOUS_MOFID_AUTOMATION",
        ), client=client)
        self.assertFalse(result["continuous_automation_enabled"])
        self.assertFalse(result["live_submission_enabled"])
        self.assertTrue(result["global_kill_switch_active"])
        self.assertFalse(result["broker_orders_cancelled"])
        self.assertEqual("disable", client.calls[0][0])

    def test_enable_rejects_non_owner_wrong_branch_or_rerun(self):
        for change in (
            {"GITHUB_ACTOR": "someone-else"},
            {"GITHUB_REF": "refs/heads/feature"},
            {"GITHUB_RUN_ATTEMPT": "2"},
            {"GITHUB_EVENT_NAME": "schedule"},
        ):
            with self.subTest(change=change):
                with self.assertRaises(AutomationControlError):
                    run_control(owner_env(**change), client=FakeClient())

    def test_enable_rejects_missing_confirmation_and_profile_mismatch(self):
        client = FakeClient()
        with self.assertRaisesRegex(AutomationControlError, "CONFIRMATION_REQUIRED"):
            run_control(owner_env(MOFID_AUTOMATION_CONFIRMATION=""), client=client)
        client = FakeClient()
        with self.assertRaisesRegex(AutomationControlError, "REQUESTED_PROFILE_IS_NOT_ACTIVE"):
            run_control(owner_env(MOFID_AUTOMATION_PROFILE_VERSION="2"), client=client)
        self.assertEqual(["status"], [call[0] for call in client.calls])

    def test_disable_requires_its_own_confirmation(self):
        with self.assertRaisesRegex(AutomationControlError, "DISABLE_CONFIRMATION_REQUIRED"):
            run_control(owner_env(
                MOFID_AUTOMATION_ACTION="disable",
                MOFID_AUTOMATION_CONFIRMATION="ENABLE_CONTINUOUS_MOFID_AUTOMATION",
            ), client=FakeClient())


if __name__ == "__main__":
    unittest.main()
