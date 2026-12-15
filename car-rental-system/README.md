# Car Rental System

An independently runnable Python simulation of vehicle inventory, date based reservations, pricing, pickup, return and maintenance. Monetary amounts are integer minor units. The examples use INR paise.

## 1. Project Overview

A rental location must allocate a physical vehicle for a requested period while avoiding conflicting bookings. Customers can search, reserve, cancel, collect and return vehicles. The system keeps a price snapshot and calculates late fees when a rental is returned.

## 2. Problem Statement

Design a rental service for multiple locations and categories. Given an existing customer, vehicle and date interval, confirm a booking only if the vehicle can be allocated. Coordinate state changes safely under concurrent requests and explain how scheduling and pricing policies can evolve.

## 3. Functional Requirements

- Register customers and locations, and add vehicles with categories and daily rates.
- Search by location, category and requested dates.
- Reserve a specific vehicle, reject overlaps and permit adjacent reservations.
- Cancel confirmed reservations, pick up a reserved vehicle and return a rental.
- Quote daily, weekend or duration based prices and calculate late fees.
- Exclude maintenance vehicles and prevent maintenance while live bookings exist.
- Select compatible intervals for offline planning using cardinality or value objectives.

## 4. Non-Functional Requirements

The implementation uses the standard library, immutable returned records, explicit validation and a shared mutex for service operations. Search results are advisory. A reservation rechecks availability inside the lock. State is process-local and disappears on restart. There is no payment collection, authentication system or distributed booking guarantee.

## 5. Assumptions and Business Rules

Dates are calendar dates without times. An interval is **[start, end)**, including the pickup day and excluding the scheduled return date. A booking ending on the 18th can be followed by one starting on the 18th. The minimum duration is one day. Reservations cannot start before the injected current date. Pickup must occur within the reserved interval and by its owner. Cancellation is allowed only while confirmed, with no cancellation fee.

The original quote and late daily rate are captured at booking. Return on the scheduled end date has no late fee; each later calendar day costs one late daily rate. The default rate is 150% of the vehicle's daily rate, rounded upward to a minor unit. Early return has no automatic refund. No physical turnaround time is modeled.

Once picked up, a vehicle's actual return is unknown. New searches and bookings after its reservation start conservatively exclude it until it is returned. Previously confirmed future bookings remain recorded. If a prior rental is still out, pickup of a later booking fails until the vehicle is physically available. Operators would need to resolve such conflicts in a production system.

Maintenance is a whole-vehicle state without scheduled maintenance intervals. Entering it requires no confirmed or picked up reservations, including future ones. Disabling maintenance on a rented vehicle leaves it rented. Dates passed to pickup and return are simulation inputs; callers must supply chronologically meaningful events.

## 6. Approach and Design Thinking

Start with a list of vehicles and bookings. A boolean availability flag alone cannot answer whether a car is free next week. Introduce explicit intervals and a per-vehicle reservation index. A reservation represents a promise, while a rental represents physical possession and actual return. Keep those concepts separate so cancellation and late return have clear effects.

Centralize state changes in `RentalService`. Use immutable records and replace them under a lock to prevent callers from changing stored state. Inject a pricing strategy and a date source. A single lock makes the booking check and insertion atomic. A database exclusion constraint or transactional lock is needed when multiple processes share inventory.

The offline scheduling helpers answer different questions. Earliest finish maximizes the number of equal value, nonoverlapping proposals for one vehicle. Weighted interval scheduling uses dynamic programming to maximize total proposal value. Neither helper creates reservations or changes confirmed bookings.

## 7. UML Class Diagram

```mermaid
classDiagram
    class DateInterval {
        +date start
        +date end
        +days int
        +overlaps(other) bool
    }
    class Vehicle {
        +str vehicle_id
        +VehicleCategory category
        +VehicleStatus status
        +int daily_rate_minor
    }
    class Reservation {
        +str reservation_id
        +ReservationStatus status
        +int late_daily_minor
    }
    class Rental {
        +str rental_id
        +date pickup_date
        +date return_date
        +int late_fee_minor
    }
    class PricingStrategy {
        <<abstract>>
        +quote(vehicle, period) PriceQuote
    }
    class RentalService {
        +search(location_id, period, category)
        +reserve(customer_id, vehicle_id, period)
        +cancel(reservation_id, customer_id)
        +pickup(reservation_id, customer_id, on)
        +return_vehicle(rental_id, on)
        +set_maintenance(vehicle_id, enabled)
    }
    PricingStrategy <|-- DailyPricing
    PricingStrategy <|-- WeekendPricing
    PricingStrategy <|-- DurationDiscountPricing
    RentalService --> PricingStrategy
    RentalService "1" o-- "*" Vehicle
    RentalService "1" o-- "*" Customer
    RentalService "1" o-- "*" RentalLocation
    Customer "1" --> "*" Reservation
    Vehicle "1" --> "*" Reservation
    Reservation "1" *-- "1" DateInterval
    Reservation "1" *-- "1" PriceQuote
    Reservation "1" --> "0..1" Rental
```

