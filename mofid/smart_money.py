"""Smart-money and capital-flow analysis for TSETMC market snapshots.

TSETMC ClientType snapshots report real/legal volumes and investor counts, not exact
Rial cash flows. Rial-equivalent flows below are explicitly estimated as
net volume multiplied by the instrument VWAP. This module never sends orders.
"""
from __future__ import annotations

from collections import defaultdict, deque
from datetime import datetime
import math
from typing import Mapping, Sequence
from zoneinfo import ZoneInfo

TEHRAN = ZoneInfo("Asia/Tehran")

# TSETMC yVal paper types. Derivatives are deliberately excluded from the
# first long-only accumulation scanner; they remain available to a separate
# market-specific research path.
EQUITY_TYPES = frozenset({300, 303, 313, 309})
FUND_TYPES = frozenset({305, 380})
FIXED_INCOME_TYPES = frozenset({306, 301, 706, 208, 206})
COMMODITY_TYPES = frozenset({308, 701})
ENERGY_TYPES = frozenset({200, 201})
ELIGIBLE_TYPES = EQUITY_TYPES | FUND_TYPES | FIXED_INCOME_TYPES | COMMODITY_TYPES | ENERGY_TYPES

GOLD_WORDS = ("طلا", "سکه", "شمش", "نقره", "زر", "عیار", "مثقال", "گوهر", "کهربا", "زرفام")
FIXED_INCOME_WORDS = ("درآمد ثابت", "خزانه", "اخزا", "اراد", "مرابحه", "اوراق", "گنجینه")
MIN_TURNOVER_RIAL = 1_000_000_000

# Current-day ClientType requests are made for a turnover-weighted cross-section,
# rather than for every instrument. Every class receives its own budget so
# equities cannot crowd out gold, fixed-income, commodity or energy markets.
FLOW_SAMPLE_LIMITS = {
    "equity": 60,
    "gold_fund": 15,
    "fixed_income": 10,
    "fixed_income_fund": 10,
    "fund_other": 5,
    "commodity": 5,
    "energy": 5,
}


def _num(row: Mapping[str, object], *keys: str, default: float | None = None) -> float | None:
    for key in keys:
        value = row.get(key)
        if value is None or isinstance(value, bool):
            continue
        try:
            number = float(str(value).replace(",", "").strip())
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            return number
    return default


def _int(row: Mapping[str, object], *keys: str, default: int = 0) -> int:
    value = _num(row, *keys)
    return int(value) if value is not None else default


def _asset_class(row: Mapping[str, object]) -> str | None:
    yval = _int(row, "yVal", "type_code", default=-1)
    flow = _int(row, "flow", default=0)
    name = " ".join(
        str(value or "") for value in (row.get("lva"), row.get("lvc"))
    ).replace("ي", "ی").replace("ك", "ک")
    if yval in EQUITY_TYPES:
        return "equity"
    if yval in FUND_TYPES:
        lowered = name.casefold()
        # Leveraged and market-maker funds are excluded from this long-only,
        # non-leveraged capital-rotation strategy.
        if any(word in lowered for word in ("اهرم", "اهرمی", "اهرمى", "بازارگردانی", "بازارگردان")):
            return None
        if any(word in lowered for word in FIXED_INCOME_WORDS):
            return "fixed_income_fund"
        if any(word in lowered for word in GOLD_WORDS):
            return "gold_fund"
        return "fund_other"
    if yval in FIXED_INCOME_TYPES:
        return "fixed_income"
    if yval in COMMODITY_TYPES or flow == 7:
        return "commodity"
    if yval in ENERGY_TYPES or flow == 6:
        return "energy"
    return None


def market_watch_freshness(
    market_rows: Sequence[Mapping[str, object]],
    *,
    now: datetime | None = None,
    max_age_seconds: int = 240,
) -> dict:
    """Check latest market-wide event time; dEven=0 is common on this feed."""
    current = now or datetime.now(TEHRAN)
    if current.tzinfo is None:
        current = current.replace(tzinfo=TEHRAN)
    else:
        current = current.astimezone(TEHRAN)
    event_times = [
        _int(row, "hEven", "last_update")
        for row in market_rows
        if _int(row, "hEven", "last_update") > 0
    ]
    if not event_times:
        return {"status": "UNVERIFIED", "latest_event_time": None, "age_seconds": None}
    latest = max(event_times)
    hhmmss = f"{latest:06d}"
    hour, minute, second = int(hhmmss[:2]), int(hhmmss[2:4]), int(hhmmss[4:6])
    if hour > 23 or minute > 59 or second > 59:
        return {"status": "INVALID_EVENT_TIME", "latest_event_time": latest, "age_seconds": None}
    event_seconds = hour * 3600 + minute * 60 + second
    current_seconds = current.hour * 3600 + current.minute * 60 + current.second
    age = current_seconds - event_seconds
    # Handle a near-midnight wrap without accepting yesterday's stale feed.
    if age < -12 * 3600:
        age += 24 * 3600
    elif age > 12 * 3600:
        age -= 24 * 3600
    status = "FRESH" if -60 <= age <= max_age_seconds else "STALE"
    return {
        "status": status,
        "latest_event_time": f"{hour:02d}:{minute:02d}:{second:02d}",
        "age_seconds": age,
    }



