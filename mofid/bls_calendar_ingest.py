"""Read the official BLS monthly release calendar and store public event times.

The GitHub runner can reach the BLS monthly HTML mirror when Cloudflare Worker
egress cannot reach the official .ics feed. Only public calendar rows are sent
to the OIDC-protected calendar-ingest endpoint. No account data or orders.
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

DEFAULT_FEED_URL = "https://mofid-broker-market-feed.m-hoseyni-6966.workers.dev"
OIDC_AUDIENCE = "mofid-broker-market-feed"
BLS_HOSTS = ("https://blsmon1.bls.gov",)
EASTERN = ZoneInfo("America/New_York")
UTC = timezone.utc
MAX_EVENTS = 100
MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4,
    "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
}
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; MofidMacroCalendar/1.0; +https://github.com/Mehran0960/mofid-ai-trader)",
    "Accept": "text/html, application/xhtml+xml, */*",
    "Referer": "https://www.bls.gov/schedule/",
}


class _ReleaseTableParser(HTMLParser):
    """Extract only the three named cells from BLS release-list rows."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict[str, str]] = []
        self._row: dict[str, str] | None = None
        self._active_key: str | None = None
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {key.lower(): value or "" for key, value in attrs}
        if tag.lower() == "tr":
            self._row = {}
            self._active_key = None
            self._parts = []
            return
        if tag.lower() == "td" and self._row is not None:
            classes = set(attr.get("class", "").split())
            cell_key = next(
                (key for key in ("date-cell", "time-cell", "desc-cell") if key in classes),
                None,
            )
            self._active_key = cell_key
            self._parts = []

    def handle_data(self, data: str) -> None:
        if self._row is not None and self._active_key:
            self._parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "td" and self._row is not None:
            if self._active_key:
                text = " ".join(self._parts)
                self._row[self._active_key] = re.sub(r"\s+", " ", html.unescape(text)).strip()
            self._active_key = None
            self._parts = []
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None
            self._active_key = None
            self._parts = []


def category_for_release(name: str) -> str:
    text = name.lower()
    if any(term in text for term in (
        "consumer price", "producer price", "price index", "real earnings",
        "import and export price", "inflation", "employer costs",
    )):
        return "INFLATION"
    if any(term in text for term in (
        "employment", "unemployment", "job opening", "labor",
        "productivity", "payroll", "worker displacement",
    )):
        return "GROWTH"
    return "OTHER"


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:70]


def monthly_schedule_url(now: datetime | None = None, host: str = "blsmon1.bls.gov") -> str:
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    local = current.astimezone(EASTERN)
    return f"https://{host}/schedule/{local.year}/{local.month:02d}_sched_list.htm"


