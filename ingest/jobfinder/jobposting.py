"""Read schema.org JobPosting data (JSON-LD) from a job page.

Most career sites embed it because Google for Jobs requires it, so one parser covers
Workday and many custom sites. Mirrored in mcp-server/src/jobpage.ts.
"""

from __future__ import annotations

import html
import json
import re

from .text import html_to_text, us_location

_JSONLD_RE = re.compile(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", re.S | re.I)


def _is_posting(obj: dict) -> bool:
    t = obj.get("@type")
    return t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t)


def find_jobposting(obj) -> dict | None:
    if isinstance(obj, dict):
        if _is_posting(obj):
            return obj
        obj = list(obj.values())
    if isinstance(obj, list):
        for v in obj:
            found = find_jobposting(v)
            if found:
                return found
    return None


def extract_jobposting(page_html: str) -> dict | None:
    for block in _JSONLD_RE.findall(page_html):
        try:
            found = find_jobposting(json.loads(block, strict=False))
        except (ValueError, RecursionError):
            continue
        if found:
            return found
    return None


def _as_list(v) -> list:
    return v if isinstance(v, list) else [] if v is None else [v]


def _str(v) -> str:
    if isinstance(v, dict):
        v = v.get("name") or v.get("value")
    return html.unescape(str(v)).strip() if isinstance(v, (str, int, float)) else ""


def clean_location(loc: str) -> str:
    """Put Workday's "US, CA, Santa Clara" / "MA - Haverhill" into "City, ST" form."""
    loc = " ".join(loc.split())
    m = (re.match(r"^(?:US|USA|United States)\s*[,-]\s*([A-Z]{2})\s*[,-]\s*(.+)$", loc)
         or re.match(r"^([A-Z]{2})\s+-\s+(.+)$", loc))
    if m:
        return f"{m.group(2)}, {m.group(1)}"
    return re.sub(r"^United States(?: of America)?\s*-\s*(.+)$", r"\1", loc)


def posting_location(jp: dict) -> tuple[str, bool | None, bool]:
    """(location text, in the US?, remote?). US places come first when there are several."""
    remote = "TELECOMMUTE" in [_str(v).upper() for v in _as_list(jp.get("jobLocationType"))]
    us_places, unknown, foreign = [], [], []
    for place in _as_list(jp.get("jobLocation")):
        if not isinstance(place, dict):
            continue
        addr = place.get("address")
        if isinstance(addr, dict):
            city, region = _str(addr.get("addressLocality")), _str(addr.get("addressRegion"))
            text = city if region and region.lower() in city.lower().split(", ") else ", ".join(p for p in (city, region) if p)
            country = _str(addr.get("addressCountry"))
        else:
            text, country = _str(addr) or _str(place.get("name")), ""
        us = us_location(text, country)
        text = clean_location(text) or country
        if text:
            (us_places if us else foreign if us is False else unknown).append(text)
    required = [_str(a) for a in _as_list(jp.get("applicantLocationRequirements"))]
    if remote and not us_places and any(us_location(r) or us_location(None, r) for r in required if r):
        us_places.append("United States")
    places = list(dict.fromkeys(us_places or unknown or foreign))
    us = True if us_places else None if unknown or not foreign else False
    location = "; ".join(places[:4])
    if remote:
        location = f"Remote, {location}" if location else "Remote"
    return location, us, remote


def _num(v) -> float | None:
    try:
        return float(str(v).replace(",", "").replace("$", "")) or None
    except ValueError:
        return None


def posting_pay(jp: dict) -> tuple[str | None, float | None, float | None]:
    """(pay text, hourly min, hourly max)."""
    base = jp.get("baseSalary")
    if not isinstance(base, dict):
        return None, None, None
    val = base.get("value")
    unit = str((val.get("unitText") if isinstance(val, dict) else None) or base.get("unitText") or "").upper()
    if isinstance(val, dict):
        lo, hi = _num(val.get("minValue") or val.get("value")), _num(val.get("maxValue"))
    else:
        lo, hi = _num(val), None
    if lo is None:
        return None, None, None
    amount = f"{lo:,.0f}–{hi:,.0f}" if hi and hi != lo else f"{lo:,.0f}"
    text = f"{base.get('currency') or 'USD'} {amount}" + (f" ({unit.lower()})" if unit else "")
    return (text, lo, hi) if unit == "HOUR" else (text, None, None)


def posting_fields(jp: dict) -> dict:
    location, us, remote = posting_location(jp)
    salary, rate_min, rate_max = posting_pay(jp)
    return {
        "title": _str(jp.get("title")) or _str(jp.get("name")),
        "company": _str(jp.get("hiringOrganization")),
        "location": location, "us": us, "remote": remote,
        "date_posted": _str(jp.get("datePosted")),
        "valid_through": _str(jp.get("validThrough")),
        "commitment": " ".join(_str(v) for v in _as_list(jp.get("employmentType"))).replace("_", " "),
        "description": html_to_text(_str(jp.get("description"))),
        "salary": salary, "rate_min": rate_min, "rate_max": rate_max,
    }
