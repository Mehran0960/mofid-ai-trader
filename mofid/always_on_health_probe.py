"""24/7 read-only health checks for the Mofid automation control plane."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Mapping

LEDGER_HEALTH_URL = "https://mofid-order-ledger.m-hoseyni-6966.workers.dev/health"
FEED_HEALTH_URL = "https://mofid-broker-market-feed.m-hoseyni-6966.workers.dev/health"
MAX_RUN_AGE_SECONDS = 20 * 60


class HealthProbeError(RuntimeError):
    """Raised when a public control-plane health check cannot be verified."""


def scheduled_runner_url(api_url: str, repository: str) -> str:
    if not isinstance(repository, str) or repository.count("/") != 1:
        raise HealthProbeError("GITHUB_REPOSITORY_INVALID")
    return (
        api_url.rstrip("/") + "/repos/" + repository
        + "/actions/workflows/mofid-automatic-order-runner.yml/runs?"
        + urllib.parse.urlencode({"branch": "main", "per_page": 1})
    )


def evaluate_health(
    ledger: object,
    feed: object,
    workflow_runs: object,
    *,
    now: datetime | None = None,
    max_run_age_seconds: int = MAX_RUN_AGE_SECONDS,
) -> dict[str, Any]:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise HealthProbeError("CURRENT_TIME_MUST_BE_TIMEZONE_AWARE")
    if not isinstance(ledger, Mapping) or (
        ledger.get("ok") is not True
        or ledger.get("service") != "mofid-order-ledger"
        or ledger.get("mode") != "LEDGER_ONLY"
        or ledger.get("storage_ready") is not True
    ):
        raise HealthProbeError("ORDER_LEDGER_HEALTH_INVALID")
    if not isinstance(feed, Mapping) or (
        feed.get("service") != "mofid-broker-market-feed"
        or feed.get("mode") != "public-market-data-only"
        or feed.get("live_orders_enabled") is not False
    ):
        raise HealthProbeError("PUBLIC_MARKET_FEED_HEALTH_INVALID")
    for key in ("rows", "instruments"):
        value = feed.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise HealthProbeError("PUBLIC_MARKET_FEED_COUNTS_INVALID")
    if not isinstance(workflow_runs, Mapping) or not isinstance(workflow_runs.get("workflow_runs"), list):
        raise HealthProbeError("GITHUB_RUN_HISTORY_INVALID")
    runs = workflow_runs["workflow_runs"]
    if not runs or not isinstance(runs[0], Mapping):
        raise HealthProbeError("NO_SCHEDULED_ORDER_RUN_FOUND")
    latest = runs[0]
    event = str(latest.get("event") or "")
    actor = latest.get("actor")
    actor_login = str(actor.get("login") or "") if isinstance(actor, Mapping) else ""
    if (
        event not in {"schedule", "workflow_dispatch", "push"}
        or latest.get("head_branch", "main") != "main"
    ):
        raise HealthProbeError("LATEST_ORDER_RUN_IS_NOT_TRUSTED_MAIN_RUN")
    if event == "workflow_dispatch" and actor_login not in {"Mehran0960", "github-actions[bot]"}:
        raise HealthProbeError("WORKFLOW_DISPATCH_ACTOR_NOT_TRUSTED")
    raw_created = latest.get("created_at")
    if not isinstance(raw_created, str):
        raise HealthProbeError("LATEST_ORDER_RUN_TIMESTAMP_MISSING")
    try:
        created = datetime.fromisoformat(raw_created.replace("Z", "+00:00"))
    except ValueError:
        raise HealthProbeError("LATEST_ORDER_RUN_TIMESTAMP_INVALID") from None
    if created.tzinfo is None or created.utcoffset() is None:
        raise HealthProbeError("LATEST_ORDER_RUN_TIMESTAMP_INVALID")
    age = (current.astimezone(timezone.utc) - created.astimezone(timezone.utc)).total_seconds()
    if age < -30 or age > max_run_age_seconds:
        raise HealthProbeError("SCHEDULED_ORDER_RUN_STALE")
    status = str(latest.get("status") or "")
    if status not in {"queued", "in_progress", "completed"}:
        raise HealthProbeError("SCHEDULED_ORDER_RUN_STATUS_INVALID")
    if (
        event == "workflow_dispatch"
        and actor_login == "github-actions[bot]"
        and status == "completed"
        and latest.get("conclusion") != "success"
    ):
        raise HealthProbeError("AUTO_RECOVERY_RUN_FAILED_COOLDOWN")
    if status == "completed" and latest.get("conclusion") != "success":
        raise HealthProbeError("LATEST_SCHEDULED_ORDER_RUN_FAILED")
    return {
        "status": "HEALTHY",
        "ledger": "OK",
        "market_feed": "OK",
        "scheduled_order_runner": status.upper(),
        "scheduled_run_age_seconds": max(0, int(age)),
        "scheduled_run_id": latest.get("id"),
        "public_feed_rows": feed["rows"],
        "public_feed_instruments": feed["instruments"],
        "live_orders_enabled": False,
        "private_account_data_read": False,
        "broker_session_started": False,
        "orders_submitted": False,
    }


def _get_json(url: str, headers: Mapping[str, str] | None = None) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "mofid-24x7-health-probe/1.0",
            **dict(headers or {}),
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            if int(response.status) != 200:
                raise HealthProbeError("HEALTH_ENDPOINT_HTTP_" + str(response.status))
            payload = json.loads(response.read(128_000).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise HealthProbeError("HEALTH_ENDPOINT_HTTP_" + str(exc.code)) from None
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        raise HealthProbeError("HEALTH_ENDPOINT_UNAVAILABLE") from None
    if not isinstance(payload, dict):
        raise HealthProbeError("HEALTH_ENDPOINT_SCHEMA_INVALID")
    return payload


RECOVERABLE_RUNNER_ERRORS = frozenset({
    "NO_SCHEDULED_ORDER_RUN_FOUND",
    "SCHEDULED_ORDER_RUN_STALE",
    "LATEST_SCHEDULED_ORDER_RUN_FAILED",
})


def recovery_required_for_error(error_code: str) -> bool:
    return str(error_code).strip() in RECOVERABLE_RUNNER_ERRORS


def _write_recovery_output(required: bool) -> None:
    output_path = os.environ.get("GITHUB_OUTPUT")
    if not output_path:
        return
    try:
        with open(output_path, "a", encoding="utf-8") as output:
            output.write("recovery_required=" + ("true" if required else "false") + "\\n")
    except OSError:
        return


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN", "")
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    if not token or not repository:
        print("RESULT=HEALTH_PROBE_CONFIGURATION_MISSING")
        return 2
    try:
        ledger = _get_json(os.environ.get("MOFID_ORDER_LEDGER_HEALTH_URL", LEDGER_HEALTH_URL))
        feed = _get_json(os.environ.get("MOFID_MARKET_FEED_HEALTH_URL", FEED_HEALTH_URL))
        runs = _get_json(
            scheduled_runner_url(api_url, repository),
            {"Authorization": "Bearer " + token, "X-GitHub-Api-Version": "2022-11-28"},
        )
        result = evaluate_health(ledger, feed, runs)
    except HealthProbeError as exc:
        code = str(exc)[:100]
        _write_recovery_output(recovery_required_for_error(code))
        print("RESULT=HEALTH_DEGRADED")
        print("DETAIL_CODE=" + code)
        print("RECOVERY_REQUIRED=" + str(recovery_required_for_error(code)).lower())
        return 1
    _write_recovery_output(False)
    print("RESULT=MOFID_24X7_HEALTHY")
    for key in (
        "ledger", "market_feed", "scheduled_order_runner",
        "scheduled_run_age_seconds", "scheduled_run_id",
        "public_feed_rows", "public_feed_instruments",
        "live_orders_enabled", "private_account_data_read",
        "broker_session_started", "orders_submitted",
    ):
        print(key.upper() + "=" + str(result[key]).lower())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
