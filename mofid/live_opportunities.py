"""Read-only short-horizon ranking over authenticated public market quotes.

This is an exploratory watchlist layer, not a calibrated forecast or order
signal. It needs a genuine intraday baseline and rejects stale/incomplete data.
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from math import isfinite, log10
import time
from datetime import datetime
from typing import Mapping, Sequence

from .market_sessions import TEHRAN, market_state


@dataclass(frozen=True)
class QuoteSample:
    timestamp: float
    price: float
    previous_close: float
    traded_value_rial: float
    traded_shares: float
    best_bid: float
    best_ask: float
    trade_date: int | None


def _number(value: object, default: float = 0.0) -> float:
    try:
        result = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return default
    return result if isfinite(result) else default


def _clip(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, value))


class LiveOpportunityEngine:
    """In-memory 1h/4h/daily momentum and liquidity watchlist."""

    def __init__(
        self,
        *,
        max_history_seconds: int = 6 * 60 * 60,
        max_quote_age_seconds: int = 20 * 60,
        max_samples_per_symbol: int = 120,
    ) -> None:
        self.max_history_seconds = max_history_seconds
        self.max_quote_age_seconds = max_quote_age_seconds
        self.max_samples_per_symbol = max_samples_per_symbol
        self._history: dict[str, deque[tuple[str, str, QuoteSample]]] = defaultdict(deque)

    def observe(
        self,
        rows: Sequence[Mapping[str, object]],
        *,
        observed_at: float | None = None,
    ) -> int:
        """Store a batch of public market quotes in process memory only."""
        timestamp = time.time() if observed_at is None else float(observed_at)
        if not isfinite(timestamp) or timestamp <= 0:
            return 0
        accepted = 0
        for row in rows:
            isin = str(row.get("isin") or "").strip()
            symbol = str(row.get("symbol") or isin).strip()[:60]
            if not isin:
                continue
            price = _number(row.get("last_price"))
            close = _number(row.get("close_price"))
            if price <= 0 or close <= 0:
                continue
            raw_trade_date = row.get("trade_date")
            if raw_trade_date is None:
                trade_date = int(datetime.fromtimestamp(timestamp, TEHRAN).strftime("%Y%m%d"))
            else:
                try:
                    parsed_trade_date = int(str(raw_trade_date).strip())
                    trade_date = parsed_trade_date if 20100101 <= parsed_trade_date <= 29991231 else None
                except (TypeError, ValueError, OverflowError):
                    trade_date = None
            sample = QuoteSample(
                timestamp=timestamp,
                price=price,
                previous_close=close,
                traded_value_rial=max(0.0, _number(row.get("traded_value_rial"))),
                traded_shares=max(0.0, _number(row.get("traded_shares"))),
                best_bid=max(0.0, _number(row.get("best_buy_price"))),
                best_ask=max(0.0, _number(row.get("best_sell_price"))),
                trade_date=trade_date,
            )
            history = self._history[isin]
            if history and timestamp <= history[-1][2].timestamp:
                if timestamp == history[-1][2].timestamp:
                    history[-1] = (
                        symbol,
                        str(row.get("market_class") or "instrument_specific"),
                        sample,
                    )
                continue
            history.append((
                symbol,
                str(row.get("market_class") or "instrument_specific"),
                sample,
            ))
            cutoff = timestamp - self.max_history_seconds
            while history and history[0][2].timestamp < cutoff:
                history.popleft()
            while len(history) > self.max_samples_per_symbol:
                history.popleft()
            accepted += 1
        return accepted

    @staticmethod
    def _reference_sample(
        history: Sequence[tuple[str, str, QuoteSample]],
        now: float,
        target_seconds: int,
    ) -> QuoteSample | None:
        # Tolerate slow rotating batches while never comparing with a very old
        # quote that would make a short-horizon return look artificially large.
        lower = target_seconds * 0.70
        upper = target_seconds * 1.35
        candidates = [
            item[2] for item in history
            if lower <= now - item[2].timestamp <= upper
        ]
        if not candidates:
            return None
        return min(candidates, key=lambda sample: abs((now - sample.timestamp) - target_seconds))

    def rank(
        self,
        *,
        now: float | None = None,
        limit: int = 10,
        allow_closed_market_reference: bool = False,
    ) -> list[dict]:
        current = time.time() if now is None else float(now)
        current_tehran = datetime.fromtimestamp(current, TEHRAN)
        current_trade_date = int(current_tehran.strftime("%Y%m%d"))
        ranked: list[dict] = []
        for isin, history in self._history.items():
            if not history:
                continue
            symbol, market_class, latest = history[-1]
            quote_age = current - latest.timestamp
            if quote_age < 0:
                continue
            current_state = market_state(market_class, current_tehran)
            observed_trade_date = int(
                datetime.fromtimestamp(latest.timestamp, TEHRAN).strftime("%Y%m%d")
            )
            offline_reference_eligible = (
                allow_closed_market_reference
                and current_state == "CLOSED"
                and latest.trade_date is not None
                and latest.trade_date == observed_trade_date
                and latest.trade_date <= current_trade_date
            )
            if not offline_reference_eligible and quote_age > self.max_quote_age_seconds:
                continue
            # After-hours movement is measured from the last market observation,
            # not from wall-clock time. Only the latest persisted trade date is
            # used, and broker ticket price/band/cash/order checks stay live.
            reference_now = latest.timestamp if offline_reference_eligible else current
            latest_session_day = datetime.fromtimestamp(latest.timestamp, TEHRAN).date()
            if offline_reference_eligible:
                session_history = [item for item in history if item[2].trade_date == latest.trade_date]
            else:
                session_history = [
                    item for item in history
                    if datetime.fromtimestamp(item[2].timestamp, TEHRAN).date() == latest_session_day
                ]
            one_hour = self._reference_sample(session_history, reference_now, 60 * 60)
            two_hour = self._reference_sample(session_history, reference_now, 2 * 60 * 60)
            four_hour = (
                None if market_class == "equity"
                else self._reference_sample(session_history, reference_now, 4 * 60 * 60)
            )
            day_change = (latest.price / latest.previous_close - 1.0) * 100.0
            one_hour_change = (
                (latest.price / one_hour.price - 1.0) * 100.0
                if one_hour and one_hour.price > 0 else None
            )
            two_hour_change = (
                (latest.price / two_hour.price - 1.0) * 100.0
                if two_hour and two_hour.price > 0 else None
            )
            four_hour_change = (
                (latest.price / four_hour.price - 1.0) * 100.0
                if four_hour and four_hour.price > 0 else None
            )
            turnover_change = (
                latest.traded_value_rial - one_hour.traded_value_rial
                if one_hour is not None else None
            )
            spread_pct = None
            if latest.best_bid > 0 and latest.best_ask > 0:
                mid = (latest.best_bid + latest.best_ask) / 2.0
                if mid > 0:
                    spread_pct = abs(latest.best_ask - latest.best_bid) / mid * 100.0

            if one_hour_change is None:
                score = None
                state = "COLLECTING_1H_BASELINE"
            else:
                h1_points = 35.0 * _clip(one_hour_change / 2.5, 0.0, 1.0)
                h4_points = (
                    20.0 * _clip(four_hour_change / 5.0, 0.0, 1.0)
                    if four_hour_change is not None else 0.0
                )
                # Equity has no four-hour continuous session. Reallocate that
                # unavailable factor to the completed-day move instead of
                # silently lowering equity scores or fabricating a 4h return.
                day_weight = 35.0 if market_class == "equity" else 15.0
                day_points = day_weight * _clip(day_change / 7.5, 0.0, 1.0)
                activity_points = 0.0
                if turnover_change is not None and turnover_change > 0:
                    activity_points = 10.0 * _clip(
                        log10(1.0 + turnover_change / 1_000_000_000.0) / 2.0,
                        0.0,
                        1.0,
                    )
                liquidity_points = 10.0 * _clip(
                    log10(1.0 + latest.traded_value_rial / 1_000_000_000.0) / 2.0,
                    0.0,
                    1.0,
                )
                spread_points = (
                    10.0 * _clip(1.0 - spread_pct / 2.5, 0.0, 1.0)
                    if spread_pct is not None else 0.0
                )
                score = round(_clip(
                    h1_points + h4_points + day_points + activity_points
                    + liquidity_points + spread_points,
                    0.0,
                    100.0,
                ), 1)
                confirmed_h4 = four_hour_change is None or four_hour_change > 0
                tight_spread = spread_pct is None or spread_pct <= 2.5
                state = (
                    "SHORT_TERM_WATCH"
                    if one_hour_change > 0 and day_change > 0
                    and (turnover_change is None or turnover_change > 0)
                    and confirmed_h4 and tight_spread
                    else "OBSERVE_ONLY"
                )

            ranked.append({
                "isin": isin,
                "symbol": symbol,
                "market_class": market_class,
                "watch_state": state,
                "priority_score": score,
                "change_1h_pct": round(one_hour_change, 2) if one_hour_change is not None else None,
                "change_2h_pct": round(two_hour_change, 2) if two_hour_change is not None else None,
                "change_4h_pct": round(four_hour_change, 2) if four_hour_change is not None else None,
                "change_day_pct": round(day_change, 2),
                "turnover_1h_change_rial": round(turnover_change, 0) if turnover_change is not None else None,
                "spread_pct": round(spread_pct, 3) if spread_pct is not None else None,
                "quote_age_seconds": round(quote_age),
                "sample_count": len(session_history),
                "market_trade_date": latest.trade_date,
                "market_state": current_state,
                "offline_reference_eligible": offline_reference_eligible,
                "evidence": "BROKER_MARKET_FEED_QUOTES_NOT_BACKTEST_VALIDATED",
            })

        ranked.sort(
            key=lambda item: (
                item["priority_score"] is None,
                -(item["priority_score"] or 0.0),
                -(item["change_1h_pct"] or 0.0),
                item["symbol"],
            )
        )
        return ranked[:max(0, limit)]
