"""Safe bridge from the pre-trade engine to the persistent order ledger.

This module can reserve an approved intent as PREPARED_NOT_SUBMITTED only.
It deliberately contains no broker submission, cancellation or amendment code.
"""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import datetime
import hashlib
import json
import re
from typing import Any, Protocol

from mofid.unified_order_engine import ExecutionEvidence, ExecutionPlan, OrderIntent


class LedgerClient(Protocol):
    def reserve_intent(self, intent: dict[str, Any]) -> dict[str, Any]: ...


def _jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_jsonable(item) for item in value]
    return value


def build_prepared_intent_payload(
    intent: OrderIntent,
    evidence: ExecutionEvidence,
    plan: ExecutionPlan,
    *,
    profile_id: str,
    profile_version: int,
    strategy: str,
) -> dict[str, Any]:
    """Build the ledger payload only after the common engine has passed it."""
    if plan.status != "PREPARED_NOT_SUBMITTED":
        raise ValueError("PRETRADE_GATE_DID_NOT_PREPARE_INTENT")
    if plan.can_submit is not False or plan.live_submission_enabled is not False:
        raise ValueError("LIVE_SUBMISSION_MUST_REMAIN_DISABLED")
    if plan.intent_id != intent.intent_id:
        raise ValueError("PLAN_INTENT_ID_MISMATCH")
    if plan.channel != intent.channel:
        raise ValueError("PLAN_CHANNEL_MISMATCH")
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", profile_id or ""):
        raise ValueError("FILTER_PROFILE_REFERENCE_REQUIRED")
    if not isinstance(profile_version, int) or isinstance(profile_version, bool) or profile_version < 1:
        raise ValueError("FILTER_PROFILE_VERSION_INVALID")
    if not isinstance(strategy, str) or not strategy.strip() or len(strategy) > 80:
        raise ValueError("STRATEGY_INVALID")

    if not is_dataclass(intent) or not is_dataclass(evidence):
        raise TypeError("EXPECTED_TYPED_ORDER_INTENT_AND_EXECUTION_EVIDENCE")

    evidence_document = _jsonable(asdict(evidence))
    evidence_digest = hashlib.sha256(
        json.dumps(evidence_document, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()

    return {
        "intent_id": intent.intent_id,
        "idempotency_key": intent.idempotency_key,
        "profile_id": profile_id,
        "profile_version": profile_version,
        "symbol": intent.symbol,
        "isin": intent.isin,
        "side": intent.side,
        "channel": intent.channel,
        "limit_price": intent.limit_price,
        "quantity": intent.quantity,
        "strategy": strategy.strip(),
        "evidence_sha256": evidence_digest,
        "pretrade_status": "PREPARED_NOT_SUBMITTED",
        "created_at": intent.created_at.isoformat(),
        "expires_at": intent.expires_at.isoformat(),
    }


def reserve_prepared_intent(
    client: LedgerClient,
    intent: OrderIntent,
    evidence: ExecutionEvidence,
    plan: ExecutionPlan,
    *,
    profile_id: str,
    profile_version: int,
    strategy: str,
) -> dict[str, Any]:
    """Persist a prepared intent; never treats it as a broker order."""
    payload = build_prepared_intent_payload(
        intent,
        evidence,
        plan,
        profile_id=profile_id,
        profile_version=profile_version,
        strategy=strategy,
    )
    return client.reserve_intent(payload)
