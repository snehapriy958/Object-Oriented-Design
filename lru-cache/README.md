# LRU Cache

## 1. Project Overview

This project implements a fixed-capacity Least Recently Used cache, following the core behavior of LeetCode 146. A cache keeps recently useful values in fast memory so callers can avoid repeating a more expensive lookup or computation. The implementation uses a Python dictionary for key lookup and a manually implemented doubly linked list for recency order.

## 2. Problem Statement

Design a cache with `get(key)` and `put(key, value)`. A successful `get` and every `put` make that key the most recently used. When inserting a new key would exceed capacity, evict the least recently used entry. Both operations must take O(1) average time.

## 3. Functional Requirements

- Construct a cache with a positive fixed capacity.
- Retrieve a cached value or return `-1` for a miss.
- Insert new values, update existing values, and update their recency.
- Evict the least recently used key when a new insertion exceeds capacity.
- Preserve map/list consistency and the capacity bound.

## 4. Non-Functional Requirements

- **Implemented:** O(1) average cache operations, O(capacity) storage, explicit pointer operations, type hints, and diagnostic invariant checks.
- **Not implemented:** thread safety, expiration, persistence, metrics, admission control, distributed coherence, or a configurable eviction policy. These are product/system requirements beyond the interview cache.

## 5. Assumptions and Business Rules

- Capacity must be a positive integer; `bool` is rejected even though it is an `int` subclass in Python.
- Keys and values are integers, matching the LeetCode problem. `-1` is the required miss marker, so callers should avoid using `-1` as a value when they need to distinguish a hit from a miss through `get` alone.
- MRU is immediately after the head sentinel. LRU is immediately before the tail sentinel.
- A successful `get` and every `put`, including an update, makes the key MRU. A miss does not change order.
- The cache is in-process and not synchronized across threads.

## 6. Approach and Design Thinking

### What caching is; hits and misses

A cache stores results or data closer to the consumer than the slower source. If the requested key is present, it is a **cache hit** and the cached value is returned. If absent, it is a **cache miss**; in a real application the caller usually fetches from an origin and may then insert the result. A cache trades memory for lower repeated-access latency and reduced load on the origin.

### LRU policy

Least Recently Used assumes entries used recently are more likely to be used again soon. Each successful access refreshes recency. Under pressure, the least recently used entry is discarded. This policy is deterministic for the access sequence, but it cannot predict future demand and can perform poorly on some cyclic workloads.

### Brute-force list approach

One simple implementation stores `(key, value)` pairs in a list ordered MRU to LRU. A hit searches for the key, removes it and moves it to index zero; inserting a full cache removes the last item. This is easy to understand, but searching is O(capacity) and shifting elements on insert/remove is also O(capacity). It does not meet the required O(1) average operation time.

### Why the hash map and doubly linked list

A hash map alone finds a value quickly but does not retain a usable recency order. Knowing which key is oldest would require scanning timestamps or maintaining a separate ordered structure. The list provides explicit order; the map points directly to the list node for each key. A doubly linked node can be unlinked and inserted at the front with a fixed number of pointer updates, without searching. Therefore dictionary lookup plus list movement/eviction are O(1) average.

A singly linked list has no pointer to a node's predecessor. Removing a known node generally requires scanning from the head to find that predecessor, making an access O(n). With a doubly linked list, each node retains both `prev` and `next`, so removal is constant time.

### Sentinel nodes and pointers

The head and tail sentinels are permanent boundary nodes without cache keys. Empty order is `head <-> tail`. They ensure every real node has both a predecessor and successor. Inserting at MRU always updates the same four links; removing any data node always connects its predecessor directly to its successor. This avoids special cases for empty, first and last data nodes.

For adjacent nodes `A` and `B`, the links agree in both directions: `A.next is B` and `B.prev is A`. To insert `N` after the head, connect `N.prev=head`, `N.next=old_first`, `head.next=N`, `old_first.prev=N`. To remove `N`, connect `N.prev.next=N.next` and `N.next.prev=N.prev`, then detach `N`.

## 7. Class Diagram

