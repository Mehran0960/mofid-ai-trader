"""After-hours, multi-session TSETMC investor-flow analysis.

The history endpoint is independent of the live order book and can be queried
after a trading session has closed. Legal and real net flows are reported as
counterpart views; they are never added together as independent cash sources.
This module produces research/watch signals only and never submits orders.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from math import isfinite


def _number(row: Mapping[str, object], key: str) -> float | None:
    value = row.get(key)
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return parsed if isfinite(parsed) else None


def _date_value(row: Mapping[str, object]) -> int:
    raw = row.get("recDate", row.get("dEven", row.get("date", 0)))
    try:
        value = int(str(raw).replace("-", "").replace("/", ""))
    except (TypeError, ValueError):
        return 0
    return value if 19000101 <= value <= 29991231 else 0


def summarize_daily_client_flow(row: Mapping[str, object]) -> dict | None:
    """Normalize one historical ClientType row using its reported Rial values."""
    code = str(row.get("insCode") or row.get("ins_code") or "").strip()
    trade_date = _date_value(row)
    value_fields = (
        "buy_I_Value", "sell_I_Value", "buy_N_Value", "sell_N_Value",
    )
    values = {key: _number(row, key) for key in value_fields}
    if not code or not trade_date or any(value is None for value in values.values()):
        return None

    real_buy = max(0.0, float(values["buy_I_Value"]))
    real_sell = max(0.0, float(values["sell_I_Value"]))
    legal_buy = max(0.0, float(values["buy_N_Value"]))
    legal_sell = max(0.0, float(values["sell_N_Value"]))
    buy_value = real_buy + legal_buy
    sell_value = real_sell + legal_sell
    turnover = (buy_value + sell_value) / 2.0
    if turnover <= 0:
        return None

    real_net = real_buy - real_sell
    legal_net = legal_buy - legal_sell
    residual_pct = abs(real_net + legal_net) / turnover * 100.0
    legal_pct = legal_net / turnover * 100.0
    real_pct = real_net / turnover * 100.0
    if residual_pct > 5.0:
        state = "UNBALANCED_DATA"
    elif legal_pct >= 2.0 and real_pct <= -2.0:
        state = "LEGAL_ACCUMULATION"
    elif legal_pct <= -2.0 and real_pct >= 2.0:
        state = "LEGAL_DISTRIBUTION"
    elif abs(legal_pct) >= 2.0 or abs(real_pct) >= 2.0:
        state = "MIXED_FLOW"
    else:
        state = "NEUTRAL_FLOW"

    return {
        "ins_code": code,
        "trade_date": trade_date,
        "turnover_rial_estimate": round(turnover),
        "real_net_flow_rial": round(real_net),
        "legal_net_flow_rial": round(legal_net),
        "real_net_turnover_pct": round(real_pct, 4),
        "legal_net_turnover_pct": round(legal_pct, 4),
        "counterparty_residual_pct": round(residual_pct, 4),
        "daily_state": state,
        "value_basis": "TSETMC_CLIENT_TYPE_REPORTED_VALUES",
    }


def analyze_historical_flow_series(
    ins_code: str,
    rows: Sequence[Mapping[str, object]],
    *,
    symbol: str = "",
    asset_class: str = "unknown",
    lookback_sessions: int = 5,
    min_sessions: int = 3,
) -> dict:
    """Detect persistent legal-person flow over completed Tehran sessions."""
    if not 3 <= lookback_sessions <= 30:
        raise ValueError("lookback_sessions must be between 3 and 30")
    if not 3 <= min_sessions <= lookback_sessions:
        raise ValueError("min_sessions must be between 3 and lookback_sessions")

    expected_code = str(ins_code).strip()
    normalized = []
    for row in rows:
        item = summarize_daily_client_flow(row)
        if item and item["ins_code"] == expected_code:
            normalized.append(item)
    by_date = {item["trade_date"]: item for item in normalized}
    history = [by_date[date] for date in sorted(by_date)][-lookback_sessions:]

    if len(history) < min_sessions:
        return {
            "ins_code": expected_code,
            "symbol": symbol,
            "asset_class": asset_class,
            "sessions": len(history),
            "signal": "INSUFFICIENT_HISTORY",
            "confirmed_sessions": 0,
            "history": history,
            "order_candidate": False,
        }

    recent_three = history[-3:]
    accumulation_days = sum(
        item["daily_state"] == "LEGAL_ACCUMULATION" for item in recent_three
    )
    distribution_days = sum(
        item["daily_state"] == "LEGAL_DISTRIBUTION" for item in recent_three
    )
    turnover = sum(item["turnover_rial_estimate"] for item in history)
    legal_net = sum(item["legal_net_flow_rial"] for item in history)
    real_net = sum(item["real_net_flow_rial"] for item in history)
    legal_pct = legal_net / turnover * 100.0 if turnover else 0.0
    real_pct = real_net / turnover * 100.0 if turnover else 0.0
    unbalanced = any(item["daily_state"] == "UNBALANCED_DATA" for item in history)

    signal = "MIXED_OR_UNCONFIRMED"
    confirmations = max(accumulation_days, distribution_days)
    if not unbalanced and accumulation_days >= 2 and legal_pct >= 1.0 and real_pct <= -1.0:
        signal = "SUSTAINED_LEGAL_ACCUMULATION"
    elif not unbalanced and distribution_days >= 2 and legal_pct <= -1.0 and real_pct >= 1.0:
        signal = "SUSTAINED_LEGAL_DISTRIBUTION"

    return {
        "ins_code": expected_code,
        "symbol": symbol,
        "asset_class": asset_class,
        "sessions": len(history),
        "from_date": history[0]["trade_date"],
        "to_date": history[-1]["trade_date"],
        "lookback_sessions": len(history),
        "confirmed_sessions": confirmations,
        "legal_net_flow_rial": round(legal_net),
        "real_net_flow_rial": round(real_net),
        "turnover_rial_estimate": round(turnover),
        "legal_net_turnover_pct": round(legal_pct, 4),
        "real_net_turnover_pct": round(real_pct, 4),
        "signal": signal,
        "history": history,
        "order_candidate": False,
        "interpretation": "legal-person flow proxy, not a named fund or investor",
    }
