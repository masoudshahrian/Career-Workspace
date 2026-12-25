"""Deterministic CV extraction and claim-value validation (Phase 3)."""

from __future__ import annotations

from .dates import (
    DateRangeMatch,
    ParsedDate,
    SingleDateMatch,
    find_date_range,
    find_single_date,
    parse_date_token,
)
from .extractor import (
    EXTRACTOR_METHOD,
    EXTRACTOR_VERSION,
    MAX_CLAIMS,
    EvidenceBlock,
    ExtractionResult,
    ProposedClaim,
    extract_cv_claims,
)
from .schema import (
    ENTRY_SECTIONS,
    ENTRY_SECTION_BY_FIELD,
    SCALAR_FIELDS,
    ClaimValidationError,
    clean_text,
    is_supported_field_path,
    normalize_skill_name,
    validate_claim_value,
)

__all__ = [
    "DateRangeMatch",
    "ENTRY_SECTIONS",
    "ENTRY_SECTION_BY_FIELD",
    "EXTRACTOR_METHOD",
    "EXTRACTOR_VERSION",
    "EvidenceBlock",
    "ExtractionResult",
    "MAX_CLAIMS",
    "ParsedDate",
    "ProposedClaim",
    "SCALAR_FIELDS",
    "ClaimValidationError",
    "SingleDateMatch",
    "clean_text",
    "extract_cv_claims",
    "find_date_range",
    "find_single_date",
    "is_supported_field_path",
    "normalize_skill_name",
    "parse_date_token",
    "validate_claim_value",
]
