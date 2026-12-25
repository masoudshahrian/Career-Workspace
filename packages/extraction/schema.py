"""Validation and normalization for reviewable profile claim values."""

from __future__ import annotations

import re
from typing import Any

SCALAR_FIELDS: dict[str, int] = {
    "contact.full_name": 200,
    "contact.email": 320,
    "contact.phone": 64,
    "contact.location": 255,
    "profile.headline": 300,
    "profile.summary": 5000,
}

ENTRY_SECTIONS: dict[str, tuple[str, ...]] = {
    "experience.entry": (
        "company",
        "title",
        "location",
        "description",
        "start_raw",
        "end_raw",
        "start_year",
        "start_month",
        "end_year",
        "end_month",
        "is_current",
        "date_precision",
        "warnings",
    ),
    "education.entry": (
        "institution",
        "degree",
        "field_of_study",
        "location",
        "description",
        "start_raw",
        "end_raw",
        "start_year",
        "start_month",
        "end_year",
        "end_month",
        "is_current",
        "date_precision",
        "warnings",
    ),
    "project.entry": (
        "name",
        "description",
        "url",
        "start_raw",
        "end_raw",
        "start_year",
        "start_month",
        "end_year",
        "end_month",
        "is_current",
        "date_precision",
        "warnings",
    ),
    "certification.entry": (
        "name",
        "issuer",
        "issued_raw",
        "issued_year",
        "issued_month",
        "warnings",
    ),
    "skill.entry": ("name", "normalized_name", "category"),
    "link.entry": ("label", "url"),
}

ENTRY_SECTION_BY_FIELD: dict[str, str] = {
    "experience.entry": "experience",
    "education.entry": "education",
    "project.entry": "project",
    "certification.entry": "certification",
    "skill.entry": "skill",
    "link.entry": "link",
}

DATE_KEYS = (
    "start_raw",
    "end_raw",
    "start_year",
    "start_month",
    "end_year",
    "end_month",
    "is_current",
    "date_precision",
)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_URL_RE = re.compile(r"^https?://[^\s]+$")
_PHONE_RE = re.compile(r"^[0-9+().\-\s]{5,64}$")
_PRECISIONS = frozenset({"year", "month", "unknown"})


class ClaimValidationError(ValueError):
    """Raised when a claim field path or value is invalid for review storage."""


def _normalize_text(value: Any) -> str:
    if value is None:
        return ""
    text = _CONTROL_RE.sub("", str(value)).replace("\r\n", "\n").replace("\r", "\n")
    text = "\n".join(line.strip() for line in text.split("\n"))
    return re.sub(r"[ \t]+", " ", text).strip()


def clean_text(value: Any, *, max_length: int = 5000) -> str:
    return _normalize_text(value)[:max_length]


