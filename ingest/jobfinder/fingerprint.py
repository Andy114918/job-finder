"""Duplicate-detection fingerprints.

A job (or an application the user logs) gets a set of *keys*. Two items that
share any key are treated as the same requirement:

  url:<normalized url>                         same posting link
  post:<source>:<native id>                     same posting on the same site
  rt:<recruiter email>|<normalized title>       same recruiter, same role (vendor cross-posting)
  ctl:<company>|<normalized title>|<city>       same employer/end client, same role, same city

Plus a 64-bit SimHash of the description. Vendors copy-paste the client's job
description, so reposts of one requirement have SimHashes within a few bits
of each other even when the titles and vendors differ.

The exact same algorithm lives in mcp-server/src/fingerprint.ts. The shared
test vectors in shared/fingerprint_vectors.json keep the two in sync.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlsplit

from .text import city_key, normalize_company, normalize_title

SIMHASH_MAX_DISTANCE = 7
_MIN_TOKENS_FOR_SIMHASH = 30
_MAX_TOKENS_FOR_SIMHASH = 2000  # bounds CPU in the Worker port
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_FNV_OFFSET = 0xCBF29CE484222325
_FNV_PRIME = 0x100000001B3
_MASK64 = (1 << 64) - 1


# Query parameters that only track where a click came from. Everything else is kept,
# because many career sites put the job id in the query (e.g. ?gh_jid=8439830).
_TRACKING_PARAMS = {"t", "gh_src", "source", "src", "ref", "referrer", "lever-source", "lever-origin", "trk", "s"}


def normalize_url(url: str | None) -> str:
    if not url:
        return ""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return ""
    if not parts.netloc:
        return ""
    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = parts.path.rstrip("/").lower()
    params = sorted({
        f"{k.lower()}={v.lower()}"
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() not in _TRACKING_PARAMS and not k.lower().startswith("utm_")
    })
    return f"{host}{path}" + (("?" + "&".join(params)) if params else "")


def fnv1a64(data: bytes) -> int:
    h = _FNV_OFFSET
    for b in data:
        h ^= b
        h = (h * _FNV_PRIME) & _MASK64
    return h


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall(text.lower()) if len(t) >= 2 and not t.isdigit()]


def simhash(text: str | None) -> str:
    """64-bit SimHash over unique 3-word shingles, as 16 hex chars ('' if too short)."""
    if not text:
        return ""
    toks = _tokens(text)[:_MAX_TOKENS_FOR_SIMHASH]
    if len(toks) < _MIN_TOKENS_FOR_SIMHASH:
        return ""
    shingles = {" ".join(toks[i : i + 3]) for i in range(len(toks) - 2)}
    v = [0] * 64
    for sh in shingles:
        h = fnv1a64(sh.encode("utf-8"))
        for i in range(64):
            v[i] += 1 if (h >> i) & 1 else -1
    out = 0
    for i in range(64):
        if v[i] > 0:
            out |= 1 << i
    return f"{out:016x}"


def hamming(a: str, b: str) -> int:
    if not a or not b:
        return 64
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def make_keys(
    *,
    source: str | None = None,
    native_id: str | None = None,
    url: str | None = None,
    title: str | None = None,
    company: str | None = None,
    client: str | None = None,
    location: str | None = None,
    recruiter_email: str | None = None,
) -> list[str]:
    keys: list[str] = []
    nurl = normalize_url(url)
    if nurl:
        keys.append(f"url:{nurl}")
    if source and native_id:
        keys.append(f"post:{source}:{native_id}")
    ntitle = normalize_title(title)
    if ntitle and recruiter_email:
        keys.append(f"rt:{recruiter_email.strip().lower()}|{ntitle}")
    employer = normalize_company(client) or normalize_company(company)
    if ntitle and employer:
        keys.append(f"ctl:{employer}|{ntitle}|{city_key(location)}")
    return keys


def key_hash(key: str) -> str:
    """Compact form of a key for the search index: '<type letter>:<16 hex>'.

    'rt:recruiter@x.com|data engineer' -> 'r:3f2a...'. The type letter keeps the
    reason ("same recruiter and role") readable without shipping the whole key.
    """
    kind = key.split(":", 1)[0]
    return f"{kind[0]}:{fnv1a64(key.encode('utf-8')):016x}"
