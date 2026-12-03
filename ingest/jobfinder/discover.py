"""Find company board slugs for Greenhouse / Lever / Ashby using the Common Crawl index.

Common Crawl is a free public archive of crawled web pages. Its index lets us list
URLs under jobs.lever.co/*, jobs.ashbyhq.com/* and boards.greenhouse.io/*; the
first path segment of each URL is a company's board slug.

  python -m jobfinder.discover --companies ../config/companies.yml --pages 2 --validate --out new.yml

Review the output, then append the companies you want to config/companies.yml.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

import yaml

from .http import Http, HttpLike

ATS_HOSTS = {
    "greenhouse": ["boards.greenhouse.io", "job-boards.greenhouse.io"],
    "lever": ["jobs.lever.co"],
    "ashby": ["jobs.ashbyhq.com"],
}
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,60}$")
_NOT_SLUGS = {"embed", "api", "v1", "favicon.ico", "robots.txt", "sitemap.xml", "static", "assets", "jobs"}


def slug_from_url(url: str) -> str | None:
    try:
        path = urlsplit(url if "://" in url else "https://" + url).path
    except ValueError:
        return None
    first = path.strip("/").split("/", 1)[0].lower()
    if not first or first in _NOT_SLUGS or not _SLUG_RE.match(first):
        return None
    return first


def latest_cdx_api(http: HttpLike) -> str | None:
    info = http.get_json("https://index.commoncrawl.org/collinfo.json")
    if not info:
        return None
    return info[0].get("cdx-api")


def cdx_slugs(http: HttpLike, cdx_api: str, host: str, pages: int) -> set[str]:
    found: set[str] = set()
    for page in range(pages):
        text = http.get_text(f"{cdx_api}?url={host}/*&output=json&fl=url&collapse=urlkey&page={page}")
        if not text:
            break
        for line in text.splitlines():
            try:
                url = json.loads(line).get("url", "")
            except ValueError:
                continue
            slug = slug_from_url(url)
            if slug:
                found.add(slug)
    return found


def validate(http: HttpLike, ats: str, slug: str) -> int:
    """Number of open jobs on the board (0 if it does not exist)."""
    if ats == "greenhouse":
        data = http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
        return len(data.get("jobs", [])) if data else 0
    if ats == "lever":
        data = http.get_json(f"https://api.lever.co/v0/postings/{slug}?mode=json&limit=100")
        return len(data) if isinstance(data, list) else 0
    if ats == "ashby":
        data = http.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
        return len(data.get("jobs", [])) if data else 0
    return 0


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--companies", type=Path, required=True)
    ap.add_argument("--pages", type=int, default=1, help="Common Crawl index pages per host")
    ap.add_argument("--validate", action="store_true", help="Keep only boards that have open jobs")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)

    existing = yaml.safe_load(args.companies.read_text()) or []
    known = {(c["ats"], c["board"]) for c in existing}
    http = Http("job-finder-discover/0.1", min_interval=1.0)
    api = latest_cdx_api(http)
    if not api:
        raise SystemExit("Could not reach the Common Crawl index")

    new: list[dict] = []
    for ats, hosts in ATS_HOSTS.items():
        slugs: set[str] = set()
        for host in hosts:
            slugs |= cdx_slugs(http, api, host, args.pages)
        for slug in sorted(slugs):
            if (ats, slug) in known:
                continue
            if args.validate and validate(http, ats, slug) == 0:
                continue
            new.append({"name": slug, "ats": ats, "board": slug})
        print(f"{ats}: {len([n for n in new if n['ats'] == ats])} new boards")
    args.out.write_text(yaml.safe_dump(new, sort_keys=False, default_flow_style=None))
    print(f"wrote {len(new)} candidates to {args.out}")


if __name__ == "__main__":
    main()
