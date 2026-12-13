"""Unit and invariant tests for the manual LRU cache."""

import random
import unittest

from lru_cache import DoublyLinkedList, LRUCache, Node


class LRUCacheTests(unittest.TestCase):
    def test_basic_insertion_retrieval_and_miss(self):
        cache = LRUCache(2)
        cache.put(1, 10)
        self.assertEqual(cache.get(1), 10)
        self.assertEqual(cache.get(9), -1)

    def test_capacity_one(self):
        cache = LRUCache(1)
        cache.put(1, 10)
        cache.put(2, 20)
        self.assertEqual(cache.get(1), -1)
        self.assertEqual(cache.get(2), 20)

    def test_invalid_capacity(self):
        for capacity in (0, -1, 1.5, True):
            with self.subTest(capacity=capacity):
                with self.assertRaises(ValueError):
                    LRUCache(capacity)

    def test_lru_eviction_and_repeated_eviction(self):
        cache = LRUCache(2)
        cache.put(1, 10)
        cache.put(2, 20)
        cache.put(3, 30)
        self.assertEqual(cache.get(1), -1)
        cache.put(4, 40)
        self.assertEqual(cache.get(2), -1)
        self.assertEqual(cache.get(3), 30)
        self.assertEqual(cache.get(4), 40)

    def test_get_updates_recency(self):
        cache = LRUCache(2)
        cache.put(1, 10)
        cache.put(2, 20)
        self.assertEqual(cache.get(1), 10)
        cache.put(3, 30)
        self.assertEqual(cache.get(2), -1)
        self.assertEqual(cache._recency.keys_mru_to_lru(), [3, 1])

    def test_put_updates_recency(self):
        cache = LRUCache(2)
        cache.put(1, 10)
        cache.put(2, 20)
        cache.put(1, 11)
        cache.put(3, 30)
        self.assertEqual(cache.get(2), -1)
        self.assertEqual(cache.get(1), 11)

    def test_update_existing_key_without_eviction(self):
        cache = LRUCache(2)
        cache.put(1, 10)
        cache.put(2, 20)
        cache.put(1, 100)
        self.assertEqual(len(cache._nodes), 2)
        self.assertEqual(cache.get(1), 100)
        self.assertEqual(cache.get(2), 20)

    def test_repeated_access_to_same_key(self):
        cache = LRUCache(3)
        cache.put(1, 10)
        cache.put(2, 20)
        cache.put(3, 30)
        for _ in range(5):
            self.assertEqual(cache.get(1), 10)
        self.assertEqual(cache._recency.keys_mru_to_lru(), [1, 3, 2])
        self.assertTrue(cache.validate_invariants())

    def test_list_pointer_consistency_and_sentinel_integrity(self):
        linked = DoublyLinkedList()
        first, second = Node(1, 10), Node(2, 20)
        self.assertIs(linked._head.next, linked._tail)
        self.assertIs(linked._tail.prev, linked._head)
        linked.add_mru(first)
        linked.add_mru(second)
        self.assertIs(linked._head.next, second)
        self.assertIs(second.prev, linked._head)
        self.assertIs(second.next, first)
        self.assertIs(first.prev, second)
        self.assertIs(first.next, linked._tail)
        self.assertIs(linked._tail.prev, first)
        self.assertTrue(linked.validate())
        linked.move_to_mru(first)
        self.assertEqual(linked.keys_mru_to_lru(), [1, 2])
        removed = linked.pop_lru()
        self.assertIs(removed, second)
        self.assertIs(second.prev, None)
        self.assertIs(second.next, None)
        self.assertTrue(linked.validate())
        self.assertIs(linked._head.prev, None)
        self.assertIs(linked._tail.next, None)

    def test_hash_map_linked_list_capacity_invariants(self):
        cache = LRUCache(2)
        for key in range(10):
            cache.put(key, key * 10)
            self.assertLessEqual(len(cache._nodes), cache.capacity)
            self.assertTrue(cache.validate_invariants())
        list_nodes = list(cache._iter_nodes())
        self.assertEqual(len(list_nodes), len(cache._nodes))
        self.assertTrue(all(cache._nodes[node.key] is node for node in list_nodes))

    def test_randomized_sequences_against_reference(self):
        randomizer = random.Random(7319)
        for capacity in (1, 2, 4, 7):
            cache = LRUCache(capacity)
            reference = {}  # key -> value; insertion order is LRU to MRU.
            for _ in range(500):
                key = randomizer.randrange(10)
                if randomizer.random() < 0.55:
                    value = randomizer.randrange(-100, 101)
                    cache.put(key, value)
                    if key in reference:
                        del reference[key]
                    reference[key] = value
                    if len(reference) > capacity:
                        del reference[next(iter(reference))]
                else:
                    expected = reference.get(key, -1)
                    self.assertEqual(cache.get(key), expected)
                    if key in reference:
                        value = reference.pop(key)
                        reference[key] = value
                self.assertTrue(cache.validate_invariants())
                self.assertEqual(cache._recency.keys_mru_to_lru(),
                                 list(reversed(reference.keys())))


if __name__ == "__main__":
    unittest.main()
