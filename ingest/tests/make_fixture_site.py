"""Build shared/fixture-site from the test fixtures.

The MCP server's end-to-end tests (mcp-server/test/service.test.ts) search this
site, so both halves of the project are tested against the same real output.

  cd ingest && python tests/make_fixture_site.py
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from conftest import CONFIG, NOW, ROUTES, FakeHttp  # noqa: E402
from jobfinder.cluster import assign_clusters  # noqa: E402
from jobfinder.publish import write_site  # noqa: E402
from jobfinder.run import collect  # noqa: E402

OUT = HERE.parents[1] / "shared" / "fixture-site"

if __name__ == "__main__":
    jobs, stats = collect(CONFIG, FakeHttp(dict(ROUTES)), now=NOW, previous=[])
    assign_clusters(jobs)
    meta = write_site(jobs, OUT, window_days=30, sources_ok=stats)
    # Pin the timestamp so the committed fixture does not change on every rebuild.
    import json

    meta["generated_at"] = NOW.isoformat(timespec="seconds")
    (OUT / "meta.json").write_text(json.dumps(meta, separators=(",", ":")))
    print(f"wrote {meta['total_jobs']} jobs to {OUT}")
