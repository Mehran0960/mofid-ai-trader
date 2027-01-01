import unittest

from mofid.order_ledger_callbacks import build_execution_callbacks


class FakeLedgerClient:
    def __init__(self):
        self.begin_result = {"ok": True, "duplicate": False, "status": "SUBMITTING"}
        self.broker_args = None
        self.intent = {
            "intent_id": "intent_00000001",
            "idempotency_key": "a" * 64,
            "profile_id": "gold_rules_01",
            "profile_version": 1,
            "symbol": "عیار",
            "isin": "IRO3AYAR0001",
            "side": "BUY",
            "channel": "offline",
            "limit_price": 100000,
            "quantity": 2,
            "status": "PREPARED_NOT_SUBMITTED",
        }

    def get_intent(self, intent_id):
        return {"ok": True, "intent": self.intent}
    def begin_submission(self, intent_id, idempotency_key):
        self.begin_args = (intent_id, idempotency_key)
        return self.begin_result

    def record_broker_result(self, *args):
        self.broker_args = args
        return {"ok": True, "status": args[1]}


class OrderLedgerCallbackTests(unittest.TestCase):
    def test_begin_callback_requires_new_atomic_transition(self):
        client = FakeLedgerClient()
        begin, _ = build_execution_callbacks(client)
        plan = type("Plan", (), {
            "profile_id": "gold_rules_01", "profile_version": 1,
            "symbol": "عیار", "isin": "IRO3AYAR0001", "side": "BUY",
            "channel": "offline", "price_rial": 100000, "quantity": 2,
        })()
        self.assertTrue(begin("intent_00000001", "a" * 64, plan))
        self.assertEqual(
            ("intent_00000001", "a" * 64),
            client.begin_args,
        )

    def test_duplicate_or_non_submitting_begin_never_authorizes_click(self):
        for result in (
            {"ok": True, "duplicate": True, "status": "SUBMITTING"},
            {"ok": True, "duplicate": False, "status": "PREPARED_NOT_SUBMITTED"},
            {"ok": False, "error": "LIVE_EXECUTION_NOT_ARMED"},
        ):
            client = FakeLedgerClient()
            client.begin_result = result
            begin, _ = build_execution_callbacks(client)
            plan = type("Plan", (), {
                "profile_id": "gold_rules_01", "profile_version": 1,
                "symbol": "عیار", "isin": "IRO3AYAR0001", "side": "BUY",
                "channel": "offline", "price_rial": 100000, "quantity": 2,
            })()
            self.assertFalse(begin("intent_00000001", "a" * 64, plan))

    def test_ledger_intent_must_exactly_match_the_plan(self):
        client = FakeLedgerClient()
        client.intent["quantity"] = 1
        begin, _ = build_execution_callbacks(client)
        plan = type("Plan", (), {
            "profile_id": "gold_rules_01", "profile_version": 1,
            "symbol": "عیار", "isin": "IRO3AYAR0001", "side": "BUY",
            "channel": "offline", "price_rial": 100000, "quantity": 2,
        })()
        self.assertFalse(begin("intent_00000001", "a" * 64, plan))
        self.assertIsNone(getattr(client, "begin_args", None))

    def test_broker_order_id_is_persisted_after_reconciliation(self):
        client = FakeLedgerClient()
        _, record = build_execution_callbacks(client)
        result = record(
            "intent_00000001",
            "ACKNOWLEDGED",
            "BROKER_OFFLINE_DRAFT_RECONCILED",
            "draft-123",
        )
        self.assertTrue(result["ok"])
        self.assertEqual(
            (
                "intent_00000001",
                "ACKNOWLEDGED",
                "BROKER_OFFLINE_DRAFT_RECONCILED",
                "draft-123",
            ),
            client.broker_args,
        )


if __name__ == "__main__":
    unittest.main()