## 8. Class-by-Class Explanation

| Class | Responsibility and relationships |
|---|---|
| `DateInterval` | Validated immutable dates, duration and overlap predicate. |
| `Customer`, `RentalLocation` | Identity and display name for a renter and branch. |
| `Vehicle` | Physical inventory identity, category, branch, daily rate and operational status. |
| `VehicleCategory`, `VehicleStatus`, `ReservationStatus` | Enumerate supported categories and lifecycle states. |
| `PriceQuote` | Immutable base, surcharge and discount amounts with a computed total. |
| `PricingStrategy` | Abstract quote contract implemented by the three pricing policies. |
| `DailyPricing` | Multiplies the daily rate by reserved days. |
| `WeekendPricing` | Adds a basis point surcharge for Saturday and Sunday days. |
| `DurationDiscountPricing` | Discounts base price when the minimum duration is reached. |
| `Reservation` | Links customer, vehicle, interval and frozen quote to booking status. |
| `Rental` | Records actual pickup, optional return and assessed late fee. |
| `RentalService` | Owns inventory and indexes, validates transitions and synchronizes mutations. |
| `ValuedInterval` | Pairs a proposed interval with a positive value for offline planning. |
| `RentalError` and subclasses | Report invalid input, missing records and unavailable vehicles. |

## 9. System Workflow

```mermaid
flowchart TD
    A[Search by branch and dates] --> B[Choose vehicle]
    B --> C[Lock service state]
    C --> D{Still available?}
    D -- No --> E[Reject booking]
    D -- Yes --> F[Calculate and store quote and reservation]
    F --> G[Unlock]
    G --> H[Owner picks up within interval]
    H --> I[Vehicle rented]
    I --> J[Return vehicle and calculate late fee]
    J --> K[Reservation completed and vehicle available]
```

```mermaid
stateDiagram-v2
    [*] --> Confirmed
    Confirmed --> Cancelled: owner cancels
    Confirmed --> PickedUp: owner collects
    PickedUp --> Completed: vehicle returned
    Cancelled --> [*]
    Completed --> [*]
```

```mermaid
sequenceDiagram
    participant A as Client A
    participant B as Client B
    participant S as RentalService
    A->>S: reserve vehicle and interval
    B->>S: reserve same vehicle and interval
    S->>S: lock, check, insert, unlock
    S-->>A: confirmed (if A acquired lock first)
    S->>S: lock, check overlap, unlock
    S-->>B: AvailabilityError
```

## 10. Implementation and Method-by-Method Explanation

- `DateInterval.__post_init__` validates date types and positive duration. `overlaps` tests both inequalities, so adjacency is safe.
- `register_customer`, `add_location` and `add_vehicle` validate identities, reject duplicates and verify location references.
- `vehicle` and `reservation` return immutable snapshots. `_get` validates IDs and translates missing keys to `NotFoundError`.
- `_available` checks maintenance and the vehicle's reservation IDs. Confirmed intervals are tested for overlap. Active rentals block new bookings until returned.
- `search` filters inventory by location, category and availability, then sorts by vehicle ID for stable output.
- `reserve` checks customer, date and availability under the lock, obtains a quote, stores the reservation and updates the index. A failed check leaves the index unchanged.
- `cancel` verifies ownership and confirmed status, then replaces the record with a cancelled snapshot.
- `pickup` checks ownership, dates, booking status and physical vehicle availability, then records a rental and changes both states.
- `return_vehicle` verifies an open rental and return date, computes late days, completes the reservation and releases the vehicle.
- `set_maintenance` refuses to disrupt live reservations and toggles the vehicle state.
- `quote` implementations calculate prices from the vehicle and interval. `select_maximum_intervals` sorts by finish date and greedily selects compatible intervals. `select_weighted_intervals` sorts, binary searches predecessors, fills a value table and reconstructs the chosen subset.

