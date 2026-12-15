# LFU Cache

An exact, in-process Least Frequently Used cache with Least Recently Used tie breaking. The core is single threaded. The implementation uses Python's standard library and manually linked frequency buckets.

## 1. Project Overview

A cache retains a limited set of values so repeated requests can avoid expensive work. LFU favors entries that have been accessed frequently. Among entries with the same frequency, this implementation evicts the one least recently used.

## 2. Problem Statement

Implement the LeetCode 460 interface with average O(1) `get` and `put`. A new entry starts at frequency 1. A successful read or update increments frequency. At capacity, remove the least frequent entry and use recency to break ties.

## 3. Functional Requirements

- Configure a nonnegative capacity and insert or update keys.
- Return the stored value on a hit and -1 on a miss.
- Track frequencies, promote accessed entries and evict by frequency then recency.
- Maintain a minimum frequency and remove empty buckets.
- Expose metrics, deterministic structural snapshots and a debug invariant checker.
- Leave zero-capacity caches empty and reject invalid capacities.

## 4. Non-Functional Requirements

Normal operations use a key map, a frequency map and constant pointer changes. Average O(1) assumes typical hash map behavior and constant-size integer arithmetic. Inspection and invariant checks traverse the cache. The core has no internal synchronization, persistence or distributed coordination.

## 5. Assumptions and Business Rules

Keys must be hashable and keep stable hashes while cached. Values may be any Python object. A miss returns -1, which is ambiguous when -1 is a stored value. `contains` checks presence without changing frequency or metrics. A successful `put` update counts as an access for frequency and recency, but it is not a `get` hit. Misses do not change entry state. Capacity is fixed after construction.

Within each frequency bucket, the head end is most recently used and the tail end is least recently used. The minimum is zero only when empty. Frequencies never decay in this implementation. Snapshot values are references to stored objects.

## 6. Approach and Design Thinking

### Naive dictionary

Store value, frequency and a logical recency counter per key. On insertion into a full cache, scan all entries for the minimum `(frequency, recency)` pair. Lookup is average O(1), but eviction is O(C) for capacity C. This is useful as an independent reference model.

### Heap

A min-heap ordered by frequency and recency can expose a candidate in O(1) and update in O(log C) with an indexed heap. A simpler lazy heap pushes a new record on every access and discards stale records when popped. Stale records can grow with access count and require cleanup. Concurrent heap updates and map updates would need coordinated locking.

### Optimized design

Map each key directly to a node. Map each frequency to a doubly linked list ordered by recency. Keep `min_freq` separately. A node can be unlinked and inserted at the head of the next bucket in constant time. The tail of the minimum bucket is the eviction candidate.

When promotion empties the minimum bucket at frequency f, the promoted node itself creates or joins bucket f+1. Every other remaining frequency was at least f+1, so the new minimum is f+1. Insertion of a new key resets the minimum to 1. This argument relies on single-step promotion and the absence of arbitrary deletion.

## 7. UML Class Diagram

```mermaid
classDiagram
    class Node {
        +key
        +value
        +int frequency
        +Node prev
        +Node next
    }
    class DoublyLinkedList {
        +Node head
        +Node tail
        +int size
        +add_first(node)
        +remove(node)
        +remove_last() Node
        +is_empty() bool
        +validate_invariants()
    }
    class LFUCache {
        +int capacity
        +int size
        +int min_freq
        +get(key)
        +put(key, value)
        +snapshot() dict
        +validate_invariants()
    }
    class CacheMetrics {
        +int hits
        +int misses
        +int evictions
        +int insertions
    }
    LFUCache "1" o-- "*" Node : key map
    LFUCache "1" *-- "*" DoublyLinkedList : frequency map
    DoublyLinkedList "1" *-- "*" Node : links and sentinels
    LFUCache --> CacheMetrics : snapshot
```

### Data structure relationships

