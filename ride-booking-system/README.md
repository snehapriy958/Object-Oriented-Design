# Ride Booking System

An educational, in-memory Uber/Ola-style ride booking model built with Python's standard library. It demonstrates domain modelling, driver matching, lifecycle transitions, pricing, payment idempotency and process-local thread safety. It is not a navigation, payment-network or production dispatch system.

## 1. Real-World Motivation

A ride platform coordinates riders, drivers, vehicles, locations, prices and payments while both sides change state concurrently. A nearest-driver lookup alone is insufficient: a chosen driver must be reserved atomically, the ride must progress through authorized states, and a completed ride must retain the agreed fare even when pricing rules later change.

## 2. Problem Statement and Requirements

The implementation supports rider and driver registration, five vehicle categories, driver availability and location, radius-limited discovery, two matching policies, ride request/accept/reject/reassign/arrive/start/complete/cancel, fare estimates and final fare, deterministic surge, simulated payment retries, idempotency keys, ride histories and notifications. IDs are unique within one service instance. Coordinates are finite two-dimensional values. Money is integer minor units.

Nonfunctional goals are a small understandable design, deterministic behavior, type hints, clear errors, thread-safe service methods, no external dependencies and testable strategy injection.

## 3. Naive Approach and Its Limits

A naive implementation scans driver records, picks the first nearby match, and stores `driver_id` on a ride. It has no atomic reserve step, so two concurrent requests can select one driver. Large `if/else` blocks mix matching, fare rules, payments and notifications. Floating-point money, mutable fare rules and unvalidated status assignments produce inconsistent records. The code below makes policy seams explicit and serializes check-and-reserve.

## 4. Design Derivation and Algorithm Alternatives

1. Model `Location`, `Vehicle`, `Rider`, `Driver`, `Ride`, fare and payment records.
2. Make locations and vehicle identities immutable; keep mutable driver/ride lifecycle state behind service methods.
3. Filter eligibility first: available, no active ride, requested category and within radius.
4. Inject a matching strategy to rank eligible candidates.
5. Hold one service mutex across filtering, selection, reservation and ride mutation. This closes the check-then-act race.
6. Record explicit state transitions and append-only event records.
7. Snapshot the pricing strategy and estimated fare at request creation. Use that policy for final fare.

Linear matching scans `N` drivers in `O(N)` time and `O(N)` temporary candidate memory. Sorting eligible candidates costs `O(N log N)`. A size-`K` max-heap can retain nearest `K` in `O(N log K)` time and `O(K)` memory, useful when only top candidates are needed. The current strategy interface accepts the full eligible iterable and chooses one candidate with `min`, so it is linear. No heap is needed for a single winner. Spatial indexes (grid, geohash, quadtree, KD-tree, R-tree, H3, Redis GEO and PostGIS) are production alternatives, not implemented here.

## 5. Architecture and Boundaries

`RideService` is an in-memory application service and repository-like owner of riders, drivers and rides. Domain records hold identities and state. `DriverMatchingStrategy`, `PricingStrategy` and `PaymentService` are injected policy/adapter seams. `EventPublisher` is an infrastructure-like synchronous publisher and `NotificationService` is a subscriber. A production repository would persist state and transactions; no database is included.

```mermaid
flowchart LR
  RiderApp[Rider client] --> RS[RideService]
  DriverApp[Driver client] --> RS
  RS --> Registry[(In-memory rider/driver/ride maps)]
  RS --> Match[Matching strategy]
  RS --> Price[Pricing strategy + surge]
  RS --> Pay[Simulated PaymentService]
  RS --> Events[Ride event publisher]
  Events --> Notify[Notification subscribers]
```

## 6. UML Class Diagram

```mermaid
classDiagram
  class Location { +x: float +y: float +distance_to(other) float }
  class Rider { +rider_id +name +ride_history }
  class Vehicle { +vehicle_id +category +registration }
  class Driver { +driver_id +vehicle +location +rating +status +active_ride_id }
  class Ride { +ride_id +rider_id +status +driver_id +estimated_fare +final_fare }
  class RideRequest { +pickup +destination +category +max_pickup_distance +idempotency_key }
  class RideService { +request_ride() +accept() +reject() +complete() +cancel_by_rider() }
  class DriverMatchingStrategy { <<protocol>> +select(candidates) }
  class NearestDriverStrategy { +select(candidates) }
  class RatingAwareMatchingStrategy { +score(candidate) +select(candidates) }
  class PricingStrategy { <<protocol>> +calculate() }
  class StandardPricingStrategy { +calculate() }
  class PaymentService { +charge() }
  class EventPublisher { +subscribe() +publish() }
  RideService o-- Rider
  RideService o-- Driver
  RideService o-- Ride
  RideService --> DriverMatchingStrategy
  DriverMatchingStrategy <|.. NearestDriverStrategy
  DriverMatchingStrategy <|.. RatingAwareMatchingStrategy
  RideService --> PricingStrategy
  PricingStrategy <|.. StandardPricingStrategy
  RideService --> PaymentService
  RideService --> EventPublisher
  Driver *-- Vehicle
  Ride --> FareBreakdown
```

