import unittest

from mofid.historical_research import (
    DAILY_CLASS_LIMITS,
    horizon_preference_multiplier,
    select_class_balanced_universe,
    select_liquid_universe,
)


class HistoricalUniverseTests(unittest.TestCase):
    def test_normalises_worker_rows_to_latest_session(self):
        rows = [
            {"trade_date": 20261205, "ins_code": "123456789", "symbol": "OLD", "traded_value": 900},
            {"trade_date": 20261206, "ins_code": "123456789", "symbol": "NEW", "traded_value": 500},
            {"trade_date": 20261206, "ins_code": "987654321", "symbol": "TOP", "traded_value": 900},
        ]
        latest, selected = select_liquid_universe(rows)

        self.assertEqual(latest, 20261206)
        self.assertEqual([row["symbol"] for row in selected], ["TOP", "NEW"])
        self.assertEqual(selected[0]["ins_code"], "987654321")

    def test_historical_research_defaults_to_fifty_and_accepts_explicit_limit(self):
        rows = [
            {"insCode": str(100000 + i), "lva": f"S{i}", "qTotCap": 5000 - i}
            for i in range(55)
        ]
        _, default_selected = select_liquid_universe(rows, fallback_date=20261206)
        _, expanded_selected = select_liquid_universe(
            rows, fallback_date=20261206, max_symbols=50
        )
        self.assertEqual(len(default_selected), 50)
        self.assertEqual(len(expanded_selected), 50)
        self.assertEqual(expanded_selected[0]["symbol"], "S0")
        with self.assertRaises(ValueError):
            select_liquid_universe(rows, fallback_date=20261206, max_symbols=0)

    def test_raw_marketwatch_is_only_normalised_for_symbol_selection(self):
        rows = [
            {"insCode": "111111111", "lva": "FIRST", "lvc": "First company", "qTotCap": 5000, "qTotTran5J": 10, "pDrCotVal": 500},
            {"insCode": "222222222", "lva": "SECOND", "lvc": "Second company", "qTotCap": 9000, "qTotTran5J": 10, "pDrCotVal": 900},
            {"insCode": "333333333", "lva": "THIRD", "lvc": "Third company", "qTotCap": 0, "qTotTran5J": 20, "pDrCotVal": 100},
        ]
        latest, selected = select_liquid_universe(rows, fallback_date=20261206)

        self.assertEqual(latest, 20261206)
        self.assertEqual([row["symbol"] for row in selected], ["SECOND", "FIRST", "THIRD"])
        self.assertEqual(selected[0]["ins_code"], "222222222")
        self.assertEqual(selected[2]["traded_value"], 2000)

    def test_invalid_or_name_only_rows_do_not_enter_universe(self):
        rows = [
            {"insCode": "bad", "lVal18AFC": "BAD", "qTotCap": 1000},
            {"insCode": "123456", "lVal18AFC": "", "qTotCap": 1000},
        ]
        latest, selected = select_liquid_universe(rows, fallback_date=20261206)
        self.assertIsNone(latest)
        self.assertEqual(selected, [])

    def test_empty_raw_universe_needs_explicit_fallback_date(self):
        rows = [
            {"insCode": "123456789", "lVal18AFC": "TEST", "qTotCap": 1000},
        ]
        latest, selected = select_liquid_universe(rows)
        self.assertIsNone(latest)
        self.assertEqual(selected, [])





    def test_class_balanced_selection_caps_equity_and_preserves_every_other_class(self):
        rows = []
        classes = {
            "equity": 30, "fixed_income": 12, "gold_silver": 12,
            "agriculture": 8, "instrument_specific": 8,
        }
        code = 100000
        for market_class, count in classes.items():
            for offset in range(count):
                code += 1
                rows.append({
                    "ins_code": str(code),
                    "symbol": f"{market_class}_{offset:03d}",
                    "market_class": market_class,
                    "traded_value": 1_000_000 - code,
                })
        limits = {
            "equity": 8, "fixed_income": 4, "gold_silver": 4,
            "agriculture": 2, "instrument_specific": 2,
        }
        selected = select_class_balanced_universe(
            rows, max_symbols=20, class_limits=limits, rotation_slot=0
        )
        counts = {name: sum(row["market_class"] == name for row in selected) for name in limits}
        self.assertEqual(counts, limits)
        self.assertEqual(len(selected), 20)

    def test_class_balanced_selection_rotates_lower_ranked_names_without_dropping_classes(self):
        rows = [
            {"ins_code": f"E{i}", "symbol": f"E{i}", "market_class": "equity", "traded_value": 1000-i}
            for i in range(10)
        ] + [
            {"ins_code": f"G{i}", "symbol": f"G{i}", "market_class": "gold_silver", "traded_value": 500-i}
            for i in range(4)
        ]
        limits = {"equity": 3, "gold_silver": 2}
        first = select_class_balanced_universe(rows, max_symbols=5, class_limits=limits, rotation_slot=0)
        second = select_class_balanced_universe(rows, max_symbols=5, class_limits=limits, rotation_slot=1)
        self.assertEqual(sum(r["market_class"] == "equity" for r in first), 3)
        self.assertEqual(sum(r["market_class"] == "gold_silver" for r in first), 2)
        self.assertNotEqual(
            {r["ins_code"] for r in first if r["market_class"] == "equity"},
            {r["ins_code"] for r in second if r["market_class"] == "equity"},
        )

    def test_daily_class_budget_sums_to_the_full_universe_limit(self):
        self.assertEqual(sum(DAILY_CLASS_LIMITS.values()), 50)

class HorizonPreferenceTests(unittest.TestCase):
    def test_shorter_horizons_receive_higher_selection_priority(self):
        hourly = horizon_preference_multiplier("Hourly / 60 one-minute bars")
        same_session = horizon_preference_multiplier("Same-session / up to 210 one-minute bars")
        daily = horizon_preference_multiplier("Daily / 1 session")
        weekly = horizon_preference_multiplier("Weekly / 5 sessions")
        monthly = horizon_preference_multiplier("Monthly / 20 sessions")
        self.assertGreater(hourly, same_session)
        self.assertGreater(same_session, daily)
        self.assertGreater(daily, weekly)
        self.assertGreater(weekly, monthly)

    def test_unknown_horizon_has_neutral_multiplier(self):
        self.assertEqual(horizon_preference_multiplier("unknown"), 1.0)

    def test_all_horizon_multipliers_are_positive(self):
        for label in (
            "Hourly / 60 one-minute bars",
            "Same-session / up to 210 one-minute bars",
            "Daily / 1 session",
            "Weekly / 5 sessions",
            "Monthly / 20 sessions",
        ):
            self.assertGreater(horizon_preference_multiplier(label), 0.0)


if __name__ == "__main__":
    unittest.main()