```mermaid
flowchart LR
    K[Key map] --> N1[Node key 1, freq 2]
    K --> N2[Node key 2, freq 1]
    F[Frequency map] --> B1[Bucket 1: head and tail]
    F --> B2[Bucket 2: head and tail]
    B1 --> N2
    B2 --> N1
    M[min_freq = 1] --> B1
```

The key map points to the same node objects that belong to the lists. It does not copy entries. Each nonempty frequency has one list, and there can be at most C such lists.

## 8. Class-by-Class Explanation

| Class | Responsibility |
|---|---|
| `Node` | Holds key, value, frequency and previous/next links. An ownership marker prevents duplicate membership. |
| `DoublyLinkedList` | Owns head and tail sentinels, membership and size. Supports constant-time insertion and removal. |
| `LFUCache` | Owns the two maps, minimum frequency, size and operation counters. Coordinates promotion and eviction. |
| `CacheMetrics` | Immutable snapshot of hits, misses, evictions and new insertions, with derived rates. |

## 9. System Workflow

```mermaid
flowchart TD
    A[get key] --> B{Key present?}
    B -- No --> C[Count miss and return -1]
    B -- Yes --> D[Count hit and promote node]
    D --> E[Return value]
```

```mermaid
flowchart TD
    A[put key and value] --> B{Capacity zero?}
    B -- Yes --> Z[Return]
    B -- No --> C{Key exists?}
    C -- Yes --> D[Update value and promote]
    C -- No --> E{Cache full?}
    E -- Yes --> F[Remove tail of minimum bucket]
    E -- No --> G[Insert new key at frequency 1]
    F --> G
    G --> H[Set min_freq to 1]
```

```mermaid
flowchart TD
    A[Promote node at frequency f] --> B[Unlink from bucket f]
    B --> C{Old bucket empty?}
    C -- Yes --> D[Delete old bucket; advance minimum if needed]
    C -- No --> E[Keep old bucket]
    D --> F[Increment frequency]
    E --> F
    F --> G[Insert at head of bucket f + 1]
```

Eviction reads `min_freq`, removes the last node of that bucket, deletes its key from the key map and removes the bucket if empty. Inserting the new node then sets the minimum to 1.

## 10. Implementation and Method-by-Method Explanation

`add_first` checks that the node is detached, connects it between the head and former first node, records ownership and increments size. `remove` reconnects the two neighbors and clears the removed node's links and owner. `remove_last` uses the tail's previous pointer and rejects an empty list. `is_empty` reads size.

```text
Before removal      HEAD <-> A <-> B <-> C <-> TAIL
Remove B            A.next = C; C.prev = A; B.prev = B.next = None
After removal       HEAD <-> A <------> C <-> TAIL
Insert B first      B.prev = HEAD; B.next = A
                    HEAD.next = B; A.prev = B
After insertion     HEAD <-> B <-> A <-> C <-> TAIL
Empty list          HEAD <-----------------> TAIL
```

Sentinels eliminate separate first/last cases. A singly linked node cannot generally remove itself in O(1) without knowing its predecessor. The ownership marker rejects duplicate insertion and removal from the wrong list.

`get` performs a map lookup and promotes on a hit. `_promote` unlinks the node, removes an empty old bucket, adjusts the minimum when needed, increments frequency and inserts at the destination head. `put` updates and promotes an existing node, or evicts a victim before creating a new frequency-one node. `_bucket` creates a list on demand.

`contains` checks presence without promotion. `snapshot` sorts frequency names and walks lists for deterministic inspection. `validate_invariants` checks size, ownership, pointers, unique membership, key map identity and minimum frequency. It is never called by `get` or `put`. Metrics properties return snapshots and derived rates.

## 11. Detailed Dry Runs

Bucket lists below run from MRU to LRU. `f: [keys]` denotes a frequency bucket.

