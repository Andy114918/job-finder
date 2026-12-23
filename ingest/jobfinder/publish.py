"""Write the static feed that GitHub Pages serves.

Layout (all JSON):
  meta.json                      when it was built, counts, which shards exist
  index/<family>/<YYYY-MM-DD>.json  compact rows for search, one file per family per day
  jobs/<xx>.json                 full job records, bucketed by sha1(id)[:2]
  state/c2c_jobs.json            C2C posts already parsed (read back by the next run)
  state/career_sites.json        career-site links already opened, and their jobs (same)

The MCP server runs on Cloudflare's free plan, which allows ~10 ms of CPU per
request, so it must never parse one big file. Small shards keep every lookup cheap.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from .models import Job

SCHEMA_VERSION = 1


def detail_bucket(job_id: str) -> str:
    return hashlib.sha1(job_id.encode()).hexdigest()[:2]


def _dump(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def write_site(jobs: list[Job], out_dir: Path, *, window_days: int, sources_ok: dict[str, int],
               career_state: dict | None = None) -> dict:
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)

    index: dict[tuple[str, str], list[dict]] = defaultdict(list)
    details: dict[str, dict] = defaultdict(dict)
    for job in jobs:
        day = job.posted_at[:10]
        row = job.index_row()
        for fam in job.families:
            index[(fam, day)].append(row)
        details[detail_bucket(job.id)][job.id] = job.to_dict()

    shards: dict[str, list[str]] = defaultdict(list)
    for (fam, day), rows in sorted(index.items()):
        rows.sort(key=lambda r: r["posted"], reverse=True)
        _dump(out_dir / "index" / fam / f"{day}.json", rows)
        shards[fam].append(day)
    for bucket, recs in details.items():
        _dump(out_dir / "jobs" / f"{bucket}.json", recs)

    c2c = [j.to_dict() for j in jobs if j.source_kind == "c2c_board"]
    _dump(out_dir / "state" / "c2c_jobs.json", c2c)

    if career_state:
        _dump(out_dir / "state" / "career_sites.json", career_state)

    meta = {
        "schema": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "window_days": window_days,
        "total_jobs": len(jobs),
        "clusters": len({j.cluster_id for j in jobs}),
        "by_source": dict(Counter(j.source for j in jobs)),
        "by_type": dict(Counter(j.employment_type for j in jobs)),
        "sources_fetched": sources_ok,
        "shards": {fam: sorted(days, reverse=True) for fam, days in shards.items()},
    }
    _dump(out_dir / "meta.json", meta)
    (out_dir / ".nojekyll").write_text("")
    (out_dir / "index.html").write_text(
        "<!doctype html><meta charset=utf-8><title>job-finder feed</title>"
        "<p>This is a machine-readable job feed for the job-finder MCP server. "
        "See <a href=meta.json>meta.json</a>.</p>"
    )
    return meta