def select_flow_universe(
    market_rows: Sequence[Mapping[str, object]],
    *,
    now: datetime | None = None,
    max_age_seconds: int = 240,
    limits: Mapping[str, int] | None = None,
) -> dict:
    """Select a fresh, turnover-weighted cross-section across asset classes.

    The market-watch feed is market-wide. Current-day legal/real flow snapshots
    are then fetched only for this representative sample. Selection is
    stratified by asset class and coverage is measured against all fresh,
    eligible turnover in each class.
    """
    current = now or datetime.now(TEHRAN)
    if current.tzinfo is None:
        current = current.replace(tzinfo=TEHRAN)
    else:
        current = current.astimezone(TEHRAN)

    budgets = dict(limits or FLOW_SAMPLE_LIMITS)
    if any(not isinstance(value, int) or value < 0 for value in budgets.values()):
        raise ValueError("flow sample limits must be non-negative integers")

    current_date = int(current.strftime("%Y%m%d"))
    current_seconds = current.hour * 3600 + current.minute * 60 + current.second
    by_class: dict[str, list[tuple[float, Mapping[str, object]]]] = defaultdict(list)
    totals: dict[str, dict[str, float]] = defaultdict(lambda: {
        "eligible_instruments": 0,
        "eligible_turnover_rial": 0.0,
    })
    seen: set[str] = set()

    for row in market_rows:
        if not isinstance(row, Mapping):
            continue
        code = str(row.get("insCode") or row.get("ins_code") or "").strip()
        if not code or code in seen:
            continue
        seen.add(code)

        event_time = _int(row, "hEven", "last_update")
        if event_time <= 0:
            continue
        hhmmss = f"{event_time:06d}"
        hour, minute, second = int(hhmmss[:2]), int(hhmmss[2:4]), int(hhmmss[4:6])
        if hour > 23 or minute > 59 or second > 59:
            continue
        event_seconds = hour * 3600 + minute * 60 + second
        age = current_seconds - event_seconds
        if age < -60:
            age += 24 * 3600
        elif age > 12 * 3600:
            age -= 24 * 3600
        if age < -60 or age > max_age_seconds:
            continue

        event_date = _int(row, "dEven", "trade_date", default=0)
        if event_date not in (0, current_date):
            continue

        asset_class = _asset_class(row)
        if asset_class is None:
            continue
        turnover = _num(row, "qtc", "value", "traded_value", default=0.0) or 0.0
        volume = _num(row, "qtj", "volume", "traded_volume", default=0.0) or 0.0
        last = _num(row, "pdv", "last", "last_price")
        if turnover < MIN_TURNOVER_RIAL or volume <= 0 or last is None or last <= 0:
            continue

        by_class[asset_class].append((turnover, row))
        totals[asset_class]["eligible_instruments"] += 1
        totals[asset_class]["eligible_turnover_rial"] += turnover

    selected: list[Mapping[str, object]] = []
    coverage: dict[str, dict] = {}
    for asset_class, candidates in by_class.items():
        candidates.sort(key=lambda pair: pair[0], reverse=True)
        budget = budgets.get(asset_class, 0)
        chosen = candidates[:budget]
        selected.extend(row for _, row in chosen)
        selected_turnover = sum(turnover for turnover, _ in chosen)
        eligible_turnover = totals[asset_class]["eligible_turnover_rial"]
        coverage[asset_class] = {
            "eligible_instruments": int(totals[asset_class]["eligible_instruments"]),
            "eligible_turnover_rial": round(eligible_turnover),
            "selected_instruments": len(chosen),
            "selected_turnover_rial": round(selected_turnover),
            "selected_turnover_coverage_pct": round(
                selected_turnover / eligible_turnover * 100.0, 1
            ) if eligible_turnover > 0 else 0.0,
        }

    selected.sort(
        key=lambda row: (
            str(_asset_class(row) or ""),
            -(_num(row, "qtc", "value", "traded_value", default=0.0) or 0.0),
        )
    )
    return {
        "rows": list(selected),
        "selected_count": len(selected),
        "eligible_count": sum(int(item["eligible_instruments"]) for item in totals.values()),
        "coverage": coverage,
        "max_age_seconds": max_age_seconds,
    }


def _book_imbalance(raw: Mapping[str, object]) -> float | None:
    levels = raw.get("blDs") or raw.get("book") or []
    if not isinstance(levels, list):
        return None
    bid_value = 0.0
    ask_value = 0.0
    for level in levels:
        if not isinstance(level, dict):
            continue
        bid_price = _num(level, "pmd", "bid_price", default=0.0) or 0.0
        bid_volume = _num(level, "qmd", "bid_volume", default=0.0) or 0.0
        ask_price = _num(level, "pmo", "ask_price", default=0.0) or 0.0
        ask_volume = _num(level, "qmo", "ask_volume", default=0.0) or 0.0
        bid_value += max(0.0, bid_price * bid_volume)
        ask_value += max(0.0, ask_price * ask_volume)
    total = bid_value + ask_value
    return (bid_value - ask_value) / total if total > 0 else None


