import unittest
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from mofid.weekly_ayar_dca import (
    KNOWN_MODES,
    _normalise,
    _evaluate_dca_policy,
    _inspect_visible_controls,
    _response_age_seconds,
    _request_with_retries,
    _resolve_ayar,
    _search_control_diagnostics,
    _static_ui_label,
    _single_visible_locator,
    inspect_modes,
)


TEHRAN = ZoneInfo("Asia/Tehran")


def dca_time(day, hour=12, minute=30, second=0):
    return datetime(2026, 12, day, hour, minute, second, tzinfo=TEHRAN)



class _FakeTab:
    def __init__(self, page, label):
        self.page = page
        self.label = label

    def inner_text(self, timeout=None):
        return self.label

    def get_attribute(self, name):
        if name == "class":
            return "order-form-buy-tab tab-button active" if self.page.active == self.label else "order-form-buy-tab tab-button"
        return None

    def click(self, timeout=None):
        self.page.active = self.label


class _FakeField:
    first = None

    def __init__(self, visible=True):
        self.visible = visible
        self.first = self

    def count(self):
        return 1

    def is_visible(self):
        return self.visible


class _FakePage:
    def __init__(self, labels=KNOWN_MODES):
        self.labels = list(labels)
        self.active = self.labels[0]
        self.clicks = []

    def locator(self, selector):
        if selector == "button.order-form-buy-tab.tab-button":
            return _FakeTabs(self)
        return _FakeField()

    def wait_for_timeout(self, ms):
        pass

    def evaluate(self, script):
        return []


class _FakeTabs:
    def __init__(self, page):
        self.page = page

    def count(self):
        return len(self.page.labels)

    def nth(self, index):
        return _FakeTab(self.page, self.page.labels[index])



class _FakeResponse:
    def __init__(self, status=200, payload=None, headers=None):
        self.status = status
        self.payload = payload
        self.headers = headers or {}

    def json(self):
        return self.payload

    def header_value(self, name):
        return self.headers.get(name.lower())


class _RequestSequence:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class _RequestContext:
    def __init__(self, outcomes):
        self.request = _RequestSequence(outcomes)


class BrokerApiRetryTests(unittest.TestCase):
    def test_retries_timeout_and_transient_server_status(self):
        context = _RequestContext([
            PlaywrightTimeoutError("temporary timeout"),
            _FakeResponse(status=503),
            _FakeResponse(status=200),
        ])
        with patch("mofid.weekly_ayar_dca.time.sleep") as sleep:
            response = _request_with_retries(
                context, "post", "https://example.invalid/read",
                headers={"Accept": "application/json"}, data="{}",
            )
        self.assertEqual(response.status, 200)
        self.assertEqual(len(context.request.calls), 3)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(context.request.calls[0][1]["timeout"], 30_000)

    def test_fails_closed_after_repeated_timeouts(self):
        context = _RequestContext([
            PlaywrightTimeoutError("timeout"),
            PlaywrightTimeoutError("timeout"),
            PlaywrightTimeoutError("timeout"),
        ])
        with patch("mofid.weekly_ayar_dca.time.sleep"):
            with self.assertRaisesRegex(RuntimeError, "BROKER_API_REQUEST_TIMEOUT"):
                _request_with_retries(
                    context, "post", "https://example.invalid/read",
                    headers={"Accept": "application/json"},
                )
        self.assertEqual(len(context.request.calls), 3)

    def test_retries_forbidden_once_then_succeeds(self):
        context = _RequestContext([
            _FakeResponse(status=403),
            _FakeResponse(status=200),
        ])
        with patch("mofid.weekly_ayar_dca.time.sleep") as sleep:
            response = _request_with_retries(
                context, "post", "https://example.invalid/read",
                headers={"Accept": "application/json"},
            )
        self.assertEqual(response.status, 200)
        self.assertEqual(len(context.request.calls), 2)
        sleep.assert_called_once()

    def test_persistent_forbidden_fails_after_one_retry(self):
        context = _RequestContext([
            _FakeResponse(status=403),
            _FakeResponse(status=403),
            _FakeResponse(status=200),
        ])
        with patch("mofid.weekly_ayar_dca.time.sleep") as sleep:
            with self.assertRaisesRegex(RuntimeError, "BROKER_API_HTTP_403"):
                _request_with_retries(
                    context, "post", "https://example.invalid/read",
                    headers={"Accept": "application/json"},
                )
        self.assertEqual(len(context.request.calls), 2)
        sleep.assert_called_once()


    def test_does_not_retry_permanent_http_error(self):
        context = _RequestContext([_FakeResponse(status=401), _FakeResponse(status=200)])
        with patch("mofid.weekly_ayar_dca.time.sleep") as sleep:
            with self.assertRaisesRegex(RuntimeError, "BROKER_API_HTTP_401"):
                _request_with_retries(
                    context, "post", "https://example.invalid/read",
                    headers={"Accept": "application/json"},
                )
        self.assertEqual(len(context.request.calls), 1)
        sleep.assert_not_called()



