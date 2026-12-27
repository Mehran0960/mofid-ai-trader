"""Exact-name routing from TSETMC smart-money symbols to Mofid ISINs.

No fuzzy matching is allowed. A symbol is order-routable only when one unique,
active EasyTrader catalogue entry matches the TSETMC ticker after conservative
Persian text normalisation. Ambiguous or unverified entries are blocked.
"""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from datetime import datetime
from typing import Mapping, Sequence
from zoneinfo import ZoneInfo


_ZERO_WIDTH = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")
_PUNCTUATION = re.compile(r"[^\w]+", flags=re.UNICODE)


TEHRAN_TZ = ZoneInfo("Asia/Tehran")


def normalise_ticker_name(value: object) -> str:
    text = str(value or "")
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("ي", "ی").replace("ك", "ک").replace("ۀ", "ه")
    text = _ZERO_WIDTH.sub("", text)
    text = re.sub(r"[\u064b-\u065f\u0670]", "", text)
    text = _PUNCTUATION.sub("", text)
    return text.casefold()


def build_easytrader_symbol_index(
    catalogue: Sequence[Mapping[str, object]],
) -> dict[str, list[dict]]:
    """Index catalogue entries by exact normalized symbol name."""
    index: dict[str, list[dict]] = defaultdict(list)
    for source in catalogue:
        name = str(source.get("name") or source.get("symbolName") or "").strip()
        isin = str(source.get("isin") or source.get("symbolIsin") or "").strip()
        key = normalise_ticker_name(name)
        if not key or not isin:
            continue
        index[key].append({
            "name": name,
            "isin": isin,
            "is_active": source.get("isActive", source.get("is_active")) is True,
            "market_class": source.get("market_class"),
        })
    return dict(index)



NATIVE_QUOTE_CLASS_LIMITS = {
    "equity": 130,
    "gold_silver": 60,
    "fixed_income": 80,
    "agriculture": 20,
    "instrument_specific": 10,
}


def _rotating_class_window(rows: Sequence[dict], cap: int, rotation_slot: int) -> list[dict]:
    """Return one deterministic, non-repeating class window for this rotation slot."""
    if cap <= 0 or not rows:
        return []
    if len(rows) <= cap:
        return list(rows)
    start = (rotation_slot * cap) % len(rows)
    return [rows[(start + offset) % len(rows)] for offset in range(cap)]


def select_broker_native_quote_universe(
    catalogue: Sequence[Mapping[str, object]],
    *,
    limit: int = 300,
    class_limits: Mapping[str, int] | None = None,
    rotation_slot: int = 0,
) -> list[dict]:
    """Select active Mofid symbols for quote capture without a TSETMC crosswalk.

    This fallback is for read-only price collection only. Its output has no
    TSETMC code or event time and is never evidence for smart-money joins,
    historical crosswalks, or order eligibility.
    """
    if limit < 1 or limit > 1000:
        raise ValueError("limit must be between 1 and 1000")
    if not isinstance(rotation_slot, int) or rotation_slot < 0:
        raise ValueError("rotation_slot must be a non-negative integer")
    caps = dict(class_limits or NATIVE_QUOTE_CLASS_LIMITS)
    if any(not isinstance(value, int) or value < 0 for value in caps.values()):
        raise ValueError("class limits must be non-negative integers")

    by_class: dict[str, list[dict]] = defaultdict(list)
    seen_isins: set[str] = set()
    for source in catalogue:
        if not isinstance(source, Mapping):
            continue
        if source.get("is_active", source.get("isActive")) is not True:
            continue
        isin = str(source.get("isin") or source.get("symbolIsin") or "").strip()
        name = str(source.get("name") or source.get("symbolName") or "").strip()
        if not isin or not name or isin in seen_isins:
            continue
        market_class = str(source.get("market_class") or "instrument_specific").strip()[:40]
        # Cash-market signal collection must never absorb derivatives/options.
        if market_class == "option":
            continue
        by_class[market_class].append({
            "isin": isin,
            "name": name,
            "symbol": name,
            "market_class": market_class,
            "is_active": True,
            "tsetmc_ins_code": None,
            "tsetmc_event_date": None,
            "tsetmc_event_time": None,
            "market_watch_age_seconds": None,
        })
        seen_isins.add(isin)

    for rows in by_class.values():
        rows.sort(key=lambda item: (normalise_ticker_name(item["name"]), item["isin"]))

    selected: list[dict] = []
    selected_isins: set[str] = set()
    for market_class, cap in caps.items():
        class_window = _rotating_class_window(
            by_class.get(market_class, []), cap, rotation_slot
        )
        for item in class_window:
            if item["isin"] not in selected_isins and len(selected) < limit:
                selected.append(item)
                selected_isins.add(item["isin"])
        if len(selected) >= limit:
            break

    if len(selected) < limit:
        remainder = [
            item
            for rows in by_class.values()
            for item in rows
            if item["isin"] not in selected_isins
        ]
        remainder.sort(key=lambda item: (
            item["market_class"],
            normalise_ticker_name(item["name"]),
            item["isin"],
        ))
        selected.extend(remainder[:limit - len(selected)])

    return selected