## 7. Domain Relationships and Invariants

One rider may have many historical rides. A driver owns one vehicle in this model and may have many completed rides but at most one active ride. A ride references one rider and at most one currently assigned driver. Completed rides retain the driver ID and final fare; releasing a driver clears only the driver's active assignment. The invariants are: no driver has two active rides; each ride has at most one assigned driver; the driver and ride active references agree; only available eligible drivers are reserved; invalid transitions do not change state; fare values are nonnegative; request and payment keys cannot be repurposed for different data; and events are appended after successful state mutation.

Driver lifecycle:

```mermaid
stateDiagram-v2
  [*] --> OFFLINE
  OFFLINE --> AVAILABLE: go online
  AVAILABLE --> OFFLINE: go offline
  AVAILABLE --> RESERVED: atomic assignment
  RESERVED --> AVAILABLE: reject / cancel / complete release
  RESERVED --> ON_TRIP: start
  ON_TRIP --> AVAILABLE: complete and release
```

Ride lifecycle:

```mermaid
stateDiagram-v2
  [*] --> REQUESTED
  REQUESTED --> DRIVER_ASSIGNED: reserve driver
  REQUESTED --> NO_DRIVER_AVAILABLE: no eligible driver
  REQUESTED --> CANCELLED: rider cancellation
  DRIVER_ASSIGNED --> ACCEPTED: assigned driver accepts
  DRIVER_ASSIGNED --> REQUESTED: rejection and rematch
  DRIVER_ASSIGNED --> CANCELLED: cancellation
  ACCEPTED --> DRIVER_ARRIVED: driver arrives
  ACCEPTED --> CANCELLED: cancellation
  DRIVER_ARRIVED --> IN_PROGRESS: start trip
  DRIVER_ARRIVED --> CANCELLED: cancellation
  IN_PROGRESS --> COMPLETED: trip ends, payment outcome separate
```

`NO_DRIVER_AVAILABLE`, `CANCELLED` and `COMPLETED` are terminal. Payment state is a separate `PaymentRecord`, because physical trip completion and collection success are distinct facts. A failed collection does not rewind a trip already taken.

## 8. Driver Matching Workflow

The implemented algorithm scans all drivers, checks eligibility and radius, then applies the selected strategy. Tie-breaking is stable by driver ID. Matching and driver reservation are one critical section.

```mermaid
flowchart TD
  A[Ride request] --> B[Validate rider and key]
  B --> C[Return existing ride if same key and payload]
  C -->|new| D[Build eligible candidate set]
  D --> E{Strategy selected driver?}
  E -->|no| F[NO_DRIVER_AVAILABLE]
  E -->|yes| G[Set driver RESERVED + active ride]
  G --> H[Set ride DRIVER_ASSIGNED]
  F --> I[Publish committed events]
  H --> I
```

Nearest strategy minimizes `(pickup distance, driver ID)`. Rating-aware score is `alpha * min(distance / max_distance, 1) + beta * ((5 - rating) / 5)` with nonnegative `alpha + beta = 1`. Lower is preferred, then driver ID. Normalization matters because raw distances and rating penalties use different scales. Both approaches trade distance against service rating; neither is always best. A nearest driver can have a low rating, and a high-rated driver may increase waiting time.

## 9. Fare Calculation and Surge Policy

Distance uses straight-line pickup-to-destination Euclidean units, not road kilometers. For base `B`, distance `d`, rate `r_d`, minutes `t`, rate `r_t`, and vehicle multiplier `v`:

- `base_component = round_half_up(B * v)`
- `distance_component = round_half_up(d * r_d * v)`
- `time_component = round_half_up(t * r_t * v)`
- `subtotal = max(minimum_fare, base_component + distance_component + time_component)`
- `total = round_half_up(subtotal * surge)`

All intermediate calculations use `Decimal` and the documented policy is half-up to the nearest minor unit at each component and final surge multiplication. Example: economy base 200, distance 5 at 100/unit and time 10 at 25/min yields 200 + 500 + 250 = 950 minor units before surge. At 1.5x, total is 1,425.

Surge ratio is pending active/requested rides divided by currently available drivers in the requested vehicle category. Pending means requests that have not reached a terminal state; in-progress trips count as pending demand. Reserved and on-trip drivers do not count as supply. Zero demand returns 1x. Positive demand with zero available drivers uses infinity, then caps at the configured maximum. Bands use configurable thresholds. This simple discrete policy can oscillate; production systems use geographic zones, smoothing, hysteresis, fairness constraints and clear price disclosure.

