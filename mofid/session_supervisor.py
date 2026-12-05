"""Continuous Tehran-session supervisor.

Logs only non-sensitive status. Keeps one disposable browser session open while
the Iranian equity market is open and requests public market snapshots from the
Cloudflare monitor. It does not read account balances or place any order.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, time as dt_time
from zoneinfo import ZoneInfo

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from .order_form_probe import get_top_market_symbol, probe_order_forms

TEHRAN = ZoneInfo("Asia/Tehran")
APP_URL = "https://d.easytrader.ir/"
MONITOR_REFRESH_URL = "https://mofid-market-monitor.m-hoseyni-6966.workers.dev/refresh"
ALLOWED_WEEKDAYS = frozenset({5, 6, 0, 1, 2})  # Saturday through Wednesday
SESSION_START = dt_time(8, 45)
SESSION_END = dt_time(12, 35)
POLL_SECONDS = 60

USER_SELECTOR = "#user-name"
PASSWORD_SELECTOR = "#password"
SUBMIT_SELECTOR = "#primary_form button"
SUCCESS_SELECTOR = 'li[data-cy="mw-menu-icon"]'
CLOCK_SELECTOR = "#easy-clock-id"


def emit(result: str, **fields: object) -> None:
    print("RESULT=" + result)
    for key, value in fields.items():
        print(f"{key}={value}")


def now_tehran() -> datetime:
    return datetime.now(TEHRAN)


def in_session_window(now: datetime) -> bool:
    return now.weekday() in ALLOWED_WEEKDAYS and SESSION_START <= now.timetz().replace(tzinfo=None) <= SESSION_END


def refresh_public_market_monitor() -> str:
    request = urllib.request.Request(
        MONITOR_REFRESH_URL,
        headers={
            "Accept": "application/json",
            "User-Agent": "mofid-market-session-supervisor/1.0",
        },
        method="POST",
        data=b"",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.loads(response.read(64_000).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        # Never print a response body from an external service.
        if exc.code == 429:
            return "RATE_LIMITED"
        if exc.code == 409:
            return "OUTSIDE_SESSION"
        return f"HTTP_{exc.code}"
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        return "NETWORK_ERROR"

    run = payload.get("run") or {}
    status = str(run.get("status") or "NO_RUN_STATUS")
    if payload.get("accepted") is not True:
        return str(payload.get("code") or status)
    return status


def main() -> int:
    username = os.environ.get("MOFID_USERNAME", "")
    password = os.environ.get("MOFID_PASSWORD", "")
    now = now_tehran()
    if now.weekday() not in ALLOWED_WEEKDAYS:
        emit("NON_TRADING_WEEKDAY", TEHRAN_TIME=now.isoformat(timespec="seconds"))
        return 0
    if now.timetz().replace(tzinfo=None) < SESSION_START or now.timetz().replace(tzinfo=None) > SESSION_END:
        emit("OUTSIDE_SESSION_WINDOW", TEHRAN_TIME=now.isoformat(timespec="seconds"))
        return 0
    if not username or not password:
        emit("MISSING_SECRET")
        return 2

    polls = 0
    last_monitor_status = "NOT_STARTED"
    order_form_probe_done = False
    order_form_probe_attempts = 0
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome", headless=True)
            try:
                context = browser.new_context(
                    locale="fa-IR",
                    timezone_id="Asia/Tehran",
                    viewport={"width": 1600, "height": 1000},
                )
                page = context.new_page()
                page.set_default_timeout(15_000)
                try:
                    page.goto(APP_URL, wait_until="domcontentloaded", timeout=35_000)
                    page.locator(USER_SELECTOR).wait_for(state="visible", timeout=20_000)
                    page.locator(PASSWORD_SELECTOR).wait_for(state="visible", timeout=5_000)
                    page.locator(USER_SELECTOR).fill(username)
                    page.locator(PASSWORD_SELECTOR).fill(password)
                    page.locator(SUBMIT_SELECTOR).first.click()
                    page.locator(SUCCESS_SELECTOR).first.wait_for(state="visible", timeout=30_000)
                    page.goto(APP_URL, wait_until="domcontentloaded", timeout=30_000)
                    page.locator(SUCCESS_SELECTOR).first.wait_for(state="visible", timeout=20_000)
                    page.locator(CLOCK_SELECTOR).first.wait_for(state="visible", timeout=10_000)
                except PlaywrightTimeoutError:
                    emit("BROKER_LOGIN_NOT_CONFIRMED")
                    return 3

                emit("BROKER_SESSION_CONFIRMED", TEHRAN_TIME=now_tehran().isoformat(timespec="seconds"))
                next_poll = time.monotonic()
                while True:
                    local_now = now_tehran()
                    if not in_session_window(local_now):
                        break

                    # A lost or expired authenticated UI session stops monitoring;
                    # this version never repeatedly retries login.
                    try:
                        broker_host = (page.url.split("/", 3)[2] if "://" in page.url else "").lower()
                        if broker_host != "d.easytrader.ir":
                            emit("BROKER_SESSION_HOST_CHANGED", POLLS=polls)
                            return 4
                        if not page.locator(SUCCESS_SELECTOR).first.is_visible():
                            emit("BROKER_SESSION_LOST", POLLS=polls)
                            return 5
                        clock_text = page.locator(CLOCK_SELECTOR).first.inner_text(timeout=3_000).strip()
                        if not re.fullmatch(r"\d{1,2}:\d{2}:\d{2}", clock_text):
                            emit("BROKER_CLOCK_INVALID", POLLS=polls)
                            return 6
                        broker_hour, broker_minute, broker_second = (
                            int(part) for part in clock_text.split(":")
                        )
                        broker_seconds = broker_hour * 3600 + broker_minute * 60 + broker_second
                        local_clock = now_tehran()
                        local_seconds = (
                            local_clock.hour * 3600
                            + local_clock.minute * 60
                            + local_clock.second
                        )
                        clock_drift = abs(broker_seconds - local_seconds)
                        clock_drift = min(clock_drift, 86400 - clock_drift)
                        if clock_drift > 120:
                            emit("BROKER_CLOCK_DRIFT", POLLS=polls, DRIFT_SECONDS=clock_drift)
                            return 7
                    except Exception:
                        emit("BROKER_UI_UNAVAILABLE", POLLS=polls)
                        return 6

                    last_monitor_status = refresh_public_market_monitor()
                    polls += 1

                    # Inspect order-ticket controls once a valid public snapshot
                    # exists; never click the final submit control.
                    if last_monitor_status == "OK" and not order_form_probe_done:
                        order_form_probe_attempts += 1
                        symbol = get_top_market_symbol(order_form_probe_attempts - 1)
                        probe = probe_order_forms(page, symbol)
                        if probe.symbol_selected or order_form_probe_attempts >= 3:
                            order_form_probe_done = True
                            emit(
                                "ORDER_FORM_PROBE",
                                BUY_FORM_READY=str(probe.buy_form_ready).lower(),
                                SELL_FORM_READY=str(probe.sell_form_ready).lower(),
                                ATTEMPTS=order_form_probe_attempts,
                                FINAL_SUBMIT_CLICKED="false",
                            )
                    emit(
                        "SESSION_POLL",
                        POLL=polls,
                        TEHRAN_TIME=local_now.strftime("%H:%M:%S"),
                        MARKET_MONITOR=last_monitor_status,
                        LIVE_ORDERS_ENABLED="false",
                    )

                    # Never "catch up" with a burst after a slow request.
                    # Every new poll is at least one full interval after the
                    # previous one, respecting the monitor's own 55s rate gate.
                    time.sleep(POLL_SECONDS)

                emit(
                    "SESSION_FINISHED",
                    POLLS=polls,
                    LAST_MARKET_MONITOR=last_monitor_status,
                    LIVE_ORDERS_ENABLED="false",
                )
                return 0
            finally:
                try:
                    context.close()
                except Exception:
                    pass
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception as exc:
        emit("SUPERVISOR_ERROR", ERROR_TYPE=type(exc).__name__)
        return 7


if __name__ == "__main__":
    sys.exit(main())
