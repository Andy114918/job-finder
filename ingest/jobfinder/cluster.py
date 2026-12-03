"""Group postings that are the same underlying requirement.

Jobs are joined when they share any fingerprint key, or when their description
SimHashes are within SIMHASH_MAX_DISTANCE bits. Near-duplicate candidates are
found with banding: with 8 bands of 8 bits, two hashes that differ in at most
7 bits must agree on at least one whole band, so no near pair is missed.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict

from .fingerprint import SIMHASH_MAX_DISTANCE, hamming
from .models import Job

_BANDS = 8
_MAX_BUCKET = 300  # skip pathological buckets (e.g. identical boilerplate)


class _UnionFind:
    def __init__(self, n: int):
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def assign_clusters(jobs: list[Job]) -> int:
    """Set job.cluster_id on every job. Returns the number of clusters."""
    uf = _UnionFind(len(jobs))

    by_key: dict[str, int] = {}
    for i, job in enumerate(jobs):
        for key in job.keys:
            if key in by_key:
                uf.union(i, by_key[key])
            else:
                by_key[key] = i

    buckets: dict[tuple[int, str], list[int]] = defaultdict(list)
    for i, job in enumerate(jobs):
        if not job.simhash:
            continue
        for b in range(_BANDS):
            buckets[(b, job.simhash[b * 2 : b * 2 + 2])].append(i)
    for members in buckets.values():
        if len(members) < 2 or len(members) > _MAX_BUCKET:
            continue
        for x in range(len(members)):
            for y in range(x + 1, len(members)):
                i, j = members[x], members[y]
                if uf.find(i) != uf.find(j) and hamming(jobs[i].simhash, jobs[j].simhash) <= SIMHASH_MAX_DISTANCE:
                    uf.union(i, j)

    groups: dict[int, list[int]] = defaultdict(list)
    for i in range(len(jobs)):
        groups[uf.find(i)].append(i)
    for members in groups.values():
        anchor = min(jobs[i].id for i in members)
        cid = "c" + hashlib.sha1(anchor.encode()).hexdigest()[:12]
        for i in members:
            jobs[i].cluster_id = cid
    return len(groups)