```mermaid
classDiagram
    class Node {
      +key: int
      +value: int
      +prev: Node
      +next: Node
      -owner: DoublyLinkedList
    }
    class DoublyLinkedList {
      -head: Node
      -tail: Node
      -size: int
      +add_mru(node)
      +remove(node)
      +move_to_mru(node)
      +pop_lru() Node
      +keys_mru_to_lru() list
      +validate() bool
    }
    class LRUCache {
      +capacity: int
      -nodes: dict[int, Node]
      -recency: DoublyLinkedList
      +get(key) int
      +put(key, value)
      +validate_invariants() bool
    }
    DoublyLinkedList "1" *-- "2" Node : head and tail sentinels
    DoublyLinkedList "1" *-- "0..capacity" Node : ordered entries
    LRUCache "1" *-- "1" DoublyLinkedList : owns ordering
    LRUCache "1" --> "0..capacity" Node : dictionary references
```

## 8. Class-by-Class Explanation

| Class | Responsibility and relationships |
|---|---|
| `Node` | Holds one key/value pair and direct previous/next references. Sentinels use an empty node. `_owner` records which list currently contains a data node, preventing accidental cross-list removal. |
| `DoublyLinkedList` | Encapsulates sentinel boundaries and all order operations. It is the single source of truth for recency. Diagnostic snapshots and validation traverse the list, but cache hot paths do not call them. |
| `LRUCache` | Validates capacity, maps keys to node references, delegates order changes to the list, updates values and evicts from the LRU end. |

`LRUCache` composes one list and a dictionary. The dictionary and list refer to the same node objects; this deliberate cross-index is checked by `validate_invariants()`.

## 9. System Workflow

### Get and put sequence

```mermaid
sequenceDiagram
    participant Client
    participant Cache as LRUCache
    participant Map as key-to-node dictionary
    participant List as DoublyLinkedList
    Client->>Cache: get(key)
    Cache->>Map: lookup(key)
    alt hit
        Map-->>Cache: node reference
        Cache->>List: move_to_mru(node)
        Cache-->>Client: node.value
    else miss
        Map-->>Cache: no node
        Cache-->>Client: -1
    end
    Client->>Cache: put(key, value)
    Cache->>Map: lookup(key)
    alt existing key
        Cache->>Cache: update value
        Cache->>List: move_to_mru(node)
    else new key
        Cache->>List: add_mru(new node)
        Cache->>Map: map key to node
        opt size exceeds capacity
            Cache->>List: pop_lru()
            Cache->>Map: delete evicted key
        end
    end
```

### Pointer movement at a glance

```mermaid
flowchart LR
    subgraph Before[Before moving N to MRU]
      H1[HEAD] <--> A1[A] <--> N1[N] <--> B1[B] <--> T1[TAIL]
    end
    subgraph After[After unlink and insert after HEAD]
      H2[HEAD] <--> N2[N] <--> A2[A] <--> B2[B] <--> T2[TAIL]
    end
```

The implementation applies the relinking in `remove` followed by `add_mru`. These pointer edits are a constant number of assignments, regardless of list size.

## 10. Implementation Explanation

### Method-by-method

- `Node.__init__` initializes key/value and null links. The same class supplies sentinels and data entries.
- `DoublyLinkedList.__init__` connects `head.next` to `tail` and `tail.prev` to `head`; the outer links remain `None`.
- `add_mru(node)` rejects sentinels, linked nodes and nodes owned by another list, then inserts after head.
- `remove(node)` rejects sentinels and nodes not owned by this list, bridges predecessor to successor, detaches the node and decrements size.
- `move_to_mru(node)` leaves the current MRU in place; otherwise it removes and reinserts the same node.
- `pop_lru()` returns `None` when empty; otherwise removes `tail.prev` and returns that node.
- `keys_mru_to_lru()` is a diagnostic traversal for demonstration and tests, not a cache operation.
- `validate()` traverses links to verify reciprocal pointers, endpoint sentinels and size count. It is a diagnostic O(n) check and is not run by get/put.
- `LRUCache.__init__` rejects non-positive/non-integer capacity and creates an empty map/list.
- `get(key)` performs one map lookup. On hit it moves the node to MRU and returns its value; on miss it returns `-1` without mutation.
- `put(key, value)` updates and moves an existing node, or creates a new node and inserts it at MRU. If over capacity, it pops one LRU node and deletes that node's key from the map.
- `validate_invariants()` checks size, capacity, list structure and that every list node is the exact object indexed by its key. It performs a full traversal only when explicitly requested.