class AyarCatalogueResolutionTests(unittest.TestCase):
    def _row(self, isin, name="عیار", active=True, title="صندوق سرمایه‌گذاری طلا"):
        return {
            "symbolIsin": isin,
            "symbolName": name,
            "symbolTitle": title,
            "marketName": "بورس کالا",
            "instrumentType": "صندوق طلا",
            "isActive": active,
        }

    def test_selects_exact_active_gold_fund_and_deduplicates_catalogue_rows(self):
        payload = {
            "symbols": [
                self._row("IR0000000001"),
                self._row("IR0000000001"),
                self._row("IR0000000002", name="ضنماد123", title="اختیار معامله عیار"),
                self._row("IR0000000003", active=False),
                self._row("IR0000000004", name="عیار قدیمی"),
            ]
        }
        context = _RequestContext([_FakeResponse(payload=payload)])
        self.assertEqual(_resolve_ayar(context, "x" * 100), ("عیار", "IR0000000001"))
        self.assertEqual(len(context.request.calls), 1)

    def test_refuses_two_distinct_active_exact_ayar_instruments(self):
        payload = {
            "symbols": [
                self._row("IR0000000001"),
                self._row("IR0000000002"),
            ]
        }
        context = _RequestContext([_FakeResponse(payload=payload)])
        with self.assertRaisesRegex(RuntimeError, "AYAR_EXACT_ACTIVE_GOLD_FUND_MATCH_COUNT_2"):
            _resolve_ayar(context, "x" * 100)



class _VisibleCandidate:
    def __init__(self, visible):
        self.visible = visible

    def is_visible(self):
        return self.visible


class _VisibleCollection:
    def __init__(self, candidates):
        self.candidates = candidates

    def count(self):
        return len(self.candidates)

    def nth(self, index):
        return self.candidates[index]


class _VisiblePage:
    def __init__(self, candidates):
        self.candidates = candidates

    def locator(self, selector):
        return _VisibleCollection(self.candidates)


class SingleVisibleLocatorTests(unittest.TestCase):
    def test_selects_only_visible_candidate_among_responsive_duplicates(self):
        page = _VisiblePage([
            _VisibleCandidate(False),
            _VisibleCandidate(True),
            _VisibleCandidate(False),
        ])
        candidate = _single_visible_locator(page, "input.search", "SEARCH_INPUT")
        self.assertTrue(candidate.is_visible())

    def test_fails_closed_when_multiple_candidates_are_visible(self):
        page = _VisiblePage([_VisibleCandidate(True), _VisibleCandidate(True)])
        with self.assertRaisesRegex(RuntimeError, "SEARCH_INPUT_VISIBLE_COUNT_2"):
            _single_visible_locator(page, "input.search", "SEARCH_INPUT")

    def test_fails_closed_when_no_candidate_is_visible(self):
        page = _VisiblePage([_VisibleCandidate(False)])
        with self.assertRaisesRegex(RuntimeError, "SEARCH_INPUT_VISIBLE_COUNT_0"):
            _single_visible_locator(page, "input.search", "SEARCH_INPUT")