def normalize_skill_name(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().lower()


def _coerce_int(value: Any, label: str) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ClaimValidationError(f"{label} must be an integer")
    if isinstance(value, float) and not value.is_integer():
        raise ClaimValidationError(f"{label} must be an integer")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ClaimValidationError(f"{label} must be an integer") from exc


def _validate_date_fields(result: dict[str, Any]) -> None:
    start_year = _coerce_int(result.get("start_year"), "start_year")
    end_year = _coerce_int(result.get("end_year"), "end_year")
    start_month = _coerce_int(result.get("start_month"), "start_month")
    end_month = _coerce_int(result.get("end_month"), "end_month")
    is_current = result.get("is_current")
    if is_current is not None and not isinstance(is_current, bool):
        raise ClaimValidationError("is_current must be a boolean or null")
    for label, value in (("start_year", start_year), ("end_year", end_year)):
        if value is not None and not 1900 <= value <= 2100:
            raise ClaimValidationError(f"{label} is out of range")
    for label, value in (("start_month", start_month), ("end_month", end_month)):
        if value is not None and not 1 <= value <= 12:
            raise ClaimValidationError(f"{label} is out of range")
    if start_month is not None and start_year is None:
        raise ClaimValidationError("start_month requires start_year")
    if end_month is not None and end_year is None:
        raise ClaimValidationError("end_month requires end_year")
    if is_current:
        if end_year is not None or end_month is not None:
            raise ClaimValidationError("current entries must not have end year/month")
        result["start_raw"] = clean_text(result.get("start_raw"), max_length=64) or None
        if result.get("end_raw") is not None:
            result["end_raw"] = clean_text(result.get("end_raw"), max_length=64) or None
    warnings = result.get("warnings")
    if warnings is None:
        warnings = []
    elif isinstance(warnings, (list, tuple)):
        warnings = [clean_text(item, max_length=64) for item in warnings if clean_text(item)][:20]
    else:
        raise ClaimValidationError("warnings must be a list of strings")
    if start_year is not None and end_year is not None:
        if (end_year, end_month or 0) < (start_year, start_month or 0):
            # Inverted ranges are preserved verbatim and flagged for review rather
            # than silently corrected or rejected.
            if "end_before_start" not in warnings:
                warnings.append("end_before_start")
    precision = result.get("date_precision")
    if precision is None:
        precision = "unknown"
    if precision not in _PRECISIONS:
        raise ClaimValidationError("date_precision must be year, month, or unknown")
    if precision == "month" and (start_year is None or start_month is None):
        raise ClaimValidationError("month precision requires start year and month")
    if precision == "unknown" and any(
        value is not None for value in (start_year, start_month, end_year, end_month)
    ):
        raise ClaimValidationError("known dates require year or month precision")
    result["date_precision"] = precision
    result["start_year"] = start_year
    result["end_year"] = end_year
    result["start_month"] = start_month
    result["end_month"] = end_month
    result["is_current"] = is_current
    result["warnings"] = warnings


def validate_claim_value(field_path: str, normalized_value: Any) -> dict[str, Any]:
    """Validate and canonicalize a scalar or section-entry claim value.

    Returns a new JSON-serializable dict. Raises ClaimValidationError for
    unknown field paths, unknown keys, invalid dates, or empty values.
    """

    if not isinstance(field_path, str) or not field_path:
        raise ClaimValidationError("field_path is required")

    if field_path in SCALAR_FIELDS:
        max_length = SCALAR_FIELDS[field_path]
        if isinstance(normalized_value, dict):
            if set(normalized_value) - {"value"}:
                raise ClaimValidationError("scalar claims only accept a 'value' key")
            raw_value = normalized_value.get("value")
        else:
            raw_value = normalized_value
        value = _normalize_text(raw_value)
        if not value:
            raise ClaimValidationError("value must not be empty")
        if len(value) > max_length:
            raise ClaimValidationError("value is too long")
        if field_path == "contact.email":
            value = value.lower()
            if not _EMAIL_RE.match(value):
                raise ClaimValidationError("invalid email address")
        elif field_path == "contact.phone":
            if not _PHONE_RE.match(value) or sum(ch.isdigit() for ch in value) < 7:
                raise ClaimValidationError("invalid phone number")
        return {"value": value}

    allowed = ENTRY_SECTIONS.get(field_path)
    if allowed is None:
        raise ClaimValidationError("unsupported field_path")
    if not isinstance(normalized_value, dict):
        raise ClaimValidationError("normalized_value must be an object for section entries")
    unknown = set(normalized_value) - set(allowed)
    if unknown:
        raise ClaimValidationError(f"unsupported keys: {', '.join(sorted(unknown))}")

    result: dict[str, Any] = {}
    for key in allowed:
        value = normalized_value.get(key)
        if key in {"warnings"}:
            continue
        if key in {
            "start_year",
            "start_month",
            "end_year",
            "end_month",
            "is_current",
            "date_precision",
        }:
            result[key] = value
            continue
        if key in {"start_raw", "end_raw", "issued_raw", "url"}:
            limit = 2048 if key == "url" else 64
        elif key == "description":
            limit = 5000
        elif key == "category":
            limit = 100
        elif key in {"location", "label", "issuer", "degree", "field_of_study", "company", "title", "institution", "name"}:
            limit = 300
        else:
            limit = 500
        cleaned = _normalize_text(value)
        if len(cleaned) > limit:
            raise ClaimValidationError(f"{key} is too long")
        result[key] = cleaned or None
    if "warnings" in allowed:
        result["warnings"] = normalized_value.get("warnings", [])

    if "url" in allowed and result.get("url"):
        if len(result["url"]) > 2048 or not _URL_RE.match(result["url"]):
            raise ClaimValidationError("url must start with http:// or https://")
    if field_path in {"experience.entry", "education.entry", "project.entry"}:
        _validate_date_fields(result)
        result["warnings"] = list(result.get("warnings", []))
        if field_path == "experience.entry" and not (result.get("company") or result.get("title")):
            raise ClaimValidationError("experience requires company or title")
        if field_path == "education.entry" and not (
            result.get("institution") or result.get("degree")
        ):
            raise ClaimValidationError("education requires institution or degree")
        if field_path == "project.entry" and not result.get("name"):
            raise ClaimValidationError("project requires name")
    elif field_path == "certification.entry":
        issued_year = _coerce_int(result.get("issued_year"), "issued_year")
        issued_month = _coerce_int(result.get("issued_month"), "issued_month")
        if issued_year is not None and not 1900 <= issued_year <= 2100:
            raise ClaimValidationError("issued_year is out of range")
        if issued_month is not None and not 1 <= issued_month <= 12:
            raise ClaimValidationError("issued_month is out of range")
        if issued_month is not None and issued_year is None:
            raise ClaimValidationError("issued_month requires issued_year")
        result["issued_year"] = issued_year
        result["issued_month"] = issued_month
        warnings = result.get("warnings")
        if warnings is None:
            warnings = []
        elif not isinstance(warnings, (list, tuple)):
            raise ClaimValidationError("warnings must be a list of strings")
        result["warnings"] = [clean_text(item, max_length=64) for item in warnings if clean_text(item)][:20]
        if not result.get("name"):
            raise ClaimValidationError("certification requires name")
    elif field_path == "skill.entry":
        if not result.get("name"):
            raise ClaimValidationError("skill requires name")
        if not result.get("normalized_name"):
            result["normalized_name"] = normalize_skill_name(result["name"])
        else:
            result["normalized_name"] = normalize_skill_name(result["normalized_name"])
    elif field_path == "link.entry":
        if not result.get("url"):
            raise ClaimValidationError("link requires url")
        if not _URL_RE.match(result["url"]):
            raise ClaimValidationError("url must start with http:// or https://")
        if not result.get("label"):
            result["label"] = result["url"]
    return result


def is_supported_field_path(field_path: str) -> bool:
    return field_path in SCALAR_FIELDS or field_path in ENTRY_SECTIONS


__all__ = [
    "DATE_KEYS",
    "ENTRY_SECTIONS",
    "ENTRY_SECTION_BY_FIELD",
    "SCALAR_FIELDS",
    "ClaimValidationError",
    "clean_text",
    "is_supported_field_path",
    "normalize_skill_name",
    "validate_claim_value",
]
