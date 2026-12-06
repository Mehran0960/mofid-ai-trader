"""Post-session multi-strategy opportunity scanner for Mofid-listed assets.

The scanner reads public market data and daily OHLC history, then emits ranked
paper candidates for the next session. It does not submit, amend, or cancel
broker orders. A candidate is only valid if the next opening price is within
the displayed ATR-based entry band.
"""
from __future__ import annotations

import csv
import io
import json
import os
import sys
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Mapping
from zoneinfo import ZoneInfo

from .daily_history import fetch_daily_history
from .market_data import fetch_market_watch
from .paper_session_report import fetch_json
from .paper_portfolio import (
    PaperPortfolioConfig,
    initial_paper_state,
    process_paper_session,
)
from .regime import MarketRegime, classify_market_context
from .strategy import STRATEGY_NAMES, Signal, atr, analyze_long_entry
from .historical_research import select_liquid_universe

TEHRAN = ZoneInfo("Asia/Tehran")
MAX_UNIVERSE = 12
MIN_HISTORY_BARS = 120
MIN_SYMBOLS = 5
WORKERS = 6
OUTPUT_DIR = Path("reports")


def _github_json(url: str, token: str) -> dict:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "mofid-paper-portfolio-state/1.0",
        },
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        payload = json.loads(response.read(5_000_000).decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("unexpected GitHub API response")
    return payload


def restore_paper_state(starting_cash_rial: int) -> tuple[dict | None, str]:
    """Restore the latest successful virtual portfolio artifact.

    The first run starts a virtual account. Once a prior artifact exists,
    inability to retrieve it is a hard stop, not an implicit balance reset.
    """
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    run_id = int(os.environ.get("GITHUB_RUN_ID", "0") or 0)
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not repo or run_id <= 0 or not token:
        return None, "STATE_RESTORE_CONFIGURATION_MISSING"

    workflow_url = (
        f"https://api.github.com/repos/{repo}/actions/workflows/"
        "daily-opportunity-scan.yml/runs?status=completed&per_page=100"
    )
    try:
        workflow_runs = _github_json(workflow_url, token).get("workflow_runs", [])
        prior_runs = sorted(
            (
                item for item in workflow_runs
                if isinstance(item, dict)
                and int(item.get("id") or 0) < run_id
                and item.get("conclusion") == "success"
            ),
            key=lambda item: int(item.get("id") or 0),
            reverse=True,
        )
        prior_scan_run_seen = bool(prior_runs)
        artifact_seen = False
        for run in prior_runs:
            artifacts_url = (
                f"https://api.github.com/repos/{repo}/actions/runs/"
                f"{int(run['id'])}/artifacts?per_page=100"
            )
            artifacts = _github_json(artifacts_url, token).get("artifacts", [])
            for artifact in artifacts if isinstance(artifacts, list) else []:
                if (
                    not isinstance(artifact, dict)
                    or artifact.get("name") != "mofid-daily-opportunity-scan"
                    or artifact.get("expired")
                ):
                    continue
                artifact_seen = True
                download_url = str(artifact.get("archive_download_url") or "").strip()
                if not download_url:
                    raise ValueError("paper portfolio artifact has no download URL")
                request = urllib.request.Request(
                    download_url,
                    headers={
                        "Accept": "application/vnd.github+json",
                        "Authorization": f"Bearer {token}",
                        "User-Agent": "mofid-paper-portfolio-state/1.0",
                    },
                    method="GET",
                )
                with urllib.request.urlopen(request, timeout=30) as response:
                    archive_bytes = response.read(20_000_000)
                with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
                    names = [
                        name for name in archive.namelist()
                        if Path(name).name == "paper-portfolio-state.json"
                    ]
                    # Earlier scan runs may have published only the signal
                    # report. Skip those artifacts and continue to the latest
                    # one that actually contains the durable virtual ledger.
                    if not names:
                        continue
                    state = json.loads(archive.read(names[0]).decode("utf-8"))
                if not isinstance(state, dict) or state.get("schema_version") != 1:
                    raise ValueError("paper portfolio state schema is invalid")
                if float(state.get("starting_cash_rial") or 0) != float(starting_cash_rial):
                    raise ValueError("paper capital changed; manual state reconciliation required")
                return state, f"RESTORED_FROM_RUN_{int(run['id'])}"

        if artifact_seen or prior_scan_run_seen:
            return None, "PAPER_STATE_ARTIFACT_MISSING_OR_UNREADABLE"
        return initial_paper_state(float(starting_cash_rial)), "BOOTSTRAPPED_FIRST_RUN"
    except urllib.error.HTTPError as exc:
        return None, f"STATE_RESTORE_FAILED_HTTP_{exc.code}"
    except Exception as exc:
        return None, f"STATE_RESTORE_FAILED_{type(exc).__name__}"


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
        "rank", "symbol", "strategy", "signal_score", "last_close",
        "entry_min", "entry_max", "stop_reference", "target_reference",
        "target_net_pct", "market_regime", "history_bars",
    ]
    with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(csv_rows)

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(markdown + "\n")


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


