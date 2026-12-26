"""Manage independent geometric searches, two CPU compute threads at most."""
from __future__ import annotations

import random
import time
from concurrent.futures import ThreadPoolExecutor

from .native import Native, native_available
from .quick import pack


class Portfolio:
    def __init__(self, session):
        self.s = session
        self.order = session.order
        self.rng = random.Random(session.seed)
        self.workers = []
        self.pool = None
        if native_available():
            try:
                self.workers = [Native(self.order) for _ in range(2)]
            except (ValueError, OSError) as exc:
                session.failures[str(exc)] += 1

    def __enter__(self):
        if self.workers:
            self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="geometry")
        return self

    def __exit__(self, *exc):
        if self.pool:
            self.pool.shutdown(wait=True)
        for w in self.workers:
            for k, v in w.stats.items():
                self.s.stats["native_"+k] += v

    def batch(self, items, attempt=0, initial=None, seconds=None):
        """Each side has its own no-fit cache, RNG and scratch memory."""
        seed = self.rng.getrandbits(63)
        if not self.workers:
            yield pack(self.order, items, min(attempt,3), seed)
            return
        levels = 56 if attempt < 4 else self.rng.choice([45,66,88,112])
        styles = (0, 1) if attempt == 0 else (2, 3) if attempt == 1 else (4,4)
        if attempt >= 2:
            styles = (4,64) if attempt%2 == 0 else (4,4)
        dt = max(.001, self.s.left()) if seconds is None else seconds
        task = self.pool.submit(self.workers[1].search, items, seed+1, styles[1],levels,dt,initial)
        first = self.workers[0].search(items, seed, styles[0], levels,dt,initial)
        if first:
            yield first
        other = task.result()
        if other:
            yield other

    def polish(self, items, poses):
        if not self.workers:
            return None
        return self.workers[0].search(items, self.rng.getrandbits(63), 10, 15,
                                      min(.15,self.s.left()),poses)
