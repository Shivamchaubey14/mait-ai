"""
A BK-tree over hex hash strings, for near-duplicate search that stays fast as the table grows.

The naive way to find "every photo within N bits of this one" is to compare against all of them —
fine for a few thousand, but at ~1,000 inseminations a day the fingerprint table passes a hundred
thousand rows inside a year and the all-pairs scan turns a reconciliation job into a crawl.

A BK-tree exploits the fact that Hamming distance is a metric (the triangle inequality holds). Each
node keeps children keyed by their exact distance from it; a radius-``r`` search only descends into
children whose key lies in ``[d - r, d + r]``, so most of the tree is skipped. Search is roughly
``O(log N)`` on real data instead of ``O(N)``.

This tree is built and queried inside one process — the scheduled reconciliation sweep
(``tasks.reconcile_near_duplicates``). It is deliberately *not* cached across Celery workers: a
per-worker copy would drift out of step with other workers' uploads and silently miss collisions.
Building it once per sweep from the database is both correct and cheap enough for a nightly job.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any


class _Node:
    __slots__ = ("value", "payloads", "children")

    def __init__(self, value: str, payload: Any) -> None:
        self.value = value
        # Several records can share one fingerprint (the same picture submitted twice). They live on
        # one node rather than as distance-0 children, which a BK-tree cannot represent.
        self.payloads: list[Any] = [payload]
        self.children: dict[int, _Node] = {}


class BKTree:
    """A BK-tree. ``distance`` must be a true metric over the values added (here: Hamming)."""

    def __init__(self, distance: Callable[[str, str], int]) -> None:
        self._distance = distance
        self._root: _Node | None = None
        self._size = 0

    def __len__(self) -> int:
        return self._size

    def add(self, value: str, payload: Any) -> None:
        self._size += 1
        if self._root is None:
            self._root = _Node(value, payload)
            return
        node = self._root
        while True:
            d = self._distance(node.value, value)
            if d == 0:
                node.payloads.append(payload)
                return
            child = node.children.get(d)
            if child is None:
                node.children[d] = _Node(value, payload)
                return
            node = child

    def query(self, value: str, radius: int) -> Iterator[tuple[int, Any]]:
        """Yield ``(distance, payload)`` for every stored value within ``radius`` of ``value``."""
        if self._root is None:
            return
        stack = [self._root]
        while stack:
            node = stack.pop()
            d = self._distance(node.value, value)
            if 0 <= d <= radius:
                for payload in node.payloads:
                    yield d, payload
            # The triangle inequality: a value within `radius` of the target can only sit on a child
            # whose key is within `radius` of this node's distance to the target.
            lo, hi = d - radius, d + radius
            for key, child in node.children.items():
                if lo <= key <= hi:
                    stack.append(child)