def analyze_instrument_flow(
    market_row: Mapping[str, object],
    flow_row: Mapping[str, object],
    *,
    min_turnover_rial: int = MIN_TURNOVER_RIAL,
) -> dict | None:
    """Join one TSETMC market-watch row and one current-day ClientType row."""
    ins_code = str(market_row.get("insCode") or market_row.get("ins_code") or "").strip()
    if not ins_code:
        return None
    if str(flow_row.get("insCode") or flow_row.get("ins_code") or "").strip() != ins_code:
        return None

    asset_class = _asset_class(market_row)
    if asset_class is None:
        return None
    turnover = _num(market_row, "qtc", "value", "traded_value", default=0.0) or 0.0
    volume = _num(market_row, "qtj", "volume", "traded_volume", default=0.0) or 0.0
    last = _num(market_row, "pdv", "last", "last_price")
    previous = _num(market_row, "py", "yesterday", "previous_close")
    if turnover < min_turnover_rial or volume <= 0 or last is None or last <= 0:
        return None
    vwap = turnover / volume if volume > 0 else None
    if vwap is None or vwap <= 0:
        return None

    real_buy = _num(flow_row, "buy_I_Volume", "real_buy_volume", default=0.0) or 0.0
    real_sell = _num(flow_row, "sell_I_Volume", "real_sell_volume", default=0.0) or 0.0
    legal_buy = _num(flow_row, "buy_N_Volume", "legal_buy_volume", default=0.0) or 0.0
    legal_sell = _num(flow_row, "sell_N_Volume", "legal_sell_volume", default=0.0) or 0.0
    real_buy_count = _int(flow_row, "buy_CountI", "real_buy_count")
    real_sell_count = _int(flow_row, "sell_CountI", "real_sell_count")
    legal_buy_count = _int(flow_row, "buy_CountN", "legal_buy_count")
    legal_sell_count = _int(flow_row, "sell_CountN", "legal_sell_count")

    real_net_volume = real_buy - real_sell
    legal_net_volume = legal_buy - legal_sell
    real_exact = (
        _num(flow_row, "buy_I_Value") is not None
        and _num(flow_row, "sell_I_Value") is not None
    )
    legal_exact = (
        _num(flow_row, "buy_N_Value") is not None
        and _num(flow_row, "sell_N_Value") is not None
    )
    real_net_value = (
        (_num(flow_row, "buy_I_Value") or 0.0) - (_num(flow_row, "sell_I_Value") or 0.0)
        if real_exact else real_net_volume * vwap
    )
    legal_net_value = (
        (_num(flow_row, "buy_N_Value") or 0.0) - (_num(flow_row, "sell_N_Value") or 0.0)
        if legal_exact else legal_net_volume * vwap
    )
    real_buy_per_capita = real_buy / real_buy_count if real_buy_count > 0 else None
    real_sell_per_capita = real_sell / real_sell_count if real_sell_count > 0 else None
    buyer_power = (
        real_buy_per_capita / real_sell_per_capita
        if real_buy_per_capita is not None and real_sell_per_capita
        and real_sell_per_capita > 0 else None
    )
    legal_buy_per_capita = legal_buy / legal_buy_count if legal_buy_count > 0 else None
    legal_sell_per_capita = legal_sell / legal_sell_count if legal_sell_count > 0 else None
    legal_ticket_power = (
        legal_buy_per_capita / legal_sell_per_capita
        if legal_buy_per_capita is not None and legal_sell_per_capita
        and legal_sell_per_capita > 0 else None
    )
    real_flow_ratio = real_net_value / turnover
    legal_flow_ratio = legal_net_value / turnover
    vwap_premium = (last / vwap - 1.0) * 100.0
    price_change_pct = (last / previous - 1.0) * 100.0 if previous and previous > 0 else None
    book_imbalance = _book_imbalance(market_row)

    # Legal net buying is the institutional-flow proxy. Real and legal flow
    # are counterparties, not independent sources of additive cash: legal
    # accumulation should normally coincide with real selling, and vice versa.
    flow_balance_ratio = abs(real_net_volume + legal_net_volume) / max(volume, 1.0)
    institutional_accumulation = (
        legal_flow_ratio >= 0.02 and real_flow_ratio <= -0.02
    )
    institutional_distribution = (
        legal_flow_ratio <= -0.02 and real_flow_ratio >= 0.02
    )

    score = 50.0
    evidence = []
    negative_evidence = []

    if institutional_accumulation:
        score += 24 if legal_flow_ratio >= 0.05 else 16
        evidence.append("LEGAL_NET_BUY_FROM_REAL_SELLERS")
    elif institutional_distribution:
        score -= 24 if legal_flow_ratio <= -0.05 else 16
        negative_evidence.append("LEGAL_NET_SELL_TO_REAL_BUYERS")
    elif abs(legal_flow_ratio) >= 0.02 or abs(real_flow_ratio) >= 0.02:
        # Flow sides do not corroborate each other. Preserve the observation,
        # but do not describe it as institutional accumulation/distribution.
        evidence.append("REAL_LEGAL_FLOW_NOT_ALIGNED")

    if legal_ticket_power is not None:
        if institutional_accumulation and legal_ticket_power >= 1.25:
            score += 8
            evidence.append("LARGE_LEGAL_BUY_TICKETS")
        elif institutional_distribution and legal_ticket_power <= 0.80:
            score -= 8
            negative_evidence.append("LARGE_LEGAL_SELL_TICKETS")

    if buyer_power is not None:
        if institutional_accumulation and buyer_power <= 0.80:
            score += 5
            evidence.append("REAL_SELLING_PRESSURE")
        elif institutional_distribution and buyer_power >= 1.25:
            score -= 5
            negative_evidence.append("REAL_BUYING_PRESSURE")

    if vwap_premium >= 0.15:
        score += 10
        evidence.append("PRICE_ABOVE_VWAP")
    elif vwap_premium <= -0.15:
        score -= 10
        negative_evidence.append("PRICE_BELOW_VWAP")

    if book_imbalance is not None and book_imbalance >= 0.20:
        score += 8
        evidence.append("BID_BOOK_PRESSURE")
    elif book_imbalance is not None and book_imbalance <= -0.20:
        score -= 8
        negative_evidence.append("ASK_BOOK_PRESSURE")

    if price_change_pct is not None and price_change_pct >= 0.50:
        score += 8
        evidence.append("POSITIVE_PRICE_CONFIRMATION")
    elif price_change_pct is not None and price_change_pct <= -0.50:
        score -= 8
        negative_evidence.append("NEGATIVE_PRICE_CONFIRMATION")

    score = round(max(0.0, min(100.0, score)), 1)
    accumulation_confirmations = len(set(evidence))
    distribution_confirmations = len(set(negative_evidence))
    state = "OBSERVE_ONLY"
    if (
        institutional_accumulation
        and score >= 68
        and accumulation_confirmations >= 3
        and vwap_premium > 0
    ):
        state = "ACCUMULATION_WATCH"
    elif (
        institutional_distribution
        and score <= 35
        and distribution_confirmations >= 3
        and vwap_premium < 0
    ):
        state = "DISTRIBUTION_WARNING"

    return {
        "ins_code": ins_code,
        "symbol": str(market_row.get("lva") or market_row.get("symbol") or ins_code),
        "name": str(market_row.get("lvc") or ""),
        "asset_class": asset_class,
        "type_code": _int(market_row, "yVal", "type_code", default=-1),
        "market_flow": _int(market_row, "flow"),
        "turnover_rial": turnover,
        "volume": volume,
        "last_price": last,
        "vwap": vwap,
        "price_change_pct": round(price_change_pct, 3) if price_change_pct is not None else None,
        "vwap_premium_pct": round(vwap_premium, 3),
        "real_net_volume": real_net_volume,
        "legal_net_volume": legal_net_volume,
        "real_net_value_rial": real_net_value,
        "legal_net_value_rial": legal_net_value,
        "flow_values_are_estimated": not (real_exact and legal_exact),
        "real_flow_turnover_pct": round(real_flow_ratio * 100, 3),
        "legal_flow_turnover_pct": round(legal_flow_ratio * 100, 3),
        "flow_balance_residual_turnover_pct": round(
            (real_net_value + legal_net_value) / turnover * 100.0, 3
        ),
        "flow_balance_volume_mismatch_pct": round(flow_balance_ratio * 100.0, 3),
        "institutional_flow_direction": (
            "LEGAL_INFLOW" if institutional_accumulation
            else "LEGAL_OUTFLOW" if institutional_distribution
            else "UNCONFIRMED"
        ),
        "real_buyer_power": round(buyer_power, 3) if buyer_power is not None else None,
        "legal_ticket_power": round(legal_ticket_power, 3) if legal_ticket_power is not None else None,
        "book_imbalance": round(book_imbalance, 3) if book_imbalance is not None else None,
        "smart_money_score": score,
        "signal_state": state,
        "accumulation_confirmations": accumulation_confirmations,
        "distribution_confirmations": distribution_confirmations,
        "evidence": evidence,
        "negative_evidence": negative_evidence,
        "data_quality": "CURRENT_DAY_PER_INSTRUMENT_CLIENT_TYPE_JOINED",
    }


