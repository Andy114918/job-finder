"""Try a career site before adding it to config/career_sites.yml. Nothing is saved.

  python -m jobfinder.crawl_check "Abbott" https://abbott.wd5.myworkdayjobs.com/abbottcareers
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from .http import Http
from .sources.career_site import CareerSite


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name")
    ap.add_argument("url")
    ap.add_argument("--sitemap")
    ap.add_argument("--pages", type=int, default=5)
    ap.add_argument("--config", type=Path, default=Path("../config/sources.yml"))
    args = ap.parse_args(argv)
    config = yaml.safe_load(args.config.read_text())
    http = Http(config["user_agent"], min_interval=float(config.get("min_interval_seconds", 1.0)))
    site = CareerSite({"name": args.name, "url": args.url, "sitemap": args.sitemap}, http.agent)
    now = datetime.now(timezone.utc)
    stats = site.crawl(http, now=now, since=now - timedelta(days=int(config.get("window_days", 30))),
                       max_pages=args.pages, recheck_days=3)
    print(f"opened {stats['opened']} pages, kept {stats['new']} US tech jobs, {stats['waiting']} more links waiting")
    for j in site.jobs.values():
        print(f"  {j.posted_at[:10]}  {j.title}  |  {j.location}  |  {j.salary or 'no pay listed'}  |  {len(j.description)} chars")
    if not stats["opened"]:
        print("No job pages opened. Check that the URL is right, robots.txt allows it and the sitemap lists job links.")


if __name__ == "__main__":
    main()