For intervals A and B, overlap is `A.start < B.end and B.start < A.end`. Daily price is `days × daily_rate`. Weekend surcharge is `round_half_up(weekend_days × daily_rate × bps / 10000)`. Duration discount uses the same rounding on the base total. Late fee is `max(0, return_date − scheduled_end in days) × late_daily_minor`.

## 11. Detailed Dry Runs

1. **Register inventory.** Add branch L, customer A and vehicle V at L. The vehicle starts available and its reservation index is empty.
2. **Search.** Request V for `[15,18)`. No indexed booking overlaps, so V appears in the result.
3. **Reserve.** At 10,000 paise per day, `[15,18)` costs 30,000. Store a confirmed reservation and its 15,000 paise late daily rate.
4. **Overlap.** B requests `[17,20)`. Both overlap inequalities hold, so booking is rejected without inserting a record.
5. **Adjacency.** B requests `[18,20)`. The first end equals the second start, so both confirmed bookings coexist.
6. **Cancellation.** B cancels the second booking. Its historical record remains, but availability checks ignore cancelled reservations.
7. **Pickup.** A collects on the 15th. The reservation becomes picked up, a rental is created, and V becomes rented.
8. **Active vehicle.** Search for `[22,24)` while V is out. The unknown return date blocks a new booking even beyond the original end.
9. **On time return.** Return on the 18th. The late-day count is zero, the reservation completes and V becomes available.
10. **Late return.** Return on the 20th for a booking ending on the 18th. Two days at 15,000 each add 30,000 to the original 30,000 quote.
11. **Maintenance.** With no live bookings, enable maintenance. Search excludes V and reserve fails. Disable maintenance to restore availability.
12. **Concurrent booking.** Two threads request the same interval. One acquires the mutex, checks and inserts. The second sees the new reservation and receives an availability error.
13. **Weekend price.** Friday to Monday spans three days including Saturday and Sunday. At 10,000 per day and 2,000 basis points surcharge, the quote is 30,000 + 4,000 = 34,000.
14. **Duration price.** Three days at 10,000 with a three day threshold and 1,000 basis points discount gives 30,000 − 3,000 = 27,000.
15. **Planning.** For `[1,5)`, `[1,3)`, `[3,5)` the greedy count objective chooses the latter two. If values are 100, 30 and 40, weighted planning chooses the first interval for value 100 instead of 70.

## 12. OOP Principles

Abstraction is provided by the pricing contract. Encapsulation keeps mutable indexes inside the service and exposes frozen records. Inheritance and runtime polymorphism let quote policies share an interface. Composition connects the service to its pricing policy and records. Associations link reservations to customers and vehicles through IDs.

## 13. SOLID Principles

Single responsibility separates pricing, immutable records and coordination. Open/closed permits new pricing policies through `PricingStrategy`. Liskov substitution requires each strategy to return a valid `PriceQuote` without mutating inventory. Interface segregation keeps the strategy to one quote operation. Dependency inversion lets the service depend on the pricing contract and injected date source. The service still coordinates several use cases for simplicity.

## 14. Design Patterns

Strategy selects a pricing algorithm at construction. Immutable snapshots make state transitions explicit. The service acts as the transaction boundary for in-memory changes. A full repository layer or state subclass per status would add indirection without improving this small model.

## 15. Time and Space Complexity

Let V be vehicles, R total reservations, Rv reservations indexed for a vehicle, and N planning proposals. Hash lookup is average O(1), worst case O(n) under pathological collisions. `reserve` scans O(Rv), with O(1) append and quote calculations. `search` scans vehicles and their indexed reservations, O(V + R) worst case plus O(V log V) sorting. `cancel`, `pickup` and `return_vehicle` use average O(1) lookups and updates. Maintenance scans O(Rv). Weekend counting uses complete weeks and at most six remaining days.

Greedy planning costs O(N log N) time and O(N) space including sorting and output. Weighted planning costs O(N log N) time for sorting and binary searches, O(N) dynamic programming space and O(N) reconstruction. Stored inventory, bookings and rentals consume O(V + R + customers + locations + rentals). Historical reservations remain indexed, so repeated searches can become slower over time.

## 16. Edge Cases and Error Handling

Reject invalid dates, zero duration, past starts, unknown IDs, duplicate registrations, invalid prices and invalid transitions. An unavailable vehicle produces `AvailabilityError`. A failed pickup leaves the booking unchanged. Repeated return or cancellation is rejected. A later booking may be blocked by an overdue earlier rental; the system preserves the later booking for manual resolution.

## 17. Repository Structure

