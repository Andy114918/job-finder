"""Entry point: python -m jobfinder.run --config ../config/sources.yml --out ../site"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from .cluster import assign_clusters
from .http import Http, HttpLike
from .models import Job
from .publish import write_site
from .sources import ATS_ADAPTERS, WPJobBoard


def load_previous_c2c(http: HttpLike, previous_feed_url: str | None, local_state: Path | None) -> list[Job]:
    """C2C posts parsed by earlier runs, so we never re-open the same post page."""
    data = None
    if local_state and local_state.exists():
        data = json.loads(local_state.read_text(encoding="utf-8"))
    elif previous_feed_url:
        data = http.get_json(previous_feed_url.rstrip("/") + "/state/c2c_jobs.json")
    if not isinstance(data, list):
        return []
    # Recompute derived fields (keys, flags, families...) with the current code, so a
    # rule change applies to posts parsed by older runs too. Raw fields are kept as-is.
    jobs = []
    for d in data:
        for derived in ("keys", "simhash", "families", "visa_flags", "summary", "cluster_id"):
            d.pop(derived, None)
        jobs.append(Job.from_dict(d).enrich())
    return jobs


def collect(config: dict, http: HttpLike, *, now: datetime, previous: list[Job]) -> tuple[list[Job], dict[str, int]]:
    window_days = int(config.get("window_days", 30))
    since = now - timedelta(days=window_days)
    stats: dict[str, int] = {}

    kept_prev = [j for j in previous if j.posted_at and datetime.fromisoformat(j.posted_at) >= since]
    jobs: dict[str, Job] = {j.id: j for j in kept_prev}

    for board_cfg in config.get("c2c_boards", []):
        board = WPJobBoard(board_cfg["name"], board_cfg["base_url"], int(board_cfg.get("max_pages", 10)))
        known = {jid for jid in jobs if jid.startswith(board.name + ":")}
        n = 0
        for job in board.fetch(http, since=since, known_ids=known):
            if job.us is False:
                continue
            jobs[job.id] = job
            n += 1
        stats[board.name] = n
        print(f"{board.name}: {n} new posts")

    companies_file = config.get("companies_file")
    companies = []
    if companies_file:
        path = Path(config["_config_dir"]) / companies_file
        companies = yaml.safe_load(path.read_text()) or []
    tech_only = bool(config.get("ats_tech_roles_only", True))
    for company in companies:
        adapter = ATS_ADAPTERS.get(company.get("ats", ""))
        if not adapter:
            print(f"  - skip {company}: unknown ats")
            continue
        n = 0
        for job in adapter(http, company, since=since, tech_only=tech_only):
            jobs[job.id] = job
            n += 1
        stats[f"{company['ats']}/{company['board']}"] = n
    print(f"ATS boards: {sum(v for k, v in stats.items() if '/' in k)} jobs from {len(companies)} companies")
    return list(jobs.values()), stats


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--previous-feed", help="URL of the currently published feed (to reuse parsed C2C posts)")
    ap.add_argument("--state", type=Path, help="Local state/c2c_jobs.json to reuse instead of --previous-feed")
    args = ap.parse_args(argv)

    config = yaml.safe_load(args.config.read_text())
    config["_config_dir"] = str(args.config.parent)
    http = Http(config.get("user_agent", "job-finder"), min_interval=float(config.get("min_interval_seconds", 1.0)))
    now = datetime.now(timezone.utc)

    previous = load_previous_c2c(http, args.previous_feed, args.state)
    print(f"reusing {len(previous)} previously parsed C2C posts")
    jobs, stats = collect(config, http, now=now, previous=previous)
    n_clusters = assign_clusters(jobs)
    meta = write_site(jobs, args.out, window_days=int(config.get("window_days", 30)), sources_ok=stats)
    print(f"published {meta['total_jobs']} jobs in {n_clusters} requirement groups -> {args.out}")


if __name__ == "__main__":
    main()
