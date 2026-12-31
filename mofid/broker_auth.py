"""Small, conservative helpers for confirming the EasyTrader browser session."""
from __future__ import annotations

from urllib.parse import urlsplit


ALLOWED_EASYTRADER_HOSTS = frozenset({"d.easytrader.ir", "easytrader.ir"})


def is_authenticated_easytrader_shell(url: object, password_field_count: int) -> bool:
    """Accept only the HTTPS broker app origin with no remaining password form.

    The legacy side-menu selector is not a reliable authentication signal after
    UI changes. This origin/form check mirrors the broker's observed redirect
    contract while rejecting lookalike domains and login/challenge pages.
    """
    if not isinstance(url, str) or password_field_count != 0:
        return False
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    return parsed.scheme == "https" and parsed.hostname in ALLOWED_EASYTRADER_HOSTS
