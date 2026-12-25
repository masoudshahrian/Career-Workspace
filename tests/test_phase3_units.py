from __future__ import annotations

import pytest

from extraction import (
    ENTRY_SECTIONS,
    EXTRACTOR_VERSION,
    SCALAR_FIELDS,
    ClaimValidationError,
    EvidenceBlock,
    extract_cv_claims,
    find_date_range,
    find_single_date,
    validate_claim_value,
)


def _block(block_id: str, text: str, *, page: int = 1, index: int = 0, kind: str = "paragraph", source: str = "text_layer", confidence: float | None = None) -> EvidenceBlock:
    return EvidenceBlock(
        id=block_id,
        page_number=page,
        block_index=index,
        kind=kind,
        source=source,
        text=text,
        confidence=confidence,
    )


def _synthetic_cv() -> list[EvidenceBlock]:
    return [
        _block(
            "b0",
            "Jane Example\n"
            "Software Engineer\n"
            "jane@example.test | +1 555 010 1234\n"
            "Location: Tehran, Iran\n"
            "https://example.test/portfolio",
            index=0,
        ),
        _block("b1", "Professional Summary", index=1, kind="heading"),
        _block("b2", "Engineer building reliable document systems.", index=2),
        _block("b3", "Experience", index=3, kind="heading"),
        _block("b4", "Software Engineer | Example Co\nJan 2020 - Present\nBuilt review workflows.", index=4),
        _block("b5", "Junior Developer — Sample Labs\n2018 - 2019\nMaintained services.", index=5),
        _block("b6", "Education", index=6, kind="heading"),
        _block("b7", "B.Sc. in Computer Science | Example University\n2014 - 2018", index=7),
        _block("b8", "Skills", index=8, kind="heading"),
        _block("b9", "Languages: Python, SQL\nCloud: Docker | AWS", index=9),
        _block("b10", "Projects", index=10, kind="heading"),
        _block("b11", "Evidence Viewer | https://example.test/project\n2021 - 2022\nShows source blocks.", index=11),
        _block("b12", "Certifications", index=12, kind="heading"),
        _block("b13", "Example Certified Engineer - Example Org - Mar 2023", index=13),
    ]


def test_date_range_parser_preserves_raw_precision_and_never_fabricates_days() -> None:
    present = find_date_range("Jan 2020 - Present")
    assert present is not None
    assert present.raw_start == "Jan 2020" and present.raw_end == "Present"
    assert present.start_year == 2020 and present.start_month == 1
    assert present.end_year is None and present.end_month is None
    assert present.is_current is True and present.date_precision == "month"
    assert present.warnings == ()

    years = find_date_range("Example Co 2020 - 2024")
    assert years is not None
    assert years.start_year == 2020 and years.end_year == 2024
    assert years.start_month is None and years.end_month is None
    assert years.date_precision == "year" and years.is_current is None

    numeric_month = find_date_range("03/2021 - 05/2022")
    assert numeric_month is not None
    assert numeric_month.raw_start == "03/2021" and numeric_month.raw_end == "05/2022"
    assert (numeric_month.start_year, numeric_month.start_month) == (2021, 3)
    assert (numeric_month.end_year, numeric_month.end_month) == (2022, 5)
    assert numeric_month.date_precision == "month"

    iso_month = find_date_range("2020/03 to 2022/05")
    assert iso_month is not None
    assert (iso_month.start_year, iso_month.start_month) == (2020, 3)
    assert (iso_month.end_year, iso_month.end_month) == (2022, 5)

    dotted = find_date_range("2020.03 - 2022.05")
    assert dotted is not None
    assert (dotted.start_year, dotted.start_month) == (2020, 3)
    assert (dotted.end_year, dotted.end_month) == (2022, 5)

    persian = find_date_range("ژانویه ۲۰۲۰ - تا کنون")
    assert persian is not None
    assert (persian.start_year, persian.start_month) == (2020, 1)
    assert persian.is_current is True
    assert persian.date_precision == "month"

    inverted = find_date_range("2024 - 2020")
    assert inverted is not None
    assert inverted.raw_start == "2024" and inverted.raw_end == "2020"
    assert "end_before_start" in inverted.warnings

    assert find_date_range("Spring 2020") is None
    assert find_date_range("Jan 2020") is None

    single = find_single_date("Example Cert - Mar 2023")
    assert single is not None and single.raw == "Mar 2023"
    assert (single.year, single.month, single.precision) == (2023, 3, "month")
    assert find_single_date("Example Cert - 2024").year == 2024


