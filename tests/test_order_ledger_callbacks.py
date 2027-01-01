import unittest

from mofid.order_ledger_callbacks import build_execution_callbacks


class FakeLedgerClient:
    def __init__(self):
        self.begin_result = {"ok": True, "duplicate": False, "status": "SUBMITTING"}
        self.broker_args = None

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
        self.assertTrue(begin("intent_00000001", "a" * 64))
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
            self.assertFalse(begin("intent_00000001", "a" * 64))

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
