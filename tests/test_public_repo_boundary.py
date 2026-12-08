from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "cloudflare" / "migrations" / "0002_offline_intent_simulation.sql"
BOUNDARY = ROOT / "docs" / "PUBLIC-REPO-EXECUTION-BOUNDARY.md"


class PublicRepositoryBoundaryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = sqlite3.connect(":memory:")
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(MIGRATION.read_text(encoding="utf-8"))

    def tearDown(self) -> None:
        self.db.close()

    def _insert_intent(self, *, intent_id="i-1", key="idem-1", status="SIMULATED",
                       side="BUY") -> None:
        self.db.execute(
            """
            INSERT INTO offline_order_intents (
                intent_id, idempotency_key, created_at, expires_at, symbol,
                symbol_isin, side, limit_price, quantity, quote_observed_at,
                rationale_code, status, decision_code, simulated_notional
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (intent_id, key, "2026-12-08T07:00:00+03:30",
             "2026-12-08T08:00:00+03:30", "TEST", "IRTEST", side, 1000, 1,
             "2026-12-08T07:00:00+03:30", "TEST_SIGNAL", status, "PAPER_ONLY", 1000),
        )

    def test_schema_accepts_simulation_and_audit(self) -> None:
        self._insert_intent()
        self.db.execute(
            """
            INSERT INTO offline_intent_audit
            (event_id, intent_id, occurred_at, event_type, decision_code)
            VALUES (?, ?, ?, ?, ?)
            """,
            ("e-1", "i-1", "2026-12-08T07:00:01+03:30",
             "SIMULATION_COMPLETED", "PAPER_ONLY"),
        )
        self.assertEqual(
            self.db.execute("SELECT status FROM offline_order_intents").fetchone()[0],
            "SIMULATED",
        )

    def test_idempotency_key_is_unique(self) -> None:
        self._insert_intent()
        with self.assertRaises(sqlite3.IntegrityError):
            self._insert_intent(intent_id="i-2", key="idem-1")

    def test_non_simulation_execution_status_is_rejected(self) -> None:
        with self.assertRaises(sqlite3.IntegrityError):
            self._insert_intent(status="SUBMIT")

    def test_invalid_side_is_rejected(self) -> None:
        with self.assertRaises(sqlite3.IntegrityError):
            self._insert_intent(side="SHORT")

    def test_public_boundary_forbids_broker_secrets_and_writes(self) -> None:
        text = BOUNDARY.read_text(encoding="utf-8")
        self.assertIn("Never add Mofid username, password", text)
        self.assertIn("must not receive broker secrets", text)
        self.assertIn("broker order submission or cancellation", text.lower())


if __name__ == "__main__":
    unittest.main()
