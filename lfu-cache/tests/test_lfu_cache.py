"""Behavioral and invariant tests for LFU eviction with LRU ties."""

import random
import unittest
from unittest.mock import patch

from lfu_cache import DoublyLinkedList, LFUCache, Node


class ReferenceLFU:
    """Slow independent model using logical timestamps and a full scan."""

    def __init__(self, capacity):
        self.capacity = capacity
        self.entries = {}
        self.tick = 0
        self.hits = self.misses = self.evictions = self.insertions = 0

    def get(self, key):
        if key not in self.entries:
            self.misses += 1
            return -1
        value, frequency, _ = self.entries[key]
        self.tick += 1
        self.entries[key] = (value, frequency + 1, self.tick)
        self.hits += 1
        return value

    def put(self, key, value):
        if not self.capacity:
            return
        self.tick += 1
        if key in self.entries:
            _, frequency, _ = self.entries[key]
            self.entries[key] = (value, frequency + 1, self.tick)
            return
        if len(self.entries) == self.capacity:
            victim = min(self.entries, key=lambda k: self.entries[k][1:])
            del self.entries[victim]
            self.evictions += 1
        self.entries[key] = (value, 1, self.tick)
        self.insertions += 1

    def snapshot(self):
        frequencies = sorted({entry[1] for entry in self.entries.values()})
        buckets = {}
        for frequency in frequencies:
            members = [key for key, entry in self.entries.items() if entry[1] == frequency]
            buckets[frequency] = tuple(sorted(members, key=lambda k: self.entries[k][2], reverse=True))
        return {"keys": {key: entry[:2] for key, entry in self.entries.items()},
                "buckets": buckets, "min_freq": min(frequencies, default=0)}


