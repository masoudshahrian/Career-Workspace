from __future__ import annotations

from jobsearch import (
    RawJob,
    profile_queries,
    rank_listings,
    search_web_jobs,
    search_web_jobs_for_profile,
)
from jobsearch import web
from jobsearch.web import profile_keywords


def _profile() -> dict:
    return {
        "profile": {
            "id": "p",
            "full_name": "Jane Example",
            "headline": "Backend Engineer",
            "email": None,
            "phone": None,
            "location": None,
            "summary": "Backend engineer with Python, SQL and Docker.",
            "row_version": 3,
        },
        "field_sources": {
            "profile.headline": "c-head",
            "profile.summary": "c-sum",
        },
        "experiences": [],
        "educations": [],
        "projects": [],
        "certifications": [],
        "skills": [
            {"claim_id": "c1", "name": "Python", "normalized_name": "python", "category": None},
            {"claim_id": "c2", "name": "Docker", "normalized_name": "docker", "category": None},
        ],
        "links": [],
        "pending_claims": 2,
    }


def test_profile_keywords_reads_only_reviewed_skills() -> None:
    assert profile_keywords(_profile()) == ["python", "docker"]
    assert profile_keywords({"skills": [], "pending_claims": 5}) == []


def test_profile_queries_uses_headline_experience_titles_then_skills() -> None:
    profile = _profile()
    profile["profile"]["headline"] = "Backend Engineer"
    profile["experiences"] = [
        {"title": "Senior Backend Engineer"},
        {"title": "backend engineer"},
        {"title": "Platform Developer"},
        {"title": "Fourth Title"},
    ]
    assert profile_queries(profile) == [
        "Backend Engineer",
        "Fourth Title",
        "Platform Developer",
    ]
    # Without headline/experience, top skills become the fallback queries.
    skills_only = _profile()
    skills_only["profile"]["headline"] = None
    assert profile_queries(skills_only) == ["Python", "Docker"]
    assert profile_queries({"profile": {}, "skills": [], "experiences": []}) == []


def test_search_web_jobs_for_profile_merges_queries_and_dedupes(monkeypatch) -> None:
    profile = _profile()
    profile["profile"]["headline"] = "Backend Engineer"
    captured: list[str] = []

    def fake_search(title, profile_data, **kwargs):
        captured.append(title)
        if title == "Backend Engineer":
            return {
                "providers_used": ["remotive"],
                "warnings": ["jobicy unavailable"],
                "results": [
                    {
                        "url": "https://example.test/a",
                        "title": "Backend Engineer",
                        "company": "Example Co",
                        "match": {"matched_count": 2, "coverage_percent": 50.0, "gap_count": 1},
                    },
                    {
                        "url": "https://example.test/shared",
                        "title": "Platform Engineer",
                        "company": "Other Co",
                        "match": {"matched_count": 1, "coverage_percent": 25.0, "gap_count": 2},
                    },
                ],
            }
        return {
            "providers_used": ["jobicy"],
            "warnings": [],
            "results": [
                {
                    "url": "https://example.test/shared",
                    "title": "Platform Engineer",
                    "company": "Other Co",
                    "match": {"matched_count": 1, "coverage_percent": 25.0, "gap_count": 2},
                },
                {
                    "url": "https://example.test/b",
                    "title": "Python Developer",
                    "company": "Best Co",
                    "match": {"matched_count": 3, "coverage_percent": 75.0, "gap_count": 0},
                },
            ],
        }

    monkeypatch.setattr(web, "search_web_jobs", fake_search)
    result = search_web_jobs_for_profile(profile, limit=5, timeout=1.0)
    assert sorted(captured) == sorted(["Backend Engineer", "Python", "Docker"])
    assert result["queries"] == ["Backend Engineer", "Python", "Docker"]
    assert result["providers_used"] == ["remotive", "jobicy"]
    assert "jobicy unavailable" in result["warnings"]
    assert result["total_found"] == 3
    assert [item["url"] for item in result["results"]] == [
        "https://example.test/b",
        "https://example.test/a",
        "https://example.test/shared",
    ]


def test_search_web_jobs_for_profile_requires_reviewed_profile_queries() -> None:
    try:
        search_web_jobs_for_profile({"profile": {}, "skills": [], "experiences": []})
    except ValueError as exc:
        assert "headline" in str(exc)
    else:
        raise AssertionError("expected ValueError for an empty reviewed profile")