1. **Basic insertion.** Capacity 2, `put(1,10)` creates `{1: (10,1)}`, bucket `1:[1]`, minimum 1. `put(2,20)` adds the new head, giving `1:[2,1]` and size 2.
2. **Promotion.** `get(1)` returns 10. Remove 1 from bucket 1, create bucket 2, and insert it there. Buckets are `1:[2], 2:[1]`; minimum remains 1.
3. **LFU eviction.** `put(3,30)` removes 2 from the minimum bucket, deletes that empty bucket and creates `1:[3]`. Key 1 survives at frequency 2.
4. **LRU tie.** Capacity 3, insert 1, 2, 3. Bucket `1:[3,2,1]`. Insert 4. All frequencies tie, so the tail 1 is evicted and bucket becomes `[4,3,2]`.
5. **Update.** Starting with `1:[2,1]`, `put(1,100)` changes the value and promotes 1 to `2:[1]`. Size remains 2 and no eviction occurs.
6. **Minimum update.** With `1:[2], 2:[1]`, `get(2)` empties bucket 1 and inserts 2 at the head of bucket 2. The minimum advances to 2 and bucket 2 becomes `[2,1]`.
7. **Miss.** `get(99)` returns -1 and increments misses. The key map, buckets and minimum are unchanged.
8. **Zero capacity.** `put(1,10)` does nothing. `get(1)` returns -1. Both maps remain empty and minimum is zero.
9. **Capacity one.** Insert 1, access it twice to reach frequency 3, then insert 2. Key 1 is evicted and 2 starts at frequency 1.
10. **Multiple buckets.** Insert 1 through 4, then access them 0, 1, 2 and 3 times respectively. Buckets are `1:[1], 2:[2], 3:[3], 4:[4]`. Access 1, deleting bucket 1 and adding it to bucket 2. Insert 5 and evict the LRU of bucket 2, key 2.
11. **Pointers.** In `HEAD A B C TAIL`, remove B by connecting A to C in both directions and clearing B's links. Insert B at the front by connecting HEAD to B and B to A. Size decreases then increases.
12. **LeetCode 460.** Capacity 2, put 1 and 2, get 1, put 3, get 2, get 3, put 4, get 1, get 3, get 4. Results are `[None,None,1,None,-1,3,None,-1,3,4]`. The demo prints every intermediate bucket.
13. **LFU versus LRU.** With capacity 3, read `(1,2)` five times then `(3,4,5,1,2)` using read-through insertion. LFU gets 10 hits in 15 reads and LRU gets 8. For eight reads of 1 followed by `(2,3,4)` five times, LFU gets 7 hits in 23 reads and LRU gets 19.
14. **Historical popularity.** Repeatedly access key 1, then switch to keys 2, 3 and 4 in a capacity-three cache. Key 1's old frequency can keep it resident while newer keys compete for two slots. Aging or decay would change the policy and is a conceptual extension.
15. **Random reference.** Seed 460 generates 1,500 operations at each capacity 0, 1, 2, 3 and 8. After every operation compare values, frequencies, recency order, minimum, evictions and metrics with a dictionary model that scans for the smallest frequency and oldest logical timestamp. All 7,500 operations are checked.

## 12. OOP Principles

Encapsulation puts list mutation behind `add_first` and `remove`, and cache coordination behind `get` and `put`. Composition connects the cache to lists and nodes. The design uses simple objects and does not require a hierarchy of eviction policies for the fixed LFU contract.

## 13. SOLID Principles

The list manages links, the cache manages eviction and metrics describe observations. These distinct responsibilities support single responsibility. New cache policies can reuse a list, although adding a different policy would require a new coordinator. No artificial inheritance hierarchy is needed for interface segregation or dependency inversion in this small model.

## 14. Design Patterns and Alternatives

The design uses a hash index plus linked lists, a common composition of data structures. LRU uses recency alone, FIFO evicts by insertion order, LIFO removes the newest insertion, MRU removes the most recently used entry and random eviction selects a random victim. TTL expires entries by age and can be combined with an eviction policy. Each answers a different workload question.

