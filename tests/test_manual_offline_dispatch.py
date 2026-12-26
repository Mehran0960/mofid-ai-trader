import os
import sys
import types
import unittest
from unittest.mock import Mock, patch

from mofid.manual_offline_order import main


BASE_ENV = {
    "MOFID_CONFIRM_ORDER": "true",
    "GITHUB_ACTIONS": "true",
    "GITHUB_ACTOR": "Mehran0960",
    "GITHUB_RUN_ATTEMPT": "1",
    "GITHUB_REF": "refs/heads/main",
    "MOFID_OFFLINE_ORDER_QUANTITY": "4",
    # This is only the existing workflow's compatibility gate. The submitted
    # order price must come from the broker's prefilled UI field, not this value.
    "MOFID_OFFLINE_ORDER_PRICE_RIAL": "653490",
}


class ManualOfflineDispatchTests(unittest.TestCase):
    def test_existing_confirmed_workflow_routes_to_prefilled_price_submitter(self):
        mocked_main = Mock(return_value=0)
        fake_module = types.ModuleType("mofid.ayar_offline_submit")
        fake_module.main = mocked_main

        with patch.dict(os.environ, BASE_ENV, clear=True):
            with patch.dict(sys.modules, {"mofid.ayar_offline_submit": fake_module}):
                self.assertEqual(main(), 0)
                mocked_main.assert_called_once_with()
                self.assertEqual(
                    os.environ["MOFID_ORDER_CONFIRMATION_PHRASE"],
                    "REGISTER_ONE_AYAR_OFFLINE_TEST_ORDER",
                )
                self.assertEqual(os.environ["MOFID_AYAR_OFFLINE_BUDGET_TOMAN"], "200000")

    def test_missing_confirmation_blocks_before_import_or_submit(self):
        values = dict(BASE_ENV)
        values["MOFID_CONFIRM_ORDER"] = "false"
        mocked_main = Mock(return_value=0)
        fake_module = types.ModuleType("mofid.ayar_offline_submit")
        fake_module.main = mocked_main

        with patch.dict(os.environ, values, clear=True):
            with patch.dict(sys.modules, {"mofid.ayar_offline_submit": fake_module}):
                self.assertNotEqual(main(), 0)
                mocked_main.assert_not_called()

    def test_legacy_fixed_quantity_gate_blocks_unexpected_quantity(self):
        values = dict(BASE_ENV)
        values["MOFID_OFFLINE_ORDER_QUANTITY"] = "5"
        mocked_main = Mock(return_value=0)
        fake_module = types.ModuleType("mofid.ayar_offline_submit")
        fake_module.main = mocked_main

        with patch.dict(os.environ, values, clear=True):
            with patch.dict(sys.modules, {"mofid.ayar_offline_submit": fake_module}):
                self.assertNotEqual(main(), 0)
                mocked_main.assert_not_called()


if __name__ == "__main__":
    unittest.main()
