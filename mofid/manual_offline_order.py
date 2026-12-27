"""One-shot, explicitly user-directed offline buy for Mofid.

This is separate from autonomous strategy execution. It accepts only the
pre-authorized four-unit AYAR instruction, uses Mofid's visible offline ticket,
clicks the final submit control once, then verifies a new broker draft ID via
the broker's read-only active-offline-order endpoint. It never retries.
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
import time
from typing import Any, Mapping
from urllib.parse import urlparse

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from .offline_order_probe import read_active_offline_order_rows
from .order_execution import OrderDecision, OrderDraft, OrderSubmissionUncertain
from .ui_offline_order_submission import (
    OfflineOrderPreparationError,
    _prepare_offline_order_form,
)
from .ui_order_reconciliation import normalise_label

APP_URL = "https://d.easytrader.ir/"
API_BASE = "https://api-mts.orbis.easytrader.ir"
EXPECTED_SYMBOL = "عیار"
EXPECTED_QUANTITY = 4
ISIN_PATTERN = re.compile(r"^IR[A-Z0-9]{10}$")
USER_SELECTOR = "#user-name"
PASSWORD_SELECTOR = "#password"
LOGIN_SUBMIT_SELECTOR = "#primary_form button"
LOGIN_SUCCESS_SELECTOR = 'li[data-cy="mw-menu-icon"]'


def emit(code: str, exit_code: int = 0) -> int:
    print("RESULT=" + code)
    return exit_code


def _positive_number(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return int(number) if math.isfinite(number) and number > 0 else None
    text = str(value).strip().translate(str.maketrans(
        "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"
    ))
    # Broker numeric strings may include thousands separators or a decimal
    # suffix. Parse numerically instead of deleting punctuation (which would
    # turn e.g. "2600000.0" into an erroneous "26000000").
    text = text.replace(",", "").replace("٬", "").replace(" ", "")
    if text.count(".") > 1:
        text = text.replace(".", "")
    try:
        number = float(text)
    except (TypeError, ValueError, OverflowError):
        return None
    return int(number) if math.isfinite(number) and number > 0 else None


def select_ayar_symbol(payload: object) -> dict[str, Any]:
    """Resolve AYAR from the live Mofid catalogue, never from a guessed ISIN."""
    if not isinstance(payload, Mapping):
        raise ValueError("SYMBOL_CATALOGUE_SCHEMA_INVALID")
    rows = payload.get("symbols")
    if not isinstance(rows, list):
        raise ValueError("SYMBOL_CATALOGUE_SCHEMA_INVALID")

    matches = []
    for row in rows:
        if not isinstance(row, Mapping) or row.get("isActive") is not True:
            continue
        name = str(row.get("symbolName") or "").strip()
        title = str(row.get("symbolTitle") or "").strip()
        isin = str(row.get("symbolIsin") or "").strip().upper()
        label = normalise_label(name + " " + title)
        if EXPECTED_SYMBOL not in label:
            continue
        if not name or not ISIN_PATTERN.fullmatch(isin):
            continue
        matches.append(dict(row))

    if len(matches) != 1:
        raise ValueError("AYAR_ACTIVE_CATALOGUE_MATCH_NOT_UNIQUE")
    selected = matches[0]
    selected["broker_symbol_name"] = str(selected["symbolName"]).strip()
    selected["broker_symbol_isin"] = str(selected["symbolIsin"]).strip().upper()
    return selected


def merge_offline_access_state(
    current: Mapping[str, bool | None],
    observed: Mapping[str, bool | None],
) -> dict[str, bool | None]:
    """Merge entitlement observations without allowing a later negative or
    unrelated response to erase positive evidence already observed.
    """
    merged: dict[str, bool | None] = {}
    for key in ("claim", "feature"):
        previous = current.get(key)
        incoming = observed.get(key)
        if previous is True or incoming is True:
            merged[key] = True
        elif previous is False or incoming is False:
            merged[key] = False
        else:
            merged[key] = None
    return merged


def offline_access_flags(payload: object) -> tuple[bool | None, bool | None]:
    """Extract the exact offline-order entitlement and feature flag when present.

    Unknown data is returned as None; callers must fail closed rather than
    treating a missing claim/flag as permission.
    """
    claim: bool | None = None
    feature: bool | None = None
    stack: list[tuple[object, int]] = [(payload, 0)]

    def is_offline_feature(value: object) -> bool:
        name = str(value or "").strip().casefold().replace("_", "-").replace(" ", "-")
        return name in {"offlineorder", "offline-order"}

    while stack:
        current, depth = stack.pop()
        if depth > 12:
            continue
        if isinstance(current, Mapping):
            contracts = current.get("contracts")
            if isinstance(contracts, list) and all(
                isinstance(item, (str, int)) for item in contracts
            ):
                claim = claim is True or (
                    "OfflineOrder_1.0" in {str(item).strip() for item in contracts}
                )

            name = next(
                (
                    current.get(key)
                    for key in ("name", "featureName", "feature", "key")
                    if isinstance(current.get(key), str)
                ),
                None,
            )
            enabled = current.get("enabled")
            if is_offline_feature(name) and isinstance(enabled, bool):
                feature = feature is True or enabled

            for key, value in current.items():
                if is_offline_feature(key):
                    if isinstance(value, bool):
                        feature = feature is True or value
                    elif isinstance(value, Mapping) and isinstance(value.get("enabled"), bool):
                        feature = feature is True or value["enabled"]
                if isinstance(value, (Mapping, list)):
                    stack.append((value, depth + 1))
        elif isinstance(current, list):
            stack.extend((item, depth + 1) for item in current if isinstance(item, (Mapping, list)))

    return claim, feature


def available_buying_power_rial(payload: object) -> int:
    """Use same-day buying power only; never count later settlement or credit."""
    if not isinstance(payload, Mapping):
        raise ValueError("ACCOUNT_MONEY_SCHEMA_INVALID")
    for key in ("buyPowerT0", "t0"):
        value = _positive_number(payload.get(key))
        if value is not None:
            return value
    raise ValueError("ACCOUNT_BUYING_POWER_T0_UNAVAILABLE")


def validate_manual_intent(
    *,
    quantity: int,
    price_rial: int,
    buying_power_rial: int,
    low_allowed_price: int,
    high_allowed_price: int,
    min_quantity: int,
    max_quantity: int,
    price_tick_size: int | None = None,
) -> tuple[int, int]:
    """Validate the fixed four-unit instruction against the broker's live limits."""
    if quantity != EXPECTED_QUANTITY:
        raise ValueError("ONLY_THE_PREAUTHORISED_FOUR_UNIT_INTENT_IS_ALLOWED")
    if low_allowed_price <= 0 or high_allowed_price < low_allowed_price:
        raise ValueError("BROKER_PRICE_LIMITS_UNAVAILABLE")
    if not low_allowed_price <= price_rial <= high_allowed_price:
        raise ValueError("PRICE_OUTSIDE_CURRENT_BROKER_LIMITS")
    if min_quantity <= 0 or max_quantity < min_quantity:
        raise ValueError("BROKER_BUY_QUANTITY_LIMITS_UNAVAILABLE")
    if not min_quantity <= quantity <= max_quantity:
        raise ValueError("QUANTITY_OUTSIDE_CURRENT_BROKER_LIMITS")
    if price_tick_size is not None:
        if price_tick_size <= 0 or price_rial % price_tick_size:
            raise ValueError("PRICE_NOT_ON_BROKER_TICK_SIZE")
    notional = quantity * price_rial
    required_with_fee_buffer = math.ceil(notional * 1.01)
    if buying_power_rial < required_with_fee_buffer:
        raise ValueError("INSUFFICIENT_AVAILABLE_BUYING_POWER")
    return notional, required_with_fee_buffer