Exact LFU tracks every successful access to resident entries. Redis LFU uses an approximate policy with compact counters and decay, so its decisions can differ. TinyLFU estimates frequency for admission, often using a Count-Min Sketch; Window TinyLFU combines a recency window with admission decisions. ARC adapts between recency and frequency using history. None is implemented here.

## 15. Time and Space Complexity

| Operation | Average time | Extra working space |
|---|---|---|
| `get`, `put`, promotion, eviction | O(1) | O(1) |
| List insertion or removal | O(1) | O(1) |
| `snapshot` | O(C + B log B) | O(C + B) |
| `validate_invariants` | O(C + B) | O(C) |
| Naive full-cache eviction | O(C) | O(1) |
| Indexed heap update | O(log C) | O(C) total heap storage |

C is capacity and B the number of nonempty buckets. Hash map operations can degrade to O(C) under pathological collisions. Each live entry has one node and one key-map reference. Each bucket has two sentinels and a map entry, and B ≤ C. Metrics use a constant number of counters. Conventional O(C) storage assumes fixed-size counters. Python integers grow with the number of bits needed to represent frequencies and metrics, so arithmetic and storage can grow over an unbounded lifetime.

## 16. Edge Cases, Invariants and Errors

Capacity must be a nonnegative integer. An unhashable key raises the normal dictionary `TypeError`. Empty lists reject removal and nodes cannot belong to two lists. The cache maintains size ≤ capacity, one node per key, one bucket per node, matching node and bucket frequencies, no empty buckets, consistent links and a minimum equal to the smallest live frequency. The debug checker verifies these properties without running on the normal path.

## 17. Repository Structure

```text
lfu-cache/
├── README.md
├── lfu_cache.py
├── main.py
└── tests/
    └── test_lfu_cache.py
```

## 18. How to Run

From `lfu-cache`, run `python main.py`. The demo prints key maps, frequency buckets, minimum frequency and a comparison with a simple LRU on identical read-through workloads.

## 19. Testing

Run `python -m unittest discover -s tests -v` and `python -m compileall -q .`. The reference model uses a full scan of `(frequency, logical timestamp)` and is deliberately independent of linked lists. Randomized tests compare snapshots and metrics after each operation. Pointer tests exercise empty and single-node lists, ownership and broken links. A hot-path test prevents use of list traversal during normal cache operations.

## 20. Example Input and Output

```text
Metrics: CacheMetrics(hits=4, misses=2, evictions=2, insertions=4)
stable hot keys and scan: LFU hits=10, LRU hits=8, reads=15
changing hot set: LFU hits=7, LRU hits=19, reads=23
```

Frequency equals one plus successful gets and updates since insertion. Hit rate is `hits / (hits + misses)` and miss rate is `misses / (hits + misses)`. The eviction rate here is `evictions / new insertions`. Zero denominators return 0. For the canonical example, hit rate is 4/6, miss rate 2/6 and eviction rate 2/4.

## 21. Design Trade-offs and Limitations

Frequency tracking favors historically popular entries, which can become stale after workload changes. Aging, decay and admission policies can improve adaptation while changing exact LFU semantics. Cold starts and cache pollution affect hit rate, and cyclic working sets can cause thrashing. Temporal locality favors recent reuse; spatial locality refers to nearby data and is especially relevant to hardware caches.

The core is single threaded. Concurrent promotions or evictions can lose frequency updates and corrupt pointers. A synchronized wrapper could lock each complete `get`, `put`, inspection and metric operation with one mutex. The GIL does not make compound operations atomic. Per-bucket locks complicate ordering because promotion crosses buckets and eviction also changes the key map and minimum. No synchronized wrapper is implemented.

## 22. Future Improvements and Production Considerations

