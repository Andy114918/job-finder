"""The normalized job record every source produces."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from . import text as T
from .fingerprint import key_hash, make_keys, simhash

# Role families decide which index shards a job lands in. A job can be in more
# than one family. The MCP server maps a user's target roles to families and
# only downloads those shards, which keeps each request small.
FAMILIES: dict[str, re.Pattern[str]] = {
    "data": re.compile(
        r"\b(data|etl|elt|warehouse|lakehouse|big ?data|analytics|databricks|snowflake|spark|"
        r"hadoop|informatica|dba|database|sql|power ?bi|tableau|bi developer|data model(l)?er)\b", re.I),
    "ai_ml": re.compile(
        r"\b(ai|a\.i\.|ml|machine learning|gen ?ai|generative|llm|data scientist|nlp|computer vision|"
        r"mlops|deep learning|prompt engineer|agentic|rag)\b", re.I),
    "software": re.compile(
        r"\b(developer|software|full ?stack|back ?end|front ?end|java|python|\.net|c#|react|angular|"
        r"node(\.js)?|golang|mobile|ios|android|programmer|application engineer|salesforce|servicenow)\b", re.I),
    "cloud_devops": re.compile(
        r"\b(devops|dev ops|sre|site reliability|cloud|aws|azure|gcp|kubernetes|platform engineer|"
        r"infrastructure|network|systems? engineer|linux|terraform)\b", re.I),
    "security": re.compile(r"\b(security|cyber|iam|soc analyst|identity|pki|sailpoint|okta)\b", re.I),
    "qa": re.compile(r"\b(qa|quality assurance|test(er|ing)?|sdet|automation engineer)\b", re.I),
    "pm_ba": re.compile(
        r"\b(business analyst|project manager|program manager|scrum master|product manager|"
        r"product owner|delivery manager)\b", re.I),
}


def families_for(title: str) -> list[str]:
    fams = [name for name, pat in FAMILIES.items() if pat.search(title or "")]
    return fams or ["other"]


EMPLOYMENT_TYPES = ("full_time", "contract", "part_time", "internship", "unknown")


def employment_type(*hints: str | None) -> str:
    joined = " ".join(h for h in hints if h).lower()
    if re.search(r"intern", joined):
        return "internship"
    if re.search(r"contract|c2c|corp[- ]to|1099|temporary|temp\b|freelance|cth", joined):
        return "contract"
    if re.search(r"part[- ]?time", joined):
        return "part_time"
    if re.search(r"full[- ]?time|fulltime|regular|permanent|salary|fte", joined):
        return "full_time"
    return "unknown"


_CLIENT_RE = re.compile(
    r"\b(?:end\s+)?client\s*(?:name)?\s*[:\-–]\s*([A-Z][A-Za-z0-9&.' ]{1,40}?)(?:\s{2,}|\n|,|\.|\||$)")


def detect_client(description: str) -> str | None:
    m = _CLIENT_RE.search(description or "")
    if not m:
        return None
    name = m.group(1).strip()
    if name.lower() in {"confidential", "tbd", "na", "n/a", "direct", "fortune"}:
        return None
    return name


@dataclass
class Job:
    id: str  # "<source>:<native id>", unique across the whole feed
    source: str  # e.g. "corptocorp", "greenhouse"
    source_kind: str  # "c2c_board" or "ats"
    native_id: str
    title: str
    company: str  # employer for ATS jobs, vendor/staffing firm for C2C posts
    location: str
    url: str
    posted_at: str  # ISO 8601 date-time (UTC when known)
    description: str = ""
    apply_url: str = ""
    client: str | None = None  # end client, when a C2C post names one
    employment_type: str = "unknown"
    contract_terms: list[str] = field(default_factory=list)
    visa_flags: list[str] = field(default_factory=list)
    remote: bool | None = None
    us: bool | None = None
    recruiter_email: str | None = None
    email_subject: str | None = None
    rate_min: float | None = None
    rate_max: float | None = None
    salary: str | None = None
    families: list[str] = field(default_factory=list)
    keys: list[str] = field(default_factory=list)
    simhash: str = ""
    cluster_id: str = ""
    summary: str = ""

    def enrich(self) -> "Job":
        """Derive every computed field from the raw ones. Idempotent."""
        blob = f"{self.title}\n{self.location}\n{self.description}"
        self.description = self.description[:12000]
        if not self.client and self.source_kind == "c2c_board":
            self.client = detect_client(self.description)
        if self.employment_type == "unknown":
            self.employment_type = employment_type(self.title, self.description[:600])
        self.contract_terms = sorted(set(self.contract_terms) | set(T.contract_terms(blob)))
        self.visa_flags = T.visa_flags(blob)
        if self.remote is None:
            self.remote = T.is_remote(self.location, self.title) or None
        if self.us is None:
            self.us = T.us_location(self.location)
        if self.recruiter_email is None:
            emails = T.extract_emails(self.description)
            self.recruiter_email = emails[0] if emails else None
        if self.rate_min is None:
            self.rate_min, self.rate_max = T.hourly_rate(blob)
        self.families = families_for(self.title)
        self.keys = make_keys(
            source=self.source,
            native_id=self.native_id,
            url=self.url,
            title=self.title,
            company=self.company,
            client=self.client,
            location=self.location,
            recruiter_email=self.recruiter_email,
        )
        self.simhash = simhash(self.description)
        self.summary = T.summary(self.description)
        return self

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Job":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in d.items() if k in known})

    def index_row(self) -> dict:
        """Compact row for search shards. Keep it small: the server parses these."""
        return {
            "id": self.id,
            "title": self.title,
            "nt": T.normalize_title(self.title),
            "company": self.company,
            "client": self.client,
            "location": self.location,
            "remote": self.remote,
            "us": self.us,
            "type": self.employment_type,
            "terms": self.contract_terms,
            "visa": self.visa_flags,
            "posted": self.posted_at,
            "url": self.url,
            "email": self.recruiter_email,
            "rate": [self.rate_min, self.rate_max] if self.rate_min else None,
            "salary": self.salary,
            "source": self.source,
            "fam": self.families,
            "cl": self.cluster_id,
            "kh": [key_hash(k) for k in self.keys],
            "sh": self.simhash,
            "sk": T.tech_terms(f"{self.title}\n{self.description}"),
        }