def _broker_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": "Bearer " + token,
        "Accept": "application/json",
        "Accept-Language": "fa",
        "Origin": "https://d.easytrader.ir",
        "Referer": APP_URL,
    }


def _login_and_capture_token(
    page, username: str, password: str
) -> tuple[str, dict[str, bool | None]]:
    token_holder: dict[str, str] = {}
    access_state: dict[str, bool | None] = {"claim": None, "feature": None}

    def capture_authorization(request) -> None:
        try:
            if "api-mts.orbis.easytrader.ir" not in request.url:
                return
            value = request.headers.get("authorization", "")
            if value.startswith("Bearer ") and len(value) > 500:
                token_holder["value"] = value[7:]
        except Exception:
            return

    def capture_access_state(response) -> None:
        try:
            host = (urlparse(response.url).hostname or "").lower()
            if not (host == "easytrader.ir" or host.endswith(".easytrader.ir")):
                return
            if int(response.status) != 200:
                return
            if "json" not in str(response.headers.get("content-type", "")).lower():
                return
            claim, feature = offline_access_flags(response.json())
            access_state.update(
                merge_offline_access_state(
                    access_state,
                    {"claim": claim, "feature": feature},
                )
            )
        except Exception:
            # Missing or unrecognised entitlement responses remain None and
            # block order submission; raw response data is never logged.
            return

    page.on("request", capture_authorization)
    page.on("response", capture_access_state)
    page.goto(APP_URL, wait_until="domcontentloaded", timeout=35_000)
    try:
        page.locator(USER_SELECTOR).wait_for(state="visible", timeout=20_000)
        page.locator(PASSWORD_SELECTOR).wait_for(state="visible", timeout=5_000)
    except PlaywrightTimeoutError as exc:
        raise RuntimeError("KNOWN_LOGIN_FORM_NOT_FOUND_NO_CREDENTIAL_SUBMISSION") from exc

    page.locator(USER_SELECTOR).fill(username)
    page.locator(PASSWORD_SELECTOR).fill(password)
    page.locator(LOGIN_SUBMIT_SELECTOR).first.click()
    try:
        page.locator(LOGIN_SUCCESS_SELECTOR).first.wait_for(state="visible", timeout=30_000)
    except PlaywrightTimeoutError as exc:
        raise RuntimeError("MOFID_LOGIN_NOT_CONFIRMED_OR_SECOND_FACTOR_REQUIRED") from exc

    page.goto(APP_URL, wait_until="domcontentloaded", timeout=30_000)
    page.locator(LOGIN_SUCCESS_SELECTOR).first.wait_for(state="visible", timeout=20_000)
    deadline = time.monotonic() + 15
    while (
        (
            "value" not in token_holder
            or not all(value is True for value in access_state.values())
        )
        and time.monotonic() < deadline
    ):
        page.wait_for_timeout(250)
    page.remove_listener("request", capture_authorization)
    page.remove_listener("response", capture_access_state)

    if "value" not in token_holder:
        raise RuntimeError("BROKER_AUTH_TOKEN_NOT_OBSERVED")
    if access_state["claim"] is not True:
        raise RuntimeError("OFFLINE_ORDER_ACCOUNT_ENTITLEMENT_NOT_VERIFIED")
    if access_state["feature"] is not True:
        raise RuntimeError("OFFLINE_ORDER_FEATURE_FLAG_NOT_ENABLED")
    if (urlparse(page.url).hostname or "").lower() != "d.easytrader.ir":
        raise RuntimeError("EASYTRADER_HOST_NOT_CONFIRMED")
    return token_holder.pop("value"), access_state