Estimated fare is recorded at request creation. Final fare uses the ride's captured pricing strategy, actual supplied distance and duration, and the estimated surge multiplier. Later service pricing configuration changes do not mutate that snapshot. Vehicle category factors are Bike .70, Auto .85, Economy 1.00, Premium 1.70 and SUV 1.50.

## 10. Matching and Location Mathematics

For planar locations `(x1,y1)` and `(x2,y2)`, Euclidean distance is `sqrt((x2-x1)^2 + (y2-y1)^2)`. Example `(1,2)` to `(4,6)` is `sqrt(9+16)=5` coordinate units. This tutorial treats coordinates as arbitrary distance units. It does not label them kilometers.

Manhattan distance is `|dx| + |dy|`, sometimes a rough grid proxy but not a road route. For latitude/longitude, Haversine uses `a=sin²(Δφ/2)+cos φ1 cos φ2 sin²(Δλ/2)` and `c=2 atan2(sqrt(a),sqrt(1-a))`, distance `R*c`; it measures great-circle distance on a sphere and handles spherical geometry better than planar Euclidean degrees. It still ignores roads, traffic, turns and access restrictions. Great-circle distance is the spherical shortest surface arc. Road-network distance is a route graph path. Estimated travel time adds traffic and speed models. The nearest geometric driver does not necessarily minimize arrival time.

## 11. Payment, Events and Notification Workflows

Payment records have unique generated IDs, amount, status, idempotency key and attempt number. The simulator retries up to a configured bound. Reusing a successful payment key with the same ride and amount returns the prior success; conflicting data raises an error. Completion marks the ride completed even if collection fails and records the failure so reconciliation/retry can happen separately. Cancellation after driver assignment applies the configured simulated cancellation charge. No external provider or exactly-once guarantee exists.

```mermaid
sequenceDiagram
  participant R as Rider
  participant S as RideService
  participant M as Matching strategy
  participant D as Driver
  participant P as PaymentService
  participant E as EventPublisher
  R->>S: request ride + idempotency key
  S->>M: select from eligible candidates
  S->>D: reserve atomically
  S->>E: RideRequested / DriverAssigned
  D->>S: accept, arrive, start
  D->>S: complete(distance, duration)
  S->>P: simulated charge
  P-->>S: success or failure record
  S->>E: completion + payment event
```

The publisher snapshots subscribers under its own lock, releases that lock, invokes each callback, catches each subscriber exception and records it. Ride event history is appended inside the domain critical section before callbacks run. Delivery is synchronous, best effort, in-process and ordered per publisher call; it is not durable, asynchronous or exactly once. Subscriber failures do not undo state or stop later subscribers.

```mermaid
flowchart LR
  Cancel[Eligible cancellation] --> Validate[Validate actor and state]
  Validate --> Release[Release reserved driver]
  Release --> State[Commit CANCELLED + event]
  State --> Fee{Assigned driver existed?}
  Fee -->|yes| Charge[Idempotent simulated cancellation charge]
  Fee -->|no| Publish[Publish event]
  Charge --> Publish
```

## 12. Concurrency and Locking Guarantees

`RideService` uses one process-local mutex around its shared maps and all check/mutate operations. It protects registration, location and availability updates, idempotent creation, candidate selection, reservation, transitions, cancellation, release and histories. The atomic sequence is: inspect available candidates → choose one → mark it `RESERVED` → set `active_ride_id` → set ride driver and status. Ten simultaneous requests for one driver therefore produce one assignment. Payment records have their own lock; the service calls the local payment simulator while holding the service lock, with lock order service then payment. Payment code never calls back into `RideService`, preventing a reverse-order cycle. The event publisher and notification collector each synchronize their own subscriber/list state. Subscriber callbacks execute after the ride lock is released.

Tests use `Barrier` and `Event`, not sleeps. The service lock sacrifices parallel throughput for easy correctness. Public mutable entity objects are exposed for teaching and can be modified by callers outside service methods, bypassing the guarantees. Do not treat those object references or this process-local lock as safe distributed coordination. A production implementation needs database conditional updates/transactions, uniqueness constraints or distributed coordination, plus location freshness rules.

## 13. Class-by-Class and Method-by-Method Guide

