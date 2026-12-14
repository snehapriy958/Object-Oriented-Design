# Food Delivery System (Question 13)

A standard-library Python simulation of a food ordering and delivery platform. Prices use integer minor units (for example, INR 100.00 is `10000`). Payments, refunds and notifications are simulated; this is an educational domain model, not a production payment system or a controller for real delivery operations.

## 1. Problem Statement

Customers discover available restaurants, browse menus, add food to a single-restaurant cart, check out, pay, and track an order until delivery. Restaurants accept or reject paid orders and report preparation progress. Delivery partners are matched, pick up ready food, and complete delivery. The system must preserve price snapshots, reject invalid lifecycle transitions, tolerate provider/subscriber failures, prevent duplicate checkout mutations and assign capacity-limited partners safely under concurrent requests.

## 2. Real-World Motivation

The domain combines catalog data, a mutable cart, immutable order facts, money, external payment calls, asynchronous-looking notifications, and scarce delivery resources. A straightforward “one function does everything” implementation makes it easy to charge twice, use stale menu prices, notify before a state change commits, or assign one rider to two orders. The exercise makes those boundaries explicit.

## 3. Naive Design and Its Limitations

A naive design stores dictionaries in one `FoodApp` class, uses nested `if` statements for status, calculates totals with floats, and calls a payment provider while holding a global lock. It becomes difficult to test policies independently; every new discount or assignment rule enlarges conditionals; floats can introduce monetary rounding errors; and a slow external call blocks unrelated users. It also gives no reliable place to enforce idempotency, compensate a charge, or isolate a failing notification subscriber.

## 4. Design Derivation and Approach

The implementation separates domain entities (`Customer`, `Restaurant`, `MenuItem`, `Cart`, `Order`, `DeliveryPartner`) from application services, in-memory repositories, and adapter interfaces (`PaymentProvider`). Checkout snapshots the cart and current menu prices under a shared domain lock, creates a pending order, releases the lock for payment, then commits the order state or performs compensation. Strategy objects own pricing and partner selection. An event publisher informs subscribers only after committed mutations.

## 5. Requirements and Scope

Included: registration, restaurant discovery, categories and availability, single-restaurant carts, quantity changes, checkout revalidation, discounts/tax/fees, payment/refund idempotency, order transitions and actor checks, partner assignment strategies, cancellation, history, event deduplication, and thread synchronization. Excluded: persistence, real payment rails, route planning, GPS, delivery time prediction, authentication credentials, and cross-process coordination.

## 6. Architecture and Boundaries

```mermaid
flowchart LR
  UI[CLI / client] --> CS[Customer and restaurant services]
  UI --> CART[CartService]
  CART --> CAT[Repositories and menu]
  UI --> OS[OrderService]
  OS --> PRICE[PricingStrategy]
  OS --> PAY[PaymentService]
  PAY --> PSP[PaymentProvider adapter]
  OS --> OR[(OrderRepository)]
  OS --> DP[DeliveryService]
  DP --> MATCH[AssignmentStrategy]
  OS --> BUS[EventPublisher]
  DP --> BUS
  BUS --> NS[NotificationService]
```

Repositories hold in-memory records and provide lookup; they are not durable databases. Application services coordinate use cases and authorization. Entities hold business state and snapshots. Adapters implement side effects. A modular monolith is appropriate for this small exercise; splitting services adds network failures, operational overhead, eventual consistency, and distributed transaction problems.

## 7. Domain Entities and Relationships

```mermaid
erDiagram
 CUSTOMER ||--o| CART : owns
 RESTAURANT ||--|| MENU : has
 MENU ||--o{ MENU_ITEM : contains
 CUSTOMER ||--o{ ORDER : places
 RESTAURANT ||--o{ ORDER : receives
 ORDER ||--|{ ORDER_ITEM : snapshots
 ORDER ||--o| DELIVERY_ASSIGNMENT : may_have
 DELIVERY_PARTNER ||--o{ DELIVERY_ASSIGNMENT : serves
 ORDER ||--o| PAYMENT : charged_by
```

An `OrderItem` is a value snapshot with the item name, category, unit price and quantity as they were at checkout. Updating a menu later cannot alter an existing order. Cart lines instead refer to current menu identity and are checked again during checkout.

