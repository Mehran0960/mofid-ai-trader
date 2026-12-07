"""Safe schema diagnostics: expose field names, never row values."""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

_FIELD_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")


def summarise_field_names(
    rows: object,
    *,
    max_rows: int = 10,
    max_fields: int = 80,
) -> list[str]:
    """Return sorted, bounded field names from sample rows without reading values."""
    if (
        isinstance(rows, (str, bytes))
        or not isinstance(rows, Sequence)
        or max_rows < 1
        or max_fields < 1
    ):
        return []
    names: set[str] = set()
    for row in rows[:max_rows]:
        if not isinstance(row, Mapping):
            continue
        for key in row.keys():
            if isinstance(key, str) and _FIELD_NAME.fullmatch(key):
                names.add(key)
    return sorted(names)[:max_fields]