- `Location`: frozen finite coordinate; `distance_to` applies Euclidean distance.
- `VehicleCategory`, `DriverStatus`, `RideStatus`, `PaymentStatus`: constrained vocabulary for category and lifecycle state.
- `Vehicle`: frozen validated identity, category and registration.
- `Rider`: identity/name plus ride history.
- `Driver`: vehicle, location, rating, status, history and active ride reference.
- `RideRequest`: immutable client input and idempotency payload; validates category/radius/key.
- `Ride`: ride identity, parties, route, category, status, assigned driver, pricing policy snapshot, fare records, key and event history.
- `FareBreakdown`: immutable base/distance/time/subtotal/surge/total snapshot.
- `PricingConfig`: nonnegative integer-minor-unit rates and fees.
- `StandardPricingStrategy.calculate`: validates inputs, applies vehicle factor, `Decimal` rounding and minimum.
- `SurgePricingStrategy.multiplier`: maps demand/supply into threshold bands and cap, including zero supply.
- `NearestDriverStrategy.select`: minimum distance then ID.
- `RatingAwareMatchingStrategy.score/select`: normalize distance/rating and deterministic rank; constructor validates weights and scale.
- `PaymentService.charge`: idempotent key validation, bounded provider attempts and append-only records.
- `RideEvent`: frozen event identity/type/detail.
- `EventPublisher.subscribe/publish`: thread-safe registration, isolated callback execution.
- `NotificationService.notify`: thread-safe simulated delivery collector.
- `RideService.register_rider/register_driver`: validate and add unique IDs.
- `set_driver_availability/update_driver_location`: mutate driver state under lock and reject unavailable transitions for reserved/on-trip drivers.
- `discover_nearby`: linear eligibility/radius scan with deterministic sorted output.
- `request_ride`: idempotency fingerprint, surge estimate, fare snapshot, atomic matching/reservation, state/event creation.
- `accept/arrive/start`: assigned driver authorization and transition checks; start also sets ON_TRIP.
- `reject`: release the rejecting driver, then match another eligible driver or end with NO_DRIVER_AVAILABLE.
- `complete`: validate active ride, calculate final fare from its captured pricing policy, charge idempotently, complete the ride, append histories, release driver and publish outcome.
- `cancel_by_rider/cancel_by_driver`: authorize eligible cancellation, release driver, record cancellation and apply charge if a driver had been assigned.
- `retry_payment`: retry a completed ride with the same payment idempotency key.
- `ride_history`: return matching ride records as a tuple.

The ride state uses an explicit transition table rather than one class per state. The finite set of transitions is small and visible, so concrete State objects would add ceremony without meaningful behavior differences. Matching and pricing do vary independently and use Strategy objects.

## 14. Mandatory Dry Runs (1–6)

**1. Registration.** Initial maps are empty. Register rider `r1`, then driver `d1` with an Economy vehicle, location `(1,1)` and rating 4.8. The rider and driver maps each gain one unique key; driver becomes AVAILABLE. No ride is created.

**2. Location update.** `d1` starts at `(8,3)` and receives `(2,1)`. The service validates the immutable finite Location and atomically replaces the reference under its mutex. Next discovery uses distance `sqrt(5)` from origin.

**3. Nearest selection.** Pickup `(0,0)`, candidates `d-b=(3,4)` distance 5 and `d-a=(-3,-4)` distance 5. Both are eligible and same category. The tie-break compares IDs and reserves `d-a`. Ride becomes DRIVER_ASSIGNED; the other remains AVAILABLE.

**4. Rating-aware selection.** `alpha=.5`, `beta=.5`, max distance 10. Near driver distance 1/rating 2 has score `.5*.1 + .5*.6 = .35`; farther driver distance 4/rating 5 scores `.5*.4 + .5*0 = .20`. Farther high-rated driver wins, showing that policy weights change the choice.

**5. Category filter.** At pickup, a Bike is distance 1 and an Auto distance 2. An Economy request filters both out even when close. Only Economy candidates proceed to strategy scoring.

**6. Radius boundary.** A driver at `(3,4)` is exactly 5 units from origin. Radius 5 includes it because the predicate is `distance <= radius`; radius 4.99 excludes it. An out-of-radius driver is never passed to the selection strategy.

## 15. Mandatory Dry Runs (7–12)

**7. No drivers.** A valid rider requests Economy, but every driver is offline or outside radius. The ride is stored as NO_DRIVER_AVAILABLE, driver ID remains null and no reservation occurs. The terminal request can be queried from rider history.

**8. Acceptance.** A newly matched ride is DRIVER_ASSIGNED and its driver RESERVED with the active ride ID. Only that driver calls `accept`. The ride moves to ACCEPTED; the driver remains reserved until start/release.

**9. Rejection and reassignment.** `d1` is nearest and gets RESERVED. It rejects. Under the service lock `d1` is released, its ID is temporarily excluded from this match, ride returns to REQUESTED and `d2` is selected and reserved. If no alternate exists the ride becomes NO_DRIVER_AVAILABLE and `d1` remains available.

