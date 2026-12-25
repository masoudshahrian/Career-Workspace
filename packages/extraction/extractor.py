"""Deterministic CV extraction producing reviewable claims with evidence links.

The extractor is intentionally conservative: it never fabricates dates,
employers, degrees, or links. Every proposal points at the source block and
carries warnings when dates or structure are ambiguous.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Sequence

from .dates import DateRangeMatch, find_date_range, find_single_date
from .schema import (
    ENTRY_SECTION_BY_FIELD,
    ClaimValidationError,
    clean_text,
    normalize_skill_name,
    validate_claim_value,
)

EXTRACTOR_VERSION = "careerpilot-cv-rules-v2"
EXTRACTOR_METHOD = "deterministic_rule"
MAX_CLAIMS = 400
_DIGIT_TRANSLATION = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"
)

_SECTION_ALIASES: dict[str, tuple[str, ...]] = {
    "summary": (
        "summary",
        "professional summary",
        "profile",
        "profile summary",
        "about",
        "about me",
        "career summary",
        "career profile",
        "objective",
        "career objective",
        "overview",
        "خلاصه",
        "خلاصه پروفایل",
        "درباره من",
        "معرفی",
        "هدف شغلی",
        "پروفایل",
    ),
    "experience": (
        "experience",
        "experiences",
        "work experience",
        "professional experience",
        "employment",
        "employment history",
        "work history",
        "career history",
        "relevant experience",
        "professional background",
        "تجربه کاری",
        "سوابق کاری",
        "سابقه کاری",
        "تجربیات",
        "تجربیات کاری",
        "سابقه اشتغال",
    ),
    "education": (
        "education",
        "academic background",
        "academic history",
        "academics",
        "education & training",
        "educational background",
        "تحصیلات",
        "سوابق تحصیلی",
        "تحصیلات و آموزش",
        "آموزش",
    ),
    "skills": (
        "skills",
        "technical skills",
        "core skills",
        "key skills",
        "technologies",
        "skills & tools",
        "skills and tools",
        "tools & technologies",
        "competencies",
        "core competencies",
        "areas of expertise",
        "expertise",
        "مهارت‌ها",
        "مهارت ها",
        "مهارتها",
        "مهارت‌های فنی",
        "توانمندی‌ها",
        "تخصص‌ها",
    ),
    "projects": (
        "projects",
        "personal projects",
        "selected projects",
        "academic projects",
        "side projects",
        "key projects",
        "portfolio",
        "پروژه‌ها",
        "پروژه ها",
        "پروژه‌های منتخب",
        "نمونه پروژه‌ها",
    ),
    "certifications": (
        "certification",
        "certifications",
        "certificates",
        "certifications & licenses",
        "certificates & certifications",
        "licenses & certifications",
        "licenses and certifications",
        "licenses",
        "گواهینامه‌ها",
        "گواهینامه ها",
        "گواهی‌ها",
        "مدارک",
    ),
    "links": (
        "links",
        "profiles",
        "websites",
        "online profiles",
        "social links",
        "لینک‌ها",
        "پیوندها",
        "شبکه‌های اجتماعی",
    ),
}


def _normalize_line(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text or "")
    normalized = normalized.translate(_DIGIT_TRANSLATION)
    normalized = normalized.replace("\u00a0", " ").replace("،", ",").replace("؛", ";")
    return normalized.strip()


def _heading_key(text: str) -> str:
    cleaned = _normalize_line(text).lstrip("#").strip()
    cleaned = re.sub(r"^[\s•●▪◦*\-–—]+", "", cleaned)
    cleaned = re.sub(r"^\d+\s*[.)]\s*", "", cleaned)
    cleaned = re.sub(r"^[^\w\u0600-\u06FF]+", "", cleaned)
    cleaned = cleaned.replace("\u200c", " ").replace("\u200f", " ")
    cleaned = re.sub(r"\([^)]*\)", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip(" :.-–—|,").lower()


_ALIAS_TO_SECTION = {
    _heading_key(alias): section
    for section, aliases in _SECTION_ALIASES.items()
    for alias in aliases
}
_SORTED_ALIASES = tuple(
    sorted(_ALIAS_TO_SECTION.items(), key=lambda item: len(item[0]), reverse=True)
)

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(
    r"(?<![\w])(?:\+?\d{1,3}[\s.\-]?)?(?:\(?\d{2,4}\)?[\s.\-]?){2,4}\d{2,4}(?![\w])"
)
_URL_RE = re.compile(r"https?://[^\s<>()\"']+")
_BULLET_RE = re.compile(r"^[\s•●▪◦*\-]+")
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
_TITLE_RE = re.compile(
    r"\b(engineer|developer|programmer|manager|analyst|scientist|designer|consultant|"
    r"specialist|architect|lead|director|coordinator|assistant|officer|founder|"
    r"researcher|teacher|lecturer|intern|associate|administrator|technician|"
    r"strategist|marketer|accountant|writer|editor|professor|head|vp|president|owner)\b"
    r"|(?:مهندس|توسعه‌دهنده|برنامه‌نویس|مدیر|تحلیلگر|دانشمند|طراح|مشاور|متخصص|"
    r"کارشناس|پژوهشگر|دانشجو|کارآموز|استاد|معلم|همکار|رئیس|مؤسس|موسس)",
    re.IGNORECASE,
)
_COMPANY_RE = re.compile(
    r"\b(inc|inc\.|ltd|ltd\.|llc|corp|corp\.|corporation|company|co\.?|group|"
    r"technologies|technology|labs?|systems|solutions|studio|bank|university|"
    r"hospital|agency|consulting|services|foundation|institute)\b"
    r"|(?:شرکت|سازمان|گروه|موسسه|مؤسسه|آزمایشگاه|استودیو|آژانس|دانشگاه)",
    re.IGNORECASE,
)
_DEGREE_RE = re.compile(
    r"\b(b\.?sc|m\.?sc|b\.?a|m\.?a|b\.?eng|m\.?eng|bachelor|master|ph\.?d|"
    r"doctorate|doctor|diploma|associate|mba|bs|ms|bsc|msc)\b"
    r"|(?:کارشناسی|فوق\s*لیسانس|لیسانس|دکتری|فوق\s*دیپلم|دیپلم)",
    re.IGNORECASE,
)
_INSTITUTION_RE = re.compile(
    r"\b(university|college|institute|school|academy|polytechnic|faculty)\b"
    r"|(?:دانشگاه|مؤسسه|موسسه|دانشکده|مدرسه|هنرستان)",
    re.IGNORECASE,
)
_COMPONENT_SPLIT_RE = re.compile(
    r"\s+[|•]\s+|\s+[—–]\s+|\s+-\s+|\s+@\s+|\s+at\s+",
    re.IGNORECASE,
)
_LOCATION_LABEL_RE = re.compile(
    r"^(?:location|address|city|محل سکونت|آدرس|شهر)\s*:\s*(.+)$", re.IGNORECASE
)
_NAME_LABEL_RE = re.compile(
    r"^(?:full name|name|نام و نام خانوادگی|نام)\s*:\s*(.+)$", re.IGNORECASE
)
_HEADLINE_LABEL_RE = re.compile(
    r"^(?:headline|title|position|role|عنوان شغلی|سمت|شغل)\s*:\s*(.+)$",
    re.IGNORECASE,
)
_NON_NAME_LINES = frozenset(
    {
        "resume",
        "résumé",
        "curriculum vitae",
        "curriculum vitae (cv)",
        "cv",
        "bio",
        "biography",
        "profile",
        "personal information",
        "contact",
        "contact information",
        "رزومه",
        "رزومه کاری",
        "کارنامه",
    }
)


@dataclass(frozen=True)
class EvidenceBlock:
    id: Any
    page_number: int
    block_index: int
    kind: str
    source: str
    text: str
    confidence: float | None = None


@dataclass(frozen=True)
class ProposedClaim:
    field_path: str
    raw_value: str
    normalized_value: dict[str, Any]
    method: str = EXTRACTOR_METHOD
    confidence: float | None = None
    evidence_block_id: Any | None = None
    evidence_page: int | None = None
    evidence_block_index: int | None = None

    @property
    def warnings(self) -> tuple[str, ...]:
        values = self.normalized_value.get("warnings", [])
        if isinstance(values, (list, tuple)):
            return tuple(str(item) for item in values)
        return ()


@dataclass(frozen=True)
class ExtractionResult:
    claims: tuple[ProposedClaim, ...] = ()
    sections_found: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    extractor_version: str = EXTRACTOR_VERSION

    def claims_for_section(self, section: str) -> list[ProposedClaim]:
        prefix = f"{section}."
        return [claim for claim in self.claims if claim.field_path.startswith(prefix)]


@dataclass(frozen=True)
class _Line:
    text: str
    block: EvidenceBlock


@dataclass
class _ClaimBuilder:
    claims: list[ProposedClaim] = field(default_factory=list)
    skipped_invalid: int = 0

    def add(
        self,
        lines: Sequence[_Line],
        field_path: str,
        raw_value: str,
        normalized_value: dict[str, Any],
        *,
        confidence: float | None = None,
        method: str = EXTRACTOR_METHOD,
    ) -> ProposedClaim | None:
        if len(self.claims) >= MAX_CLAIMS or not lines:
            return None
        try:
            validated = validate_claim_value(field_path, normalized_value)
        except ClaimValidationError:
            self.skipped_invalid += 1
            return None
        first = lines[0].block
        claim = ProposedClaim(
            field_path=field_path,
            raw_value=clean_text(raw_value, max_length=8000),
            normalized_value=validated,
            method=method,
            confidence=confidence,
            evidence_block_id=first.id,
            evidence_page=first.page_number,
            evidence_block_index=first.block_index,
        )
        self.claims.append(claim)
        return claim


def _is_heading(text: str) -> str | None:
    cleaned = _normalize_line(text)
    if not cleaned or len(cleaned) > 80:
        return None
    key = _heading_key(text)
    if not key:
        return None
    exact = _ALIAS_TO_SECTION.get(key)
    if exact is not None:
        return exact
    if ":" in key or "," in key or ";" in key or key.endswith("."):
        return None
    for alias, section in _SORTED_ALIASES:
        if key.startswith(alias + " "):
            remainder = key[len(alias) :].strip()
            if len(remainder.split()) <= 2:
                return section
        if key.endswith(" " + alias):
            prefix = key[: -len(alias)].strip()
            if len(prefix.split()) <= 2:
                return section
    return None


def _split_sections(
    lines: list[_Line],
) -> tuple[list[_Line], dict[str, list[_Line]], list[str]]:
    header: list[_Line] = []
    sections: dict[str, list[_Line]] = {}
    order: list[str] = []
    current: str | None = None
    for line in lines:
        section = _is_heading(line.text)
        if section is not None:
            current = section
            if section not in sections:
                sections[section] = []
                order.append(section)
            continue
        if current is None:
            header.append(line)
        else:
            sections[current].append(line)
    return header, sections, order


def _extract_contact_and_header(
    all_lines: list[_Line],
    header_lines: list[_Line],
    builder: _ClaimBuilder,
) -> dict[str, Any]:
    found: dict[str, Any] = {}

    email_line: _Line | None = None
    for line in all_lines:
        match = _EMAIL_RE.search(line.text)
        if match:
            email_line = line
            claim = builder.add(
                [line],
                "contact.email",
                match.group(0),
                {"value": match.group(0).lower()},
                confidence=1.0,
            )
            if claim is not None:
                found["email"] = claim
            break

    phone_line: _Line | None = None
    for line in all_lines:
        if find_date_range(line.text) is not None:
            continue
        for match in _PHONE_RE.finditer(line.text):
            candidate = match.group(0).strip()
            digits = sum(ch.isdigit() for ch in candidate)
            if digits < 7 or digits > 15:
                continue
            if re.fullmatch(r"\d{4}\s*[-–—]\s*\d{4}", candidate):
                continue
            if _EMAIL_RE.search(candidate):
                continue
            phone_line = line
            claim = builder.add(
                [line],
                "contact.phone",
                candidate,
                {"value": re.sub(r"\s+", " ", candidate)},
                confidence=0.9,
            )
            if claim is not None:
                found["phone"] = claim
            break
        if phone_line is not None:
            break

    # Name, headline, and location come from the header above the first section.
    candidates: list[_Line] = []
    for line in header_lines:
        if _EMAIL_RE.search(line.text) or _URL_RE.search(line.text):
            continue
        if phone_line is not None and line is phone_line:
            continue
        candidates.append(line)

    name_line: _Line | None = None
    for line in candidates:
        match = _NAME_LABEL_RE.match(_normalize_line(line.text))
        if not match:
            continue
        value = clean_text(match.group(1), max_length=120)
        if not value:
            continue
        name_line = line
        claim = builder.add(
            [line],
            "contact.full_name",
            value,
            {"value": value},
            confidence=0.85,
        )
        if claim is not None:
            found["full_name"] = claim
        break

    if name_line is None:
        for line in candidates:
            text = clean_text(_normalize_line(line.text), max_length=120)
            if not text or find_date_range(text) is not None:
                continue
            if text.lower().strip(" :.-") in _NON_NAME_LINES:
                continue
            if re.match(r"^(?:page|صفحه)\s*\d+", text, re.IGNORECASE):
                continue
            if ":" in text:
                continue
            words = text.split()
            if not 2 <= len(words) <= 6:
                continue
            if len(text) > 80:
                continue
            name_line = line
            claim = builder.add(
                [line],
                "contact.full_name",
                text,
                {"value": text},
                confidence=0.75,
            )
            if claim is not None:
                found["full_name"] = claim
            break

    headline_done = False
    location_done = False
    for line in candidates:
        if line is name_line:
            continue
        text = clean_text(_normalize_line(line.text), max_length=300)
        if not text:
            continue
        if _NAME_LABEL_RE.match(text):
            continue
        location_match = _LOCATION_LABEL_RE.match(text)
        if location_match:
            if not location_done:
                claim = builder.add(
                    [line],
                    "contact.location",
                    location_match.group(1),
                    {"value": location_match.group(1)},
                    confidence=0.8,
                )
                if claim is not None:
                    found["location"] = claim
                    location_done = True
            continue
        headline_match = _HEADLINE_LABEL_RE.match(text)
        if headline_match:
            if not headline_done:
                value = clean_text(headline_match.group(1), max_length=120)
                if value:
                    claim = builder.add(
                        [line],
                        "profile.headline",
                        value,
                        {"value": value},
                        confidence=0.8,
                    )
                    if claim is not None:
                        found["headline"] = claim
                        headline_done = True
            continue
        if re.match(
            r"^(?:email|e-mail|phone|mobile|tel|website|ایمیل|تلفن|موبایل|وبسایت)\s*:",
            text,
            re.IGNORECASE,
        ):
            continue
        if _EMAIL_RE.search(text) or _URL_RE.search(text) or _YEAR_RE.search(text):
            continue
        if clean_text(text, max_length=120) == "":
            continue
        comma_parts = [part.strip() for part in text.split(",") if part.strip()]
        looks_location = (
            len(comma_parts) == 2
            and len(text) <= 80
            and not _TITLE_RE.search(text)
            and len(text.split()) <= 8
        )
        if looks_location and not location_done:
            claim = builder.add(
                [line],
                "contact.location",
                text,
                {"value": text},
                confidence=0.55,
            )
            if claim is not None:
                found["location"] = claim
                location_done = True
            continue
        if not headline_done and len(text) <= 120 and len(text.split()) <= 16:
            claim = builder.add(
                [line],
                "profile.headline",
                text,
                {"value": text},
                confidence=0.7,
            )
            if claim is not None:
                found["headline"] = claim
                headline_done = True
    return found


def _split_components(text: str) -> list[str]:
    text = clean_text(text, max_length=400)
    if not text:
        return []
    parts = [part.strip(" ,;:-–—") for part in _COMPONENT_SPLIT_RE.split(text)]
    parts = [part for part in parts if part]
    if len(parts) == 1 and "," in parts[0]:
        comma_parts = [part.strip() for part in parts[0].split(",") if part.strip()]
        if 2 <= len(comma_parts) <= 3 and all(len(part.split()) <= 8 for part in comma_parts):
            parts = comma_parts
    return parts


def _is_title(text: str) -> bool:
    return bool(_TITLE_RE.search(text))


def _is_company(text: str) -> bool:
    return bool(_COMPANY_RE.search(text))


def _parse_experience_header(header_texts: list[str]) -> dict[str, Any]:
    parts: list[str] = []
    for text in header_texts:
        parts.extend(_split_components(text))
    result: dict[str, Any] = {
        "company": None,
        "title": None,
        "location": None,
    }
    if not parts:
        return result
    if len(parts) >= 2:
        first, second = parts[0], parts[1]
        if _is_title(first) and not _is_title(second):
            title, company = first, second
        elif _is_title(second) and not _is_title(first):
            company, title = first, second
        elif _is_company(first) and not _is_company(second):
            company, title = first, second
        elif _is_company(second) and not _is_company(first):
            title, company = first, second
        else:
            company, title = first, second
        result["company"] = clean_text(company, max_length=300) or None
        result["title"] = clean_text(title, max_length=300) or None
        if len(parts) >= 3:
            result["location"] = clean_text(parts[2], max_length=255) or None
    else:
        text = parts[0]
        if _is_title(text) and not _is_company(text):
            result["title"] = clean_text(text, max_length=300) or None
        else:
            result["company"] = clean_text(text, max_length=300) or None
    return result


def _split_degree_field(text: str) -> tuple[str | None, str | None]:
    cleaned = clean_text(text, max_length=300)
    if not cleaned:
        return None, None
    match = re.match(r"^(?P<degree>.+?)\s+in\s+(?P<field>.+)$", cleaned, re.IGNORECASE)
    if match and _DEGREE_RE.search(match.group("degree")):
        return (
            clean_text(match.group("degree"), max_length=200) or None,
            clean_text(match.group("field"), max_length=200) or None,
        )
    if "," in cleaned:
        first, second = [part.strip() for part in cleaned.split(",", 1)]
        if _DEGREE_RE.search(first) and second:
            return clean_text(first, max_length=200) or None, clean_text(second, max_length=200) or None
    return cleaned or None, None


def _parse_education_header(header_texts: list[str]) -> dict[str, Any]:
    parts: list[str] = []
    for text in header_texts:
        parts.extend(_split_components(text))
    result: dict[str, Any] = {
        "institution": None,
        "degree": None,
        "field_of_study": None,
        "location": None,
    }
    if not parts:
        return result
    if len(parts) == 1:
        text = parts[0]
        if _DEGREE_RE.search(text) and not _INSTITUTION_RE.search(text):
            result["degree"], result["field_of_study"] = _split_degree_field(text)
        elif _INSTITUTION_RE.search(text) and not _DEGREE_RE.search(text):
            result["institution"] = clean_text(text, max_length=300) or None
        else:
            result["degree"], result["field_of_study"] = _split_degree_field(text)
        return result

    degree_index: int | None = None
    institution_index: int | None = None
    for index, part in enumerate(parts):
        if degree_index is None and _DEGREE_RE.search(part):
            degree_index = index
        elif institution_index is None and _INSTITUTION_RE.search(part):
            institution_index = index
    if degree_index is None and institution_index is None:
        institution_index, degree_index = 0, 1
    elif degree_index is None:
        degree_index = 1 if institution_index == 0 else 0
    elif institution_index is None:
        institution_index = 0 if degree_index == 1 else 1
    result["institution"] = clean_text(parts[institution_index], max_length=300) or None
    degree, field_of_study = _split_degree_field(parts[degree_index])
    result["degree"] = degree
    result["field_of_study"] = field_of_study
    if len(parts) >= 3:
        extra = [part for i, part in enumerate(parts[:3]) if i not in {degree_index, institution_index}]
        if extra:
            result["location"] = clean_text(extra[0], max_length=255) or None
    return result


def _date_fields(match: DateRangeMatch) -> dict[str, Any]:
    return {
        "start_raw": match.raw_start,
        "end_raw": match.raw_end,
        "start_year": match.start_year,
        "start_month": match.start_month,
        "end_year": match.end_year,
        "end_month": match.end_month,
        "is_current": match.is_current,
        "date_precision": match.date_precision,
        "warnings": list(match.warnings),
    }


def _empty_date_fields(warnings: list[str]) -> dict[str, Any]:
    return {
        "start_raw": None,
        "end_raw": None,
        "start_year": None,
        "start_month": None,
        "end_year": None,
        "end_month": None,
        "is_current": None,
        "date_precision": "unknown",
        "warnings": warnings,
    }


def _looks_like_header(text: str) -> bool:
    cleaned = clean_text(text, max_length=200)
    if not cleaned or len(cleaned) > 90:
        return False
    if _BULLET_RE.match(text):
        # A bullet line can still be a short title line; treat as description.
        return False
    if cleaned.endswith("."):
        return False
    words = cleaned.split()
    if len(words) > 12:
        return False
    return True


def _extract_timeline(
    lines: list[_Line],
    field_path: str,
    builder: _ClaimBuilder,
    section_warnings: list[str],
) -> None:
    if not lines:
        return
    anchors: list[tuple[int, DateRangeMatch]] = []
    for index, line in enumerate(lines):
        match = find_date_range(line.text)
        if match is not None:
            anchors.append((index, match))

    section = ENTRY_SECTION_BY_FIELD[field_path]
    if not anchors:
        # Group by source block; without date anchors each block is a low-confidence entry.
        groups: list[list[_Line]] = []
        for line in lines:
            if groups and groups[-1][0].block.id == line.block.id:
                groups[-1].append(line)
            else:
                groups.append([line])
        for group in groups:
            header_text = clean_text(group[0].text, max_length=400)
            remainder = [line.text for line in group[1:]]
            warnings = ["missing_date"]
            if any(_YEAR_RE.search(line.text) for line in group):
                warnings = ["ambiguous_date"]
            _emit_timeline_entry(
                group=group,
                field_path=field_path,
                section=section,
                header_texts=[header_text],
                description_lines=remainder,
                dates=_empty_date_fields(warnings),
                builder=builder,
                confidence=0.55,
            )
        return

    anchor_indices = [index for index, _match in anchors]
    header_starts: dict[int, int] = {}
    header_texts_by_anchor: dict[int, list[str]] = {}
    for position, (anchor_index, match) in enumerate(anchors):
        previous_anchor = anchor_indices[position - 1] if position > 0 else -1
        line_text = lines[anchor_index].text
        leftover = (
            line_text[: match.span_start] + " " + line_text[match.span_end:]
        ).strip(" -–—|,;:")
        header_indices: list[int] = []
        header_texts: list[str] = []
        if (
            leftover
            and re.search(r"[A-Za-z\u0600-\u06FF]", leftover)
            and len(leftover.split()) <= 10
        ):
            header_texts = [leftover]
            header_starts[anchor_index] = anchor_index
        else:
            cursor = anchor_index - 1
            while (
                cursor > previous_anchor
                and len(header_indices) < 2
                and _looks_like_header(lines[cursor].text)
            ):
                header_indices.insert(0, cursor)
                cursor -= 1
            if not header_indices and anchor_index - 1 > previous_anchor:
                # Keep one preceding line as a reviewable candidate rather than
                # silently losing the entry header.
                header_indices = [anchor_index - 1]
            header_texts = [lines[index].text for index in header_indices]
            header_starts[anchor_index] = header_indices[0] if header_indices else anchor_index
        header_texts_by_anchor[anchor_index] = header_texts

    for position, (anchor_index, match) in enumerate(anchors):
        start = header_starts[anchor_index]
        if position + 1 < len(anchors):
            end = header_starts[anchor_indices[position + 1]]
        else:
            end = len(lines)
        end = max(end, anchor_index + 1)
        group = lines[start:end]
        description_lines = [line.text for line in lines[anchor_index + 1 : end]]
        confidence = 0.9
        if match.warnings or match.date_precision == "unknown":
            confidence = 0.7
        _emit_timeline_entry(
            group=group,
            field_path=field_path,
            section=section,
            header_texts=header_texts_by_anchor[anchor_index],
            description_lines=description_lines,
            dates=_date_fields(match),
            builder=builder,
            confidence=confidence,
            section_warnings=section_warnings,
        )


def _emit_timeline_entry(
    *,
    group: list[_Line],
    field_path: str,
    section: str,
    header_texts: list[str],
    description_lines: list[str],
    dates: dict[str, Any],
    builder: _ClaimBuilder,
    confidence: float,
    section_warnings: list[str] | None = None,
) -> None:
    if not group:
        return
    description = clean_text("\n".join(description_lines), max_length=5000) or None
    normalized: dict[str, Any] = {"description": description}
    normalized.update(dates)
    if section == "experience":
        normalized.update(_parse_experience_header(header_texts))
    elif section == "education":
        normalized.update(_parse_education_header(header_texts))
    elif section == "project":
        joined_header = clean_text(" / ".join(header_texts), max_length=400)
        url_match = None
        for line in group:
            url_match = _URL_RE.search(line.text)
            if url_match:
                break
        url = url_match.group(0).rstrip(".,;:") if url_match else None
        name = joined_header
        if url:
            name = clean_text(name.replace(url, "").strip(" |,-–—\t"), max_length=300) or None
        if name and "/" in name and len(header_texts) > 1:
            # A second short header line is usually tech/context; keep it in description.
            extra = name.split(" / ", 1)[1]
            name = name.split(" / ", 1)[0]
            normalized["description"] = clean_text(
                "\n".join(part for part in (description, extra) if part), max_length=5000
            ) or None
        normalized["name"] = name
        normalized["url"] = url
    else:  # pragma: no cover - guarded by caller
        return
    if field_path == "experience.entry" and not (
        normalized.get("company") or normalized.get("title")
    ):
        if section_warnings is not None:
            section_warnings.append("entry_without_header_skipped")
        return
    if field_path == "education.entry" and not (
        normalized.get("institution") or normalized.get("degree")
    ):
        if section_warnings is not None:
            section_warnings.append("entry_without_header_skipped")
        return
    if field_path == "project.entry" and not normalized.get("name"):
        if section_warnings is not None:
            section_warnings.append("entry_without_header_skipped")
        return
    raw_value = "\n".join(line.text for line in group)
    builder.add(
        group,
        field_path,
        raw_value,
        normalized,
        confidence=confidence,
    )


def _extract_skills(lines: list[_Line], builder: _ClaimBuilder) -> None:
    seen: set[str] = set()
    for line in lines:
        text = _BULLET_RE.sub("", line.text).strip()
        if not text:
            continue
        category: str | None = None
        if ":" in text:
            prefix, remainder = text.split(":", 1)
            prefix_clean = clean_text(prefix, max_length=80)
            if prefix_clean and len(prefix_clean.split()) <= 5 and remainder.strip():
                category = prefix_clean
                text = remainder.strip()
        for raw_piece in re.split(r"[,;|•●▪\t]", text):
            name = clean_text(raw_piece, max_length=120)
            if not name or len(name) > 100:
                continue
            normalized_name = normalize_skill_name(name)
            if not normalized_name or normalized_name in seen:
                continue
            seen.add(normalized_name)
            builder.add(
                [line],
                "skill.entry",
                name,
                {
                    "name": name,
                    "normalized_name": normalized_name,
                    "category": category,
                },
                confidence=0.85,
            )


def _extract_certifications(lines: list[_Line], builder: _ClaimBuilder) -> None:
    for line in lines:
        text = _BULLET_RE.sub("", line.text).strip()
        if not text:
            continue
        date_match = find_single_date(text)
        work = text
        if date_match is not None:
            work = (text[: date_match.span_start] + " " + text[date_match.span_end :]).strip(
                " -–—|,;:()"
            )
        parts = _split_components(work)
        if not parts:
            if date_match is None:
                continue
            parts = [text]
        name = clean_text(parts[0], max_length=300)
        issuer = clean_text(parts[1], max_length=300) if len(parts) >= 2 else None
        if not name:
            continue
        warnings: list[str] = []
        if date_match is None:
            warnings.append("missing_date")
        else:
            warnings.extend(date_match.warnings)
        builder.add(
            [line],
            "certification.entry",
            text,
            {
                "name": name,
                "issuer": issuer or None,
                "issued_raw": date_match.raw if date_match else None,
                "issued_year": date_match.year if date_match else None,
                "issued_month": date_match.month if date_match else None,
                "warnings": warnings,
            },
            confidence=0.88 if date_match else 0.6,
        )


def _extract_links(all_lines: list[_Line], builder: _ClaimBuilder) -> None:
    seen: set[str] = set()
    for line in all_lines:
        for match in _URL_RE.finditer(line.text):
            url = match.group(0).rstrip(".,;:")
            if url in seen or len(url) > 2048:
                continue
            seen.add(url)
            prefix = line.text[: match.start()].strip(" -–—|,:;\t")
            label = clean_text(prefix, max_length=80) if prefix else ""
            if len(label.split()) > 10:
                label = ""
            builder.add(
                [line],
                "link.entry",
                line.text.strip(),
                {"label": label or url, "url": url},
                confidence=0.95,
            )


def _extract_summary(lines: list[_Line], builder: _ClaimBuilder) -> None:
    if not lines:
        return
    text = clean_text("\n".join(line.text for line in lines), max_length=5000)
    if not text:
        return
    builder.add(
        [lines[0]],
        "profile.summary",
        text,
        {"value": text},
        confidence=0.75,
    )


def _extract_unheaded_entries(
    lines: list[_Line],
    builder: _ClaimBuilder,
    warnings: list[str],
) -> None:
    """Fallback for CVs without recognizable section headings.

    Date-anchored blocks are classified as education or experience entries so
    an unstructured CV still yields reviewable, evidence-linked proposals.
    """

    anchors = [
        (index, match)
        for index, line in enumerate(lines)
        if (match := find_date_range(line.text)) is not None
    ]
    if not anchors:
        return
    anchor_indices = [index for index, _match in anchors]
    header_starts: dict[int, int] = {}
    header_texts_by_anchor: dict[int, list[str]] = {}
    for position, (anchor_index, match) in enumerate(anchors):
        previous_anchor = anchor_indices[position - 1] if position > 0 else -1
        line_text = lines[anchor_index].text
        leftover = (
            line_text[: match.span_start] + " " + line_text[match.span_end :]
        ).strip(" -–—|,;:")
        if (
            leftover
            and re.search(r"[A-Za-z\u0600-\u06FF]", leftover)
            and len(leftover.split()) <= 10
        ):
            header_texts = [leftover]
            header_starts[anchor_index] = anchor_index
        else:
            header_indices: list[int] = []
            cursor = anchor_index - 1
            while (
                cursor > previous_anchor
                and len(header_indices) < 2
                and _looks_like_header(lines[cursor].text)
            ):
                header_indices.insert(0, cursor)
                cursor -= 1
            if not header_indices and anchor_index - 1 > previous_anchor:
                header_indices = [anchor_index - 1]
            header_texts = [lines[index].text for index in header_indices]
            header_starts[anchor_index] = header_indices[0] if header_indices else anchor_index
        header_texts_by_anchor[anchor_index] = header_texts

    for position, (anchor_index, match) in enumerate(anchors):
        start = header_starts[anchor_index]
        if position + 1 < len(anchors):
            end = header_starts[anchor_indices[position + 1]]
        else:
            end = len(lines)
        end = max(end, anchor_index + 1)
        header_texts = header_texts_by_anchor[anchor_index]
        combined = " ".join(header_texts)
        if _DEGREE_RE.search(combined) or _INSTITUTION_RE.search(combined):
            field_path, section = "education.entry", "education"
        else:
            field_path, section = "experience.entry", "experience"
        _emit_timeline_entry(
            group=lines[start:end],
            field_path=field_path,
            section=section,
            header_texts=header_texts,
            description_lines=[line.text for line in lines[anchor_index + 1 : end]],
            dates=_date_fields(match),
            builder=builder,
            confidence=0.65,
            section_warnings=warnings,
        )


def extract_cv_claims(blocks: Sequence[EvidenceBlock]) -> ExtractionResult:
    """Extract deterministic proposals from ordered evidence blocks."""

    ordered = sorted(blocks, key=lambda block: (block.page_number, block.block_index))
    lines: list[_Line] = []
    for block in ordered:
        for raw_line in (block.text or "").splitlines():
            cleaned = _normalize_line(raw_line)
            if cleaned:
                lines.append(_Line(text=cleaned, block=block))
    if not lines:
        return ExtractionResult(warnings=("no_text",))

    header_lines, sections, order = _split_sections(lines)
    builder = _ClaimBuilder()
    warnings: list[str] = []

    _extract_contact_and_header(lines, header_lines, builder)
    _extract_summary(sections.get("summary", []), builder)
    _extract_timeline(
        sections.get("experience", []),
        "experience.entry",
        builder,
        warnings,
    )
    _extract_timeline(
        sections.get("education", []),
        "education.entry",
        builder,
        warnings,
    )
    _extract_timeline(
        sections.get("projects", []),
        "project.entry",
        builder,
        warnings,
    )
    _extract_skills(sections.get("skills", []), builder)
    _extract_certifications(sections.get("certifications", []), builder)
    _extract_links(lines, builder)
    if not order:
        _extract_unheaded_entries(lines, builder, warnings)

    if builder.skipped_invalid:
        warnings.append(f"skipped_invalid_claims:{builder.skipped_invalid}")
    if len(builder.claims) >= MAX_CLAIMS:
        warnings.append("claim_limit_reached")
    if not order:
        warnings.append("no_section_headings_detected")
    return ExtractionResult(
        claims=tuple(builder.claims),
        sections_found=tuple(order),
        warnings=tuple(warnings),
    )


__all__ = [
    "EXTRACTOR_METHOD",
    "EXTRACTOR_VERSION",
    "EvidenceBlock",
    "ExtractionResult",
    "MAX_CLAIMS",
    "ProposedClaim",
    "extract_cv_claims",
]