class _DiagnosticsLocator:
    def evaluate_all(self, script):
        return [{
            "tag": "input",
            "type": "text",
            "data_cy": "layout-search-input",
            "placeholder": "جست‌وجو",
            "value": "MUST_NOT_BE_RETAINED",
        }]


class _DiagnosticsPage:
    def locator(self, selector):
        return _DiagnosticsLocator()


class SearchDiagnosticsSafetyTests(unittest.TestCase):
    def test_search_diagnostics_keep_metadata_but_never_field_values(self):
        rows = _search_control_diagnostics(_DiagnosticsPage())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["data_cy"], "layout-search-input")
        self.assertNotIn("value", rows[0])
        self.assertNotIn("MUST_NOT_BE_RETAINED", str(rows))



class _ControlsPage:
    def evaluate(self, script):
        return [
            {
                "tag": "div",
                "button_text": "عیار ۰ سهم 749,091",
                "data_cy": "order-form-header-symbol-name",
                "class_name": "order-form-tabular-container",
                "disabled": "false",
            },
            {
                "tag": "button",
                "button_text": "عادی",
                "class_name": "order-form-buy-tab tab-button active",
                "disabled": "false",
            },
            {
                "tag": "button",
                "button_text": "حداکثر 749,091",
                "class_name": "order-form-max-btn",
                "disabled": "false",
            },
            {
                "tag": "label",
                "label_text": "قیمت 612,893",
                "placeholder": "قیمت",
            },
        ]


class StaticControlSanitisationTests(unittest.TestCase):
    def test_static_label_discards_ascii_and_persian_numeric_text(self):
        self.assertEqual(_static_ui_label("عادی"), "عادی")
        self.assertEqual(_static_ui_label("قیمت 612,893"), "")
        self.assertEqual(_static_ui_label("۰ سهم"), "")

    def test_control_diagnostics_keep_only_fixed_mode_labels(self):
        controls = _inspect_visible_controls(_ControlsPage())
        self.assertEqual(len(controls), 4)
        self.assertEqual(controls[0]["button_text"], "")
        self.assertEqual(controls[1]["button_text"], "عادی")
        self.assertEqual(controls[2]["button_text"], "")
        self.assertEqual(controls[3]["label_text"], "")
        serialized = str(controls)
        self.assertNotIn("749,091", serialized)
        self.assertNotIn("612,893", serialized)
        self.assertNotIn("۰ سهم", serialized)


class QuoteResponseFreshnessTests(unittest.TestCase):
    def test_http_date_and_age_header_measure_response_age(self):
        response = _FakeResponse(headers={
            "date": "Wed, 30 Dec 2026 09:00:00 GMT",
            "age": "3",
        })
        age = _response_age_seconds(response, dca_time(30, 12, 30, 5))
        self.assertEqual(age, 5.0)

    def test_unknown_http_date_fails_closed(self):
        response = _FakeResponse(headers={"age": "0"})
        self.assertIsNone(_response_age_seconds(response, dca_time(30)))


