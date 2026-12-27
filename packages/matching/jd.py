"""Deterministic job-description matching against reviewed profile evidence.

No generative model is used. Every matched term is traced to one or more
reviewed canonical profile rows/claims, and unreviewed (pending/rejected)
claims are never considered because only the canonical profile is indexed.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Iterable, Sequence

MAX_TERMS = 40
MAX_SNIPPET = 240
MAX_SOURCES_PER_TERM = 4

_SKILL_DEFINITIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    # Languages / core
    ("Python", ("python", "پایتون")),
    ("Java", ("java",)),
    ("JavaScript", ("javascript", "java script", "جاوااسکریپت")),
    ("TypeScript", ("typescript", "type script")),
    ("C", ("c",)),
    ("C++", ("c++",)),
    ("C#", ("c#",)),
    ("Go", ("go", "golang")),
    ("Rust", ("rust",)),
    ("PHP", ("php",)),
    ("Ruby", ("ruby",)),
    ("Kotlin", ("kotlin",)),
    ("Swift", ("swift",)),
    ("SQL", ("sql",)),
    ("HTML", ("html",)),
    ("CSS", ("css",)),
    ("R", ("r",)),
    ("Scala", ("scala",)),
    ("MATLAB", ("matlab",)),
    ("Bash", ("bash", "shell scripting")),
    ("PowerShell", ("powershell",)),
    # Web / frameworks
    ("React", ("react", "react.js", "reactjs")),
    ("Angular", ("angular",)),
    ("Vue.js", ("vue", "vue.js", "vuejs")),
    ("Next.js", ("next.js", "nextjs")),
    ("Node.js", ("node.js", "nodejs", "node")),
    ("Django", ("django",)),
    ("Flask", ("flask",)),
    ("FastAPI", ("fastapi",)),
    ("Spring Boot", ("spring boot", "spring")),
    (".NET", (".net", "dotnet", "asp.net", "asp.net core")),
    ("Laravel", ("laravel",)),
    ("Express.js", ("express.js", "expressjs")),
    ("REST API", ("rest api", "restful", "rest")),
    ("GraphQL", ("graphql",)),
    ("gRPC", ("grpc",)),
    ("Microservices", ("microservices", "microservice")),
    ("Serverless", ("serverless",)),
    # Data / AI
    ("Machine Learning", ("machine learning", "ml", "یادگیری ماشین")),
    ("Deep Learning", ("deep learning", "یادگیری عمیق")),
    ("Data Analysis", ("data analysis", "data analytics", "تحلیل داده")),
    ("Data Engineering", ("data engineering", "مهندسی داده")),
    ("NLP", ("nlp", "natural language processing")),
    ("Computer Vision", ("computer vision", "بینایی ماشین")),
    ("TensorFlow", ("tensorflow",)),
    ("PyTorch", ("pytorch",)),
    ("scikit-learn", ("scikit-learn", "sklearn")),
    ("Pandas", ("pandas",)),
    ("NumPy", ("numpy",)),
    ("Spark", ("spark", "apache spark")),
    ("Hadoop", ("hadoop",)),
    ("Kafka", ("kafka", "apache kafka")),
    ("Airflow", ("airflow", "apache airflow")),
    ("dbt", ("dbt",)),
    ("Tableau", ("tableau",)),
    ("Power BI", ("power bi",)),
    ("Excel", ("excel", "microsoft excel")),
    ("ETL", ("etl",)),
    ("LLM", ("llm", "large language model")),
    ("Prompt Engineering", ("prompt engineering",)),
    # Cloud / DevOps / databases
    ("AWS", ("aws", "amazon web services")),
    ("Azure", ("azure", "microsoft azure")),
    ("GCP", ("gcp", "google cloud")),
    ("Docker", ("docker", "داکر")),
    ("Kubernetes", ("kubernetes", "k8s")),
    ("Terraform", ("terraform",)),
    ("Ansible", ("ansible",)),
    ("CI/CD", ("ci/cd", "cicd", "continuous integration")),
    ("Jenkins", ("jenkins",)),
    ("Git", ("git",)),
    ("GitHub", ("github",)),
    ("GitLab", ("gitlab",)),
    ("Linux", ("linux", "لینوکس")),
    ("Nginx", ("nginx",)),
    ("PostgreSQL", ("postgresql", "postgres")),
    ("MySQL", ("mysql",)),
    ("MongoDB", ("mongodb", "mongo")),
    ("Redis", ("redis",)),
    ("Elasticsearch", ("elasticsearch",)),
    ("RabbitMQ", ("rabbitmq",)),
    # Testing / delivery
    ("Unit Testing", ("unit testing", "unit test")),
    ("Integration Testing", ("integration testing", "integration test")),
    ("Pytest", ("pytest",)),
    ("Selenium", ("selenium",)),
    ("Jest", ("jest",)),
    ("Cypress", ("cypress",)),
    ("TDD", ("tdd", "test driven development")),
    # Product / design / management
    ("Agile", ("agile", "اجایل")),
    ("Scrum", ("scrum", "اسکرام")),
    ("Kanban", ("kanban",)),
    ("Jira", ("jira",)),
    ("Product Management", ("product management",)),
    ("Project Management", ("project management", "مدیریت پروژه")),
    ("UI/UX", ("ui/ux", "ux", "ui design", "user experience")),
    ("Figma", ("figma",)),
    ("Wireframing", ("wireframing", "wireframe")),
    ("User Research", ("user research",)),
    ("A/B Testing", ("a/b testing", "ab testing")),
    ("SEO", ("seo",)),
    ("Google Analytics", ("google analytics",)),
    # Soft skills
    ("Communication", ("communication", "ارتباط موثر", "مهارت ارتباطی")),
    ("Leadership", ("leadership", "رهبری")),
    ("Teamwork", ("teamwork", "team work", "کار تیمی")),
    ("Problem Solving", ("problem solving", "حل مسئله")),
    ("Time Management", ("time management",)),
    ("Mentoring", ("mentoring", "mentorship")),
    ("Stakeholder Management", ("stakeholder management",)),
    ("Analytical Skills", ("analytical skills", "analytical thinking")),
    ("Attention to Detail", ("attention to detail",)),
)

_STOPWORDS = frozenset(
    {
        "a", "about", "above", "after", "again", "against", "all", "also", "am", "an",
        "and", "any", "are", "as", "at", "be", "because", "been", "before", "being",
        "below", "between", "both", "but", "by", "can", "could", "did", "do", "does",
        "doing", "down", "during", "each", "etc", "few", "for", "from", "further",
        "had", "has", "have", "having", "he", "her", "here", "hers", "herself", "him",
        "himself", "his", "how", "i", "if", "in", "into", "is", "it", "its", "itself",
        "just", "me", "more", "most", "my", "myself", "no", "nor", "not", "now", "of",
        "off", "on", "once", "only", "or", "other", "our", "ours", "ourselves", "out",
        "over", "own", "same", "she", "should", "so", "some", "such", "than", "that",
        "the", "their", "theirs", "them", "themselves", "then", "there", "these",
        "they", "this", "those", "through", "to", "too", "under", "until", "up",
        "very", "was", "we", "were", "what", "when", "where", "which", "while", "who",
        "whom", "why", "will", "with", "would", "you", "your", "yours", "yourself",
        "yourselves", "years", "year", "experience", "experienced", "skills", "skill",
        "ability", "strong", "good", "knowledge", "team", "work", "working", "plus",
        "required", "requirement", "requirements", "responsibility", "responsibilities",
        "company", "role", "job", "candidate", "must", "using", "use", "used", "new",
        "well", "across", "within", "including", "include", "includes", "based",
        "excellent", "proven", "solid", "familiarity", "proficiency", "proficient",
        "understanding", "background", "related", "field", "degree", "computer",
        "science", "equivalent", "bonus", "preferred", "nice", "hands-on",
        "looking", "seeking", "join", "help", "opportunity", "expert", "highly",
        "minimum", "least", "preferably", "ideally", "similar", "successful",
        "track", "record", "environment", "fast-paced", "dynamic", "exciting",
        "و", "در", "به", "از", "با", "برای", "که", "این", "آن", "یا", "تا", "بر",
        "را", "است", "هست", "شود", "میشود", "می‌شود", "مورد", "نیاز", "کاری",
        "سابقه", "تجربه", "تیم", "توانایی", "مسلط", "آشنا", "حداقل", "سال", "های",
        "ها", "یک", "برای", "از", "تا", "به", "در", "با", "و", "یا", "هم", "نیز",
    }
)

_REQUIREMENT_HINTS = (
    "requirement",
    "qualification",
    "must have",
    "must-have",
    "what you need",
    "what you'll need",
    "what we are looking for",
    "what we're looking for",
    "your profile",
    "about you",
    "skills",
    "نیازمندی",
    "الزامات",
    "شرایط",
    "صلاحیت",
    "مهارت",
)
_RESPONSIBILITY_HINTS = (
    "responsibilit",
    "what you'll do",
    "what you will do",
    "about the role",
    "job description",
    "your role",
    "وظایف",
    "شرح شغل",
)


@dataclass(frozen=True)
class ProfileEvidence:
    claim_id: str | None
    field_path: str
    section: str
    text: str


@dataclass(frozen=True)
class RequirementTerm:
    key: str
    label: str
    aliases: tuple[str, ...]
    priority: int


@lru_cache(maxsize=1024)
def _alias_pattern(alias: str) -> re.Pattern[str]:
    normalized = unicodedata.normalize("NFKC", alias.strip().lower())
    parts = [re.escape(part) for part in normalized.split()]
    body = r"\s+".join(parts)
    if re.search(r"[A-Za-z]", normalized):
        return re.compile(
            rf"(?<![A-Za-z0-9+#]){body}(?![A-Za-z0-9+#])",
            re.IGNORECASE,
        )
    return re.compile(re.escape(normalized), re.IGNORECASE)


def contains_alias(text: str, alias: str) -> bool:
    if not text or not alias.strip():
        return False
    return bool(_alias_pattern(alias).search(text))


def _skill_terms() -> list[RequirementTerm]:
    terms: list[RequirementTerm] = []
    for label, aliases in _SKILL_DEFINITIONS:
        all_aliases = tuple(dict.fromkeys((label.lower(), *aliases)))
        terms.append(
            RequirementTerm(
                key=label.lower(),
                label=label,
                aliases=all_aliases,
                priority=1,
            )
        )
    return terms


_SKILL_TERMS = tuple(_skill_terms())
_ALL_ALIAS_KEYS = frozenset(
    alias.lower() for term in _SKILL_TERMS for alias in term.aliases
)


def _normalized_alias(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value.strip().lower())
    return re.sub(r"\s+", " ", normalized)


def _build_alias_matchers() -> tuple[re.Pattern[str], dict[str, tuple[str, ...]], tuple[tuple[str, str], ...]]:
    ascii_map: dict[str, list[str]] = {}
    non_ascii: list[tuple[str, str]] = []
    for term in _SKILL_TERMS:
        for alias in term.aliases:
            normalized = _normalized_alias(alias)
            if not normalized:
                continue
            if re.search(r"[A-Za-z]", normalized):
                keys = ascii_map.setdefault(normalized, [])
                if term.key not in keys:
                    keys.append(term.key)
            else:
                non_ascii.append((term.key, normalized))
    alternatives = [
        r"\s+".join(re.escape(part) for part in alias.split())
        for alias in sorted(ascii_map, key=len, reverse=True)
    ]
    pattern = re.compile(
        r"(?<![A-Za-z0-9+#])(?:" + "|".join(alternatives) + r")(?![A-Za-z0-9+#])",
        re.IGNORECASE,
    )
    alias_map = {alias: tuple(keys) for alias, keys in ascii_map.items()}
    return pattern, alias_map, tuple(non_ascii)


_ALIAS_PATTERN, _ALIAS_TO_TERM_KEYS, _NON_ASCII_ALIASES = _build_alias_matchers()

_SECTION_FIELDS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("experiences", "experience.entry", ("title", "company", "location", "description")),
    ("educations", "education.entry", ("degree", "field_of_study", "institution", "location", "description")),
    ("projects", "project.entry", ("name", "description", "url")),
    ("certifications", "certification.entry", ("name", "issuer", "issued_raw")),
    ("skills", "skill.entry", ("name", "category")),
    ("links", "link.entry", ("label", "url")),
)
_SCALAR_FIELDS: tuple[tuple[str, str], ...] = (
    ("contact.full_name", "full_name"),
    ("contact.email", "email"),
    ("contact.phone", "phone"),
    ("contact.location", "location"),
    ("profile.headline", "headline"),
    ("profile.summary", "summary"),
)


def build_profile_evidence(profile_data: dict[str, Any]) -> list[ProfileEvidence]:
    """Create citable evidence entries from the canonical reviewed profile."""

    profile = profile_data.get("profile") or {}
    field_sources = profile_data.get("field_sources") or {}
    evidence: list[ProfileEvidence] = []
    for field_path, key in _SCALAR_FIELDS:
        value = profile.get(key)
        if value is None or str(value).strip() == "":
            continue
        evidence.append(
            ProfileEvidence(
                claim_id=field_sources.get(field_path),
                field_path=field_path,
                section=field_path.split(".", 1)[0],
                text=str(value),
            )
        )
    for collection, field_path, fields in _SECTION_FIELDS:
        for row in profile_data.get(collection, []) or []:
            parts = [
                str(row.get(field))
                for field in fields
                if row.get(field) is not None and str(row.get(field)).strip()
            ]
            if not parts:
                continue
            evidence.append(
                ProfileEvidence(
                    claim_id=str(row.get("claim_id")) if row.get("claim_id") else None,
                    field_path=field_path,
                    section=field_path.split(".", 1)[0],
                    text=" | ".join(parts),
                )
            )
    return evidence


def _requirement_lines(raw_text: str) -> list[str]:
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    selected: list[str] = []
    in_requirements = False
    for line in lines:
        lowered = unicodedata.normalize("NFKC", line).strip(" :.-").lower()
        is_bullet = bool(re.match(r"^[\s•●▪◦*\-–—]+|^\d+\s*[.)]", line))
        if not is_bullet and len(lowered) <= 80 and any(
            hint in lowered for hint in _RESPONSIBILITY_HINTS
        ):
            in_requirements = False
            continue
        if not is_bullet and len(lowered) <= 80 and any(
            hint in lowered for hint in _REQUIREMENT_HINTS
        ):
            in_requirements = True
            continue
        if in_requirements:
            selected.append(line)
    return selected or lines


def _generic_tokens(text: str) -> list[str]:
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9+#./\-]*|[\u0600-\u06FF]{3,}", text)
    result: list[str] = []
    for token in tokens:
        cleaned = token.strip("-./").lower()
        if len(cleaned) < 2 or cleaned.isdigit():
            continue
        if cleaned in _STOPWORDS or cleaned in _ALL_ALIAS_KEYS:
            continue
        result.append(cleaned)
    return result


def extract_requirement_terms(raw_text: str) -> list[RequirementTerm]:
    text = unicodedata.normalize("NFKC", raw_text or "")
    normalized = text.lower()
    terms: list[RequirementTerm] = []
    seen: set[str] = set()
    matched_keys: set[str] = set()
    for match in _ALIAS_PATTERN.finditer(normalized):
        matched_alias = re.sub(r"\s+", " ", match.group(0).strip().lower())
        for key in _ALIAS_TO_TERM_KEYS.get(matched_alias, ()):
            matched_keys.add(key)
    if _NON_ASCII_ALIASES:
        flat_normalized = re.sub(r"\s+", " ", normalized)
        for key, alias in _NON_ASCII_ALIASES:
            if alias in flat_normalized:
                matched_keys.add(key)
    for term in _SKILL_TERMS:
        if term.key in matched_keys and term.key not in seen:
            seen.add(term.key)
            terms.append(term)

    requirement_text = "\n".join(_requirement_lines(text))
    for token in _generic_tokens(requirement_text):
        if token in seen:
            continue
        # Generic tokens are single tokens, so only single-token skill aliases
        # can match them; avoid scanning every alias with a regex per token.
        if token in _ALL_ALIAS_KEYS:
            continue
        seen.add(token)
        terms.append(
            RequirementTerm(
                key=token,
                label=token,
                aliases=(token,),
                priority=2,
            )
        )
        if len(terms) >= MAX_TERMS:
            break
    return sorted(terms, key=lambda item: (item.priority, item.label.lower()))[:MAX_TERMS]


def _match_sources(
    term: RequirementTerm,
    evidence: Sequence[ProfileEvidence],
) -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    seen: set[tuple[str | None, str]] = set()
    for item in evidence:
        if not any(contains_alias(item.text, alias) for alias in term.aliases):
            continue
        marker = (item.claim_id, item.field_path)
        if marker in seen:
            continue
        seen.add(marker)
        sources.append(
            {
                "claim_id": item.claim_id,
                "field_path": item.field_path,
                "section": item.section,
                "snippet": item.text[:MAX_SNIPPET],
            }
        )
        if len(sources) >= MAX_SOURCES_PER_TERM:
            break
    return sources


def analyze_job_description(
    raw_text: str,
    profile_data: dict[str, Any],
) -> dict[str, Any]:
    """Return evidence-cited matched terms and gaps for a job description."""

    text = (raw_text or "").strip()
    evidence = build_profile_evidence(profile_data)
    terms = extract_requirement_terms(text)
    matched: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    for term in terms:
        sources = _match_sources(term, evidence)
        if sources:
            matched.append(
                {
                    "term": term.key,
                    "label": term.label,
                    "sources": sources,
                }
            )
        else:
            gaps.append({"term": term.key, "label": term.label})
    total = len(matched) + len(gaps)
    coverage = round((100.0 * len(matched) / total), 1) if total else 0.0
    profile = profile_data.get("profile") or {}
    return {
        "matched": matched,
        "gaps": gaps,
        "matched_count": len(matched),
        "gap_count": len(gaps),
        "term_count": total,
        "coverage_percent": coverage,
        "summary": (
            f"{len(matched)} of {total} identified terms matched reviewed profile evidence; "
            f"{len(gaps)} gaps remain."
            if total
            else "No requirement terms were identified in this job description."
        ),
        "profile_row_version": profile.get("row_version"),
        "pending_claims": int(profile_data.get("pending_claims") or 0),
    }


__all__ = [
    "MAX_TERMS",
    "ProfileEvidence",
    "RequirementTerm",
    "analyze_job_description",
    "build_profile_evidence",
    "contains_alias",
    "extract_requirement_terms",
]
