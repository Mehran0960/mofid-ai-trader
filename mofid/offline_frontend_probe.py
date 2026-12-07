"""Static inspection of EasyTrader frontend bundles for offline order routes.

Only script resources are inspected. The scanner records sanitized host/path
hints and fetches JavaScript only from EasyTrader-owned hosts with GET.
It never executes downloaded code, submits orders, or logs request/account values.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

APP_HOST = "d.easytrader.ir"
ALLOWED_SCRIPT_SUFFIX = ".easytrader.ir"
MAX_SCRIPT_ASSETS = 24
MAX_SCRIPT_BYTES = 2_000_000

_LITERAL_RE = re.compile(r"""["'`]([^"'`]{1,240})["'`]""")
_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")


def extract_frontend_order_routes(
    source: str,
    *,
    asset_path: str = "",
) -> list[dict[str, str]]:
    """Extract route-like string literals and nearby method hints from JS text."""
    if not isinstance(source, str) or not source:
        return []
    found: dict[tuple[str, str], dict[str, str]] = {}
    for match in _LITERAL_RE.finditer(source):
        literal = match.group(1).strip()
        if not literal or "/" not in literal:
            continue
        if not re.search(r"offline|order|algo", literal, re.IGNORECASE):
            continue
        path = literal.split("?", 1)[0].split("#", 1)[0]
        if not path.startswith("/"):
            continue
        path = path[:180]
        context = source[max(0, match.start() - 240):min(len(source), match.end() + 240)]
        methods = []
        for method in _METHODS:
            lower = method.lower()
            patterns = (
                rf"method\s*:\s*['\"\x60]{method}['\"\x60]",
                rf"\.{lower}\s*\(",
                rf"\b{lower}\s*\(",
            )
            if any(re.search(pattern, context, re.IGNORECASE) for pattern in patterns):
                methods.append(method)
        key = (path, ",".join(methods))
        found[key] = {
            "path": path,
            "method_hints": ",".join(methods),
            "asset_path": asset_path[:160],
        }
    return sorted(found.values(), key=lambda row: (row["path"], row["method_hints"]))[:120]


def _asset_hints(page: Any) -> list[dict[str, str]]:
    """List script-like resources without query strings or other URL data."""
    try:
        values = page.evaluate(
            """() => {
              const rows = [
                ...[...document.querySelectorAll('script[src]')].map(node => ({
                  url: node.src, source: "script-tag", type: node.type || ""
                })),
                ...[...document.querySelectorAll('link[rel="modulepreload"][href]')].map(node => ({
                  url: node.href, source: "modulepreload", type: node.getAttribute("as") || ""
                })),
                ...performance.getEntriesByType("resource")
                  .filter(entry =>
                    ["script", "link"].includes(entry.initiatorType) ||
                    /\\.(?:js|mjs)(?:$|\\?)/i.test(entry.name)
                  )
                  .map(entry => ({
                    url: entry.name, source: "performance", type: entry.initiatorType || ""
                  }))
              ];
              const seen = new Set();
              return rows.map(row => {
                try {
                  const url = new URL(row.url, location.href);
                  const key = url.origin + url.pathname;
                  if (seen.has(key)) return null;
                  seen.add(key);
                  return {
                    host: url.hostname.slice(0,120),
                    path: url.pathname.slice(0,200),
                    source: String(row.source || "").slice(0,24),
                    type: String(row.type || "").slice(0,24),
                    same_origin: String(url.origin === location.origin)
                  };
                } catch { return null; }
              }).filter(Boolean).slice(0,100);
            }"""
        )
    except Exception:
        return []
    return [
        item for item in values if isinstance(item, dict)
    ][:100]


def scan_offline_frontend_routes(page: Any, request_context: Any) -> dict[str, Any]:
    """Inventory script resources and GET only EasyTrader-owned JS assets."""
    hints = _asset_hints(page)
    candidates: list[tuple[str, str]] = []
    for hint in hints:
        host = str(hint.get("host") or "").lower()
        path = str(hint.get("path") or "")
        source = str(hint.get("source") or "")
        if (
            host == APP_HOST or host.endswith(ALLOWED_SCRIPT_SUFFIX)
        ) and (
            path.lower().endswith((".js", ".mjs"))
            or source in {"script-tag", "modulepreload", "performance"}
        ):
            candidates.append((host, path))
    candidates = list(dict.fromkeys(candidates))[:MAX_SCRIPT_ASSETS]

    output: dict[tuple[str, str, str], dict[str, str]] = {}
    fetched: list[dict[str, str]] = []
    for host, path in candidates:
        try:
            # Fetch only an observed, already-loaded script path on an owned host.
            url = "https://" + host + path
            response = request_context.get(url, timeout=7_000)
            status = int(response.status)
            fetched.append({"host": host[:120], "path": path[:160], "http_status": str(status)})
            if status != 200:
                continue
            body = response.body()
            if not isinstance(body, (bytes, bytearray)):
                continue
            source = bytes(body[:MAX_SCRIPT_BYTES]).decode("utf-8", errors="ignore")
            for row in extract_frontend_order_routes(source, asset_path=path):
                output[(row["path"], row["method_hints"], row["asset_path"])] = row
        except Exception as exc:
            fetched.append({
                "host": host[:120],
                "path": path[:160],
                "http_status": "ERROR_" + type(exc).__name__[:40],
            })

    routes = sorted(
        output.values(),
        key=lambda row: (row["path"], row["method_hints"], row["asset_path"]),
    )[:120]
    return {
        "asset_hints": hints[:100],
        "fetched_assets": fetched[:MAX_SCRIPT_ASSETS],
        "routes": routes,
    }
