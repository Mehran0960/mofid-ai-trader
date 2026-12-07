"""Read-only, visible-UI order-book inspection for EasyTrader.

The inspector navigates only to an order-list view. It never clicks create,
modify, cancel, buy, sell or final-submit controls. A row is actionable for
reconciliation only when the table schema, order identity and status are
unambiguous; unknown rows fail closed.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Mapping, Sequence

from .market_routing import build_easytrader_symbol_index, normalise_ticker_name


ORDER_NAV_TERMS = ("سفارش", "order")
ORDER_NAV_EXCLUSIONS = ("خرید", "فروش", "ثبت", "ارسال", "buy", "sell", "submit")
HEADER_PATTERNS = {
    "order_id": (
        r"شناسه.*سفارش", r"شماره.*سفارش", r"کد.*سفارش",
        r"order\s*id", r"order\s*no",
    ),
    "symbol": (r"^نماد$", r"نام\s*نماد", r"symbol", r"ticker"),
    "side": (r"سمت", r"نوع\s*سفارش", r"خرید\s*[/／-]?\s*فروش", r"side"),
    "status": (r"وضعیت", r"status", r"state"),
    "quantity": (r"تعداد", r"حجم\s*(?:درخواستی|سفارش)?", r"quantity", r"qty"),
    "price": (r"قیمت", r"price"),
    "filled_quantity": (
        r"تعداد\s*(?:انجام\s*شده|معامله\s*شده)",
        r"حجم\s*(?:انجام\s*شده|معامله\s*شده)",
        r"filled\s*(?:quantity|qty)",
    ),
}
PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


class OrderBookInspectionError(RuntimeError):
    """The visible order list could not be inspected with sufficient certainty."""


def normalise_label(value: object) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).translate(PERSIAN_DIGITS)
    text = (
        text.replace("ي", "ی")
        .replace("ك", "ک")
        .replace("\u200c", " ")
        .replace("\u200f", "")
    )
    text = re.sub(r"[\u064b-\u065f\u0670]", "", text)
    return re.sub(r"\s+", " ", text).strip().casefold()


def parse_number(value: object) -> int | None:
    text = normalise_label(value)
    digits = re.sub(r"[^0-9]", "", text)
    if not digits:
        return None
    try:
        return int(digits)
    except ValueError:
        return None


def classify_order_status(value: object) -> str:
    """Return OPEN, TERMINAL or UNKNOWN. Partial execution remains OPEN."""
    status = normalise_label(value)
    if not status:
        return "UNKNOWN"
    if any(token in status for token in (
        "بخشی", "جزئی", "partial", "partially",
        "در انتظار", "در صف", "در جریان", "فعال", "معتبر", "ثبت شده",
        "ارسال شده", "در حال اجرا", "در حال انجام", "open", "pending",
        "active", "working", "new", "queued",
    )):
        return "OPEN"
    if any(token in status for token in (
        "لغو", "باطل", "رد شده", "رد سفارش", "منقضی",
        "انجام کامل", "انجام شده", "تکمیل شده", "filled",
        "cancel", "reject", "expired", "executed", "complete", "completed",
    )):
        return "TERMINAL"
    return "UNKNOWN"


def _column_map(headers: Sequence[object]) -> dict[str, int]:
    labels = [normalise_label(value) for value in headers]
    result: dict[str, int] = {}
    filled_quantity_columns = {
        index for index, label in enumerate(labels)
        if any(
            re.search(pattern, label, flags=re.IGNORECASE)
            for pattern in HEADER_PATTERNS["filled_quantity"]
        )
    }
    for field, patterns in HEADER_PATTERNS.items():
        matches = [
            index for index, label in enumerate(labels)
            if any(re.search(pattern, label, flags=re.IGNORECASE) for pattern in patterns)
        ]
        if field == "quantity":
            matches = [index for index in matches if index not in filled_quantity_columns]
        if len(matches) == 1:
            result[field] = matches[0]
    return result


def map_order_rows(
    headers: Sequence[object],
    rows: Sequence[Sequence[object]],
    catalogue: Sequence[Mapping[str, object]],
) -> dict:
    """Map table rows to sanitized order records without logging private values."""
    columns = _column_map(headers)
    required = {"order_id", "symbol", "side", "status", "quantity", "price"}
    missing = sorted(required - set(columns))
    if missing:
        return {
            "status": "ORDER_BOOK_SCHEMA_UNVERIFIED",
            "missing_columns": missing,
            "rows": [],
            "open_count": 0,
            "terminal_count": 0,
            "unknown_count": 0,
        }

    index = build_easytrader_symbol_index(catalogue)
    output: list[dict] = []
    seen_ids: set[str] = set()
    open_count = terminal_count = unknown_count = 0

    for source in rows:
        values = list(source) if isinstance(source, (list, tuple)) else []
        if not values or not any(str(value or "").strip() for value in values):
            continue

        def cell(field: str) -> str:
            position = columns.get(field)
            return str(values[position] if position is not None and position < len(values) else "").strip()

        order_id = normalise_label(cell("order_id"))
        symbol = cell("symbol")
        side_text = normalise_label(cell("side"))
        status_text = cell("status")
        quantity = parse_number(cell("quantity"))
        price = parse_number(cell("price"))
        if (
            not order_id or order_id in seen_ids or not symbol
            or quantity is None or quantity <= 0 or price is None or price <= 0
        ):
            unknown_count += 1
            continue
        seen_ids.add(order_id)

        has_buy = any(token in side_text for token in ("خرید", "buy"))
        has_sell = any(token in side_text for token in ("فروش", "sell"))
        if has_buy and not has_sell:
            side = "BUY"
        elif has_sell and not has_buy:
            side = "SELL"
        else:
            side = "UNKNOWN"

        state = classify_order_status(status_text)
        candidates = index.get(normalise_ticker_name(symbol), [])
        active = [item for item in candidates if item["is_active"]]
        isin = active[0]["isin"] if len(candidates) == 1 and len(active) == 1 else None
        filled = parse_number(cell("filled_quantity")) if "filled_quantity" in columns else None
        output.append({
            "order_id": order_id,
            "symbol": symbol,
            "isin": isin,
            "side": side,
            "status": status_text,
            "state": state,
            "quantity": quantity,
            "price": price,
            "filled_quantity": filled,
        })
        if state == "OPEN":
            open_count += 1
        elif state == "TERMINAL":
            terminal_count += 1
        if state == "UNKNOWN" or side == "UNKNOWN" or isin is None:
            unknown_count += 1

    overall = (
        "ORDER_BOOK_READY"
        if not missing and unknown_count == 0
        else "ORDER_BOOK_UNCERTAIN"
    )
    return {
        "status": overall,
        "missing_columns": missing,
        "rows": output,
        "open_count": open_count,
        "terminal_count": terminal_count,
        "unknown_count": unknown_count,
    }


def _visible_order_navigation(page) -> int:
    """Find a unique visible order-list navigation item, excluding ticket actions."""
    candidates = page.locator("a, button, [role='tab'], [role='menuitem'], li[data-cy]")
    found: list[int] = []
    for index in range(candidates.count()):
        item = candidates.nth(index)
        try:
            if not item.is_visible() or not item.is_enabled():
                continue
            label = normalise_label(
                item.inner_text(timeout=800)
                or item.get_attribute("aria-label")
                or item.get_attribute("title")
                or item.get_attribute("data-cy")
                or ""
            )
        except Exception:
            continue
        if not any(term in label for term in ORDER_NAV_TERMS):
            continue
        if any(exclusion in label for exclusion in ORDER_NAV_EXCLUSIONS):
            continue
        if label in ("سفارش", "order"):
            found.append(index)
        elif any(token in label for token in (
            "سفارشات", "سفارش ها", "سفارش‌های", "سفارشهای",
            "لیست سفارش", "مدیریت سفارش", "order list", "orders",
        )):
            found.append(index)

    if len(found) != 1:
        raise OrderBookInspectionError(
            "ORDER_NAV_AMBIGUOUS" if found else "ORDER_NAV_NOT_FOUND"
        )
    return found[0]


def inspect_visible_order_book(
    page,
    catalogue: Sequence[Mapping[str, object]],
    *,
    timeout_ms: int = 8_000,
) -> dict:
    """Open and parse a visible order list; never performs any order action."""
    host = str(getattr(page, "url", "")).split("/", 3)
    if len(host) < 3 or host[2].lower() != "d.easytrader.ir":
        raise OrderBookInspectionError("UNEXPECTED_EASYTRADER_HOST")

    nav_index = _visible_order_navigation(page)
    page.locator(
        "a, button, [role='tab'], [role='menuitem'], li[data-cy]"
    ).nth(nav_index).click(timeout=timeout_ms)
    page.wait_for_timeout(500)

    tables = page.locator("table, [role='grid'], .ag-root").evaluate_all(
        """allRoots => {
          const visible = root => {
            const rect = root.getBoundingClientRect();
            const style = getComputedStyle(root);
            return rect.width > 0 && rect.height > 0 &&
              style.display !== "none" && style.visibility !== "hidden";
          };
          const visibleTables = allRoots.filter(root =>
            root.tagName.toLowerCase() === "table" && visible(root)
          );
          const visibleGrids = allRoots.filter(root =>
            root.tagName.toLowerCase() !== "table" && visible(root)
          );
          const roots = visibleTables.length ? visibleTables : visibleGrids;
          return roots.map(root => {
            const headerNodes = root.querySelectorAll("thead th").length
              ? [...root.querySelectorAll("thead th")]
              : root.querySelectorAll('[role="columnheader"]').length
                ? [...root.querySelectorAll('[role="columnheader"]')]
                : [...root.querySelectorAll(".ag-header-cell-text")];
            const headers = headerNodes.map(node =>
              (node.innerText || node.textContent || "").replace(/\\s+/g," ").trim()
            );
            let rowNodes = [...root.querySelectorAll("tbody tr")];
            if (!rowNodes.length) {
              rowNodes = [...root.querySelectorAll(".ag-center-cols-container .ag-row")];
            }
            if (!rowNodes.length) {
              rowNodes = [...root.querySelectorAll('[role="row"]')]
                .filter(row => !row.querySelector('[role="columnheader"]'));
            }
            const rows = rowNodes.map(row => {
              const cells = row.querySelectorAll("td").length
                ? [...row.querySelectorAll("td")]
                : row.querySelectorAll('[role="gridcell"]').length
                  ? [...row.querySelectorAll('[role="gridcell"]')]
                  : [...row.querySelectorAll(".ag-cell")];
              return cells.map(cell =>
                (cell.innerText || cell.textContent || "").replace(/\\s+/g," ").trim()
              );
            });
            return {headers, rows};
          });
        }
        """
    )
    usable = [
        item for item in tables
        if isinstance(item, dict) and isinstance(item.get("headers"), list)
        and item.get("headers")
    ]
    if len(usable) != 1:
        raise OrderBookInspectionError("ORDER_BOOK_TABLE_AMBIGUOUS_OR_MISSING")
    result = map_order_rows(
        usable[0]["headers"],
        usable[0].get("rows", []),
        catalogue,
    )
    if result["status"] != "ORDER_BOOK_READY":
        raise OrderBookInspectionError(result["status"])
    return result
