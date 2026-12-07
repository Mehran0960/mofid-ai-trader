"""Static inspection of EasyTrader frontend bundles for offline order routes.

Only observed script resources on EasyTrader-owned hosts are fetched with GET.
The scanner extracts literal route fragments and counts relevant keywords.
It never executes downloaded code or submits, edits or cancels an order.
"""
from __future__ import annotations

import re
from typing import Any

APP_HOST = "d.easytrader.ir"
ALLOWED_SCRIPT_SUFFIX = ".easytrader.ir"
MAX_SCRIPT_ASSETS = 120
MAX_SCRIPT_BYTES = 8_000_000

_LITERAL_RE = re.compile(r"""["'`]([^"'`]{1,240})["'`]""")
_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
_ROUTE_WORDS = re.compile(r"offline|order|algo|validity|conditional", re.IGNORECASE)


def _literal_route_candidates(source: str) -> list[str]:
    candidates = []
    for match in _LITERAL_RE.finditer(source):
        value = match.group(1).strip()
        if not value or len(value) > 180 or not _ROUTE_WORDS.search(value):
            continue
        if "/" in value or "api" in value.lower() or value.lower() in {
            "offline", "order", "offlineorder", "offline-order"
        }:
            candidates.append(value.split("?", 1)[0].split("#", 1)[0])
    return list(dict.fromkeys(candidates))[:120]


def extract_frontend_order_routes(
    source: str,
    *,
    asset_path: str = "",
) -> list[dict[str, str]]:
    """Extract route-like string literals and nearby HTTP-method hints from JS."""
    if not isinstance(source, str) or not source:
        return []
    found: dict[tuple[str, str], dict[str, str]] = {}
    for match in _LITERAL_RE.finditer(source):
        literal = match.group(1).strip()
        if not literal or not literal.startswith("/"):
            continue
        if not _ROUTE_WORDS.search(literal):
            continue
        path = literal.split("?", 1)[0].split("#", 1)[0][:180]
        context = source[max(0, match.start() - 320):min(len(source), match.end() + 320)]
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
        found[(path, ",".join(methods))] = {
            "path": path,
            "method_hints": ",".join(methods),
            "asset_path": asset_path[:160],
        }
    return sorted(found.values(), key=lambda row: (row["path"], row["method_hints"]))[:120]


def extract_offline_code_hints(source: str, *, asset_path: str = "") -> list[dict[str, str]]:
    """Extract bounded static code context around offline-order implementation clues.

    This is source inspection only. It never evaluates JavaScript or invokes an
    API. Context is capped and excludes query strings to avoid leaking values.
    """
    if not isinstance(source, str) or not source:
        return []
    terms = re.compile(
        r"offline|draftId|orderItemDto|sentDatetime|validity|conditional|"
        r"algo/api|order/active|submitOrder|createOrder",
        re.IGNORECASE,
    )
    hits: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for match in terms.finditer(source):
        start = max(0, match.start() - 260)
        end = min(len(source), match.end() + 260)
        context = source[start:end]
        # Keep only static route-like string literals and method names from context.
        literals = [
            item.strip()[:180]
            for item in _LITERAL_RE.findall(context)
            if item.strip() and (
                "/" in item or re.search(r"offline|order|draft|validity|submit|create", item, re.I)
            )
        ]
        methods = [
            method for method in _METHODS
            if any(re.search(pattern, context, re.IGNORECASE) for pattern in (
                rf"method\\s*:\\s*['\"\\x60]{method}['\"\\x60]",
                rf"\\.{method.lower()}\\s*\\(",
                rf"\\b{method.lower()}\\s*\\(",
            ))
        ]
        for literal in literals[:8]:
            safe_literal = literal.split("?", 1)[0].split("#", 1)[0]
            key = (safe_literal, ",".join(methods))
            if key in seen:
                continue
            seen.add(key)
            hits.append({
                "asset_path": asset_path[:160],
                "literal": safe_literal[:180],
                "method_hints": ",".join(methods),
                "matched_term": match.group(0)[:40],
            })
            if len(hits) >= 80:
                return hits
    return hits


