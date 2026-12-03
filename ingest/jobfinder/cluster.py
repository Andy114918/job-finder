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
    """Union-find that refuses merges joining two different openings from one company board.

    Without this, two Reddit postings could end up grouped through a vendor's repost that
    matches both of them.
    """

    def __init__(self, boards: list[str | None], ids: list[str]):
        self.parent = list(range(len(ids)))
        # root -> {board: job id} for company-board postings in that group
        self.members: list[dict[str, str]] = [({b: ids[i]} if b else {}) for i, b in enumerate(boards)]

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> bool:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return True
        ma, mb = self.members[ra], self.members[rb]
        if any(board in mb and mb[board] != job for board, job in ma.items()):
            return False
        keep, drop = min(ra, rb), max(ra, rb)
        self.parent[drop] = keep
        self.members[keep] = {**ma, **mb}
        self.members[drop] = {}
        return True


def ats_board(job: Job) -> str | None:
    """'greenhouse:stripe' for company-board jobs, None for C2C posts."""
    if job.source_kind != "ats":
        return None
    return f"{job.source}:{job.native_id.split(':', 1)[0]}"


def _separate_openings(a: Job, b: Job) -> bool:
    """Two postings on the same company board have different job ids: different openings,
    even with the same title, city or a templated description."""
    board = ats_board(a)
    return board is not None and board == ats_board(b) and a.id != b.id


def assign_clusters(jobs: list[Job]) -> int:
    """Set job.cluster_id on every job. Returns the number of clusters."""
    uf = _UnionFind([ats_board(j) for j in jobs], [j.id for j in jobs])

    # Exact keys (same link / same post) first, then the looser ones.
    by_key: dict[str, list[int]] = defaultdict(list)
    for i, job in enumerate(jobs):
        for key in job.keys:
            by_key[key].append(i)
    ordered = sorted(by_key.items(), key=lambda kv: 0 if kv[0].startswith(("url:", "post:")) else 1)
    for _key, members in ordered:
        for j in members[1:]:
            uf.union(members[0], j)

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
                if (uf.find(i) != uf.find(j) and not _separate_openings(jobs[i], jobs[j])
                        and hamming(jobs[i].simhash, jobs[j].simhash) <= SIMHASH_MAX_DISTANCE):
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
