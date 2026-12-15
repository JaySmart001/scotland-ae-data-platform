"""Validation and quarantine, per the build spec's validation requirements.

check_for_schema_drift fails the whole batch loudly, once, if PHS has
added, removed or renamed a column - rather than letting every row fail
individually with the same error, which would bury a structural problem
in thousands of near-identical quarantine entries.

validate_batch then validates row by row (pydantic catches the business-
level problems: a bad date, a non-numeric count), and quarantines every
copy of a natural key that appears more than once in the batch - the
generic rule from ADR 0003, not special-cased to any one source.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError


class SchemaDriftError(Exception):
    """The source's columns no longer match the model: added, removed or renamed."""


@dataclass
class RejectedRow:
    row_number: int
    raw_row: dict[str, Any]
    reason: str
    detail: str


@dataclass
class QuarantineResult:
    loaded: list[BaseModel] = field(default_factory=list)
    rejected: list[RejectedRow] = field(default_factory=list)
    extracted_count: int = 0

    @property
    def loaded_count(self) -> int:
        return len(self.loaded)

    @property
    def rejected_count(self) -> int:
        return len(self.rejected)


def check_for_schema_drift(rows: list[dict[str, Any]], model: type[BaseModel]) -> None:
    """Compare the batch's actual columns against the model's fields.

    Raises on the first row's column set alone - every row in one batch
    is expected to share the same columns, so checking once is enough and
    gives one clear error instead of drowning it in per-row rejections.
    """
    if not rows:
        return

    actual_columns = set(rows[0].keys())
    expected_columns = set(model.model_fields.keys())

    added = actual_columns - expected_columns
    removed = expected_columns - actual_columns
    if added or removed:
        raise SchemaDriftError(
            f"{model.__name__}: schema drift detected. "
            f"Added columns: {sorted(added) or 'none'}. Removed columns: {sorted(removed) or 'none'}."
        )


def validate_batch(rows: list[dict[str, Any]], model: type[BaseModel]) -> QuarantineResult:
    """Validate every row against model, then quarantine duplicate natural keys.

    Raises SchemaDriftError before validating anything if the batch's
    columns don't match the model - no partial load on schema drift.
    """
    check_for_schema_drift(rows, model)

    result = QuarantineResult(extracted_count=len(rows))
    validated: list[tuple[int, BaseModel]] = []

    for row_number, row in enumerate(rows, start=1):
        try:
            validated.append((row_number, model.model_validate(row)))
        except ValidationError as exc:
            result.rejected.append(
                RejectedRow(row_number=row_number, raw_row=row, reason="validation_error", detail=str(exc))
            )

    natural_key: tuple[str, ...] = model.NATURAL_KEY  # type: ignore[attr-defined]
    key_counts = Counter(
        tuple(getattr(record, field_name) for field_name in natural_key) for _, record in validated
    )

    for row_number, record in validated:
        key = tuple(getattr(record, field_name) for field_name in natural_key)
        if key_counts[key] > 1:
            result.rejected.append(
                RejectedRow(
                    row_number=row_number,
                    raw_row=record.model_dump(mode="json"),
                    reason="duplicate_natural_key",
                    detail=f"natural key {natural_key}={key} appears {key_counts[key]} times in this batch",
                )
            )
        else:
            result.loaded.append(record)

    return result