def parse_bls_release_calendar(
    source_html: str,
    *,
    captured_at: datetime | None = None,
    source_url: str | None = None,
) -> list[dict]:
    current = captured_at or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    current = current.astimezone(UTC)
    eastern_month = current.astimezone(EASTERN)
    source_url = source_url or monthly_schedule_url(current)

    source_match = re.fullmatch(
        r"https://(?:blsmon1|www)\.bls\.gov/schedule/(\d{4})/(\d{2})_sched_list\.htm",
        source_url,
    )
    if not source_match:
        raise ValueError("BLS_SOURCE_URL_INVALID")
    source_year, source_month = int(source_match.group(1)), int(source_match.group(2))
    if (source_year, source_month) != (eastern_month.year, eastern_month.month):
        raise ValueError("BLS_SOURCE_MONTH_MISMATCH")

    parser = _ReleaseTableParser()
    parser.feed(str(source_html or ""))
    parser.close()

    events: list[dict] = []
    min_date = current.timestamp() - 14 * 86400
    max_date = current.timestamp() + 200 * 86400

    for row in parser.rows:
        date_text = row.get("date-cell", "")
        time_text = row.get("time-cell", "")
        name = row.get("desc-cell", "")
        if not date_text or not time_text or not name:
            continue

        date_match = re.search(
            r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),?\s+(20\d{2})\b",
            date_text,
            re.I,
        )
        time_match = re.search(r"\b(\d{1,2}):(\d{2})\s*(AM|PM)\b", time_text, re.I)
        if not date_match or not time_match:
            continue

        month = MONTHS[date_match.group(1).lower()]
        day = int(date_match.group(2))
        year = int(date_match.group(3))
        display_hour = int(time_match.group(1))
        minute = int(time_match.group(2))
        suffix = time_match.group(3).upper()
        if display_hour < 1 or display_hour > 12 or minute < 0 or minute > 59:
            continue
        hour = (display_hour % 12) + (12 if suffix == "PM" else 0)

        local_dt = datetime(year, month, day, hour, minute, tzinfo=EASTERN)
        scheduled_ms = int(local_dt.astimezone(UTC).timestamp() * 1000)
        if scheduled_ms / 1000 < min_date or scheduled_ms / 1000 > max_date:
            continue

        cleaned_name = re.sub(r"\s+", " ", html.unescape(name)).strip()
        if not cleaned_name:
            continue
        date_string = f"{year:04d}-{month:02d}-{day:02d}"
        event_id = f"bls_calendar:{date_string}:{_slug(cleaned_name)}"
        events.append({
            "event_id": event_id,
            "source_id": "bls_calendar",
            "source_url": source_url,
            "event_name": cleaned_name[:250],
            "event_category": category_for_release(cleaned_name),
            "country_code": "US",
            "scheduled_date": date_string,
            "scheduled_at_ms": scheduled_ms,
            "time_zone": "America/New_York",
            "time_precision": "MINUTE",
            "status": "SCHEDULED",
            "raw_text": f"{date_text} | {time_text} | {cleaned_name}"[:1000],
        })

    deduped = {event["event_id"]: event for event in events}
    return sorted(deduped.values(), key=lambda event: event["scheduled_at_ms"])


def build_calendar_payload(events: list[dict], captured_at_ms: int, source_url: str) -> dict:
    if not isinstance(captured_at_ms, int) or captured_at_ms <= 0:
        raise ValueError("CAPTURE_TIME_INVALID")
    if not events or len(events) > MAX_EVENTS:
        raise ValueError("BLS_EVENT_COUNT_INVALID")
    seen: set[str] = set()
    for event in events:
        if (
            not isinstance(event, dict)
            or event.get("source_id") != "bls_calendar"
            or event.get("source_url") != source_url
            or event.get("country_code") != "US"
            or event.get("time_zone") != "America/New_York"
            or event.get("time_precision") != "MINUTE"
            or event.get("status") != "SCHEDULED"
            or event.get("event_category") not in {"INFLATION", "GROWTH", "OTHER"}
            or event.get("event_id") in seen
        ):
            raise ValueError("BLS_EVENT_SCHEMA_INVALID")
        seen.add(event["event_id"])
    return {
        "schema_version": 1,
        "source_id": "bls_calendar",
        "source_url": source_url,
        "captured_at_ms": captured_at_ms,
        "events": events,
    }


def _fetch_html(url: str, timeout: float = 12.0, opener: Callable = urlopen) -> str:
    request = Request(url, headers=HEADERS, method="GET")
    with opener(request, timeout=timeout) as response:
        if response.status != 200:
            raise RuntimeError(f"BLS_HTTP_{response.status}")
        body = response.read(2_000_000)
    text = body.decode("utf-8-sig", errors="replace")
    if "release-list-" not in text or "date-cell" not in text:
        raise RuntimeError("BLS_CALENDAR_HTML_SCHEMA_INVALID")
    return text


def fetch_monthly_bls_calendar(
    now: datetime | None = None,
    *,
    opener: Callable = urlopen,
) -> tuple[str, str]:
    current = now or datetime.now(UTC)
    candidates = [
        monthly_schedule_url(current, "blsmon1.bls.gov"),
    ]
    errors: list[str] = []
    for url in candidates:
        try:
            return url, _fetch_html(url, opener=opener)
        except Exception as exc:
            errors.append(type(exc).__name__)
    raise RuntimeError("BLS_CALENDAR_SOURCES_UNAVAILABLE:" + "|".join(errors))