def build_market_flow_report(
    market_rows: Sequence[Mapping[str, object]],
    flow_rows: Sequence[Mapping[str, object]],
    *,
    freshness: Mapping[str, object] | None = None,
    min_turnover_rial: int = MIN_TURNOVER_RIAL,
    market_coverage: Mapping[str, Mapping[str, object]] | None = None,
) -> dict:
    """Join fresh market-watch and current-day ClientType samples, then aggregate institutional flow."""
    flow_by_code = {
        str(row.get("insCode") or row.get("ins_code") or "").strip(): row
        for row in flow_rows
        if str(row.get("insCode") or row.get("ins_code") or "").strip()
    }
    observations: list[dict] = []
    matched_rows = 0
    for market_row in market_rows:
        if not isinstance(market_row, Mapping):
            continue
        code = str(market_row.get("insCode") or market_row.get("ins_code") or "").strip()
        flow_row = flow_by_code.get(code)
        if not flow_row:
            continue
        matched_rows += 1
        candidate = analyze_instrument_flow(
            market_row,
            flow_row,
            min_turnover_rial=min_turnover_rial,
        )
        if candidate:
            observations.append(candidate)

    asset_flows: dict[str, dict] = {}
    for item in observations:
        group = asset_flows.setdefault(item["asset_class"], {
            "instruments": 0,
            "turnover_rial": 0.0,
            "real_net_value_rial_estimate": 0.0,
            "legal_net_value_rial_estimate": 0.0,
            "accumulation_watch": 0,
            "distribution_warning": 0,
            "positive_real_flow": 0,
            "negative_real_flow": 0,
            "positive_legal_flow": 0,
            "negative_legal_flow": 0,
        })
        group["instruments"] += 1
        group["turnover_rial"] += item["turnover_rial"]
        group["real_net_value_rial_estimate"] += item["real_net_value_rial"]
        group["legal_net_value_rial_estimate"] += item["legal_net_value_rial"]
        group["accumulation_watch"] += int(item["signal_state"] == "ACCUMULATION_WATCH")
        group["distribution_warning"] += int(item["signal_state"] == "DISTRIBUTION_WARNING")
        group["positive_real_flow"] += int(item["real_net_volume"] > 0)
        group["negative_real_flow"] += int(item["real_net_volume"] < 0)
        group["positive_legal_flow"] += int(item["legal_net_volume"] > 0)
        group["negative_legal_flow"] += int(item["legal_net_volume"] < 0)

    for asset_class, group in asset_flows.items():
        for key in (
            "turnover_rial",
            "real_net_value_rial_estimate",
            "legal_net_value_rial_estimate",
        ):
            group[key] = round(group[key])

        turnover = float(group["turnover_rial"])
        real_net = float(group["real_net_value_rial_estimate"])
        legal_net = float(group["legal_net_value_rial_estimate"])
        count = int(group["instruments"])
        coverage_meta = (market_coverage or {}).get(asset_class, {})
        eligible_turnover = float(coverage_meta.get("eligible_turnover_rial") or 0)
        group["eligible_instruments"] = int(
            coverage_meta.get("eligible_instruments") or count
        )
        group["market_eligible_turnover_rial"] = round(eligible_turnover)
        group["market_turnover_coverage_pct"] = round(
            turnover / eligible_turnover * 100.0, 1
        ) if eligible_turnover > 0 else 100.0
        group["real_net_flow_turnover_pct"] = round(
            real_net / turnover * 100.0, 3
        ) if turnover > 0 else 0.0
        group["legal_net_flow_turnover_pct"] = round(
            legal_net / turnover * 100.0, 3
        ) if turnover > 0 else 0.0
        group["flow_balance_residual_rial_estimate"] = round(real_net + legal_net)
        group["positive_real_flow_share_pct"] = round(
            group["positive_real_flow"] / count * 100.0, 1
        ) if count > 0 else 0.0
        group["negative_real_flow_share_pct"] = round(
            group["negative_real_flow"] / count * 100.0, 1
        ) if count > 0 else 0.0
        group["positive_legal_flow_share_pct"] = round(
            group["positive_legal_flow"] / count * 100.0, 1
        ) if count > 0 else 0.0
        group["negative_legal_flow_share_pct"] = round(
            group["negative_legal_flow"] / count * 100.0, 1
        ) if count > 0 else 0.0
        group["legal_flow_direction"] = (
            "LEGAL_INFLOW" if legal_net > 0
            else "LEGAL_OUTFLOW" if legal_net < 0
            else "LEGAL_NEUTRAL"
        )

        real_pct = float(group["real_net_flow_turnover_pct"])
        legal_pct = float(group["legal_net_flow_turnover_pct"])
        positive_legal = float(group["positive_legal_flow_share_pct"])
        negative_legal = float(group["negative_legal_flow_share_pct"])
        if count < 3 or group["market_turnover_coverage_pct"] < 40.0:
            direction = "INSUFFICIENT_COVERAGE"
        elif legal_pct >= 0.15 and real_pct <= -0.05 and positive_legal >= 50.0:
            direction = "INFLOW"
        elif legal_pct <= -0.15 and real_pct >= 0.05 and negative_legal >= 50.0:
            direction = "OUTFLOW"
        elif abs(legal_pct) >= 0.15 or abs(real_pct) >= 0.15:
            direction = "MIXED"
        else:
            direction = "NEUTRAL"
        group["flow_direction"] = direction
        group["institutional_flow_direction"] = (
            "LEGAL_INFLOW" if legal_net > 0 and real_net < 0
            else "LEGAL_OUTFLOW" if legal_net < 0 and real_net > 0
            else "UNCONFIRMED"
        )

    accumulation = sorted(
        (item for item in observations if item["signal_state"] == "ACCUMULATION_WATCH"),
        key=lambda item: (-item["smart_money_score"], -item["legal_flow_turnover_pct"], -item["turnover_rial"]),
    )
    distribution = sorted(
        (item for item in observations if item["signal_state"] == "DISTRIBUTION_WARNING"),
        key=lambda item: (item["smart_money_score"], item["legal_flow_turnover_pct"], -item["turnover_rial"]),
    )
    return {
        "source": "TSETMC market-watch + per-instrument current-day ClientType",
        "freshness": dict(freshness or {}),
        "market_rows": len(market_rows),
        "flow_rows": len(flow_rows),
        "matched_rows": matched_rows,
        "flow_join_coverage_pct": round(
            matched_rows / len(market_rows) * 100.0, 1
        ) if market_rows else 0.0,
        "market_coverage": dict(market_coverage or {}),
        "eligible_instruments": len(observations),
        "accumulation_count": len(accumulation),
        "distribution_count": len(distribution),
        "asset_flows": asset_flows,
        "observations": observations,
        "top_accumulation": accumulation[:20],
        "top_distribution": distribution[:20],
        "live_orders_enabled": False,
        "flow_value_method": "NET_VOLUME_X_VWAP_ESTIMATE_WHEN_RIAL_FIELDS_MISSING",
    }