def test_claim_value_validation_rejects_unknown_fields_and_invalid_dates() -> None:
    assert set(SCALAR_FIELDS) >= {"contact.email", "contact.full_name", "profile.summary"}
    assert "experience.entry" in ENTRY_SECTIONS
    with pytest.raises(ClaimValidationError):
        validate_claim_value("contact.passport", {"value": "X"})
    with pytest.raises(ClaimValidationError):
        validate_claim_value("contact.email", {"value": "not-an-email"})
    with pytest.raises(ClaimValidationError):
        validate_claim_value("contact.phone", {"value": "abc"})
    with pytest.raises(ClaimValidationError):
        validate_claim_value("link.entry", {"label": "X", "url": "ftp://example.test"})
    with pytest.raises(ClaimValidationError):
        validate_claim_value("skill.entry", {"name": ""})
    with pytest.raises(ClaimValidationError):
        validate_claim_value("experience.entry", {"company": "Example Co", "unknown": "x"})

    assert validate_claim_value("contact.email", {"value": "Jane@Example.Test"}) == {
        "value": "jane@example.test"
    }
    cleaned_experience = validate_claim_value(
        "experience.entry",
        {
            "company": " Example Co ",
            "title": "Engineer",
            "start_raw": "Jan 2020",
            "end_raw": "Present",
            "start_year": 2020,
            "start_month": 1,
            "end_year": None,
            "end_month": None,
            "is_current": True,
            "date_precision": "month",
            "warnings": [],
        },
    )
    assert cleaned_experience["company"] == "Example Co"
    assert cleaned_experience["is_current"] is True

    with pytest.raises(ClaimValidationError):
        validate_claim_value("contact.full_name", {"value": "x" * 201})
    with pytest.raises(ClaimValidationError):
        validate_claim_value("profile.headline", {"value": "x" * 301})
    with pytest.raises(ClaimValidationError):
        validate_claim_value("project.entry", {"name": "x" * 301})
    with pytest.raises(ClaimValidationError):
        validate_claim_value("experience.entry", {"company": "Example Co", "start_month": 5})
    with pytest.raises(ClaimValidationError):
        validate_claim_value(
            "experience.entry",
            {
                "company": "Example Co",
                "start_year": 2020,
                "start_month": 5,
                "date_precision": "unknown",
            },
        )
    with pytest.raises(ClaimValidationError):
        validate_claim_value("certification.entry", {"name": "Cert", "issued_month": 5})

    inverted = validate_claim_value(
        "experience.entry",
        {"company": "Example Co", "start_year": 2024, "end_year": 2020, "date_precision": "year"},
    )
    assert inverted["start_year"] == 2024 and inverted["end_year"] == 2020
    assert "end_before_start" in inverted["warnings"]
    for bad in (
        {"company": "Example Co", "start_year": 2020, "start_month": 13},
        {"company": "Example Co", "is_current": True, "end_year": 2024},
        {"company": "Example Co", "date_precision": "day"},
    ):
        with pytest.raises(ClaimValidationError):
            validate_claim_value("experience.entry", bad)

    assert validate_claim_value("skill.entry", {"name": "  Python  ", "normalized_name": None, "category": None}) == {
        "name": "Python",
        "normalized_name": "python",
        "category": None,
    }


