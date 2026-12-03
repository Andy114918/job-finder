"""A small, polite HTTP client: identifies itself, retries, and paces requests."""

from __future__ import annotations

import time
from typing import Any, Protocol

import requests


class HttpLike(Protocol):
    def get_text(self, url: str) -> str | None: ...
    def get_json(self, url: str) -> Any | None: ...


class Http:
    def __init__(self, user_agent: str, min_interval: float = 1.0, timeout: float = 45.0):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = user_agent
        self.min_interval = min_interval
        self.timeout = timeout
        self._last: dict[str, float] = {}

    def _pace(self, url: str) -> None:
        host = url.split("/")[2] if "://" in url else url
        wait = self.min_interval - (time.monotonic() - self._last.get(host, 0.0))
        if wait > 0:
            time.sleep(wait)
        self._last[host] = time.monotonic()

    def _get(self, url: str) -> requests.Response | None:
        for attempt in range(3):
            self._pace(url)
            try:
                resp = self.session.get(url, timeout=self.timeout)
            except requests.RequestException as exc:
                print(f"  ! {url}: {exc.__class__.__name__}")
                time.sleep(2 * (attempt + 1))
                continue
            if resp.status_code == 404:
                return None
            if resp.status_code in (429, 500, 502, 503, 504):
                time.sleep(5 * (attempt + 1))
                continue
            if resp.ok:
                return resp
            print(f"  ! {url}: HTTP {resp.status_code}")
            return None
        return None

    def get_text(self, url: str) -> str | None:
        resp = self._get(url)
        return resp.text if resp is not None else None

    def get_json(self, url: str) -> Any | None:
        resp = self._get(url)
        if resp is None:
            return None
        try:
            return resp.json()
        except ValueError:
            print(f"  ! {url}: not JSON")
            return None
