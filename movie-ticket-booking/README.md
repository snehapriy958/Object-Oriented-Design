# Movie Ticket Booking System

A deterministic Python 3 simulation for discovering shows, atomically holding show-specific seats, processing simulated payments, confirming bookings and handling refunds. Money is stored in integer minor units (for INR, paise). The implementation is an educational in-memory model; it does not provide distributed locks, durable transactions or production payment guarantees.

## 1. Project Overview

The catalogue models users, movies, cities, theatres, screens and physical seats. A scheduled `Show` creates a separate `ShowSeat` inventory for that particular showing. A reservation holds one or more seats and snapshots the price. A booking confirms those seats only after payment succeeds and the hold remains valid. Cancellation releases seats and requests a simulated refund.

## 2. Problem Statement

Movie tickets are highly contended inventory. Two users can select the same seat at nearly the same time, and a multi-seat selection must not partially succeed. Payment takes place outside the seat inventory lock, yet reservations may expire or be cancelled while a provider call is in flight. The design must reconcile those competing timelines without double booking or silently retaining a successful charge for an unconfirmed booking.

## 3. Functional Requirements

- Register users and manage movies, cities, theatres, screens and categorized physical seats.
- Schedule non-overlapping shows on a screen and discover them by city/movie.
- Maintain show-specific seat statuses independent of physical screen seats.
- Query available seats and reserve multiple seats atomically with a configurable TTL.
- Calculate configurable Regular/Premium/VIP prices, optional weekend/peak surcharges and booking fees.
- Snapshot prices when the hold is created.
- Confirm bookings through an injected simulated payment provider with idempotency.
- Expire/release holds at the exact configured time boundary.
- Cancel confirmed bookings under a documented full-refund policy; record compensation failures explicitly.
- Preserve booking, payment and refund history and prevent duplicate financial mutations.

## 4. Non-Functional Requirements

Seat operations are serialized per show, so unrelated shows can proceed independently. External provider calls do not hold a show lock. The injected clock and fake provider support deterministic tests. The in-memory locks coordinate threads in one process only; they do not coordinate multiple application workers or hosts.

## 5. Assumptions and Business Rules

- All timestamps are timezone-aware `datetime` values. TTL expiration is exact at `now >= expires_at`; any remaining hold is also invalidated when the show starts, and no new reservation is accepted at or after show start.
- Currency values are positive integer minor units: for INR, ₹1.00 = 100 paise. No float arithmetic is used for financial amounts. A price quote equals the sum of seat prices plus one booking fee per reservation.
- A physical `Seat` belongs to one `Screen`. Each `Show` constructs independent `ShowSeat` values for those same physical seats.
- A multi-seat reservation is all-or-nothing under the show lock. A seat can be AVAILABLE, HELD or BOOKED; its reservation/booking reference identifies the current owner.
- A failed payment before expiry marks its booking FAILED but returns the reservation to HELD, allowing a retry with a **new** booking idempotency key until TTL expires. The original failed booking and payment remain in history.
- Cancellation of a confirmed booking is allowed only before the show starts and refunds the full snapshotted ticket total, including booking fee. Cancellation during PENDING_PAYMENT releases seats immediately; if the already-running charge later succeeds, the booking flow compensates with a refund.
- If payment succeeds after expiry or after the reservation was cancelled, the seat is not reclaimed. A refund is attempted and compensation state is set COMPLETED or REQUIRED. A failed refund remains visible in refund history and booking compensation status.
- A repeated confirmation with the same idempotency key and reservation returns the same booking. Reusing a key for different payload is rejected. Repeated cancellation never issues another refund, even if the caller uses a different cancellation key after the booking is already cancelled.
- Simulated provider exceptions are treated as failed operations with no charge. Real providers can have ambiguous outcomes; production reconciliation is outside this model.

## 6. Approach and Design Thinking

### Naive booking and the double-booking race

A naive flow checks a global `seat.is_available` flag, calls a payment provider, then sets the flag false. Two threads may both observe availability before either changes it:

```text
Alice: read A1 = available ─────────────── write booked
Bob:      read A1 = available ───── write booked
```

Both callers can charge and believe they own A1. A global physical-seat flag also incorrectly blocks the same seat in a different show. The design instead scopes inventory to a show and performs check plus all hold updates under one per-show mutex.

### Architecture derivation

1. Separate catalogue entities from transactional state. `Seat` is the screen's physical layout; `ShowSeat` is an inventory instance for one show.
2. Give each show a lock. That lock is the linearization boundary for hold, confirmation, expiry and cancellation decisions.
3. Create an immutable price snapshot when a reservation is held; later pricing changes apply only to future reservations.
4. Create a PENDING_PAYMENT booking under the show lock, then release the lock before invoking the provider.
5. After payment returns, reacquire the show lock and check the reservation status, ownership references and exact expiry boundary before confirming.
6. If expiry or cancellation won while the provider was working, keep the seats released and compensate a successful charge with a simulated refund.
7. Use repository idempotency indexes so retries do not duplicate bookings, charges or refunds.

