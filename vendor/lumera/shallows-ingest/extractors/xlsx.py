"""Generic Excel (.xlsx/.xlsm) extractor.

Handles multiple sheets, section header rows, key/value sheets and empty
cells. Every non-empty cell becomes a fact:

* key/value rows (text in column A, value in column B) -> ``sheet.<label>``
* table rows under a header row -> ``sheet.<header>`` with the row number

Formulas are read with ``data_only=True`` so the stored result is used, never
a guess.
"""

from __future__ import annotations

from pathlib import Path

from core.errors import EmptyFile, UnreadableFile
from core.models import Fact
from core.normalize import parse_number, slug


class XlsxExtractor:
    name = "xlsx"
    extensions = frozenset({".xlsx", ".xlsm"})

    def extract(self, path: Path) -> list[Fact]:
        try:
            import openpyxl
        except ImportError as exc:  # pragma: no cover - dependency present in CI
            raise UnreadableFile(f"openpyxl not installed: {exc}") from exc
        try:
            wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
        except Exception as exc:
            raise UnreadableFile(f"cannot open workbook: {exc.__class__.__name__}: {exc}") from exc

        facts: list[Fact] = []
        try:
            for ws in wb.worksheets:
                facts.extend(self._sheet_facts(ws, path.name))
        finally:
            wb.close()
        if not facts:
            raise EmptyFile("workbook contains no non-empty cells")
        return facts

    def _sheet_facts(self, ws, file_name: str) -> list[Fact]:
        facts: list[Fact] = []
        header: list[str] = []
        for row_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
            cells = [(i, str(v).strip()) for i, v in enumerate(row) if v is not None and str(v).strip() != ""]
            if not cells:
                continue
            # a row of pure text repeated across a wide row starts a section
            if len(cells) >= 2:
                header = [c[1] for c in cells]
            for col_idx, value in cells:
                if row_idx == 1 and len(cells) == 1:
                    header = []
                label = (
                    header[col_idx]
                    if header and col_idx < len(header)
                    else f"col{col_idx + 1}"
                )
                if len(cells) == 1 and col_idx == 0:
                    # section title or free text
                    facts.append(Fact(
                        fact=f"sheet.{slug(ws.title)}.text", value=value,
                        source_file=file_name,
                        source_place=f"sheet {ws.title!r}, cell A{row_idx}",
                    ))
                    header = []
                    continue
                number, _note = parse_number(value)
                if number is not None and len(cells) > 1:
                    facts.append(Fact(
                        fact=f"sheet.{slug(ws.title)}.{slug(label)}", value=number,
                        source_file=file_name,
                        source_place=f"sheet {ws.title!r}, cell {_col_letter(col_idx)}{row_idx} (raw {value!r})",
                    ))
                else:
                    facts.append(Fact(
                        fact=f"sheet.{slug(ws.title)}.{slug(label)}", value=value,
                        source_file=file_name,
                        source_place=f"sheet {ws.title!r}, cell {_col_letter(col_idx)}{row_idx}",
                    ))
        return facts


def _col_letter(index: int) -> str:
    letters = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        letters = chr(65 + rem) + letters
    return letters