## 8. UML Class Diagram

```mermaid
classDiagram
 class Customer
 class Restaurant
 class Menu
 class MenuItem
 class Cart
 class CartItem
 class Order
 class OrderItem
 class OrderService
 class PricingStrategy
 class DiscountStrategy
 class PaymentService
 class PaymentProvider
 class DeliveryService
 class DeliveryAssignmentStrategy
 class EventPublisher
 class NotificationService
 Customer "1" --> "1" Cart
 Restaurant "1" *-- "1" Menu
 Menu "1" *-- "*" MenuItem
 Order "1" *-- "1..*" OrderItem
 OrderService --> PricingStrategy
 PricingStrategy --> DiscountStrategy
 OrderService --> PaymentService
 PaymentService --> PaymentProvider
 OrderService --> EventPublisher
 DeliveryService --> DeliveryAssignmentStrategy
 EventPublisher --> NotificationService
```

## 9. Cart and Checkout Workflow

```mermaid
flowchart TD
 A[Add item] --> B{Same restaurant?}
 B -- no --> X[Reject cart mutation]
 B -- yes --> C{Restaurant and item available?}
 C -- no --> X
 C -- yes --> D[Update quantity]
 D --> E[Checkout under domain lock]
 E --> F[Revalidate current menu and availability]
 F --> G[Snapshot prices and compute quote]
 G --> H[Create PAYMENT_PENDING order and reserve cart]
 H --> I[Call payment provider outside domain lock]
 I --> J{Payment succeeds?}
 J -- no --> K[PAYMENT_FAILED; preserve cart]
 J -- yes --> L[Commit PLACED; clear cart; publish event]
```

If an item becomes unavailable after being placed in a cart, checkout fails before creating a charge; the cart is retained for editing. A checkout key is bound to its cart signature. Reusing the key with different non-empty cart data raises `IdempotencyConflict`.

## 10. Order Lifecycle and Authorization

```mermaid
stateDiagram-v2
 [*] --> CREATED
 CREATED --> PAYMENT_PENDING: System
 PAYMENT_PENDING --> PLACED: System / charge success
 PAYMENT_PENDING --> PAYMENT_FAILED: System / charge failure
 PAYMENT_PENDING --> CANCELLED: Customer
 PLACED --> ACCEPTED: Restaurant
 PLACED --> REJECTED: Restaurant
 PLACED --> CANCELLED: Customer
 ACCEPTED --> PREPARING: Restaurant
 ACCEPTED --> CANCELLED: Customer
 PREPARING --> READY_FOR_PICKUP: Restaurant
 READY_FOR_PICKUP --> PICKED_UP: Assigned partner
 READY_FOR_PICKUP --> CANCELLED: Customer
 PICKED_UP --> OUT_FOR_DELIVERY: Assigned partner
 OUT_FOR_DELIVERY --> DELIVERED: Assigned partner
 REJECTED --> [*]
 PAYMENT_FAILED --> [*]
 CANCELLED --> [*]
 DELIVERED --> [*]
```

Only listed transitions are allowed. Preparation requires successful payment. Pickup requires a ready order and the assigned active partner. Cancellation is allowed through `READY_FOR_PICKUP`; pickup and cancellation race through the same lock, so exactly one valid transition wins within this process. Rejected paid orders and eligible paid cancellations request a full refund. Terminal states are not reopened.

## 11. Payment, Refund and Failure Workflow

```mermaid
sequenceDiagram
 participant O as OrderService
 participant P as PaymentService
 participant A as Simulated provider
 participant R as Order repository
 O->>R: save PAYMENT_PENDING order
 O->>P: charge(amount, deterministic key)
 P->>A: charge outside domain lock
 A-->>P: success or decline
 P-->>O: idempotent Payment result
 alt success and order pending
  O->>R: transition to PLACED, clear cart
  O-->>O: publish OrderPlaced after lock
 else failure or cancelled during provider call
  O->>R: PAYMENT_FAILED or preserve CANCELLED
  opt provider charged after cancellation / injected confirmation failure
   O->>P: refund using order refund key
  end
 end
```