### Physical inventory versus show inventory

```text
Screen S1 physical seats: A1, A2, B1
Show Morning inventory:   A1 AVAILABLE, A2 HELD, B1 BOOKED
Show Evening inventory:   A1 AVAILABLE, A2 AVAILABLE, B1 AVAILABLE
```

The morning and evening inventory records refer to the same physical seat definitions but own independent status and references.

## 7. UML Class Diagram

```mermaid
classDiagram
  class CatalogueService { +register_user() +add_movie() +add_city() +add_theatre() +add_screen() }
  class User { +user_id +name }
  class Movie { +movie_id +title +duration }
  class City { +city_id +name }
  class Theatre { +theatre_id +city_id +screens }
  class Screen { +screen_id +seats }
  class Seat { +seat_id +row +number +category }
  class ShowService { +schedule() +discover() +occupancy_percent() }
  class Show { +show_id +movie_id +starts_at +ends_at +show_seats }
  class ShowSeat { +seat +status +reservation_id +booking_id }
  class ReservationService { +reserve() +available_seats() +release() +cleanup_expired() }
  class SeatReservation { +reservation_id +user_id +expires_at +status +price_snapshot }
  class SeatLockManager { +lock_for(show_id) }
  class PricingStrategy { <<interface>> +quote() }
  class ConfigurablePricingStrategy
  class BookingService { +confirm() +cancel() +history_for() }
  class Booking { +booking_id +status +payment_id +compensation_status }
  class PaymentService { +charge() +refund() }
  class PaymentProvider { <<interface>> +charge() +refund() }
  class SimulatedPaymentProvider
  class RefundService { +refund() }
  class Clock { <<interface>> +now() }
  class BookingRepository
  class ReservationRepository
  Screen "1" o-- "*" Seat
  Theatre "1" o-- "*" Screen
  Show "1" *-- "*" ShowSeat
  ShowSeat --> Seat
  ShowService --> Show
  ReservationService --> SeatLockManager
  ReservationService --> PricingStrategy
  ReservationService --> Clock
  ReservationService --> ReservationRepository
  BookingService --> ReservationService
  BookingService --> BookingRepository
  BookingService --> PaymentService
  BookingService --> RefundService
  PaymentService --> PaymentProvider
  PaymentProvider <|.. SimulatedPaymentProvider
  PricingStrategy <|.. ConfigurablePricingStrategy
```

## 8. Class-by-Class Explanation

- **`User`, `Movie`, `City`, `Theatre`, `Screen`:** catalogue entities. Theatre composes screens; screen owns physical seats.
- **`Seat`:** immutable physical identity and category. It has no show availability state.
- **`Show`:** one movie at one theatre screen and time, with one `ShowSeat` for every physical seat.
- **`ShowSeat`:** mutable show-scoped availability, reservation ID and booking ID.
- **`CatalogueRepository` / `CatalogueService`:** thread-safe in-memory catalogue storage and validated setup operations.
- **`ShowRepository` / `ShowService`:** show lookup, city/movie discovery, overlap validation and occupancy reporting.
- **`SeatLockManager`:** maps show IDs to reentrant mutexes. A small manager lock only protects lock creation; it is not held while the show lock is in use.
- **`Clock` / `SystemClock`:** injectible time interface and UTC system implementation. Tests provide a deterministic fake clock.
- **`PricingStrategy` / `ConfigurablePricingStrategy`:** category price and surcharge policy. `PriceQuote` is immutable and totals integer minor units.
- **`SeatReservation` / `ReservationRepository` / `ReservationService`:** hold ownership, expiry, snapshot price and lifecycle. Service atomically holds, queries, releases and expires seats.
- **`PaymentProvider` / `SimulatedPaymentProvider`:** injectable simulated charge/refund boundary with deterministic configured outcomes.
- **`PaymentService`:** idempotent, synchronized charge/refund history. It releases its condition lock while provider work runs and waits on an in-progress duplicate key.
- **`RefundService`:** small booking-facing adapter over payment refunds.
- **`Booking` / `BookingRepository`:** booking state, snapshotted price, payment and compensation status, owner and idempotency indexes.
- **`BookingService`:** creates pending bookings, invokes payment outside the seat lock, commits only after revalidation, cancels/release seats and compensates late successful charges.
- **Enums and errors:** explicit seat, reservation, booking, payment, refund and compensation states make invalid transitions visible.

## 9. System Workflow

### Architecture

```mermaid
flowchart LR
  Client --> Catalogue[Catalogue and Show services]
  Client --> Reserve[ReservationService]
  Reserve --> Lock[Per-show mutex]
  Reserve --> Pricing[PricingStrategy]
  Reserve --> Inventory[ShowSeat inventory]
  Client --> Booking[BookingService]
  Booking --> Lock
  Booking --> Payment[PaymentService]
  Payment --> Provider[Simulated PaymentProvider]
  Booking --> Refund[RefundService]
  Refund --> Payment
  Booking --> Repos[Booking and Reservation repositories]
```