**10. Arrival.** Assigned driver accepts. `arrive` verifies driver ID, active ride and state, then changes ACCEPTED to DRIVER_ARRIVED and appends `DriverArrived`. A different driver or wrong state is rejected without mutation.

**11. Full lifecycle.** Rider requests; nearest eligible driver reserves; driver accepts, arrives and starts. Driver status becomes ON_TRIP. At completion, actual distance/duration calculate final fare; PaymentService records payment; ride becomes COMPLETED and histories update; driver becomes AVAILABLE and active ID clears. Ride retains the completed driver's ID and fare snapshot.

**12. Standard fare.** For Economy, base 200, distance 5 × 100, time 10 × 25: components are 200, 500, 250 minor units. Subtotal 950 exceeds minimum 300. Surge 1.0 gives total 950. At surge 1.5 total is 1,425 after half-up rounding.

## 16. Mandatory Dry Runs (13–18)

**13. Surge.** With 4 active pending Economy rides and 2 available Economy drivers, ratio 2.0 selects the 1.5x band. Subtotal 950 becomes 1,425. At positive demand and zero supply ratio is treated as infinity and capped at maximum 3x. No division by zero occurs.

**14. Cancellation/release.** Assigned driver is RESERVED; rider cancels before trip start. State validation succeeds, driver active ID clears and status returns AVAILABLE, ride becomes CANCELLED. The configured cancellation charge is recorded with a stable ride-specific key and a cancellation/payment event is appended.

**15. Payment failure and retry.** Provider returns false for configured attempts. Payment history contains failures and ride completion remains recorded because the physical trip cannot be undone in memory. A later retry uses the same `ride:<id>:final` idempotency key; after success, any duplicate retry returns that success without another successful record. Production still needs reconciliation.

**16. Duplicate ride request.** Same rider, route, category, radius and idempotency key is submitted twice. Second call returns the same Ride object/ID and makes no second reservation or fare snapshot. Reusing that key with a different destination raises `IdempotencyConflict`.

**17. Ten concurrent riders, one driver.** Ten threads synchronize on a Barrier then request at once. The service mutex serializes matching and reservation. One ride gets the only driver's ID; nine become NO_DRIVER_AVAILABLE. Driver has one active ride reference and no second assignment.

**18. Strategy comparison, identical inputs.** With `near-low` at distance 1/rating 2 and `far-high` at distance 4/rating 5, nearest selects `near-low`. The configured `.5/.5` rating-aware score is .35 versus .20 and selects `far-high`. The comparison is deterministic for the same dataset; it is not a benchmark or claim of universally better rider experience.

## 17. Complexity Analysis

Let `N` be registered drivers, `K` requested top candidates, `R` rides and `S` subscribers. Dictionary lookup/insert is average `O(1)` and worst-case `O(N)` under pathological hash collisions. Rider/driver registration and direct ride lookup are average `O(1)`. Location update is average `O(1)`. Nearby discovery and current linear matching are `O(N)` time and `O(N)` candidates worst case. Candidate sorting is `O(N log N)`. Bounded heap top-K is `O(N log K)` time and `O(K)` memory. State transition and fare arithmetic are `O(1)`. Appending ride/payment/event history is amortized `O(1)`; retrieving all rider rides currently scans `R`, `O(R)`. Publishing to `S` subscribers costs `O(S)` plus callback time. Spatial index query costs depend on index and density, often approximately `O(log N + m)` for `m` returned neighbors, but pathological data may approach `O(N)`.

## 18. OOP, SOLID and Patterns

Encapsulation is expressed through validated value objects, enums and service transition methods; public records remain mutable for tutorial simplicity. Abstraction uses protocols for matching/pricing. Polymorphism lets strategies be exchanged without changing reservation rules. Composition connects RideService to policy and adapter objects.

- **SRP:** separate matching, pricing, surge, payment and event concerns from RideService coordination.
- **OCP:** add compatible matching/pricing strategies without rewriting ride state logic.
- **LSP:** implementations of the protocols must preserve expected selection and fare contracts.
- **ISP:** small strategy protocols have focused operations.
- **DIP:** RideService receives abstractions/objects through constructor injection.
- **Strategy:** nearest vs rating-aware matching; standard fare and surge policy.
- **Observer:** event publisher fans committed events to notifications while isolating failures.
- **State:** explicit transition table and enums, not concrete state classes, because transitions are simple and finite.
- **Repository:** maps act as a simple in-memory repository; durable repositories are a production extension.
- **Factory:** not needed for five simple vehicle categories; a factory becomes useful for configuration-driven fleets.

## 19. Concepts and Production Architecture