Local caches have low latency and separate state per process. Redis and Memcached offer shared remote caches with network and operational costs. Distributed clusters add partitioning, replication and failure considerations. Their eviction policies and consistency guarantees depend on configuration. Cache-aside loads on a miss, read-through delegates loading to the cache, write-through updates the backing store on writes and write-back defers persistence. Invalidation and consistency need explicit rules.

API gateways can cache public responses with appropriate variation keys. Database query results need invalidation or TTLs. Product catalogs and recommendations can tolerate bounded staleness when the product rules allow it. Session data needs expiration and secure handling. Multi-tenant SaaS keys must include tenant scope and authorization context where relevant. Eviction cannot enforce access control.

Vector search results and embeddings can be reused when model, index version and query parameters match. LLM response caching must account for model version, prompt, settings and sensitive data. Semantic caching uses similarity and requires careful thresholds and authorization. Agent tool results need tool identity, arguments, permissions and freshness in their keys. Hot keys, stampedes and penetration call for request coalescing, negative caching where safe, and observability. These integrations and approximate policies are conceptual extensions.

```mermaid
flowchart LR
    C[Authenticated caller] --> G[Gateway or application]
    G --> A[Authorize and construct scoped key]
    A --> L[Local or shared cache]
    L -- Miss --> S[Source of truth]
    S --> L
    L --> G
```

| Option | Main trade-off |
|---|---|
| Local exact LFU | Fast process-local lookup with precise resident frequencies, plus memory per process and no shared invalidation. |
| Redis | Shared data and configurable approximate eviction policies, with network latency and failover considerations. |
| Memcached | Distributed memory cache with simple operations and eviction behavior that differs from this exact LFU design. |
| Distributed cache cluster | Partitioned capacity and availability options, with hot partitions and consistency decisions. |
| LRU | Tracks recent use and responds quickly to changing working sets. |
| TinyLFU admission | Uses estimated recent frequency to compare candidates with residents, reducing pollution at the cost of approximation. |

For a shared cache, construct keys from tenant identity, resource identity, relevant permissions and version. Check authorization on each request. An entry's eviction priority carries no information about who may read it. For a synchronized local wrapper, acquire one mutex around each complete operation and every inspection. The core remains single threaded and no wrapper is provided here.

## 23. Interview Questions and Answers

### Beginner

1. **What is a cache?** A limited store of reusable results. A hit avoids fetching the result again from its source.
2. **What is LFU?** It evicts the resident key with the lowest access count. Equal counts require a tie rule.
3. **What is LRU?** It evicts the key whose last use was oldest. It adapts quickly to changes in the active working set.
4. **What is FIFO?** It removes the earliest inserted entry. Reads do not normally change its order.
5. **What is MRU?** It removes the most recently used entry. It can suit certain sequential access patterns.
6. **What is LIFO?** It removes the newest inserted item. It is an insertion-order policy with a stack-like victim choice.
7. **What is random eviction?** It chooses a victim randomly from resident entries. It avoids maintaining exact recency ordering.
8. **What is TTL?** A time to live limits how long an entry remains valid. Expiration can coexist with capacity eviction.
9. **What is a hit?** The requested key is present. This cache promotes it and increments the hit count.
10. **What is a miss?** The key is absent. The cache returns -1 and leaves entry frequencies unchanged.
11. **Why is -1 ambiguous?** A stored -1 has the same return value as a miss. `contains` can distinguish them without promotion.
12. **What is capacity?** The maximum number of resident entries. Zero capacity permits no insertion.
13. **When does frequency increase?** A successful get or update increments it. A newly inserted key starts at one.
14. **What is temporal locality?** Recently used data is likely to be reused soon. LRU is designed to exploit this pattern.
15. **What is spatial locality?** Nearby data is likely to be accessed together. It is important for CPU cache lines and sequential workloads.

### Data structures and algorithms

