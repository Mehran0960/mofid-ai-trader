"""Exact-name routing from TSETMC smart-money symbols to Mofid ISINs.

No fuzzy matching is allowed. A symbol is order-routable only when one unique,
active EasyTrader catalogue entry matches the TSETMC ticker after conservative
Persian text normalisation. Ambiguous or unverified entries are blocked.
"""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from typing import Mapping, Sequence


_ZERO_WIDTH = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")
_PUNCTUATION = re.compile(r"[^\w]+", flags=re.UNICODE)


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