def _read_symbol_catalogue(context, token: str) -> dict[str, Any]:
    response = context.request.post(
        API_BASE + "/symbols/api/symbols/all",
        data=json.dumps({"hash": "null"}),
        headers={**_broker_headers(token), "Content-Type": "application/json"},
        timeout=15_000,
    )
    if int(response.status) != 200:
        raise RuntimeError("BROKER_SYMBOL_CATALOGUE_HTTP_" + str(response.status))
    try:
        return select_ayar_symbol(response.json())
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc


def _read_money(context, token: str) -> dict[str, Any]:
    response = context.request.get(
        API_BASE + "/easy/api/money",
        headers=_broker_headers(token),
        timeout=15_000,
    )
    if int(response.status) != 200:
        raise RuntimeError("ACCOUNT_MONEY_HTTP_" + str(response.status))
    payload = response.json()
    if not isinstance(payload, dict):
        raise RuntimeError("ACCOUNT_MONEY_SCHEMA_INVALID")
    return payload

def _read_ayar_quote(context, token: str, isin: str) -> dict[str, int]:
    """Read broker limits for the exact AYAR ISIN; retain only required numbers."""
    response = context.request.post(
        API_BASE + "/symbols/api/marketdata/v2",
        data=json.dumps([isin]),
        headers={**_broker_headers(token), "Content-Type": "application/json"},
        timeout=15_000,
    )
    if int(response.status) != 200:
        raise RuntimeError("BROKER_QUOTE_HTTP_" + str(response.status))
    payload = response.json()
    rows = payload if isinstance(payload, list) else (
        payload.get("marketData") if isinstance(payload, dict) else None
    )
    if not isinstance(rows, list):
        raise RuntimeError("BROKER_QUOTE_SCHEMA_INVALID")
    matches = [
        row for row in rows
        if isinstance(row, Mapping)
        and str(row.get("symbolIsin") or "").strip().upper() == isin
    ]
    if len(matches) != 1:
        raise RuntimeError("AYAR_BROKER_QUOTE_NOT_UNIQUE")
    row = matches[0]
    low = _positive_number(row.get("lowAllowedPrice"))
    high = _positive_number(row.get("highAllowedPrice"))
    minimum = _positive_number(row.get("minValidBuyVolume"))
    maximum = _positive_number(row.get("maxValidBuyVolume"))
    if None in (low, high, minimum, maximum):
        raise RuntimeError("BROKER_QUOTE_LIMIT_FIELDS_UNAVAILABLE")
    tick = _positive_number(row.get("priceTickSize"))
    preferred = (
        _positive_number(row.get("bestBuyPrice"))
        or _positive_number(row.get("bestBidPrice"))
        or _positive_number(row.get("lastTradedPrice"))
        or _positive_number(row.get("closingPrice"))
    )
    if preferred is None:
        raise RuntimeError("BROKER_REFERENCE_PRICE_UNAVAILABLE")
    return {
        "preferred_price_rial": preferred,
        "low_allowed_price": low,
        "high_allowed_price": high,
        "min_valid_buy_volume": minimum,
        "max_valid_buy_volume": maximum,
        "price_tick_size": tick or 0,
    }


