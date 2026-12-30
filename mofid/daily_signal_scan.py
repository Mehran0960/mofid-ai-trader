"""Post-session multi-strategy opportunity scanner for Mofid-listed assets.

The scanner reads public market data and daily OHLC history, then emits ranked
paper candidates for the next session. It does not submit, amend, or cancel
broker orders. A candidate is only valid if the next opening price is within
the displayed ATR-based entry band.
"""
from __future__ import annotations

import csv
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Mapping, Sequence
from zoneinfo import ZoneInfo

from .daily_history import fetch_daily_history
from .broker_market_feed import BrokerMarketFeedError, fetch_broker_universe
from .market_data import fetch_market_watch
from .paper_session_report import fetch_json
from .paper_portfolio import (
    PaperPortfolioConfig,
    initial_paper_state,
    process_paper_session,
)
from .regime import MarketRegime, classify_market_context
from .strategy import STRATEGY_NAMES, Signal, atr, analyze_long_entry
from .opportunity_policy import select_top_opportunities
from .historical_research import select_liquid_universe
from .shared_macro_context import fetch_shared_macro_context

TEHRAN = ZoneInfo("Asia/Tehran")
MAX_UNIVERSE = 50
DAILY_CLASS_LIMITS = {
    "equity": 20,
    "fixed_income": 10,
    "gold_silver": 10,
    "agriculture": 5,
    "instrument_specific": 5,
}
MIN_HISTORY_BARS = 120
# Only strategy selected by the latest sealed historical hold-out is paper-eligible.
# Other families remain visible for research and must pass a fresh walk-forward first.
PAPER_STRATEGY = "breakout_20"
MIN_SYMBOLS = 5
WORKERS = 6
OUTPUT_DIR = Path("reports")


