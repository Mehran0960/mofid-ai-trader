"""Versioned, declarative filters for the Mofid automatic-order engine.

Profiles contain trading rules only. They must never contain credentials,
tokens, browser state, private account payloads, or executable code.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from math import isfinite
import re
from typing import Any, Mapping, Sequence
from zoneinfo import ZoneInfo


PROFILE_SCHEMA_VERSION = 1
ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{10}$")
ALLOWED_MARKET_CLASSES = frozenset({
    "equity", "fixed_income", "extended_fund", "gold_silver",
    "agriculture", "instrument_specific",
})
ALLOWED_METRICS = frozenset({
    "score",
    "daily_change_pct",
    "one_hour_change_pct",
    "two_hour_change_pct",
    "four_hour_change_pct",
    "relative_volume",
    "spread_pct",
    "traded_value_rial",
    "traded_shares",
    "rsi",
    "net_edge_pct",
    "risk_reward",
    "volatility_pct",
})
ALLOWED_OPERATORS = frozenset({"gt", "gte", "lt", "lte", "eq", "between"})
ALLOWED_SIDES = frozenset({"BUY", "SELL"})
ALLOWED_CHANNELS = frozenset({"online", "offline", "auto"})
ALLOWED_PRICE_POLICIES = frozenset({"broker_prefilled", "explicit_limit", "route_aware"})
ALLOWED_SIZING_MODES = frozenset({"fixed_quantity", "cash_budget_toman"})
PROFILE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
TEHRAN = ZoneInfo("Asia/Tehran")


class ProfileValidationError(ValueError):
    """Raised when a filter profile is malformed or unsafe to activate."""


@dataclass(frozen=True)
class NumericCondition:
    metric: str
    operator: str
    value: float | tuple[float, float]


@dataclass(frozen=True)
class SizingPolicy:
    mode: str
    value: int


@dataclass(frozen=True)
class RiskLimits:
    max_order_value_toman: int
    max_orders_per_day: int
    max_open_orders: int
    max_open_orders_per_symbol: int
    cash_reserve_pct: float
    quote_max_age_seconds: int
    fee_buffer_pct: float


@dataclass(frozen=True)
class AutoOrderProfile:
    profile_id: str
    version: int
    name: str
    enabled: bool
    market_classes: tuple[str, ...]
    include_isins: tuple[str, ...]
    exclude_isins: tuple[str, ...]
    sides: tuple[str, ...]
    channel_policy: str
    price_policy: str
    explicit_limit_price_rial: int | None
    sizing: SizingPolicy
    conditions: tuple[NumericCondition, ...]
    risk: RiskLimits


@dataclass(frozen=True)
class CandidateDecision:
    eligible: bool
    reason_codes: tuple[str, ...]


def _integer(value: object, *, field: str, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ProfileValidationError(field + "_INVALID")
    return value


def _number(value: object, *, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProfileValidationError(field + "_INVALID")
    result = float(value)
    if not isfinite(result):
        raise ProfileValidationError(field + "_INVALID")
    return result


def _string_list(
    value: object,
    *,
    field: str,
    allowed: frozenset[str] | None = None,
    isin_list: bool = False,
) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ProfileValidationError(field + "_MUST_BE_LIST")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ProfileValidationError(field + "_ITEM_INVALID")
        allowed_is_upper = bool(allowed) and all(value == value.upper() for value in allowed)
        normalised = item.strip().upper() if isin_list or allowed_is_upper else item.strip().lower()
        if allowed is not None and normalised not in allowed:
            raise ProfileValidationError(field + "_ITEM_UNSUPPORTED")
        if isin_list and not ISIN_RE.fullmatch(normalised):
            raise ProfileValidationError(field + "_ISIN_INVALID")
        if normalised in result:
            raise ProfileValidationError(field + "_DUPLICATE_ITEM")
        result.append(normalised)
    return tuple(result)


def _condition(raw: object, index: int) -> NumericCondition:
    field = f"filters_{index}"
    if not isinstance(raw, Mapping):
        raise ProfileValidationError(field + "_INVALID")
    if set(raw) != {"metric", "operator", "value"}:
        raise ProfileValidationError(field + "_FIELDS_INVALID")
    metric = raw.get("metric")
    operator = raw.get("operator")
    if not isinstance(metric, str) or metric not in ALLOWED_METRICS:
        raise ProfileValidationError(field + "_METRIC_UNSUPPORTED")
    if not isinstance(operator, str) or operator not in ALLOWED_OPERATORS:
        raise ProfileValidationError(field + "_OPERATOR_UNSUPPORTED")
    value = raw.get("value")
    if operator == "between":
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            raise ProfileValidationError(field + "_BETWEEN_REQUIRES_TWO_VALUES")
        low = _number(value[0], field=field + "_LOW")
        high = _number(value[1], field=field + "_HIGH")
        if low > high:
            raise ProfileValidationError(field + "_BETWEEN_RANGE_INVALID")
        parsed: float | tuple[float, float] = (low, high)
    else:
        parsed = _number(value, field=field + "_VALUE")
    return NumericCondition(metric=metric, operator=operator, value=parsed)


def parse_profile_config(
    profile_id: str,
    version: int,
    name: str,
    config: Mapping[str, Any],
    *,
    require_activatable: bool = True,
) -> AutoOrderProfile:
    """Parse the documented schema; unknown keys are rejected, not ignored."""
    if not isinstance(profile_id, str) or not PROFILE_ID_RE.fullmatch(profile_id):
        raise ProfileValidationError("PROFILE_ID_INVALID")
    _integer(version, field="PROFILE_VERSION")
    if not isinstance(name, str) or not 2 <= len(name.strip()) <= 80:
        raise ProfileValidationError("PROFILE_NAME_INVALID")
    if not isinstance(config, Mapping):
        raise ProfileValidationError("PROFILE_CONFIG_INVALID")

    expected = {
        "schema_version", "enabled", "market_classes", "include_isins",
        "exclude_isins", "sides", "channel_policy", "price_policy",
        "explicit_limit_price_rial", "sizing", "filters", "risk",
    }
    if set(config) != expected:
        raise ProfileValidationError("PROFILE_CONFIG_FIELDS_INVALID")
    if config.get("schema_version") != PROFILE_SCHEMA_VERSION:
        raise ProfileValidationError("PROFILE_SCHEMA_VERSION_UNSUPPORTED")
    enabled = config.get("enabled")
    if not isinstance(enabled, bool):
        raise ProfileValidationError("PROFILE_ENABLED_MUST_BE_BOOLEAN")

    market_classes = _string_list(
        config.get("market_classes"),
        field="MARKET_CLASSES",
        allowed=ALLOWED_MARKET_CLASSES,
    )
    include_isins = _string_list(
        config.get("include_isins"), field="INCLUDE_ISINS", isin_list=True
    )
    exclude_isins = _string_list(
        config.get("exclude_isins"), field="EXCLUDE_ISINS", isin_list=True
    )
    if set(include_isins) & set(exclude_isins):
        raise ProfileValidationError("ISIN_ALLOW_BLOCK_CONFLICT")

    sides = _string_list(
        config.get("sides"), field="SIDES",
        allowed=frozenset({"BUY", "SELL"}),
    )
    if not sides:
        raise ProfileValidationError("SIDES_EMPTY")

    channel_policy = config.get("channel_policy")
    if channel_policy not in ALLOWED_CHANNELS:
        raise ProfileValidationError("CHANNEL_POLICY_INVALID")
    price_policy = config.get("price_policy")
    if price_policy not in ALLOWED_PRICE_POLICIES:
        raise ProfileValidationError("PRICE_POLICY_INVALID")

    explicit_limit = config.get("explicit_limit_price_rial")
    if price_policy == "explicit_limit":
        explicit_limit = _integer(explicit_limit, field="EXPLICIT_LIMIT_PRICE_RIAL")
    elif explicit_limit is not None:
        raise ProfileValidationError("BROKER_PREFILLED_PRICE_MUST_NOT_SET_EXPLICIT_PRICE")

    sizing_raw = config.get("sizing")
    if not isinstance(sizing_raw, Mapping) or set(sizing_raw) != {"mode", "value"}:
        raise ProfileValidationError("SIZING_POLICY_INVALID")
    sizing_mode = sizing_raw.get("mode")
    if sizing_mode not in ALLOWED_SIZING_MODES:
        raise ProfileValidationError("SIZING_MODE_INVALID")
    sizing = SizingPolicy(
        mode=str(sizing_mode),
        value=_integer(sizing_raw.get("value"), field="SIZING_VALUE"),
    )

    filters_raw = config.get("filters")
    if not isinstance(filters_raw, list) or len(filters_raw) > 30:
        raise ProfileValidationError("FILTERS_MUST_BE_LIST_MAX_30")
    conditions = tuple(_condition(item, index) for index, item in enumerate(filters_raw))
    if require_activatable and enabled and not conditions:
        raise ProfileValidationError("ENABLED_PROFILE_REQUIRES_AT_LEAST_ONE_FILTER")

    risk_raw = config.get("risk")
    expected_risk = {
        "max_order_value_toman", "max_orders_per_day", "max_open_orders",
        "max_open_orders_per_symbol", "cash_reserve_pct",
        "quote_max_age_seconds", "fee_buffer_pct",
    }
    if not isinstance(risk_raw, Mapping) or set(risk_raw) != expected_risk:
        raise ProfileValidationError("RISK_POLICY_FIELDS_INVALID")
    cash_reserve = _number(risk_raw.get("cash_reserve_pct"), field="CASH_RESERVE_PCT")
    fee_buffer = _number(risk_raw.get("fee_buffer_pct"), field="FEE_BUFFER_PCT")
    if not 0 <= cash_reserve < 95:
        raise ProfileValidationError("CASH_RESERVE_PCT_OUT_OF_RANGE")
    if not 0 <= fee_buffer <= 10:
        raise ProfileValidationError("FEE_BUFFER_PCT_OUT_OF_RANGE")
    risk = RiskLimits(
        max_order_value_toman=_integer(
            risk_raw.get("max_order_value_toman"), field="MAX_ORDER_VALUE_TOMAN"
        ),
        max_orders_per_day=_integer(
            risk_raw.get("max_orders_per_day"), field="MAX_ORDERS_PER_DAY"
        ),
        max_open_orders=_integer(
            risk_raw.get("max_open_orders"), field="MAX_OPEN_ORDERS"
        ),
        max_open_orders_per_symbol=_integer(
            risk_raw.get("max_open_orders_per_symbol"),
            field="MAX_OPEN_ORDERS_PER_SYMBOL",
        ),
        cash_reserve_pct=cash_reserve,
        quote_max_age_seconds=_integer(
            risk_raw.get("quote_max_age_seconds"),
            field="QUOTE_MAX_AGE_SECONDS",
        ),
        fee_buffer_pct=fee_buffer,
    )
    if sizing.mode == "cash_budget_toman" and sizing.value > risk.max_order_value_toman:
        raise ProfileValidationError("SIZING_BUDGET_EXCEEDS_MAX_ORDER_VALUE")

    return AutoOrderProfile(
        profile_id=profile_id,
        version=version,
        name=name.strip(),
        enabled=enabled,
        market_classes=market_classes,
        include_isins=include_isins,
        exclude_isins=exclude_isins,
        sides=sides,
        channel_policy=str(channel_policy),
        price_policy=str(price_policy),
        explicit_limit_price_rial=explicit_limit,
        sizing=sizing,
        conditions=conditions,
        risk=risk,
    )


def _timestamp(value: object) -> datetime | None:
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, str):
        try:
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if result.tzinfo is None or result.utcoffset() is None:
        return None
    return result.astimezone(timezone.utc)


def _condition_matches(condition: NumericCondition, metrics: Mapping[str, Any]) -> bool:
    value = metrics.get(condition.metric)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(float(value)):
        return False
    numeric = float(value)
    expected = condition.value
    if condition.operator == "gt":
        return numeric > float(expected)
    if condition.operator == "gte":
        return numeric >= float(expected)
    if condition.operator == "lt":
        return numeric < float(expected)
    if condition.operator == "lte":
        return numeric <= float(expected)
    if condition.operator == "eq":
        return numeric == float(expected)
    low, high = expected  # type: ignore[misc]
    return float(low) <= numeric <= float(high)


def evaluate_candidate(
    profile: AutoOrderProfile,
    candidate: Mapping[str, Any],
    *,
    now: datetime | None = None,
) -> CandidateDecision:
    """Evaluate every configured condition (AND semantics); missing data fails closed."""
    reasons: list[str] = []
    if not profile.enabled:
        reasons.append("PROFILE_DISABLED")
    if not profile.conditions:
        reasons.append("PROFILE_HAS_NO_FILTERS")

    isin = str(candidate.get("isin") or "").strip().upper()
    symbol = str(candidate.get("symbol") or "").strip()
    market_class = str(candidate.get("market_class") or "").strip().lower()
    if not symbol:
        reasons.append("CANDIDATE_SYMBOL_MISSING")
    if not ISIN_RE.fullmatch(isin):
        reasons.append("CANDIDATE_ISIN_INVALID")
    if market_class not in ALLOWED_MARKET_CLASSES:
        reasons.append("CANDIDATE_MARKET_CLASS_UNKNOWN")
    if profile.market_classes and market_class not in profile.market_classes:
        reasons.append("MARKET_CLASS_NOT_ALLOWED")
    if profile.include_isins and isin not in profile.include_isins:
        reasons.append("ISIN_NOT_IN_ALLOWLIST")
    if isin in profile.exclude_isins:
        reasons.append("ISIN_BLOCKLISTED")

    observed_at = _timestamp(candidate.get("observed_at"))
    current = now or datetime.now(timezone.utc)
    offline_reference = (
        candidate.get("offline_reference_eligible") is True
        and candidate.get("candidate_market_state") == "CLOSED"
        and candidate.get("candidate_channel_hint") == "offline"
    )
    if current.tzinfo is None or current.utcoffset() is None:
        reasons.append("CURRENT_TIME_MUST_BE_TIMEZONE_AWARE")
    elif observed_at is None:
        reasons.append("CANDIDATE_TIMESTAMP_INVALID")
    else:
        age = (current.astimezone(timezone.utc) - observed_at).total_seconds()
        if age < 0:
            reasons.append("CANDIDATE_TIMESTAMP_IN_FUTURE")
        elif offline_reference:
            raw_trade_date = candidate.get("market_trade_date")
            try:
                market_trade_date = int(str(raw_trade_date).strip())
            except (TypeError, ValueError, OverflowError):
                market_trade_date = None
            current_trade_date = int(current.astimezone(TEHRAN).strftime("%Y%m%d"))
            observed_trade_date = int(observed_at.astimezone(TEHRAN).strftime("%Y%m%d"))
            if (
                market_trade_date is None
                or market_trade_date != observed_trade_date
                or market_trade_date > current_trade_date
            ):
                reasons.append("OFFLINE_REFERENCE_TRADE_DATE_MISMATCH")
            # No wall-clock TTL for the last completed session. The scanner
            # marks this reference eligible only while the market is closed;
            # opening a new session switches the engine to fresh online data.
        elif age > profile.risk.quote_max_age_seconds:
            reasons.append("CANDIDATE_DATA_STALE")

    metrics = candidate.get("metrics")
    if not isinstance(metrics, Mapping):
        reasons.append("CANDIDATE_METRICS_MISSING")
    else:
        for index, condition in enumerate(profile.conditions):
            if not _condition_matches(condition, metrics):
                reasons.append(f"FILTER_{index}_{condition.metric.upper()}_NOT_MET")

    return CandidateDecision(
        eligible=not reasons,
        reason_codes=tuple(dict.fromkeys(reasons)),
    )
