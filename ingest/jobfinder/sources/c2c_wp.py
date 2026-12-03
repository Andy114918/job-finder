"""C2C job boards built on WordPress + WP Job Manager (corptocorp.org, recruut.com, ...).

These sites publish an RSS feed at /?feed=job_feed with company, location and
job type per item. The recruiter's email and the full description are only on
the post page, so we open each *new* post once and remember it afterwards.
"""

from __future__ import annotations

import html
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Iterable
from urllib.parse import unquote

from ..http import HttpLike
from ..models import Job, employment_type
from ..text import extract_emails, html_to_text

_JSONLD_RE = re.compile(r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', re.S | re.I)
_APP_EMAIL_RE = re.compile(r'class="job_application_email"[^>]*href="mailto:([^"?]+)(?:\?subject=([^"]*))?"', re.I)
_APP_EMAIL_RE2 = re.compile(r'href="mailto:([^"?]+)(?:\?subject=([^"]*))?"[^>]*class="job_application_email"', re.I)
_APP_URL_RE = re.compile(r'<div class="job_application[^"]*">.*?<a[^>]+href="(https?://[^"]+)"', re.S | re.I)
_DESC_RE = re.compile(r'<div class="job_description">(.*?)</div>\s*(?:<div class="job_application|</div>)', re.S | re.I)
_POST_ID_RE = re.compile(r"[?&]p=(\d+)")


def _text(el: ET.Element | None) -> str:
    return (el.text or "").strip() if el is not None else ""


def parse_feed(xml_text: str) -> list[dict]:
    """Parse a WP Job Manager RSS feed into plain dicts."""
    # The job_listing namespace URI is the site's own URL, so match on local names.
    root = ET.fromstring(xml_text.encode("utf-8"))
    items = []
    for item in root.iter("item"):
        row: dict[str, str] = {}
        for child in item:
            local = child.tag.split("}", 1)[-1]
            row[local] = _text(child)
        guid = row.get("guid", "")
        m = _POST_ID_RE.search(html.unescape(guid))
        row["post_id"] = row.get("post-id") or (m.group(1) if m else "")
        items.append(row)
    return items


def _iso(pubdate: str) -> str:
    try:
        return parsedate_to_datetime(pubdate).astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError):
        return ""


def _find_jobposting(obj) -> dict | None:
    if isinstance(obj, dict):
        if obj.get("@type") == "JobPosting":
            return obj
        for v in obj.values():
            found = _find_jobposting(v)
            if found:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = _find_jobposting(v)
            if found:
                return found
    return None


def parse_post_page(page_html: str) -> dict:
    """Pull description, dates, email and apply link from a job post page."""
    out: dict = {}
    for block in _JSONLD_RE.findall(page_html):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        jp = _find_jobposting(data)
        if jp:
            out["description"] = html_to_text(jp.get("description", ""))
            out["date_posted"] = jp.get("datePosted", "")
            org = jp.get("hiringOrganization") or {}
            if isinstance(org, dict):
                out["company"] = org.get("name", "")
            break
    if not out.get("description"):
        m = _DESC_RE.search(page_html)
        if m:
            out["description"] = html_to_text(m.group(1))
    # WordPress hides addresses from spam bots with HTML entities (k&#114;ish&#064;...), so decode first.
    decoded = html.unescape(page_html)
    m = _APP_EMAIL_RE.search(decoded) or _APP_EMAIL_RE2.search(decoded)
    if m:
        out["email"] = unquote(m.group(1)).strip().lower()
        if m.group(2):
            out["email_subject"] = unquote(html.unescape(m.group(2)))
    else:
        emails = extract_emails(out.get("description", ""))
        if emails:
            out["email"] = emails[0]
        else:
            m2 = _APP_URL_RE.search(page_html)
            if m2:
                out["apply_url"] = html.unescape(m2.group(1))
    return out


class WPJobBoard:
    kind = "c2c_board"

    def __init__(self, name: str, base_url: str, max_pages: int = 10):
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.max_pages = max_pages

    def feed_url(self, page: int) -> str:
        return f"{self.base_url}/?feed=job_feed&paged={page}"

    def fetch(self, http: HttpLike, *, since: datetime, known_ids: set[str]) -> Iterable[Job]:
        """Yield jobs newer than `since` that are not in `known_ids`.

        Stops paging as soon as a whole page is older than `since` or already known,
        so a normal hourly run opens only one or two feed pages.
        """
        for page in range(1, self.max_pages + 1):
            xml_text = http.get_text(self.feed_url(page))
            if not xml_text:
                return
            try:
                items = parse_feed(xml_text)
            except ET.ParseError as exc:
                print(f"  ! {self.name} feed page {page}: {exc}")
                return
            if not items:
                return
            fresh_on_page = 0
            for it in items:
                posted = _iso(it.get("pubDate", ""))
                if not posted or datetime.fromisoformat(posted) < since:
                    continue
                job_id = f"{self.name}:{it['post_id']}"
                if job_id in known_ids:
                    continue
                fresh_on_page += 1
                page_html = http.get_text(it.get("link", ""))
                details = parse_post_page(page_html) if page_html else {}
                yield Job(
                    id=job_id,
                    source=self.name,
                    source_kind=self.kind,
                    native_id=it["post_id"],
                    title=html.unescape(it.get("title", "")),
                    company=it.get("company") or details.get("company", ""),
                    location=" ".join(it.get("location", "").split()),
                    url=it.get("link", ""),
                    posted_at=posted,
                    description=details.get("description", "") or html_to_text(it.get("description", "")),
                    apply_url=details.get("apply_url", ""),
                    # The board's own label ("Contract", "Full Time"); falls back to the post text.
                    employment_type=employment_type(it.get("job_type")),
                    recruiter_email=details.get("email"),
                    email_subject=details.get("email_subject"),
                ).enrich()
            if fresh_on_page == 0:
                return
