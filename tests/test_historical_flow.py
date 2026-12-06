import unittest

from mofid.historical_flow import (
    analyze_historical_flow_series,
    summarize_daily_client_flow,
)


def row(date, *, legal_net=4_000_000, real_net=-4_000_000, code="123456789"):
    buy_total = 50_000_000
    sell_total = 50_000_000
    legal_buy = (buy_total + legal_net) / 2
    legal_sell = (buy_total - legal_net) / 2
    real_buy = (sell_total + real_net) / 2
    real_sell = (sell_total - real_net) / 2
    return {
        "insCode": code,
        "recDate": date,
        "buy_N_Value": legal_buy,
        "sell_N_Value": legal_sell,
        "buy_I_Value": real_buy,
        "sell_I_Value": real_sell,
    }


class HistoricalFlowTests(unittest.TestCase):
    def test_daily_flow_uses_reported_values_and_counterparty_views(self):
        item = summarize_daily_client_flow(row(20261201))
        self.assertIsNotNone(item)
        self.assertEqual(item["daily_state"], "LEGAL_ACCUMULATION")
        self.assertEqual(item["legal_net_flow_rial"], 4_000_000)
        self.assertEqual(item["real_net_flow_rial"], -4_000_000)
        self.assertEqual(item["turnover_rial_estimate"], 100_000_000)

    def test_missing_value_fields_are_not_imputed_from_current_price(self):
        self.assertIsNone(summarize_daily_client_flow({
            "insCode": "123456789", "recDate": 20261201,
            "buy_N_Volume": 100, "sell_N_Volume": 20,
        }))

    def test_sustained_accumulation_requires_two_of_last_three_sessions(self):
        rows = [row(20261201), row(20261202), row(20261203, legal_net=0, real_net=0)]
        result = analyze_historical_flow_series("123456789", rows)
        self.assertEqual(result["signal"], "SUSTAINED_LEGAL_ACCUMULATION")
        self.assertEqual(result["confirmed_sessions"], 2)
        self.assertFalse(result["order_candidate"])

    def test_distribution_is_detected_as_opposite_counterparty_flow(self):
        rows = [
            row(20261201, legal_net=-4_000_000, real_net=4_000_000),
            row(20261202, legal_net=-4_000_000, real_net=4_000_000),
            row(20261203, legal_net=0, real_net=0),
        ]
        result = analyze_historical_flow_series("123456789", rows)
        self.assertEqual(result["signal"], "SUSTAINED_LEGAL_DISTRIBUTION")

    def test_unbalanced_history_blocks_sustained_signal(self):
        rows = [row(20261201), row(20261202), row(20261203)]
        rows[1]["buy_I_Value"] += 20_000_000
        result = analyze_historical_flow_series("123456789", rows)
        self.assertEqual(result["signal"], "MIXED_OR_UNCONFIRMED")

    def test_wrong_instrument_is_ignored_and_history_is_required(self):
        result = analyze_historical_flow_series(
            "123456789",
            [row(20261201, code="999999999"), row(20261202), row(20261203)],
        )
        self.assertEqual(result["signal"], "INSUFFICIENT_HISTORY")

    def test_invalid_lookback_is_rejected(self):
        with self.assertRaises(ValueError):
            analyze_historical_flow_series("123", [], lookback_sessions=2)


if __name__ == "__main__":
    unittest.main()
