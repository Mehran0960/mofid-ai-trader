"""Guarded EasyTrader order preparation and one-shot execution gateway.

This module supports the Mofid MTS API using read-only preflight data. The live
submission switch is OFF by default. It does not retry an uncertain submission:
the caller must reconcile the broker order list before considering another
submit. No tokens, balances, or holdings are logged.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from typing import Any, Mapping

from .market_sessions import market_state


API_BASE = "https://api-mts.orbis.easytrader.ir"
SIDE_BUY = 0
SIDE_SELL = 1
ORDER_MODEL_TYPE = 1
ORDER_FROM = 34
VALIDITY_TYPE_DAY = 0
MIN_NOTIONAL_RIAL = 5_000_000
TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))

# Long-only, unleveraged instruments that can be handled by the regular
# EasyTrader cash-equity order ticket. Commodity/energy/derivative routes need
# separate verification and are intentionally excluded here.
SCHEDULE_BY_ASSET = {
    "equity": "equity",
    "extended_fund": "extended_fund",
    "gold_fund": "gold_silver",
    "fixed_income": "fixed_income",
    "fixed_income_fund": "fixed_income",
}


@dataclass(frozen=True)
class RiskProfile:
    risk_per_trade_pct: float = 0.005
    max_daily_loss_pct: float = 0.015
    max_total_drawdown_pct: float = 0.20
    liquidity_reserve_pct: float = 0.15
    max_position_pct: float = 0.35
    max_gross_exposure_pct: float = 0.70
    min_order_value_rial: int = MIN_NOTIONAL_RIAL
    max_orders_per_day: int = 2


@dataclass(frozen=True)
class PortfolioRiskState:
    equity_rial: float
    available_cash_rial: float
    gross_exposure_rial: float
    current_symbol_value_rial: float = 0.0
    daily_loss_pct: float = 0.0
    peak_drawdown_pct: float = 0.0
    orders_today: int = 0


@dataclass(frozen=True)
class OrderDraft:
    side: str
    isin: str
    symbol_name: str
    asset_class: str
    price: int
    stop_price: int | None
    commission_rate: float | None
    low_allowed_price: int
    high_allowed_price: int
    min_quantity: int
    max_quantity: int
    requested_quantity: int
    is_active: bool
    available_holding_quantity: int = 0
    open_sell_quantity: int = 0


@dataclass(frozen=True)
class OrderDecision:
    allowed: bool
    reason: str
    quantity: int = 0
    notional_rial: int = 0
    max_loss_rial: int = 0


class OrderPreparationError(RuntimeError):
    pass


class LiveTradingDisabled(RuntimeError):
    pass


class OrderSubmissionRejected(RuntimeError):
    pass


class OrderSubmissionUncertain(RuntimeError):
    """The broker may or may not have accepted the request; never retry blindly."""


_TERMINAL_ORDER_STATES = frozenset({
    1, 2, 3, 4, 5, 12, 13, 14, 15, 17, 18, 20, 24, 35, 36, 40,
})
_OPEN_ORDER_STATES = frozenset({0, 6, 8, 9, 10, 11, 16, 19, 28, 29})


def _order_row(value: Mapping[str, object]) -> Mapping[str, object]:
    nested = value.get("order")
    return nested if isinstance(nested, Mapping) else value


def _is_terminal_order(row: Mapping[str, object]) -> bool:
    raw_state = _field(row, "orderState", "state")
    try:
        state = int(raw_state)
    except (TypeError, ValueError):
        state = None
    if state in _OPEN_ORDER_STATES:
        return False
    if state in _TERMINAL_ORDER_STATES:
        return True
    status = str(_field(row, "orderStateStr", "stateStr", "status", default="")).casefold()
    # Partial execution is not terminal: the unfilled remainder can still be open.
    if "partial" in status or "بخشی" in status:
        return False
    return any(token in status for token in (
        "cancel", "fully executed", "orderexecuted", "filled", "expired",
        "expire", "delete", "done", "لغو", "انجام کامل", "باطل", "منقضی",
    ))


def has_conflicting_open_order(
    rows: list[dict],
    *,
    isin: str,
    side_code: int,
) -> bool:
    """Fail closed on an existing same-symbol/same-side order with unknown state."""
    for item in rows:
        if not isinstance(item, Mapping):
            continue
        row = _order_row(item)
        row_isin = str(_field(row, "symbolIsin", "isin", default="") or "")
        if row_isin != isin:
            continue
        try:
            row_side = int(_field(row, "side", "orderSide", default=-1))
        except (TypeError, ValueError):
            return True
        if row_side != side_code:
            continue
        if not _is_terminal_order(row):
            return True
    return False


def has_open_order_for_symbol(
    rows: list[dict],
    *,
    isin: str,
) -> bool:
    """Fail closed when any non-terminal or unknown order exists for an ISIN."""
    if not isinstance(rows, list):
        return True
    for item in rows:
        if not isinstance(item, Mapping):
            return True
        row = _order_row(item)
        row_isin = str(_field(row, "symbolIsin", "isin", default="") or "")
        # A row without an ISIN cannot be proven unrelated to the requested
        # instrument, so block rather than risk a duplicate/conflicting order.
        if not row_isin:
            return True
        if row_isin != isin:
            continue
        if not _is_terminal_order(row):
            return True
    return False

def has_any_active_or_unknown_order_for_isin(
    online_rows: object,
    offline_rows: object,
    *,
    isin: str,
    online_list_available: bool,
    offline_list_available: bool,
) -> bool:
    """Fail closed across both broker order channels.

    The broker's separate offline active-order endpoint is treated as active
    until it disappears from that endpoint or an independently verified
    terminal state is supplied. Unknown list availability or row identity
    blocks new orders rather than risking a duplicate.
    """
    if (
        not isinstance(isin, str) or not isin.strip()
        or not online_list_available or not offline_list_available
        or not isinstance(online_rows, list) or not isinstance(offline_rows, list)
    ):
        return True
    if has_open_order_for_symbol(online_rows, isin=isin):
        return True
    for item in offline_rows:
        if not isinstance(item, Mapping):
            return True
        row_isin = str(
            _field(item, "symbol_isin", "symbolIsin", "isin", default="") or ""
        ).strip()
        if not row_isin:
            return True
        if row_isin == isin:
            # Offline active-list rows are held as blocking until terminality
            # is independently verified; numeric state codes are not guessed.
            return True
    return False


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number > 0 else None


def _field(row: Mapping[str, object], *keys: str, default: object = None) -> object:
    for key in keys:
        value = row.get(key)
        if value is not None:
            return value
    return default


def _asset_schedule(asset_class: str) -> str | None:
    return SCHEDULE_BY_ASSET.get(asset_class)


def evaluate_order(
    draft: OrderDraft,
    portfolio: PortfolioRiskState,
    *,
    now: datetime | None = None,
    profile: RiskProfile = RiskProfile(),
    channel: str = "online",
) -> OrderDecision:
    """Apply market, eligibility, cash, exposure, and loss gates to an order."""
    side = str(draft.side).upper()
    if channel not in {"online", "offline"}:
        return OrderDecision(False, "INVALID_ORDER_CHANNEL")
    if side not in {"BUY", "SELL"}:
        return OrderDecision(False, "INVALID_SIDE")
    if not draft.isin or not draft.symbol_name.strip():
        return OrderDecision(False, "MISSING_SYMBOL_IDENTITY")
    if not draft.is_active:
        return OrderDecision(False, "INACTIVE_SYMBOL")
    schedule = _asset_schedule(draft.asset_class)
    if schedule is None:
        return OrderDecision(False, "ASSET_CLASS_NOT_ENABLED_FOR_CASH_TRADING")
    if channel == "online" and market_state(schedule, now) != "OPEN":
        return OrderDecision(False, "MARKET_SESSION_CLOSED")
    if draft.low_allowed_price <= 0 or draft.high_allowed_price < draft.low_allowed_price:
        return OrderDecision(False, "INVALID_PRICE_BAND")
    if not draft.low_allowed_price <= draft.price <= draft.high_allowed_price:
        return OrderDecision(False, "PRICE_OUTSIDE_DAILY_LIMIT")
    if draft.commission_rate is None or not math.isfinite(draft.commission_rate):
        return OrderDecision(False, "COMMISSION_NOT_CONFIRMED")
    if not 0 <= draft.commission_rate <= 0.05:
        return OrderDecision(False, "COMMISSION_RATE_INVALID")
    if draft.min_quantity <= 0 or draft.max_quantity < draft.min_quantity:
        return OrderDecision(False, "LOT_LIMITS_INVALID")
    if draft.requested_quantity <= 0:
        return OrderDecision(False, "REQUESTED_QUANTITY_INVALID")
    if portfolio.equity_rial <= 0:
        return OrderDecision(False, "PORTFOLIO_EQUITY_UNAVAILABLE")
    if portfolio.orders_today < 0 or profile.max_orders_per_day < 1:
        return OrderDecision(False, "INVALID_DAILY_ORDER_COUNT")

    if side == "SELL":
        available = max(0, draft.available_holding_quantity - draft.open_sell_quantity)
        if draft.requested_quantity < draft.min_quantity:
            return OrderDecision(False, "REQUESTED_QUANTITY_BELOW_LOT_MINIMUM")
        if draft.requested_quantity > draft.max_quantity:
            return OrderDecision(False, "REQUESTED_QUANTITY_ABOVE_SYMBOL_LIMIT")
        if draft.requested_quantity > available:
            return OrderDecision(False, "SELL_QUANTITY_EXCEEDS_AVAILABLE_HOLDINGS")
        quantity = draft.requested_quantity
        notional = round(quantity * draft.price)
        if notional < profile.min_order_value_rial:
            return OrderDecision(False, "BROKER_MINIMUM_NOTIONAL_NOT_MET")
        return OrderDecision(
            True,
            "SELL_EXIT_ALLOWED",
            quantity=quantity,
            notional_rial=notional,
        )

    # New risk is blocked by either account-level circuit breaker.
    if portfolio.peak_drawdown_pct >= profile.max_total_drawdown_pct * 100:
        return OrderDecision(False, "TOTAL_DRAWDOWN_CIRCUIT_BREAKER")
    if portfolio.daily_loss_pct >= profile.max_daily_loss_pct * 100:
        return OrderDecision(False, "DAILY_LOSS_CIRCUIT_BREAKER")
    if portfolio.orders_today >= profile.max_orders_per_day:
        return OrderDecision(False, "MAX_ORDERS_PER_DAY")
    if draft.stop_price is None or draft.stop_price <= 0 or draft.stop_price >= draft.price:
        return OrderDecision(False, "INVALID_OR_MISSING_STOP")
    if portfolio.available_cash_rial < 0:
        return OrderDecision(False, "AVAILABLE_CASH_INVALID")

    risk_budget = portfolio.equity_rial * profile.risk_per_trade_pct
    per_share_risk = draft.price - draft.stop_price
    by_risk = math.floor(risk_budget / per_share_risk)
    spendable_cash = max(
        0.0,
        portfolio.available_cash_rial - portfolio.equity_rial * profile.liquidity_reserve_pct,
    )
    by_cash = math.floor(
        spendable_cash / (draft.price * (1.0 + draft.commission_rate))
    )
    by_single_position = math.floor(
        max(
            0.0,
            portfolio.equity_rial * profile.max_position_pct
            - portfolio.current_symbol_value_rial,
        ) / (draft.price * (1.0 + draft.commission_rate))
    )
    by_gross_exposure = math.floor(
        max(
            0.0,
            portfolio.equity_rial * profile.max_gross_exposure_pct
            - portfolio.gross_exposure_rial,
        ) / (draft.price * (1.0 + draft.commission_rate))
    )
    quantity = min(
        draft.requested_quantity,
        draft.max_quantity,
        by_risk,
        by_cash,
        by_single_position,
        by_gross_exposure,
    )
    notional = round(quantity * draft.price)
    if quantity < draft.min_quantity:
        return OrderDecision(False, "RISK_CASH_OR_EXPOSURE_LIMIT_TOO_SMALL")
    if notional < profile.min_order_value_rial:
        return OrderDecision(False, "BROKER_MINIMUM_NOTIONAL_NOT_MET")
    max_loss = round(quantity * per_share_risk)
    return OrderDecision(
        True,
        "BUY_RISK_GATES_PASSED",
        quantity=quantity,
        notional_rial=notional,
        max_loss_rial=max_loss,
    )


def build_order_payload(
    draft: OrderDraft,
    decision: OrderDecision,
    *,
    now: datetime | None = None,
) -> dict:
    """Build the captured MTS order body. It does not send anything."""
    if not decision.allowed or decision.quantity <= 0:
        raise OrderPreparationError("Cannot build a payload from a blocked decision.")
    if draft.commission_rate is None:
        raise OrderPreparationError("Commission is not confirmed.")
    current = now or datetime.now(TEHRAN_TZ)
    if current.tzinfo is None:
        raise OrderPreparationError("Order timestamp must be timezone-aware.")
    local = current.astimezone(TEHRAN_TZ)
    hour_12 = local.hour % 12 or 12
    date_text = (
        f"{local.month:02d}/{local.day:02d}/{local.year}, "
        f"{hour_12}:{local.minute:02d}:{local.second:02d} "
        f"{'AM' if local.hour < 12 else 'PM'}"
    )
    side_code = SIDE_BUY if draft.side.upper() == "BUY" else SIDE_SELL
    total_value = (
        round(decision.quantity * draft.price * (1.0 + draft.commission_rate))
        if side_code == SIDE_BUY
        else round(decision.quantity * draft.price * (1.0 - draft.commission_rate))
    )
    return {
        "order": {
            "price": int(draft.price),
            "quantity": int(decision.quantity),
            "side": side_code,
            "validityType": VALIDITY_TYPE_DAY,
            "createDateTime": date_text,
            "commission": float(draft.commission_rate),
            "symbolIsin": draft.isin,
            "symbolName": draft.symbol_name,
            "orderModelType": ORDER_MODEL_TYPE,
            "totalValue": int(total_value),
            "orderFrom": ORDER_FROM,
        }
    }


class EasyTraderOrderGateway:
    """Thin, one-shot MTS order gateway over Playwright's browser transport."""

    def __init__(self, request_context: Any, bearer_token: str, *, live_enabled: bool = False):
        if not bearer_token or len(bearer_token) < 64:
            raise ValueError("A valid short-lived broker bearer token is required.")
        self._request = request_context
        self._token = bearer_token
        self._live_enabled = bool(live_enabled)

    def _headers(self, *, json_body: bool = False) -> dict[str, str]:
        result = {
            "authorization": "Bearer " + self._token,
            "accept": "application/json, text/plain, */*",
            "accept-language": "fa",
            "origin": "https://d.easytrader.ir",
            "referer": "https://d.easytrader.ir/",
        }
        if json_body:
            result["content-type"] = "application/json"
        return result

    def _read_json(self, response: Any, *, operation: str) -> Any:
        if not 200 <= int(response.status) < 300:
            raise OrderSubmissionUncertain(operation + "_HTTP_" + str(response.status))
        try:
            return response.json()
        except Exception as exc:
            raise OrderSubmissionUncertain(operation + "_INVALID_JSON") from exc

    def list_orders(self) -> list[dict]:
        response = self._request.get(
            API_BASE + "/core/api/order",
            headers=self._headers(),
            timeout=10_000,
        )
        payload = self._read_json(response, operation="ORDER_LIST")
        rows = payload.get("orders") if isinstance(payload, dict) else None
        if not isinstance(rows, list) or not all(isinstance(item, dict) for item in rows):
            raise OrderSubmissionUncertain("ORDER_LIST_SCHEMA_INVALID")
        return rows

    def portfolio_performance(self) -> list[dict]:
        """Read current EasyTrader portfolio. Caller must validate 'asset' quantity semantics."""
        response = self._request.get(
            API_BASE + "/assetmodule/api/performance",
            headers=self._headers(),
            timeout=10_000,
        )
        payload = self._read_json(response, operation="PORTFOLIO_PERFORMANCE")
        rows = payload.get("items") if isinstance(payload, dict) else None
        if not isinstance(rows, list) or not all(isinstance(item, dict) for item in rows):
            raise OrderSubmissionUncertain("PORTFOLIO_PERFORMANCE_SCHEMA_INVALID")
        return rows

    def money(self) -> dict:
        response = self._request.get(
            API_BASE + "/easy/api/money",
            headers=self._headers(),
            timeout=10_000,
        )
        payload = self._read_json(response, operation="ACCOUNT_MONEY")
        if not isinstance(payload, dict):
            raise OrderSubmissionUncertain("ACCOUNT_MONEY_SCHEMA_INVALID")
        return payload

    def submit(
        self,
        draft: OrderDraft,
        decision: OrderDecision,
        *,
        now: datetime | None = None,
        dry_run: bool = True,
    ) -> dict:
        payload = build_order_payload(draft, decision, now=now)
        if not dry_run:
            raise LiveTradingDisabled(
                "MTS_HTTP_LIVE_SUBMISSION_LOCKED: use the visible EasyTrader UI adapter."
            )
        return {
            "status": "DRY_RUN",
            "payload": payload,
            "broker_order_verified": False,
        }