### Seat lifecycle

```mermaid
stateDiagram-v2
  [*] --> AVAILABLE
  AVAILABLE --> HELD: atomic reservation
  HELD --> BOOKED: payment success and valid hold
  HELD --> AVAILABLE: owner release
  HELD --> AVAILABLE: TTL expiry at now >= expires_at or show starts
  BOOKED --> AVAILABLE: valid owner cancellation before show start
```

### Booking lifecycle

```mermaid
stateDiagram-v2
  [*] --> PENDING_PAYMENT
  PENDING_PAYMENT --> CONFIRMED: charge succeeds and hold is still valid
  PENDING_PAYMENT --> FAILED: payment failed; hold retained before expiry
  PENDING_PAYMENT --> EXPIRED: hold expires while charge pending
  PENDING_PAYMENT --> CANCELLED: owner cancels while payment pending
  FAILED --> [*]
  EXPIRED --> [*]
  CONFIRMED --> CANCELLED: owner cancels before show starts
  CANCELLED --> [*]
```

Compensation status is tracked separately as NOT_REQUIRED, PENDING, COMPLETED or REQUIRED. This preserves the booking outcome (for example EXPIRED) while stating whether a successful late charge was refunded.

### Reservation workflow

```mermaid
flowchart TD
  A[Request seat IDs and TTL] --> B[Resolve user and show]
  B --> C[Acquire show mutex]
  C --> D[Expire due holds using now >= expiry]
  D --> E{All requested seats AVAILABLE?}
  E -- no --> F[Reject; do not hold any seat]
  E -- yes --> G[Snapshot category prices and fee]
  G --> H[Create reservation and mark every seat HELD]
  H --> I[Release show mutex]
```

### Payment and booking confirmation workflow

```mermaid
flowchart TD
  A[Owner confirms reservation] --> B[Show lock: verify owner, hold, TTL]
  B --> C[Create PENDING_PAYMENT booking; reservation CONFIRMING]
  C --> D[Release show lock]
  D --> E[Idempotent provider charge]
  E --> F{Charge succeeded?}
  F -- no --> G[Reacquire lock; FAILED and retain hold before expiry]
  F -- yes --> H[Reacquire show lock and revalidate expiry + seat references]
  H --> I{Still valid?}
  I -- yes --> J[Mark all seats BOOKED; booking CONFIRMED]
  I -- no --> K[Keep seats released; mark compensation PENDING]
  K --> L[Refund outside show lock]
  L --> M[Record compensation COMPLETED or REQUIRED]
```

### Booking confirmation sequence

```mermaid
sequenceDiagram
  participant U as User
  participant B as BookingService
  participant L as Per-show lock
  participant P as PaymentService
  participant H as Simulated provider
  U->>B: confirm(reservation, key)
  B->>L: acquire; verify owner/TTL; create PENDING_PAYMENT
  B->>L: release
  B->>P: charge(price snapshot, idempotency key)
  P->>H: simulated charge (no show lock held)
  H-->>P: success/failure
  P-->>B: Payment result
  B->>L: reacquire; revalidate reservation state and expiry
  alt still valid and successful
    B->>L: atomically mark every ShowSeat BOOKED
  else expired/cancelled
    B->>P: refund successful charge after releasing L
  end
```

### Concurrent booking sequence

```mermaid
sequenceDiagram
  participant A as Alice thread
  participant B as Bob thread
  participant L as Show mutex
  participant S as ShowSeat A1
  A->>L: acquire
  B->>L: wait
  A->>S: check AVAILABLE and set HELD
  A->>L: release
  B->>L: acquire
  B->>S: observe HELD; reject request
  B->>L: release
```

Either caller can acquire first; the invariant is one winner, not a predetermined winner.

### Expiry and cancellation/refund workflows

```mermaid
flowchart LR
  Clock[Injected clock: now >= expiry] --> E[Expiry worker/query]
  E --> L[Acquire show mutex]
  L --> R[Release only seats still owned by expired hold]
  R --> X[Mark reservation and pending booking EXPIRED]
```

```mermaid
flowchart TD
  A[Owner cancellation] --> B[Acquire show mutex and validate status/time]
  B --> C[Mark booking CANCELLED; release its seats]
  C --> D[Release show mutex]
  D --> E[Idempotent full refund]
  E --> F{Refund succeeded?}
  F -- yes --> G[Compensation COMPLETED]
  F -- no --> H[Compensation REQUIRED; keep refund failure record]
```

### Payment compensation workflow

```mermaid
flowchart TD
  A[Charge succeeds] --> B{Reservation still held and before expiry?}
  B -- yes --> C[Confirm booking and seats]
  B -- no --> D[Do not reclaim or book seats]
  D --> E[Attempt idempotent refund]
  E --> F{Refund succeeds?}
  F -- yes --> G[Record compensation COMPLETED]
  F -- no --> H[Record compensation REQUIRED and refund failure]
```

