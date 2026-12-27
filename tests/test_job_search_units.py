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


def _raw(
    source: str,
    external_id: str,
    title: str,
    company: str,
    url: str,
    description: str = "",
    tags: tuple[str, ...] = (),
) -> RawJob:
    return RawJob(
        source=source,
        external_id=external_id,
        title=title,
        company=company,
        location="Remote",
        remote=True,
        url=url,
        tags=tags,
        description=description,
    )


def test_profile_keywords_reads_only_reviewed_skills() -> None:
    assert profile_keywords(_profile()) == ["python", "docker"]
    assert profile_keywords({"skills": [], "pending_claims": 5}) == []


def test_profile_queries_uses_headline_skills_then_experience_titles() -> None:
    profile = _profile()
    profile["profile"]["headline"] = "Backend Engineer"
    profile["experiences"] = [
        {"title": "Senior Backend Engineer"},
        {"title": "backend engineer"},
        {"title": "Platform Developer"},
        {"title": "Fourth Title"},
    ]
    # Headline first, then skills, then the latest distinct experience title.
    # "Senior Backend Engineer" is token-equivalent to the headline and is skipped.
    assert profile_queries(profile) == [
        "Backend Engineer",
        "Python",
        "Docker",
        "Fourth Title",
    ]
    # Without headline/experience, top skills become the fallback queries.
    skills_only = _profile()
    skills_only["profile"]["headline"] = None
    assert profile_queries(skills_only) == ["Python", "Docker"]
    assert profile_queries({"profile": {}, "skills": [], "experiences": []}) == []


def test_profile_queries_without_headline_prioritises_experience_then_skills() -> None:
    profile = _profile()
    profile["profile"]["headline"] = None
    profile["experiences"] = [
        {"title": "Platform Developer"},
        {"title": "Junior Platform Developer"},
    ]
    assert profile_queries(profile) == [
        "Junior Platform Developer",
        "Python",
        "Docker",
    ]


def test_search_web_jobs_for_profile_merges_queries_and_dedupes(monkeypatch) -> None:
    profile = _profile()
    profile["profile"]["headline"] = "Backend Engineer"
    job_a = _raw(
        "remotive",
        "a",
        "Backend Engineer",
        "Example Co",
        "https://example.test/a",
        "Python role",
        ("Python",),
    )
    shared = _raw(
        "remoteok",
        "shared",
        "Backend Engineer",
        "Other Co",
        "https://example.test/shared",
        "Python Docker backend engineer",
        ("Python", "Docker"),
    )
    job_b = _raw(
        "jobicy",
        "b",
        "Python Developer",
        "Best Co",
        "https://example.test/b",
        "Python and Docker services",
        ("Python", "Docker"),
    )
    broad_calls = {"count": 0}

    def fake_broad(*, timeout):
        broad_calls["count"] += 1
        return [("remoteok", lambda: [shared])]

    def fake_query(query, profile_data, **kwargs):
        if query == "Backend Engineer":
            def failing():
                raise OSError("jobicy down")

            return [("remotive", lambda: [job_a, shared]), ("jobicy", failing)]
        if query in {"Python", "Docker"}:
            return [("jobicy", lambda: [shared, job_b])]
        return []

    monkeypatch.setattr(web, "_broad_provider_calls", fake_broad)
    monkeypatch.setattr(web, "_query_provider_calls", fake_query)
    result = search_web_jobs_for_profile(profile, limit=5, timeout=1.0)
    assert broad_calls["count"] == 1
    assert result["queries"] == ["Backend Engineer", "Python", "Docker"]
    assert result["providers_used"] == ["remotive", "jobicy", "remoteok"]
    assert "jobicy unavailable" in result["warnings"]
    assert result["total_found"] == 3
    assert {item["url"] for item in result["results"]} == {
        "https://example.test/a",
        "https://example.test/b",
        "https://example.test/shared",
    }
    top_match = result["results"][0]["match"]
    assert top_match["matched_count"] >= 2
    assert {"Python", "Docker"}.issubset(set(top_match["matched_terms"]))
    shared_entry = next(
        item for item in result["results"] if item["url"] == "https://example.test/shared"
    )
    assert shared_entry["matched_queries"] == ["Backend Engineer", "Python", "Docker"]
    assert result["provider_stats"]["remoteok"]["fetched"] == 1
    assert result["provider_stats"]["jobicy"]["status"] == "error"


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