### Insertion, update, deletion and eviction

For a new key, `put` creates one node, inserts it next to the head, adds a dictionary reference, and if needed removes the tail-adjacent node and its key mapping. For an existing key, no node is allocated and no capacity slot is consumed: only its value changes and it moves to MRU. `get` uses its map-held node reference, so it can unlink that exact node directly.

## 11. Dry Run

Notation: map shows `key -> value`; list order is **MRU to LRU** (`HEAD -> ... -> TAIL`). Most/least recent are taken from the list ends. The capacity is two.

| # | Operation | Hash map | List (MRU → LRU) | MRU | LRU | Evicted | Return | Pointer changes / explanation |
|---:|---|---|---|---:|---:|---|---:|---|
| 0 | Initial | `{}` | `[]` | — | — | — | — | `HEAD.next=TAIL`, `TAIL.prev=HEAD`. |
| 1 | `put(1, 10)` | `{1→10}` | `[1]` | 1 | 1 | — | — | New N1 inserted after HEAD; old first was TAIL, so both sentinel links point to N1. |
| 2 | `put(2, 20)` | `{1→10, 2→20}` | `[2, 1]` | 2 | 1 | — | — | N2 inserted between HEAD and N1; `N2.next=N1`, `N1.prev=N2`. |
| 3 | `get(1)` | `{1→10, 2→20}` | `[1, 2]` | 1 | 2 | — | 10 | N1 unlinked by joining N2 to TAIL, then inserted between HEAD and N2. |
| 4 | `put(3, 30)` | `{1→10, 3→30}` | `[3, 1]` | 3 | 1 | 2 | — | N3 inserted after HEAD. Over capacity, `TAIL.prev` (N2) is unlinked; key 2 is deleted from map. |
| 5 | `get(2)` | `{1→10, 3→30}` | `[3, 1]` | 3 | 1 | — | -1 | Map miss; no pointers change. |
| 6 | `get(3)` | `{1→10, 3→30}` | `[3, 1]` | 3 | 1 | — | 30 | N3 is already MRU; list remains unchanged. |
| 7 | `put(1, 100)` | `{1→100, 3→30}` | `[1, 3]` | 1 | 3 | — | — | Update N1's value; unlink N1 from after N3 and insert it after HEAD. No eviction. |
| 8 | `put(4, 40)` | `{1→100, 4→40}` | `[4, 1]` | 4 | 1 | 3 | — | N4 inserted after HEAD; N3 at `TAIL.prev` is removed and key 3 deleted. |

At every step the map has one reference for every real list node, the list has no duplicate key, and its size never exceeds two after `put` completes.

## 12. OOP Principles

- **Abstraction:** `LRUCache` exposes get/put while hiding pointer choreography behind `DoublyLinkedList` operations.
- **Encapsulation:** list links are mutated through list methods; the cache owns its map and recency list.
- **Inheritance:** no inheritance is needed; the implementation does not add subclasses without varying behavior.
- **Polymorphism:** there are no variant cache policies in scope, so runtime subtype polymorphism is not forced.
- **Composition:** `LRUCache` owns a `DoublyLinkedList` and its map; the list links nodes.
- **Association:** the map points to the same nodes linked by the list.

## 13. SOLID Principles

- **Single Responsibility:** `Node` stores links/data, `DoublyLinkedList` manages order, and `LRUCache` coordinates key semantics and eviction.
- **Open-Closed:** the current policy is fixed LRU. A future cache-policy interface could allow alternative eviction, but adding it now would add complexity without a requirement.
- **Liskov Substitution:** no inheritance hierarchy is used, so LSP is not directly demonstrated.
- **Interface Segregation:** the public cache API is small; the internal list exposes only the operations the cache needs plus diagnostics.
- **Dependency Inversion:** the cache uses a concrete list because the data structure is core to the required algorithm. Introducing an abstraction for one implementation would not add practical value here.

## 14. Design Patterns

No separate GoF pattern is required. The implementation combines two data structures for their complementary properties: dictionary indexing and linked recency order. LRU itself is an eviction policy. If policy selection becomes configurable, a policy strategy interface can be introduced; the present implementation keeps the interview solution direct.

### Alternative eviction policies