## 10. Implementation and Method-by-Method Explanation

- `CatalogueService.register_user/add_movie/add_city/add_theatre/add_screen`: validate and store unique catalogue entities; a screen requires nonempty uniquely identified physical seats.
- `ShowService.schedule`: validates timezone-aware timestamps, movie/theatre/screen references and end time; rejects overlapping intervals on the same theatre screen. `discover` filters shows by city/movie. `occupancy_percent` reports booked seats / configured seats as Decimal.
- `SeatLockManager.lock_for`: creates/returns a mutex for one show under a short global guard.
- `ReservationService.reserve`: validates the request, obtains the show lock, expires old holds, verifies every requested ID/status, snapshots pricing and updates every seat to HELD in one critical section.
- `available_seats`: expires due holds first, then returns immutable `SeatAvailability` snapshots so callers cannot mutate inventory.
- `release`: checks reservation owner and only releases a HELD reservation. Booking confirmation in progress cannot be released through this method.
- `cleanup_expired`: walks show reservations and expires only HELD/CONFIRMING records whose timestamp has reached the boundary. It frees only seats still carrying that reservation ID.
- `ConfigurablePricingStrategy.quote`: reads category prices, adds configured weekend/peak surcharge per seat and one fee; returns immutable seat price values.
- `PaymentService.charge`: inserts an idempotency claim under a condition lock, calls provider with no service lock held, then stores the outcome and wakes duplicate callers. A same-key different amount conflicts.
- `PaymentService.refund`: reserves refundable amount under lock, calls provider outside it, tracks refund result and prevents over-refund across concurrent keys.
- `BookingService.confirm`: validates owner and expiration under show lock; creates one pending booking; charges outside lock; rechecks the exact hold and time before all-seat commit. If payment succeeded but commit is impossible, refund is attempted after lock release.
- `BookingService.cancel`: atomically validates owner/status/policy, releases seats and marks cancelled. Confirmed ticket cancellation refunds the full snapshot; pending-payment cancellation is compensated later if charge succeeds.
- `BookingService._compensate`: invokes one booking-scoped idempotent refund outside the seat lock and updates the explicit compensation result afterward.
- `history_for`: filters booking repository history by user; it does not mutate booking data.

## 11. Detailed Dry Runs

Money is shown as INR for readability and stored as paise. Reservation expiry uses the inclusive boundary `now >= expires_at`.

### Scenario 1: successful two-seat booking

1. User Asha discovers a movie show in Mumbai using `ShowService.discover(city_id, movie_id)` and selects the morning show.
2. Available query returns A1/A2/etc from that show's `ShowSeat` inventory.
3. `reserve` acquires that show's mutex, expires due holds, verifies A1 and A2 are both AVAILABLE, and snapshots two Regular prices of ₹12.00 each plus ₹1.50 fee.
4. One reservation is stored; both show seats become HELD and the reservation expires five minutes after the injected clock time (or at show start if that comes first). Total snapshot: ₹25.50.
5. `confirm` verifies Asha owns the hold and creates a PENDING_PAYMENT booking. It releases the show lock before calling the simulated provider.
6. Provider succeeds. Booking service reacquires the show lock, confirms the hold is before expiry and still owns both seats, then marks both BOOKED and the booking CONFIRMED.
7. The booking keeps its price snapshot and payment ID; no other show is affected.

### Scenario 2: Alice and Bob reserve A1 concurrently

Both threads meet at a barrier. The winner acquires the per-show lock first, observes AVAILABLE and changes A1 to HELD before releasing the lock. The other thread then observes HELD and receives `ReservationConflict`. The implementation does not assume which user wins. A1 has exactly one reservation ID.

### Scenario 3: atomic A1/A2/A3 reservation when A2 is held

Bob first holds A2. Alice requests A1, A2 and A3. Under the show lock the service validates all three before performing any mutation. It sees A2 unavailable and rejects the entire request. A1 and A3 remain AVAILABLE; only Bob's A2 stays HELD.

### Scenario 4: five-minute expiry

At 09:00 a hold is created with TTL expiry 14:00 for a 10:00 show. At show start, cleanup invalidates the hold and releases seats because tickets cannot be newly purchased after the show begins. For the ordinary five-minute case, advancing to exactly 09:05 satisfies `now >= expires_at`; cleanup marks EXPIRED and releases seats. A late confirmation cannot reclaim them.

### Scenario 5: failed payment before expiry

Alice holds two seats. Provider returns a simulated decline. Booking becomes FAILED and Payment becomes FAILED. Because the hold is still valid, reservation returns to HELD and seats remain HELD until expiry. Alice can retry with a new booking idempotency key; the failed booking/payment remain in history. At expiry, cleanup releases the seats.

### Scenario 6: late successful payment

Alice's provider call is blocked on an event while her five-minute hold expires. Expiry marks reservation/booking EXPIRED and releases A1; Bob may obtain a new hold. The provider then returns success. Confirmation reacquires the show lock, sees EXPIRED and never marks A1 BOOKED for Alice. It makes an idempotent refund request outside the show lock. Successful refund marks compensation COMPLETED; a failed refund marks REQUIRED and is kept in refund history.

