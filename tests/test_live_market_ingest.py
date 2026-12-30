import json
import unittest
from datetime import datetime
from unittest.mock import MagicMock, Mock, patch

from mofid.market_sessions import TEHRAN
from mofid.live_market_ingest import (
    build_live_quotes,
    fetch_instrument_identity,
    identity_from_instrument_info,
    identity_map_from_rows,
    market_class_is_open,
    market_event_age_diagnostic,
    market_event_age_seconds,
    valid_isin,
    main,
)


def market_row(code="123456", **overrides):
    row = {
        "insCode": code,
        "yVal": 300,
        "flow": 1,
        "lva": "فولاد",
        "lvc": "فولاد مبارکه",
        "qtc": 5_000_000_000,
        "qtj": 500_000,
        "pdv": 10_000,
        "pClosing": 9_900,
        "dEven": 20261209,
        "hEven": 100000,
    }
    row.update(overrides)
    return row


class LiveMarketIngestTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 9, 10, 0, 30, tzinfo=TEHRAN)
        self.identity = {
            "tsetmc_ins_code": "123456",
            "isin": "IRO1TEST0001",
            "symbol": "فولاد",
            "market_class": "equity",
        }

    def test_valid_isin_requires_ir_prefix_and_ten_alphanumeric_characters(self):
        self.assertTrue(valid_isin("IRO1TEST0001"))
        self.assertTrue(valid_isin("iro1test0001"))
        self.assertFalse(valid_isin("IRO1TEST001"))
        self.assertFalse(valid_isin("USO1TEST0001"))
        self.assertFalse(valid_isin(None))

    def test_instrument_info_must_match_exact_ins_code_and_have_isin(self):
        payload = {
            "instrumentInfo": {
                "insCode": "123456",
                "cIsin": "IRO1TEST0001",
                "lVal18AFC": "فولاد",
            }
        }
        result = identity_from_instrument_info(payload, "123456", market_row())
        self.assertEqual(result["isin"], "IRO1TEST0001")
        self.assertEqual(result["tsetmc_ins_code"], "123456")
        self.assertIsNone(identity_from_instrument_info(payload, "654321", market_row()))
        bad = {"instrumentInfo": {"insCode": "123456", "cIsin": "NOT-AN-ISIN"}}
        self.assertIsNone(identity_from_instrument_info(bad, "123456", market_row()))

    @patch("mofid.live_market_ingest.urlopen")
    def test_instrument_identity_falls_back_to_secondary_cdn(self, urlopen):
        response = MagicMock()
        response.__enter__.return_value = response
        response.__exit__.return_value = False
        response.status = 200
        response.read.return_value = json.dumps({
            "instrumentInfo": {
                "insCode": "123456",
                "cIsin": "IRO1TEST0001",
                "lVal18AFC": "فولاد",
            }
        }).encode("utf-8")
        urlopen.side_effect = [TimeoutError("primary CDN timeout"), response]

        result = fetch_instrument_identity("123456", market_row())

        self.assertEqual(result["isin"], "IRO1TEST0001")
        self.assertEqual(urlopen.call_count, 2)
        self.assertIn(
            "https://cdn.tsetmc.com/api/Instrument/GetInstrumentInfo/123456",
            urlopen.call_args_list[0].args[0].full_url,
        )
        self.assertIn(
            "https://cdn10.tsetmc.com/api/Instrument/GetInstrumentInfo/123456",
            urlopen.call_args_list[1].args[0].full_url,
        )

    def test_identity_cache_rejects_bad_codes_and_invalid_isins(self):
        identities = identity_map_from_rows([
            {"tsetmc_ins_code":"123456","isin":"IRO1TEST0001","symbol":"فولاد","market_class":"equity"},
            {"tsetmc_ins_code":"bad","isin":"IRO1TEST0002","symbol":"bad"},
            {"tsetmc_ins_code":"123457","isin":"bad","symbol":"bad"},
            {"tsetmc_ins_code":"123458","isin":"IRO1TEST0003","symbol":""},
            None,
        ])
        self.assertEqual(list(identities), ["123456"])
        self.assertEqual(identities["123456"]["isin"], "IRO1TEST0001")

    def test_event_age_diagnostics_separate_date_time_future_and_stale_failures(self):
        cases = [
            (market_row(dEven=20261208), "wrong_or_prior_trade_date"),
            (market_row(hEven=None), "missing_event_time"),
            (market_row(hEven=250000), "invalid_event_time"),
            (market_row(hEven=100200), "future_event_time"),
            (market_row(hEven=95400), "stale_event_over_age_limit"),
        ]
        for row, expected_reason in cases:
            with self.subTest(expected_reason=expected_reason):
                age, reason = market_event_age_diagnostic(row, self.now)
                self.assertIsNone(age)
                self.assertEqual(reason, expected_reason)

        age, reason = market_event_age_diagnostic(market_row(), self.now)
        self.assertEqual(age, 30)
        self.assertIsNone(reason)

    def test_zero_d_even_requires_current_recent_http_date(self):
        row = market_row(dEven=0)
        age, reason = market_event_age_diagnostic(row, self.now)
        self.assertIsNone(age)
        self.assertEqual(reason, "unknown_trade_date_source_unverified")

        age, reason = market_event_age_diagnostic(
            row,
            self.now,
            source_response_tehran_date=20261209,
            source_date_age_seconds=2,
        )
        self.assertEqual(age, 30)
        self.assertIsNone(reason)

        age, reason = market_event_age_diagnostic(
            row,
            self.now,
            source_response_tehran_date=20261208,
            source_date_age_seconds=2,
        )
        self.assertIsNone(age)
        self.assertEqual(reason, "unknown_trade_date_source_unverified")

        age, reason = market_event_age_diagnostic(
            row,
            self.now,
            source_response_tehran_date=20261209,
            source_date_age_seconds=181,
        )
        self.assertIsNone(age)
        self.assertEqual(reason, "source_http_date_missing_or_stale")

    def test_compact_market_watch_aliases_build_fresh_quote(self):
        row = market_row(
            dEven=0,
            lva="فولاد",
            lvc="فولاد مبارکه",
            pdv=10_000,
            pDrCotVal=0,
            pcl=9_900,
            pClosing=0,
            qtc=5_000_000_000,
            qTotCap=0,
            qtj=500_000,
            qTotTran5J=0,
            ztt=100,
            zTotTran=0,
        )
        identities = {"123456": self.identity.copy()}
        result = build_live_quotes(
            [row],
            identities,
            self.now,
            identity_fetcher=Mock(side_effect=AssertionError("cache should be used")),
            sleep_fn=Mock(),
            source_response_tehran_date=20261209,
            source_date_age_seconds=2,
        )
        self.assertEqual(len(result["quotes"]), 1)
        quote = result["quotes"][0]
        self.assertEqual(quote["symbol"], "فولاد")
        self.assertEqual(quote["last_price"], 10_000)
        self.assertEqual(quote["close_price"], 9_900)
        self.assertEqual(quote["traded_value_rial"], 5_000_000_000)
        self.assertEqual(quote["traded_shares"], 500_000)
        self.assertEqual(quote["tsetmc_event_date"], 20261209)

    def test_marketwatch_event_time_is_fresh_only_for_current_tehran_day(self):
        row = market_row()
        self.assertEqual(market_event_age_seconds(row, self.now), 30)
        self.assertIsNone(market_event_age_seconds(
            market_row(dEven=20261208), self.now
        ))
        self.assertIsNone(market_event_age_seconds(
            market_row(hEven=95400), self.now
        ))
        self.assertIsNone(market_event_age_seconds(
            market_row(hEven=250000), self.now
        ))

    def test_market_class_must_be_open_before_quote_is_built(self):
        self.assertEqual(market_class_is_open(market_row(), self.now), "equity")
        closed = datetime(2026, 12, 9, 14, 0, 30, tzinfo=TEHRAN)
        self.assertIsNone(market_class_is_open(market_row(hEven=140000), closed))
        self.assertIsNone(market_class_is_open(
            market_row(yVal=999, flow=0), self.now
        ))

    def test_commodity_instruments_require_a_known_market_calendar(self):
        gold = market_row(yVal=308, flow=7, lva="صندوق طلا")
        agriculture = market_row(yVal=308, flow=7, lva="گواهی سپرده گندم")
        saffron = market_row(yVal=308, flow=7, lva="گواهی زعفران")
        unknown = market_row(yVal=308, flow=7, lva="گواهی کالای ناشناخته")
        gold_session = datetime(2026, 12, 9, 12, 1, 30, tzinfo=TEHRAN)
        agriculture_session = datetime(2026, 12, 9, 12, 1, 30, tzinfo=TEHRAN)
        self.assertEqual(market_class_is_open(gold, gold_session), "gold_silver")
        self.assertEqual(market_class_is_open(agriculture, agriculture_session), "agriculture")
        self.assertIsNone(market_class_is_open(saffron, self.now))
        self.assertIsNone(market_class_is_open(unknown, self.now))

    def test_fixed_income_and_gold_funds_use_opportunity_engine_classes(self):
        fixed_income = market_row(yVal=305, flow=1, lva="صندوق درآمد ثابت")
        gold_fund = market_row(yVal=305, flow=1, lva="صندوق طلا")
        fixed_income_open = datetime(2026, 12, 9, 8, 30, 30, tzinfo=TEHRAN)
        gold_open = datetime(2026, 12, 9, 12, 1, 30, tzinfo=TEHRAN)
        self.assertEqual(market_class_is_open(fixed_income, fixed_income_open), "fixed_income")
        self.assertEqual(market_class_is_open(gold_fund, gold_open), "gold_silver")

    def test_built_quotes_store_canonical_market_classes(self):
        fixed_income = market_row(yVal=305, flow=1, lva="صندوق درآمد ثابت", hEven=83030)
        identities = {"123456": {**self.identity, "market_class":"fixed_income_fund"}}
        opened = datetime(2026, 12, 9, 8, 30, 30, tzinfo=TEHRAN)
        result = build_live_quotes(
            [fixed_income], identities, opened,
            identity_fetcher=Mock(side_effect=AssertionError("cache should be used")),
            sleep_fn=Mock(),
        )
        self.assertEqual(len(result["quotes"]), 1)
        self.assertEqual(result["quotes"][0]["market_class"], "fixed_income")

    def test_open_market_quotes_are_retained_below_smart_money_turnover_floor(self):
        fixed_income = market_row(
            yVal=305, flow=1, lva="صندوق درآمد ثابت",
            qtc=1_000, qtj=10, hEven=83030,
        )
        identities = {"123456": {**self.identity, "market_class":"fixed_income_fund"}}
        opened = datetime(2026, 12, 9, 8, 30, 30, tzinfo=TEHRAN)
        result = build_live_quotes(
            [fixed_income], identities, opened,
            identity_fetcher=Mock(side_effect=AssertionError("cache should be used")),
            sleep_fn=Mock(),
        )
        self.assertEqual(len(result["quotes"]), 1)
        self.assertEqual(result["quotes"][0]["market_class"], "fixed_income")
        self.assertEqual(result["quotes"][0]["traded_value_rial"], 1_000)
        self.assertEqual(result["quotes"][0]["traded_shares"], 10)

    def test_zero_turnover_and_volume_can_seed_price_history_only(self):
        fixed_income = market_row(
            yVal=305, flow=1, lva="صندوق درآمد ثابت",
            qtc=0, qtj=0, hEven=83030,
        )
        identities = {"123456": {**self.identity, "market_class":"fixed_income_fund"}}
        opened = datetime(2026, 12, 9, 8, 30, 30, tzinfo=TEHRAN)
        result = build_live_quotes(
            [fixed_income], identities, opened,
            identity_fetcher=Mock(side_effect=AssertionError("cache should be used")),
            sleep_fn=Mock(),
        )
        self.assertEqual(len(result["quotes"]), 1)
        self.assertEqual(result["quotes"][0]["traded_value_rial"], 0)
        self.assertEqual(result["quotes"][0]["traded_shares"], 0)

    def test_cached_identity_builds_exact_fresh_allowlisted_quote(self):
        identities = {"123456": self.identity.copy()}
        result = build_live_quotes(
            [market_row()], identities, self.now,
            identity_fetcher=Mock(side_effect=AssertionError("cache should be used")),
            sleep_fn=Mock(),
        )
        self.assertEqual(len(result["quotes"]), 1)
        quote = result["quotes"][0]
        self.assertEqual(quote["isin"], "IRO1TEST0001")
        self.assertEqual(quote["tsetmc_ins_code"], "123456")
        self.assertEqual(quote["last_price"], 10_000)
        self.assertEqual(quote["close_price"], 9_900)
        self.assertEqual(quote["tsetmc_event_date"], 20261209)
        self.assertEqual(quote["tsetmc_event_time"], 100000)
        self.assertEqual(quote["market_watch_age_seconds"], 30)
        self.assertIsNone(quote["best_buy_price"])
        self.assertNotIn("account", quote)
        self.assertEqual(result["identities_fetched"], 0)

    def test_missing_identity_is_fetched_and_cached_once(self):
        fetcher = Mock(return_value=self.identity.copy())
        identities = {}
        result = build_live_quotes(
            [market_row()], identities, self.now,
            identity_fetcher=fetcher, sleep_fn=Mock(),
        )
        self.assertEqual(fetcher.call_count, 1)
        self.assertEqual(len(result["quotes"]), 1)
        self.assertEqual(identities["123456"]["isin"], "IRO1TEST0001")
        self.assertEqual(result["identities_fetched"], 1)

    def test_identity_lookup_is_capped_per_run(self):
        rows = [market_row(str(100000+i)) for i in range(25)]
        fetcher = Mock(return_value=None)
        result = build_live_quotes(
            rows, {}, self.now,
            identity_fetcher=fetcher, max_new_identities=20,
            sleep_fn=Mock(),
        )
        self.assertEqual(fetcher.call_count, 20)
        self.assertEqual(result["identities_fetched"], 20)
        self.assertEqual(result["unmapped_count"], 25)
        self.assertEqual(result["quotes"], [])

    def test_stale_rows_are_not_fetched_or_ingested(self):
        fetcher = Mock(return_value=self.identity.copy())
        result = build_live_quotes(
            [market_row(hEven=95400)], {}, self.now,
            identity_fetcher=fetcher, sleep_fn=Mock(),
        )
        self.assertEqual(fetcher.call_count, 0)
        self.assertEqual(result["quotes"], [])
        self.assertEqual(result["selected_count"], 0)

    def test_prior_day_rows_are_not_fetched_or_ingested(self):
        fetcher = Mock(return_value=self.identity.copy())
        result = build_live_quotes(
            [market_row(dEven=20261208)], {}, self.now,
            identity_fetcher=fetcher, sleep_fn=Mock(),
        )
        self.assertEqual(fetcher.call_count, 0)
        self.assertEqual(result["quotes"], [])

    def test_quote_selection_reports_one_primary_rejection_reason_per_row(self):
        closed = market_row("100001", yVal=305, flow=1, lva="صندوق طلا", hEven=100000)
        unsupported = market_row("100002", yVal=999, flow=0)
        stale = market_row("100003", dEven=20261208)
        bad_price = market_row("100004", pdv=0)
        missing_activity = market_row("100005", qtc=None)
        duplicate = market_row("123456")
        rows = [
            None,
            {"insCode":"bad","yVal":300},
            market_row("123456"),
            duplicate,
            stale,
            unsupported,
            closed,
            bad_price,
            missing_activity,
        ]
        result = build_live_quotes(
            rows, {"123456": self.identity.copy()}, self.now,
            identity_fetcher=Mock(side_effect=AssertionError("unexpected identity fetch")),
            sleep_fn=Mock(),
        )
        diagnostics = result["selection_diagnostics"]
        self.assertEqual(diagnostics["rows_received"], 9)
        self.assertEqual(diagnostics["non_mapping_rows"], 1)
        self.assertEqual(diagnostics["invalid_or_duplicate_codes"], 2)
        self.assertEqual(diagnostics["stale_or_invalid_event_timestamps"], 1)
        self.assertEqual(diagnostics["unsupported_asset_classes"], 1)
        self.assertEqual(diagnostics["markets_closed_or_unknown_hours"], 1)
        self.assertEqual(diagnostics["invalid_last_or_close_prices"], 1)
        self.assertEqual(diagnostics["missing_turnover_or_volume_fields"], 1)
        self.assertEqual(diagnostics["eligible_open_market_rows"], 1)
        self.assertEqual(result["selected_count"], 1)
        self.assertEqual(len(result["quotes"]), 1)

    def test_closed_market_rows_are_not_fetched_or_ingested(self):
        closed = datetime(2026, 12, 9, 14, 0, 30, tzinfo=TEHRAN)
        fetcher = Mock(return_value=self.identity.copy())
        result = build_live_quotes(
            [market_row(hEven=140000)], {}, closed,
            identity_fetcher=fetcher, sleep_fn=Mock(),
        )
        self.assertEqual(fetcher.call_count, 0)
        self.assertEqual(result["quotes"], [])
        self.assertEqual(result["selected_count"], 0)


    @patch("mofid.live_market_ingest.build_live_quotes")
    @patch("mofid.live_market_ingest.fetch_cached_identities", return_value={})
    @patch("mofid.live_market_ingest.fetch_market_watch")
    @patch("mofid.live_market_ingest.in_runner_window", return_value=True)
    def test_main_fails_when_market_window_has_no_fresh_mapped_quotes(
        self, in_window, fetch_market_watch, fetch_identities, build_quotes
    ):
        fetch_market_watch.return_value = {
            "rows": [market_row()],
            "source_host": "cdn.tsetmc.com",
            "source_response_tehran_date": 20261209,
            "source_date_age_seconds": 2,
        }
        build_quotes.return_value = {
            "quotes": [],
            "selected_count": 1,
            "selection_diagnostics": {"eligible_open_market_rows": 1},
            "identities_fetched": 1,
            "unmapped_count": 1,
            "invalid_quote_count": 0,
        }

        self.assertEqual(main(), 1)
        fetch_market_watch.assert_called_once()
        fetch_identities.assert_called_once()
        build_quotes.assert_called_once()

    @patch("mofid.live_market_ingest.fetch_market_watch")
    @patch("mofid.live_market_ingest.in_runner_window", return_value=False)
    def test_main_outside_market_window_exits_without_network_or_ingest(
        self, in_window, fetch_market_watch
    ):
        self.assertEqual(main(), 0)
        fetch_market_watch.assert_not_called()



if __name__ == "__main__":
    unittest.main()