def test_rank_listings_scores_matches_and_orders_results() -> None:
    jobs = [
        RawJob(
            source="remotive",
            external_id="1",
            title="Backend Engineer",
            company="Example Co",
            location="Remote",
            remote=True,
            url="https://example.test/job1",
            tags=("Python", "Docker"),
            description="Build Python and Docker services.",
        ),
        RawJob(
            source="remotive",
            external_id="2",
            title="Sales Manager",
            company="Other Co",
            location="Remote",
            remote=True,
            url="https://example.test/job2",
            tags=("Sales",),
            description="Manage sales.",
        ),
    ]
    ranked = rank_listings(jobs, _profile())
    assert ranked[0]["external_id"] == "1"
    assert "Python" in ranked[0]["match"]["matched_terms"]
    assert "Docker" in ranked[0]["match"]["matched_terms"]
    assert ranked[0]["match"]["matched_count"] > ranked[1]["match"]["matched_count"]
    assert ranked[0]["url"] == "https://example.test/job1"
    assert ranked[0]["description"] == "Build Python and Docker services."


def test_provider_parsers_map_payloads(monkeypatch) -> None:
    def fake_get_json(url, params, timeout):
        if "remotive" in url:
            return {
                "jobs": [
                    {
                        "id": 10,
                        "url": "https://remotive.example/10",
                        "title": "Backend Engineer",
                        "company_name": "Example Co",
                        "candidate_required_location": "Remote",
                        "tags": ["Python"],
                        "description": "<p>Make <b>APIs</b></p>",
                        "publication_date": "2026-12-25",
                    }
                ]
            }
        if "jobicy" in url:
            return {
                "jobs": [
                    {
                        "id": 20,
                        "url": "https://jobicy.example/20",
                        "jobTitle": "Backend Engineer",
                        "companyName": "Jobicy Co",
                        "jobGeo": "Remote",
                        "jobIndustry": ["Software"],
                        "jobExcerpt": "<p>Python role</p>",
                        "jobDescription": "<p>Build Python</p>",
                        "pubDate": "2026-12-25",
                    }
                ]
            }
        return {"results": [{"id": "a1", "redirect_url": "https://adzuna.example/a1", "title": "Backend Engineer", "company": {"display_name": "Adzuna Co"}, "location": {"display_name": "London"}, "category": {"label": "IT"}, "description": "Python role", "created": "2026-12-25"}]}

    monkeypatch.setattr(web, "_get_json", fake_get_json)
    remotive = web.fetch_remotive("Backend Engineer", timeout=5.0)
    assert len(remotive) == 1
    assert remotive[0].url == "https://remotive.example/10"
    assert remotive[0].description == "Make APIs"
    jobicy = web.fetch_jobicy("Backend Engineer", ["python"], timeout=5.0)
    assert len(jobicy) == 1
    assert jobicy[0].company == "Jobicy Co"
    adzuna = web.fetch_adzuna(
        "Backend Engineer", "London", app_id="x", app_key="y", country="gb", timeout=5.0, limit=10
    )
    assert len(adzuna) == 1
    assert adzuna[0].source == "adzuna"
    assert adzuna[0].location == "London"


def test_search_web_jobs_dedupes_and_reports_provider_failure(monkeypatch) -> None:
    shared = RawJob(
        source="remotive",
        external_id="shared",
        title="Backend Engineer",
        company="Example Co",
        location="Remote",
        remote=True,
        url="https://example.test/shared",
        tags=("Python",),
        description="Python and Docker.",
    )
    extra = RawJob(
        source="jobicy",
        external_id="extra",
        title="Platform Engineer",
        company="Other Co",
        location="Remote",
        remote=True,
        url="https://example.test/extra",
        tags=("Docker",),
        description="Docker platform.",
    )
    monkeypatch.setattr(web, "fetch_remotive", lambda title, *, timeout: [shared])
    monkeypatch.setattr(web, "fetch_jobicy", lambda title, keywords, *, timeout: [shared, extra])

    result = search_web_jobs("Backend Engineer", _profile(), location="Remote", limit=10, timeout=1.0)
    assert result["providers_used"] == ["remotive", "jobicy"]
    assert result["total_found"] == 2
    assert {item["external_id"] for item in result["results"]} == {"shared", "extra"}
    assert result["profile_row_version"] == 3
    assert result["pending_claims"] == 2

    def failing(*args, **kwargs):
        raise OSError("network down")

    monkeypatch.setattr(web, "fetch_remotive", failing)
    degraded = search_web_jobs("Backend Engineer", _profile(), timeout=1.0)
    assert "remotive unavailable" in degraded["warnings"]
    assert degraded["providers_used"] == ["jobicy"]
    assert degraded["results"]