The in-memory coordinator records a failed compensation as `CompensationStatus.REQUIRED` and emits `RefundFailed`. Repeating the same refund key returns the recorded result without another provider call; a real operational retry requires reconciliation and a deliberate retry policy. Provider outcomes can be configured deterministically. A provider exception is represented as a failed simulated payment/refund. This does not provide durable recovery or exactly-once effects across a real provider.

Successful fulfillment sequence:

```mermaid
sequenceDiagram
 participant C as Customer
 participant O as OrderService
 participant R as Restaurant
 participant D as DeliveryService
 participant P as Delivery partner
 C->>O: checkout(cart, idempotency key)
 O-->>C: placed order and immutable quote
 R->>O: accept, prepare, ready
 O->>D: request assignment
 D-->>O: assigned partner
 P->>D: pickup, start delivery, complete
 D-->>C: OrderDelivered event
```

Concurrent assignment sequence:

```mermaid
sequenceDiagram
 participant T1 as Dispatcher A
 participant T2 as Dispatcher B
 participant L as Shared domain mutex
 participant D as DeliveryService
 T1->>L: acquire
 T2->>L: waits
 T1->>D: eligibility check and reservation
 D-->>T1: assignment committed
 T1->>L: release
 T2->>L: acquire
 T2->>D: inspect remaining capacity
 D-->>T2: no eligible partner; order waits
 T2->>L: release
```

Cancellation and refund workflow:

```mermaid
flowchart TD
 A[Customer requests cancellation] --> B{Owner and cancellable state?}
 B -- no --> X[Reject without mutation]
 B -- yes --> C[Set CANCELLED under lock]
 C --> D[Release active assignment]
 D --> E[Unlock and publish OrderCancelled]
 E --> F{Payment succeeded?}
 F -- no --> G[Finish without refund]
 F -- yes --> H[Request idempotent full refund]
 H --> I{Refund result}
 I -- success --> J[Compensation completed]
 I -- failure --> K[Compensation remains required]
```

## 12. Delivery Assignment and Event Workflows

```mermaid
flowchart TD
 A[Ready order] --> B[Lock shared assignment state]
 B --> C{Existing active assignment?}
 C -- yes --> D[Return same assignment]
 C -- no --> E[Filter available partners under capacity]
 E --> F{Eligible partner exists?}
 F -- no --> G[Leave order ready; retry later]
 F -- yes --> H[Apply configured strategy with stable tie-break]
 H --> I[Atomically reserve partner and order]
 I --> J[Unlock]
 J --> K[Publish DeliveryPartnerAssigned]
```

```mermaid
sequenceDiagram
 participant S as Order/Delivery service
 participant B as EventPublisher
 participant N1 as Notification subscriber
 participant N2 as Audit subscriber
 S->>S: mutate under domain lock
 S->>S: release domain lock
 S->>B: publish immutable event
 B->>N1: callback
 N1-->>B: may succeed or throw
 B->>N2: callback continues regardless
 B-->>S: return; failures recorded in memory
```

Publication is synchronous and happens after state mutation. Subscriber exceptions are isolated and recorded; later callbacks still run. Events have generated IDs and the publisher ignores repeated IDs in this process. Ordering is call order in one publisher only. There is no durable outbox, retry queue, or cross-process ordering guarantee.

## 13. Class-by-Class Explanation

- `Customer`, `Restaurant`, `Menu`, `MenuItem`: core parties and current catalog; menus belong to one restaurant.
- `Cart`, `CartItem`, `CartService`: a customer's editable one-restaurant basket, quantity operations, reservation while checkout is pending, and clear-on-success policy.
- `Order`, `OrderItem`, `PriceBreakdown`: lifecycle state and immutable checkout facts. `Order` keeps payment ID, delivery assignment ID and compensation status.
- `OrderRepository`: in-memory order lookup, idempotency-key index and customer history.
- `OrderService`: checkout orchestration, actor authorization, transition validation, cancellation and compensation coordination.
- `PricingStrategy`, `DiscountStrategy`: interchangeable price and discount rules. Built-ins are `NoDiscount`, `FixedAmountDiscount`, `PercentageDiscount`, and `MinimumOrderDiscount`.
- `PaymentProvider`, `SimulatedPaymentProvider`, `PaymentService`, `RefundService`: provider boundary and synchronized idempotency/status records.
- `DeliveryPartner`, `DeliveryAssignment`, `DeliveryPartnerRepository`, `DeliveryService`: capacity-one-by-default resource tracking, assignment, pickup and completion.
- `DeliveryAssignmentStrategy`: `NearestPartnerStrategy` and `LeastLoadedPartnerStrategy` policies.
- `DomainEvent`, `EventPublisher`, `NotificationService`: immutable event payloads, subscriber fan-out and simulated notification records.
- Exceptions distinguish validation, lookup, authorization and idempotency failures.