class SmartMoneyTracker:
    """Require repeated accumulation/distribution evidence across live snapshots."""

    def __init__(self, *, history_size: int = 3, min_confirmations: int = 2) -> None:
        if history_size < 2 or not 1 <= min_confirmations <= history_size:
            raise ValueError("invalid persistence settings")
        self.history_size = history_size
        self.min_confirmations = min_confirmations
        self._states: dict[str, deque[str]] = defaultdict(lambda: deque(maxlen=history_size))

    def observe(
        self,
        observations: Sequence[Mapping[str, object]],
        *,
        complete_snapshot_codes: Sequence[str] | None = None,
    ) -> list[dict]:
        """Record one complete, fresh observation and invalidate missing/ineligible codes."""
        confirmed: list[dict] = []
        seen: set[str] = set()
        for source in observations:
            code = str(source.get("ins_code") or "").strip()
            if not code:
                continue
            seen.add(code)
            state = str(source.get("signal_state") or "OBSERVE_ONLY")
            history = self._states[code]
            history.append(state)
            accumulation_hits = sum(item == "ACCUMULATION_WATCH" for item in history)
            distribution_hits = sum(item == "DISTRIBUTION_WARNING" for item in history)
            row = dict(source)
            row["accumulation_persistence"] = accumulation_hits
            row["distribution_persistence"] = distribution_hits
            row["sustained_state"] = "OBSERVE_ONLY"
            if accumulation_hits >= self.min_confirmations:
                row["sustained_state"] = "SUSTAINED_ACCUMULATION"
                confirmed.append(row)
            elif distribution_hits >= self.min_confirmations:
                row["sustained_state"] = "SUSTAINED_DISTRIBUTION"
                confirmed.append(row)

        # If the market snapshot is complete, remove histories for codes that
        # have disappeared or failed the liquidity/quality gates. This prevents
        # a stale earlier accumulation from becoming a false sustained signal.
        if complete_snapshot_codes is not None:
            present = {str(code).strip() for code in complete_snapshot_codes if str(code).strip()}
            eligible = seen
            for code in list(self._states):
                if code not in present or code not in eligible:
                    self._states.pop(code, None)

        confirmed.sort(
            key=lambda item: (
                item["sustained_state"] != "SUSTAINED_ACCUMULATION",
                -float(item.get("smart_money_score") or 0.0),
                str(item.get("symbol") or ""),
            )
        )
        return confirmed


