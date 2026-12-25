"""Deterministic, evidence-grounded cover letter drafting.

The letter uses only facts already present in the reviewed canonical profile
and terms from the deterministic job analysis. It never inserts a skill,
employer, date, or degree that is not in the reviewed profile; gaps are not
claimed in the letter.
"""

from __future__ import annotations

from typing import Any


def _join_labels(labels: list[str]) -> str:
    if not labels:
        return ""
    if len(labels) == 1:
        return labels[0]
    if len(labels) == 2:
        return f"{labels[0]} and {labels[1]}"
    return ", ".join(labels[:-1]) + f", and {labels[-1]}"


def _date_text(row: dict[str, Any]) -> str:
    start = row.get("start_raw") or (
        f"{row.get('start_year')}" if row.get("start_year") else None
    )
    end = row.get("end_raw") or (
        f"{row.get('end_year')}" if row.get("end_year") else None
    )
    if not end and row.get("is_current"):
        end = "Present"
    if start and end:
        return f"{start} - {end}"
    return start or end or ""


def generate_cover_letter(
    profile_data: dict[str, Any],
    *,
    job_title: str | None = None,
    company: str | None = None,
    analysis: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a deterministic cover letter grounded in reviewed profile data."""

    profile = profile_data.get("profile") or {}
    field_sources = profile_data.get("field_sources") or {}
    analysis = analysis or {}
    citations: list[dict[str, Any]] = []
    seen_citations: set[tuple[str | None, str]] = set()

    def add_citation(claim_id: str | None, field_path: str, section: str, snippet: str) -> None:
        marker = (claim_id, field_path)
        if not claim_id or not field_path or marker in seen_citations:
            return
        seen_citations.add(marker)
        citations.append(
            {
                "claim_id": claim_id,
                "field_path": field_path,
                "section": section,
                "snippet": snippet[:240],
            }
        )

    role = (job_title or "").strip() or "the advertised role"
    company_name = (company or "").strip()
    greeting = "Dear Hiring Team," if not company_name else f"Dear {company_name} Hiring Team,"
    paragraphs: list[str] = []

    intro = f"I am writing to express my interest in {role}"
    intro += f" at {company_name}." if company_name else "."
    paragraphs.append(intro)

    headline = (profile.get("headline") or "").strip()
    summary = (profile.get("summary") or "").strip()
    if headline and summary:
        paragraphs.append(f"{headline}. {summary}")
    elif headline:
        paragraphs.append(headline.rstrip(".") + ".")
    elif summary:
        paragraphs.append(summary)
    if headline:
        add_citation(
            field_sources.get("profile.headline"),
            "profile.headline",
            "profile",
            headline,
        )
    if summary:
        add_citation(
            field_sources.get("profile.summary"),
            "profile.summary",
            "profile",
            summary,
        )

    matched = [
        item
        for item in (analysis.get("matched") or [])
        if isinstance(item, dict) and (item.get("label") or item.get("term"))
    ]
    matched_labels: list[str] = []
    for item in matched:
        label = str(item.get("label") or item.get("term")).strip()
        if not label or label in matched_labels:
            continue
        matched_labels.append(label)
        for source in item.get("sources") or []:
            if not isinstance(source, dict):
                continue
            add_citation(
                source.get("claim_id"),
                str(source.get("field_path") or ""),
                str(source.get("section") or ""),
                str(source.get("snippet") or ""),
            )
    if matched_labels:
        top_labels = matched_labels[:6]
        paragraphs.append(
            "My reviewed profile shows evidence of "
            + _join_labels(top_labels)
            + "."
        )

    experience_sentences: list[str] = []
    for row in (profile_data.get("experiences") or [])[:2]:
        title = (row.get("title") or "").strip()
        company_exp = (row.get("company") or "").strip()
        description = (row.get("description") or "").strip()
        dates = _date_text(row)
        if not (title or company_exp):
            continue
        role_phrase = (
            f"{title} at {company_exp}"
            if title and company_exp
            else (title or company_exp)
        )
        sentence = f"Experience from my reviewed profile includes {role_phrase}"
        if dates:
            sentence += f" ({dates})"
        if description:
            sentence += f": {description[:320]}"
        sentence = sentence.rstrip()
        if not sentence.endswith("."):
            sentence += "."
        experience_sentences.append(sentence)
        add_citation(
            row.get("claim_id"),
            "experience.entry",
            "experience",
            " | ".join(part for part in (title, company_exp, dates, description) if part),
        )
    if experience_sentences:
        paragraphs.append(" ".join(experience_sentences))

    education = (profile_data.get("educations") or [{}])[0]
    if education.get("institution") or education.get("degree"):
        degree = (education.get("degree") or "").strip()
        field_of_study = (education.get("field_of_study") or "").strip()
        institution = (education.get("institution") or "").strip()
        degree_phrase = degree
        if field_of_study:
            degree_phrase = f"{degree} in {field_of_study}" if degree else field_of_study
        if degree_phrase and institution:
            sentence = f"My education includes {degree_phrase} from {institution}."
        elif degree_phrase:
            sentence = f"My education includes {degree_phrase}."
        else:
            sentence = f"My education includes study at {institution}."
        paragraphs.append(sentence)
        add_citation(
            education.get("claim_id"),
            "education.entry",
            "education",
            " | ".join(
                part
                for part in (degree, field_of_study, institution)
                if part
            ),
        )

    paragraphs.append(
        "Thank you for your time and consideration. I would welcome the "
        "opportunity to discuss how my reviewed background aligns with this role."
    )
    sign_off = "Sincerely,"
    full_name = (profile.get("full_name") or "").strip()
    if full_name:
        sign_off += f"\n{full_name}"
        add_citation(
            field_sources.get("contact.full_name"),
            "contact.full_name",
            "contact",
            full_name,
        )

    content = greeting + "\n\n" + "\n\n".join(paragraphs) + "\n\n" + sign_off + "\n"
    return {
        "content": content,
        "citations": citations,
        "used_terms": matched_labels[:6],
        "gap_terms": [
            str(item.get("label") or item.get("term"))
            for item in (analysis.get("gaps") or [])
            if isinstance(item, dict) and (item.get("label") or item.get("term"))
        ],
    }


__all__ = ["generate_cover_letter"]