### Scenario 7: same payment request twice

`PaymentService.charge(2550, key)` stores the key before provider invocation. A duplicate with the same key and amount waits if the first is in progress, then returns the same Payment. Only one simulated provider charge occurs. Reusing the key for a different amount raises `IdempotencyConflict`.

### Scenario 8: confirmed booking cancellation

Before the show start, Asha cancels her confirmed booking. Booking service checks ownership and status under the show lock, marks CANCELLED and releases only seats whose `booking_id` matches. It then releases the lock and refunds the full snapshotted total including booking fee. Payment records REFUNDED and compensation COMPLETED. Booking and original price history remain.

### Scenario 9: duplicate cancellation

The first cancellation stores its idempotency key, releases seats and issues one refund. Repeating it with the same key returns the existing cancelled booking. A second call with a different key also sees CANCELLED and returns without issuing another refund. Payment provider refund call count stays one.

### Scenario 10: morning/evening isolation

Morning and evening shows use the same Screen Seat A1 but have distinct ShowSeat objects. Holding morning A1 changes only morning status to HELD. Evening A1 remains AVAILABLE and may be reserved by another user.

### Scenario 11: expiry versus confirmation

Confirmation creates PENDING_PAYMENT and releases the seat lock before its provider call. At the exact TTL expiration or show-start boundary, expiry worker gets the show lock first and releases seats. When payment succeeds, confirmation rechecks and loses the state transition; it records EXPIRED and compensates. If confirmation gets the show lock before both cutoffs, it marks all seats BOOKED; cleanup later ignores BOOKED reservations. The same lock linearizes the race.

### Scenario 12: price strategy changes

Alice reserves A1 at ₹10.00 plus fee ₹1.00; that amount and category price are stored in the reservation. An administrator changes future Regular pricing to ₹99.99. Booking confirmation uses the prior snapshot of ₹11.00. New reservations receive the new rate.

### Additional race: cancellation while charge is pending

If the user cancels while provider charge is still in flight, cancellation wins the show lock, marks CANCELLED and releases seats. A later successful provider result cannot confirm; it triggers the booking-scoped refund. If charge fails, no refund is due. At no point is the show lock held during provider work.

## 12. OOP Principles

- **Encapsulation:** show seat transitions occur under ReservationService/BookingService; availability queries return immutable snapshots.
- **Abstraction:** callers operate on reservation/booking services, not directly on note-like inventory pointers or provider protocols.
- **Composition:** theatres own screens, screens own physical seats, shows own show-specific seats, and booking services compose reservation/payment/refund dependencies.
- **Polymorphism:** pricing and payment providers implement interfaces, so the same service can use simulated or test-specific behavior.
- **Immutability:** physical seats and price quotes are immutable; booking/reservation snapshots preserve the original price.

## 13. SOLID Principles

- **Single Responsibility:** catalogue, schedule validation, seat holds, pricing, provider calls, bookings and refunds have separate components.
- **Open/Closed:** new pricing policies/providers can implement their interfaces without changing reservation or booking flow.
- **Liskov Substitution:** a `PricingStrategy` or `PaymentProvider` implementation satisfies the same service contract.
- **Interface Segregation:** pricing and payment abstractions are narrow; catalogue consumers do not depend on payment details.
- **Dependency Inversion:** ReservationService receives a `PricingStrategy` and `Clock`; PaymentService receives `PaymentProvider`; BookingService receives service/repository dependencies.

## 14. Design Patterns and Consistency Choices

- **Strategy:** `PricingStrategy` isolates category/weekend/peak policy. Replacing it affects future reservations; the price snapshot keeps existing holds/bookings stable.
- **Repository:** catalogue, show, reservation and booking repositories isolate in-memory storage.
- **Dependency injection:** clocks and provider implementations are supplied; tests use fake time and event-controlled providers.
- **State pattern:** enums plus explicit transition checks are sufficient here. Concrete state objects would add little because reservation/booking transitions are data updates coordinated under one lock, not large state-specific behavior methods.
- **Idempotency:** payment, confirmation and cancellation keys prevent duplicate operations within this process/provider simulation.
- **Compensation/Saga concepts:** a late successful payment is followed by refund compensation. The code has a small synchronous compensation step, not a durable Saga orchestrator.

## 15. Mathematical Analysis and Complexity

### Pricing and occupancy formulas

`BookingTotal = Σ selected seat snapshot prices + booking fee`

TTL timestamp: `expires_at = created_at + TTL`; expired at `clock.now() >= expires_at`. A hold also becomes invalid at show start, so effective hold validity ends at the earlier of TTL or show start.

Occupancy percentage: `booked_show_seats / total_show_seats × 100`. The implementation returns a `Decimal`; a screen with five seats and two booked seats reports 40%.

Booking conversion rate: `confirmed bookings / created reservations × 100`.

