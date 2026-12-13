"""Run the required deterministic LRU cache demonstration."""

from lru_cache import LRUCache


def main() -> None:
    cache = LRUCache(2)
    cache.put(1, 10)
    cache.put(2, 20)
    print(f"get(1) -> {cache.get(1)}")
    cache.put(3, 30)
    print(f"get(2) -> {cache.get(2)}")
    print(f"get(3) -> {cache.get(3)}")
    cache.put(1, 100)
    cache.put(4, 40)
    print(f"get(1) -> {cache.get(1)}")
    print(f"get(4) -> {cache.get(4)}")


if __name__ == "__main__":
    main()