## 14. Method-by-Method Use Case Map

| Public operation | Responsibility and notable checks |
|---|---|
| `CustomerService.register` | Validate and create a unique customer. |
| `RestaurantService.register`, `set_available`, `discover` | Register, toggle availability, filter currently available venues/categories. |
| `MenuService.add_item`, `update_price`, `set_item_available` | Maintain current menu under the shared lock. |
| `CartService.cart_for`, `add_item`, `update_quantity`, `remove_item`, `clear` | Own cart access, positive quantity validation, one restaurant, availability and checkout editability. |
| `PricingStrategy.quote` | Return an integer-minor-unit price breakdown; discount then tax, then fees. |
| `OrderService.place_order` | Revalidate and snapshot cart; idempotently charge outside domain lock; commit, preserve cart on failure, and compensate if necessary. |
| `OrderService.accept`, `reject`, `start_preparation`, `mark_ready`, `cancel` | Enforce restaurant/customer authority and transition table; refund paid rejection/cancellation. |
| `PaymentService.charge`, `refund` | Serialize same-key requests, validate request equality and track simulated status. |
| `DeliveryService.register_partner`, `set_available`, `assign` | Maintain partner resources and reserve assignment atomically. No partner means ready order remains waiting. |
| `DeliveryService.pickup`, `start_delivery`, `complete_delivery` | Verify assignment ownership and lifecycle; release capacity on completion. |
| `EventPublisher.subscribe`, `publish` | Deduplicate IDs, call callbacks outside its lock, isolate callback exceptions. |

## 15. Pricing Formula and Worked Example

All amounts are integer minor units. For lines `(price_i, quantity_i)`, `subtotal = Σ(price_i × quantity_i)`. Percentage discounts use basis points and round half-up to the nearest minor unit: `discount = floor((subtotal × bps + 5000) / 10000)`, capped by subtotal. Tax applies to `subtotal − discount`. Then delivery and platform fees are added: `total = subtotal − discount + tax + delivery + platform`.

For two items at INR 100.00 each: subtotal 20,000 paise. At 10% discount: 2,000; taxable subtotal 18,000. At 5% tax: 900. Coordinates `(0,0)` and `(3,4)` produce ceiling Euclidean grid distance 5. With delivery base ₹1.00 + ₹0.20 per unit, delivery is 200 paise; platform fee ₹0.50 is 50 paise. Total = 18,000 + 900 + 200 + 50 = 19,150 paise (₹191.50). The delivery fee model is `base + per_distance_unit × ceil(Euclidean distance)`. Grid units are illustrative, not actual road kilometres.

## 16. Delivery Selection and Operational Metrics

Nearest chooses eligible partner by squared Euclidean distance to the restaurant, then lexicographic partner ID. Least-loaded orders by active assignment count, then distance, then ID. Both are greedy and deterministic; neither claims a global optimum or predicts delivery time. Capacity is enforced under a common lock.

Metrics are conceptual unless explicitly collected by an application: acceptance rate = accepted / orders offered; cancellation rate = cancelled / placed orders; payment success = successful charges / charge attempts; delivery completion = delivered / accepted-for-delivery orders. Average delivery time = mean(delivered timestamp − pickup/assignment timestamp), requiring a consistent clock and a chosen start event. Utilization = active delivery time / partner available time. Assignment wait = assignment timestamp − ready timestamp. This simulator records no full event timestamps for all such rates, so it does not report fabricated performance measurements.

## 17. Data Structures and Justification

Dictionaries provide average O(1) ID and idempotency-key lookup. Cart item IDs map to quantities. Tuples hold immutable item/event snapshots. Sets track a partner's active assignment IDs. Lists preserve registration/history order. Assignment policies scan the current partner collection in O(P); no geo index or priority queue is justified for a small in-memory example. Production geospatial search can use PostGIS/geohashes and indexed queries.