Payment success rate: `successful charge records / total charge records × 100`. A production metric should define how retries, timeouts and uncertain provider results count; this simulation treats provider exceptions as failed.

Refund policy: cancellation before show start refunds `refund = booking.total_price_snapshot`; at or after show start, cancellation is rejected. Pending-payment cancellation has no immediate refund; a later successful charge is fully compensated.

### Complexity table

Let `S` be total shows, `N` seats in one screen/show, `R_s` reservations for a show, `m` selected seats, `B` bookings, and `L` show locks.

| Operation | Time | Explanation |
|---|---:|---|
| Movie/show discovery | O(S) | Current in-memory service scans shows and filters by city/movie. |
| Schedule overlap validation | O(S) | Scans existing show intervals for that screen. |
| Available seats | O(R_s + N) | Expires that show's reservations, then scans show seats. |
| Single-seat reservation | O(R_s + 1) | Expiry scan plus constant-size availability/update. |
| Multi-seat reservation | O(R_s + m) | Validates all IDs first; only then updates all m seats. |
| Expiry cleanup, one show | O(R_s) | Walks that show's indexed reservation list. |
| Expiry cleanup, all shows | O(S + R) | Visits each show and its indexed reservations. |
| Confirmation commit | O(m) | Revalidates/updates each reserved show seat; excludes provider latency. |
| Cancellation | O(m) | Validates and releases each booked seat. |
| Idempotency lookup | O(1) average | Dictionary index for booking, payment or refund key. |
| Lock storage | O(L) space | One lock retained per show accessed. |
| Booking history | O(B) space | All booking records remain in memory; per-user history query scans O(B). |

No scan-based show discovery or expiry cleanup is described as O(1). A production database would add indexes for city/movie/time and reservation expiration.

## 16. Validation, Errors and Invariants

The system rejects unknown IDs, duplicate seat IDs, empty selections, invalid seat categories/prices, naive timestamps, nonpositive TTL, overlapping screen schedules, unavailable seats, unauthorized owners, invalid lifecycle transitions, conflicting idempotency payloads and invalid refund amounts.

For one show, each seat has one status/reference; multi-seat updates happen under one lock; only the owning reservation can be confirmed/released; only the owning confirmed booking can be cancelled; expired holds never become bookings; confirmed bookings reference seats with matching booking IDs. Price snapshots are immutable tuples. A successful payment followed by failed confirmation enters compensation, and a failed refund remains visible as REQUIRED rather than being discarded.

## 17. Repository Structure

```text
movie-ticket-booking/
├── README.md
├── movie_ticket_booking.py
├── main.py
└── tests/
    └── test_movie_ticket_booking.py
```

## 18. How to Run

From this directory:

```bash
python main.py
python -m unittest discover -s tests -v
```

The demo builds a synthetic catalogue, discovers a show, holds two seats, processes a simulated payment and prints final seat states. No real payment provider is contacted.

## 19. Testing

The deterministic `unittest` suite covers catalogue/schedule validation, category pricing, show isolation, atomic multi-seat holds, price snapshots, owner checks, expiry boundary, failed and late payments, compensation, refund failures, idempotency, cancellation, and actual concurrent reservation/payment/expiry/cancellation cases. Concurrency uses `Barrier` and `Event` with bounded waits; no arbitrary sleeps are used.

## 20. Example Input and Output

```python
reservation = reservation_service.reserve(
    user_id="U1", show_id="SHOW1", seat_ids=("A1", "A2"),
    ttl=timedelta(minutes=5),
)
booking = booking_service.confirm(
    reservation.reservation_id, "U1", "confirmation-key-001",
)
```

The expected lifecycle is `AVAILABLE → HELD → BOOKED`, with a CONFIRMED booking only when payment succeeds and the hold is still valid at commit time.

## 21. Concurrency Guarantees and Limitations

### Lock choice and critical sections

The implementation uses pessimistic per-show `RLock`s. A single global seat lock would be simple but would serialize unrelated shows. Per-seat locks would improve contention further but make multi-seat atomic acquisition and consistent lock ordering more complicated. One mutex per show is a practical educational middle ground: all requested seats in one show are checked/updated atomically; different shows can proceed in parallel.

Deadlock is a cycle in which threads wait on locks held by one another. This code avoids a cycle by taking the show mutex before repository-local locks, never acquiring a show lock while holding a repository lock, and never entering provider code under either seat lock. A production database transaction also needs a documented row-lock order when it locks multiple seats.

`SeatLockManager` has a short global guard only when creating or looking up a lock. It does not hold that guard while a show lock is used. The fixed nested lock order is show lock → short repository lock. Repository methods never call back into show services while holding repository locks. PaymentService claims idempotency under its condition lock, releases it for provider work, and reacquires it to publish the result. BookingService never holds a show lock during charge/refund calls.

### Payment/expiry/cancellation race handling