OOP basics: entities have identity and lifecycle; values such as Location and FareBreakdown are immutable. A ride request is not the same thing as a ride. A driver candidate is eligible only after availability, category and radius filters. Nearest-neighbor chooses one match; KNN returns K ranked matches. Greedy dispatch is simple but can be globally suboptimal. For batch allocation, model riders and drivers as a bipartite graph with costs; Hungarian/min-cost-flow approaches optimize a defined global objective, with complexity and freshness tradeoffs.

Concurrency vocabulary: a race occurs when concurrent actions interleave; a critical section protects check-and-update; a mutex grants exclusive access. This implementation is pessimistic locking. Optimistic version checks can reduce lock contention but need retry policy. Deadlock prevention here relies on one service lock and a one-way service→payment lock order. Idempotency protects repeated requests, not arbitrary network delivery. A transactional outbox can atomically persist state plus events for later delivery. Sagas and compensation coordinate multi-service steps; eventual consistency permits temporary disagreement.

Production shape: rider/driver mobile apps call an API gateway and authentication service. Separate rider, driver, location, matching, ride, pricing, payment, notification, fraud and ETA services may use PostgreSQL/PostGIS, Redis/Redis GEO, Kafka and WebSockets. Database assignment should use a transaction with a conditional update (`status='available'` → `reserved`), row locking or a unique active-assignment constraint, then commit ride/driver linkage together. Use geographic partitions or cells to shortlist candidates rather than scanning millions of drivers per request. Redis GEO/H3/geohash cells can index recent coordinates; PostGIS supports spatial queries. Kafka/outbox can carry durable ordered events. Kubernetes and geographic sharding are deployment choices, not requirements here.

Location streams need timestamps, accuracy, freshness TTL, deduplication and driver disconnect handling. Stale GPS should not qualify a driver. Network partitions require explicit reassignment and lease expiry semantics. Payment webhooks need signature validation, provider transaction IDs, idempotency and reconciliation. Duplicate events need consumer deduplication. Hot city zones can overload a shard. ETA from geometry alone is poor; road graphs, traffic and model estimates are required. WebSockets stream locations but require backpressure and authorization. Distributed locks are usually less robust than database constraints/conditional writes for assignment.

### ML Extensions (Conceptual Only)

Regression or gradient-boosted models can estimate travel time from pickup/drop-off road features, time of day, traffic, weather and historical speed. Evaluate MAE/RMSE and calibration by geography/time, monitor drift and avoid training leakage. Spatiotemporal time-series models forecast demand by zone and time; evaluate forecast error and downstream driver coverage. Dijkstra computes shortest paths on nonnegative edge costs; A* adds a heuristic to guide search. Learning-to-rank can order candidates using distance, predicted ETA, rating and acceptance likelihood; evaluate NDCG/latency and fairness. Reinforcement learning may optimize dispatch under delayed outcomes, but offline policy evaluation, safety constraints and exploration risks are significant. Anomaly detection can flag impossible GPS jumps or suspicious trips; classification can estimate cancellation risk. Feature stores and online inference add freshness, consistency, latency and model monitoring requirements. Nearest geometric distance is not equivalent to minimum ETA because of road topology, direction, traffic, bridges, access and pickup delays. No model is implemented here.

## 20. Reliability, Security and Operational Limitations

Production systems need authenticated rider/driver identities, authorization by assigned driver, encrypted transport, protected location history, consent and retention controls, abuse/fraud detection, rate limits, auditability, payment-provider compliance, incident response, observability and service-level objectives. The simulation uses synthetic names/locations and no credentials. It does not offer real map routing, GPS ingestion, network payments, durable storage, cross-process locking, fairness guarantees, globally optimal dispatch, exact-once events, retry queues or physical cancellation refunds. Event history is in-memory and mutable through returned Ride references. The whole architecture is educational only.

## 21. Test and Verification Guide

Run from this directory:

```powershell
python main.py
python -m unittest discover -s tests -v
python -m compileall -q .
```

Tests cover coordinate validation, finite distances, registration, availability/location, category and radius filters, both matching policies and tie-breaking, lifecycle permissions, rejection/reassignment, cancellation/release, fare rounding/minimum/surge/snapshot, failed payments/retry/idempotency, event subscriber isolation, ride history, seeded random matching against an independent brute-force reference and actual-thread assignment/payment/cancellation races. Concurrency uses barriers and events rather than sleeps.

## 22. Interview Questions and Answers (1–45)