## 18. Complexity Analysis

Let `I` be cart/order item count, `P` registered partners, and `S` subscribers. Cart add/update/remove, repository lookup, state validation, idempotent order lookup, and assignment reservation are average O(1) excluding locks. Checkout validation and quote are O(I); clearing a dict is O(I). Nearest/least-loaded assignment scans partners and is O(P), plus O(1) selection state. Publishing is O(S) plus callback execution time. Order history is O(H) to return a customer's stored history in this simple implementation. Stored catalogs/orders/events/assignments use O(C + R + M + O·I + P + E) space, where C customers, R restaurants, M menu items, O orders and E retained events/records. Lock waiting is not bounded by these algorithmic costs.

## 19. OOP and SOLID Principles

Encapsulation keeps cart mutation and order transitions behind services; composition wires policy and provider dependencies. Abstraction is expressed by `PricingStrategy`, `DiscountStrategy`, `PaymentProvider`, and assignment strategy contracts; runtime polymorphism chooses behavior without embedding all branches in order logic.

- **SRP:** pricing, checkout/lifecycle, payment, event delivery and partner assignment have separate responsibilities.
- **OCP:** new pricing/discount/assignment/provider implementations can be injected without rewriting the core transition rules.
- **LSP:** a policy/provider implementation must honor its interface contract (valid integer quote / provider result / eligible partner or `None`).
- **ISP:** narrow strategy/provider interfaces avoid forcing clients to implement unrelated operations.
- **DIP:** application services depend on policy/provider abstractions; the demo injects the simulated adapter.

These are focused educational applications, not a claim that every class fully realizes every SOLID rule.

## 20. Patterns, State and Event Design

**Strategy** is useful for discounts, complete pricing and delivery assignment. **Observer** decouples committed domain changes from notifications. **Repository** hides in-memory lookup mechanics. **Dependency injection** makes time, payment and policies replaceable. A **Factory** is not needed: construction has no complex variants. State is modeled as an enum plus an explicit `(from, to) → allowed actors` transition table. This is simpler and auditable for a small finite workflow than many state subclasses; a State pattern becomes useful if states acquire substantial distinct behavior.

Observer delivery is synchronous and best-effort. Subscriber failures do not undo committed order state and do not stop other subscribers. In production, a transactional outbox and durable queue are needed to reliably publish after database commit. Message delivery is normally at-least-once, so consumers need idempotency; “exactly once” across independent systems is not a realistic claim.

## 21. Concurrency, Invariants and Guarantees

The composition root injects one reentrant domain mutex into customer/restaurant/menu/cart/order/delivery services. It protects mutable catalog/cart/order/assignment records and makes assignment check-and-reserve, checkout claim, and pickup/cancel transitions atomic within this process. The lock order is one shared domain lock; the payment service uses its own condition lock and releases it before provider I/O. Event callbacks run after releasing domain locks. No arbitrary waiting is used by tests.

Payment service condition synchronization coalesces same-key payment/refund requests, rejects key reuse with a different amount, and stores final results. It does not lock the domain while calling the adapter. Provider success followed by process crash cannot be recovered durably here. Payment and refund maps are process-local.

Invariants: positive quantities and prices; one restaurant per cart; checkout uses currently available items/prices; order item/total snapshots remain stable; only valid actor transitions; no preparation before payment; no delivery before pickup; at most one active order assignment; partner capacity not exceeded; notifications correspond to successful mutation; duplicate same-key operations do not repeat simulated financial mutation. A successful refund sets compensation completed; failure leaves compensation required for manual/retry handling. There is no true database transaction spanning memory and provider.

## 22. Fourteen Detailed Dry Runs

