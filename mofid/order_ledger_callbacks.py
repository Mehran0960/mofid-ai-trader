"""Adapters from the offline UI executor to the persistent Mofid order ledger."""
from __future__ import annotations

from typing import Any

from .order_ledger_client import MofidOrderLedgerClient


def build_execution_callbacks(client: MofidOrderLedgerClient):
    """Return callbacks that fail closed on non-atomic or duplicate responses."""
    def begin_submission(intent_id: str, idempotency_key: str, plan: Any) -> bool:
        current = client.get_intent(intent_id)
        stored = current.get("intent") if current.get("ok") is True else None
        if not isinstance(stored, dict):
            return False
        expected = {
            "intent_id": intent_id,
            "idempotency_key": idempotency_key,
            "profile_id": getattr(plan, "profile_id", None),
            "profile_version": getattr(plan, "profile_version", None),
            "symbol": getattr(plan, "symbol", None),
            "isin": getattr(plan, "isin", None),
            "side": getattr(plan, "side", None),
            "channel": getattr(plan, "channel", None),
            "limit_price": getattr(plan, "price_rial", None),
            "quantity": getattr(plan, "quantity", None),
        }
        if any(stored.get(key) != value for key, value in expected.items()):
            return False
        if stored.get("status") != "PREPARED_NOT_SUBMITTED":
            return False
        result = client.begin_submission(intent_id, idempotency_key)
        return (
            result.get("ok") is True
            and result.get("duplicate") is False
            and result.get("status") == "SUBMITTING"
        )

    def record_result(
        intent_id: str,
        status: str,
        reason_code: str,
        broker_order_id: str | None = None,
    ) -> dict[str, Any]:
        return client.record_broker_result(
            intent_id,
            status,
            reason_code,
            broker_order_id,
        )

    return begin_submission, record_result
