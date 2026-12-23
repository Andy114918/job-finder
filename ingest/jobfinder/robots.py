"""robots.txt rules (RFC 9309): longest match wins, Allow wins ties, * and $ work.

Python's urllib.robotparser ignores wildcards and uses the first match, which gets
many career sites wrong. Mirrored in mcp-server/src/jobpage.ts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from .http import HttpLike


@dataclass
class Robots:
    rules: list[tuple[bool, str]] = field(default_factory=list)  # (allow, path pattern)
    sitemaps: list[str] = field(default_factory=list)
    crawl_delay: float = 0.0

    def allows(self, url: str) -> bool:
        parts = urlsplit(url)
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        best_len, allowed = -1, True
        for allow, pattern in self.rules:
            if _matches(pattern, path) and (len(pattern) > best_len or (len(pattern) == best_len and allow)):
                best_len, allowed = len(pattern), allow
        return allowed


def _matches(pattern: str, path: str) -> bool:
    end = pattern.endswith("$")
    body = pattern[:-1] if end else pattern
    rx = ".*".join(re.escape(p) for p in re.split(r"\*+", body))
    return re.match(rx + ("$" if end else ""), path) is not None


def parse_robots(text: str, agent: str) -> Robots:
    """Rules for `agent` (e.g. "job-finder-feed"), or for * when it has no group of its own."""
    agent = agent.lower()
    groups: dict[str, Robots] = {}
    sitemaps: list[str] = []
    current: list[str] = []
    in_rules = False
    for raw in text.splitlines():
        name, sep, value = raw.split("#", 1)[0].partition(":")
        if not sep:
            continue
        name, value = name.strip().lower(), value.strip()
        if name == "sitemap":
            sitemaps.append(value)
        elif name == "user-agent":
            if in_rules:
                current, in_rules = [], False
            current.append(value.lower())
            groups.setdefault(value.lower(), Robots())
        elif name in ("allow", "disallow", "crawl-delay"):
            in_rules = True
            for ua in current:
                if name == "crawl-delay":
                    try:
                        groups[ua].crawl_delay = float(value)
                    except ValueError:
                        pass
                elif value:
                    groups[ua].rules.append((name == "allow", value))
    chosen = groups.get(agent) or groups.get("*") or Robots()
    chosen.sitemaps = sitemaps
    return chosen


def load_robots(http: HttpLike, url: str, agent: str) -> Robots | None:
    """None means "don't crawl": the site refused us or could not be reached."""
    parts = urlsplit(url)
    status, text = http.fetch(f"{parts.scheme}://{parts.netloc}/robots.txt")
    if status == 200:
        return parse_robots(text, agent)
    if status in (404, 410):
        return Robots()  # no robots.txt: no restrictions
    return None