def _asset_hints(page: Any) -> list[dict[str, str]]:
    """List script resources using host/path/source only, never URL queries."""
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
              }).filter(Boolean).slice(0,200);
            }"""
        )
    except Exception:
        return []
    return [item for item in values if isinstance(item, dict)][:200]



def inspect_conditional_orders_page(page, *, app_url: str = "https://d.easytrader.ir/") -> dict[str, Any]:
    """Navigate to the discovered conditional-order UI route and inspect labels only.

    The probe does not click any control, fill any field, or read input values.
    """
    result: dict[str, Any] = {
        "status": "NOT_VISITED",
        "path": "/menu/conditional",
        "title": "",
        "controls": [],
        "links": [],
    }
    try:
        target = app_url.rstrip("/") + "/menu/conditional"
        page.goto(target, wait_until="domcontentloaded", timeout=20_000)
        page.wait_for_timeout(1_200)
        result["status"] = "LOADED" if "/menu/conditional" in str(page.url) else "REDIRECTED"
        result["path"] = str(page.url).split("?", 1)[0].split("#", 1)[0].replace(app_url.rstrip("/"), "")[:180]
        result["title"] = str(page.title() or "")[:100]
        controls = page.locator(
            "input, select, textarea, button, [role='button'], [role='tab'], [role='menuitem'], [data-cy]"
        ).evaluate_all(
            """elements => elements.filter(element => {
              const rect = element.getBoundingClientRect();
              const style = getComputedStyle(element);
              return rect.width > 0 && rect.height > 0 &&
                style.display !== "none" && style.visibility !== "hidden";
            }).slice(0,120).map(element => ({
              tag: String(element.tagName || "").toLowerCase().slice(0,16),
              type: String(element.getAttribute("type") || "").slice(0,24),
              role: String(element.getAttribute("role") || "").slice(0,24),
              data_cy: String(element.getAttribute("data-cy") || "").slice(0,100),
              name: String(element.getAttribute("name") || "").slice(0,80),
              placeholder: String(element.getAttribute("placeholder") || "").slice(0,80),
              aria_label: String(element.getAttribute("aria-label") || "").slice(0,80),
              button_text: String(element.innerText || element.textContent || "")
                .replace(/\\s+/g," ").trim().slice(0,80),
              disabled: String(Boolean(element.disabled))
            }))"""
        )
        result["controls"] = controls if isinstance(controls, list) else []
        links = page.locator("a[href]").evaluate_all(
            """elements => elements.filter(element => {
              const rect = element.getBoundingClientRect();
              return rect.width > 0 && rect.height > 0;
            }).slice(0,80).map(element => {
              try {
                const url = new URL(element.href, location.href);
                return {
                  text: String(element.innerText || element.textContent || "").replace(/\\s+/g," ").trim().slice(0,80),
                  host: url.hostname.slice(0,100),
                  path: url.pathname.slice(0,160)
                };
              } catch { return null; }
            }).filter(Boolean)"""
        )
        result["links"] = links if isinstance(links, list) else []
    except Exception as exc:
        result["status"] = "ERROR_" + type(exc).__name__[:40]
    return result

def scan_offline_frontend_routes(page: Any, request_context: Any) -> dict[str, Any]:
    """Fetch up to 80 observed JS resources via GET and inspect route literals."""
    hints = _asset_hints(page)
    candidates: list[tuple[str, str]] = []
    for hint in hints:
        host = str(hint.get("host") or "").lower()
        path = str(hint.get("path") or "")
        if (
            host == APP_HOST or host.endswith(ALLOWED_SCRIPT_SUFFIX)
        ) and path.lower().endswith((".js", ".mjs")):
            candidates.append((host, path))
    candidates = list(dict.fromkeys(candidates))[:MAX_SCRIPT_ASSETS]

    routes_by_key: dict[tuple[str, str, str], dict[str, str]] = {}
    fetched: list[dict[str, Any]] = []
    for host, path in candidates:
        info: dict[str, Any] = {
            "host": host[:120],
            "path": path[:160],
            "http_status": "NOT_FETCHED",
            "bytes_read": 0,
            "offline_literal_count": 0,
            "order_literal_count": 0,
            "algo_literal_count": 0,
            "route_string_samples": [],
        }
        try:
            url = "https://" + host + path
            response = request_context.get(url, timeout=5_000)
            status = int(response.status)
            info["http_status"] = status
            if status != 200:
                fetched.append(info)
                continue
            body = response.body()
            if not isinstance(body, (bytes, bytearray)):
                fetched.append(info)
                continue
            raw = bytes(body[:MAX_SCRIPT_BYTES])
            info["bytes_read"] = len(raw)
            source = raw.decode("utf-8", errors="ignore")
            literals = _literal_route_candidates(source)
            info["offline_literal_count"] = sum(1 for value in literals if "offline" in value.lower())
            info["order_literal_count"] = sum(1 for value in literals if "order" in value.lower())
            info["algo_literal_count"] = sum(1 for value in literals if "algo" in value.lower())
            info["route_string_samples"] = literals[:20]
            for row in extract_frontend_order_routes(source, asset_path=path):
                routes_by_key[(row["path"], row["method_hints"], row["asset_path"])] = row
        except Exception as exc:
            info["http_status"] = "ERROR_" + type(exc).__name__[:40]
        fetched.append(info)

    routes = sorted(
        routes_by_key.values(),
        key=lambda row: (row["path"], row["method_hints"], row["asset_path"]),
    )[:120]
    return {
        "asset_hints": hints[:200],
        "fetched_assets": fetched[:MAX_SCRIPT_ASSETS],
        "routes": routes,
    }
