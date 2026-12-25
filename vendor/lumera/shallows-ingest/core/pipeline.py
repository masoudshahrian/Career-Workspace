"""Orchestration: discover -> extract -> validate -> summarise -> write."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from core.discovery import discover_files
from core.errors import IngestError, UnsupportedFormat
from core.models import Fact, file_summary
from core.registry import Registry, default_extractors
from core.serialization import write_facts_csv


@dataclass
class FileOutcome:
    path: Path
    status: str  # read | refused
    fact_count: int = 0
    reason: str = ""


@dataclass
class IngestResult:
    input_folder: Path
    output_csv: Path
    outcomes: list[FileOutcome] = field(default_factory=list)
    facts: list[Fact] = field(default_factory=list)
    summaries: list[Fact] = field(default_factory=list)

    @property
    def read_files(self) -> list[FileOutcome]:
        return [o for o in self.outcomes if o.status == "read"]

    @property
    def refused_files(self) -> list[FileOutcome]:
        return [o for o in self.outcomes if o.status == "refused"]

    @property
    def ok(self) -> bool:
        return bool(self.read_files)


def ingest_folder(
    input_folder: Path,
    output_csv: Path,
    *,
    registry: Registry | None = None,
) -> IngestResult:
    """Process every file under *input_folder* and write *output_csv*.

    A broken file never aborts the run: it gets a ``refused`` summary row
    with the reason. Unsupported extensions are refused explicitly.
    """
    input_folder = Path(input_folder)
    output_csv = Path(output_csv)
    registry = registry or Registry(default_extractors())
    result = IngestResult(input_folder=input_folder, output_csv=output_csv)

    for path in discover_files(input_folder):
        try:
            extractor = registry.for_path(path)
            if extractor is None:
                raise UnsupportedFormat(
                    f"unsupported format {path.suffix!r} "
                    f"(supported: {', '.join(registry.extensions)})"
                )
            file_facts = extractor.extract(path)
            for fact in file_facts:
                fact.validate()
        except IngestError as exc:
            result.outcomes.append(FileOutcome(path, "refused", reason=str(exc)))
            result.summaries.append(file_summary(path.name, 0, "refused", reason=str(exc)))
            continue
        except OSError as exc:
            reason = f"read error: {exc.__class__.__name__}: {exc}"
            result.outcomes.append(FileOutcome(path, "refused", reason=reason))
            result.summaries.append(file_summary(path.name, 0, "refused", reason=reason))
            continue
        result.facts.extend(file_facts)
        result.outcomes.append(FileOutcome(path, "read", fact_count=len(file_facts)))
        result.summaries.append(file_summary(path.name, len(file_facts), "read"))

    write_facts_csv(output_csv, result.facts + result.summaries)
    return result