16. **Why use a key map?** It locates a node in average O(1). The list then changes its position without searching.
17. **Why use a frequency map?** It locates the bucket for a node's frequency directly. It also identifies the minimum bucket through `min_freq`.
18. **Why doubly link nodes?** A known node has both neighbors, so removal changes two links. A singly linked list generally needs a predecessor search.
19. **What do sentinels do?** Permanent head and tail nodes simplify boundary cases. Empty lists connect the sentinels directly.
20. **How is a node removed?** Connect its previous node to its next node in both directions. Clear the detached node's links and owner.
21. **How is a node inserted first?** Connect it between head and the former first node. Update both neighbors and the list size.
22. **Why store the tail?** The tail's previous node is the LRU member of a bucket. It can be removed without traversal.
23. **What is the minimum frequency?** The smallest frequency among live entries. It identifies the only bucket eligible for eviction.
24. **Why increment the minimum by one?** When promotion empties the minimum bucket f, the promoted node has frequency f+1. No remaining node has frequency below f+1.
25. **Why reset the minimum on insertion?** Every new node starts at frequency 1. No valid resident frequency is smaller.
26. **Why delete empty buckets?** They waste memory and can invalidate minimum tracking. Removing them bounds bucket count by resident count.
27. **What does the naive model cost?** Scanning for the minimum takes O(C) per eviction. Its simplicity makes it useful for testing.
28. **How does a heap help?** A heap exposes a minimum priority entry at its root. Updating priorities generally costs O(log C) with an indexed heap.
29. **What is lazy heap deletion?** Push new versions and ignore stale records when popped. Unbounded stale records can consume substantial memory.
30. **Why avoid sorting on access?** Sorting costs O(C log C) and is unnecessary when bucket order already identifies the victim.
31. **What is a hash collision?** Different keys share a hash location. Collision handling preserves correctness but can degrade lookup performance.
32. **Is lookup always O(1)?** No. Hash maps have average constant lookup under normal hashing and can degrade under collisions.
33. **Why track list size?** It makes empty checks constant time. Pointer traversal is reserved for debugging and inspection.
34. **Why track node ownership?** It rejects insertion of a node already linked elsewhere. This prevents duplicate membership and pointer corruption.
35. **Can None be a key?** Yes, because sentinel identity is tracked by object identity and ownership. The key map stores nodes, so a None key is unambiguous.

### Design, metrics and testing

36. **Why count updates as accesses?** The specified LFU semantics treat an update as use. Promotion also refreshes recency within the destination bucket.
37. **Why do misses not promote?** There is no resident node to promote. Only the miss metric changes.
38. **How is hit rate computed?** Divide hits by total get calls. Puts are excluded from the denominator.
39. **How is eviction rate defined here?** Divide capacity evictions by new insertions. This measures the fraction of insertions that displaced an entry.
40. **Why define metric denominators?** Different denominators answer different questions. Evictions per get and evictions per insertion can differ greatly.
41. **What is an invariant?** A property that must hold after every public operation. For example each node belongs to exactly one matching frequency bucket.
42. **Why keep a debug checker?** It detects broken links, stale buckets and incorrect minimum values. Its traversal would violate the hot path complexity target.
43. **What does the reference model check?** It compares values, frequencies, recency, victims and metrics. It chooses victims by scanning independent logical timestamps.
44. **Why seed random tests?** A fixed seed reproduces failing operation sequences. Multiple capacities expose different boundary behavior.
45. **How is LRU tie breaking tested?** Insert equal-frequency keys and force eviction. The oldest member of the minimum bucket must leave first.
46. **What does a snapshot contain?** It shows key values and frequencies, bucket recency and the minimum. It is an inspection view and may reference mutable values.
47. **Why are snapshots not O(1)?** They traverse nodes and sort bucket identifiers. This work is intentionally outside normal operations.
48. **What happens at capacity one?** A new key evicts the sole resident key. Its frequency starts again at one.
49. **What if a key is updated at capacity?** Its value and frequency change in place. No new entry or eviction is needed.
50. **Why use composition here?** The cache coordinates reusable lists and nodes. Inheritance would not simplify the storage invariants.

