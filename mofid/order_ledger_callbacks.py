"""Adapters from the offline UI executor to the persistent Mofid order ledger."""
from __future__ import annotations

from typing import Any

from .order_ledger_client import MofidOrderLedgerClient


def build_execution_callbacks(client: MofidOrderLedgerClient):
    """Return callbacks that fail closed on non-atomic or duplicate responses."""
    def begin_submission(intent_id: str, idempotency_key: str) -> bool:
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