The pending booking and reservation CONFIRMING state are established under the show lock. After payment, the service reacquires that same lock and checks exact TTL boundary, reservation status and every seat's reservation reference. Expiry or pending cancellation can win while payment is running. A late successful payment is compensated; seats already offered to another user are not reclaimed. A refund failure is an explicit REQUIRED state.

### Scope and alternatives

This is pessimistic, process-local synchronization. A Python `threading` lock cannot coordinate multiple processes, containers or servers. Optimistic locking would use versions/compare-and-swap and retry if another worker changed a seat, but atomic multi-seat confirmation would still need a database transaction. There is no durable transaction isolation, distributed lock guarantee or exactly-once external payment guarantee.

ACID describes Atomicity, Consistency, Isolation and Durability. The in-memory critical section approximates atomic check-and-update for threads, but it has no durable commit. Database isolation levels such as READ COMMITTED, REPEATABLE READ and SERIALIZABLE describe which concurrent writes/reads a transaction may observe; a production booking transaction must choose an appropriate level and still enforce seat uniqueness/conditional updates. The current process lock is not a substitute for those guarantees.

## 22. Production Architecture Considerations

A production platform might have a React/Next.js frontend calling an API Gateway, then catalogue, inventory, booking, payment and notification services. PostgreSQL would store shows, show-seat inventory, reservations, bookings and idempotency keys. A transaction could conditionally update all requested seats only where status is AVAILABLE and verify the affected-row count; a unique `(show_id, seat_id)` inventory row and row-level locks/`SELECT ... FOR UPDATE` enforce consistency.

Redis can cache catalogue/availability reads and use TTL or `SET NX` for provisional holds, but cache invalidation and Redis failover make it unsafe as the only durable booking authority. Invalidate/version seat caches after the database commit; stale cache results may be used for display but must never authorize the final booking. A database constraint/transaction remains necessary. Kafka/RabbitMQ workers can expire holds, send notifications and process payment webhooks. A transactional outbox commits booking events with database state. Events delivered later create eventual consistency for downstream notifications/search, while the seat inventory transaction remains authoritative. Durable idempotency records make retries safe across service replicas.

Payment callbacks require signature validation, replay protection and reconciliation. If charge succeeds but seat commit fails, Saga orchestration or a durable compensation workflow requests a refund and retains unresolved state. Do not assume a physical/third-party payment action can be rolled back atomically with a SQL update.

High-contention launches may need virtual waiting rooms, rate limits, queueing, load balancing, admission control and flash-sale protections. Observability should include seat conflict rates, hold expiry lag, payment/refund outcomes, compensation backlog, lock/DB waits, booking conversion and distributed traces. Horizontal scaling requires database coordination, not a Python lock. This educational project implements none of those production guarantees and is not a production booking/payment platform.

## 23. Interview Questions and Answers

### Beginner: entities and lifecycle

1. **What is the difference between `Seat` and `ShowSeat`?** Seat is a physical screen location; ShowSeat is its availability state for one scheduled show.
2. **Why can the same A1 be booked twice on one day?** It can be sold once per show because each show owns an independent inventory instance.
3. **What is a reservation?** A temporary, expiring claim on one or more show seats.
4. **What is a booking?** A confirmed purchase record created only after successful payment and hold revalidation.
5. **What are seat states?** AVAILABLE, HELD and BOOKED; only controlled service transitions are allowed.
6. **What are booking states?** PENDING_PAYMENT, CONFIRMED, FAILED, EXPIRED and CANCELLED.
7. **Why is expiry boundary inclusive?** At `now == expires_at`, the TTL has ended, so another buyer may acquire the seat.
8. **What is a price snapshot?** Immutable seat prices and fee captured at hold time so future pricing changes do not alter an existing reservation.
9. **What is a booking fee?** A configured per-reservation amount added once to selected seat prices.
10. **Why store payment/refund history?** It provides an auditable record for retries, compensation and reconciliation.

### Patterns, data modeling and pricing

11. **How does Strategy apply to pricing?** A `PricingStrategy` computes a quote without coupling booking flow to a pricing formula.
12. **How does that support Open/Closed?** New weekend, membership or surge rules can implement the interface while current booking orchestration stays stable.
13. **Why not use State objects for bookings?** Transitions are compact data/status changes guarded by one show lock; state classes would add indirection without substantial behavior polymorphism.
14. **Where is dependency injection used?** Clock, pricing policy and payment provider are passed to services.
15. **Why use a repository?** It separates storage and idempotency/history lookups from domain coordination.
16. **Why use integer minor units?** Exact integer addition avoids binary floating-point errors in prices and refunds.
17. **How are dynamic prices kept consistent?** Quote at reservation creation and retain the snapshot through booking and refund.
18. **How is booking total calculated?** Sum the snapshotted price of each seat and add one booking fee.
19. **What is a factory useful for?** Constructing providers/pricing rules from configuration; current code can inject instances directly, so a factory is unnecessary.
20. **What does composition look like?** Theatre owns screens, screen owns seats, show owns show-seat instances, and services compose repositories/providers.

### Concurrency and distributed systems

