"""Cross-market lead/lag research primitives for Tehran-listed assets.

Inputs must be aligned to the last public global close available before the
relevant Tehran decision time. This module estimates relationships; it does
not turn correlation into a guaranteed forecast or place broker orders.
"""
from __future__ import annotations

from math import isfinite, sqrt
from statistics import mean
from typing import Sequence


GLOBAL_SERIES = {
    "gold_usd": "GC=F",
    "silver_usd": "SI=F",
    "wti_crude": "CL=F",
    "brent_crude": "BZ=F",
    "copper": "HG=F",
    "aluminum": "ALI=F",
    "wheat": "ZW=F",
    "corn": "ZC=F",
    "soybeans": "ZS=F",
    "sugar": "SB=F",
    "cotton": "CT=F",
    "coffee": "KC=F",
    "usd_index": "DX-Y.NYB",
    "us_2y_yield_proxy": "^IRX",
    "us_5y_yield_proxy": "^FVX",
    "us_10y_yield_proxy": "^TNX",
    "us_equity_index": "^GSPC",
    "us_technology_index": "^IXIC",
    "semiconductor_index": "^SOX",
    "volatility_index": "^VIX",
    "eur_usd": "EURUSD=X",
    "usd_jpy": "USDJPY=X",
    "usd_cny": "USDCNY=X",
}


# Starting driver hypotheses only. Issuer-level exposures must be estimated.
SECTOR_DRIVER_HYPOTHESES = {
    "gold_fund": ("gold_usd", "usd_irr", "local_gold_premium", "fund_nav_discount"),
    "silver_fund": ("silver_usd", "usd_irr", "local_silver_premium", "fund_nav_discount"),
    "petrochemical": ("brent_crude", "natural_gas", "usd_irr", "domestic_feedstock_policy"),
    "refinery": ("brent_crude", "crack_spread", "usd_irr", "domestic_pricing_policy"),
    "copper_mining": ("copper", "usd_irr", "energy_cost", "export_policy"),
    "steel_mining": ("steel", "iron_ore", "usd_irr", "energy_cost", "export_policy"),
    "basic_metals": ("aluminum", "copper", "usd_irr", "energy_cost"),
    "agriculture_exporter": ("wheat", "corn", "soybeans", "usd_irr", "export_policy"),
    "food_processor": ("wheat", "corn", "soybeans", "sugar", "usd_irr", "price_controls"),
    "automotive": ("usd_irr", "steel", "copper", "polymer", "regulated_sale_price"),
    "pharmaceutical": ("usd_irr", "imported_api_cost", "regulated_drug_price", "insurance_receivables"),
    "cement": ("gas_tariff", "electricity_tariff", "domestic_construction_demand", "export_policy"),
    "banks": ("iran_yield_curve", "usd_irr", "credit_growth", "regulatory_policy"),
    "fixed_income_fund": ("iran_yield_curve", "duration", "credit_spread", "cash_distribution"),
    "real_estate_fund": ("iran_yield_curve", "construction_cost", "rental_yield", "occupancy"),
    "technology": ("usd_irr", "imported_hardware_cost", "domestic_demand", "iran_yield_curve"),
    "shipping": ("baltic_freight", "bunker_fuel", "usd_irr", "trade_restrictions"),
}


def _finite_pairs(
    driver_returns: Sequence[float],
    target_returns: Sequence[float],
    lag: int,
) -> list[tuple[float, float]]:
    if isinstance(lag, bool) or not isinstance(lag, int) or lag < 0:
        raise ValueError("lag must be a non-negative integer")
    if len(driver_returns) != len(target_returns):
        raise ValueError("driver and target returns must be session-aligned")
    pairs = []
    for target_index in range(lag, len(target_returns)):
        x = driver_returns[target_index - lag]
        y = target_returns[target_index]
        if (
            isinstance(x, (int, float)) and not isinstance(x, bool)
            and isinstance(y, (int, float)) and not isinstance(y, bool)
            and isfinite(float(x)) and isfinite(float(y))
        ):
            pairs.append((float(x), float(y)))
    return pairs