| Policy | Victim rule | Typical strengths | Limitations |
|---|---|---|---|
| LRU | Least recently accessed | Recency works well for temporal locality; O(1) with map + doubly linked list. | A one-time scan can evict frequently reused entries; exact global LRU is hard in distributed systems. |
| LFU | Lowest access frequency | Retains repeatedly popular entries. | Needs frequency counts and tie-breaking/aging; can be more complex and stale popularity can persist. |
| FIFO | Oldest inserted | Simple queue and predictable eviction. | Ignores reads; a hot old item can be evicted. |
| TTL expiration | Entry whose lifetime elapsed | Enforces freshness/expiration semantics. | Expiration is time-based rather than capacity recency; requires cleanup or lazy expiry. It is often combined with LRU/LFU. |

## 15. Time and Space Complexity

Let `C` be capacity and `n` the number of current entries (`0 ≤ n ≤ C`). Python dictionary operations are O(1) average and O(n) worst case under pathological hash collisions.

| Operation | Average time | Worst case / notes |
|---|---:|---|
| `get(key)` hit | O(1) | Dictionary lookup average O(1); constant pointer rewiring. Hash lookup worst case O(n). |
| `get(key)` miss | O(1) | One dictionary lookup; worst case O(n) hashing. |
| `put` existing key | O(1) | Lookup, assignment, and constant pointer rewiring; hash worst case O(n). |
| `put` new key | O(1) average | Dictionary insert and constant list changes; optional one-node eviction. Hash worst case O(n). |
| `add_mru`, `remove`, `move_to_mru`, `pop_lru` | O(1) | A fixed number of pointer updates; they do not scan. |
| `validate` / diagnostic ordering | O(n) | Explicit full traversal, excluded from normal operations. |
| Space | O(C) | At most C map entries and C data nodes plus two sentinels. |

The overall cache operations are O(1) average; this is not a claim that hash-table operations have strict O(1) worst-case time.

## 16. Edge Cases and Error Handling

- Zero, negative, non-integer and boolean capacities raise `ValueError`.
- A miss returns `-1` and does not alter recency.
- Updating an existing key does not evict another key and does update recency.
- Capacity one works through the same sentinel-based operations without special cases.
- Empty `pop_lru` returns `None`.
- Attempts to add a linked node, remove a sentinel, remove an unlinked node, or move sentinels raise `ValueError`.
- `validate()` and `validate_invariants()` detect broken links, size mismatches, map/list divergence, or capacity violations.

## 17. Repository Structure

```text
lru-cache/
├── README.md
├── lru_cache.py
├── main.py
└── tests/
    └── test_lru_cache.py
```

`lru_cache.py` contains all three required classes. `main.py` demonstrates the required access and eviction behavior. `tests/test_lru_cache.py` covers functionality, invariants and a seeded model comparison.

## 18. How to Run

From this directory:

```bash
python main.py
```

## 19. Testing

```bash
python -m unittest discover -s tests -v
```

The deterministic suite covers insertion, hits/misses, capacity constraints, recency changes, updates, eviction, pointer and sentinel integrity, hash map/list agreement, and 2,000 seeded randomized operations compared with an insertion-ordered reference model. It does not use external cache libraries.

## 20. Example Input and Output

`main.py` runs the required eight-operation scenario. Its printed retrievals are:

```text
get(1) -> 10
get(2) -> -1
get(3) -> 30
get(1) -> 100
get(4) -> 40
```

The final cache contains keys 4 and 1, with 4 most recently used after the last insertion.

## 21. Design Trade-offs and Limitations

The map and linked list duplicate references to the same entries and require consistency. The cache is not thread-safe: simultaneous operations can corrupt links or produce inconsistent map/list state. Integer keys/values and a fixed capacity match the interview prompt but restrict reuse. `get` returns `-1` for misses, which is ambiguous if `-1` is also a valid stored value. Exact LRU incurs writes on every hit, making it costly for read-heavy concurrent workloads. The diagnostic invariant methods are O(n), and must not be added to the hot path.

## 22. Future Improvements

### Real-world applications

- **Backend systems:** cache database query results, rendered fragments, user/session lookups or computed configuration near application workers.
- **Databases:** buffer pools and page caches keep recently accessed data pages in memory; production systems use richer policies and dirty-page handling.
- **Operating systems:** page replacement and filesystem caches use recency signals, often approximated to reduce bookkeeping overhead.
- **API services:** cache responses or expensive downstream results with keys derived from request parameters and authorization scope; TTL and invalidation are usually required for correctness.

