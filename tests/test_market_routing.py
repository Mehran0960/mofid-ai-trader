import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from mofid.market_routing import (
    build_easytrader_symbol_index,
    map_smart_money_observations,
    map_tsetmc_universe_to_broker,
    normalise_ticker_name,
    select_broker_native_quote_universe,
)


class MarketRoutingTests(unittest.TestCase):
    def test_persian_name_normalisation_is_conservative(self):
        self.assertEqual(normalise_ticker_name("فولاد "), normalise_ticker_name("فولاد"))
        self.assertEqual(normalise_ticker_name("کگل"), normalise_ticker_name("كگل"))
        self.assertNotEqual(normalise_ticker_name("فولاد"), normalise_ticker_name("فولادح"))

    def test_unique_active_exact_match_gets_isin(self):
        observations = [{"symbol": "فولاد", "ins_code": "123", "signal_state": "ACCUMULATION_WATCH"}]
        catalogue = [{"name": "فولاد", "isin": "IRO1FOLD0001", "isActive": True}]
        mapped = map_smart_money_observations(observations, catalogue)
        self.assertEqual(mapped[0]["broker_mapping_status"], "EXACT_ACTIVE_MATCH")
        self.assertEqual(mapped[0]["broker_isin"], "IRO1FOLD0001")

    def test_no_fuzzy_match_is_ever_used(self):
        observations = [{"symbol": "فولادح"}]
        catalogue = [{"name": "فولاد", "isin": "IRO1FOLD0001", "isActive": True}]
        mapped = map_smart_money_observations(observations, catalogue)
        self.assertEqual(mapped[0]["broker_mapping_status"], "NO_EXACT_MATCH")
        self.assertIsNone(mapped[0]["broker_isin"])

    def test_session_catalogue_shape_is_active_is_supported(self):
        mapped = map_smart_money_observations(
            [{"symbol": "فولاد"}],
            [{"name": "فولاد", "isin": "IRO1FOLD0001", "is_active": True}],
        )
        self.assertEqual(mapped[0]["broker_mapping_status"], "EXACT_ACTIVE_MATCH")
        self.assertEqual(mapped[0]["broker_isin"], "IRO1FOLD0001")

    def test_inactive_catalogue_symbol_is_not_order_routable(self):
        mapped = map_smart_money_observations(
            [{"symbol": "فولاد"}],
            [{"name": "فولاد", "isin": "IRO1FOLD0001", "isActive": False}],
        )
        self.assertEqual(mapped[0]["broker_mapping_status"], "MATCH_NOT_ACTIVE")
        self.assertIsNone(mapped[0]["broker_isin"])

    def test_duplicate_name_is_blocked_even_if_one_entry_is_active(self):
        mapped = map_smart_money_observations(
            [{"symbol": "فولاد"}],
            [
                {"name": "فولاد", "isin": "IRO1FOLD0001", "isActive": True},
                {"name": "فولاد ", "isin": "IRO1FOLD0002", "isActive": False},
            ],
        )
        self.assertEqual(mapped[0]["broker_mapping_status"], "AMBIGUOUS_CATALOGUE_NAME")
        self.assertIsNone(mapped[0]["broker_isin"])

    def test_multiple_active_duplicates_are_blocked(self):
        mapped = map_smart_money_observations(
            [{"symbol": "فولاد"}],
            [
                {"name": "فولاد", "isin": "IRO1FOLD0001", "isActive": True},
                {"name": "فولاد", "isin": "IRO1FOLD0002", "isActive": True},
            ],
        )
        self.assertEqual(mapped[0]["broker_mapping_status"], "AMBIGUOUS_ACTIVE_MATCH")

    def test_index_does_not_index_empty_names_or_isins(self):
        self.assertEqual(build_easytrader_symbol_index([
            {"name": "", "isin": "A", "isActive": True},
            {"name": "فولاد", "isin": "", "isActive": True},
        ]), {})


    def test_native_quote_universe_is_active_stratified_and_has_no_tsetmc_identity(self):
        catalogue = [
            {"name": "فولاد", "isin": "EQ1", "is_active": True, "market_class": "equity"},
            {"name": "کگل", "isin": "EQ2", "is_active": True, "market_class": "equity"},
            {"name": "عیار", "isin": "GL1", "is_active": True, "market_class": "gold_silver"},
            {"name": "اخزا", "isin": "FI1", "is_active": True, "market_class": "fixed_income"},
            {"name": "غیرفعال", "isin": "EQX", "is_active": False, "market_class": "equity"},
        ]
        selected = select_broker_native_quote_universe(
            catalogue, limit=3, class_limits={"equity": 1, "gold_silver": 1, "fixed_income": 1}
        )
        self.assertEqual({row["isin"] for row in selected}, {"EQ1", "GL1", "FI1"})
        self.assertTrue(all(row["tsetmc_ins_code"] is None for row in selected))
        self.assertTrue(all(row["tsetmc_event_time"] is None for row in selected))
        self.assertNotIn("EQX", {row["isin"] for row in selected})

    def test_native_quote_universe_excludes_active_option_contracts(self):
        catalogue = [
            {"name": "عیار", "isin": "GL1", "is_active": True, "market_class": "gold_silver"},
            {"name": "ضفنقره11031", "isin": "OPT1", "is_active": True, "market_class": "option"},
            {"name": "طبان10001", "isin": "OPT2", "is_active": True, "market_class": "option"},
        ]
        selected = select_broker_native_quote_universe(catalogue, limit=10)
        self.assertEqual({row["isin"] for row in selected}, {"GL1"})
        self.assertTrue(all(row["market_class"] != "option" for row in selected))

    def test_tsetmc_crosswalk_excludes_active_option_contracts(self):
        rows = [
            {"symbol": "ضفولاد1401", "ins_code": "123456", "dEven": 20261207, "hEven": 95930, "traded_value": 900},
        ]
        catalogue = [
            {"name": "ضفولاد1401", "isin": "OPT1", "isActive": True, "market_class": "option"},
        ]
        mapped = map_tsetmc_universe_to_broker(
            rows, catalogue,
            now=datetime(2026,12,7,10,0,0,tzinfo=ZoneInfo("Asia/Tehran")),
            max_age_seconds=240,
        )
        self.assertEqual(mapped, [])

    def test_native_quote_universe_fills_empty_class_quotas(self):
        catalogue = [
            {"name": "فولاد", "isin": "EQ1", "is_active": True, "market_class": "equity"},
            {"name": "کگل", "isin": "EQ2", "is_active": True, "market_class": "equity"},
        ]
        selected = select_broker_native_quote_universe(
            catalogue, limit=2, class_limits={"gold_silver": 1, "equity": 1}
        )
        self.assertEqual({row["isin"] for row in selected}, {"EQ1", "EQ2"})

    def test_native_quote_universe_rejects_bad_limits(self):
        with self.assertRaises(ValueError):
            select_broker_native_quote_universe([], limit=0)
        with self.assertRaises(ValueError):
            select_broker_native_quote_universe([], class_limits={"equity": -1})

    def test_tsetmc_market_watch_maps_only_exact_unique_active_symbols(self):
        rows = [
            {"lVal18AFC": "فولاد", "insCode": "123456", "qTotCap": 900},
            {"lVal18AFC": "كگل", "insCode": "234567", "qTotCap": 700},
            {"lVal18AFC": "فولادح", "insCode": "345678", "qTotCap": 600},
        ]
        catalogue = [
            {"name": "فولاد", "isin": "IRO1FOLD0001", "isActive": True, "market_class": "equity"},
            {"name": "کگل", "isin": "IRO1KGOL0001", "isActive": True, "market_class": "equity"},
        ]
        mapped = map_tsetmc_universe_to_broker(rows, catalogue)
        self.assertEqual([item["isin"] for item in mapped], ["IRO1FOLD0001", "IRO1KGOL0001"])
        self.assertEqual(mapped[0]["tsetmc_ins_code"], "123456")
        self.assertEqual(mapped[1]["tsetmc_ins_code"], "234567")

    def test_tsetmc_crosswalk_blocks_ambiguous_or_inactive_broker_names(self):
        rows = [
            {"symbol": "فولاد", "ins_code": "123456", "traded_value": 900},
            {"symbol": "کگل", "ins_code": "234567", "traded_value": 700},
        ]
        catalogue = [
            {"name": "فولاد", "isin": "IRO1FOLD0001", "isActive": True},
            {"name": "فولاد ", "isin": "IRO1FOLD0002", "isActive": False},
            {"name": "کگل", "isin": "IRO1KGOL0001", "isActive": False},
        ]
        self.assertEqual(map_tsetmc_universe_to_broker(rows, catalogue), [])

    def test_tsetmc_crosswalk_deduplicates_codes_and_respects_limit(self):
        rows = [
            {"symbol": "فولاد", "ins_code": "123456", "traded_value": 900},
            {"symbol": "فولاد", "ins_code": "123456", "traded_value": 800},
            {"symbol": "کگل", "ins_code": "234567", "traded_value": 700},
        ]
        catalogue = [
            {"name": "فولاد", "isin": "IRO1FOLD0001", "isActive": True},
            {"name": "کگل", "isin": "IRO1KGOL0001", "isActive": True},
        ]
        mapped = map_tsetmc_universe_to_broker(rows, catalogue, limit=1)
        self.assertEqual(len(mapped), 1)
        self.assertEqual(mapped[0]["symbol"], "فولاد")

    def test_tsetmc_crosswalk_requires_same_day_fresh_market_rows_when_clock_is_supplied(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        now = datetime(2026, 12, 7, 10, 0, 0, tzinfo=ZoneInfo("Asia/Tehran"))
        rows = [
            {"symbol":"تازه","ins_code":"123456","dEven":20261207,"hEven":95930,"traded_value":900},
            {"symbol":"کهنه","ins_code":"234567","dEven":20261207,"hEven":93000,"traded_value":800},
            {"symbol":"آینده","ins_code":"345678","dEven":20261207,"hEven":100200,"traded_value":700},
            {"symbol":"دیروز","ins_code":"456789","dEven":20261206,"hEven":95930,"traded_value":600},
        ]
        catalogue = [
            {"name":"تازه","isin":"IRO1FRESH0001","isActive":True},
            {"name":"کهنه","isin":"IRO1OLD00001","isActive":True},
            {"name":"آینده","isin":"IRO1FUTURE01","isActive":True},
            {"name":"دیروز","isin":"IRO1YESTER01","isActive":True},
        ]
        mapped = map_tsetmc_universe_to_broker(rows,catalogue,now=now,max_age_seconds=240)
        self.assertEqual([item["symbol"] for item in mapped],["تازه"])
        self.assertEqual(mapped[0]["market_watch_age_seconds"],30)
        self.assertEqual(mapped[0]["tsetmc_event_time"],95930)

    def test_zero_turnover_tsetmc_rows_are_not_in_active_liquid_universe(self):
        rows = [
            {"symbol":"بدون معامله","ins_code":"123456","dEven":20261207,"hEven":95930,"traded_value":0},
            {"symbol":"دارای معامله","ins_code":"234567","dEven":20261207,"hEven":95930,"traded_value":1000},
        ]
        catalogue = [
            {"name":"بدون معامله","isin":"IRO1NOLE00001","isActive":True},
            {"name":"دارای معامله","isin":"IRO1HASV00001","isActive":True},
        ]
        mapped = map_tsetmc_universe_to_broker(
            rows,catalogue,
            now=datetime(2026,12,7,10,0,0,tzinfo=ZoneInfo("Asia/Tehran")),
            max_age_seconds=240,
        )
        self.assertEqual([item["symbol"] for item in mapped],["دارای معامله"])


    def test_native_quote_universe_rotates_alphabetical_overflow_within_each_class(self):
        catalogue = [
            {"name": "فولاد", "isin": "EQ1", "is_active": True, "market_class": "equity"},
            {"name": "کگل", "isin": "EQ2", "is_active": True, "market_class": "equity"},
        ]
        first = select_broker_native_quote_universe(
            catalogue, limit=1, class_limits={"equity": 1}, rotation_slot=0
        )
        second = select_broker_native_quote_universe(
            catalogue, limit=1, class_limits={"equity": 1}, rotation_slot=1
        )
        self.assertEqual(first[0]["isin"], "EQ1")
        self.assertEqual(second[0]["isin"], "EQ2")

    def test_tsetmc_crosswalk_stratifies_and_rotates_across_all_asset_classes(self):
        class_limits = {
            "equity": 130, "gold_silver": 60, "fixed_income": 80,
            "agriculture": 20, "instrument_specific": 10,
        }
        catalogue = []
        market_rows = []
        index = 0
        for market_class, count in {
            "equity": 140, "gold_silver": 65, "fixed_income": 85,
            "agriculture": 25, "instrument_specific": 15,
        }.items():
            for offset in range(count):
                index += 1
                name = f"{market_class.upper()}{offset:03d}"
                catalogue.append({
                    "name": name, "isin": f"ISIN{index:06d}",
                    "is_active": True, "market_class": market_class,
                })
                market_rows.append({
                    "symbol": name, "ins_code": str(100000 + index),
                    "dEven": 20261211, "hEven": 100000,
                    "traded_value": 1_000_000_000 - index,
                })
        now = datetime(2026, 12, 11, 10, 0, tzinfo=ZoneInfo("Asia/Tehran"))
        first = map_tsetmc_universe_to_broker(
            market_rows, catalogue, limit=300, now=now,
            class_limits=class_limits, rotation_slot=0,
        )
        second = map_tsetmc_universe_to_broker(
            market_rows, catalogue, limit=300, now=now,
            class_limits=class_limits, rotation_slot=1,
        )
        def counts(rows):
            return {
                name: sum(1 for row in rows if row["market_class"] == name)
                for name in class_limits
            }
        self.assertEqual(counts(first), class_limits)
        self.assertEqual(counts(second), class_limits)
        self.assertNotEqual(
            {row["isin"] for row in first if row["market_class"] == "equity"},
            {row["isin"] for row in second if row["market_class"] == "equity"},
        )
        self.assertEqual(len(first), 300)
        self.assertTrue(all(row["tsetmc_ins_code"] for row in first))

if __name__ == "__main__":
    unittest.main()