1. **Successful order.** Discover an available restaurant; add a menu item; checkout validates current restaurant/item and freezes a price. Status proceeds `CREATED → PAYMENT_PENDING`; successful simulated charge sets payment ID and `PLACED`, clears cart and emits `OrderPlaced`. Restaurant accepts, prepares and marks ready. The delivery service reserves one eligible rider; that rider picks up, starts delivery and completes it. Assignment capacity is released and events describe each successful transition.
2. **Single restaurant cart.** Add from restaurant A, then try adding from B. CartService compares the existing restaurant ID before writing, raises `ValidationError`, and leaves A's lines unchanged.
3. **Item availability changes.** Add an available item. Mark it unavailable before checkout. Checkout rechecks the live menu while holding the domain lock, raises before making an order or payment call, and retains the cart for correction.
4. **Pricing.** Two ₹100 items yield ₹200 subtotal. Ten percent discount is ₹20; tax at five percent on ₹180 is ₹9. At five grid units, delivery is ₹2; platform fee is ₹0.50. Final is ₹191.50. Discount precedes tax; fee amounts are then added.
5. **Payment failure.** Provider declines. Order becomes `PAYMENT_FAILED`, a `PaymentFailed` event is published, no `OrderPlaced` event occurs, and cart contents remain for retry with a new checkout key. Payment record is retained with failed status.
6. **Restaurant rejection.** A paid `PLACED` order is rejected by its owning restaurant. State becomes `REJECTED`; after releasing the domain lock, one idempotent full refund is attempted and `RefundCompleted` or `RefundFailed` is emitted. A failed refund remains explicitly `REQUIRED`.
7. **Partner matching.** Given partner positions (1,0), (−1,0), and (5,0) relative to a restaurant at (0,0), nearest ties the first two and picks lexicographically smaller ID. Least-loaded first chooses the fewest active deliveries, then applies the same distance and ID tie-break.
8. **Concurrent assignments.** Two threads synchronize on a Barrier and request assignment to two ready orders while only one capacity-one rider is available. Each evaluates and reserves while holding the same domain lock. One gets the rider; the other sees no eligible capacity and leaves its order ready. No sleeps are required.
9. **Cancellation.** Customer cancels an eligible paid order. Under the domain lock, ownership/state are checked, state becomes `CANCELLED`, active assignment is released, and a cancellation event is prepared. The full refund occurs outside the lock. Cancellation after pickup/delivery is rejected.
10. **Duplicate checkout.** First request stores a key/signature, charges once and commits. A replay with the same key and same checkout data returns the same order and payment outcome; conflicting nonempty cart data raises `IdempotencyConflict`.
11. **Subscriber exception.** Order state and repository update complete under domain lock, which is then released. Publisher invokes each subscriber; if one raises, it records the failure and continues to a healthy subscriber. Committed order is not rolled back.
12. **Historical price.** Checkout snapshots the unit price into a frozen `OrderItem`. Later menu price changes mutate `MenuItem` only. Existing order line total and price breakdown remain unchanged.
13. **Invalid transition.** Attempt `DELIVERED` before a partner pickup. Transition table and assignment authorization reject it; order state and partner capacity stay as before.
14. **No available partner.** When every registered partner is unavailable or at capacity, `assign` returns `None`; the order remains `READY_FOR_PICKUP` and can be retried after a partner becomes eligible. No partner is silently double-booked.

## 23. Production Considerations, Trade-offs and Interview Questions

### Trade-offs and alternatives

The single shared lock favors straightforward in-process invariants over parallelism; finer entity locks or optimistic versions can improve throughput but require a documented lock order and retry policy. Nearest/least-loaded scans are easy to understand but do not include road routes, traffic, equipment, fairness, batching, or global fleet optimization. A modular monolith is simpler to deploy and test; microservices can scale teams and workloads independently but introduce network partitions, duplicate messages, distributed tracing needs, sagas, and operational cost.

An event-driven asynchronous design with queue workers increases resilience and throughput but introduces eventual consistency and retries. A synchronous observer is adequate for demonstration only. Redis may accelerate ephemeral carts, PostgreSQL can persist order/payment intents, PostGIS can find nearby partners, and Elasticsearch can support restaurant search; these are optional production choices, not dependencies here.

### Production evolution

A real client could be React/Next.js and native mobile apps through an API Gateway and authentication service. Separate restaurant, menu, search, cart, order, payment, delivery and notification modules/services may use PostgreSQL, PostGIS, Redis and Elasticsearch. Kafka/RabbitMQ workers, WebSockets or Server-Sent Events can deliver status and GPS updates. Payment webhooks require signature verification and idempotent processing. A transactional outbox, saga orchestration, durable idempotency store, reconciliation jobs, circuit breakers, retries, dead-letter queues, backpressure, metrics/logs/traces, Kubernetes, load balancing and horizontal scaling address production concerns. Navigation needs real road-network routing and current traffic; this model has neither.