### Production considerations

- Add a lock around compound map/list mutations for single-process thread safety. For high throughput, consider sharding, segmented policies or approximate recency.
- A distributed cache needs a shared service or partitioning strategy, network failure handling, serialization, TTL, invalidation and consistency rules. A local LRU is not globally coherent.
- Add metrics for hit/miss ratio, evictions, memory usage and operation latency; make capacity configurable by bytes as well as entry count.
- Define cache-key versioning, tenant isolation, sensitive-data handling and invalidation behavior.
- Consider TTL alongside LRU, admission policies to resist scan pollution, and persistence only if cache warm-up cost warrants it.

### Alternatives

The brute-force list is simpler but O(C) per operation; a hash map alone cannot efficiently identify/order the oldest entry; a singly linked list cannot remove a known node without its predecessor. A built-in ordered mapping can solve this in production Python, but is excluded from the required primary implementation because the goal is to demonstrate the data structure.

## 23. Interview Questions and Answers

1. **What is a cache?** A bounded or managed store of reusable results that avoids repeated access to a slower source.
2. **What is a cache hit?** The requested key exists and its value can be returned from the cache.
3. **What is a miss?** The key is absent; an application generally loads it from the source and may cache it.
4. **What does LRU mean?** Evict the item whose most recent access is oldest.
5. **Why is a list-only solution slow?** Searching and shifting entries costs O(C) as capacity grows.
6. **Why is a hash map alone insufficient?** It finds values but does not provide an O(1) way to find the least recently used key.
7. **Why use a doubly linked list?** A known node can be removed and moved using its previous and next references without scanning.
8. **Why not a singly linked list?** It lacks a direct predecessor pointer, so removing an arbitrary known node usually requires an O(n) search.
9. **Why use sentinels?** They remove empty/first/last special cases; each real node always has two neighbors.
10. **How does `get` work?** Map lookup finds the node; a hit moves it to MRU and returns its value.
11. **How does `put` update a key?** Change the existing node's value and move it to MRU; do not increase size or evict.
12. **How does eviction work?** Remove the node immediately before the tail and delete its key from the dictionary.
13. **Why is `get` average O(1)?** Average O(1) hash lookup plus fixed pointer assignments.
14. **Why is `put` average O(1)?** Average O(1) map operations plus fixed pointer assignments and at most one eviction.
15. **What is the memory complexity?** O(C) nodes and map entries, plus two sentinels.
16. **What does the owner field do?** It prevents the list from unlinking a node owned by another list and catches invalid internal use.
17. **Are hash map operations worst-case O(1)?** No. They are average O(1); pathological collisions can degrade them.
18. **What if capacity is one?** The same sentinel operations work; every new distinct key replaces the previous one.
19. **Is this cache thread-safe?** No. Compound map and pointer updates need synchronization to be safe under concurrent access.
20. **How would you add thread safety?** A lock around each public operation is the simplest correctness approach; finer locks or sharding can improve throughput.
21. **How does LFU differ from LRU?** LFU evicts by access frequency, while LRU evicts by recency; LFU needs counters and tie-breaking/aging.
22. **How does FIFO differ?** FIFO evicts insertion-oldest regardless of reads; LRU refreshes on every hit.
23. **How does TTL differ?** TTL expires entries after elapsed time and does not itself choose a capacity victim by recency.
24. **What is scan pollution?** A one-time scan can displace useful hot entries under LRU; admission or segmented policies can help.
25. **How would you make this distributed?** Use a shared cache service or partition keys, then define replication, invalidation, expiration and failure behavior.
26. **How do you measure cache effectiveness?** Track hit ratio, miss ratio, evictions, memory and latency, segmented by workload/key type.
27. **Why not use Python `OrderedDict`?** It is a good production option, but the exercise requires implementing the pointer structure manually.
28. **Could values be any Python object?** Yes in a generic design; this implementation uses integer values to match the stated problem signature.
29. **What if `-1` is a legitimate cached value?** The API is ambiguous; a production interface should return an explicit presence result, sentinel object, or optional pair.
30. **Why are invariant checks not called on every operation?** They traverse the full list and would change the hot-path complexity from O(1) to O(C).
