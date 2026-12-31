import unittest

from mofid.broker_auth import is_authenticated_easytrader_shell


class BrokerAuthenticationShellTests(unittest.TestCase):
    def test_accepts_https_easytrader_origins_without_password_form(self):
        self.assertTrue(is_authenticated_easytrader_shell("https://d.easytrader.ir/", 0))
        self.assertTrue(is_authenticated_easytrader_shell("https://easytrader.ir/app", 0))

    def test_rejects_login_form_even_on_broker_origin(self):
        self.assertFalse(is_authenticated_easytrader_shell("https://d.easytrader.ir/", 1))

    def test_rejects_login_provider_and_lookalike_hosts(self):
        self.assertFalse(is_authenticated_easytrader_shell("https://login.emofid.com/Login", 0))
        self.assertFalse(is_authenticated_easytrader_shell("https://d.easytrader.ir.example.com/", 0))
        self.assertFalse(is_authenticated_easytrader_shell("http://d.easytrader.ir/", 0))

    def test_rejects_malformed_url_and_unknown_password_state(self):
        self.assertFalse(is_authenticated_easytrader_shell("not a url", 0))
        self.assertFalse(is_authenticated_easytrader_shell("https://d.easytrader.ir/", -1))


if __name__ == "__main__":
    unittest.main()
