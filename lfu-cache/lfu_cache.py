"""An LFU cache with LRU tie breaking and constant average operation time."""

from __future__ import annotations

from collections.abc import Hashable
from dataclasses import dataclass, field
from typing import Any


@dataclass(eq=False)
class Node:
    """A cache entry or sentinel. Links are owned by one list at a time."""

    key: Hashable | None
    value: Any
    frequency: int = 1
    prev: Node | None = field(default=None, repr=False)
    next: Node | None = field(default=None, repr=False)
    _owner: DoublyLinkedList | None = field(default=None, repr=False)


class DoublyLinkedList:
    """Recency order from most recent at head to least recent at tail."""

    def __init__(self) -> None:
        self.head = Node(None, None, 0)
        self.tail = Node(None, None, 0)
        self.head.next = self.tail
        self.tail.prev = self.head
        self.head._owner = self
        self.tail._owner = self
        self.size = 0

    def add_first(self, node: Node) -> None:
        """Insert a detached node immediately after the head sentinel."""
        if node._owner is not None or node.prev is not None or node.next is not None:
            raise ValueError("Node must be detached before insertion.")
        first = self.head.next
        assert first is not None
        node.prev, node.next = self.head, first
        self.head.next = first.prev = node
        node._owner = self
        self.size += 1

    def remove(self, node: Node) -> None:
        """Unlink a member in constant time and clear its pointers."""
        if node._owner is not self or node is self.head or node is self.tail:
            raise ValueError("Node is not an entry in this list.")
        previous, following = node.prev, node.next
        assert previous is not None and following is not None
        previous.next, following.prev = following, previous
        node.prev = node.next = node._owner = None
        self.size -= 1

    def remove_last(self) -> Node:
        """Remove and return the least recently used member."""
        if self.is_empty():
            raise IndexError("Cannot remove from an empty list.")
        last = self.tail.prev
        assert last is not None
        self.remove(last)
        return last

    def is_empty(self) -> bool:
        return self.size == 0

    def nodes(self) -> tuple[Node, ...]:
        """Return members in recency order for inspection in a healthy list."""
        result = []
        current = self.head.next
        while current is not self.tail:
            assert current is not None
            result.append(current)
            current = current.next
        return tuple(result)

    def validate_invariants(self) -> None:
        """Check links and ownership in O(n), for debugging and tests only."""
        assert self.head.prev is None and self.tail.next is None
        assert self.head._owner is self and self.tail._owner is self
        previous, current = self.head, self.head.next
        seen = {id(self.head)}
        count = 0
        while current is not self.tail:
            assert current is not None and id(current) not in seen
            assert current.prev is previous and current._owner is self
            seen.add(id(current))
            count += 1
            previous, current = current, current.next
        assert self.tail.prev is previous and previous.next is self.tail
        assert count == self.size


@dataclass(frozen=True)
class CacheMetrics:
    """Counters for get calls and capacity-driven evictions."""

    hits: int
    misses: int
    evictions: int
    insertions: int

    @property
    def hit_rate(self) -> float:
        total = self.hits + self.misses
        return self.hits / total if total else 0.0

    @property
    def miss_rate(self) -> float:
        total = self.hits + self.misses
        return self.misses / total if total else 0.0

    @property
    def eviction_rate(self) -> float:
        """Fraction of new insertions that evicted an existing entry."""
        return self.evictions / self.insertions if self.insertions else 0.0


class LFUCache:
    """LFU cache with LRU ties. Compound operations require external locking.

    get returns -1 for a miss, which is ambiguous if -1 is a stored value.
    Use contains() for a nonmutating presence check when that matters.
    """

    def __init__(self, capacity: int) -> None:
        if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 0:
            raise ValueError("Capacity must be a nonnegative integer.")
        self._capacity = capacity
        self._size = 0
        self._nodes: dict[Hashable, Node] = {}
        self._buckets: dict[int, DoublyLinkedList] = {}
        self._min_freq = 0
        self._hits = self._misses = self._evictions = self._insertions = 0

    @property
    def capacity(self) -> int:
        return self._capacity

    @property
    def size(self) -> int:
        return self._size

    @property
    def min_freq(self) -> int:
        return self._min_freq

    @property
    def metrics(self) -> CacheMetrics:
        return CacheMetrics(self._hits, self._misses, self._evictions, self._insertions)

    @property
    def eviction_rate(self) -> float:
        """Fraction of new insertions that caused an eviction."""
        return self.metrics.eviction_rate

    def contains(self, key: Hashable) -> bool:
        """Check presence without affecting frequency or metrics."""
        return key in self._nodes

    def _bucket(self, frequency: int) -> DoublyLinkedList:
        bucket = self._buckets.get(frequency)
        if bucket is None:
            bucket = self._buckets[frequency] = DoublyLinkedList()
        return bucket

    def _promote(self, node: Node) -> None:
        frequency = node.frequency
        bucket = self._buckets[frequency]
        bucket.remove(node)
        if bucket.is_empty():
            del self._buckets[frequency]
            if self._min_freq == frequency:
                self._min_freq = frequency + 1
        node.frequency += 1
        self._bucket(node.frequency).add_first(node)

    def get(self, key: Hashable) -> Any:
        """Return and promote a value, or return -1 without changing entries."""
        node = self._nodes.get(key)
        if node is None:
            self._misses += 1
            return -1
        self._hits += 1
        self._promote(node)
        return node.value

    def put(self, key: Hashable, value: Any) -> None:
        """Insert a new key or update and promote an existing key."""
        node = self._nodes.get(key)
        if self.capacity == 0:
            return
        if node is not None:
            node.value = value
            self._promote(node)
            return
        if self._size == self.capacity:
            bucket = self._buckets[self._min_freq]
            victim = bucket.remove_last()
            del self._nodes[victim.key]
            self._size -= 1
            self._evictions += 1
            if bucket.is_empty():
                del self._buckets[self._min_freq]
        node = Node(key, value)
        self._nodes[key] = node
        self._bucket(1).add_first(node)
        self._min_freq = 1
        self._size += 1
        self._insertions += 1

    def snapshot(self) -> dict[str, Any]:
        """Return a deterministic structural view for demos and debugging.

        Buckets list keys from most to least recently used. Stored values are
        referenced, so callers should avoid mutating them when inspecting.
        """
        return {
            "keys": {key: (node.value, node.frequency) for key, node in self._nodes.items()},
            "buckets": {freq: tuple(node.key for node in self._buckets[freq].nodes())
                        for freq in sorted(self._buckets)},
            "min_freq": self._min_freq,
        }

    def validate_invariants(self) -> None:
        """Check all structures in O(capacity); never called by get or put."""
        assert 0 <= self._size <= self.capacity
        assert self._size == len(self._nodes)
        assert self._min_freq == (min(self._buckets) if self._buckets else 0)
        seen: set[int] = set()
        for frequency, bucket in self._buckets.items():
            assert frequency >= 1 and not bucket.is_empty()
            bucket.validate_invariants()
            for node in bucket.nodes():
                assert id(node) not in seen
                seen.add(id(node))
                assert node.frequency == frequency
                assert self._nodes.get(node.key) is node
        assert len(seen) == self._size