1. **Why model Location as a value object?** Coordinates have no independent identity in this problem and are naturally immutable. Value equality and validation simplify distance calculations.
2. **Why reject NaN and infinity?** They break ordering, radius comparisons and geospatial math, so finite coordinates are an invariant.
3. **How does Euclidean distance work?** It is the square root of squared coordinate differences. This implementation treats its axes as arbitrary matching units.
4. **Why not use Euclidean degrees for latitude/longitude?** Longitude scale varies with latitude and Earth is curved; use Haversine for a spherical approximation.
5. **Does Haversine give driving distance?** No. It returns a great-circle surface distance and ignores the road network and traffic.
6. **When is Manhattan distance useful?** As a simple grid approximation where movement is axis-aligned, though real streets still vary.
7. **What is a nearby-driver search?** Filter candidates by category, state, active assignment and distance threshold around pickup.
8. **What is linear matching complexity?** `O(N)` scans N drivers, plus constant-size candidate processing per driver.
9. **Why might sorting help?** It returns a complete ranked candidate list but costs `O(N log N)` after candidate collection.
10. **When is a bounded heap useful?** When top K nearby candidates are needed; maintain K best elements in `O(N log K)`.
11. **Why was heap omitted here?** The required result is one minimum candidate, which a linear `min` computes in `O(N)` with less complexity.
12. **What does a spatial index provide?** It narrows geographic candidates so a query need not examine the entire fleet.
13. **How does geohashing work?** It encodes a coordinate into a hierarchical grid cell; adjacent-cell lookup is needed near boundaries.
14. **What are KD-trees?** Binary spatial partitions useful for low-dimensional nearest-neighbor queries, with degenerate worst cases.
15. **What are R-trees?** Balanced indexes over bounding rectangles, common for spatial objects with extent.
16. **What is H3?** A hierarchical hexagonal geographic index developed by Uber; it can group locations into cells.
17. **Why deterministic tie-breaking?** Stable ID ordering makes tests, replay and operational debugging reproducible.
18. **How is rating-aware score normalized?** Distance is divided by configured maximum and clipped to one; rating penalty is `(5-rating)/5`.
19. **Why normalize features?** Weighted values are meaningful only when input scales are comparable.
20. **What if alpha is zero?** Distance no longer affects ranking; rating penalty determines score, then ID breaks ties.
21. **Is weighted scoring globally optimal?** No. It greedily chooses one driver for one request and optimizes only the chosen local score.
22. **What is bipartite matching?** A graph connects rider requests to eligible drivers and chooses assignments under a global objective/capacity.
23. **When use Hungarian or min-cost flow?** For batch assignment with explicit costs and constraints, rather than a single online greedy request.
24. **Why does nearest not minimize waiting time?** Road routes, traffic, direction, pickup access and ETA prediction can dominate straight-line distance.
25. **What is a surge ratio?** Demand count divided by available eligible supply; this code uses nonterminal requests and category-specific online supply.
26. **Why cap surge?** It limits extreme prices and makes policy behavior predictable.
27. **What is hysteresis in pricing?** Different thresholds for entering and leaving a surge band reduce rapid oscillation.
28. **How can surge affect fairness?** High prices can reduce affordability; transparent caps, geographic policy and fairness constraints matter.
29. **Why use integer minor units?** Integer arithmetic avoids binary floating-point currency errors.
30. **Why use Decimal for calculation?** It represents decimal rates and applies an explicit half-up rounding policy.
31. **What is a pricing snapshot?** A fare estimate plus the pricing policy object captured for that ride, preventing later service replacement from rewriting it.
32. **Estimated vs final fare?** Estimate is before travel using route proxy and zero estimated time; final uses actual supplied distance and duration.
33. **Why separate ride and payment states?** A physical trip can finish while collection fails; neither fact should erase the other.
34. **What is idempotency?** Repeating an operation with the same key and same payload returns the prior result instead of duplicating effects.
35. **What if an idempotency key changes payload?** Reject it as a conflict rather than guessing which request is intended.
36. **What is a payment retry?** A bounded attempt after transient provider failure; provider-level idempotency is still required.
37. **Does this guarantee exactly-once payment?** Only in this local record model for the same key. External networks require reconciliation and provider references.
38. **What is a compensating transaction?** A new action that semantically offsets a completed distributed action, such as refunding a charge.
39. **Why might cancellation need a fee?** A policy may charge after a driver has been committed; this sample charges only when an assigned driver existed.
40. **What is an Observer?** A publisher notifies registered subscribers about events without directly depending on each consumer.
41. **Why invoke subscribers outside the state lock?** Slow/reentrant callbacks would otherwise block assignment and risk deadlock.
42. **What if a subscriber fails?** The publisher records failure and proceeds to later subscribers; delivery is best effort and not durable.
43. **What is a transactional outbox?** Persist state and event row in one DB transaction, then asynchronously publish the event.
44. **What is a saga?** A sequence of local transactions with compensating actions when later distributed steps fail.
45. **Why is an enum transition table enough?** The lifecycle has a small uniform set of guards; separate classes per state add little behavior here.

## 23. Interview Questions and Answers (46–90)

