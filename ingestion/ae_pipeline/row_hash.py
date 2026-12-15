"""The row hash the upsert uses to decide whether an existing row changed.

SHA-256 over business columns only, in a fixed order, with canonical
formatting - never the _ metadata columns, since those change on every
load regardless of whether the business data did.

This function is effectively versioned. Changing which columns feed the
hash, their order, or how a value is formatted changes the hash of
every existing row. The next load would then see every row as "revised"
(_row_hash IS DISTINCT FROM EXCLUDED._row_hash) and rewrite the whole
table, not because PHS changed anything, but because this function did.
Treat a real change here as a decision worth its own record, not a
casual refactor.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from typing import Any

_FIELD_SEPARATOR = "\x1f"  # ASCII unit separator - won't appear in PHS's data


def _canonical(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def compute_row_hash(values: dict[str, Any], business_columns: tuple[str, ...]) -> str:
    canonical_parts = [_canonical(values[column]) for column in business_columns]
    text = _FIELD_SEPARATOR.join(canonical_parts)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
