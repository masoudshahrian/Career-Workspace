"""CSV serialisation of facts."""

from __future__ import annotations

import csv
from pathlib import Path

from core.models import COLUMNS, Fact


def write_facts_csv(path: Path, facts: list[Fact]) -> None:
    """Write facts (and file summaries, in the same table) deterministically."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(COLUMNS), extrasaction="ignore")
        writer.writeheader()
        for fact in facts:
            writer.writerow(fact.to_row())


def read_facts_csv(path: Path) -> list[dict[str, str]]:
    with Path(path).open("r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))