def map_smart_money_observations(
    observations: Sequence[Mapping[str, object]],
    catalogue: Sequence[Mapping[str, object]],
) -> list[dict]:
    """Attach broker ISIN only for unique active exact matches."""
    index = build_easytrader_symbol_index(catalogue)
    result: list[dict] = []
    for source in observations:
        row = dict(source)
        ticker = str(source.get("symbol") or source.get("lva") or "").strip()
        candidates = index.get(normalise_ticker_name(ticker), [])
        active = [item for item in candidates if item["is_active"]]
        row["broker_isin"] = None
        row["broker_symbol_name"] = None
        if not candidates:
            row["broker_mapping_status"] = "NO_EXACT_MATCH"
        elif len(active) > 1:
            row["broker_mapping_status"] = "AMBIGUOUS_ACTIVE_MATCH"
        elif len(active) == 1 and len(candidates) == 1:
            row["broker_mapping_status"] = "EXACT_ACTIVE_MATCH"
            row["broker_isin"] = active[0]["isin"]
            row["broker_symbol_name"] = active[0]["name"]
        elif len(active) == 1 and len(candidates) > 1:
            # Even one active item is not enough if duplicate catalogue names
            # exist: stale/inactive duplicates may collide after normalisation.
            row["broker_mapping_status"] = "AMBIGUOUS_CATALOGUE_NAME"
        else:
            row["broker_mapping_status"] = "MATCH_NOT_ACTIVE"
        result.append(row)
    return result


