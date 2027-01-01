"""Authenticated, read-only/control-plane client for the isolated Mofid order ledger.

The client obtains a short-lived GitHub Actions OIDC token at runtime. It never
stores credentials and contains no broker submission or cancellation methods.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen


OIDC_AUDIENCE = "mofid-order-ledger"
DEFAULT_TIMEOUT_SECONDS = 15


class OrderLedgerError(RuntimeError):
    """Sanitized service/client error; never includes bearer tokens."""


def _oidc_request_url(raw_url: str) -> str:
    parts = urlsplit(raw_url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["audience"] = OIDC_AUDIENCE
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def get_github_actions_id_token(
    environ: dict[str, str] | None = None,
    *,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
) -> str:
    env = environ if environ is not None else os.environ
    request_url = env.get("ACTIONS_ID_TOKEN_REQUEST_URL", "").strip()
    request_token = env.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "").strip()
    if not request_url or not request_token:
        raise OrderLedgerError("GitHub Actions OIDC token is unavailable in this environment")

    request = Request(
        _oidc_request_url(request_url),
        headers={
            "Authorization": f"bearer {request_token}",
            "Accept": "application/json",
        },
        method="GET",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, ValueError) as exc:
        raise OrderLedgerError("Could not obtain a GitHub Actions OIDC token") from exc

    token = payload.get("value") if isinstance(payload, dict) else None
    if not isinstance(token, str) or not token:
        raise OrderLedgerError("GitHub Actions OIDC response did not contain a token")
    return token


class MofidOrderLedgerClient:
    def __init__(
        self,
        base_url: str | None = None,
        *,
        token: str | None = None,
        environ: dict[str, str] | None = None,
        timeout: int = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        env = environ if environ is not None else os.environ
        selected_url = base_url or env.get("ORDER_LEDGER_BASE_URL", "")
        if not selected_url.startswith("https://"):
            raise OrderLedgerError("ORDER_LEDGER_BASE_URL must be an HTTPS URL")
        self.base_url = selected_url.rstrip("/")
        self.token = token or get_github_actions_id_token(env, timeout=timeout)
        self.timeout = timeout

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        data = None if body is None else json.dumps(body, separators=(",", ":")).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json",
            "User-Agent": "mofid-order-ledger-client/1.0",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
                result = json.loads(raw.decode("utf-8")) if raw else {}
        except HTTPError as exc:
            raw_body = exc.read().decode("utf-8", errors="replace")
            try:
                payload = json.loads(raw_body)
                if isinstance(payload, dict):
                    code = payload.get("error", "HTTP_ERROR")
                    diagnostic = payload.get("diagnostic")
                    if isinstance(diagnostic, str) and re.fullmatch(r"[A-Z0-9_]{3,80}(?::[A-Z0-9_]{3,80}){0,2}", diagnostic):
                        code = f"{code}:{diagnostic}"
                else:
                    code = "HTTP_ERROR"
            except (ValueError, AttributeError):
                title = re.search(r"<title[^>]*>(.*?)</title>", raw_body, flags=re.IGNORECASE | re.DOTALL)
                detail = html.unescape(title.group(1).strip()) if title else re.sub(r"<[^>]+>", " ", raw_body)
                detail = " ".join(detail.split())[:160]
                code = detail or "HTTP_ERROR"
            raise OrderLedgerError(f"Order ledger request failed: {code} (HTTP {exc.code})") from exc
        except (URLError, TimeoutError, ValueError) as exc:
            raise OrderLedgerError("Order ledger request failed; outcome must be checked before retrying") from exc

        if not isinstance(result, dict):
            raise OrderLedgerError("Order ledger returned an invalid response")
        return result

    def status(self) -> dict[str, Any]:
        return self._request("GET", "/v1/status")

    def profiles(self) -> dict[str, Any]:
        return self._request("GET", "/v1/profiles")

    def diagnostic(self) -> dict[str, Any]:
        """Return a non-sensitive execution-control and active-profile summary."""
        status = self.status()
        profile_response = self.profiles()
        active = status.get("active_filter_profile")
        rows = profile_response.get("profiles") if isinstance(profile_response, dict) else None
        if not isinstance(rows, list):
            rows = []
        active_row = None
        if isinstance(active, dict):
            for row in rows:
                if (
                    isinstance(row, dict)
                    and row.get("profile_id") == active.get("profile_id")
                    and row.get("version") == active.get("version")
                    and row.get("status") == "ACTIVE"
                ):
                    active_row = row
                    break
        config = active_row.get("config") if isinstance(active_row, dict) else None
        if not isinstance(config, dict):
            config = {}
        sizing = config.get("sizing") if isinstance(config.get("sizing"), dict) else {}
        risk = config.get("risk") if isinstance(config.get("risk"), dict) else {}
        filters = config.get("filters")
        return {
            "live_submission_enabled": status.get("live_submission_enabled") is True,
            "global_kill_switch_active": status.get("global_kill_switch_active") is True,
            "continuous_automation_enabled": status.get("continuous_automation_enabled") is True,
            "live_until": status.get("live_until"),
            "active_filter_profile": (
                {
                    "profile_id": active.get("profile_id"),
                    "version": active.get("version"),
                    "name": active_row.get("name"),
                    "enabled": config.get("enabled") is True,
                    "market_classes": config.get("market_classes") if isinstance(config.get("market_classes"), list) else [],
                    "sides": config.get("sides") if isinstance(config.get("sides"), list) else [],
                    "channel_policy": config.get("channel_policy"),
                    "price_policy": config.get("price_policy"),
                    "sizing": {
                        "mode": sizing.get("mode"),
                        "value_toman": sizing.get("value"),
                    },
                    "filter_count": len(filters) if isinstance(filters, list) else 0,
                    "risk": {
                        key: risk.get(key) for key in (
                            "max_order_value_toman", "max_orders_per_day",
                            "max_open_orders", "max_open_orders_per_symbol",
                            "cash_reserve_pct", "quote_max_age_seconds", "fee_buffer_pct",
                        ) if key in risk
                    },
                }
                if active_row is not None else None
            ),
            "order_counts": status.get("order_counts", []),
            "execution_capability": status.get("execution_capability"),
        }

    def save_profile_draft(self, profile: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/v1/profiles/draft", profile)

    def activate_profile(self, profile_id: str, version: int, *, confirm: bool) -> dict[str, Any]:
        return self._request(
            "POST",
            "/v1/profiles/activate",
            {"profile_id": profile_id, "version": version, "confirm": confirm},
        )

    def reserve_intent(self, intent: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/v1/intents/reserve", intent)

    def get_intent(self, intent_id: str) -> dict[str, Any]:
        return self._request("GET", "/v1/intents/" + intent_id)

    def enable_continuous_automation(
        self, profile_id: str, version: int, *, reason: str, confirm: bool
    ) -> dict[str, Any]:
        """Enable persistent scheduling only; this does not arm live execution."""
        if not confirm:
            raise OrderLedgerError("Explicit confirmation is required to enable continuous automation")
        return self._request(
            "POST",
            "/v1/automation/enable",
            {
                "profile_id": profile_id,
                "profile_version": version,
                "reason": reason,
                "confirmation": "ENABLE_CONTINUOUS_MOFID_AUTOMATION",
            },
        )

    def disable_continuous_automation(
        self, *, reason: str, confirm: bool
    ) -> dict[str, Any]:
        """Fail-safe stop: disable persistence, clear the lease and re-enable the kill switch."""
        if not confirm:
            raise OrderLedgerError("Explicit confirmation is required to disable continuous automation")
        return self._request(
            "POST",
            "/v1/automation/disable",
            {
                "reason": reason,
                "confirmation": "DISABLE_CONTINUOUS_MOFID_AUTOMATION",
            },
        )

    def renew_continuous_execution_lease(
        self, profile_id: str, version: int, *, workflow_run_id: str = ""
    ) -> dict[str, Any]:
        """Renew one 10-minute execution lease only while persistent automation is enabled."""
        return self._request(
            "POST",
            "/v1/automation/renew",
            {
                "profile_id": profile_id,
                "profile_version": version,
                "workflow_run_id": workflow_run_id,
            },
        )

    def arm_execution(
        self, profile_id: str, version: int, *, reason: str, confirm: bool
    ) -> dict[str, Any]:
        if not confirm:
            raise OrderLedgerError("Explicit confirmation is required to arm live execution")
        return self._request(
            "POST",
            "/v1/execution/arm",
            {
                "profile_id": profile_id,
                "profile_version": version,
                "reason": reason,
                "confirmation": "ARM_LIVE_MOFID_ORDERS_FOR_10_MINUTES",
            },
        )

    def disarm_execution(self, reason_code: str = "OPERATOR_KILL_SWITCH") -> dict[str, Any]:
        return self._request(
            "POST",
            "/v1/execution/disarm",
            {"reason_code": reason_code},
        )

    def authorize_one_shot_order(self, request: dict[str, Any]) -> dict[str, Any]:
        """Reserve one exact user-authorized broker order without arming global execution."""
        return self._request("POST", "/v1/one-shot/authorize", request)

    def begin_one_shot_order(
        self, request_id: str, idempotency_key: str, fingerprint: str
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/v1/one-shot/begin",
            {
                "request_id": request_id,
                "idempotency_key": idempotency_key,
                "fingerprint": fingerprint,
            },
        )

    def record_one_shot_order_result(
        self,
        request_id: str,
        to_status: str,
        reason_code: str,
        broker_order_id: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "request_id": request_id,
            "to_status": to_status,
            "reason_code": reason_code,
        }
        if broker_order_id is not None:
            body["broker_order_id"] = broker_order_id
        return self._request("POST", "/v1/one-shot/result", body)

    def get_one_shot_order(self, request_id: str) -> dict[str, Any]:
        """Read the exact one-shot order and append-only event history."""
        return self._request("GET", "/v1/one-shot/" + request_id)

    def begin_submission(self, intent_id: str, idempotency_key: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "/v1/intents/begin-submission",
            {"intent_id": intent_id, "idempotency_key": idempotency_key},
        )

    def record_broker_result(
        self,
        intent_id: str,
        to_status: str,
        reason_code: str,
        broker_order_id: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "intent_id": intent_id,
            "to_status": to_status,
            "reason_code": reason_code,
        }
        if broker_order_id is not None:
            body["broker_order_id"] = broker_order_id
        return self._request("POST", "/v1/intents/broker-result", body)

    def transition_intent(self, intent_id: str, to_status: str, reason_code: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "/v1/intents/transition",
            {"intent_id": intent_id, "to_status": to_status, "reason_code": reason_code},
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Mofid order-ledger control client (no broker writes)")
    parser.add_argument("command", choices=("status", "profiles", "diagnostic"))
    args = parser.parse_args()
    try:
        client = MofidOrderLedgerClient()
        if args.command == "status":
            result = client.status()
        elif args.command == "profiles":
            result = client.profiles()
        else:
            result = client.diagnostic()
    except OrderLedgerError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
