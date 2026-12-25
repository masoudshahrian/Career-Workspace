from __future__ import annotations

from matching import analyze_job_description, build_profile_evidence, extract_requirement_terms, generate_cover_letter


def _profile() -> dict:
    return {
        "profile": {
            "id": "profile-1",
            "user_id": "user-1",
            "full_name": "Jane Example",
            "headline": "Software Engineer",
            "email": "jane@example.test",
            "phone": None,
            "location": "Tehran, Iran",
            "summary": "Engineer building reliable document systems with Python and Docker.",
            "row_version": 4,
            "updated_at": "2026-12-25T00:00:00+00:00",
        },
        "field_sources": {
            "contact.full_name": "claim-name",
            "profile.headline": "claim-headline",
            "profile.summary": "claim-summary",
        },
        "experiences": [
            {
                "id": "exp-1",
                "claim_id": "claim-exp",
                "method": "manual",
                "is_manual": True,
                "warnings": [],
                "company": "Example Co",
                "title": "Software Engineer",
                "location": None,
                "description": "Built REST APIs with Python and SQL.",
                "start_raw": "2020",
                "end_raw": "Present",
                "start_year": 2020,
                "start_month": None,
                "end_year": None,
                "end_month": None,
                "is_current": True,
                "date_precision": "year",
            }
        ],
        "educations": [],
        "projects": [],
        "certifications": [],
        "skills": [
            {
                "id": "skill-1",
                "claim_id": "claim-docker",
                "method": "manual",
                "is_manual": True,
                "warnings": [],
                "name": "Docker",
                "normalized_name": "docker",
                "category": "Cloud",
            }
        ],
        "links": [],
        "pending_claims": 3,
    }


def test_build_profile_evidence_only_uses_canonical_rows_and_claim_sources() -> None:
    evidence = build_profile_evidence(_profile())
    by_field = {item.field_path: item for item in evidence}
    assert by_field["contact.full_name"].claim_id == "claim-name"
    assert by_field["profile.summary"].claim_id == "claim-summary"
    assert by_field["experience.entry"].claim_id == "claim-exp"
    assert by_field["skill.entry"].claim_id == "claim-docker"
    assert "REST APIs" in by_field["experience.entry"].text
    # Pending claims count is surfaced, but pending content is never indexed.
    assert all("pending" not in item.text.lower() for item in evidence)


def test_analyze_matches_reviewed_evidence_and_reports_gaps_with_citations() -> None:
    jd = (
        "We are looking for a Software Engineer.\n"
        "Requirements:\n"
        "- Strong Python and SQL experience\n"
        "- Kubernetes\n"
        "- Terraform\n"
        "- Excellent communication skills\n"
        "- 5 years of experience\n"
        "Responsibilities:\n"
        "- Build REST APIs and work with Docker\n"
    )
    analysis = analyze_job_description(jd, _profile())
    matched_labels = {item["label"] for item in analysis["matched"]}
    gap_labels = {item["label"] for item in analysis["gaps"]}
    assert {"Python", "SQL", "Docker"} <= matched_labels
    assert "Kubernetes" in gap_labels
    assert "Terraform" in gap_labels
    assert analysis["matched_count"] == len(analysis["matched"])
    assert analysis["gap_count"] == len(analysis["gaps"])
    assert analysis["term_count"] == analysis["matched_count"] + analysis["gap_count"]
    assert 0.0 < analysis["coverage_percent"] <= 100.0
    assert analysis["profile_row_version"] == 4
    assert analysis["pending_claims"] == 3
    for item in analysis["matched"]:
        assert item["sources"]
        for source in item["sources"]:
            assert source["claim_id"]
            assert source["field_path"]
            assert source["snippet"]
    python = next(item for item in analysis["matched"] if item["label"] == "Python")
    assert {source["claim_id"] for source in python["sources"]} <= {
        "claim-summary",
        "claim-exp",
    }


def test_analysis_without_reviewed_profile_returns_all_gaps() -> None:
    empty_profile = {
        "profile": {
            "id": None,
            "user_id": "user-1",
            "full_name": None,
            "headline": None,
            "email": None,
            "phone": None,
            "location": None,
            "summary": None,
            "row_version": 0,
            "updated_at": None,
        },
        "field_sources": {},
        "experiences": [],
        "educations": [],
        "projects": [],
        "certifications": [],
        "skills": [],
        "links": [],
        "pending_claims": 2,
    }
    analysis = analyze_job_description("Requirements:\n- Python\n- Kubernetes", empty_profile)
    assert analysis["matched"] == []
    assert analysis["gap_count"] == 2
    assert analysis["coverage_percent"] == 0.0
    assert "pending_claims" in analysis and analysis["pending_claims"] == 2


def test_terms_include_persian_lexicon_and_skip_stopwords() -> None:
    terms = extract_requirement_terms(
        "نیازمندی‌ها:\n- مسلط به پایتون و داکر\n- تجربه با SQL\n"
    )
    labels = {term.label for term in terms}
    assert {"Python", "Docker", "SQL"} <= labels
    assert all(term.label.lower() not in {"نیازمندی‌ها", "تجربه", "مسلط"} for term in terms)

    persian_analysis = analyze_job_description(
        "نیازمندی‌ها:\n- پایتون\n- داکر",
        _profile(),
    )
    assert {item["label"] for item in persian_analysis["matched"]} >= {"Python", "Docker"}


def test_empty_job_description_is_safe() -> None:
    analysis = analyze_job_description("   ", _profile())
    assert analysis["matched"] == [] and analysis["gaps"] == []
    assert analysis["term_count"] == 0 and analysis["coverage_percent"] == 0.0


def test_cover_letter_is_deterministic_grounded_and_cited() -> None:
    profile = _profile()
    profile["educations"] = [
        {
            "id": "edu-1",
            "claim_id": "claim-edu",
            "method": "manual",
            "is_manual": True,
            "warnings": [],
            "institution": "Example University",
            "degree": "B.Sc.",
            "field_of_study": "Computer Science",
            "location": None,
            "description": None,
            "start_raw": "2016",
            "end_raw": "2020",
            "start_year": 2016,
            "start_month": None,
            "end_year": 2020,
            "end_month": None,
            "is_current": False,
            "date_precision": "year",
        }
    ]
    jd = (
        "Requirements:\n"
        "- Python and SQL\n"
        "- Docker\n"
        "- Kubernetes\n"
    )
    analysis = analyze_job_description(jd, profile)
    letter = generate_cover_letter(
        profile,
        job_title="Backend Engineer",
        company="Example Corp",
        analysis=analysis,
    )
    content = letter["content"]
    assert "Backend Engineer" in content
    assert "Example Corp" in content
    assert "Python" in content and "Docker" in content
    # Gap terms must never be claimed as candidate evidence in the letter.
    assert "Kubernetes" not in content
    assert "Terraform" not in content
    assert "Jane Example" in content
    assert "Example Co" in content
    assert "Example University" in content
    citation_claims = {item["claim_id"] for item in letter["citations"]}
    assert {"claim-name", "claim-exp", "claim-docker", "claim-edu"} <= citation_claims
    assert letter["used_terms"]
    assert "Kubernetes" in letter["gap_terms"]
    again = generate_cover_letter(
        profile,
        job_title="Backend Engineer",
        company="Example Corp",
        analysis=analysis,
    )
    assert again["content"] == content
    assert again["citations"] == letter["citations"]