```text
car-rental-system/
├── README.md
├── car_rental.py
├── main.py
└── tests/
    └── test_car_rental.py
```

## 18. How to Run

From `car-rental-system`, run `python main.py`. Python 3.10 or later is required. No third party packages are needed.

## 19. Testing

Run `python -m unittest discover -s tests -v`. Tests cover interval boundaries, pricing, booking and cancellation, lifecycle errors, maintenance, late fees and real threaded contention. Seeded small planning cases are checked against exhaustive subset enumeration. The service uses an injected date in tests.

## 20. Example Input and Output

The demonstration books Friday through Monday at 300,000 paise per day. Two weekend days add 120,000 paise. A return one day late adds 450,000 paise.

```text
Available: ['CAR-1']
Booking: confirmed quote (paise): 1020000
Adjacent available: ['CAR-1']
Returned; late fee (paise): 450000
Final amount (paise): 1470000
```

## 21. Design Trade-offs and Limitations

One mutex serializes operations across vehicles. It makes check and insert atomic within a process, with contention under load. Searches scan historical reservations. The interval planners optimize a single resource with known proposals and do not account for transfer times or uncertain returns. Calendar days cannot represent hourly rentals or time zones. Pricing policies run under the lock and should remain local and fast.

## 22. Future Improvements and Production Considerations

Persist bookings, inventory and audit records in a database. Use transactional overlap enforcement, such as a PostgreSQL range exclusion constraint for confirmed allocations, and row locking or version checks for lifecycle changes. Model maintenance and turnaround as blocked intervals. Add no-show expiry, relocation, payment authorization, refunds, identity verification and recovery for overdue vehicles. Cache search results only as hints and recheck on booking. Partition by location or vehicle and monitor contention and booking failures.

## 23. Interview Questions and Answers

### Beginner

1. **What is a reservation?** A promise to allocate a particular vehicle over a specified date interval.
2. **What is a rental?** The record of physical pickup and return, linked to a reservation.
3. **Why use half-open intervals?** Adjacent bookings share a boundary without overlapping.
4. **What is a vehicle category?** A classification such as economy or SUV used in discovery and pricing policies.
5. **Why register customers?** Booking must refer to an existing identity and ownership must be checked on cancellation and pickup.
6. **How is duration calculated?** Subtract the start date from the end date and take calendar days.
7. **What makes a vehicle unavailable?** Maintenance, an overlapping confirmed booking, or a relevant active rental.
8. **Why store amounts as integers?** Minor units make exact addition and rounding rules explicit.
9. **What does cancellation do?** It marks a confirmed reservation cancelled and releases its interval for future bookings.
10. **What is a late fee?** A charge for calendar days beyond the scheduled end, using the snapshotted daily penalty rate.

### Intermediate

11. **How do you test overlap?** Each interval must start before the other ends for an overlap to exist.
12. **Why are adjacent bookings allowed?** The exclusive end is the first date outside the booking.
13. **Why separate reservation and rental?** A promise can be cancelled before pickup; a rental tracks actual possession.
14. **Why recheck after search?** Another customer may reserve the vehicle between search and confirmation.
15. **What does the per-vehicle index contain?** IDs of all reservations for that vehicle, including historical records.
16. **How does weekend pricing work?** Count weekend days and apply the configured surcharge to their base cost.
17. **How does a duration discount work?** Once the threshold is met, calculate a percentage of the base price in basis points.
18. **Why snapshot the quote?** Later changes to pricing policy must not rewrite the agreed booking price.
19. **How is maintenance represented?** A vehicle state excludes it from allocation until maintenance is disabled.
20. **Why use immutable records?** Returned objects cannot accidentally mutate stored state; updates replace records under the lock.

### Advanced algorithms

21. **What does interval scheduling optimize here?** The greedy helper maximizes the number of nonoverlapping proposals for one vehicle.
22. **Why choose earliest finish?** Its first choice leaves at least as much room for later intervals as any other first choice.
23. **Does greedy maximize revenue?** No. A long high value interval may be worth more than several short ones.
24. **What is weighted interval scheduling?** Dynamic programming compares skipping a proposal with taking it plus the best compatible prefix.
25. **How find the compatible prefix?** Binary search the sorted end dates for the last end no later than the start.
26. **What is the DP recurrence?** For the first i proposals, take `max(best[i−1], value[i−1] + best[p])`, where p is the compatible prefix length.
27. **How reconstruct the solution?** Follow stored take decisions backward, jumping to the compatible prefix when taking an interval.
28. **What if proposal values are equal?** Maximizing value also maximizes count when every proposal has the same positive value.
29. **Why not use the planner for live booking?** It assumes a known proposal set and could displace already confirmed commitments.
30. **What if turnaround takes a day?** Extend occupied intervals or model a separate buffer before checking compatibility.