def test_extractor_emits_evidence_linked_claims_for_all_sections() -> None:
    result = extract_cv_claims(_synthetic_cv())
    assert result.extractor_version == EXTRACTOR_VERSION
    assert set(result.sections_found) == {
        "summary",
        "experience",
        "education",
        "skills",
        "projects",
        "certifications",
    }
    assert all(claim.evidence_block_id is not None for claim in result.claims)
    assert all(claim.evidence_page == 1 for claim in result.claims)

    by_path: dict[str, list] = {}
    for claim in result.claims:
        by_path.setdefault(claim.field_path, []).append(claim)

    assert by_path["contact.full_name"][0].normalized_value == {"value": "Jane Example"}
    assert by_path["contact.email"][0].normalized_value == {"value": "jane@example.test"}
    assert by_path["contact.phone"][0].normalized_value == {"value": "+1 555 010 1234"}
    assert by_path["contact.location"][0].normalized_value == {"value": "Tehran, Iran"}
    assert by_path["profile.headline"][0].normalized_value == {"value": "Software Engineer"}
    assert "reliable document systems" in by_path["profile.summary"][0].normalized_value["value"]

    experiences = by_path["experience.entry"]
    assert len(experiences) == 2
    first, second = experiences
    assert first.evidence_block_id == "b4"
    assert first.normalized_value["company"] == "Example Co"
    assert first.normalized_value["title"] == "Software Engineer"
    assert first.normalized_value["start_raw"] == "Jan 2020"
    assert first.normalized_value["end_raw"] == "Present"
    assert first.normalized_value["start_month"] == 1 and first.normalized_value["is_current"] is True
    assert first.normalized_value["date_precision"] == "month"
    assert "Built review workflows." in first.normalized_value["description"]
    assert second.evidence_block_id == "b5"
    assert second.normalized_value["company"] == "Sample Labs"
    assert second.normalized_value["title"] == "Junior Developer"
    assert second.normalized_value["date_precision"] == "year"
    assert second.normalized_value["is_current"] is None
    assert "Maintained services." in second.normalized_value["description"]
    for entry in experiences:
        assert "day" not in str(entry.normalized_value.keys())

    education = by_path["education.entry"][0].normalized_value
    assert education["institution"] == "Example University"
    assert education["degree"] == "B.Sc."
    assert education["field_of_study"] == "Computer Science"
    assert (education["start_year"], education["end_year"]) == (2014, 2018)
    assert education["date_precision"] == "year"

    skills = {item.normalized_value["name"]: item.normalized_value for item in by_path["skill.entry"]}
    assert set(skills) == {"Python", "SQL", "Docker", "AWS"}
    assert skills["Python"]["normalized_name"] == "python"
    assert skills["Python"]["category"] == "Languages"
    assert skills["AWS"]["category"] == "Cloud"

    project = by_path["project.entry"][0].normalized_value
    assert project["name"] == "Evidence Viewer"
    assert project["url"] == "https://example.test/project"
    assert (project["start_year"], project["end_year"]) == (2021, 2022)
    assert "Shows source blocks." in project["description"]

    certification = by_path["certification.entry"][0].normalized_value
    assert certification["name"] == "Example Certified Engineer"
    assert certification["issuer"] == "Example Org"
    assert (certification["issued_raw"], certification["issued_year"], certification["issued_month"]) == (
        "Mar 2023",
        2023,
        3,
    )

    urls = {item.normalized_value["url"] for item in by_path["link.entry"]}
    assert "https://example.test/portfolio" in urls
    assert "https://example.test/project" in urls


