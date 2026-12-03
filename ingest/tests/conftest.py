import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FIX = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 4, 0, 0, tzinfo=timezone.utc)


class FakeHttp:
    """Serves fixture files by URL and records every request."""

    def __init__(self, routes: dict[str, str]):
        self.routes = routes
        self.calls: list[str] = []

    def _read(self, url: str) -> str | None:
        self.calls.append(url)
        name = self.routes.get(url)
        return (FIX / name).read_text(encoding="utf-8") if name else None

    def get_text(self, url: str):
        return self._read(url)

    def get_json(self, url: str):
        import json

        raw = self._read(url)
        return json.loads(raw) if raw else None


ROUTES = {
    "https://c2c.example/?feed=job_feed&paged=1": "c2c_feed.xml",
    "https://c2c.example/job/senior-data-engineer-remote/": "c2c_post_1001.html",
    "https://c2c.example/job/urgent-sr-data-engineer/": "c2c_post_1002.html",
    "https://c2c.example/job/network-devops/": "c2c_post_1003.html",
    "https://boards-api.greenhouse.io/v1/boards/acme/jobs?content=true": "greenhouse_acme.json",
    "https://api.lever.co/v0/postings/beta?mode=json": "lever_beta.json",
    "https://api.ashbyhq.com/posting-api/job-board/gamma?includeCompensation=true": "ashby_gamma.json",
}

CONFIG = {
    "window_days": 30,
    "c2c_boards": [{"name": "c2cx", "base_url": "https://c2c.example", "max_pages": 3}],
    "companies_file": "companies.yml",
    "_config_dir": str(FIX),
}


@pytest.fixture
def http():
    return FakeHttp(dict(ROUTES))
