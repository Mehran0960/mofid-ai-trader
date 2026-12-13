import tempfile
import unittest
from pathlib import Path

from research.fund_portfolio_backtest import (
    DataError,
    align_nav,
    run_benchmark,
    run_portfolio,
    validate_weights,
)


class FundPortfolioBacktestTests(unittest.TestCase):
    def setUp(self):
        self.weights = {"A": 0.5, "B": 0.5}

    def test_weights_must_sum_to_100_percent(self):
        with self.assertRaises(DataError):
            validate_weights([
                {"symbol": "A", "weight_pct": 40},
                {"symbol": "B", "weight_pct": 40},
            ])

    def test_alignment_uses_intersection_without_forward_fill(self):
        nav = {
            "A": {"2026-01-03": 100, "2026-01-04": 110, "2026-01-05": 121},
            "B": {"2026-01-03": 100, "2026-01-05": 90},
        }
        panel = align_nav(nav, {"A", "B"}, max_gap_days=3)
        self.assertEqual(panel["dates"], ["2026-01-03", "2026-01-05"])
        self.assertEqual(panel["omitted_rows_by_symbol"]["A"], 1)
        self.assertEqual(panel["nav"]["B"]["2026-01-05"], 90)

    def test_alignment_fails_when_gap_exceeds_limit(self):
        nav = {
            "A": {"2026-01-01": 100, "2026-01-10": 110},
            "B": {"2026-01-01": 100, "2026-01-10": 100},
        }
        with self.assertRaises(DataError):
            align_nav(nav, {"A", "B"}, max_gap_days=5)

    def test_buy_and_hold_return_uses_drifted_weights(self):
        nav = {
            "A": {"2026-01-01": 100, "2026-01-02": 200, "2026-01-03": 200},
            "B": {"2026-01-01": 100, "2026-01-02": 100, "2026-01-03": 100},
        }
        panel = align_nav(nav, {"A", "B"}, max_gap_days=5)
        result = run_portfolio(
            panel, self.weights, initial_capital=100, cost_bps=0,
            rebalancing="buy_and_hold"
        )
        self.assertAlmostEqual(result["metrics"]["total_return_pct"], 50.0, places=6)

    def test_quarterly_rebalance_restores_target_weights(self):
        nav = {
            "A": {"2026-03-30": 100, "2026-03-31": 200, "2026-04-01": 200, "2026-04-02": 200},
            "B": {"2026-03-30": 100, "2026-03-31": 100, "2026-04-01": 100, "2026-04-02": 200},
        }
        panel = align_nav(nav, {"A", "B"}, max_gap_days=5)
        buy_hold = run_portfolio(
            panel, self.weights, initial_capital=100, cost_bps=0,
            rebalancing="buy_and_hold"
        )
        quarterly = run_portfolio(
            panel, self.weights, initial_capital=100, cost_bps=0,
            rebalancing="quarterly_rebalance"
        )
        self.assertAlmostEqual(buy_hold["metrics"]["total_return_pct"], 100.0, places=6)
        self.assertAlmostEqual(quarterly["metrics"]["total_return_pct"], 125.0, places=5)
        self.assertGreater(quarterly["metrics"]["turnover_pct_initial"], 0)

    def test_transaction_cost_reduces_result(self):
        nav = {
            "A": {"2026-01-01": 100, "2026-01-02": 100},
            "B": {"2026-01-01": 100, "2026-01-02": 100},
        }
        panel = align_nav(nav, {"A", "B"}, max_gap_days=5)
        free = run_portfolio(panel, self.weights, cost_bps=0)
        with_cost = run_portfolio(panel, self.weights, cost_bps=50)
        self.assertGreater(free["metrics"]["total_return_pct"], with_cost["metrics"]["total_return_pct"])
        self.assertGreater(with_cost["metrics"]["total_cost_pct_initial"], 0)

    def test_maximum_drawdown_constraint_is_reported_for_each_variant(self):
        import json
        from datetime import date, timedelta
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = root / "config.json"
            price_path = root / "prices.csv"
            config_path.write_text(json.dumps({
                "original_portfolio": [
                    {"symbol": "A", "weight_pct": 50},
                    {"symbol": "B", "weight_pct": 50},
                ],
                "review_variant": {"holdings": [
                    {"symbol": "A", "weight_pct": 50},
                    {"symbol": "B", "weight_pct": 50},
                ]},
                "evaluation": {"maximum_drawdown_target_pct": 20},
            }), encoding="utf-8")
            start = date(2026, 1, 1)
            rows = ["date,symbol,adjusted_total_return_per_unit"]
            for index in range(252):
                day = (start + timedelta(days=index)).isoformat()
                price_a = 100 if index < 20 else 50
                rows.extend([f"{day},A,{price_a}", f"{day},B,100"])
            price_path.write_text("\n".join(rows) + "\n", encoding="utf-8")
            result = run_benchmark(
                price_path,
                config_path,
                cost_bps=0,
                min_observations=252,
                max_gap_days=1,
            )
            gate = result["portfolios"]["original"]["buy_and_hold"]["risk_constraint"]
            self.assertFalse(gate["passes"])
            self.assertEqual(gate["maximum_drawdown_target_pct"], 20.0)
            self.assertLess(gate["measured_maximum_drawdown_pct"], -20.0)

    def test_benchmark_refuses_short_daily_history(self):
        import json
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = root / "config.json"
            nav_path = root / "nav.csv"
            config_path.write_text(json.dumps({
                "original_portfolio": [
                    {"symbol": "A", "weight_pct": 50},
                    {"symbol": "B", "weight_pct": 50},
                ],
                "review_variant": {"holdings": [
                    {"symbol": "A", "weight_pct": 50},
                    {"symbol": "B", "weight_pct": 50},
                ]},
            }), encoding="utf-8")
            nav_path.write_text(
                "date,symbol,adjusted_total_return_per_unit\n"
                "2026-01-01,A,100\n"
                "2026-01-01,B,100\n"
                "2026-01-02,A,101\n"
                "2026-01-02,B,99\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(DataError, "at least 252 required"):
                run_benchmark(
                    nav_path, config_path, cost_bps=30, min_observations=252
                )

    def test_comparison_series_is_evaluated_on_same_daily_dates(self):
        import json
        from datetime import date, timedelta
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = root / "config.json"
            nav_path = root / "nav.csv"
            comparison_path = root / "comparison.csv"
            config_path.write_text(json.dumps({
                "original_portfolio": [
                    {"symbol": "A", "weight_pct": 50},
                    {"symbol": "B", "weight_pct": 50},
                ],
                "review_variant": {"holdings": [
                    {"symbol": "A", "weight_pct": 50},
                    {"symbol": "B", "weight_pct": 50},
                ]},
            }), encoding="utf-8")
            start = date(2026, 1, 1)
            nav_rows = ["date,symbol,adjusted_total_return_per_unit"]
            comparison_rows = ["date,symbol,adjusted_total_return_per_unit"]
            for index in range(252):
                day = (start + timedelta(days=index)).isoformat()
                nav_rows.extend([
                    f"{day},A,{100 + index * 0.2}",
                    f"{day},B,{100 + index * 0.1}",
                ])
                comparison_rows.append(f"{day},TSE_TOTAL_RETURN,{100 + index * 0.12}")
            nav_path.write_text("\n".join(nav_rows) + "\n", encoding="utf-8")
            comparison_path.write_text("\n".join(comparison_rows) + "\n", encoding="utf-8")
            result = run_benchmark(
                nav_path,
                config_path,
                cost_bps=30,
                comparison_csv=comparison_path,
                min_observations=252,
                max_gap_days=1,
            )
            self.assertEqual(result["comparison_status"], "COMPLETED")
            self.assertEqual(result["input"]["date_count"], 252)
            self.assertIn("TSE_TOTAL_RETURN", result["comparators"])
            self.assertEqual(result["comparators"]["TSE_TOTAL_RETURN"]["metrics"]["observations"], 252)

    def test_duplicate_symbol_rows_are_rejected_by_loader(self):
        from research.fund_portfolio_backtest import load_price_series_csv
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nav.csv"
            path.write_text(
                "date,symbol,adjusted_total_return_per_unit\n"
                "2026-01-01,A,100\n"
                "2026-01-01,A,101\n"
                "2026-01-01,B,100\n",
                encoding="utf-8",
            )
            with self.assertRaises(DataError):
                load_price_series_csv(path, {"A", "B"})


if __name__ == "__main__":
    unittest.main()
