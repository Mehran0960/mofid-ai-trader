"""One-shot AYAR offline BUY registration using Mofid's prefilled ticket price.

This action creates exactly one broker offline order after an explicit,
workflow-dispatch confirmation. It does not choose or overwrite the price:
the broker-populated visible price field is read and retained. The workflow
has no schedule, blocks reruns, checks T+0 cash and duplicate orders, and
reconciles one new broker order ID after a single final click. It never retries
an uncertain submission and deliberately does not cancel the order.
"""
from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from playwright.sync_api import sync_playwright

from .ayar_offline_draft import MAX_BUDGET_TOMAN, _read_ayar_order_constraints, size_ayar_draft
from .manual_offline_order import (
    _is_buy_side,
    _login_and_capture_token,
    _read_money,
    _read_symbol_catalogue,
    available_buying_power_rial,
    validate_offline_baseline,
)
from .offline_order_probe import read_active_offline_order_rows
from .order_execution import OrderSubmissionUncertain
from .order_form_probe import PRICE_INPUT, QUANTITY_INPUT
from .ui_offline_order_submission import (
    _parse_ui_positive_integer,
    fill_offline_quantity_without_price_change,
    open_offline_order_form_with_prefilled_price,
)

EXPECTED_CONFIRMATION = "REGISTER_ONE_AYAR_OFFLINE_TEST_ORDER"


@dataclass(frozen=True)
class AyarOfflineSubmissionResult:
    draft_id: str
    price_rial: int
    quantity: int
    notional_rial: int
    required_cash_rial: int


def _has_active_ayar_buy(rows: object, isin: str) -> bool:
    if not isinstance(rows, list):
        raise RuntimeError("OFFLINE_ORDER_BASELINE_INVALID")
    for row in rows:
        if not isinstance(row, Mapping):
            raise RuntimeError("OFFLINE_ORDER_BASELINE_ROW_INVALID")
        if (
            str(row.get("symbol_isin") or "").strip().upper() == isin.upper()
            and _is_buy_side(row.get("side"))
        ):
            return True
    return False


def submit_ayar_offline_order_once(
    page, *, isin: str, symbol_name: str, budget_toman: int,
    buying_power_rial: int, constraints: Mapping[str, int | None],
    before_rows: list[dict[str, Any]],
    pre_submit_validate: Callable[[int, int, int], bool],
    reconcile: Callable[[], list[dict]],
) -> AyarOfflineSubmissionResult:
    """Retired one-off submitter; this path cannot click or register an order."""
    from .order_execution import LiveTradingDisabled
    raise LiveTradingDisabled(
        "LEGACY_AYAR_OFFLINE_SUBMIT_DISABLED_USE_UNIFIED_ORDER_ENGINE"
    )


def emit(code: str, exit_code: int = 0, *, submit_attempted: bool = False) -> int:
    print("RESULT=" + code)
    print("FINAL_SUBMIT_CLICKED=" + str(submit_attempted).lower())
    if code == "BROKER_OFFLINE_ORDER_VERIFIED":
        print("BROKER_ORDER_CREATED=true")
    elif submit_attempted:
        print("BROKER_ORDER_CREATED=unknown")
    else:
        print("BROKER_ORDER_CREATED=false")
    print("PRIVATE_VALUES_LOGGED=false")
    return exit_code


def main() -> int:
    """Retired production entrypoint. The old submit workflow is disabled."""
    return emit("LEGACY_AYAR_OFFLINE_SUBMIT_DISABLED", 3)




if __name__ == "__main__":
    sys.exit(main())