Production payments require provider contracts, secure credential management, webhooks and financial reconciliation. A refund failure cannot be fixed merely by retrying blindly; the system must reconcile provider truth and preserve an auditable unresolved state. Database transactions/constraints can persist local invariants, but cannot make independent payment, restaurant and delivery services one ACID transaction. Sagas use compensating actions; compensation is not erasure of history.

### Interview Questions and Answers (60)

1. **What is an entity?** An identity-bearing domain object such as an order, whose lifecycle changes while its identity remains stable.
2. **Why snapshot order items?** To preserve the purchased name/category/price even when a menu changes later.
3. **Why restrict a cart to one restaurant?** One order normally has one fulfillment origin; multi-restaurant baskets need separate fees, timings and suborders.
4. **Why revalidate at checkout?** Cart state can outlive availability or price changes; checkout is the boundary where a quote becomes an order.
5. **Why integer minor units?** Integer arithmetic avoids binary floating point errors in financial totals.
6. **When might Decimal be preferable?** When domain rules need exact decimal fractions or multiple currencies with differing minor-unit scales.
7. **What is an aggregate boundary?** A consistency boundary whose invariants are changed together; an order and its line snapshots are a natural aggregate in this design.
8. **What is a domain event?** An immutable fact that a domain mutation succeeded, such as `OrderPlaced`.
9. **Why publish after mutation?** A notification must not claim a transition that later failed validation.
10. **Why call subscribers outside the domain lock?** Callbacks may be slow/reentrant; keeping them outside prevents blocking and lock inversion.
11. **What is Observer?** A publisher fans a state-change notification to subscribers without depending on their concrete implementations.
12. **Why is this observer not durable?** Events live in memory and are lost on crash; production needs an outbox/queue and retry semantics.
13. **What does idempotency mean?** Repeating the same keyed request has the same effect as one request, rather than creating another charge/order.
14. **Why bind an idempotency key to request data?** Otherwise a caller could accidentally reuse a key for a different amount or cart and receive an unrelated result.
15. **What is compensation?** A follow-up action such as refunding a successful charge after order confirmation fails.
16. **Does compensation equal rollback?** No. It is a new operation and may fail; the original charge remains auditable.
17. **Why use a payment adapter interface?** It separates order policy from provider details and allows deterministic fake providers in tests.
18. **Why is external payment called outside the lock?** Network latency should not block unrelated in-process cart or assignment changes.
19. **What if cancellation races with payment?** Cancellation changes pending state under the domain lock; if provider then succeeds, checkout observes cancellation and requests compensation.
20. **What if payment succeeds but the process crashes before saving success?** The in-memory design cannot recover. Production needs durable intent/idempotency records and provider reconciliation/webhooks.
21. **What is Strategy?** A replaceable algorithm behind a stable interface, used here for price and delivery selection.
22. **Why avoid a giant pricing conditional?** Injected discounts and pricing policies remain independently testable and extensible.
23. **How does percentage rounding work?** Multiply by basis points and add half the denominator before integer division for half-up rounding.
24. **Why cap discounts?** A discount exceeding the subtotal would yield a negative item amount; total must remain nonnegative.
25. **What is the implemented distance model?** Euclidean distance on an integer grid rounded upward for fee units; it is not road distance.
26. **Why tie-break by ID?** Equal scores otherwise produce result depending on collection order, undermining deterministic tests.
27. **Why does nearest not guarantee fastest delivery?** It ignores road networks, traffic, partner direction, batching and readiness constraints.
28. **How could assignment be improved?** Use indexed geospatial candidate search then score road ETA, workload, fairness and service constraints.
29. **What is a race condition?** The result depends on thread interleaving, such as two dispatchers both observing a rider as free.
30. **How is capacity enforced here?** Eligibility check and reservation mutate under the same shared mutex.
31. **What is the critical section?** The protected check-and-update of order assignment and partner active assignments.
32. **Why use a reentrant lock?** Nested service calls such as checkout to cart lookup reuse the same domain mutex.
33. **What is deadlock?** Threads wait cyclically for locks held by each other; the single domain lock avoids multiple-domain-lock ordering here.
34. **What limits this locking design?** It serializes unrelated operations and works only within this Python process.
35. **How would multiple application instances coordinate?** Database constraints/transactions or a carefully leased distributed coordination mechanism, not a process mutex.
36. **What is optimistic concurrency?** Read a version and update only if unchanged, retrying conflicts; useful for low-contention records.
37. **What is pessimistic concurrency?** Lock a record before changing it; simpler under contention but may block.
38. **What does the state transition table provide?** An explicit allow-list for source, destination and actor, preventing invalid lifecycle jumps.
39. **Why not concrete state subclasses?** Here state-specific methods are small and the transition table is compact; classes would add indirection without enough behavior.
40. **When is State pattern useful?** When each state owns substantial different behavior and transition logic rather than a small data-driven matrix.
41. **Why can unpaid orders not prepare?** Fulfillment must not proceed unless the simulated payment succeeded.
42. **What happens if no rider is available?** Assignment returns `None`, retaining the ready order for later retry.
43. **Can a rider handle multiple orders?** Yes only when configured capacity exceeds one; default capacity is one and active assignments are counted.
44. **How is duplicate assignment avoided?** Existing active assignment is returned; otherwise a locked capacity reservation is created.
45. **What if a rider becomes unavailable mid-delivery?** This model rejects marking unavailable while active; production needs reassignment/cancel/fault policies.
46. **What does Repository pattern abstract?** Collection lookup/storage, allowing in-memory storage to be replaced by durable persistence.
47. **Why not use a Factory?** There are no complex or variant construction rules requiring a factory in this scope.
48. **What is DIP in this example?** High-level order/payment coordination refers to provider and policy abstractions, with concrete simulated dependencies injected.
49. **What is SRP?** A component has one reason to change; separate payment, pricing, notification and delivery responsibilities support this.
50. **What if a notification subscriber fails?** Publisher records the failure and continues; committed order remains committed.
51. **Are events delivered exactly once?** No. In-memory event ID deduplication is local; real queues are usually at-least-once and require idempotent consumers.
52. **What is a transactional outbox?** A database table written in the same local transaction as domain state; a worker later publishes rows reliably.
53. **What is a Saga?** A sequence of local transactions with compensations across service boundaries.
54. **Why is refund not an ACID rollback?** It is a separate provider action and may be delayed, declined or unavailable.
55. **What is payment reconciliation?** Comparing internal payment records with provider settlement/transaction records to identify mismatches.
56. **What is a webhook hazard?** It may be duplicated, delayed or forged; verify signatures, persist idempotently and tolerate out-of-order arrival.
57. **What is backpressure?** Limiting/communicating overload so producers do not overwhelm workers or downstream services.
58. **Why use a circuit breaker?** To stop repeatedly calling a failing downstream dependency and allow recovery while failing fast.
59. **What is cache invalidation concern?** Menu/search caches can show stale availability/prices; versioning, TTLs and event invalidation trade consistency for latency.
60. **Modular monolith or microservices?** Start modular monolith for simple deployment and local transactions; split when independent scaling/team boundaries justify network and consistency costs.
61. **How would live tracking work?** Mobile GPS updates sent securely to an ingest service, persisted/streamed, then delivered over WebSockets/SSE; this implementation has no GPS.
62. **What if a delivery partner is assigned twice by two servers?** Use a durable atomic conditional update/unique constraint or lease and retry; local locks cannot coordinate servers.
63. **How would restaurant discovery scale?** Search index plus geo/category/availability filters, backed by menu/catalog data and cache invalidation.
64. **Why are retries dangerous for payments?** A timeout may hide a successful charge; stable provider idempotency keys and reconciliation are necessary.
65. **What metrics are useful?** Payment success, acceptance/cancellation rates, assignment wait, delivery duration, utilization, queue depth and refund age, all with clear denominators and timestamps.
66. **How would fairness affect matching?** Add wait-time aging or weighted fair selection to prevent repeatedly favoring nearby partners, while monitoring ETA and utilization trade-offs.

## Running the Project

```powershell
python main.py
python -m unittest discover -s tests -v
python -m compileall -q .
```

The code targets Python 3.10+ and uses only the standard library. Suggested commit after your review: `feat: implement food delivery system with order lifecycle and event notifications`.