class CapitalRotationTracker:
    """Track persistent market-wide liquidity rotation by asset class.

    Only fresh, adequately covered class aggregates advance the tracker.
    Legal flow is treated as an institutional proxy, not proof of a named
    fund or investor's activity.
    """

    def __init__(self, *, history_size: int = 3, min_confirmations: int = 2) -> None:
        if history_size < 2 or not 1 <= min_confirmations <= history_size:
            raise ValueError("invalid capital rotation persistence settings")
        self.history_size = history_size
        self.min_confirmations = min_confirmations
        self._states: dict[str, deque[str]] = defaultdict(
            lambda: deque(maxlen=history_size)
        )

    def reset(self) -> None:
        self._states.clear()

    def observe(self, report: Mapping[str, object]) -> dict:
        freshness = report.get("freshness")
        if not isinstance(freshness, Mapping) or freshness.get("status") != "FRESH":
            self.reset()
            return {
                "status": "BLOCKED_STALE_OR_UNVERIFIED_DATA",
                "market_flow_state": "UNAVAILABLE",
                "asset_rotation": [],
                "leading_sustained_inflow_class": None,
                "leading_sustained_outflow_class": None,
            }

        groups = report.get("asset_flows")
        if not isinstance(groups, Mapping):
            self.reset()
            return {
                "status": "BLOCKED_MISSING_ASSET_FLOWS",
                "market_flow_state": "UNAVAILABLE",
                "asset_rotation": [],
                "leading_sustained_inflow_class": None,
                "leading_sustained_outflow_class": None,
            }

        rotation: list[dict] = []
        current_classes = set()
        for asset_class, source in groups.items():
            if not isinstance(source, Mapping):
                continue
            key = str(asset_class)
            direction = str(source.get("flow_direction") or "INSUFFICIENT_COVERAGE")
            if direction == "INSUFFICIENT_COVERAGE":
                self._states.pop(key, None)
                rotation.append({
                    "asset_class": key,
                    "flow_direction": direction,
                    "sustained_state": "UNCONFIRMED",
                    "instruments": int(source.get("instruments") or 0),
                    "market_turnover_coverage_pct": float(
                        source.get("market_turnover_coverage_pct") or 0.0
                    ),
                })
                continue

            current_classes.add(key)
            history = self._states[key]
            history.append(direction)
            inflow_hits = sum(value == "INFLOW" for value in history)
            outflow_hits = sum(value == "OUTFLOW" for value in history)
            sustained_state = "UNCONFIRMED"
            if inflow_hits >= self.min_confirmations:
                sustained_state = "SUSTAINED_INFLOW"
            elif outflow_hits >= self.min_confirmations:
                sustained_state = "SUSTAINED_OUTFLOW"

            rotation.append({
                "asset_class": key,
                "flow_direction": direction,
                "legal_flow_direction": source.get("legal_flow_direction"),
                "sustained_state": sustained_state,
                "instruments": int(source.get("instruments") or 0),
                "eligible_instruments": int(source.get("eligible_instruments") or 0),
                "market_turnover_coverage_pct": float(
                    source.get("market_turnover_coverage_pct") or 0.0
                ),
                "turnover_rial": int(source.get("turnover_rial") or 0),
                "real_net_flow_rial_estimate": int(
                    source.get("real_net_value_rial_estimate") or 0
                ),
                "legal_net_flow_rial_estimate": int(
                    source.get("legal_net_value_rial_estimate") or 0
                ),
                "flow_balance_residual_rial_estimate": int(
                    source.get("flow_balance_residual_rial_estimate") or 0
                ),
                "institutional_net_flow_rial_estimate": int(
                    source.get("legal_net_value_rial_estimate") or 0
                ),
                "real_net_flow_turnover_pct": float(
                    source.get("real_net_flow_turnover_pct") or 0.0
                ),
                "legal_net_flow_turnover_pct": float(
                    source.get("legal_net_flow_turnover_pct") or 0.0
                ),
                "institutional_net_flow_turnover_pct": float(
                    source.get("legal_net_flow_turnover_pct") or 0.0
                ),
                "positive_legal_flow_share_pct": float(
                    source.get("positive_legal_flow_share_pct") or 0.0
                ),
            })

        for key in list(self._states):
            if key not in current_classes and key not in groups:
                self._states.pop(key, None)

        inflows = sorted(
            (item for item in rotation if item["flow_direction"] == "INFLOW"),
            key=lambda item: (
                item["sustained_state"] != "SUSTAINED_INFLOW",
                -item["institutional_net_flow_rial_estimate"],
                -item["institutional_net_flow_turnover_pct"],
            ),
        )
        outflows = sorted(
            (item for item in rotation if item["flow_direction"] == "OUTFLOW"),
            key=lambda item: (
                item["sustained_state"] != "SUSTAINED_OUTFLOW",
                item["institutional_net_flow_rial_estimate"],
                item["institutional_net_flow_turnover_pct"],
            ),
        )
        sustained_in = sum(
            item["sustained_state"] == "SUSTAINED_INFLOW" for item in rotation
        )
        sustained_out = sum(
            item["sustained_state"] == "SUSTAINED_OUTFLOW" for item in rotation
        )
        if sustained_in > sustained_out and sustained_in >= 2:
            market_flow_state = "CAPITAL_INFLOW_DOMINANT"
        elif sustained_out > sustained_in and sustained_out >= 2:
            market_flow_state = "CAPITAL_OUTFLOW_DOMINANT"
        else:
            market_flow_state = "MIXED_OR_UNCONFIRMED"

        rotation.sort(
            key=lambda item: (
                item.get("flow_direction") == "INSUFFICIENT_COVERAGE",
                -abs(item.get("institutional_net_flow_rial_estimate", 0)),
            )
        )
        return {
            "status": "OK",
            "market_flow_state": market_flow_state,
            "asset_rotation": rotation,
            "leading_sustained_inflow_class": (
                next((item["asset_class"] for item in inflows
                      if item["sustained_state"] == "SUSTAINED_INFLOW"), None)
            ),
            "leading_sustained_outflow_class": (
                next((item["asset_class"] for item in outflows
                      if item["sustained_state"] == "SUSTAINED_OUTFLOW"), None)
            ),
            "leading_current_inflow_class": inflows[0]["asset_class"] if inflows else None,
            "leading_current_outflow_class": outflows[0]["asset_class"] if outflows else None,
            "sustained_inflow_classes": sustained_in,
            "sustained_outflow_classes": sustained_out,
            "snapshots_required": self.min_confirmations,
            "snapshots_in_window": self.history_size,
        }


