"""Demonstrate LFU promotion, eviction and comparison with a simple LRU."""

from lfu_cache import LFUCache


def compare_workload(keys: tuple[int, ...], capacity: int = 3) -> tuple[int, int]:
    """Count read-through hits for LFU and a small reference LRU."""
    lfu = LFUCache(capacity)
    lru: dict[int, int] = {}
    lru_hits = 0
    for key in keys:
        if lfu.get(key) == -1:
            lfu.put(key, key)
        if key in lru:
            lru_hits += 1
            lru[key] = lru.pop(key)
        else:
            if capacity == 0:
                continue
            if len(lru) == capacity:
                del lru[next(iter(lru))]
            lru[key] = key
    return lfu.metrics.hits, lru_hits


def main() -> None:
    cache = LFUCache(2)
    operations = (("put", 1, 1), ("put", 2, 2), ("get", 1), ("put", 3, 3),
                  ("get", 2), ("get", 3), ("put", 4, 4), ("get", 1),
                  ("get", 3), ("get", 4))
    print("Canonical sequence, buckets shown most recent first")
    for operation in operations:
        if operation[0] == "put":
            result = cache.put(operation[1], operation[2])
        else:
            result = cache.get(operation[1])
        print(f"{operation} -> {result}; {cache.snapshot()}")
        cache.validate_invariants()
    print("Metrics:", cache.metrics)
    for name, workload in (
        ("stable hot keys and scan", (1, 2) * 5 + (3, 4, 5, 1, 2)),
        ("changing hot set", (1,) * 8 + (2, 3, 4) * 5),
    ):
        lfu_hits, lru_hits = compare_workload(workload)
        print(f"{name}: LFU hits={lfu_hits}, LRU hits={lru_hits}, reads={len(workload)}")


if __name__ == "__main__":
    main()