### Workload and concurrency

51. **When does LFU beat LRU?** Stable hot keys can survive a scan of one-off requests. The demo shows 10 versus 8 hits on one such trace.
52. **When does LRU beat LFU?** A changing hot set can make historical counts misleading. The demo shows 19 LRU hits and 7 LFU hits on its second trace.
53. **What is stale popularity?** A formerly hot key keeps its high count after demand changes. It can displace newer useful entries.
54. **How can aging help?** Periodically reduce or decay counts to favor recent demand. Rebuilding buckets introduces work and changes exact semantics.
55. **What is cache pollution?** Low reuse entries occupy space that could hold useful data. Admission filtering can reduce it.
56. **What is thrashing?** Repeated eviction and reload of a working set larger than capacity. A different policy or capacity may help.
57. **Is the core thread safe?** No. A concurrent promotion and eviction can modify the same links and maps.
58. **Why is the GIL insufficient?** A sequence of lookup, unlink and insertion is not atomic. Interleaving can lose updates or corrupt pointers.
59. **How could a wrapper synchronize it?** Hold one lock for each complete operation, including inspection and metrics. The wrapper would serialize access to the core.
60. **Why are per-bucket locks hard?** Promotion moves between two buckets and changes global maps. Lock ordering and minimum maintenance become more complex.
61. **What is lock contention?** Threads wait for a lock held by another operation. A global lock is simple but can limit throughput.
62. **What if frequency counters grow forever?** Python integers use more bits as counts increase. The conventional constant-time analysis assumes bounded integer sizes.

### Production and alternatives

63. **How does Redis LFU differ?** Redis uses approximate frequency information and decay for eviction. Its decisions need not match this exact resident-count model.
64. **What is TinyLFU?** An admission policy that estimates recent frequency to decide whether a candidate deserves space. It can be combined with another eviction policy.
65. **What is a Count-Min Sketch?** Several hashed counter rows estimate item frequency using the minimum count. Collisions can cause overestimation.
66. **What is Window TinyLFU?** A recency window admits new entries while a frequency estimate guides admission to the main cache. It balances bursts and sustained popularity.
67. **What is ARC?** Adaptive Replacement Cache adjusts the balance between recency and frequency using resident and ghost histories. It requires more metadata than this cache.
68. **Why use a local cache?** It avoids network round trips. Each process can hold different values and consume separate memory.
69. **When use Redis or Memcached?** Shared access across application instances can justify a remote cache. Network failures, eviction and serialization need consideration.
70. **What is cache-aside?** The application loads on a miss and stores the result. It must decide how to invalidate stale entries.
71. **What is read-through?** A cache layer loads missing data through a configured source. The loading contract becomes part of the cache interface.
72. **What is write-through?** Writes update the cache and backing store synchronously through a defined path. Failure handling must keep their states consistent.
73. **What is write-back?** The cache delays writes to the backing store. A crash can lose dirty data unless it is durably recorded.
74. **What is invalidation?** Removing or replacing cached data when its source changes. TTL can bound staleness when immediate invalidation is difficult.
75. **What is a stampede?** Many callers reload the same missing key at once. Request coalescing can share one load among them.
76. **What is cache penetration?** Repeated requests for absent data reach the source. Carefully scoped negative caching can reduce the load.
77. **Why scope keys by tenant?** Equal resource IDs can belong to different tenants. Authorization must still be checked before returning cached data.
78. **How can vector queries be cached?** Include query, index version, filters and relevant permissions in the key. Index changes can invalidate results.
79. **What makes LLM caching difficult?** Model version, prompt, sampling settings and private context affect reuse. Semantic matches require careful validation and isolation.
80. **How should agent tool results be cached?** Key by tool, arguments, authorization and freshness requirements. Side-effecting tools need explicit idempotency semantics before reuse.
