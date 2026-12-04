"""Text helpers: HTML to plain text, title normalization, field extraction.

Everything here is pure (no network) so it is easy to test, and the same rules
are mirrored in mcp-server/src/fingerprint.ts. If you change normalization,
regenerate shared/fingerprint_vectors.json (see tests/test_fingerprints.py).
"""

from __future__ import annotations

import html
import re

_TAG_RE = re.compile(r"<[^>]+>")
_BLOCK_TAG_RE = re.compile(r"</?(p|br|li|ul|ol|div|h[1-6]|tr)[^>]*>", re.I)
_WS_RE = re.compile(r"[ \t\r\f\v]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")


def html_to_text(raw: str | None) -> str:
    """Convert an HTML fragment (possibly entity-escaped twice) to plain text."""
    if not raw:
        return ""
    text = raw
    # Greenhouse returns HTML that is itself entity-escaped (&lt;p&gt;...).
    for _ in range(2):
        if "&lt;" in text or "&amp;" in text or "&#" in text:
            text = html.unescape(text)
    text = _BLOCK_TAG_RE.sub("\n", text)
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text).replace("\xa0", " ")
    text = _WS_RE.sub(" ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    return _MULTI_NL_RE.sub("\n\n", text).strip()


# Words that vendors add to titles but that do not change which job it is.
_TITLE_NOISE = {
    "urgent", "urgently", "need", "needed", "needs", "hiring", "immediate", "hot",
    "requirement", "requirements", "req", "position", "opening", "job", "role",
    "remote", "onsite", "on", "site", "hybrid", "locals", "local", "only", "f2f",
    "c2c", "w2", "1099", "corp", "to", "contract", "contractor", "fulltime", "fte", "cth", "long", "term", "day", "days", "1", "2", "3", "4", "5",
    "usc", "gc", "h1b", "ead", "opt", "cpt", "any", "visa", "with", "and", "the",
    "a", "an", "of", "for", "in", "at", "new", "direct", "client", "must", "in-person",
    "person", "required", "week", "per", "usa", "us",
}
_TITLE_SPLIT_RE = re.compile(r"\s(?:::|\|\||\||–|—| - |@)\s|\s-\s|\(|\[|:")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9+#]+")
_ABBREV = {
    "sr": "senior", "jr": "junior", "engg": "engineer", "eng": "engineer",
    "dev": "developer", "mgr": "manager", "admin": "administrator",
}


def normalize_title(title: str | None) -> str:
    """Reduce a job title to its core words.

    "Urgent Need: Sr. Data Engineer - Remote (C2C)" -> "data engineer senior"
    Words are sorted so word order differences do not matter.
    """
    if not title:
        return ""
    t = html.unescape(title).lower()
    # Titles look like "Urgent Need: Sr. Data Engineer :: Remote :: C2C". Take the
    # first segment that still has real words once vendor noise is removed.
    for segment in _TITLE_SPLIT_RE.split(" " + t + " "):
        words = _title_words(segment or "")
        if words:
            return " ".join(sorted(set(words)))
    return " ".join(sorted(set(_title_words(t))))


def _title_words(segment: str) -> list[str]:
    words = []
    for w in _NON_ALNUM_RE.split(segment):
        if not w:
            continue
        w = _ABBREV.get(w, w)
        if w in _TITLE_NOISE:
            continue
        words.append(w)
    return words


def normalize_company(name: str | None) -> str:
    if not name:
        return ""
    n = html.unescape(name).lower()
    n = re.sub(r"[^a-z0-9 ]+", " ", n)
    n = re.sub(r"\b(inc|llc|ltd|corp|corporation|co|technologies|technology|tech|solutions|group|the)\b", " ", n)
    return " ".join(n.split())


_US_STATES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL", "IN", "IA",
    "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
    "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT",
    "VA", "WA", "WV", "WI", "WY", "DC",
}
_US_STATE_NAMES = {
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado", "connecticut",
    "delaware", "florida", "georgia", "hawaii", "idaho", "illinois", "indiana", "iowa",
    "kansas", "kentucky", "louisiana", "maine", "maryland", "massachusetts", "michigan",
    "minnesota", "mississippi", "missouri", "montana", "nebraska", "nevada", "new hampshire",
    "new jersey", "new mexico", "new york", "north carolina", "north dakota", "ohio",
    "oklahoma", "oregon", "pennsylvania", "rhode island", "south carolina", "south dakota",
    "tennessee", "texas", "utah", "vermont", "virginia", "washington", "west virginia",
    "wisconsin", "wyoming",
}
_US_WORDS_RE = re.compile(r"\b(united states|usa|u\.s\.a?\.?|us)\b", re.I)
_STATE_ABBR_RE = re.compile(r"(?:,|\s)\s*([A-Z]{2})\b")
_REMOTE_RE = re.compile(r"\b(remote|telecommute|work from home|wfh|anywhere)\b", re.I)
_NON_US_HINT_RE = re.compile(
    r"\b(canada|india|uk|united kingdom|england|scotland|wales|ireland|germany|france|spain|portugal|italy|"
    r"netherlands|belgium|luxembourg|switzerland|austria|poland|czech|czechia|hungary|romania|bulgaria|greece|"
    r"croatia|serbia|slovakia|slovenia|estonia|latvia|lithuania|ukraine|turkey|israel|norway|sweden|denmark|"
    r"finland|iceland|mexico|brazil|argentina|chile|colombia|peru|uruguay|costa rica|japan|korea|china|"
    r"hong kong|taiwan|singapore|malaysia|indonesia|philippines|vietnam|thailand|australia|new zealand|"
    r"pakistan|bangladesh|sri lanka|uae|united arab emirates|dubai|saudi|qatar|egypt|nigeria|kenya|"
    r"south africa|emea|apac|latam|europe|"
    r"london|dublin|berlin|munich|paris|amsterdam|zurich|geneva|stockholm|copenhagen|oslo|helsinki|warsaw|"
    r"krakow|prague|budapest|vienna|brussels|lisbon|madrid|barcelona|milan|tel aviv|toronto|vancouver|"
    r"montreal|ottawa|calgary|bangalore|bengaluru|hyderabad|pune|chennai|mumbai|delhi|noida|gurgaon|"
    r"gurugram|sao paulo|são paulo|mexico city|bogota|buenos aires|santiago|tokyo|seoul|beijing|shanghai|"
    r"shenzhen|taipei|manila|jakarta|kuala lumpur|bangkok|sydney|melbourne|auckland)\b",
    re.I,
)