def test_extractor_flags_ambiguous_dates_missing_dates_and_ocr_single_block() -> None:
    blocks = [
        _block(
            "ocr-all",
            "Jane Example\n"
            "Software Engineer\n"
            "Experience\n"
            "Analyst | Example Co\n"
            "2024 - 2022\n"
            "Reviewed reports.\n"
            "Intern | Sample Org\n"
            "2019 - 2021\n"
            "Supported testing."
            "\nEducation\n"
            "Example University\n"
            "2016 - 2020",
            kind="paragraph",
            source="image_ocr",
            confidence=0.71,
        )
    ]
    result = extract_cv_claims(blocks)
    assert result.sections_found == ("experience", "education")
    experiences = [claim for claim in result.claims if claim.field_path == "experience.entry"]
    assert len(experiences) == 2
    inverted, regular = experiences
    assert inverted.evidence_block_id == "ocr-all"
    assert "end_before_start" in inverted.warnings
    assert inverted.normalized_value["start_raw"] == "2024"
    assert inverted.normalized_value["end_raw"] == "2022"
    assert regular.normalized_value["start_year"] == 2019
    assert regular.normalized_value["end_year"] == 2021
    assert all(
        "day" not in " ".join(claim.normalized_value.keys()) for claim in result.claims
    )

    undated = extract_cv_claims(
        [
            _block("u1", "Experience", kind="heading"),
            _block("u2", "Analyst | Example Co\nReviewed reports.", index=1, source="image_ocr"),
            _block("u3", "Intern | Sample Org\nSupported testing.", index=2, source="image_ocr"),
        ]
    )
    undated_experiences = [claim for claim in undated.claims if claim.field_path == "experience.entry"]
    assert len(undated_experiences) == 2
    assert all("missing_date" in claim.warnings for claim in undated_experiences)
    assert all(claim.normalized_value["start_year"] is None for claim in undated_experiences)


def test_extractor_handles_uppercase_and_plural_headings() -> None:
    blocks = [
        _block("a", "Jane Example\njane@example.test", index=0),
        _block("b", "EXPERIENCES", kind="heading", index=1),
        _block("c", "Engineer | Example Co\n2020 - 2021\nWorked on systems.", index=2),
        _block("d", "CERTIFICATION", kind="heading", index=3),
        _block("e", "Example Certificate - Example Org - 2023", index=4),
    ]
    result = extract_cv_claims(blocks)
    assert result.sections_found == ("experience", "certifications")
    experience = [c for c in result.claims if c.field_path == "experience.entry"]
    assert len(experience) == 1
    assert experience[0].normalized_value["company"] == "Example Co"
    assert experience[0].normalized_value["title"] == "Engineer"
    certification = [c for c in result.claims if c.field_path == "certification.entry"]
    assert len(certification) == 1
    assert certification[0].normalized_value["name"] == "Example Certificate"
    assert certification[0].normalized_value["issued_year"] == 2023