def estimate_lagged_relationship(
    driver_returns: Sequence[float],
    target_returns: Sequence[float],
    *,
    lag_sessions: int = 1,
    min_observations: int = 60,
) -> dict:
    """Estimate target-return beta/correlation to a prior aligned driver close."""
    if min_observations < 20:
        raise ValueError("min_observations must be at least 20")
    pairs = _finite_pairs(driver_returns, target_returns, lag_sessions)
    if len(pairs) < min_observations:
        return {
            "status": "INSUFFICIENT_HISTORY",
            "lag_sessions": lag_sessions,
            "observations": len(pairs),
            "correlation": None,
            "beta": None,
        }
    xs = [pair[0] for pair in pairs]
    ys = [pair[1] for pair in pairs]
    xbar, ybar = mean(xs), mean(ys)
    x_var = sum((value - xbar) ** 2 for value in xs)
    y_var = sum((value - ybar) ** 2 for value in ys)
    if x_var <= 0 or y_var <= 0:
        return {
            "status": "ZERO_VARIANCE",
            "lag_sessions": lag_sessions,
            "observations": len(pairs),
            "correlation": None,
            "beta": None,
        }
    covariance = sum((x - xbar) * (y - ybar) for x, y in pairs)
    correlation = covariance / sqrt(x_var * y_var)
    beta = covariance / x_var
    return {
        "status": "ESTIMATED",
        "lag_sessions": lag_sessions,
        "observations": len(pairs),
        "correlation": round(max(-1.0, min(1.0, correlation)), 6),
        "beta": round(beta, 8),
        "r_squared": round(correlation * correlation, 6),
    }


def build_cross_asset_bias(
    current_driver_returns_pct: dict[str, float],
    fitted_relationships: dict[str, dict],
    *,
    min_drivers: int = 2,
) -> dict:
    """Build a transparent research bias; never a probability or trade command."""
    if min_drivers < 1:
        raise ValueError("min_drivers must be positive")
    contributions = []
    for driver, model in fitted_relationships.items():
        current = current_driver_returns_pct.get(driver)
        if not isinstance(current, (int, float)) or isinstance(current, bool):
            continue
        if not isfinite(float(current)) or model.get("status") != "ESTIMATED":
            continue
        observations = int(model.get("observations") or 0)
        correlation = model.get("correlation")
        beta = model.get("beta")
        if (
            observations < 60
            or not isinstance(correlation, (int, float))
            or not isinstance(beta, (int, float))
            or abs(float(correlation)) < 0.20
        ):
            continue
        reliability = min(1.0, abs(float(correlation))) * min(1.0, observations / 120.0)
        contribution = float(beta) * float(current)
        contributions.append({
            "driver": driver,
            "current_return_pct": round(float(current), 4),
            "lag_sessions": int(model.get("lag_sessions") or 0),
            "correlation": float(correlation),
            "beta": float(beta),
            "expected_contribution_pct": round(contribution, 4),
            "reliability_weight": round(reliability, 4),
        })

    if len(contributions) < min_drivers:
        return {
            "status": "INSUFFICIENT_DRIVER_CONFIRMATION",
            "directional_bias": "UNCONFIRMED",
            "drivers_used": len(contributions),
            "expected_move_estimate_pct": None,
            "contributions": contributions,
            "probability": None,
            "trade_instruction": None,
        }
    weight_sum = sum(item["reliability_weight"] for item in contributions)
    estimate = (
        sum(item["expected_contribution_pct"] * item["reliability_weight"] for item in contributions)
        / weight_sum if weight_sum else 0.0
    )
    if estimate >= 0.15:
        direction = "POSITIVE_BIAS"
    elif estimate <= -0.15:
        direction = "NEGATIVE_BIAS"
    else:
        direction = "NEUTRAL_OR_WEAK_BIAS"
    return {
        "status": "RESEARCH_BIAS_ONLY",
        "directional_bias": direction,
        "drivers_used": len(contributions),
        "expected_move_estimate_pct": round(estimate, 4),
        "contributions": contributions,
        "probability": None,
        "trade_instruction": None,
    }