def map_tsetmc_universe_to_broker(
    market_rows: Sequence[Mapping[str, object]],
    catalogue: Sequence[Mapping[str, object]],
    *,
    limit: int = 500,
    now: datetime | None = None,
    max_age_seconds: int = 240,
    class_limits: Mapping[str, int] | None = None,
    rotation_slot: int = 0,
) -> list[dict]:
    """Crosswalk liquid TSETMC rows to unique active Mofid ISINs by exact ticker.

    The TSETMC instrument code is retained only when the matching broker ticker
    is unique. Fuzzy matches and duplicate/ambiguous names are discarded.
    Results are ordered by current turnover, highest first.
    """
    if limit < 1 or limit > 1000:
        raise ValueError("limit must be between 1 and 1000")
    if max_age_seconds < 1 or max_age_seconds > 3600:
        raise ValueError("max_age_seconds must be between 1 and 3600")
    if not isinstance(rotation_slot, int) or rotation_slot < 0:
        raise ValueError("rotation_slot must be a non-negative integer")
    caps = dict(class_limits or NATIVE_QUOTE_CLASS_LIMITS)
    if any(not isinstance(value, int) or value < 0 for value in caps.values()):
        raise ValueError("class limits must be non-negative integers")
    current = None
    if now is not None:
        if now.tzinfo is None:
            current = now.replace(tzinfo=TEHRAN_TZ)
        else:
            current = now.astimezone(TEHRAN_TZ)

    broker_index = build_easytrader_symbol_index(catalogue)
    candidates: list[dict] = []
    seen_isin: set[str] = set()
    seen_codes: set[str] = set()

    for source in market_rows:
        if not isinstance(source, Mapping):
            continue
        ticker = str(
            source.get("symbol") or source.get("lVal18AFC") or source.get("lva") or ""
        ).strip()
        code = str(source.get("ins_code") or source.get("insCode") or "").strip()
        if not ticker or not re.fullmatch("[0-9]{5,24}", code):
            continue
        event_date = str(source.get("dEven") or source.get("trade_date") or "").strip()
        event_time = str(source.get("hEven") or source.get("last_update") or "").strip()
        event_age = None
        if current is not None:
            if not re.fullmatch("[0-9]{8}", event_date) or not re.fullmatch("[0-9]{1,6}", event_time):
                continue
            try:
                date_part = datetime.strptime(event_date, "%Y%m%d").date()
                time_text = event_time.zfill(6)
                hour, minute, second = int(time_text[:2]), int(time_text[2:4]), int(time_text[4:6])
                if hour > 23 or minute > 59 or second > 59:
                    continue
                event_dt = datetime(
                    date_part.year, date_part.month, date_part.day,
                    hour, minute, second, tzinfo=TEHRAN_TZ,
                )
                event_age = (current - event_dt).total_seconds()
            except (TypeError, ValueError, OverflowError):
                continue
            if date_part != current.date() or event_age < -60 or event_age > max_age_seconds:
                continue
        key = normalise_ticker_name(ticker)
        matches = broker_index.get(key, [])
        active = [item for item in matches if item["is_active"]]
        # Exactly one catalogue record must exist, and it must be active.
        if len(matches) != 1 or len(active) != 1:
            continue
        item = active[0]
        # A unique ISIN does not make an option eligible for cash-market routing.
        if item.get("market_class") == "option":
            continue
        isin = item["isin"]
        if isin in seen_isin or code in seen_codes:
            continue
        try:
            turnover = float(
                source.get("traded_value")
                or source.get("qTotCap")
                or source.get("qtc")
                or 0
            )
        except (TypeError, ValueError, OverflowError):
            turnover = 0.0
        if turnover <= 0:
            continue
        candidates.append({
            "isin": isin,
            "name": item["name"],
            "symbol": ticker,
            "tsetmc_ins_code": code,
            "market_class": item.get("market_class") or "instrument_specific",
            "is_active": True,
            "traded_value_rial": int(turnover),
            "tsetmc_event_date": int(event_date) if event_date.isdigit() else None,
            "tsetmc_event_time": int(event_time) if event_time.isdigit() else None,
            "market_watch_age_seconds": round(event_age) if event_age is not None else None,
        })
        seen_isin.add(isin)
        seen_codes.add(code)

    candidates.sort(key=lambda row: (-row["traded_value_rial"], row["symbol"]))

    # Small caller-supplied limits keep the legacy global-turnover semantics;
    # production uses the full 300-slot budget, split across asset classes.
    if limit < sum(caps.values()):
        return candidates[:limit]

    by_class: dict[str, list[dict]] = defaultdict(list)
    for row in candidates:
        by_class[str(row.get("market_class") or "instrument_specific")].append(row)

    selected: list[dict] = []
    selected_codes: set[str] = set()
    for market_class, cap in caps.items():
        window = _rotating_class_window(by_class.get(market_class, []), cap, rotation_slot)
        for row in window:
            if row["tsetmc_ins_code"] not in selected_codes and len(selected) < limit:
                selected.append(row)
                selected_codes.add(row["tsetmc_ins_code"])

    # Fill unused class capacity from the remaining freshest, highest-turnover
    # instruments without letting a large class displace the initial quotas.
    if len(selected) < limit:
        for row in candidates:
            code = row["tsetmc_ins_code"]
            if code not in selected_codes:
                selected.append(row)
                selected_codes.add(code)
                if len(selected) >= limit:
                    break

    selected.sort(key=lambda row: (-row["traded_value_rial"], row["symbol"]))
    return selected[:limit]
