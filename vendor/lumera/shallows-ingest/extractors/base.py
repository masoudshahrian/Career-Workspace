"""Extractor interface."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from core.models import Fact


class Extractor(Protocol):
    """Turns one file into facts. Must raise an IngestError subclass when the
    file cannot be processed (so the pipeline can write a refused summary)."""

    name: str
    extensions: frozenset[str]

    def extract(self, path: Path) -> list[Fact]:
        ...
