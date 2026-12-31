import unittest

from mofid.login_form_probe import LOGIN_URL


class MofidLoginFormProbeTests(unittest.TestCase):
    def test_targets_official_unified_login_host(self):
        self.assertEqual(LOGIN_URL, "https://login.emofid.com/Login")

    def test_module_does_not_define_credential_or_submit_selectors(self):
        import inspect
        import mofid.login_form_probe as module
        source = inspect.getsource(module)
        self.assertNotIn(".fill(", source)
        self.assertNotIn(".click(", source)
        self.assertNotIn("input_value(", source)


if __name__ == "__main__":
    unittest.main()
