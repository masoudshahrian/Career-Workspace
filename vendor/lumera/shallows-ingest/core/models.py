"""Fact model and the exact output contract (ten columns)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from core.errors import FactValidationError

COLUMNS: tuple[str, ...] = (
    "fact",
    "value",
    "unit",
    "period_start",
    "period_end",
    "status",
    "source_file",
    "source_place",
    "stated_by",
    "stated_on",
)

FACT_STATUSES = frozenset(
    {"verified", "extracted", "corroborated", "conflicting", "uncertain", "rejected"}
)
SUMMARY_STATUSES = frozenset({"read", "refused"})

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$")


def _is_date_or_empty(value: str) -> bool:
    return value == "" or bool(_DATE_RE.match(value) or _DATETIME_RE.match(value))


@dataclass(frozen=True, slots=True)
class Fact:
    """One row of the facts CSV.

    File-summary rows use ``fact="file_summary"`` and status ``read``/``refused``;
    they are *not* counted as ordinary facts.
    """

    fact: str
    value: str = ""
    unit: str = ""
    period_start: str = ""
    period_end: str = ""
    status: str = "extracted"
    source_file: str = ""
    source_place: str = ""
    stated_by: str = ""
    stated_on: str = ""

    @property
    def is_summary(self) -> bool:
        return self.fact == "file_summary"

    def to_row(self) -> dict[str, str]:
        return {c: getattr(self, c) for c in COLUMNS}

    def validate(self) -> None:
        """Raise :class:`FactValidationError` if this row breaks the contract."""
        if not self.fact:
            raise FactValidationError("empty fact name")
        if self.is_summary:
            if self.status not in SUMMARY_STATUSES:
                raise FactValidationError(
                    f"file summary status must be one of {sorted(SUMMARY_STATUSES)}, got {self.status!r}"
                )
            if self.status == "refused" and self.value != "0":
                raise FactValidationError("a refused file summary must have value '0'")
        else:
            if self.status not in FACT_STATUSES:
                raise FactValidationError(f"unknown fact status {self.status!r}")
            if not self.source_file or not self.source_place:
                raise FactValidationError(
                    f"fact {self.fact!r} has no provenance (source_file/source_place)"
                )
        for name in ("period_start", "period_end", "stated_on"):
            if not _is_date_or_empty(getattr(self, name)):
                raise FactValidationError(
                    f"{name}={getattr(self, name)!r} is not YYYY-MM-DD[THH:MM]"
                )


def file_summary(source_file: str, fact_count: int, status: str, reason: str = "") -> Fact:
    """Build the per-file summary row required by the assignment."""
    if status == "read":
        return Fact(
            fact="file_summary",
            value=str(fact_count),
            unit="facts",
            status="read",
            source_file=source_file,
            source_place="entire file",
        )
    return Fact(
        fact="file_summary",
        value="0",
        unit="facts",
        status="refused",
        source_file=source_file,
        source_place=f"refused: {reason}" if reason else "refused",
    )