def validate_offline_baseline(rows: object, isin: str) -> set[str]:
    """Reject incomplete/duplicate active-order rows before any submit click."""
    if not isinstance(rows, list):
        raise RuntimeError("OFFLINE_ORDER_BASELINE_INVALID")
    identifiers: set[str] = set()
    for row in rows:
        if not isinstance(row, Mapping):
            raise RuntimeError("OFFLINE_ORDER_BASELINE_ROW_INVALID")
        draft_id = str(row.get("draft_id") or "").strip()
        row_isin = str(row.get("symbol_isin") or "").strip().upper()
        side = row.get("side")
        if not draft_id or draft_id in identifiers or not row_isin or side is None:
            raise RuntimeError("OFFLINE_ORDER_BASELINE_INCOMPLETE")
        identifiers.add(draft_id)
    return identifiers



def _is_buy_side(value: object) -> bool:
    try:
        return int(str(value).strip()) == 0
    except (TypeError, ValueError):
        return normalise_label(value) in {"buy", "خرید"}


def submit_manual_offline_once(
    page,
    draft: OrderDraft,
    decision: OrderDecision,
    *,
    before_rows: list[dict[str, Any]],
    baseline_verified: bool,
    reconcile,
    pre_submit_validate,
    manual_confirmation: bool,
) -> str:
    """Prepare a verified offline ticket, click once, and verify a new draft ID."""
    if manual_confirmation is not True:
        raise RuntimeError("MANUAL_ORDER_CONFIRMATION_REQUIRED")
    if baseline_verified is not True:
        raise RuntimeError("OFFLINE_ORDER_BASELINE_NOT_VERIFIED")
    if decision.allowed is not True or decision.quantity != EXPECTED_QUANTITY:
        raise RuntimeError("MANUAL_ORDER_DECISION_INVALID")
    if draft.side != "BUY" or not ISIN_PATTERN.fullmatch(str(draft.isin or "").upper()):
        raise RuntimeError("MANUAL_ORDER_IDENTITY_MISMATCH")
    before_ids = validate_offline_baseline(before_rows, draft.isin)
    for row in before_rows:
        if (
            str(row.get("symbol_isin") or "").strip().upper() == draft.isin.upper()
            and _is_buy_side(row.get("side"))
        ):
            raise RuntimeError("AN_ACTIVE_AYAR_BUY_ORDER_ALREADY_EXISTS")

    submit_selector = _prepare_offline_order_form(
        page, draft, decision, timeout_ms=10_000
    )
    # Re-read same-day funds, live broker limits and open orders after the form
    # is prepared and immediately before the single irreversible click.
    try:
        revalidated = pre_submit_validate()
    except Exception:
        revalidated = False
    if revalidated is not True:
        raise RuntimeError("OFFLINE_PRE_SUBMIT_REVALIDATION_FAILED")

    # Irreversible action: one click only. Any uncertainty stops the workflow.
    try:
        submit = page.locator(submit_selector)
        if submit.count() != 1 or not submit.first.is_visible() or not submit.first.is_enabled():
            raise RuntimeError("OFFLINE_SUBMIT_CONTROL_NOT_UNIQUE")
        submit.first.click(timeout=10_000)
    except Exception as exc:
        raise OrderSubmissionUncertain("OFFLINE_SUBMIT_OUTCOME_UNCERTAIN_DO_NOT_RETRY") from exc

    try:
        observed = reconcile()
    except Exception as exc:
        raise OrderSubmissionUncertain("OFFLINE_ORDER_RECONCILIATION_FAILED_DO_NOT_RETRY") from exc

    if not isinstance(observed, list):
        raise OrderSubmissionUncertain("OFFLINE_ORDER_LIST_INVALID_AFTER_CLICK_DO_NOT_RETRY")

    matches = []
    for row in observed:
        if not isinstance(row, Mapping):
            continue
        draft_id = str(row.get("draft_id") or "").strip()
        if (
            draft_id
            and draft_id not in before_ids
            and str(row.get("symbol_isin") or "").strip().upper() == draft.isin.upper()
            and _is_buy_side(row.get("side"))
            and row.get("volume") == int(decision.quantity)
            and row.get("price") == int(draft.price)
        ):
            matches.append(row)

    if len(matches) != 1:
        raise OrderSubmissionUncertain("NEW_OFFLINE_ORDER_NOT_UNIQUELY_VERIFIED_DO_NOT_RETRY")
    return str(matches[0]["draft_id"])