def request_github_oidc_token(audience: str = OIDC_AUDIENCE, opener: Callable = urlopen) -> str:
    request_url = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_URL", "").strip()
    request_token = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "").strip()
    if not request_url or not request_token:
        raise RuntimeError("GITHUB_OIDC_ENVIRONMENT_MISSING")
    separator = "&" if "?" in request_url else "?"
    request = Request(
        request_url + separator + urlencode({"audience": audience}),
        headers={"Authorization": "Bearer " + request_token, "Accept": "application/json"},
        method="GET",
    )
    with opener(request, timeout=10) as response:
        payload = json.loads(response.read(200_000).decode("utf-8"))
    value = payload.get("value") if isinstance(payload, dict) else None
    if not isinstance(value, str) or not value:
        raise RuntimeError("GITHUB_OIDC_TOKEN_INVALID")
    return value


def post_calendar_payload(
    feed_url: str,
    token: str,
    payload: dict,
    *,
    timeout: float = 15.0,
    opener: Callable = urlopen,
) -> dict:
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    request = Request(
        feed_url.rstrip("/") + "/calendar-ingest",
        data=body,
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "mofid-broker-market-feed/1.0",
        },
        method="POST",
    )
    with opener(request, timeout=timeout) as response:
        result = json.loads(response.read(500_000).decode("utf-8"))
        if response.status < 200 or response.status >= 300:
            raise RuntimeError("BLS_CALENDAR_INGEST_HTTP_" + str(response.status))
    if not isinstance(result, dict) or not result.get("accepted"):
        raise RuntimeError("BLS_CALENDAR_INGEST_NOT_ACCEPTED")
    if result.get("stored_events") != len(payload.get("events", [])):
        raise RuntimeError("BLS_CALENDAR_INGEST_COUNT_MISMATCH")
    return result


def _safe_failure(stage: str, exc: Exception) -> dict:
    """Expose only safe stage/status/error codes, never raw bodies or credentials."""
    failure = {
        "result": "BLS_CALENDAR_INGEST_FAILED",
        "stage": stage,
        "error_type": type(exc).__name__,
    }
    if isinstance(exc, HTTPError):
        failure["http_status"] = exc.code
        try:
            raw_body = exc.read(4096).decode("utf-8", errors="replace")
            body = json.loads(raw_body)
            for key in ("error", "code"):
                value = body.get(key) if isinstance(body, dict) else None
                if isinstance(value, str) and re.fullmatch(r"[A-Z0-9_.-]{1,80}", value):
                    failure["worker_" + key] = value
        except Exception:
            try:
                hint = re.sub(r"[^A-Za-z0-9 .:_/-]", " ", raw_body)
                hint = re.sub(r"\\s+", " ", hint).strip()[:140]
                if hint:
                    failure["response_hint"] = hint
            except Exception:
                pass
    return failure


def main() -> int:
    now = datetime.now(UTC)
    stage = "BLS_SOURCE_FETCH"
    try:
        source_url, source_html = fetch_monthly_bls_calendar(now)
        events = parse_bls_release_calendar(source_html, captured_at=now, source_url=source_url)
        captured_at_ms = int(now.timestamp() * 1000)
        payload = build_calendar_payload(events, captured_at_ms, source_url)
        stage = "GITHUB_OIDC_TOKEN"
        token = request_github_oidc_token()
        stage = "WORKER_CALENDAR_INGEST"
        result = post_calendar_payload(
            os.environ.get("MOFID_MARKET_FEED_URL", DEFAULT_FEED_URL),
            token,
            payload,
        )
    except Exception as exc:
        print(json.dumps(_safe_failure(stage, exc)))
        return 1

    print(json.dumps({
        "result": "BLS_OFFICIAL_CALENDAR_INGESTED",
        "source_host": "blsmon1.bls.gov" if "blsmon1.bls.gov" in source_url else "www.bls.gov",
        "events_parsed": len(events),
        "events_stored": result.get("stored_events"),
        "live_orders_enabled": False,
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