### Design trade-offs

31. **Why use Strategy for pricing?** Policies vary independently of booking validation and can be tested separately.
32. **Why not subclass Vehicle by category?** Categories currently change data, not behavior; an enum avoids unnecessary subclasses.
33. **Why one service lock?** It makes the availability check and insertion one critical section with simple ordering.
34. **Why not keep only an available flag?** Availability depends on the requested interval and future commitments.
35. **Why use calendar dates?** They keep the exercise deterministic and match daily pricing; hourly rentals require time zones and timestamps.
36. **Why block new bookings while a vehicle is out?** Actual return is unknown, so the model uses a conservative allocation policy.
37. **What if an early return occurs?** The vehicle becomes available, and the original quote remains unchanged.
38. **What if a booked car is returned late?** A later confirmed pickup fails while it is rented; an operator must arrange a replacement or other resolution.
39. **Why retain cancelled records?** History remains available while cancellation removes their effect on availability.
40. **Why not charge for a cancelled booking?** This model defines cancellation as free; a real policy needs explicit deadlines and fee rules.

### Concurrency and failure handling

41. **What is a booking race?** Two callers both observe a free vehicle before either records its reservation.
42. **How is the race prevented?** The same mutex protects availability validation and insertion.
43. **Does the Python GIL prevent double booking?** It does not make a sequence of checks and writes atomic.
44. **What happens if pricing fails?** The quote is calculated before storing the reservation, so no booking is inserted.
45. **Can a cancelled reservation be picked up?** No. Pickup requires confirmed status.
46. **Can maintenance race with pickup?** Both use the same lock, and maintenance rejects live bookings.
47. **What happens on a second return?** The recorded return date causes rejection before any state changes.
48. **Why use a barrier in tests?** It starts competing threads together without timing assumptions based on sleeps.
49. **What if the process crashes?** All in-memory records are lost; persistence and recovery are required for durability.
50. **Can this lock coordinate two servers?** No. Each process has its own mutex and independent memory.

### Production scalability

51. **How can a database prevent overlap?** A range exclusion constraint can reject intersecting active intervals for the same vehicle inside a transaction.
52. **What is optimistic concurrency?** Update a record only if its version still matches, then retry or reject on conflict.
53. **When is pessimistic locking useful?** Under contention, locking a vehicle row before checking and inserting can serialize competing bookings.
54. **How would you index availability?** Index vehicle IDs and interval ranges, keeping active allocations separate from historical records.
55. **How can search be cached?** Cache advisory results briefly and always enforce constraints at booking time.
56. **How would locations scale?** Partition or route work by location while accounting for cross location returns and transfers.
57. **What is an idempotency key?** A client supplied key tied to request data that makes retries return the original booking result.
58. **Why is idempotency useful?** A timeout may hide a successful booking; retrying without a key can create another reservation.
59. **How would payments be integrated?** Persist a booking intent, authorize payment outside database locks and reconcile or compensate failures.
60. **What is an audit trail?** An append only record of state changes, actors and timestamps for investigation.

### Further design questions

61. **What if a vehicle needs scheduled maintenance?** Represent the maintenance period as another exclusive interval in the allocation calendar.
62. **How would you support interchangeable cars?** Search a category pool and atomically choose and reserve a specific vehicle using a selection policy.
63. **What if the lowest price changes after search?** Requote at reservation time and show the accepted quote to the customer.
64. **Why round the late daily rate upward?** The rule prevents truncating a fractional minor unit below the configured penalty rate.
65. **What if a discount exceeds the base price?** `PriceQuote` rejects a discount greater than base plus surcharge.
66. **How would hourly rentals change the model?** Use timezone aware instants, explicit billing increments and a consistent boundary convention.
67. **How would you handle a no-show?** Add an expiry or no-show transition with a defined grace period and release policy.
68. **What if a rental is extended?** Check the new end against later bookings atomically and establish an updated price and authorization policy.
69. **Why not use a heap for interval compatibility?** A heap can expose an earliest end, but sorting and a linear scan suffice for a static proposal list.
70. **How would you handle a failed return update?** Persist the rental, reservation and vehicle changes in one database transaction and reconcile physical custody separately.