def is_remote(*texts: str | None) -> bool:
    return any(t and _REMOTE_RE.search(t) for t in texts)


def us_location(location: str | None, country_hint: str | None = None) -> bool | None:
    """True if the location is in the US, False if clearly not, None if unknown."""
    if country_hint:
        c = country_hint.strip().lower()
        if c in {"us", "usa", "united states", "united states of america"}:
            return True
        if c:
            return False
    if not location:
        return None
    loc = location.strip()
    if _US_WORDS_RE.search(loc):
        return True
    for abbr in _STATE_ABBR_RE.findall(" " + loc):
        if abbr in _US_STATES:
            return True
    low = loc.lower()
    if any(name in low for name in _US_STATE_NAMES):
        return True
    if _NON_US_HINT_RE.search(loc):
        return False
    if _REMOTE_RE.search(loc):
        return None  # "Remote" alone: unknown country
    return None


def city_key(location: str | None) -> str:
    """First place name in a location string, used in dedupe keys."""
    if not location:
        return ""
    first = re.split(r"[,/;|(]", location.lower())[0]
    first = re.sub(r"[^a-z ]+", " ", first)
    first = " ".join(w for w in first.split() if w not in {"remote", "hybrid", "onsite", "usa", "us"})
    return first.strip()


EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_FREE_MAIL = {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com"}


def extract_emails(text: str | None) -> list[str]:
    if not text:
        return []
    seen: list[str] = []
    for m in EMAIL_RE.findall(text):
        e = m.lower().rstrip(".")
        if e.endswith((".png", ".jpg", ".gif")) or "example." in e:
            continue
        if e not in seen:
            seen.append(e)
    return seen


# Visa / work-authorization language. Each flag is a coarse, explainable signal;
# Claude still reads the description before acting on it.
_VISA_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("no_sponsorship", re.compile(
        r"(no|not|unable to|cannot|can't|won't|will not)\s+(provide\s+|offer\s+)?(visa\s+)?sponsor", re.I)),
    ("no_sponsorship", re.compile(r"without\s+(the\s+need\s+for\s+)?(visa\s+)?sponsorship", re.I)),
    ("no_sponsorship", re.compile(
        r"sponsorship\s+(is\s+|will\s+)?(not|n't)\s+(be\s+)?(available|provided|offered|possible|supported)", re.I)),
    ("no_sponsorship", re.compile(r"\bnot\s+(able|eligible)\s+(to|for)\s+(provide\s+)?(visa\s+)?sponsor", re.I)),
    ("no_sponsorship", re.compile(r"(not|n't)\s+(be\s+)?sponsoring", re.I)),
    ("no_sponsorship", re.compile(r"\bno\s+(h-?1b\s+|visa\s+|work\s+visa\s+)?sponsorships?\b", re.I)),
    ("usc_gc_only", re.compile(
        r"\b(usc|us citizens?|u\.s\. citizens?|citizens?)\s*(/|,|and|or|&)?\s*(gc|green card)(\s*(/|,|or)\s*(gc[- ]?ead|ead))?\s*(holders?)?\s*(only|preferred only)", re.I)),
    ("usc_gc_only", re.compile(r"\b(only|must be)\s+(an?\s+)?(usc|u\.?s\.? citizens?|gc|green card)", re.I)),
    ("usc_gc_only", re.compile(r"\b(usc|u\.?s\.? citizens?|gc|green card)\s*(holders?\s*)?only\b", re.I)),
    ("usc_gc_only", re.compile(r"\b(u\.?s\.?\s+)?citizenship\s+(is\s+)?required", re.I)),
    ("no_h1b", re.compile(r"\b(no|except|not accepting|excluding)\s+(h-?1b|h1)", re.I)),
    ("no_opt_cpt", re.compile(r"\b(no|except|not accepting)\s+(opt|cpt|stem opt)", re.I)),
    ("clearance_required", re.compile(r"\b(secret|ts/sci|top secret|public trust)\s+(clearance)?", re.I)),
    ("h1b_ok", re.compile(r"\b(h-?1b)\s*(is\s+)?(ok|fine|accepted|welcome|transfer)|any\s+visa(?!\s*\(except)|all\s+visas|need\s+h-?1b", re.I)),
    ("sponsorship_available", re.compile(r"(visa\s+)?sponsorship\s+(is\s+)?(available|provided|offered)|will\s+sponsor", re.I)),
]
_TERMS_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("c2c", re.compile(r"\b(c2c|corp[- ]to[- ]corp|corp2corp)\b", re.I)),
    ("w2", re.compile(r"\bw-?2\b", re.I)),
    ("1099", re.compile(r"\b1099\b")),
    ("no_c2c", re.compile(r"\b(no|not)\s+(c2c|corp[- ]to[- ]corp|third[- ]part(y|ies))|w-?2\s+only", re.I)),
]
_RATE_RE = re.compile(
    r"\$\s?(\d{2,3}(?:\.\d+)?)\s?(?:-|to|–)?\s?\$?\s?(\d{2,3}(?:\.\d+)?)?\s?(?:/|per\s)?\s?(hr|hour|h)\b", re.I)