def restore_paper_state(starting_cash_rial: int) -> tuple[dict | None, str]:
    """Restore the persistent virtual ledger from the GitHub Actions cache.

    A verified seed is allowed only during the one-time migration to cache.
    Once the cache is established, a cache miss is fail-closed and never resets
    the virtual account to its starting balance.
    """
    state_path = OUTPUT_DIR / "paper-portfolio-state.json"
    seed_allowed = os.environ.get("PAPER_STATE_ALLOW_SEED", "false").strip().lower() in {
        "1", "true", "yes"
    }

    def validate_state(state: object) -> tuple[dict | None, str]:
        if not isinstance(state, dict) or state.get("schema_version") != 1:
            return None, "PAPER_STATE_SCHEMA_INVALID"
        try:
            if float(state.get("starting_cash_rial") or 0) != float(starting_cash_rial):
                return None, "PAPER_STATE_CAPITAL_MISMATCH"
            last_date = int(state.get("last_processed_market_date") or 0)
            if last_date and last_date < 20100101:
                return None, "PAPER_STATE_MARKET_DATE_INVALID"
            if float(state.get("cash_rial")) < 0:
                return None, "PAPER_STATE_NEGATIVE_CASH"
            if not isinstance(state.get("positions"), list):
                return None, "PAPER_STATE_POSITIONS_INVALID"
            if not isinstance(state.get("pending_entries"), list):
                return None, "PAPER_STATE_PENDING_INVALID"
            if not isinstance(state.get("closed_trades"), list):
                return None, "PAPER_STATE_TRADES_INVALID"
        except (TypeError, ValueError, OverflowError):
            return None, "PAPER_STATE_FIELDS_INVALID"
        return state, "OK"

    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None, "PAPER_STATE_CACHE_UNREADABLE"
        validated, reason = validate_state(state)
        if validated is None:
            return None, reason
        return validated, "RESTORED_FROM_ACTIONS_CACHE"

    if seed_allowed:
        seed_path = Path(__file__).with_name("paper-portfolio-state.seed.json")
        try:
            state = json.loads(seed_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None, "PAPER_STATE_SEED_UNAVAILABLE"
        validated, reason = validate_state(state)
        if validated is None:
            return None, "PAPER_STATE_SEED_INVALID_" + reason
        return validated, "BOOTSTRAPPED_VERIFIED_INITIAL_SEED"

    return None, "PAPER_STATE_CACHE_MISSING_FAIL_CLOSED"


def select_history_universe(selected: Sequence[Mapping[str, object]]) -> list[Mapping[str, object]]:
    """Return the full daily research universe, capped at MAX_UNIVERSE."""
    return list(selected[:MAX_UNIVERSE])


def select_paper_candidates(candidates: Sequence[Mapping[str, object]]) -> list[Mapping[str, object]]:
    """Promote only the historically selected strategy into the Paper ledger."""
    return [item for item in candidates if item.get("strategy") == PAPER_STRATEGY]


def paper_portfolio_summary(state: dict) -> dict:
    positions = state.get("positions", [])
    pending = state.get("pending_entries", [])
    trades = state.get("closed_trades", [])
    equity = float(state.get("last_equity_rial", state.get("cash_rial", 0.0)))
    start = float(state.get("starting_cash_rial", equity))
    total_net = equity - start
    return {
        "starting_cash_rial": start,
        "cash_rial": float(state.get("cash_rial", 0.0)),
        "equity_rial": equity,
        "net_pnl_rial": total_net,
        "return_pct": total_net / start * 100.0 if start > 0 else 0.0,
        "peak_equity_rial": float(state.get("peak_equity_rial", equity)),
        "drawdown_pct": float(state.get("last_drawdown_pct", 0.0)),
        "open_positions": len(positions),
        "pending_entries": len(pending),
        "closed_trade_count": len(trades),
        "daily_halted": bool(state.get("daily_halted", False)),
        "halted": bool(state.get("halted", False)),
        "positions": positions,
        "pending": pending,
        "recent_trades": trades[-10:],
    }


def _number(value: object, default: float = 0.0) -> float:
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return default


def _write_report(
    payload: dict,
    markdown: str,
    csv_rows: list[dict],
    paper_state: dict | None,
) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUTPUT_DIR / "daily-opportunity-scan.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (OUTPUT_DIR / "daily-opportunity-scan.md").write_text(
        markdown,
        encoding="utf-8",
    )
    if paper_state is not None:
        (OUTPUT_DIR / "paper-portfolio-state.json").write_text(
            json.dumps(paper_state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    csv_path = OUTPUT_DIR / "daily-opportunity-scan.csv"
    fieldnames = [
        "rank", "symbol", "strategy", "paper_eligible", "signal_score",
        "last_close", "entry_min", "entry_max", "stop_reference",
        "target_reference", "target_net_pct", "risk_multiplier",
        "market_regime", "history_bars", "trade_date", "signal_reason",
        "entry_policy",
    ]
    with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(csv_rows)

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(markdown + "\n")


def _write_failure_report(
    generated_at: str,
    status: str,
    detail_code: str,
    diagnostics: dict | None = None,
) -> int:
    diagnostic_values = diagnostics or {}
    requested_date = diagnostic_values.get("requested_market_date") or diagnostic_values.get("market_date")
    try:
        requested_date = int(requested_date) if requested_date is not None else None
    except (TypeError, ValueError, OverflowError):
        requested_date = None
    payload = {
        "generated_at_tehran": generated_at,
        "generated_date_tehran": generated_at[:10],
        "market_date": requested_date,
        "market_date_source": "CONFIRMED" if requested_date else "UNAVAILABLE",
        "requested_market_date": requested_date,
        "status": status,
        "detail_code": detail_code,
        "diagnostics": diagnostic_values,
        "candidates": [],
        "live_orders_enabled": False,
        "private_account_data_used": False,
    }
    markdown = [
        "# Mofid scan diagnostic",
        f"- Generated (Tehran): **{generated_at}**",
        f"- Status: **{status}**",
        f"- Detail: **{detail_code}**",
        "- No new paper entries were created.",
        "- No broker order was submitted.",
        "- Live orders enabled: **false**",
    ]
    for key, value in (diagnostics or {}).items():
        if isinstance(value, (str, int, float, bool)) or value is None:
            markdown.append(f"- {key}: **{value}**")
    _write_report(payload, "\n".join(markdown), [], None)
    print(f"RESULT={status}")
    print(f"DETAIL_CODE={detail_code}")
    print("LIVE_ORDERS_ENABLED=false")
    return 2


def _candidate_row(
    symbol: str,
    bars: list,
    signal: Signal,
    strategy_name: str,
    regime_label: str,
) -> dict:
    last = bars[-1]
    reference = float(last.candle.close)
    volatility = atr([bar.candle for bar in bars[-120:]], 14)
    entry_buffer = 0.5 * volatility
    return {
        "symbol": symbol,
        "strategy": strategy_name,
        "signal_score": signal.score,
        "last_close": reference,
        "entry_min": max(0.0, reference - entry_buffer),
        "entry_max": reference + entry_buffer,
        "stop_reference": float(signal.stop_price),
        "target_reference": float(signal.target_price),
        "target_net_pct": float(signal.expected_net_edge_pct or 0.0),
        "risk_multiplier": 0.5 if regime_label == "NEUTRAL" else 1.0,
        "market_regime": regime_label,
        "history_bars": len(bars),
        "trade_date": last.trade_date,
        "signal_reason": signal.reason,
        "entry_policy": "NEXT_SESSION_OPEN_ONLY_IF_WITHIN_ENTRY_BAND",
    }


def scan_candidates(
    histories: Mapping[str, list],
    *,
    market_date: int,
    regime_label: str,
) -> list[dict]:
    """Pure scanner logic separated for unit testing."""
    if regime_label in ("UNKNOWN", "BEAR"):
        return []

    best_by_symbol: dict[str, dict] = {}
    for symbol, bars in histories.items():
        ordered = sorted(bars, key=lambda bar: bar.timestamp_ms)
        if len(ordered) < MIN_HISTORY_BARS:
            continue
        if ordered[-1].trade_date != market_date:
            continue

        candles = [bar.candle for bar in ordered[-120:]]
        for strategy_name in STRATEGY_NAMES:
            signal = analyze_long_entry(
                candles,
                strategy_name=strategy_name,
            )
            if signal.action != "BUY_CANDIDATE":
                continue
            candidate = _candidate_row(
                symbol,
                ordered,
                signal,
                strategy_name,
                regime_label,
            )
            previous = best_by_symbol.get(symbol)
            if previous is None or (
                candidate["signal_score"],
                candidate["target_net_pct"],
            ) > (
                previous["signal_score"],
                previous["target_net_pct"],
            ):
                best_by_symbol[symbol] = candidate

    return sorted(
        best_by_symbol.values(),
        key=lambda item: (
            -item["signal_score"],
            -item["target_net_pct"],
            item["symbol"],
        ),
    )


def summarize_strategy_diagnostics(
    histories: Mapping[str, list],
    *,
    market_date: int,
    regime_label: str,
) -> dict:
    """Count qualified candidates and rejection reasons for each strategy family.

    This is observability only: it does not change candidate eligibility or
    weaken any market, data-quality, or execution-cost filter.
    """
    diagnostics = {
        name: {
            "evaluated_symbols": 0,
            "candidates": 0,
            "blocked_by_regime": False,
            "rejections": {},
        }
        for name in STRATEGY_NAMES
    }
    if regime_label in ("UNKNOWN", "BEAR"):
        for item in diagnostics.values():
            item["blocked_by_regime"] = True
        return diagnostics

    for symbol, bars in histories.items():
        ordered = sorted(bars, key=lambda bar: bar.timestamp_ms)
        if len(ordered) < MIN_HISTORY_BARS or ordered[-1].trade_date != market_date:
            continue
        candles = [bar.candle for bar in ordered[-120:]]
        for strategy_name in STRATEGY_NAMES:
            signal = analyze_long_entry(candles, strategy_name=strategy_name)
            item = diagnostics[strategy_name]
            item["evaluated_symbols"] += 1
            if signal.action == "BUY_CANDIDATE":
                item["candidates"] += 1
            else:
                reason = signal.reason or signal.action or "UNKNOWN_REJECTION"
                if reason.startswith("FILTERS_NOT_ALIGNED:"):
                    failed_checks = [
                        part.strip()
                        for part in reason.split(":", 1)[1].split(",")
                        if part.strip()
                    ]
                    reasons = failed_checks or ["FILTERS_NOT_ALIGNED"]
                else:
                    reasons = [reason.split(":", 1)[0]]
                rejections = item["rejections"]
                for rejection in reasons:
                    rejections[rejection] = rejections.get(rejection, 0) + 1
    return diagnostics


def resolve_market_session_date(
    histories: Mapping[str, list],
    requested_market_date: int,
    *,
    min_symbols: int = MIN_SYMBOLS,
) -> tuple[int | None, str]:
    """Accept only a date supported by a minimum cross-section of daily bars.

    If the latest market-watch snapshot has no corresponding completed daily
    bars (pre-open, holiday, stale quote), fall back to the latest shared
    historical session at or before that date. Never invent a trading date.
    """
    counts: dict[int, int] = {}
    for bars in histories.values():
        dates = {
            int(bar.trade_date)
            for bar in bars
            if int(bar.trade_date) <= int(requested_market_date)
        }
        if not dates:
            continue
        latest_date = max(dates)
        counts[latest_date] = counts.get(latest_date, 0) + 1

    if counts.get(int(requested_market_date), 0) >= min_symbols:
        return int(requested_market_date), "REQUESTED_MARKET_DATE_CONFIRMED"
    eligible = [
        date for date, count in counts.items()
        if count >= min_symbols and date <= int(requested_market_date)
    ]
    if not eligible:
        return None, "NO_SHARED_DAILY_HISTORY_DATE"
    return max(eligible), "FALLBACK_TO_LATEST_SHARED_DAILY_HISTORY"


def classify_daily_history_breadth(
    histories: Mapping[str, list],
    market_date: int,
    *,
    min_symbols: int = MIN_SYMBOLS,
) -> MarketRegime:
    """Infer broad direction from the same-session adjusted daily close breadth."""
    advances = declines = unchanged = 0
    for bars in histories.values():
        ordered = sorted(bars, key=lambda bar: (bar.trade_date, bar.timestamp_ms))
        current = [bar for bar in ordered if int(bar.trade_date) == int(market_date)]
        previous = [bar for bar in ordered if int(bar.trade_date) < int(market_date)]
        if not current or not previous:
            continue
        close = float(current[-1].candle.close)
        prior_close = float(previous[-1].candle.close)
        if close > prior_close:
            advances += 1
        elif close < prior_close:
            declines += 1
        else:
            unchanged += 1

    total = advances + declines + unchanged
    if total < min_symbols:
        return MarketRegime("UNKNOWN", None, None, None, "INSUFFICIENT_DAILY_HISTORY_BREADTH")
    moving = advances + declines
    if moving < min_symbols:
        return MarketRegime("UNKNOWN", None, None, None, "INSUFFICIENT_DAILY_MOVERS")
    # Unchanged instruments are excluded so a flat tape is not labelled bear.
    ratio = advances / moving
    if ratio >= 0.65:
        label, reason = "BULL", "DAILY_HISTORY_STRONG_LIQUID_UNIVERSE_BREADTH"
    elif ratio <= 0.35:
        label, reason = "BEAR", "DAILY_HISTORY_WEAK_LIQUID_UNIVERSE_BREADTH"
    else:
        label, reason = "NEUTRAL", "DAILY_HISTORY_MIXED_LIQUID_UNIVERSE_BREADTH"
    return MarketRegime(label, ratio, None, None, reason)


def combine_market_regimes(
    context_regime: MarketRegime,
    daily_regime: MarketRegime,
) -> MarketRegime:
    """A bullish reading from one source alone is neutral / half-risk."""
    known = [
        item for item in (context_regime, daily_regime)
        if item.label != "UNKNOWN"
    ]
    if not known:
        return MarketRegime("UNKNOWN", None, None, None, "NO_VALID_MARKET_BREADTH")
    if any(item.label == "BEAR" for item in known):
        return MarketRegime(
            "BEAR", daily_regime.advance_ratio,
            context_regime.index_positive,
            context_regime.equal_weighted_positive,
            "CONSERVATIVE_BEAR_CONSENSUS:" + "+".join(item.reason for item in known),
        )
    if len(known) == 2 and all(item.label == "BULL" for item in known):
        return MarketRegime(
            "BULL", daily_regime.advance_ratio,
            context_regime.index_positive,
            context_regime.equal_weighted_positive,
            "DUAL_SOURCE_BULL_CONSENSUS",
        )
    reason = (
        "SINGLE_SOURCE_BULL_REDUCED_RISK"
        if len(known) == 1 and known[0].label == "BULL"
        else "MIXED_OR_SINGLE_SOURCE_BREADTH_REDUCED_RISK"
    )
    return MarketRegime(
        "NEUTRAL", daily_regime.advance_ratio,
        context_regime.index_positive,
        context_regime.equal_weighted_positive,
        reason,
    )


def shared_market_dates(
    histories: Mapping[str, list],
    *,
    min_symbols: int = 1,
) -> list[int]:
    """Dates with a minimum number of instruments, for chronological replay."""
    counts: dict[int, set[str]] = {}
    for symbol, bars in histories.items():
        for day in {int(bar.trade_date) for bar in bars}:
            counts.setdefault(day, set()).add(symbol)
    return sorted(day for day, symbols in counts.items() if len(symbols) >= min_symbols)


def bars_for_market_date(
    histories: Mapping[str, list],
    market_date: int,
) -> dict:
    """Return one last daily bar per instrument for a given session."""
    result = {}
    for symbol, bars in histories.items():
        matches = [bar for bar in bars if int(bar.trade_date) == int(market_date)]
        if matches:
            result[symbol] = max(matches, key=lambda bar: bar.timestamp_ms)
    return result



def select_broker_history_universe(
    payload: object,
    *,
    expected_trade_date: int,
    max_symbols: int = MAX_UNIVERSE,
    rotation_slot: int = 0,
) -> tuple[int | None, list[dict]]:
    """Select same-session TSETMC IDs from persisted Mofid quotes for history pulls."""
    if not isinstance(payload, dict) or not isinstance(payload.get("rows"), list):
        return None, []
    trade_date, selected = select_liquid_universe(
        payload["rows"],
        max_symbols=max_symbols,
        class_limits=DAILY_CLASS_LIMITS,
        rotation_slot=rotation_slot,
    )
    if trade_date != int(expected_trade_date) or len(selected) < MIN_SYMBOLS:
        return None, []
    def valid_identifier(value: object) -> bool:
        identifier = str(value or "").strip().upper()
        return identifier.isdigit() or (
            len(identifier) == 12 and identifier[:2].isalpha() and identifier.isalnum()
        )

    if any(not valid_identifier(item.get("ins_code")) for item in selected):
        return None, []
    return trade_date, selected


def should_use_broker_universe(
    latest_rows: object,
    *,
    today_trade_date: int,
    max_age_days: int = 5,
) -> bool:
    """Prefer the latest broker session when the monitor cache is stale."""
    if not isinstance(latest_rows, list) or not latest_rows:
        return True
    dates = []
    for row in latest_rows:
        if not isinstance(row, dict):
            continue
        try:
            date = int(row.get("trade_date") or 0)
        except (TypeError, ValueError, OverflowError):
            continue
        if date >= 20100101:
            dates.append(date)
    if not dates:
        return True
    latest_date = max(dates)
    try:
        age_days = (
            datetime.strptime(str(int(today_trade_date)), "%Y%m%d").date()
            - datetime.strptime(str(latest_date), "%Y%m%d").date()
        ).days
    except ValueError:
        return True
    return age_days < 0 or age_days > max_age_days


def main() -> int:
    generated_at = datetime.now(TEHRAN).isoformat(timespec="seconds")
    starting_cash = int(os.environ.get("PAPER_STARTING_CASH_RIAL", "100000000"))

    try:
        health = fetch_json("/health")
        latest_payload = fetch_json("/latest?limit=500")
        context_payload = fetch_json("/context")
    except Exception as exc:
        return _write_failure_report(
            generated_at,
            "SCAN_DATA_SOURCE_UNAVAILABLE",
            type(exc).__name__,
        )

    # Shared news/global-market intelligence is an independent, fail-soft
    # research annotation. It never replaces Mofid-local breadth, prices or risk.
    shared_macro = fetch_shared_macro_context()

    if health.get("service") != "mofid-equity-shadow" or health.get("live_orders_enabled") is not False:
        return _write_failure_report(
            generated_at,
            "INVALID_OR_UNSAFE_MARKET_MONITOR",
            "MARKET_MONITOR_HEALTH_CHECK_FAILED",
        )

    latest_rows = latest_payload.get("rows")
    today_trade_date = int(datetime.now(TEHRAN).strftime("%Y%m%d"))
    valid_dates = [
        int(row.get("trade_date") or 0)
        for row in latest_rows
        if isinstance(row, dict) and int(row.get("trade_date") or 0) >= 20100101
    ] if isinstance(latest_rows, list) else []
    market_date = max(valid_dates) if valid_dates else None
    latest_rows_stale = should_use_broker_universe(
        latest_rows,
        today_trade_date=today_trade_date,
        max_age_days=5,
    )

    universe_source = "CLOUDFLARE_FRESH_MARKET_MONITOR"
    if latest_rows_stale:
        broker_universe_used = False
        try:
            broker_universe = fetch_broker_universe(today_trade_date)
            broker_expected_date = int(broker_universe.get("trade_date") or today_trade_date)
            broker_date, broker_selected = select_broker_history_universe(
                broker_universe,
                expected_trade_date=broker_expected_date,
                max_symbols=MAX_UNIVERSE,
                rotation_slot=int(datetime.now(TEHRAN).timestamp() // 86400),
            )
            if broker_date == broker_expected_date and len(broker_selected) >= MIN_SYMBOLS:
                market_date, selected = broker_date, broker_selected
                universe_source = "MOFID_BROKER_SESSION_QUOTES_ISIN_OR_TSETMC"
                broker_universe_used = True
        except (BrokerMarketFeedError, ValueError):
            broker_universe_used = False

        if not broker_universe_used:
            try:
                snapshot = fetch_market_watch()
                market_date, selected = select_liquid_universe(
                    snapshot.get("rows"),
                    fallback_date=today_trade_date,
                    max_symbols=MAX_UNIVERSE,
                    class_limits=DAILY_CLASS_LIMITS,
                    rotation_slot=int(datetime.now(TEHRAN).timestamp() // 86400),
                )
                universe_source = "TSETMC_MARKET_WATCH_UNIVERSE_ONLY"
            except Exception as exc:
                return _write_failure_report(
                    generated_at,
                    "NO_CURRENT_UNIVERSE",
                    type(exc).__name__,
                )
    else:
        market_date, selected = select_liquid_universe(
            latest_rows,
            max_symbols=MAX_UNIVERSE,
            class_limits=DAILY_CLASS_LIMITS,
            rotation_slot=int(datetime.now(TEHRAN).timestamp() // 86400),
        )

    if market_date is None or len(selected) < MIN_SYMBOLS:
        return _write_failure_report(
            generated_at,
            "INSUFFICIENT_CURRENT_UNIVERSE",
            "LESS_THAN_MINIMUM_LIQUID_SYMBOLS",
            {"symbols_found": len(selected), "market_date": market_date},
        )

    context = context_payload.get("context") if isinstance(context_payload, dict) else None
    if not isinstance(context, dict) or int(context.get("trade_date") or 0) != market_date:
        regime_label = "UNKNOWN"
        regime_reason = "NO_SAME_SESSION_MARKET_CONTEXT"
    else:
        regime = classify_market_context(context)
        regime_label = regime.label
        regime_reason = regime.reason

    histories: dict[str, list] = {}
    history_failures = 0
    history_with_any_bars = 0
    history_short = 0
    history_empty = 0
    history_universe = select_history_universe(selected)
    selected_class_counts: dict[str, int] = {}
    for item in selected:
        market_class = str(item.get("market_class") or "instrument_specific")
        selected_class_counts[market_class] = selected_class_counts.get(market_class, 0) + 1
    selected_class_counts = dict(sorted(selected_class_counts.items()))
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [
            pool.submit(fetch_daily_history, item)
            for item in history_universe
        ]
        for future in as_completed(futures):
            try:
                key, bars, failed = future.result()
            except Exception:
                history_failures += 1
                continue
            if failed:
                history_failures += 1
            elif bars:
                history_with_any_bars += 1
                if len(bars) >= MIN_HISTORY_BARS:
                    histories[key] = bars
                else:
                    history_short += 1
            else:
                history_empty += 1

    requested_market_date = market_date
    effective_market_date, market_date_source = resolve_market_session_date(
        histories,
        requested_market_date,
        min_symbols=MIN_SYMBOLS,
    )
    if effective_market_date is None:
        return _write_failure_report(
            generated_at,
            "INSUFFICIENT_CURRENT_DAILY_HISTORY",
            "NO_SHARED_SESSION_WITH_MINIMUM_SYMBOL_COVERAGE",
            {
                "requested_market_date": requested_market_date,
                "symbols_selected": len(selected),
                "symbols_queried_for_history": len(history_universe),
                "symbols_with_any_history": history_with_any_bars,
                "symbols_with_120_plus_bars": len(histories),
                "symbols_with_short_history": history_short,
                "symbols_with_empty_history": history_empty,
                "history_fetch_failures": history_failures,
            },
        )

    market_date = effective_market_date
    today_date = int(datetime.now(TEHRAN).strftime("%Y%m%d"))
    age_days = (
        datetime.strptime(str(today_date), "%Y%m%d").date()
        - datetime.strptime(str(market_date), "%Y%m%d").date()
    ).days
    if age_days < 0 or age_days > 5:
        return _write_failure_report(
            generated_at,
            "STALE_OR_FUTURE_DAILY_HISTORY",
            "DAILY_HISTORY_OUTSIDE_ALLOWED_AGE",
            {"market_date": market_date, "age_days": age_days},
        )

    # Re-evaluate the regime against the actual date confirmed by daily
    # histories. When live breadth is unavailable, daily-history breadth is a
    # conservative fallback; one bullish source means NEUTRAL / half risk.
    context = context_payload.get("context") if isinstance(context_payload, dict) else None
    context_regime = (
        classify_market_context(context)
        if isinstance(context, dict) and int(context.get("trade_date") or 0) == market_date
        else MarketRegime("UNKNOWN", None, None, None, "NO_SAME_SESSION_MARKET_CONTEXT")
    )
    daily_regime = classify_daily_history_breadth(
        histories,
        market_date,
        min_symbols=MIN_SYMBOLS,
    )
    combined_regime = combine_market_regimes(context_regime, daily_regime)
    regime_label = combined_regime.label
    regime_reason = combined_regime.reason

    candidates = scan_candidates(
        histories,
        market_date=market_date,
        regime_label=regime_label,
    )
    strategy_diagnostics = summarize_strategy_diagnostics(
        histories,
        market_date=market_date,
        regime_label=regime_label,
    )
    rows = []
    for index, item in enumerate(candidates[:10], 1):
        row = dict(item)
        row["rank"] = index
        row["paper_eligible"] = row["strategy"] == PAPER_STRATEGY
        rows.append(row)

    paper_candidates = select_paper_candidates(rows)
    top_opportunities = select_top_opportunities(paper_candidates, limit=3)
    paper_state, state_source = restore_paper_state(starting_cash)
    paper_events: list[dict] = []
    if paper_state is not None:
        try:
            valid_dates = shared_market_dates(histories, min_symbols=1)
            previous_processed_date = int(paper_state.get("last_processed_market_date", 0))
            replay_dates = [
                day for day in valid_dates
                if previous_processed_date < day <= market_date
            ]
            if not replay_dates and previous_processed_date == market_date:
                # A first pass may have been blocked only because live context
                # was not yet available; an empty portfolio can refresh signals.
                replay_dates = [market_date]

            for replay_date in replay_dates:
                replay_bars = bars_for_market_date(histories, replay_date)
                replay_daily_regime = classify_daily_history_breadth(
                    histories,
                    replay_date,
                    min_symbols=MIN_SYMBOLS,
                )
                if replay_date == market_date:
                    replay_regime = combined_regime.label
                else:
                    replay_regime = combine_market_regimes(
                        MarketRegime("UNKNOWN", None, None, None, "NO_HISTORICAL_LIVE_CONTEXT"),
                        replay_daily_regime,
                    ).label
                replay_candidates = paper_candidates[:10] if replay_date == market_date else []
                paper_state, session_events = process_paper_session(
                    paper_state,
                    replay_bars,
                    replay_candidates,
                    market_date=replay_date,
                    market_regime=replay_regime,
                    valid_market_dates=valid_dates,
                    config=PaperPortfolioConfig(starting_cash_rial=float(starting_cash)),
                )
                paper_events.extend(session_events)

            portfolio = paper_portfolio_summary(paper_state)
        except Exception as exc:
            paper_state = None
            portfolio = None
            state_source = f"PAPER_PROCESSING_FAILED_{type(exc).__name__}"
    else:
        portfolio = None

    status = "PAPER_SIGNALS_FOUND" if paper_candidates else (
        "RESEARCH_CANDIDATES_ONLY" if rows else (
            "MARKET_REGIME_BLOCKED" if regime_label in ("UNKNOWN", "BEAR")
            else "NO_QUALIFIED_SIGNAL"
        )
    )
    markdown = [
        "# Mofid next-session opportunity scan",
        f"- Generated (Tehran): **{generated_at}**",
        f"- Market session: **{market_date}**",
        f"- Confirmed session source: **{market_date_source}** (requested date: {requested_market_date})",
        f"- Universe source: **{universe_source}**",
        f"- Instruments selected: **{len(selected)}**",
        f"- Asset-class coverage: **{selected_class_counts}**",
        f"- Universe selection: **class-balanced rotating (daily slot {int(datetime.now(TEHRAN).timestamp() // 86400)})**",
        f"- Instruments queried for history: **{len(history_universe)}**",
        f"- Instruments with any daily bars: **{history_with_any_bars}**",
        f"- Instruments with >= {MIN_HISTORY_BARS} daily bars: **{len(histories)}**",
        f"- Instruments with short history: **{history_short}**",
        f"- Instruments with empty history: **{history_empty}**",
        f"- Daily-history fetch failures: **{history_failures}**",
        f"- Market regime: **{regime_label} ({regime_reason})**",
        f"- Live context regime: **{context_regime.label}**",
        f"- Daily-history breadth: **{daily_regime.label} (advance ratio: {daily_regime.advance_ratio if daily_regime.advance_ratio is not None else 'unavailable'})**",
        f"- Portfolio dates replayed: **{len(replay_dates) if 'replay_dates' in locals() else 0}**",
        f"- Paper state: **{state_source}**",
        f"- Virtual starting capital: **{starting_cash:,} IRR** (not broker balance)",
        f"- Paper-eligible strategy: **{PAPER_STRATEGY}**",
        f"- Research candidates: **{len(rows)}**",
        f"- Paper-eligible candidates: **{len(paper_candidates)}**",
        "- Order status: **NO BROKER ORDER SUBMITTED**",
        "",
    ]
    markdown.extend([
        "## Shared global market intelligence (research only)",
        f"- Shared context: **{shared_macro['status']}** ({shared_macro.get('reason') or 'core evidence fresh'})",
        f"- Global regime: **{shared_macro['global_regime']}**",
        f"- Shared-source health: **{shared_macro['source_health']['fresh_primary']} primary / {shared_macro['source_health']['fresh_aggregated']} aggregated / {shared_macro['source_health']['successful']} successful**",
        f"- AI event interpretation: **{shared_macro['analysis_status']}** (available: {shared_macro['analysis_available']})",
        f"- Historical event study: **{(shared_macro.get('historical_event_study') or {}).get('status', 'UNAVAILABLE')}**; descriptive only, not a forecast",
        "- This context is not used as a standalone BUY/SELL signal and cannot override Mofid-local market, account or risk gates.",
        "",
    ])
    if shared_macro.get("summary_fa"):
        markdown.append("**Shared event summary:** " + shared_macro["summary_fa"])
    for headline in shared_macro.get("recent_headlines", [])[:5]:
        source = headline.get("source") or "Source unavailable"
        markdown.append(f"- Headline: {headline['title']} — {source} ({headline['url']})")
    for event in shared_macro.get("upcoming_events", [])[:5]:
        markdown.append(f"- Calendar: {event['scheduled_date']} — {event['name']} [{event['country'] or 'N/A'}]")
    markdown.append("")

    markdown.append("## Strategy filter diagnostics")
    for strategy_name, metrics in strategy_diagnostics.items():
        if metrics["blocked_by_regime"]:
            markdown.append(f"- {strategy_name}: blocked by market regime")
            continue
        reasons = sorted(
            metrics["rejections"].items(),
            key=lambda item: (-item[1], item[0]),
        )
        reason_text = ", ".join(f"{reason}={count}" for reason, count in reasons[:3]) or "none"
        markdown.append(
            f"- {strategy_name}: candidates={metrics['candidates']}, "
            f"evaluated={metrics['evaluated_symbols']}, top_rejections={reason_text}"
        )
    markdown.append("")

    if portfolio is not None:
        markdown.extend([
            "## Persistent paper portfolio",
            f"- Virtual equity: **{portfolio['equity_rial']:,.0f} IRR**",
            f"- Available virtual cash: **{portfolio['cash_rial']:,.0f} IRR**",
            f"- Net PnL: **{portfolio['net_pnl_rial']:,.0f} IRR ({portfolio['return_pct']:.2f}%)**",
            f"- Peak-to-current drawdown: **{portfolio['drawdown_pct']:.2f}%**",
            f"- Open positions: **{portfolio['open_positions']}**",
            f"- Pending next-open entries: **{portfolio['pending_entries']}**",
            f"- Closed paper trades retained: **{portfolio['closed_trade_count']}**",
            f"- Circuit breaker: **{'HALTED' if portfolio['halted'] else 'ACTIVE'}**",
            "",
        ])
        if portfolio["positions"]:
            markdown.append("| Symbol | Strategy | Quantity | Entry | Last mark | Stop | Target |")
            markdown.append("|---|---|---:|---:|---:|---:|---:|")
            for position in portfolio["positions"]:
                markdown.append(
                    f"| {position['symbol']} | {position['strategy']} | "
                    f"{position['quantity']} | {position['entry_reference_price']:.2f} | "
                    f"{position['last_price']:.2f} | {position['stop_price']:.2f} | "
                    f"{position['target_price']:.2f} |"
                )
            markdown.append("")
        if paper_events:
            markdown.append("### Paper portfolio events")
            for event in paper_events:
                markdown.append(
                    f"- {event.get('event')}: {event.get('symbol', '')} "
                    f"{event.get('strategy', '')} {event.get('exit_reason', '')}"
                )
            markdown.append("")
    else:
        markdown.extend([
            "## Persistent paper portfolio",
            "**No entries or state changes made.** The previous virtual state could not be safely restored or processed.",
            "",
        ])

    if rows:
        markdown.append("| Rank | Symbol | Strategy | Use | Score | Last close | Next-open entry band | Stop ref. | Target ref. | Target net |")
        markdown.append("|---:|---|---|---|---:|---:|---:|---:|---:|---:|")
        for item in rows:
            eligibility = "PAPER" if item["paper_eligible"] else "RESEARCH ONLY"
            markdown.append(
                f"| {item['rank']} | {item['symbol']} | {item['strategy']} | {eligibility} | "
                f"{item['signal_score']} | {item['last_close']:.2f} | "
                f"{item['entry_min']:.2f}–{item['entry_max']:.2f} | "
                f"{item['stop_reference']:.2f} | {item['target_reference']:.2f} | "
                f"{item['target_net_pct']:.2f}% |"
            )
        markdown.extend([
            "",
            "**Execution rule:** these are watchlist candidates, not market orders. A paper entry is valid only at the next session open and only when the open remains inside the entry band.",
        ])
    else:
        markdown.append("No instrument met the complete strategy, cost, data-quality, and market-regime filters. No trade is the correct output.")
    markdown.extend(["", "## Top opportunity shortlist (maximum 3; never a trade quota)"])
    if top_opportunities:
        markdown.extend([
            "",
            "| Rank | Symbol | Strategy | Net target | R:R | Entry band | Stop | Target |",
            "|---:|---|---|---:|---:|---:|---:|---:|",
        ])
        for item in top_opportunities:
            markdown.append(
                f"| {item['opportunity_rank']} | {item['symbol']} | {item['strategy']} | "
                f"{item['target_net_pct']:.2f}% | {item['risk_reward_ratio']:.2f} | "
                f"{item['entry_min']:.2f}–{item['entry_max']:.2f} | "
                f"{item['stop_reference']:.2f} | {item['target_reference']:.2f} |"
            )
        markdown.append("")
        markdown.append("**Status:** shortlist only. Every item still requires fresh quote, account, session, price-band, lot, fee and open-order validation. No broker order is authorized by this report.")
    else:
        markdown.append("")
        markdown.append("No candidate passed the shortlist gates. The system does not force three entries.")
    markdown.extend([
        "",
        f"- Result: **{status}**",
        "- Private account data used: **false**",
        "- Live orders enabled: **false**",
    ])

    payload = {
        "generated_at_tehran": generated_at,
        "market_date": market_date,
        "requested_market_date": requested_market_date,
        "market_date_source": market_date_source,
        "universe_source": universe_source,
        "universe_selection": {
            "policy": "CLASS_BALANCED_ROTATING_TURNOVER",
            "rotation_slot": int(datetime.now(TEHRAN).timestamp() // 86400),
            "class_limits": DAILY_CLASS_LIMITS,
            "selected_class_counts": selected_class_counts,
        },
        "selected_symbols": len(selected),
        "symbols_queried_for_history": len(history_universe),
        "symbols_with_any_history": history_with_any_bars,
        "symbols_with_history": len(histories),
        "symbols_with_short_history": history_short,
        "symbols_with_empty_history": history_empty,
        "history_failures": history_failures,
        "strategy_diagnostics": strategy_diagnostics,
        "paper_strategy": PAPER_STRATEGY,
        "paper_eligible_candidate_count": len(paper_candidates),
        "paper_eligible_candidates": paper_candidates,
        "top_opportunities": top_opportunities,
        "market_regime": regime_label,
        "market_regime_reason": regime_reason,
        "live_context_regime": context_regime.label,
        "daily_history_regime": daily_regime.label,
        "daily_advance_ratio": daily_regime.advance_ratio,
        "virtual_capital_rial": starting_cash,
        "status": status,
        "paper_state_source": state_source,
        "shared_macro_context": shared_macro,
        "paper_portfolio": portfolio,
        "paper_events": paper_events,
        "live_orders_enabled": False,
        "private_account_data_used": False,
        "candidates": rows,
    }
    _write_report(payload, "\n".join(markdown), rows, paper_state)
    print("RESULT=DAILY_OPPORTUNITY_SCAN_COMPLETE")
    print(f"MARKET_DATE={market_date}")
    print(f"SYMBOLS_SELECTED={len(selected)}")
    print(f"SYMBOLS_HISTORY_QUERIED={len(history_universe)}")
    print(f"SYMBOLS_WITH_ANY_HISTORY={history_with_any_bars}")
    print(f"SYMBOLS_WITH_HISTORY={len(histories)}")
    print(f"SYMBOLS_SHORT_HISTORY={history_short}")
    print(f"SYMBOLS_EMPTY_HISTORY={history_empty}")
    print(f"HISTORY_FETCH_FAILURES={history_failures}")
    print(f"CANDIDATES={len(rows)}")
    print(f"PAPER_ELIGIBLE_CANDIDATES={len(paper_candidates)}")
    print(f"TOP_OPPORTUNITIES={len(top_opportunities)}")
    print(f"PAPER_STRATEGY={PAPER_STRATEGY}")
    print(f"PAPER_STATE_SOURCE={state_source}")
    print(f"PAPER_EQUITY_RIAL={portfolio['equity_rial'] if portfolio else 'NOT_AVAILABLE'}")
    print(f"PAPER_OPEN_POSITIONS={portfolio['open_positions'] if portfolio else 'NOT_AVAILABLE'}")
    print(f"MARKET_REGIME={regime_label}")
    print(f"SHARED_MACRO_CONTEXT_STATUS={shared_macro['status']}")
    print("PRIVATE_ACCOUNT_DATA_USED=false")
    print("LIVE_ORDERS_ENABLED=false")
    return 0


if __name__ == "__main__":
    sys.exit(main())