def test_extractor_handles_heading_variants_persian_and_unheaded_cv() -> None:
    variant_blocks = [
        _block("v0", "RESUME\nJane Example\njane@example.test", index=0),
        _block("v1", "2) PROFESSIONAL EXPERIENCE", kind="heading", index=1),
        _block("v2", "Software Engineer | Example Co | 2020.03 - 2022.05", index=2),
        _block(
            "v3",
            "تحصیلات",
            kind="heading",
            index=3,
        ),
        _block("v4", "کارشناسی | دانشگاه نمونه | ۲۰۱۶ - ۲۰۲۰", index=4),
        _block("v5", "مهارت‌ها", kind="heading", index=5),
        _block("v6", "پایتون، SQL، Docker", index=6),
    ]
    variant = extract_cv_claims(variant_blocks)
    assert "experience" in variant.sections_found
    assert "education" in variant.sections_found
    assert "skills" in variant.sections_found
    by_path: dict[str, list] = {}
    for claim in variant.claims:
        by_path.setdefault(claim.field_path, []).append(claim)
    assert by_path["contact.full_name"][0].normalized_value == {"value": "Jane Example"}
    experience = by_path["experience.entry"][0].normalized_value
    assert experience["company"] == "Example Co"
    assert (experience["start_year"], experience["start_month"]) == (2020, 3)
    assert (experience["end_year"], experience["end_month"]) == (2022, 5)
    education = by_path["education.entry"][0].normalized_value
    assert education["institution"] == "کارشناسی" or education["degree"] == "کارشناسی"
    skills = {claim.normalized_value["name"] for claim in by_path["skill.entry"]}
    assert skills == {"پایتون", "SQL", "Docker"}

    persian_blocks = [
        _block(
            "p0",
            "علی رضایی\nمهندس نرم‌افزار\nali@example.test | +98 912 123 4567",
            index=0,
        ),
        _block("p1", "سوابق کاری", kind="heading", index=1),
        _block("p2", "مهندس نرم‌افزار | شرکت نمونه\nژانویه ۲۰۲۰ - تا کنون\nتوسعه سامانه", index=2),
    ]
    persian = extract_cv_claims(persian_blocks)
    assert "experience" in persian.sections_found
    persian_experience = [
        claim for claim in persian.claims if claim.field_path == "experience.entry"
    ]
    assert len(persian_experience) == 1
    assert persian_experience[0].normalized_value["start_year"] == 2020
    assert persian_experience[0].normalized_value["start_month"] == 1
    assert persian_experience[0].normalized_value["is_current"] is True

    unheaded = extract_cv_claims(
        [
            _block(
                "u0",
                "Jane Example\njane@example.test\nSoftware Engineer\n"
                "Example Co | 2020 - 2022\nBuilt systems.\n"
                "Example University\n2016 - 2020",
                index=0,
            )
        ]
    )
    assert "no_section_headings_detected" in unheaded.warnings
    unheaded_paths = {claim.field_path for claim in unheaded.claims}
    assert "experience.entry" in unheaded_paths
    assert "education.entry" in unheaded_paths
    assert any(
        claim.normalized_value.get("company") == "Example Co"
        for claim in unheaded.claims
        if claim.field_path == "experience.entry"
    )


def test_text_resume_file_is_processed_and_extracted(tmp_path) -> None:
    from ocr_adapter import DefaultDocumentProcessor, DocumentType, ResultStatus

    path = tmp_path / "resume.txt"
    path.write_text(
        "Jane Example\n"
        "Software Engineer\n"
        "jane@example.test | +1 555 010 1234\n"
        "EXPERIENCE\n"
        "Software Engineer | Example Co | 2020 - 2022\n"
        "Built systems.\n"
        "SKILLS\n"
        "Python, SQL\n",
        encoding="utf-8",
    )
    result = DefaultDocumentProcessor().process(path, DocumentType.CV)
    assert result.status == ResultStatus.PROCESSED
    assert result.engine == "native"
    assert result.pages and result.pages[0].text_origin == "native"
    assert result.pages[0].blocks[0].source == "text_layer"

    blocks = [
        EvidenceBlock(
            id=f"p{page.number}-b{block.span.block_index}",
            page_number=page.number,
            block_index=block.span.block_index,
            kind=block.kind,
            source=block.source,
            text=block.text,
            confidence=block.confidence,
        )
        for page in result.pages
        for block in page.blocks
    ]
    extraction = extract_cv_claims(blocks)
    paths = {claim.field_path for claim in extraction.claims}
    assert {"contact.full_name", "experience.entry", "skill.entry"} <= paths


def test_extractor_no_text_and_invalid_structure_is_safe() -> None:
    empty = extract_cv_claims([_block("e", "   \n  ")])
    assert empty.claims == () and "no_text" in empty.warnings

    no_headings = extract_cv_claims(
        [_block("x", "Jane Example\njane@example.test\nunstructured notes without sections")]
    )
    assert "no_section_headings_detected" in no_headings.warnings
    assert any(claim.field_path == "contact.email" for claim in no_headings.claims)

    missing_header = extract_cv_claims(
        [
            _block("h", "Experience", kind="heading", index=0),
            _block("i", "2018 - 2019", index=1),
            _block("j", "Education", kind="heading", index=2),
            _block("k", "2014 - 2018", index=3),
        ]
    )
    assert not [claim for claim in missing_header.claims if claim.field_path.endswith(".entry")]