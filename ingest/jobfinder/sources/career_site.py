"""Our own crawler for company career sites (Workday and custom sites).

  robots.txt -> sitemap -> filter by the title and place in each link
             -> open only links we have not seen -> read the JobPosting data

It needs no browser, no API key and no paid scraper. What was seen is saved in
state/career_sites.json, so each posting is opened once and then only re-checked now and
then to see whether it closed.

Things learned from real sites (Dec 2026): Workday sitemaps have no dates; some list only
the newest 100 jobs (so a job missing from the sitemap may still be open), others list
everything (CVS Health: 18,000+), hence the link filter and the per-run page limit.
"""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote, urlsplit

from ..http import HttpLike
from ..jobposting import clean_location, extract_jobposting, posting_fields
from ..models import Job, ats_employment_type, families_for
from ..robots import Robots, load_robots
from ..text import us_location
from .ats import _keep, _parse_iso

SOURCE = "careers"
MAX_CHILD_SITEMAPS = 20
MAX_TRIES = 3
FORGET_AFTER_DAYS = 60
_JOB_PATH_RE = re.compile(r"/(jobs?|careers?|positions?|openings?|vacanc(y|ies)|requisitions?|postings?|roles?)([/\-_]|$)", re.I)
_WORKDAY_PLACE_RE = re.compile(r"/job/([^/]+)/[^/]+$")
_CLOSED = (404, 410)


def site_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def job_id(key: str, url: str) -> str:
    return f"{SOURCE}:{key}:{hashlib.sha1(url.encode()).hexdigest()[:12]}"


def title_from_url(url: str) -> str:
    """".../Senior-Data-Engineer_JR123-1" -> "Senior Data Engineer". "" when the link has no words."""
    last = unquote(urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1])
    last = re.sub(r"_[A-Z]*-?\d[\w-]*$", "", last)
    words = re.findall(r"[A-Za-z][A-Za-z+#.]*", re.sub(r"[-_]+", " ", last))
    return " ".join(words) if len(words) >= 2 else ""


def worth_opening(url: str, tech_only: bool) -> bool:
    if not _JOB_PATH_RE.search(urlsplit(url).path):
        return False
    title = title_from_url(url)
    if tech_only and title and families_for(title) == ["other"]:
        return False
    m = _WORKDAY_PLACE_RE.search(urlsplit(url).path)
    if m and us_location(" ".join(unquote(m.group(1)).replace("-", " ").split())) is False:
        return False
    return True


def _newest_first(url: str) -> int:
    """Requisition numbers grow over time, so a higher one is usually newer."""
    nums = re.findall(r"\d{4,}", urlsplit(url).path)
    return -int(nums[-1][:15]) if nums else 0


def read_sitemap(http: HttpLike, url: str, robots: Robots, since: datetime, depth: int = 0) -> list[str]:
    """Page links in a sitemap or sitemap index, leaving out ones last changed before `since`."""
    if not robots.allows(url):
        return []
    status, text = http.fetch(url)
    if status != 200:
        return []
    try:
        root = ET.fromstring(text.encode("utf-8"))
    except ET.ParseError as exc:
        print(f"  ! {url}: not a sitemap ({exc})")
        return []
    is_index = root.tag.rsplit("}", 1)[-1] == "sitemapindex"
    links = []
    for entry in root:
        row = {c.tag.rsplit("}", 1)[-1]: (c.text or "").strip() for c in entry}
        changed = _parse_iso(row.get("lastmod"))
        if row.get("loc") and not (changed and changed < since):
            links.append(row["loc"])
    if not is_index:
        return links
    if depth >= 2:
        return []
    out: list[str] = []
    for child in links[:MAX_CHILD_SITEMAPS]:
        out += read_sitemap(http, child, robots, since, depth + 1)
    return out


