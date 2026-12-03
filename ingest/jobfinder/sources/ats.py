"""Company career boards with free public JSON feeds: Greenhouse, Lever, Ashby.

Each company is listed in config/companies.yml as {name, ats, board}. The board
id is the slug in the company's job-site URL, e.g. jobs.lever.co/<board>.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable

from ..http import HttpLike
from ..models import Job, ats_employment_type, families_for
from ..text import html_to_text, is_remote, us_location


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _keep(title: str, location: str, us: bool | None, posted: datetime | None, since: datetime,
          tech_only: bool) -> bool:
    if posted is None or posted < since:
        return False
    # Company boards list jobs worldwide: drop clear non-US places, and unknown places unless the
    # job is remote/distributed with no country named (those usually include the US).
    if us is False:
        return False
    if us is None and not (is_remote(location) or "distributed" in location.lower() or not location.strip()):
        return False
    if tech_only and families_for(title) == ["other"]:
        return False
    return True


def greenhouse(http: HttpLike, company: dict, *, since: datetime, tech_only: bool = True) -> Iterable[Job]:
    board = company["board"]
    data = http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true")
    if not data:
        print(f"  - greenhouse/{board}: no board (check companies.yml)")
        return
    for j in data.get("jobs", []):
        title = (j.get("title") or "").strip()
        location = ((j.get("location") or {}).get("name") or "").strip()
        posted = _parse_iso(j.get("first_published") or j.get("updated_at"))
        us = us_location(location)
        if not _keep(title, location, us, posted, since, tech_only):
            continue
        desc = html_to_text(j.get("content", ""))
        yield Job(
            id=f"greenhouse:{board}:{j['id']}",
            source="greenhouse",
            source_kind="ats",
            native_id=f"{board}:{j['id']}",
            title=title,
            company=j.get("company_name") or company.get("name", board),
            location=location,
            url=j.get("absolute_url", ""),
            posted_at=posted.astimezone(timezone.utc).isoformat(),
            description=desc,
            employment_type=ats_employment_type(title, None, desc),
            us=us,
        ).enrich()


def lever(http: HttpLike, company: dict, *, since: datetime, tech_only: bool = True) -> Iterable[Job]:
    board = company["board"]
    data = http.get_json(f"https://api.lever.co/v0/postings/{board}?mode=json")
    if not isinstance(data, list):
        print(f"  - lever/{board}: no board (check companies.yml)")
        return
    for j in data:
        cats = j.get("categories") or {}
        title = (j.get("text") or "").strip()
        location = (cats.get("location") or "").strip()
        created = j.get("createdAt")
        posted = datetime.fromtimestamp(created / 1000, tz=timezone.utc) if created else None
        us = us_location(location, j.get("country"))
        if not _keep(title, location, us, posted, since, tech_only):
            continue
        desc = j.get("descriptionPlain") or html_to_text(j.get("description", ""))
        for lst in j.get("lists") or []:
            desc += f"\n\n{lst.get('text', '')}\n{html_to_text(lst.get('content', ''))}"
        sal = j.get("salaryRange") or {}
        salary = None
        if sal.get("min") and sal.get("max"):
            salary = f"{sal.get('currency', 'USD')} {sal['min']:,}–{sal['max']:,} ({sal.get('interval', '')})"
        yield Job(
            id=f"lever:{board}:{j['id']}",
            source="lever",
            source_kind="ats",
            native_id=f"{board}:{j['id']}",
            title=title,
            company=company.get("name", board),
            location=location,
            url=j.get("hostedUrl", ""),
            apply_url=j.get("applyUrl", ""),
            posted_at=posted.isoformat(),
            description=desc,
            employment_type=ats_employment_type(title, cats.get("commitment"), desc),
            remote=(j.get("workplaceType") == "remote") or None,
            us=us,
            salary=salary,
        ).enrich()


_ASHBY_TYPES = {"FullTime": "full_time", "PartTime": "part_time", "Contract": "contract",
                "Intern": "internship", "Temporary": "contract"}


def ashby(http: HttpLike, company: dict, *, since: datetime, tech_only: bool = True) -> Iterable[Job]:
    board = company["board"]
    data = http.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true")
    if not data or "jobs" not in data:
        print(f"  - ashby/{board}: no board (check companies.yml)")
        return
    for j in data["jobs"]:
        if j.get("isListed") is False:
            continue
        title = (j.get("title") or "").strip()
        location = (j.get("location") or "").strip()
        addr = ((j.get("address") or {}).get("postalAddress") or {})
        country = addr.get("addressCountry")
        us = us_location(location, country)
        if us is not True:
            # A remote role may list the US only as a secondary location.
            for sec in j.get("secondaryLocations") or []:
                sec_country = ((sec.get("address") or {}).get("postalAddress") or {}).get("addressCountry")
                if us_location(sec.get("location"), sec_country):
                    us = True
                    location = f"{location}; {sec.get('location')}" if location else sec.get("location", "")
                    break
        posted = _parse_iso(j.get("publishedAt"))
        if not _keep(title, location, us, posted, since, tech_only):
            continue
        comp = j.get("compensation") or {}
        yield Job(
            id=f"ashby:{board}:{j['id']}",
            source="ashby",
            source_kind="ats",
            native_id=f"{board}:{j['id']}",
            title=title,
            company=company.get("name", board),
            location=location,
            url=j.get("jobUrl", ""),
            apply_url=j.get("applyUrl", ""),
            posted_at=posted.astimezone(timezone.utc).isoformat(),
            description=j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml", "")),
            employment_type=_ASHBY_TYPES.get(j.get("employmentType", ""), "unknown"),
            remote=bool(j.get("isRemote")) or None,
            us=us,
            salary=comp.get("scrapeableCompensationSalarySummary") or comp.get("compensationTierSummary"),
        ).enrich()


ADAPTERS = {"greenhouse": greenhouse, "lever": lever, "ashby": ashby}
