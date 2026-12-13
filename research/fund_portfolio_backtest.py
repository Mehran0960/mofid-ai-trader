#!/usr/bin/env python3
"""Read-only backtest for the Tehran 12-fund benchmark.

Input CSV schema:
    date,symbol,adjusted_total_return_per_unit

The input must contain adjusted total-return price or NAV per unit (cash distributions
and unit splits accounted for) for every required fund on a sufficiently
aligned daily date grid. No forward-fill or synthetic prices are created.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any


class DataError(ValueError):
    """Raised when input data cannot support a defensible backtest."""


def validate_weights(holdings: list[dict[str, Any]]) -> dict[str, float]:
    weights: dict[str, float] = {}
    for row in holdings:
        symbol = str(row.get("symbol", "")).strip()
        weight = float(row.get("weight_pct", 0.0)) / 100.0
        if not symbol:
            raise DataError("holding symbol is blank")
        if symbol in weights:
            raise DataError(f"duplicate holding: {symbol}")
        if not math.isfinite(weight) or weight < 0:
            raise DataError(f"invalid weight for {symbol}")
        if weight > 0:
            weights[symbol] = weight
    total = sum(weights.values())
    if not math.isclose(total, 1.0, rel_tol=0.0, abs_tol=1e-8):
        raise DataError(f"positive holding weights must sum to 100%, got {total * 100:.6f}%")
    return weights


def load_price_series_csv(path: str | Path, required_symbols: set[str] | None) -> dict[str, dict[str, float]]:
    nav: dict[str, dict[str, float]] = defaultdict(dict)
    seen_rows = 0
    with Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        expected = {"date", "symbol", "adjusted_total_return_per_unit"}
        if not reader.fieldnames or not expected.issubset(set(reader.fieldnames)):
            raise DataError("CSV must contain date,symbol,adjusted_total_return_per_unit")
        for line_num, row in enumerate(reader, start=2):
            symbol = str(row.get("symbol", "")).strip()
            if required_symbols is not None and symbol not in required_symbols:
                continue
            raw_date = str(row.get("date", "")).strip()
            try:
                parsed_date = date.fromisoformat(raw_date).isoformat()
            except ValueError as exc:
                raise DataError(f"invalid ISO date on line {line_num}: {raw_date}") from exc
            try:
                value = float(row.get("adjusted_total_return_per_unit", ""))
            except (TypeError, ValueError) as exc:
                raise DataError(f"invalid NAV on line {line_num} for {symbol}") from exc
            if not math.isfinite(value) or value <= 0:
                raise DataError(f"NAV must be positive and finite on line {line_num}")
            if parsed_date in nav[symbol]:
                raise DataError(f"duplicate date/symbol row: {parsed_date}, {symbol}")
            nav[symbol][parsed_date] = value
            seen_rows += 1
    if seen_rows == 0:
        raise DataError("no rows for required symbols found in CSV")
    return dict(nav)


def align_nav(
    nav: dict[str, dict[str, float]],
    required_symbols: set[str],
    max_gap_days: int = 5,
) -> dict[str, Any]:
    missing_series = sorted(symbol for symbol in required_symbols if not nav.get(symbol))
    if missing_series:
        raise DataError("missing NAV series: " + ", ".join(missing_series))
    date_sets = [set(nav[symbol]) for symbol in sorted(required_symbols)]
    common_dates = sorted(set.intersection(*date_sets))
    if len(common_dates) < 2:
        raise DataError("fewer than two common dates across required NAV series")
    max_gap = max(
        (date.fromisoformat(right) - date.fromisoformat(left)).days
        for left, right in zip(common_dates, common_dates[1:])
    )
    if max_gap > max_gap_days:
        raise DataError(
            f"common NAV dates have a {max_gap}-calendar-day gap, above limit {max_gap_days}; "
            "supply missing observations or explicitly increase --max-gap-days"
        )
    omitted = {
        symbol: len(set(nav[symbol]) - set(common_dates))
        for symbol in sorted(required_symbols)
    }
    aligned = {
        symbol: {day: nav[symbol][day] for day in common_dates}
        for symbol in sorted(required_symbols)
    }
    return {
        "dates": common_dates,
        "nav": aligned,
        "omitted_rows_by_symbol": omitted,
        "max_calendar_gap_days": max_gap,
    }


def _quarter_key(day: str) -> tuple[int, int]:
    parsed = date.fromisoformat(day)
    return parsed.year, (parsed.month - 1) // 3 + 1


def _metrics(
    dates: list[str],
    equity: list[float],
    initial_capital: float,
    total_cost: float,
    traded_notional: float,
    annual_risk_free_rate: float,
) -> dict[str, Any]:
    if len(dates) != len(equity) or len(equity) < 2:
        raise DataError("equity curve must contain at least two aligned observations")
    if any(not math.isfinite(value) or value <= 0 for value in equity):
        raise DataError("portfolio equity must remain positive and finite")
    daily_returns = [equity[i] / equity[i - 1] - 1.0 for i in range(1, len(equity))]
    peak = equity[0]
    max_drawdown = 0.0
    for value in equity:
        peak = max(peak, value)
        max_drawdown = min(max_drawdown, value / peak - 1.0)
    elapsed_days = (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days
    total_return = equity[-1] / initial_capital - 1.0
    annualized_return = (
        (equity[-1] / initial_capital) ** (365.0 / elapsed_days) - 1.0
        if elapsed_days > 0 and equity[-1] > 0
        else None
    )
    annualized_volatility = (
        statistics.pstdev(daily_returns) * math.sqrt(252.0)
        if len(daily_returns) >= 2
        else None
    )
    daily_rf = (1.0 + annual_risk_free_rate) ** (1.0 / 252.0) - 1.0
    excess = [value - daily_rf for value in daily_returns]
    std_excess = statistics.pstdev(excess) if len(excess) >= 2 else 0.0
    sharpe = (
        statistics.mean(excess) / std_excess * math.sqrt(252.0)
        if std_excess > 0
        else None
    )
    downside = [min(0.0, value - daily_rf) ** 2 for value in daily_returns]
    downside_deviation = math.sqrt(statistics.mean(downside)) if downside else 0.0
    sortino = (
        statistics.mean(excess) / downside_deviation * math.sqrt(252.0)
        if downside_deviation > 0
        else None
    )
    return {
        "start_date": dates[0],
        "end_date": dates[-1],
        "observations": len(dates),
        "elapsed_calendar_days": elapsed_days,
        "total_return_pct": round(total_return * 100.0, 6),
        "annualized_return_pct": round(annualized_return * 100.0, 6) if annualized_return is not None else None,
        "maximum_drawdown_pct": round(max_drawdown * 100.0, 6),
        "annualized_volatility_pct": round(annualized_volatility * 100.0, 6) if annualized_volatility is not None else None,
        "sharpe_rf_annual": round(sharpe, 6) if sharpe is not None else None,
        "sortino_rf_annual": round(sortino, 6) if sortino is not None else None,
        "total_cost_units": round(total_cost, 8),
        "total_cost_pct_initial": round(total_cost / initial_capital * 100.0, 6),
        "traded_notional_units": round(traded_notional, 8),
        "turnover_pct_initial": round(traded_notional / initial_capital * 100.0, 6),
        "initial_equity_after_entry_cost": round(equity[0], 8),
        "final_equity": round(equity[-1], 8),
    }


def run_portfolio(
    panel: dict[str, Any],
    weights: dict[str, float],
    *,
    initial_capital: float = 100.0,
    cost_bps: float = 0.0,
    annual_risk_free_rate: float = 0.0,
    rebalancing: str = "buy_and_hold",
) -> dict[str, Any]:
    if initial_capital <= 0 or not math.isfinite(initial_capital):
        raise DataError("initial capital must be positive and finite")
    if cost_bps < 0 or not math.isfinite(cost_bps):
        raise DataError("cost_bps must be non-negative and finite")
    if not 0 <= annual_risk_free_rate < 1:
        raise DataError("annual risk-free rate must be in [0,1)")
    if rebalancing not in {"buy_and_hold", "quarterly_rebalance"}:
        raise DataError("unknown rebalancing policy")
    total_weight = sum(weights.values())
    if not math.isclose(total_weight, 1.0, rel_tol=0.0, abs_tol=1e-8):
        raise DataError("portfolio weights must sum to 100%")
    symbols = set(weights)
    if not symbols.issubset(set(panel["nav"])):
        raise DataError("aligned panel does not contain every positive-weight symbol")
    dates = panel["dates"]
    rate = cost_bps / 10_000.0

    # Charge entry fees from the starting capital; the remaining amount is invested.
    investable = initial_capital / (1.0 + rate)
    total_cost = initial_capital - investable
    traded_notional = investable
    first_date = dates[0]
    units = {
        symbol: investable * weights[symbol] / panel["nav"][symbol][first_date]
        for symbol in sorted(symbols)
    }
    equity_curve = [investable]
    last_quarter = _quarter_key(first_date)

    for day in dates[1:]:
        market_values = {
            symbol: units[symbol] * panel["nav"][symbol][day]
            for symbol in sorted(symbols)
        }
        gross_equity = sum(market_values.values())
        current_quarter = _quarter_key(day)
        should_rebalance = (
            rebalancing == "quarterly_rebalance" and current_quarter != last_quarter
        )
        if should_rebalance:
            target_before_fee = {
                symbol: gross_equity * weights[symbol]
                for symbol in sorted(symbols)
            }
            traded = sum(
                abs(target_before_fee[symbol] - market_values[symbol])
                for symbol in sorted(symbols)
            )
            fee = traded * rate
            investable_after_fee = gross_equity - fee
            if investable_after_fee <= 0:
                raise DataError("transaction costs exhausted portfolio equity")
            units = {
                symbol: investable_after_fee * weights[symbol] / panel["nav"][symbol][day]
                for symbol in sorted(symbols)
            }
            total_cost += fee
            traded_notional += traded
            gross_equity = investable_after_fee
        equity_curve.append(gross_equity)
        last_quarter = current_quarter

    return {
        "rebalancing": rebalancing,
        "cost_bps_per_traded_notional": cost_bps,
        "metrics": _metrics(
            dates,
            equity_curve,
            initial_capital,
            total_cost,
            traded_notional,
            annual_risk_free_rate,
        ),
    }


def run_benchmark(
    price_series_csv: str | Path,
    config_json: str | Path,
    *,
    initial_capital: float = 100.0,
    cost_bps: float = 0.0,
    annual_risk_free_rate: float = 0.0,
    max_gap_days: int = 5,
    min_observations: int = 252,
    comparison_csv: str | Path | None = None,
) -> dict[str, Any]:
    if min_observations < 2:
        raise DataError("min_observations must be at least 2")
    config = json.loads(Path(config_json).read_text(encoding="utf-8"))
    variants = {
        "original": config["original_portfolio"],
        "risk_control_variant": config["review_variant"]["holdings"],
    }
    weights_by_variant = {
        name: validate_weights(rows)
        for name, rows in variants.items()
    }
    portfolio_symbols = set().union(*(set(weights) for weights in weights_by_variant.values()))
    nav = load_price_series_csv(price_series_csv, portfolio_symbols)

    comparison_symbols: set[str] = set()
    comparison_nav: dict[str, dict[str, float]] = {}
    if comparison_csv is not None:
        comparison_nav = load_price_series_csv(comparison_csv, None)
        comparison_symbols = set(comparison_nav)
        if not comparison_symbols:
            raise DataError("comparison CSV contains no valid comparison series")
        if comparison_symbols.intersection(portfolio_symbols):
            raise DataError("comparison series names must not overlap portfolio holding symbols")
        nav.update(comparison_nav)

    required_symbols = portfolio_symbols | comparison_symbols
    panel = align_nav(nav, required_symbols, max_gap_days=max_gap_days)
    if len(panel["dates"]) < min_observations:
        raise DataError(
            f"only {len(panel['dates'])} common daily observations; at least "
            f"{min_observations} required before producing a benchmark result"
        )

    maximum_drawdown_target_pct = float(config.get("evaluation", {}).get("maximum_drawdown_target_pct", 20.0))
    if not math.isfinite(maximum_drawdown_target_pct) or maximum_drawdown_target_pct <= 0 or maximum_drawdown_target_pct >= 100:
        raise DataError("maximum_drawdown_target_pct must be between 0 and 100")
    results: dict[str, Any] = {}
    for variant, weights in weights_by_variant.items():
        results[variant] = {
            "buy_and_hold": run_portfolio(
                panel,
                weights,
                initial_capital=initial_capital,
                cost_bps=cost_bps,
                annual_risk_free_rate=annual_risk_free_rate,
                rebalancing="buy_and_hold",
            ),
            "quarterly_rebalance": run_portfolio(
                panel,
                weights,
                initial_capital=initial_capital,
                cost_bps=cost_bps,
                annual_risk_free_rate=annual_risk_free_rate,
                rebalancing="quarterly_rebalance",
            ),
        }
        for scenario_name, scenario in results[variant].items():
            measured_drawdown = scenario["metrics"]["maximum_drawdown_pct"]
            scenario["risk_constraint"] = {
                "maximum_drawdown_target_pct": maximum_drawdown_target_pct,
                "measured_maximum_drawdown_pct": measured_drawdown,
                "passes": measured_drawdown >= -maximum_drawdown_target_pct,
                "interpretation": "PASS" if measured_drawdown >= -maximum_drawdown_target_pct else "FAIL_MAX_DRAWDOWN_LIMIT",
            }
    comparison_results: dict[str, Any] = {}
    for symbol in sorted(comparison_symbols):
        comparison_results[symbol] = {
            "cost_bps_per_traded_notional": 0.0,
            "metrics": run_portfolio(
                panel,
                {symbol: 1.0},
                initial_capital=initial_capital,
                cost_bps=0.0,
                annual_risk_free_rate=annual_risk_free_rate,
                rebalancing="buy_and_hold",
            )["metrics"],
            "note": "The supplied comparator series is treated as an already-adjusted, cost-basis-specific total-return or net-equity curve; no extra transaction cost is charged.",
        }

    return {
        "schema_version": 1,
        "status": "HISTORICAL_BACKTEST_FROM_COMMON_DAILY_ADJUSTED_PRICE_SERIES",
        "execution_authorized": False,
        "live_orders_enabled": False,
        "input": {
            "price_series_csv": str(price_series_csv),
            "comparison_csv": str(comparison_csv) if comparison_csv is not None else None,
            "config_json": str(config_json),
            "portfolio_series_count": len(portfolio_symbols),
            "comparison_series_count": len(comparison_symbols),
            "date_count": len(panel["dates"]),
            "minimum_observations_required": min_observations,
            "start_date": panel["dates"][0],
            "end_date": panel["dates"][-1],
            "max_calendar_gap_days": panel["max_calendar_gap_days"],
            "max_gap_days_limit": max_gap_days,
            "omitted_non_common_rows_by_symbol": panel["omitted_rows_by_symbol"],
            "no_forward_fill": True,
        },
        "assumptions": {
            "initial_capital": initial_capital,
            "maximum_drawdown_target_pct": maximum_drawdown_target_pct,
            "cost_bps_per_traded_notional": cost_bps,
            "annual_risk_free_rate": annual_risk_free_rate,
            "annualization_trading_days": 252,
            "price_basis": "adjusted_total_return_per_unit; adjusted traded close for listed ETFs or adjusted NAV/total-return series for non-traded funds; distributions and unit splits must already be reflected. Every series must declare its source and basis.",
            "buy_and_hold": "weights are set at the first common date and then allowed to drift",
            "quarterly_rebalance": "target weights are restored at the first common observation in each new calendar quarter",
            "comparators": "comparison series must already represent total-return index, adjusted fund NAV, or Mofid paper net-equity. No additional comparator transaction cost is charged.",
        },
        "portfolios": results,
        "comparators": comparison_results,
        "comparison_status": "COMPLETED" if comparison_results else "NOT_PROVIDED",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prices-csv", required=True, help="CSV: date,symbol,adjusted_total_return_per_unit")
    parser.add_argument(
        "--config",
        default="config/benchmarks/tehran-fund-portfolio-2026-12-13.json",
        help="portfolio weights JSON",
    )
    parser.add_argument("--output", default="reports/tehran-fund-portfolio-backtest.json")
    parser.add_argument("--initial-capital", type=float, default=100.0)
    parser.add_argument("--cost-bps", type=float, required=True, help="all-in cost per traded notional, in basis points")
    parser.add_argument("--annual-risk-free-rate", type=float, default=0.0)
    parser.add_argument("--max-gap-days", type=int, default=5)
    parser.add_argument("--min-observations", type=int, default=252)
    parser.add_argument(
        "--comparison-csv",
        default=None,
        help="Optional aligned total-return index or net Mofid paper-equity CSV",
    )
    args = parser.parse_args()

    result = run_benchmark(
        args.prices_csv,
        args.config,
        initial_capital=args.initial_capital,
        cost_bps=args.cost_bps,
        annual_risk_free_rate=args.annual_risk_free_rate,
        max_gap_days=args.max_gap_days,
        min_observations=args.min_observations,
        comparison_csv=args.comparison_csv,
    )
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "result": "BACKTEST_COMPLETE",
        "output": str(output),
        "start_date": result["input"]["start_date"],
        "end_date": result["input"]["end_date"],
        "date_count": result["input"]["date_count"],
        "execution_authorized": False,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