def build_sustained_flow_watchlist(
    sustained_instruments: Sequence[Mapping[str, object]],
    rotation: Mapping[str, object],
    *,
    limit_per_side: int = 20,
) -> dict:
    """Create audit-only buy/distribution watchlists from aligned class and symbol flow.

    A symbol must have sustained legal accumulation/distribution, an exact
    active broker ISIN mapping, and its asset class must independently show
    sustained institutional inflow/outflow. The result is not an order.
    """
    if limit_per_side < 1 or limit_per_side > 100:
        raise ValueError("limit_per_side must be between 1 and 100")
    if rotation.get("status") != "OK":
        return {
            "status": "BLOCKED_ROTATION_UNAVAILABLE",
            "buy_watch": [],
            "distribution_watch": [],
            "broker_orders_submitted": False,
        }

    asset_rotation = rotation.get("asset_rotation")
    if not isinstance(asset_rotation, Sequence) or isinstance(asset_rotation, (str, bytes)):
        return {
            "status": "BLOCKED_ROTATION_SCHEMA",
            "buy_watch": [],
            "distribution_watch": [],
            "broker_orders_submitted": False,
        }

    inflow_classes = {
        str(item.get("asset_class"))
        for item in asset_rotation
        if isinstance(item, Mapping)
        and item.get("sustained_state") == "SUSTAINED_INFLOW"
    }
    outflow_classes = {
        str(item.get("asset_class"))
        for item in asset_rotation
        if isinstance(item, Mapping)
        and item.get("sustained_state") == "SUSTAINED_OUTFLOW"
    }

    buy_watch: list[dict] = []
    distribution_watch: list[dict] = []
    seen_buy: set[str] = set()
    seen_distribution: set[str] = set()
    for source in sustained_instruments:
        if not isinstance(source, Mapping):
            continue
        if source.get("broker_mapping_status") != "EXACT_ACTIVE_MATCH":
            continue
        isin = str(source.get("broker_isin") or "").strip()
        symbol = str(source.get("symbol") or "").strip()
        asset_class = str(source.get("asset_class") or "").strip()
        if not isin or not symbol or not asset_class:
            continue

        common = {
            "symbol": symbol,
            "asset_class": asset_class,
            "broker_isin": isin,
            "smart_money_score": float(source.get("smart_money_score") or 0.0),
            "legal_flow_turnover_pct": float(
                source.get("legal_flow_turnover_pct") or 0.0
            ),
            "real_flow_turnover_pct": float(
                source.get("real_flow_turnover_pct") or 0.0
            ),
            "price_change_pct": source.get("price_change_pct"),
            "vwap_premium_pct": float(source.get("vwap_premium_pct") or 0.0),
            "turnover_rial": int(source.get("turnover_rial") or 0),
        }
        code = str(source.get("ins_code") or "").strip()
        if (
            source.get("sustained_state") == "SUSTAINED_ACCUMULATION"
            and asset_class in inflow_classes
            and code not in seen_buy
        ):
            buy_watch.append({**common, "action": "BUY_WATCH"})
            seen_buy.add(code)
        elif (
            source.get("sustained_state") == "SUSTAINED_DISTRIBUTION"
            and asset_class in outflow_classes
            and code not in seen_distribution
        ):
            distribution_watch.append({**common, "action": "DISTRIBUTION_WATCH"})
            seen_distribution.add(code)

    buy_watch.sort(
        key=lambda item: (
            -item["smart_money_score"],
            -item["legal_flow_turnover_pct"],
            -item["turnover_rial"],
            item["symbol"],
        )
    )
    distribution_watch.sort(
        key=lambda item: (
            item["smart_money_score"],
            item["legal_flow_turnover_pct"],
            -item["turnover_rial"],
            item["symbol"],
        )
    )
    return {
        "status": "OK",
        "sustained_inflow_classes": len(inflow_classes),
        "sustained_outflow_classes": len(outflow_classes),
        "buy_watch": buy_watch[:limit_per_side],
        "distribution_watch": distribution_watch[:limit_per_side],
        "broker_orders_submitted": False,
    }
