"""Static inspection of EasyTrader frontend bundles for offline order routes.

Only same-origin JavaScript assets are fetched using GET. The scanner extracts
literal endpoint paths and nearby HTTP-method hints; it never runs extracted
code, sends broker mutations, or logs request/account values.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

APP_HOST = "d.easytrader.ir"
MAX_SCRIPT_ASSETS = 12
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
            "asset_path": asset_path[:120],
        }
    return sorted(found.values(), key=lambda row: (row["path"], row["method_hints"]))[:80]


def scan_offline_frontend_routes(page: Any, request_context: Any) -> dict[str, Any]:
    """GET same-origin script assets and extract literal order/offline API paths."""
    try:
        urls = page.evaluate(
            """() => [...new Set([
              ...[...document.scripts].map(script => script.src),
              ...[...document.querySelectorAll('link[rel="modulepreload"][href]')].map(link => link.href),
              ...performance.getEntriesByType("resource")
                .filter(entry => entry.initiatorType === "script" || /\\.js(?:$|\\?)/i.test(entry.name))
                .map(entry => entry.name)
            ])].filter(value => {
              try {
                const url = new URL(value, location.href);
                return url.origin === location.origin && /\\.js(?:$|\\?)/i.test(url.href);
              } catch { return false; }
            }).slice(0, 12)"""
        )
    except Exception:
        return {"assets": [], "routes": []}

    output: dict[tuple[str, str, str], dict[str, str]] = {}
    asset_paths: list[str] = []
    for url in (urls if isinstance(urls, list) else [])[:MAX_SCRIPT_ASSETS]:
        try:
            parsed = urlsplit(str(url))
            if parsed.hostname != APP_HOST or not re.search(r"\\.js(?:$|/)", parsed.path, re.IGNORECASE):
                continue
            asset_paths.append(parsed.path[:160])
            response = request_context.get(str(url), timeout=7_000)
            if int(response.status) != 200:
                continue
            body = response.body()
            if not isinstance(body, (bytes, bytearray)):
                continue
            source = bytes(body[:MAX_SCRIPT_BYTES]).decode("utf-8", errors="ignore")
            for row in extract_frontend_order_routes(source, asset_path=parsed.path):
                output[(row["path"], row["method_hints"], row["asset_path"])] = row
        except Exception:
            continue
    routes = sorted(
        output.values(),
        key=lambda row: (row["path"], row["method_hints"], row["asset_path"]),
    )[:120]
    return {"assets": sorted(set(asset_paths))[:MAX_SCRIPT_ASSETS], "routes": routes}