def test_query_relevance_filter_avoids_short_token_false_positives() -> None:
    javascript_job = _raw(
        "remoteok", "js", "JavaScript Developer", "Web Co", "https://example.test/js",
        "React and TypeScript", ("JavaScript", "React"),
    )
    assert web._relevant_to_query(javascript_job, "Java") is False
    backend_job = _raw(
        "remoteok", "be", "Backend Engineer", "Example Co", "https://example.test/be",
        "Build APIs", ("Python",),
    )
    assert web._relevant_to_query(backend_job, "Backend Engineer") is True


def test_provider_parsers_map_payloads(monkeypatch) -> None:
    def fake_get_json(url, params, timeout, extra_headers=None):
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


def test_new_provider_parsers_map_payloads(monkeypatch) -> None:
    himalayas_page = {"nextCursor": "c1"}

    def fake_get_json(url, params, timeout, extra_headers=None):
        if "remoteok" in url:
            return [
                {"legal": "terms"},
                {
                    "id": "r1",
                    "position": "Python Engineer",
                    "company": "RemoteOK Co",
                    "location": "Worldwide",
                    "url": "https://remoteok.example/r1",
                    "tags": ["python"],
                    "description": "<p>Build Python</p>",
                    "date": "2026-12-25T10:00:00+00:00",
                },
            ]
        if "arbeitnow" in url:
            return {
                "data": [
                    {
                        "slug": "a1",
                        "title": "Backend Engineer",
                        "company_name": "Arbeit Co",
                        "location": "Berlin, Germany",
                        "remote": True,
                        "url": "https://arbeitnow.example/a1",
                        "tags": ["Engineering"],
                        "job_types": ["Full Time"],
                        "description": "<p>Django role</p>",
                        "created_at": 1798329600,
                    }
                ]
            }
        if "workingnomads" in url:
            return [
                {
                    "url": "https://workingnomads.example/w1",
                    "title": "Data Engineer",
                    "company_name": "Nomad Co",
                    "location": "Europe",
                    "tags": "python, airflow",
                    "category_name": "Development",
                    "description": "<p>Python pipelines</p>",
                    "pub_date": "2026-12-25T10:00:00+00:00",
                }
            ]
        if "himalayas" in url:
            if params.get("cursor"):
                return {"jobs": [], "nextCursor": None}
            return {
                "jobs": [
                    {
                        "title": "Platform Engineer",
                        "companyName": "Himalaya Co",
                        "locationRestrictions": ["Germany", "France", "Spain", "Italy"],
                        "applicationLink": "https://himalayas.example/h1",
                        "guid": "guid-h1",
                        "categories": ["Backend"],
                        "description": "<p>Docker and Python</p>",
                        "pubDate": 1798329600,
                    }
                ],
                **himalayas_page,
            }
        if "jobtech" in url:
            return {
                "hits": [
                    {
                        "id": "t1",
                        "headline": "Backend Engineer",
                        "webpage_url": "https://jobtech.example/t1",
                        "employer": {"name": "Nordic Co"},
                        "workplace_address": {"municipality": "Stockholm", "region": "Stockholm", "country": "Sverige"},
                        "description": {"text": "Python and SQL backend role"},
                        "occupation": {"label": "Backend-utvecklare"},
                        "workplace_model": {"label": "Distans"},
                        "publication_date": "2026-12-25T10:00:00",
                    }
                ]
            }
        if "jsearch" in url:
            assert extra_headers and extra_headers["X-RapidAPI-Key"] == "key"
            return {
                "data": [
                    {
                        "job_id": "j1",
                        "job_title": "Backend Engineer",
                        "employer_name": "Search Co",
                        "job_city": "London",
                        "job_state": "England",
                        "job_country": "GB",
                        "job_is_remote": True,
                        "job_apply_link": "https://jsearch.example/j1",
                        "job_required_skills": ["Python"],
                        "job_description": "<p>Python services</p>",
                        "job_posted_at_datetime_utc": "2026-12-25T10:00:00Z",
                    }
                ]
            }
        raise AssertionError(f"unexpected url {url}")

    monkeypatch.setattr(web, "_get_json", fake_get_json)
    remoteok = web.fetch_remoteok(timeout=5.0)
    assert len(remoteok) == 1 and remoteok[0].source == "remoteok"
    arbeitnow = web.fetch_arbeitnow(timeout=5.0)
    assert len(arbeitnow) == 1 and arbeitnow[0].company == "Arbeit Co"
    assert "Full Time" in arbeitnow[0].tags
    workingnomads = web.fetch_workingnomads(timeout=5.0)
    assert len(workingnomads) == 1 and workingnomads[0].tags == ("python", "airflow", "Development")
    himalayas = web.fetch_himalayas(timeout=5.0, page_size=1, max_pages=2)
    assert len(himalayas) == 1
    assert "Germany" in himalayas[0].location and "+1 more" in himalayas[0].location
    jobtech = web.fetch_jobtech("Backend Engineer", timeout=5.0)
    assert len(jobtech) == 1 and jobtech[0].remote is True
    assert jobtech[0].location == "Stockholm, Stockholm, Sverige"
    jsearch = web.fetch_jsearch("Backend Engineer", "London", api_key="key", timeout=5.0, limit=5)
    assert len(jsearch) == 1 and jsearch[0].location == "London, England, GB"

    monkeypatch.setattr(
        web,
        "_get_text",
        lambda url, timeout, accept: (
            "<rss><channel><item>"
            "<title>Acme Co: Senior Python Engineer</title>"
            "<link>https://wwr.example/1?utm_source=rss</link>"
            "<guid>guid-wwr-1</guid>"
            "<region>Anywhere in the World</region>"
            "<skills>Python, Docker</skills>"
            "<category>Back-End Programming</category>"
            "<description><![CDATA[<p>Build Python services</p>]]></description>"
            "<pubDate>Tue, 22 Dec 2026 18:58:07 +0000</pubDate>"
            "</item></channel></rss>"
        ),
    )
    wwr = web.fetch_weworkremotely(timeout=5.0)
    assert len(wwr) == 1
    assert wwr[0].company == "Acme Co"
    assert wwr[0].title == "Senior Python Engineer"
    assert wwr[0].description == "Build Python services"
    assert "Python" in wwr[0].tags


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
    monkeypatch.setattr(web, "_broad_provider_calls", lambda *, timeout: [])

    def fake_query(query, profile_data, **kwargs):
        return [
            ("remotive", lambda: [shared]),
            ("jobicy", lambda: [shared, extra]),
        ]

    monkeypatch.setattr(web, "_query_provider_calls", fake_query)
    result = search_web_jobs("Backend Engineer", _profile(), location="Remote", limit=10, timeout=1.0)
    assert result["providers_used"] == ["remotive", "jobicy"]
    assert result["total_found"] == 2
    assert {item["external_id"] for item in result["results"]} == {"shared", "extra"}
    assert result["profile_row_version"] == 3
    assert result["pending_claims"] == 2

    def failing():
        raise OSError("network down")

    def fake_query_failing(query, profile_data, **kwargs):
        return [
            ("remotive", failing),
            ("jobicy", lambda: [shared, extra]),
        ]

    monkeypatch.setattr(web, "_query_provider_calls", fake_query_failing)
    degraded = search_web_jobs("Backend Engineer", _profile(), timeout=1.0)
    assert "remotive unavailable" in degraded["warnings"]
    assert degraded["providers_used"] == ["jobicy"]
    assert degraded["provider_stats"]["remotive"]["status"] == "error"
    assert degraded["results"]