class LFUCacheTests(unittest.TestCase):
    def test_basic_insert_get_and_miss(self):
        cache = LFUCache(2)
        cache.put(1, 10)
        cache.put(2, 20)
        self.assertEqual(cache.snapshot()["buckets"], {1: (2, 1)})
        self.assertEqual(cache.get(1), 10)
        before = cache.snapshot()
        self.assertEqual(cache.get(9), -1)
        self.assertEqual(cache.snapshot(), before)
        self.assertEqual(cache.min_freq, 1)
        cache.validate_invariants()

    def test_lfu_eviction_and_lru_ties(self):
        cache = LFUCache(3)
        for key in (1, 2, 3):
            cache.put(key, key)
        cache.get(1)
        cache.put(4, 4)
        self.assertFalse(cache.contains(2))
        self.assertTrue(cache.contains(1))
        self.assertEqual(cache.snapshot()["buckets"][1], (4, 3))
        cache.validate_invariants()

    def test_existing_update_promotes_without_eviction(self):
        cache = LFUCache(2)
        cache.put(1, 10)
        cache.put(2, 20)
        cache.put(1, 100)
        self.assertEqual(cache.snapshot()["keys"][1], (100, 2))
        self.assertEqual(cache.size, 2)
        self.assertEqual(cache.metrics.evictions, 0)
        self.assertEqual(cache.metrics.hits, 0)
        cache.validate_invariants()

    def test_minimum_advances_and_empty_buckets_disappear(self):
        cache = LFUCache(2)
        cache.put(1, 1)
        cache.put(2, 2)
        cache.get(1)
        cache.get(2)
        self.assertEqual(cache.min_freq, 2)
        self.assertEqual(cache.snapshot()["buckets"], {2: (2, 1)})
        cache.get(2)
        cache.get(1)
        self.assertEqual(cache.min_freq, 3)
        self.assertEqual(cache.snapshot()["buckets"], {3: (1, 2)})
        cache.put(3, 3)
        self.assertFalse(cache.contains(2))
        self.assertEqual(cache.min_freq, 1)
        cache.validate_invariants()

    def test_zero_and_invalid_capacity(self):
        cache = LFUCache(0)
        cache.put(1, 1)
        self.assertEqual(cache.get(1), -1)
        self.assertEqual((cache.size, cache.min_freq), (0, 0))
        self.assertEqual(cache.metrics.insertions, 0)
        cache.validate_invariants()
        for capacity in (-1, 1.5, True, "2"):
            with self.assertRaises(ValueError):
                LFUCache(capacity)

    def test_capacity_one_repeated_evictions(self):
        cache = LFUCache(1)
        for key in range(20):
            cache.put(key, key)
            self.assertEqual(cache.snapshot()["keys"], {key: (key, 1)})
            cache.get(key)
            cache.validate_invariants()
        self.assertEqual(cache.metrics.evictions, 19)

    def test_stored_minus_one_and_none_key(self):
        cache = LFUCache(2)
        cache.put(None, -1)
        self.assertEqual(cache.get(None), -1)
        self.assertTrue(cache.contains(None))
        self.assertEqual(cache.metrics.hits, 1)
        self.assertEqual(cache.get("absent"), -1)
        self.assertEqual(cache.metrics.misses, 1)
        cache.validate_invariants()

    def test_multiple_frequencies_and_repeated_promotions(self):
        cache = LFUCache(4)
        for key in range(4):
            cache.put(key, key)
            for _ in range(key):
                cache.get(key)
        self.assertEqual(set(cache.snapshot()["buckets"]), {1, 2, 3, 4})
        for _ in range(100):
            cache.get(3)
        self.assertEqual(cache.snapshot()["keys"][3][1], 104)
        cache.validate_invariants()

    def test_metrics_denominators(self):
        cache = LFUCache(2)
        self.assertEqual(cache.metrics.hit_rate, 0)
        cache.put(1, 1)
        cache.put(2, 2)
        cache.get(1)
        cache.get(9)
        cache.put(3, 3)
        cache.put(1, 10)
        metrics = cache.metrics
        self.assertEqual((metrics.hits, metrics.misses, metrics.evictions, metrics.insertions), (1, 1, 1, 3))
        self.assertEqual(metrics.hit_rate, 0.5)
        self.assertEqual(metrics.miss_rate, 0.5)
        self.assertAlmostEqual(metrics.eviction_rate, 1 / 3)

    def test_linked_list_pointer_and_membership_rules(self):
        first, second = DoublyLinkedList(), DoublyLinkedList()
        a, b, c = Node("a", 1), Node("b", 2), Node("c", 3)
        first.add_first(a)
        first.add_first(b)
        first.add_first(c)
        with self.assertRaises(ValueError):
            first.add_first(a)
        with self.assertRaises(ValueError):
            second.add_first(a)
        with self.assertRaises(ValueError):
            second.remove(a)
        first.remove(b)
        self.assertIsNone(b.prev)
        self.assertIsNone(b.next)
        self.assertIs(c.next, a)
        self.assertIs(a.prev, c)
        self.assertIs(first.remove_last(), a)
        first.validate_invariants()
        first.remove(c)
        first.validate_invariants()
        with self.assertRaises(IndexError):
            first.remove_last()
        with self.assertRaises(ValueError):
            first.remove(first.head)
        second.add_first(b)
        second.validate_invariants()

    def test_debug_checker_detects_broken_links(self):
        cache = LFUCache(1)
        cache.put(1, 1)
        cache._nodes[1].prev = None
        with self.assertRaises(AssertionError):
            cache.validate_invariants()

    def test_hot_path_does_not_traverse_lists(self):
        cache = LFUCache(2)
        with patch.object(DoublyLinkedList, "nodes", side_effect=AssertionError("scan")):
            cache.put(1, 1)
            cache.put(2, 2)
            cache.get(1)
            cache.put(3, 3)
            cache.put(1, 10)
        cache.validate_invariants()

    def test_canonical_leetcode_sequence(self):
        cache = LFUCache(2)
        results = [cache.put(1, 1), cache.put(2, 2), cache.get(1), cache.put(3, 3),
                   cache.get(2), cache.get(3), cache.put(4, 4), cache.get(1),
                   cache.get(3), cache.get(4)]
        self.assertEqual(results, [None, None, 1, None, -1, 3, None, -1, 3, 4])
        cache.validate_invariants()

    def test_seeded_reference_7500_operations(self):
        rng = random.Random(460)
        for capacity in (0, 1, 2, 3, 8):
            cache, reference = LFUCache(capacity), ReferenceLFU(capacity)
            for _ in range(1500):
                key = rng.randrange(12)
                old_keys = set(cache.snapshot()["keys"])
                old_evictions = reference.evictions
                if rng.random() < 0.48:
                    self.assertEqual(cache.get(key), reference.get(key))
                else:
                    value = rng.randint(-3, 20)
                    cache.put(key, value)
                    reference.put(key, value)
                cache.validate_invariants()
                snapshot = cache.snapshot()
                self.assertEqual(snapshot, reference.snapshot())
                if reference.evictions > old_evictions:
                    removed = old_keys - set(snapshot["keys"])
                    self.assertEqual(len(removed), 1)
                    self.assertEqual(removed, old_keys - set(reference.entries))
                metrics = cache.metrics
                self.assertEqual((metrics.hits, metrics.misses, metrics.evictions, metrics.insertions),
                                 (reference.hits, reference.misses, reference.evictions, reference.insertions))


if __name__ == "__main__":
    unittest.main()
