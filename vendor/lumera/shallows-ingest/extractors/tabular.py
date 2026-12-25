"""Generic delimited-table (CSV/TSV) extractor.

Works with ``;``, ``,``, tab or ``|`` separated files, any encoding of the
common set, mixed date formats and mixed decimal separators. Column meanings
are recognised from header synonyms when possible; every other cell still
becomes a fact under ``table.<column>`` so nothing is silently dropped.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from core.errors import EmptyFile, UnreadableFile
from core.models import Fact
from core.normalize import parse_date, parse_number, slug

_ENCODINGS = ("utf-8-sig", "utf-8", "cp1252", "latin-1")

# header synonym -> semantic role
_ROLES: dict[str, str] = {
    "posting date": "date", "date": "date", "datum": "date", "day": "date",
    "qty": "quantity", "quantity": "quantity", "menge": "quantity", "amount": "quantity",
    "uom": "unit", "unit": "unit", "einheit": "unit",
    "material": "product_code", "product": "product_code", "artikel": "product_code",
    "material description": "product_name", "description": "product_name",
    "product name": "product_name",
    "line": "line", "plant batch": "batch", "batch": "batch",
    "prod. order": "order_id", "order": "order_id", "order id": "order_id",
    "entered by": "entered_by", "user": "entered_by", "speaker": "entered_by",
    "price": "price", "price ($)": "price", "new price ($)": "price",
    "min. order": "min_order", "lead time (days)": "lead_time_days",
    "code": "code", "customer": "party", "supplier": "party",
}

_ROLE_KEYS = {
    "quantity": "table.quantity",
    "price": "table.price",
    "min_order": "table.min_order",
    "lead_time_days": "table.lead_time_days",
    "product_code": "table.product_code",
    "product_name": "table.product_name",
    "line": "table.line",
    "batch": "table.batch",
    "order_id": "table.order_id",
    "code": "table.code",
    "party": "table.party",
}


def read_text(path: Path) -> str:
    """Read a text file trying the common encodings; raise UnreadableFile."""
    raw = path.read_bytes()
    for encoding in _ENCODINGS:
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise UnreadableFile(f"cannot decode {path.name} as any of {_ENCODINGS}")


def _sniff_delimiter(sample: str) -> str:
    try:
        return csv.Sniffer().sniff(sample, delimiters=";,\t|").delimiter
    except csv.Error:
        counts = {d: sample.count(d) for d in (";", ",", "\t", "|")}
        best = max(counts, key=counts.get)
        return best if counts[best] > 0 else ","


class TabularExtractor:
    name = "tabular"
    extensions = frozenset({".csv", ".tsv", ".txt_table"})

    def extract(self, path: Path) -> list[Fact]:
        text = read_text(path)
        if not text.strip():
            raise EmptyFile("table file is empty")
        delimiter = _sniff_delimiter(text[:4096])
        rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
        rows = [r for r in rows if any(cell.strip() for cell in r)]
        if len(rows) < 2:
            raise EmptyFile("table has no data rows")
        header = [h.strip() for h in rows[0]]
        roles = [_ROLES.get(h.lower(), "") for h in header]

        facts: list[Fact] = []
        seen_rows: dict[tuple[str, ...], int] = {}
        for line_no, row in enumerate(rows[1:], start=2):
            place = f"row {line_no}"
            key = tuple(c.strip() for c in row)
            if key in seen_rows:
                place = f"row {line_no} (duplicate of row {seen_rows[key]})"
            else:
                seen_rows[key] = line_no

            iso_date, date_note = "", ""
            for idx, role in enumerate(roles):
                if role == "date" and idx < len(row) and row[idx].strip():
                    try:
                        iso_date, ambiguous = parse_date(row[idx])
                        date_note = " (ambiguous day/month order; day-first assumed)" if ambiguous else ""
                    except ValueError:
                        date_note = f" (unparseable date {row[idx]!r})"
                    break

            for idx, raw_cell in enumerate(row):
                cell = raw_cell.strip()
                if not cell:
                    continue
                header_name = header[idx] if idx < len(header) else f"col{idx + 1}"
                role = roles[idx] if idx < len(roles) else ""
                stated_by = ""
                if "entered_by" in roles:
                    j = roles.index("entered_by")
                    if j < len(row):
                        stated_by = row[j].strip()
                if role == "date":
                    continue  # the date lives in period_start of every row
                value, note = parse_number(cell)
                if role in _ROLE_KEYS and value is not None:
                    facts.append(Fact(
                        fact=_ROLE_KEYS[role], value=value,
                        unit=row[roles.index("unit")].strip() if "unit" in roles and roles.index("unit") < len(row) else "",
                        period_start=iso_date, status="extracted",
                        source_file=path.name,
                        source_place=f"{place}, column {header_name!r}{date_note}{'; ' + note if note and note not in ('empty',) else ''}",
                        stated_by=stated_by, stated_on=iso_date,
                    ))
                elif role in ("entered_by", "unit") and not _ROLE_KEYS.get(role):
                    # provenance-ish columns are folded into source_place of siblings
                    continue
                else:
                    facts.append(Fact(
                        fact=f"table.{slug(header_name)}",
                        value=cell, period_start=iso_date, status="extracted",
                        source_file=path.name,
                        source_place=f"{place}, column {header_name!r}{date_note}",
                        stated_by=stated_by, stated_on=iso_date,
                    ))
        if not facts:
            raise EmptyFile("no non-empty cells in the table")
        return facts
