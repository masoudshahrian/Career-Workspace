"""Markdown extractor: headings, list items, table rows and paragraphs."""

from __future__ import annotations

from pathlib import Path

from core.errors import EmptyFile
from core.models import Fact
from extractors.tabular import read_text


class MarkdownExtractor:
    name = "markdown"
    extensions = frozenset({".md", ".markdown"})

    def extract(self, path: Path) -> list[Fact]:
        text = read_text(path)
        facts: list[Fact] = []
        section = ""
        for line_no, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if not stripped:
                continue
            place = f"line {line_no}"
            if stripped.startswith("#"):
                section = stripped.lstrip("#").strip()
                facts.append(Fact(fact="md.heading", value=section,
                                  source_file=path.name, source_place=place))
            elif stripped.startswith(("- ", "* ", "+ ")) or stripped[:2].rstrip(".").isdigit():
                facts.append(Fact(fact="md.item", value=stripped.lstrip("-*+ ").strip(),
                                  source_file=path.name,
                                  source_place=f"{place} (section {section!r})"))
            elif stripped.startswith("|"):
                facts.append(Fact(fact="md.table_row", value=stripped,
                                  source_file=path.name,
                                  source_place=f"{place} (section {section!r})"))
            else:
                facts.append(Fact(fact="md.paragraph", value=stripped,
                                  source_file=path.name,
                                  source_place=f"{place} (section {section!r})"))
        if not facts:
            raise EmptyFile("markdown file is empty")
        return facts