class CareerSite:
    def __init__(self, cfg: dict, agent: str, state: dict | None = None):
        self.name = cfg["name"]
        self.url = cfg["url"].rstrip("/")
        self.sitemap = cfg.get("sitemap") or f"{self.url}/siteMap.xml"
        self.key = site_key(self.name)
        self.agent = agent
        state = state or {}
        # link -> {"at": last opened, "job": is it in the feed, "tries": failed attempts}
        self.seen: dict[str, dict] = dict(state.get("seen") or {})
        self.jobs: dict[str, Job] = {}
        for d in state.get("jobs") or []:
            for derived in ("keys", "simhash", "families", "visa_flags", "summary", "cluster_id"):
                d.pop(derived, None)
            job = Job.from_dict(d).enrich()
            self.jobs[job.url] = job

    @staticmethod
    def key_for(cfg: dict) -> str:
        return site_key(cfg["name"])

    def state(self) -> dict:
        return {"seen": self.seen, "jobs": [j.to_dict() for j in self.jobs.values()]}

    def crawl(self, http: HttpLike, *, now: datetime, since: datetime, max_pages: int, recheck_days: int,
              tech_only: bool = True) -> dict:
        """Update self.jobs. Returns counts for the log."""
        self.jobs = {u: j for u, j in self.jobs.items() if (_parse_iso(j.posted_at) or since) >= since}
        stats = {"new": 0, "opened": 0, "closed": 0, "waiting": 0}

        robots = load_robots(http, self.url, self.agent)
        if robots is None:
            print(f"  - careers/{self.key}: robots.txt unavailable, skipped this run")
            return stats
        if robots.crawl_delay:
            http.slow_down(self.url, robots.crawl_delay)
        base = urlsplit(self.url)
        links = [u for u in dict.fromkeys(read_sitemap(http, self.sitemap, robots, since))
                 if urlsplit(u).netloc == base.netloc and urlsplit(u).scheme == "https"]
        listed = set(links)
        fresh = [u for u in links if self._is_new(u) and worth_opening(u, tech_only) and robots.allows(u)]
        fresh.sort(key=_newest_first)

        due_before = (now - timedelta(days=recheck_days)).isoformat()
        recheck = sorted((u for u in self.jobs if self.seen.get(u, {}).get("at", "") < due_before and robots.allows(u)),
                         key=lambda u: self.seen.get(u, {}).get("at", ""))
        # Always leave some room for re-checks, so a big backlog can't keep closed jobs in the feed.
        reserved = min(len(recheck), max(1, max_pages // 4))
        queue = fresh[: max_pages - reserved]
        queue += recheck[: max_pages - len(queue)]
        stats["waiting"] = max(0, len(fresh) - (max_pages - reserved))

        for url in queue:
            known = url in self.jobs
            status, page = http.fetch(url)
            stats["opened"] += 1
            if status != 200 and status not in _CLOSED:
                if status in (401, 403, 429):
                    print(f"  - careers/{self.key}: HTTP {status}, the site is refusing us; stopping this run")
                    break
                if not known:
                    self.seen[url] = {"at": now.isoformat(), "job": False, "tries": self.seen.get(url, {}).get("tries", 0) + 1}
                continue
            jp = extract_jobposting(page) if status == 200 else None
            job = self._to_job(url, jp, now=now, since=since, tech_only=tech_only) if jp else None
            self.seen[url] = {"at": now.isoformat(), "job": job is not None}
            if job:
                self.jobs[url] = job
                stats["new"] += not known
            elif known:
                del self.jobs[url]
                stats["closed"] += 1

        forget = (now - timedelta(days=FORGET_AFTER_DAYS)).isoformat()
        self.seen = {u: s for u, s in self.seen.items() if u in self.jobs or u in listed or s["at"] >= forget}
        return stats

    def _is_new(self, url: str) -> bool:
        s = self.seen.get(url)
        return s is None or 0 < s.get("tries", 0) < MAX_TRIES

    def _to_job(self, url: str, jp: dict, *, now: datetime, since: datetime, tech_only: bool) -> Job | None:
        f = posting_fields(jp)
        posted = _parse_iso(f["date_posted"])
        expires = _parse_iso(f["valid_through"])
        # A date-only expiry ("2026-12-23") means the end of that day.
        if expires and expires + timedelta(days=1) < now:
            return None
        if not f["title"] or not _keep(f["title"], f["location"], f["us"], posted, since, tech_only):
            return None
        jid = job_id(self.key, url)
        return Job(
            id=jid, source=SOURCE, source_kind="ats", native_id=jid.split(":", 1)[1],
            title=f["title"],
            company=self.name,  # the page often has a legal entity such as "2100 NVIDIA USA"
            location=clean_location(f["location"]),
            url=url, posted_at=posted.astimezone(timezone.utc).isoformat(),
            description=f["description"],
            employment_type=ats_employment_type(f["title"], f["commitment"], f["description"]),
            remote=f["remote"] or None, us=f["us"],
            salary=f["salary"], rate_min=f["rate_min"], rate_max=f["rate_max"],
        ).enrich()
