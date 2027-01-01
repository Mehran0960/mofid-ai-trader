"""Owner-dispatched, one-shot offline BUY through Mofid's visible UI.

This workflow is separate from the scheduled supervisor. It accepts one exact
ISIN already held in the Mofid portfolio, reads and preserves the broker's
offline-ticket prefilled price, caps the value at 200,000 toman, and uses an
isolated ledger grant while the global automatic-execution kill switch stays
active. It never uses an MTS order-write endpoint and never retries an uncertain
broker click.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Mapping

from .auto_order_broker_snapshot import BrokerSnapshotError, MofidBrokerSession
from .auto_order_ui_executor import ExecutionAuthority, execute_offline_buy_once
from .one_shot_order_policy import validate_one_shot_identity
from .order_ledger_client import MofidOrderLedgerClient, OrderLedgerError


CONFIRMATION = "AUTHORIZE_ONE_OFFLINE_BUY_ORDER"
MAX_BUDGET_TOMAN = 200_000
MIN_BUDGET_TOMAN = 100_000
CASH_RESERVE_PCT = 15.0
FEE_BUFFER_PCT = 1.0
AUTHORIZATION_TTL_SECONDS = 240
MAX_OPEN_ORDERS = 20
MAX_ORDERS_PER_DAY = 20
TERMINAL_STATES = frozenset({"FILLED", "REJECTED", "CANCELLED", "EXPIRED"})


class OneShotOrderRunError(RuntimeError):
    """Sanitized, non-sensitive one-shot workflow error."""


def _positive_int(value: object, field: str) -> int:
    if isinstance(value, bool):
        raise OneShotOrderRunError(field + "_INVALID")
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        raise OneShotOrderRunError(field + "_INVALID") from None
    if parsed <= 0 or str(parsed) != str(value).strip():
        raise OneShotOrderRunError(field + "_INVALID")
    return parsed


def calculate_budget_quantity(
    *,
    budget_toman: int,
    broker_prefilled_price_rial: int,
    minimum_quantity: int,
    maximum_quantity: int,
    minimum_notional_rial: int,
    fee_buffer_pct: float = FEE_BUFFER_PCT,
) -> int:
    """Size a BUY from the broker-prefilled price without exceeding the budget."""
    values = (budget_toman, broker_prefilled_price_rial, minimum_quantity, maximum_quantity, minimum_notional_rial)
    if any(isinstance(v, bool) or not isinstance(v, int) or v <= 0 for v in values):
        raise OneShotOrderRunError("BROKER_BUDGET_OR_LOT_LIMIT_INVALID")
    if maximum_quantity < minimum_quantity:
        raise OneShotOrderRunError("BROKER_LOT_LIMIT_RANGE_INVALID")
    if (
        isinstance(fee_buffer_pct, bool)
        or not isinstance(fee_buffer_pct, (int, float))
        or not math.isfinite(float(fee_buffer_pct))
        or not 0 <= float(fee_buffer_pct) <= 5
    ):
        raise OneShotOrderRunError("FEE_BUFFER_INVALID")
    divisor = broker_prefilled_price_rial * (1.0 + float(fee_buffer_pct) / 100.0)
    quantity = min(math.floor((budget_toman * 10) / divisor), maximum_quantity)
    if quantity < minimum_quantity:
        raise OneShotOrderRunError("BUDGET_CANNOT_REACH_BROKER_MINIMUM_QUANTITY")
    notional_rial = broker_prefilled_price_rial * quantity
    if notional_rial < minimum_notional_rial:
        raise OneShotOrderRunError("ORDER_BELOW_BROKER_MINIMUM_NOTIONAL")
    if notional_rial > budget_toman * 10:
        raise OneShotOrderRunError("ORDER_EXCEEDS_REQUESTED_BUDGET")
    return quantity


def build_offline_buy_material(
    snapshot: Mapping[str, Any],
    *,
    budget_toman: int,
    run_id: str,
    now: datetime | None = None,
) -> tuple[dict[str, Any], SimpleNamespace, dict[str, int]]:
    """Build the exact ledger request, local plan and UI limits from a read-only snapshot."""
    if not isinstance(snapshot, Mapping):
        raise OneShotOrderRunError("BROKER_SNAPSHOT_INVALID")
    if (
        isinstance(budget_toman, bool)
        or not isinstance(budget_toman, int)
        or not MIN_BUDGET_TOMAN <= budget_toman <= MAX_BUDGET_TOMAN
    ):
        raise OneShotOrderRunError("BUDGET_MUST_BE_BETWEEN_100000_AND_200000_TOMAN")
    if not re.fullmatch(r"[0-9]{6,20}", str(run_id or "")):
        raise OneShotOrderRunError("GITHUB_RUN_ID_INVALID")
    if snapshot.get("authenticated") is not True:
        raise OneShotOrderRunError("BROKER_SESSION_NOT_VERIFIED")
    if snapshot.get("instrument_verified") is not True or snapshot.get("instrument_active") is not True:
        raise OneShotOrderRunError("BROKER_INSTRUMENT_NOT_VERIFIED_ACTIVE")
    if snapshot.get("held_in_portfolio") is not True:
        raise OneShotOrderRunError("INSTRUMENT_NOT_HELD_IN_MOFID_PORTFOLIO")
    _positive_int(snapshot.get("total_holding_quantity"), "PORTFOLIO_HOLDING_QUANTITY")
    if str(snapshot.get("market_state") or "") != "CLOSED":
        raise OneShotOrderRunError("OFFLINE_ORDER_REQUIRES_CLOSED_MARKET")
    supported = snapshot.get("supported_channels")
    if not isinstance(supported, (list, tuple, set)) or "offline" not in {
        str(item).strip().lower() for item in supported
    }:
        raise OneShotOrderRunError("BROKER_OFFLINE_ROUTE_NOT_VERIFIED")
    if snapshot.get("online_order_book_verified") is not True:
        raise OneShotOrderRunError("ONLINE_ORDER_BOOK_NOT_VERIFIED")
    if snapshot.get("offline_order_book_verified") is not True:
        raise OneShotOrderRunError("OFFLINE_ORDER_BOOK_NOT_VERIFIED")

    isin = str(snapshot.get("isin") or "").strip().upper()
    symbol = str(snapshot.get("symbol") or "").strip()
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{10}", isin) or not symbol:
        raise OneShotOrderRunError("BROKER_INSTRUMENT_IDENTITY_INVALID")
    rows = snapshot.get("active_orders")
    if not isinstance(rows, list):
        raise OneShotOrderRunError("BROKER_ORDER_BOOK_INVALID")
    for row in rows:
        if not isinstance(row, Mapping):
            raise OneShotOrderRunError("BROKER_ORDER_BOOK_ROW_INVALID")
        if str(row.get("isin") or "").strip().upper() == isin:
            state = str(row.get("state") or "").strip().upper()
            if state not in TERMINAL_STATES:
                raise OneShotOrderRunError("EXISTING_OR_AMBIGUOUS_ORDER_FOR_SYMBOL")

    price = _positive_int(snapshot.get("broker_prefilled_price_rial"), "BROKER_PREFILLED_PRICE")
    low = _positive_int(snapshot.get("low_allowed_price_rial"), "LOW_ALLOWED_PRICE")
    high = _positive_int(snapshot.get("high_allowed_price_rial"), "HIGH_ALLOWED_PRICE")
    tick = _positive_int(snapshot.get("price_tick_size_rial"), "PRICE_TICK_SIZE")
    minimum = _positive_int(snapshot.get("min_quantity"), "MINIMUM_QUANTITY")
    maximum = _positive_int(snapshot.get("max_quantity"), "MAXIMUM_QUANTITY")
    min_notional = _positive_int(snapshot.get("minimum_notional_rial"), "MINIMUM_NOTIONAL")
    if high < low or maximum < minimum:
        raise OneShotOrderRunError("BROKER_PRICE_OR_LOT_RANGE_INVALID")
    if not low <= price <= high or price % tick:
        raise OneShotOrderRunError("BROKER_PREFILLED_PRICE_OUTSIDE_VALID_BAND")

    quantity = calculate_budget_quantity(
        budget_toman=budget_toman,
        broker_prefilled_price_rial=price,
        minimum_quantity=minimum,
        maximum_quantity=maximum,
        minimum_notional_rial=min_notional,
    )
    notional_toman = price * quantity / 10.0
    cash = snapshot.get("available_cash_toman")
    if (
        isinstance(cash, bool)
        or not isinstance(cash, (int, float))
        or not math.isfinite(float(cash))
        or float(cash) <= 0
    ):
        raise OneShotOrderRunError("AVAILABLE_CASH_UNVERIFIED")
    if notional_toman * (1.0 + FEE_BUFFER_PCT / 100.0) > float(cash) * (1.0 - CASH_RESERVE_PCT / 100.0):
        raise OneShotOrderRunError("ORDER_WOULD_BREACH_CASH_RESERVE")

    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise OneShotOrderRunError("CURRENT_TIMEZONE_INVALID")
    created_at = current.astimezone(timezone.utc)
    expires_at = created_at + timedelta(seconds=AUTHORIZATION_TTL_SECONDS)
    request_id = "oneshot_" + str(run_id)
    idempotency_key = "mofid-one-shot:" + str(run_id) + ":" + isin
    evidence = {
        "symbol": symbol, "isin": isin, "side": "BUY", "channel": "offline",
        "market_state": "CLOSED", "broker_prefilled_price_rial": price,
        "quantity": quantity, "budget_toman": budget_toman,
        "low_allowed_price_rial": low, "high_allowed_price_rial": high,
        "price_tick_size_rial": tick, "minimum_notional_rial": min_notional,
        "total_holding_quantity": int(snapshot["total_holding_quantity"]),
        "observed_at": str(snapshot.get("observed_at") or ""),
        "online_order_book_verified": True, "offline_order_book_verified": True,
    }
    evidence_sha256 = hashlib.sha256(
        json.dumps(evidence, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    decision = validate_one_shot_identity(
        symbol=symbol, isin=isin, side="BUY", channel="offline",
        quantity=quantity, price_rial=price,
    )
    if not decision.allowed:
        raise OneShotOrderRunError(decision.reason_code)

    request = {
        "request_id": request_id, "idempotency_key": idempotency_key,
        "symbol": symbol, "isin": isin, "side": "BUY", "channel": "offline",
        "limit_price": price, "quantity": quantity, "price_policy": "broker_prefilled",
        "evidence_sha256": evidence_sha256, "created_at": created_at.isoformat(),
        "expires_at": expires_at.isoformat(),
        "confirmation": "AUTHORIZE_EXACTLY_ONE_MOFID_ORDER",
    }
    plan = SimpleNamespace(
        status="PREPARED_NOT_SUBMITTED", channel="offline", side="BUY",
        price_policy="broker_prefilled", intent_id=request_id,
        idempotency_key=idempotency_key, isin=isin, symbol=symbol,
        price_rial=price, quantity=quantity, max_order_value_toman=budget_toman,
        max_orders_per_day=MAX_ORDERS_PER_DAY, max_open_orders=MAX_OPEN_ORDERS,
        cash_reserve_pct=CASH_RESERVE_PCT, fee_buffer_pct=FEE_BUFFER_PCT,
    )
    limits = {
        "low_allowed_price": low, "high_allowed_price": high,
        "price_tick_size": tick, "min_quantity": minimum, "max_quantity": maximum,
    }
    return request, plan, limits


def _require_owner_dispatch(environ: Mapping[str, str]) -> None:
    if environ.get("GITHUB_REF") != "refs/heads/main":
        raise OneShotOrderRunError("ONE_SHOT_WORKFLOW_MUST_RUN_FROM_MAIN")
    if environ.get("GITHUB_ACTOR") != "Mehran0960":
        raise OneShotOrderRunError("ONE_SHOT_OWNER_ONLY")
    if environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch":
        raise OneShotOrderRunError("ONE_SHOT_MANUAL_DISPATCH_ONLY")
    if environ.get("GITHUB_RUN_ATTEMPT") != "1":
        raise OneShotOrderRunError("ONE_SHOT_WORKFLOW_RERUN_DISABLED")
    if environ.get("MOFID_ONE_SHOT_CONFIRMATION") != CONFIRMATION:
        raise OneShotOrderRunError("ONE_SHOT_EXPLICIT_CONFIRMATION_REQUIRED")


def run_one_shot_offline_buy(environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    env = os.environ if environ is None else environ
    _require_owner_dispatch(env)
    username = str(env.get("MOFID_USERNAME") or "")
    password = str(env.get("MOFID_PASSWORD") or "")
    isin = str(env.get("MOFID_ONE_SHOT_ISIN") or "").strip().upper()
    if not username or not password:
        raise OneShotOrderRunError("MOFID_CREDENTIALS_MISSING")
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{10}", isin):
        raise OneShotOrderRunError("MOFID_ONE_SHOT_ISIN_INVALID")
    try:
        budget = int(str(env.get("MOFID_ONE_SHOT_BUDGET_TOMAN") or MAX_BUDGET_TOMAN))
    except (TypeError, ValueError, OverflowError):
        raise OneShotOrderRunError("MOFID_ONE_SHOT_BUDGET_INVALID") from None
    run_id = str(env.get("GITHUB_RUN_ID") or "")

    ledger = MofidOrderLedgerClient()
    control = ledger.status()
    if control.get("live_submission_enabled") is not False or control.get("global_kill_switch_active") is not True:
        raise OneShotOrderRunError("GLOBAL_KILL_SWITCH_MUST_REMAIN_ACTIVE")

    with MofidBrokerSession(username, password, headless=True) as broker:
        observed = broker.snapshot(isin, side="BUY", inspect_ui=True)
        request, plan, broker_limits = build_offline_buy_material(
            observed, budget_toman=budget, run_id=run_id
        )
        authorization = ledger.authorize_one_shot_order(request)
        if (
            authorization.get("ok") is not True
            or authorization.get("duplicate") is not False
            or authorization.get("status") != "AUTHORIZED"
            or not re.fullmatch(r"[a-f0-9]{64}", str(authorization.get("fingerprint") or ""))
            or authorization.get("global_kill_switch_unchanged") is not True
        ):
            raise OneShotOrderRunError("ONE_SHOT_LEDGER_AUTHORIZATION_REJECTED")
        fingerprint = str(authorization["fingerprint"])

        def begin_submission(intent_id: str, idempotency_key: str, _plan: Any) -> bool:
            result = ledger.begin_one_shot_order(intent_id, idempotency_key, fingerprint)
            return result.get("ok") is True and result.get("duplicate") is False and result.get("status") == "SUBMITTING"

        def record_result(intent_id: str, to_status: str, reason_code: str, broker_order_id: str | None = None) -> None:
            result = ledger.record_one_shot_order_result(intent_id, to_status, reason_code, broker_order_id)
            if result.get("ok") is not True:
                raise OrderLedgerError("One-shot broker result could not be persisted")

        authority = ExecutionAuthority(
            live_submission_enabled=False, global_kill_switch_active=True,
            active_profile_matches=False, broker_session_verified=True,
            order_route_verified=True, one_shot_order_authorized=True,
        )
        outcome = execute_offline_buy_once(
            broker.page, broker.broker_request_context, broker.bearer_token,
            plan, broker_limits, broker.offline_order_rows(), authority,
            begin_submission=begin_submission,
            pre_submit_revalidate=broker.revalidate,
            record_result=record_result,
        )
        persisted = ledger.get_one_shot_order(request["request_id"])
        persisted_status = (
            persisted.get("order", {}).get("status")
            if persisted.get("ok") is True and isinstance(persisted.get("order"), Mapping)
            else None
        )
        return {
            "request_id": request["request_id"],
            "status": persisted_status or outcome.status,
            "reason_code": outcome.reason_code,
            "broker_reconciled": persisted_status in {"ACKNOWLEDGED", "OPEN", "PARTIALLY_FILLED"},
            "submit_clicked": outcome.submit_clicked,
            "retry_allowed": False,
        }


def main() -> int:
    try:
        result = run_one_shot_offline_buy()
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        return 0 if result["status"] in {"ACKNOWLEDGED", "OPEN", "PARTIALLY_FILLED"} else 2
    except (OneShotOrderRunError, BrokerSnapshotError, OrderLedgerError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    except Exception as exc:
        print(json.dumps({
            "ok": False, "error": "ONE_SHOT_RUN_FAILED",
            "exception_type": type(exc).__name__,
        }, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
