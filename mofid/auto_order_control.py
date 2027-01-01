"""Owner-dispatched controls for Mofid's persistent scheduler.

Enabling this flag only permits the scheduled supervisor to renew short-lived
execution leases during approved market windows. It does not submit an order.
Disabling it clears the lease and restores the global kill switch immediately.
"""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Any, Mapping

from .auto_order_profile import parse_profile_config
from .order_ledger_client import MofidOrderLedgerClient, OrderLedgerError


WORKFLOW_REF = "Mehran0960/mofid-ai-trader/.github/workflows/mofid-automatic-order-runner.yml@refs/heads/main"
ENABLE_CONFIRMATION = "ENABLE_CONTINUOUS_MOFID_AUTOMATION"
DISABLE_CONFIRMATION = "DISABLE_CONTINUOUS_MOFID_AUTOMATION"


class AutomationControlError(RuntimeError):
    """Sanitized continuous-automation control failure."""


def _require_owner_dispatch(env: Mapping[str, str]) -> None:
    if env.get("GITHUB_REF") != "refs/heads/main":
        raise AutomationControlError("AUTOMATION_CONTROL_MAIN_BRANCH_ONLY")
    if env.get("GITHUB_ACTOR") != "Mehran0960":
        raise AutomationControlError("AUTOMATION_CONTROL_OWNER_ONLY")
    if env.get("GITHUB_EVENT_NAME") != "workflow_dispatch":
        raise AutomationControlError("AUTOMATION_CONTROL_MANUAL_DISPATCH_ONLY")
    if env.get("GITHUB_RUN_ATTEMPT") != "1":
        raise AutomationControlError("AUTOMATION_CONTROL_RERUN_DISABLED")
    workflow_ref = env.get("GITHUB_WORKFLOW_REF")
    if workflow_ref and workflow_ref != WORKFLOW_REF:
        raise AutomationControlError("AUTOMATION_CONTROL_WORKFLOW_REF_MISMATCH")


def run_control(
    environ: Mapping[str, str] | None = None,
    *,
    client: Any | None = None,
) -> dict[str, Any]:
    env = os.environ if environ is None else environ
    _require_owner_dispatch(env)
    selected_client = client or MofidOrderLedgerClient()
    action = str(env.get("MOFID_AUTOMATION_ACTION") or "").strip().lower()
    confirmation = str(env.get("MOFID_AUTOMATION_CONFIRMATION") or "")

    try:
        if action == "enable":
            if confirmation != ENABLE_CONFIRMATION:
                raise AutomationControlError("CONTINUOUS_AUTOMATION_ENABLE_CONFIRMATION_REQUIRED")
            profile_id = str(env.get("MOFID_AUTOMATION_PROFILE_ID") or "").strip()
            if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", profile_id):
                raise AutomationControlError("CONTINUOUS_AUTOMATION_PROFILE_ID_INVALID")
            raw_version = str(env.get("MOFID_AUTOMATION_PROFILE_VERSION") or "").strip()
            if not re.fullmatch(r"[1-9][0-9]{0,8}", raw_version):
                raise AutomationControlError("CONTINUOUS_AUTOMATION_PROFILE_VERSION_INVALID")
            version = int(raw_version)
            # Check the active profile against the requested reference before
            # the explicit persistent enable operation.
            status = selected_client.status()
            active = status.get("active_filter_profile")
            if (
                not isinstance(active, Mapping)
                or active.get("profile_id") != profile_id
                or active.get("version") != version
            ):
                raise AutomationControlError("REQUESTED_PROFILE_IS_NOT_ACTIVE")
            profiles_response = selected_client.profiles()
            profiles = profiles_response.get("profiles") if isinstance(profiles_response, Mapping) else None
            matches = [
                item for item in profiles
                if isinstance(item, Mapping)
                and item.get("profile_id") == profile_id
                and item.get("version") == version
                and item.get("status") == "ACTIVE"
            ] if isinstance(profiles, list) else []
            if len(matches) != 1:
                raise AutomationControlError("REQUESTED_PROFILE_DEFINITION_NOT_UNIQUE")
            try:
                profile = parse_profile_config(
                    profile_id, version, str(matches[0].get("name") or ""),
                    matches[0].get("config"),
                )
            except Exception as exc:
                raise AutomationControlError("REQUESTED_PROFILE_SCHEMA_INVALID_" + type(exc).__name__) from None
            if profile.enabled is not True or "BUY" not in profile.sides:
                raise AutomationControlError("REQUESTED_PROFILE_NOT_ENABLED_FOR_BUY")
            result = selected_client.enable_continuous_automation(
                profile_id,
                version,
                reason="Owner-confirmed persistent Mofid scheduler enablement",
                confirm=True,
            )
            if (
                not isinstance(result, Mapping)
                or result.get("ok") is not True
                or result.get("continuous_automation_enabled") is not True
                or result.get("live_submission_enabled") is not False
                or result.get("global_kill_switch_active") is not True
            ):
                raise AutomationControlError(
                    str(result.get("error") or "CONTINUOUS_AUTOMATION_ENABLE_NOT_CONFIRMED")
                    if isinstance(result, Mapping)
                    else "CONTINUOUS_AUTOMATION_ENABLE_RESPONSE_INVALID"
                )
            return {
                "ok": True,
                "action": "enabled",
                "continuous_automation_enabled": True,
                "live_submission_enabled": False,
                "global_kill_switch_active": True,
                "first_order_submitted": False,
                "profile_id": profile_id,
                "profile_version": version,
            }

        if action == "disable":
            if confirmation != DISABLE_CONFIRMATION:
                raise AutomationControlError("CONTINUOUS_AUTOMATION_DISABLE_CONFIRMATION_REQUIRED")
            result = selected_client.disable_continuous_automation(
                reason="Owner-confirmed persistent Mofid scheduler disablement",
                confirm=True,
            )
            if (
                not isinstance(result, Mapping)
                or result.get("ok") is not True
                or result.get("continuous_automation_enabled") is not False
                or result.get("live_submission_enabled") is not False
                or result.get("global_kill_switch_active") is not True
            ):
                raise AutomationControlError(
                    str(result.get("error") or "CONTINUOUS_AUTOMATION_DISABLE_NOT_CONFIRMED")
                    if isinstance(result, Mapping)
                    else "CONTINUOUS_AUTOMATION_DISABLE_RESPONSE_INVALID"
                )
            return {
                "ok": True,
                "action": "disabled",
                "continuous_automation_enabled": False,
                "live_submission_enabled": False,
                "global_kill_switch_active": True,
                "broker_orders_cancelled": False,
            }

        raise AutomationControlError("AUTOMATION_CONTROL_ACTION_INVALID")
    except OrderLedgerError as exc:
        # Only the ledger client's sanitized error codes are allowed to reach logs.
        raise AutomationControlError(str(exc)) from None


def main() -> int:
    try:
        result = run_control()
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        return 0
    except (AutomationControlError, OrderLedgerError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    except Exception as exc:
        print(json.dumps({
            "ok": False,
            "error": "AUTOMATION_CONTROL_FAILED",
            "exception_type": type(exc).__name__,
        }, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
