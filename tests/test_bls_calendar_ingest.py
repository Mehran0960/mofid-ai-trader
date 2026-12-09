import json
import unittest
from datetime import datetime, timezone
from urllib.error import HTTPError
from unittest.mock import patch

from mofid.bls_calendar_ingest import (
    build_calendar_payload,
    fetch_monthly_bls_calendar,
    parse_bls_release_calendar,
    post_calendar_payload,
    request_github_oidc_token,
)


SOURCE = "https://blsmon1.bls.gov/schedule/2026/12_sched_list.htm"
CAPTURED = datetime(2026, 12, 9, 3, 0, tzinfo=timezone.utc)
HTML = """
<table>
<tbody>
<tr class="release-list-odd-row">
  <td class="date-cell"><p>Thursday, December 10, 2026</p></td>
  <td class="time-cell"><p>08:30 AM</p></td>
  <td class="desc-cell"><p><strong>Consumer Price Index</strong> for November 2026</p></td>
</tr>
<tr class="release-list-even-row">
  <td class="date-cell"><p>Tuesday, December 15, 2026</p></td>
  <td class="time-cell"><p>08:30 AM</p></td>
  <td class="desc-cell"><p><strong>Producer Price Index</strong> for November 2026</p></td>
</tr>
<tr class="release-list-odd-row">
  <td class="date-cell"><p>Friday, December 25, 2026</p></td>
  <td class="time-cell"><p>&nbsp;</p></td>
  <td class="desc-cell"><p><strong>Christmas Day</strong></p></td>
</tr>
</tbody>
</table>
"""


class Response:
    def __init__(self, value, status=200):
        self.payload = value
        self.status = status

    def read(self, size=-1):
        if isinstance(self.payload, bytes):
            return self.payload
        return json.dumps(self.payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class BlsCalendarIngestTests(unittest.TestCase):
    def test_parser_extracts_only_scheduled_release_rows_with_exact_eastern_times(self):
        rows = parse_bls_release_calendar(
            HTML,
            captured_at=CAPTURED,
            source_url=SOURCE,
        )
        self.assertEqual(len(rows), 2)
        cpi, ppi = rows
        self.assertEqual(cpi["event_name"], "Consumer Price Index for November 2026")
        self.assertEqual(cpi["event_category"], "INFLATION")
        self.assertEqual(cpi["scheduled_date"], "2026-12-10")
        self.assertEqual(cpi["scheduled_at_ms"], int(datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc).timestamp() * 1000))
        self.assertEqual(cpi["time_zone"], "America/New_York")
        self.assertEqual(cpi["time_precision"], "MINUTE")
        self.assertEqual(cpi["source_id"], "bls_calendar")
        self.assertEqual(cpi["source_url"], SOURCE)
        self.assertEqual(ppi["event_category"], "INFLATION")
        self.assertEqual(ppi["scheduled_at_ms"], int(datetime(2026, 12, 15, 13, 30, tzinfo=timezone.utc).timestamp() * 1000))

    def test_parser_excludes_holiday_rows_without_release_time(self):
        rows = parse_bls_release_calendar(HTML, captured_at=CAPTURED, source_url=SOURCE)
        self.assertNotIn("Christmas Day", [row["event_name"] for row in rows])

    def test_parser_uses_dst_aware_eastern_timezone(self):
        html = """
        <table><tr>
          <td class="date-cell">Friday, March 12, 2027</td>
          <td class="time-cell">08:30 AM</td>
          <td class="desc-cell">Employment Situation for February 2027</td>
        </tr></table>
        """
        captured = datetime(2027, 3, 1, tzinfo=timezone.utc)
        source = "https://blsmon1.bls.gov/schedule/2027/03_sched_list.htm"
        rows = parse_bls_release_calendar(html, captured_at=captured, source_url=source)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["scheduled_at_ms"], int(datetime(2027, 3, 12, 13, 30, tzinfo=timezone.utc).timestamp() * 1000))

    def test_rejects_source_url_for_a_different_month(self):
        with self.assertRaises(ValueError):
            parse_bls_release_calendar(
                HTML,
                captured_at=CAPTURED,
                source_url="https://blsmon1.bls.gov/schedule/2026/11_sched_list.htm",
            )

    def test_payload_is_strict_and_deduplicated(self):
        rows = parse_bls_release_calendar(HTML, captured_at=CAPTURED, source_url=SOURCE)
        payload = build_calendar_payload(rows, 1796785200000, SOURCE)
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["source_id"], "bls_calendar")
        self.assertEqual(len(payload["events"]), 2)
        with self.assertRaises(ValueError):
            build_calendar_payload(rows + [rows[0]], 1796785200000, SOURCE)
        with self.assertRaises(ValueError):
            build_calendar_payload(rows, 0, SOURCE)

    def test_fetcher_uses_official_mirror_when_primary_host_is_blocked(self):
        calls = []
        def opener(request, timeout):
            calls.append(request.full_url)
            if "blsmon1" in request.full_url:
                raise HTTPError(request.full_url, 403, "Forbidden", None, None)
            return Response(HTML.encode("utf-8"))
        now = CAPTURED
        source_url, body = fetch_monthly_bls_calendar(now, opener=opener)
        self.assertIn("www.bls.gov", source_url)
        self.assertEqual(body, HTML)
        self.assertEqual(len(calls), 2)

    def test_oidc_token_request_uses_restricted_audience(self):
        seen = {}
        def opener(request, timeout):
            seen["url"] = request.full_url
            return Response({"value": "short-lived-token"})
        with patch.dict("os.environ", {
            "ACTIONS_ID_TOKEN_REQUEST_URL": "https://token.actions.test/?other=1",
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "actions-request-token",
        }):
            token = request_github_oidc_token(opener=opener)
        self.assertEqual(token, "short-lived-token")
        self.assertIn("audience=mofid-broker-market-feed", seen["url"])
        self.assertIn("other=1", seen["url"])

    def test_post_uses_calendar_ingest_route_and_checks_stored_count(self):
        rows = parse_bls_release_calendar(HTML, captured_at=CAPTURED, source_url=SOURCE)
        payload = build_calendar_payload(rows, 1796785200000, SOURCE)
        seen = {}
        def opener(request, timeout):
            seen["url"] = request.full_url
            seen["method"] = request.get_method()
            seen["auth"] = request.get_header("Authorization")
            seen["payload"] = json.loads(request.data.decode("utf-8"))
            return Response({"accepted": True, "stored_events": 2})
        result = post_calendar_payload("https://feed.example", "jwt-token", payload, opener=opener)
        self.assertEqual(result["stored_events"], 2)
        self.assertTrue(seen["url"].endswith("/calendar-ingest"))
        self.assertEqual(seen["method"], "POST")
        self.assertEqual(seen["auth"], "Bearer jwt-token")
        self.assertEqual(seen["payload"]["source_id"], "bls_calendar")


if __name__ == "__main__":
    unittest.main()