46. **What is a race condition?** Outcome depends on timing of concurrent access to shared state.
47. **How does atomic reservation prevent double booking?** Eligibility check and RESERVED/active-ride writes happen under the same mutex.
48. **What is a critical section?** Code that accesses shared mutable state and must be serialized or otherwise made atomic.
49. **What is a mutex?** An exclusive synchronization primitive that allows one thread at a time into a protected region.
50. **What is lock contention?** Threads wait because another thread holds a lock they need.
51. **Why use one coarse lock?** It is easier to reason about consistent ride-driver invariants; it limits parallel throughput.
52. **How avoid deadlock here?** One principal service lock and one-way service-to-payment lock ordering; no payment callback into service.
53. **What is optimistic concurrency?** Read version, compute, and conditionally update only if version is unchanged; retry conflicts.
54. **What is pessimistic concurrency?** Lock records before reading/updating so competing writers wait; this service uses it locally.
55. **Does threading.Lock work across processes?** No, it synchronizes threads in one process only.
56. **How can SQL reserve a driver atomically?** Conditional update from AVAILABLE to RESERVED with a row count check inside a transaction.
57. **What uniqueness rule helps?** A database constraint can allow at most one active assignment per driver.
58. **How are stale driver locations handled here?** They are not timestamped; production must add freshness and accuracy policy.
59. **What if GPS disconnects?** Expire location after TTL, mark unavailable or require heartbeat before matching.
60. **What is a state machine?** A finite set of states and allowed transitions triggered by events.
61. **Why reject invalid transitions?** It prevents out-of-order events from corrupting trip history or releasing the wrong driver.
62. **Why preserve driver ID after completion?** It is historical ride attribution; only the driver's active link is cleared.
63. **How does rejection work?** Release current driver, exclude it for immediate rematch, and reserve another or terminate as no driver.
64. **What if no alternate driver exists after rejection?** The ride becomes NO_DRIVER_AVAILABLE, while the rejecting driver is available again.
65. **Can a driver go offline while reserved?** The service rejects availability changes while reserved/on-trip to preserve assignment invariants.
66. **What is load balancing for matching?** Distributing assignments across drivers while considering proximity, workload and service quality.
67. **What is a hotspot?** A geographic partition with disproportionately high request/update traffic.
68. **How scale millions of locations?** Stream updates into partitioned geo indexes and shortlist near pickup by cell, then exact-filter.
69. **What is Redis GEO?** Redis commands for geospatial indexing and radius/nearby queries; not used in this implementation.
70. **What does PostGIS add?** Spatial types, indexes and SQL queries over geographic data.
71. **What is a WebSocket used for?** Bidirectional persistent updates such as driver location and rider trip progress.
72. **Why require backpressure?** Consumers cannot process unlimited location/event volume; queues need flow control or sampling.
73. **Why partition geographically?** Local queries and ownership can be colocated, though borders and cross-region trips complicate routing.
74. **What is ETA prediction?** Estimate travel time from route, traffic and historical features; it is not equal to geometric distance.
75. **How evaluate ETA models?** MAE/RMSE and calibration sliced by time, city and route class, plus online rider outcomes.
76. **What features predict ETA?** Road distance, route topology, current traffic, time/day, weather and driver approach direction.
77. **What is demand forecasting?** Predict future ride volume by region and time using temporal and spatial history.
78. **Why use Dijkstra?** Find shortest path in a graph with nonnegative edge weights.
79. **How does A* differ?** It orders search with path cost plus a heuristic estimate to the goal.
80. **What is learning-to-rank?** A model orders drivers for a request based on labeled ranking outcomes and features.
81. **What is reinforcement learning dispatch?** Learn policies from sequential decisions and delayed rewards; safe offline evaluation is difficult.
82. **What is cancellation classification?** Estimate cancellation probability to improve assignment or intervention, while avoiding unfair treatment.
83. **What is anomaly detection for rides?** Flag unusual location, fare or trip patterns for review; it should not automatically assume fraud.
84. **What is model drift?** Statistical relationship changes over time, reducing model accuracy; monitor and retrain carefully.
85. **Why a feature store?** Share governed offline/online features while managing freshness, schemas and training-serving skew.
86. **What is event ordering?** Consumers see events in an order; partitioning by ride ID can preserve per-ride order in a broker.
87. **How deduplicate events?** Store event IDs or idempotent consumer offsets/effects, with durable retention policy.
88. **What is payment reconciliation?** Compare internal payment ledger with provider settlement/webhooks to find missing or inconsistent results.
89. **Why use geographic sharding?** Keep local data/query load near a region; cross-zone rides and shard hotspots need explicit handling.
90. **What observability is useful?** Metrics for assignment latency/acceptance, no-driver rate, ETA error, cancellations and payment failures, plus traces and structured logs with privacy controls.
