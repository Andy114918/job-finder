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
from .sources import ATS_ADAPTERS, CareerSite, WPJobBoard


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


def load_career_state(http: HttpLike, previous_feed_url: str | None, local_state: Path | None) -> dict:
    """What the career-site crawler saw on earlier runs, by site key."""
    data = None
    if local_state:
        path = local_state.with_name("career_sites.json")
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    elif previous_feed_url:
        data = http.get_json(previous_feed_url.rstrip("/") + "/state/career_sites.json")
    return data if isinstance(data, dict) else {}


def crawl_career_sites(config: dict, http: HttpLike, *, now: datetime, state: dict) -> tuple[list[Job], dict[str, int], dict]:
    """Returns (jobs, jobs per site, state to save for the next run)."""
    if not config.get("career_sites_file"):
        return [], {}, {}
    path = Path(config["_config_dir"]) / config["career_sites_file"]
    since = now - timedelta(days=int(config.get("window_days", 30)))
    agent = config.get("user_agent", "job-finder").split("/")[0]
    jobs: list[Job] = []
    stats: dict[str, int] = {}
    new_state: dict = {}
    for cfg in yaml.safe_load(path.read_text()) or []:
        site = CareerSite(cfg, agent, state.get(CareerSite.key_for(cfg)))
        try:
            n = site.crawl(http, now=now, since=since, max_pages=int(config.get("career_pages_per_run", 40)),
                           recheck_days=int(config.get("career_recheck_days", 3)),
                           tech_only=bool(config.get("ats_tech_roles_only", True)))
            print(f"careers/{site.key}: {n['new']} new, {n['closed']} closed, {len(site.jobs)} in feed "
                  f"({n['opened']} pages opened, {n['waiting']} waiting)")
        except Exception as exc:  # one odd site must not stop the whole feed
            print(f"  ! careers/{site.key}: {exc.__class__.__name__}: {exc}")
        jobs += site.jobs.values()
        stats[f"careers/{site.key}"] = len(site.jobs)
        new_state[site.key] = site.state()
    return jobs, stats, new_state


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
    career_jobs, career_stats, career_state = crawl_career_sites(
        config, http, now=now, state=load_career_state(http, args.previous_feed, args.state))
    jobs += career_jobs
    stats |= career_stats
    n_clusters = assign_clusters(jobs)
    meta = write_site(jobs, args.out, window_days=int(config.get("window_days", 30)), sources_ok=stats,
                      career_state=career_state)
    print(f"published {meta['total_jobs']} jobs in {n_clusters} requirement groups -> {args.out}")


if __name__ == "__main__":
    main()