class DcaPolicyPreflightTests(unittest.TestCase):
    def _valid_quote(self, timestamp="2026-12-29T17:59:59"):
        return {
            "stateCode": "A",
            "symbolState": "A",
            "lastTradedDateTime": timestamp,
            "bestSellPrice": 100_000,
            "bestBuyPrice": 99_800,
            "bestBuyQuantity": 500,
            "bestSellQuantity": 600,
            "lowAllowedPrice": 90_000,
            "highAllowedPrice": 110_000,
            "priceTickSize": 100,
            "minValidBuyVolume": 1,
            "maxValidBuyVolume": 1000,
        }

    def test_passes_with_yesterdays_last_trade_when_http_orderbook_response_is_fresh(self):
        result = _evaluate_dca_policy(
            self._valid_quote(),
            {"buyPowerT0": 6_000_000},
            quote_response_age_seconds=2,
            now=dca_time(30),
        )
        self.assertEqual(result, {
            "status": "PASS_DRY_RUN",
            "reason": "POLICY_CHECKS_PASSED_NOT_SUBMITTED",
        })
        self.assertEqual(set(result), {"status", "reason"})

    def test_blocks_stale_http_quote_response_not_old_last_trade(self):
        result = _evaluate_dca_policy(
            self._valid_quote("2026-12-29T17:59:59"),
            {"buyPowerT0": 6_000_000},
            quote_response_age_seconds=11,
            now=dca_time(30),
        )
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["reason"], "STALE_BROKER_RESPONSE")

    def test_blocks_unknown_http_response_timestamp_or_unverified_symbol_state(self):
        self.assertEqual(
            _evaluate_dca_policy(
                self._valid_quote(),
                {"buyPowerT0": 6_000_000},
                quote_response_age_seconds=None,
                now=dca_time(30),
            )["reason"],
            "BROKER_QUOTE_RESPONSE_TIMESTAMP_UNKNOWN",
        )
        inactive = self._valid_quote()
        inactive["symbolState"] = "S"
        self.assertEqual(
            _evaluate_dca_policy(
                inactive,
                {"buyPowerT0": 6_000_000},
                quote_response_age_seconds=2,
                now=dca_time(30),
            )["reason"],
            "BROKER_SYMBOL_NOT_ACTIVE",
        )

    def test_blocks_missing_cash_and_incomplete_quote_fields(self):
        self.assertEqual(
            _evaluate_dca_policy(
                self._valid_quote(), {},
                quote_response_age_seconds=2,
                now=dca_time(30)
            )["reason"],
            "AVAILABLE_BUYING_POWER_UNKNOWN",
        )
        incomplete = self._valid_quote()
        del incomplete["bestSellPrice"]
        self.assertEqual(
            _evaluate_dca_policy(
                incomplete, {"buyPowerT0": 6_000_000},
                quote_response_age_seconds=2,
                now=dca_time(30)
            )["reason"],
            "BROKER_QUOTE_FIELDS_INCOMPLETE",
        )

    def test_blocks_missing_live_orderbook_depth(self):
        quote = self._valid_quote()
        quote["bestSellQuantity"] = 0
        self.assertEqual(
            _evaluate_dca_policy(
                quote, {"buyPowerT0": 6_000_000},
                quote_response_age_seconds=2,
                now=dca_time(30)
            )["reason"],
            "LIVE_ORDERBOOK_DEPTH_UNAVAILABLE",
        )

class WeeklyAyarDcaProbeTests(unittest.TestCase):
    def test_normalise_handles_persian_arabic_letters_and_zero_width(self):
        self.assertEqual(_normalise("عـیــار\u200c"), "عـیــار")
        self.assertEqual(_normalise("ي\u200fك"), "یک")

    def test_probe_discovers_exact_three_modes_without_submit(self):
        page = _FakePage()
        result = inspect_modes(page, "عیار")
        self.assertEqual(set(result["modes"]), set(KNOWN_MODES))
        self.assertFalse(result["submission_clicked"])
        self.assertFalse(result["order_mutations"])
        self.assertTrue(all(mode["active"] for mode in result["modes"].values()))

    def test_probe_fails_closed_when_mode_missing(self):
        page = _FakePage(labels=("عادی", "آفلاین"))
        with self.assertRaisesRegex(RuntimeError, "EXPECTED_THREE_BUY_MODES"):
            inspect_modes(page, "عیار")

    def test_probe_fails_closed_when_labels_are_ambiguous(self):
        page = _FakePage(labels=("عادی", "عادی", "آفلاین"))
        with self.assertRaisesRegex(RuntimeError, "BUY_MODE_LABELS_AMBIGUOUS"):
            inspect_modes(page, "عیار")


if __name__ == "__main__":
    unittest.main()