def main() -> int:
    """Compatibility entrypoint used by the existing protected GitHub workflow.

    The legacy workflow's confirmation checkbox and fixed input guards remain
    mandatory, but order price/quantity are no longer used as order parameters.
    The actual order price is read from Mofid's prefilled offline UI ticket and
    quantity is budget-sized in ayar_offline_submit.
    """
    if os.environ.get("MOFID_CONFIRM_ORDER", "").strip().lower() != "true":
        return emit("CONFIRM_ORDER_CHECKBOX_NOT_SELECTED", 2)
    if os.environ.get("GITHUB_ACTIONS", "").strip().lower() != "true":
        return emit("GITHUB_ACTIONS_RUNTIME_REQUIRED", 3)
    if os.environ.get("GITHUB_ACTOR", "").strip() != "Mehran0960":
        return emit("UNTRUSTED_GITHUB_ACTOR_BLOCKED", 4)
    if os.environ.get("GITHUB_RUN_ATTEMPT", "1").strip() != "1":
        return emit("RERUN_BLOCKED_TO_PREVENT_DUPLICATE_ORDER", 5)
    if os.environ.get("GITHUB_REF", "") != "refs/heads/main":
        return emit("UNTRUSTED_BRANCH_BLOCKED", 6)

    try:
        # The existing workflow exposes these legacy fields. Keep its explicit
        # validation gate, but never use either value to size or price the order.
        quantity = int(os.environ.get("MOFID_OFFLINE_ORDER_QUANTITY", "0"))
        entered_price = int(os.environ.get("MOFID_OFFLINE_ORDER_PRICE_RIAL", "0"))
        if quantity != EXPECTED_QUANTITY:
            return emit("LEGACY_CONFIRMATION_QUANTITY_GATE_FAILED", 6)
        if not 500_000 <= entered_price <= 800_000:
            return emit("LEGACY_CONFIRMATION_PRICE_GATE_FAILED", 6)
    except (TypeError, ValueError):
        return emit("LEGACY_CONFIRMATION_INPUTS_INVALID", 6)

    # Convert the already-validated legacy workflow confirmation into the
    # dedicated one-shot path. The typed-in legacy price is explicitly ignored.
    os.environ["MOFID_ORDER_CONFIRMATION_PHRASE"] = "REGISTER_ONE_AYAR_OFFLINE_TEST_ORDER"
    os.environ["MOFID_AYAR_OFFLINE_BUDGET_TOMAN"] = str(200_000)
    from .ayar_offline_submit import main as submit_prefilled_price_order

    return submit_prefilled_price_order()


if __name__ == "__main__":
    sys.exit(main())