21. **What causes double booking?** A check-then-update race where two requests both observe AVAILABLE before either writes HELD.
22. **How does the per-show lock prevent it?** The availability check and status update occur in one critical section; the second caller sees the first result.
23. **Why not a global lock?** It serializes independent show inventory and creates unnecessary contention.
24. **Why not per-seat locks?** Multi-seat atomicity needs ordered acquisition and rollback; per-show locks are simpler at this scale.
25. **How is multi-seat atomicity achieved?** Validate all seats under one show lock before mutating any, then update all in the same critical section.
26. **What is lock ordering?** A fixed order for nested locks; here show lock precedes repository-local lock, and repositories never call upward.
27. **Why release seat lock during payment?** Provider calls can be slow; holding inventory locks would block unrelated bookings for that show.
28. **How is the resulting payment race handled?** Recheck reservation state, expiry and ownership after payment; refund if the hold is no longer valid.
29. **What is a TOCTOU bug?** State changes between a check and later use; post-payment revalidation closes that window.
30. **What is optimistic locking?** Read a version and conditionally update only if it is unchanged, retrying conflicts rather than holding a lock throughout.
31. **What is compare-and-swap for inventory?** Update a seat only if its current version/status matches the expected AVAILABLE value.
32. **What does PostgreSQL `SELECT FOR UPDATE` do?** Locks selected rows in a transaction so concurrent transactions cannot make conflicting changes until commit.
33. **Why can't Python locks protect multiple servers?** A threading lock exists only inside one process address space; hosts need shared database/coordination.
34. **What is Redis `SET NX` with TTL used for?** A provisional distributed claim that succeeds only if a key is absent and expires automatically; it still needs durable reconciliation.
35. **What is a lost update?** One concurrent write overwrites another based on stale state; locking, versions or serializable transaction logic prevents it.
36. **Can the provider charge be exactly once?** No universal exactly-once guarantee; use provider idempotency keys and reconciliation for ambiguous outcomes.

### Payments, failure recovery and what-if questions

37. **What if payment fails before expiry?** Booking becomes FAILED and reservation remains HELD until expiry, allowing retry with a new booking key.
38. **What if payment succeeds after expiry?** Booking remains EXPIRED, seat stays released, and an idempotent refund is attempted.
39. **What if payment succeeds but confirmation cannot commit?** Mark compensation pending and request refund; unresolved failure remains REQUIRED.
40. **What if cancellation happens during an in-flight charge?** Cancellation releases seats; a later successful charge is compensated, while a failed charge needs no refund.
41. **What if two users request a multi-seat group sharing one seat?** One complete set wins under the show lock; the other request gets no partial holds.
42. **What if the refund provider fails?** Keep the booking cancellation/expiry state, mark compensation REQUIRED and retain a failed refund record for retry/reconciliation.
43. **How does refund idempotency work?** One booking-scoped refund key returns the prior refund and prevents duplicate refund mutation.
44. **What if the same confirmation key uses a different reservation?** Reject it as an idempotency conflict.
45. **Why not hold the lock and charge atomically?** The payment provider is an external side effect and cannot join the in-memory mutex transaction; the lock would also create long contention.
46. **What is a Saga?** A durable sequence of steps and compensations for a business transaction spanning independent services.
47. **What is a transactional outbox?** A database event row committed atomically with business state and published asynchronously afterward.
48. **How do payment webhooks fit?** Verify signatures, deduplicate event IDs, update durable payment state and trigger booking/compensation transitions.
49. **How do you reconcile a timeout with unknown charge outcome?** Query provider by idempotency/reference, compare ledger state and issue a controlled refund or confirmation.
50. **What database constraint helps prevent double booking?** Unique inventory key `(show_id, seat_id)` plus transactional conditional status updates.
51. **How should Redis availability cache be invalidated?** Update/invalidate after committed inventory change, version entries, and treat database state as authoritative.
52. **What is a virtual waiting room?** Admission control that smooths flash-sale traffic before users contend for inventory.
53. **Which metrics help operations?** Conflict rate, hold expiry delay, booking conversion, payment success, refund failures and compensation backlog.
54. **Why is cancellation after show start rejected here?** The documented policy is a full refund only before start; other policies must be explicit and snapshotted.
55. **What is booking conversion rate?** Confirmed bookings divided by created reservations for a stated period.
56. **Why can occupancy not be inferred from reservations?** HELD seats are temporary and may expire; occupancy here counts only BOOKED seats.
57. **How would you scale search?** Add indexed catalogue/query service and cache read-heavy show/seat snapshots with explicit invalidation.
58. **What if an expiry worker and a confirmation race?** Both acquire the same show lock; the first valid state transition wins, and a later successful charge compensates if expiry won.
59. **Why is a refund a compensation rather than rollback?** A successful payment is an external side effect; refund is a new operation that can itself fail.
60. **What production guarantees does this code provide?** Only process-local thread synchronization and deterministic simulation; it has no durable distributed consistency or payment compliance guarantee.

