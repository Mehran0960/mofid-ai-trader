import os
import unittest
from unittest.mock import Mock, patch
import sys
import types

from mofid.manual_offline_order import main


class ManualOfflineDispatchTests(unittest.TestCase):
    def test_legacy_dispatch_is_hard_blocked_even_with_old_confirmation(self):
        env={
            "MOFID_CONFIRM_ORDER":"true",
            "GITHUB_ACTIONS":"true",
            "GITHUB_ACTOR":"Mehran0960",
            "GITHUB_RUN_ATTEMPT":"1",
            "GITHUB_REF":"refs/heads/main",
            "MOFID_OFFLINE_ORDER_QUANTITY":"4",
            "MOFID_OFFLINE_ORDER_PRICE_RIAL":"653490",
        }
        mocked_submit=Mock(return_value=0)
        fake=types.ModuleType("mofid.ayar_offline_submit")
        fake.main=mocked_submit
        with patch.dict(os.environ,env,clear=True):
            with patch.dict(sys.modules,{"mofid.ayar_offline_submit":fake}):
                self.assertNotEqual(main(),0)
                mocked_submit.assert_not_called()
                self.assertNotIn("MOFID_ORDER_CONFIRMATION_PHRASE",os.environ)


if __name__ == "__main__":
    unittest.main()