def main() -> int:
    generated_at = datetime.now(TEHRAN).isoformat(timespec="seconds")
    starting_cash = int(os.environ.get("PAPER_STARTING_CASH_RIAL", "100000000"))

    try:
        health = fetch_json("/health")
        latest_payload = fetch_json("/latest?limit=500")
        context_payload = fetch_json("/context")
    except Exception as exc:
        print("RESULT=SCAN_DATA_SOURCE_UNAVAILABLE")
        print(f"ERROR_TYPE={type(exc).__name__}")
        print("LIVE_ORDERS_ENABLED=false")
        return 0

    if health.get("service") != "mofid-equity-shadow" or health.get("live_orders_enabled") is not False:
        print("RESULT=INVALID_OR_UNSAFE_MARKET_MONITOR")
        print("LIVE_ORDERS_ENABLED=false")
        return 2

    latest_rows = latest_payload.get("rows")
    valid_dates = [
        int(row.get("trade_date") or 0)
        for row in latest_rows
        if isinstance(row, dict) and int(row.get("trade_date") or 0) >= 20100101
    ] if isinstance(latest_rows, list) else []
    market_date = max(valid_dates) if valid_dates else None

    universe_source = "CLOUDFLARE_FRESH_MARKET_MONITOR"
    if not isinstance(latest_rows, list) or not latest_rows:
        try:
            snapshot = fetch_market_watch()
            market_date, selected = select_liquid_universe(
                snapshot.get("rows"),
                fallback_date=int(datetime.now(TEHRAN).strftime("%Y%m%d")),
            )
            universe_source = "TSETMC_MARKET_WATCH_UNIVERSE_ONLY"
        except Exception as exc:
            print("RESULT=NO_CURRENT_UNIVERSE")
            print(f"ERROR_TYPE={type(exc).__name__}")
            print("LIVE_ORDERS_ENABLED=false")
            return 0
    else:
        market_date, selected = select_liquid_universe(latest_rows)

    if market_date is None or len(selected) < MIN_SYMBOLS:
        print("RESULT=INSUFFICIENT_CURRENT_UNIVERSE")
        print(f"SYMBOLS_FOUND={len(selected)}")
        print("LIVE_ORDERS_ENABLED=false")
        return 0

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
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [
            pool.submit(fetch_daily_history, item)
            for item in selected[:MAX_UNIVERSE]
        ]
        for future in as_completed(futures):
            try:
                key, bars, failed = future.result()
            except Exception:
                history_failures += 1
                continue
            if failed:
                history_failures += 1
            elif len(bars) >= MIN_HISTORY_BARS:
                histories[key] = bars

    requested_market_date = market_date
    effective_market_date, market_date_source = resolve_market_session_date(
        histories,
        requested_market_date,
        min_symbols=MIN_SYMBOLS,
    )
    if effective_market_date is None:
        print("RESULT=INSUFFICIENT_CURRENT_DAILY_HISTORY")
        print(f"REQUESTED_MARKET_DATE={requested_market_date}")
        print(f"SYMBOLS_WITH_HISTORY={len(histories)}")
        print("LIVE_ORDERS_ENABLED=false")
        return 0

    market_date = effective_market_date
    today_date = int(datetime.now(TEHRAN).strftime("%Y%m%d"))
    age_days = (
        datetime.strptime(str(today_date), "%Y%m%d").date()
        - datetime.strptime(str(market_date), "%Y%m%d").date()
    ).days
    if age_days < 0 or age_days > 5:
        print("RESULT=STALE_OR_FUTURE_DAILY_HISTORY")
        print(f"MARKET_DATE={market_date}")
        print(f"AGE_DAYS={age_days}")
        print("LIVE_ORDERS_ENABLED=false")
        return 0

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
    rows = []
    for index, item in enumerate(candidates[:10], 1):
        row = dict(item)
        row["rank"] = index
        rows.append(row)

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
                replay_candidates = candidates[:10] if replay_date == market_date else []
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

    status = "SIGNALS_FOUND" if rows else (
        "MARKET_REGIME_BLOCKED" if regime_label in ("UNKNOWN", "BEAR")
        else "NO_QUALIFIED_SIGNAL"
    )
    markdown = [
        "# Mofid next-session opportunity scan",
        f"- Generated (Tehran): **{generated_at}**",
        f"- Market session: **{market_date}**",
        f"- Confirmed session source: **{market_date_source}** (requested date: {requested_market_date})",
        f"- Universe source: **{universe_source}**",
        f"- Instruments selected: **{len(selected)}**",
        f"- Instruments with >= {MIN_HISTORY_BARS} daily bars: **{len(histories)}**",
        f"- Daily-history failures: **{history_failures}**",
        f"- Market regime: **{regime_label} ({regime_reason})**",
        f"- Live context regime: **{context_regime.label}**",
        f"- Daily-history breadth: **{daily_regime.label} (advance ratio: {daily_regime.advance_ratio if daily_regime.advance_ratio is not None else 'unavailable'})**",
        f"- Portfolio dates replayed: **{len(replay_dates) if 'replay_dates' in locals() else 0}**",
        f"- Paper state: **{state_source}**",
        f"- Virtual starting capital: **{starting_cash:,} IRR** (not broker balance)",
        "- Order status: **NO BROKER ORDER SUBMITTED**",
        "",
    ]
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
        markdown.append("| Rank | Symbol | Strategy | Score | Last close | Next-open entry band | Stop ref. | Target ref. | Target net |")
        markdown.append("|---:|---|---|---:|---:|---:|---:|---:|---:|")
        for item in rows:
            markdown.append(
                f"| {item['rank']} | {item['symbol']} | {item['strategy']} | "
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
        "selected_symbols": len(selected),
        "symbols_with_history": len(histories),
        "history_failures": history_failures,
        "market_regime": regime_label,
        "market_regime_reason": regime_reason,
        "live_context_regime": context_regime.label,
        "daily_history_regime": daily_regime.label,
        "daily_advance_ratio": daily_regime.advance_ratio,
        "virtual_capital_rial": starting_cash,
        "status": status,
        "paper_state_source": state_source,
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
    print(f"SYMBOLS_WITH_HISTORY={len(histories)}")
    print(f"CANDIDATES={len(rows)}")
    print(f"PAPER_STATE_SOURCE={state_source}")
    print(f"PAPER_EQUITY_RIAL={portfolio['equity_rial'] if portfolio else 'NOT_AVAILABLE'}")
    print(f"PAPER_OPEN_POSITIONS={portfolio['open_positions'] if portfolio else 'NOT_AVAILABLE'}")
    print(f"MARKET_REGIME={regime_label}")
    print("PRIVATE_ACCOUNT_DATA_USED=false")
    print("LIVE_ORDERS_ENABLED=false")
    return 0


if __name__ == "__main__":
    sys.exit(main())