def visa_flags(text: str | None) -> list[str]:
    if not text:
        return []
    flags: list[str] = []
    for flag, pat in _VISA_PATTERNS:
        if flag not in flags and pat.search(text):
            flags.append(flag)
    # "Any visa except H1B" style: an explicit exclusion wins over "any visa".
    if "no_h1b" in flags and "h1b_ok" in flags:
        flags.remove("h1b_ok")
    return flags


def contract_terms(text: str | None) -> list[str]:
    if not text:
        return []
    out = [name for name, pat in _TERMS_PATTERNS if pat.search(text)]
    if "no_c2c" in out and "c2c" in out:
        out.remove("c2c")
    return sorted(out)


def hourly_rate(text: str | None) -> tuple[float | None, float | None]:
    if not text:
        return (None, None)
    m = _RATE_RE.search(text)
    if not m:
        return (None, None)
    lo = float(m.group(1))
    hi = float(m.group(2)) if m.group(2) else None
    return (lo, hi)


def summary(text: str, limit: int = 280) -> str:
    one_line = " ".join(text.split())
    return one_line if len(one_line) <= limit else one_line[: limit - 1].rsplit(" ", 1)[0] + "…"


# Tech terms detected in the full description and shipped in the search index as `sk`.
# Matching skills against these is cheaper and more complete than scanning a summary.
TECH_TERMS = [
    "python", "java", "scala", "sql", "pyspark", "spark", "databricks", "snowflake", "airflow", "dbt",
    "kafka", "flink", "aws", "azure", "gcp", "glue", "redshift", "bigquery", "s3", "lambda", "emr",
    "synapse", "data factory", "adf", "informatica", "talend", "ssis", "ssrs", "hadoop", "hive",
    "kubernetes", "docker", "terraform", "jenkins", "github actions", "react", "angular", "node.js",
    ".net", "c#", "golang", "rust", "typescript", "javascript", "llm", "rag", "langchain", "langgraph",
    "crewai", "openai", "bedrock", "sagemaker", "vertex ai", "pytorch", "tensorflow", "scikit-learn",
    "pandas", "numpy", "mlflow", "mlops", "power bi", "tableau", "looker", "oracle", "postgresql",
    "mysql", "sql server", "t-sql", "pl/sql", "mongodb", "cassandra", "dynamodb", "cosmos db",
    "elasticsearch", "redis", "graphql", "microservices", "spring boot", "salesforce", "servicenow",
    "sap", "etl", "elt", "data modeling", "data warehouse", "lakehouse", "delta lake", "iceberg",
    "unity catalog", "ci/cd", "devops", "linux", "ansible", "celonis", "hipaa", "fhir", "hl7", "mcp",
]
_TECH_RES = [(t, re.compile(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])")) for t in TECH_TERMS]


def tech_terms(text: str | None, limit: int = 20) -> list[str]:
    if not text:
        return []
    low = text.lower()
    return [t for t, rx in _TECH_RES if t in low and rx.search(low)][:limit]
