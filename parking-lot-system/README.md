# Parking Lot System

## 1. Project Overview

This is an in-memory model of a multi-floor parking facility for bikes, cars and trucks. It assigns compatible spaces, issues tickets, tracks occupancy, and computes a time-based fee at exit. The example is sized for an LLD interview and uses only the Python standard library.

## 2. Problem Statement

Design an object-oriented parking lot that accepts vehicles into one of several floors, selects an available compatible spot, prevents a vehicle from entering twice, and validates its ticket at exit. The design must make allocation, pricing and time testable and allow the lot to report availability.

## 3. Functional Requirements

- Represent bikes, cars and trucks and motorcycle, compact and large spots.
- Allocate a compatible spot across floors and issue a unique ticket.
- Reject duplicate active vehicle entries and reject parking when no compatible spot exists.
- Validate tickets, calculate the fee, release the occupied spot, and allow reuse.
- Report available spaces by floor and spot type.

## 4. Non-Functional Requirements

- **Implemented:** clear responsibilities, typed APIs, deterministic time injection, and average O(1) ticket/vehicle lookup.
- **Not implemented:** durable storage, synchronization across concurrent requests, payment processing, access control, telemetry, or recovery after process failure. Those are production concerns, not guarantees of this in-memory example.

## 5. Assumptions and Business Rules

- Bikes fit motorcycle, compact or large spaces; cars fit compact or large spaces; trucks fit large spaces only.
- On each floor, the allocator first considers the vehicle's preferred spot types in order, then scans floors in the order supplied to `ParkingLot`. Thus a bike uses a motorcycle spot before a compact spot, and a car uses compact before large.
- Ticket IDs are UUIDs. License plates are trimmed and uppercased for duplicate detection.
- Rates are INR 20/hour for bikes, INR 40/hour for cars and INR 80/hour for trucks. Partial hours round up, and even zero elapsed time costs one hour.
- Supplied `datetime` values are used verbatim; callers should consistently use naive timestamps or timezone-aware timestamps. The demo and tests use naive timestamps.
- A fee is computed before occupancy and ticket state are changed. The process is single-threaded and in-memory.

## 6. Approach and Design Thinking

The model separates vehicle identity/type, spot occupancy, floor-level search, lot-level ticket coordination and fee policy. `Vehicle` defines the contract used by allocation and pricing; subclasses supply compatibility and category through polymorphism. Floors own ordered spot collections. The lot composes floors and keeps dictionaries for active ticket IDs and active license plates. `HourlyPricingStrategy` encapsulates rates and rounding so a different pricing policy can be supplied without rewriting parking operations.

A simple ordered scan is suitable for an interview-sized lot and keeps allocation easy to explain. Its cost is proportional to the number of floors and spaces. For very large lots, maintain free-space indexes by spot type (and perhaps floor) to avoid rescanning; indexes then require careful synchronization with spot occupancy.

## 7. Class Diagram

```mermaid
classDiagram
    class Vehicle {
      <<abstract>>
      -license_plate: str
      +vehicle_type VehicleType
      +compatible_spot_types tuple
    }
    class Bike
    class Car
    class Truck
    class ParkingSpot {
      +spot_id: str
      +spot_type: SpotType
      -vehicle: Vehicle
      +can_fit(vehicle) bool
      +park(vehicle)
      +vacate(vehicle)
    }
    class ParkingFloor {
      +floor_id: str
      +spots: tuple
      +find_available_spot(vehicle) ParkingSpot
      +availability() dict
    }
    class ParkingLot {
      -floors: tuple
      -active_tickets: dict
      -vehicle_tickets: dict
      -pricing_strategy: PricingStrategy
      +park(vehicle, at) Ticket
      +exit(ticket_id, at) int
      +availability() dict
    }
    class Ticket {
      +ticket_id: str
      +license_plate: str
      +vehicle_type: VehicleType
      +floor_id: str
      +spot_id: str
      +issued_at: datetime
    }
    class PricingStrategy {
      <<abstract>>
      +calculate_fee(vehicle_type, entry_time, exit_time) int
    }
    class HourlyPricingStrategy
    Vehicle <|-- Bike
    Vehicle <|-- Car
    Vehicle <|-- Truck
    PricingStrategy <|-- HourlyPricingStrategy
    ParkingLot "1" *-- "1..*" ParkingFloor : contains
    ParkingFloor "1" *-- "0..*" ParkingSpot : contains
    ParkingSpot "0..1" --> "0..1" Vehicle : occupied by
    ParkingLot "1" o-- "0..*" Ticket : tracks active
    ParkingLot --> PricingStrategy : delegates fee
```

## 8. Class-by-Class Explanation

| Class | Responsibility and relationships |
|---|---|
| `Vehicle` | Abstract identity and contract. Normalizes license plate; subclasses provide type and compatible spot order. Inheritance supports runtime polymorphism. |
| `Bike`, `Car`, `Truck` | Concrete vehicle categories. Each defines a type and fit policy through properties. |
| `ParkingSpot` | Encapsulates one spot's type and current vehicle; enforces compatibility and prevents vacating a different vehicle. |
| `ParkingFloor` | Composes an ordered tuple of spots; finds a free compatible spot and returns free counts. |
| `ParkingLot` | Composes floors, coordinates allocation and ticket lifecycle, prevents duplicate active plates, and delegates fee computation. |
| `Ticket` | Immutable record associating a vehicle and entry time with a floor and spot. The lot tracks active tickets in memory. |
| `PricingStrategy` | Abstract fee policy contract. |
| `HourlyPricingStrategy` | Implements configurable per-type hourly rates and rounding. |
| `VehicleType`, `SpotType` | Enums constrain supported categories and avoid ambiguous strings. |
| `ParkingError` and subclasses | Domain-specific errors for invalid occupancy, full lot, duplicate entry and invalid ticket. |

Floors contain spots (composition); a spot refers to an occupying vehicle only while parked; tickets associate the lot with a parking session. A ticket stores identifiers rather than owning the floor, spot or vehicle objects.

## 9. System Workflow

### Park and exit

```mermaid
sequenceDiagram
    participant Client
    participant Lot as ParkingLot
    participant Floor as ParkingFloor
    participant Spot as ParkingSpot
    participant Ticket
    participant Pricing as HourlyPricingStrategy
    Client->>Lot: park(vehicle, entry_time)
    Lot->>Lot: reject duplicate active plate
    loop Floors in configured order
        Lot->>Floor: find_available_spot(vehicle)
        Floor-->>Lot: compatible spot or none
    end
    Lot->>Spot: park(vehicle)
    Lot->>Ticket: create ticket
    Lot->>Pricing: calculate_fee(type, entry, exit)
    Pricing-->>Lot: fee
    Lot->>Spot: vacate(vehicle)
    Lot-->>Client: fee
```

### Allocation flow

```mermaid
flowchart TD
    A[Receive vehicle] --> B{Already parked?}
    B -- Yes --> E[Raise DuplicateVehicleError]
    B -- No --> C[Search compatible types and floors]
    C --> D{Spot found?}
    D -- No --> F[Raise LotFullError]
    D -- Yes --> G[Occupy spot and register ticket]
    G --> H[Return ticket]
```

## 10. Implementation Explanation

`ParkingFloor.find_available_spot` walks the vehicle's preference list and then its floor's spaces. `ParkingLot.park` checks the active-plate index first, searches floors, occupies the selected spot, and records the generated ticket in both indexes. `ParkingLot.exit` resolves only active ticket IDs, rejects an exit before entry, calculates the fee, vacates the associated spot and removes both active indexes.

The fee rule is effectively:

```python
billable_hours = max(1, ceil((exit_time - entry_time).total_seconds() / 3600))
fee = billable_hours * hourly_rate
```

The fee policy is injected via `PricingStrategy`, so for example a flat-rate or weekend policy can be added as another implementation.

## 11. Dry Run

With one compact spot and a car entering at 09:00:

| Step | Active vehicle index | Spot C1 | Result |
|---|---|---|---|
| Initial | `{}` | Free | One compact space available |
| Park car at 09:00 | `PLATE -> ticket UUID` | Occupied by car | Ticket names floor and spot |
| Exit at 10:20 | `{}` | Free | Two billable hours, INR 80 |

For 09:00 to 09:00, the minimum is one hour, so the car pays INR 40. A ticket can be consumed once; subsequent use is invalid.

## 12. OOP Principles

- **Abstraction:** `Vehicle` and `PricingStrategy` specify contracts.
- **Encapsulation:** spot occupancy and active-ticket indexes are private; `ParkingSpot` controls its own state.
- **Inheritance:** `Bike`, `Car` and `Truck` specialize `Vehicle`; hourly pricing specializes `PricingStrategy`.
- **Polymorphism:** the allocator reads vehicle compatibility and type without branching on concrete class; the lot invokes the pricing interface.
- **Composition:** a lot owns its floors and floors own their spots.
- **Association:** tickets record a parking session, while an occupied spot references its vehicle.

## 13. SOLID Principles

- **Single Responsibility:** spots manage occupancy; floors search and count; the lot coordinates sessions; pricing calculates charges.
- **Open-Closed:** add a vehicle subclass with its compatibility contract or a new pricing strategy without modifying the allocation loop. New spot semantics may require data/configuration additions.
- **Liskov Substitution:** each concrete vehicle can be passed wherever `Vehicle` is expected and honors the compatibility/type contract.
- **Interface Segregation:** small abstract contracts expose only vehicle metadata and pricing behavior needed by consumers.
- **Dependency Inversion:** the lot depends on `PricingStrategy`, not the concrete hourly calculator.

## 14. Design Patterns

The **Strategy pattern** is used for pricing: `ParkingLot` delegates the fee to a `PricingStrategy`; `HourlyPricingStrategy` is the current concrete policy. The trade-off is an extra interface and object, worthwhile when pricing can vary. No factory or singleton is needed here. Allocation is intentionally a straightforward ordered search rather than a separate strategy because this example has one policy.

## 15. Time and Space Complexity

Let `F` be the number of floors, `S` the maximum spots per floor, and `A` the number of active tickets. Ticket and plate indexes use Python dictionaries.

| Operation | Average time | Worst-case / note |
|---|---:|---|
| Park | O(F·S) | Ordered compatibility scan; dictionary operations are average O(1). |
| Exit | O(F + S) in this implementation | Locates floor and spot by scan, then dictionary deletes average O(1). A direct spot index would make lookup average O(1). |
| Ticket / duplicate check | O(1) average | O(A) hash-table worst case. |
| Availability | O(F·S) | Visits each spot. |
| Storage | O(F·S + A) | Spaces plus active ticket/plate mappings. |

`ceil` pricing takes constant time. The simple scan favors clarity; a spot ID map and free-space indexes can improve lookup at the cost of extra state that must remain consistent.

## 16. Edge Cases and Error Handling

- Empty plates, empty IDs, duplicate floor IDs, and duplicate spot IDs are rejected.
- Incompatible vehicles and full lots raise `LotFullError`; duplicate active plates raise `DuplicateVehicleError`.
- Unknown or already consumed ticket IDs raise `InvalidTicketError`.
- `exit` rejects a timestamp earlier than entry; pricing independently rejects reversed intervals.
- Negative/non-integer configured hourly rates are rejected. Zero rate is permitted.
- A spot cannot be occupied twice or vacated by another vehicle.
- Timezone-aware and naive datetimes must not be mixed; Python raises `TypeError` for incompatible subtraction. The caller is responsible for a consistent time convention.

## 17. Repository Structure

```text
parking-lot-system/
├── README.md
├── parking_lot.py
├── main.py
└── tests/
    └── test_parking_lot.py
```

`parking_lot.py` contains the domain and pricing policy. `main.py` is an executable scenario. `tests/test_parking_lot.py` has deterministic `unittest` cases. The root `.gitignore` ignores Python bytecode and common local environment/test artifacts.

## 18. How to Run

From this directory:

```bash
python main.py
```

## 19. Testing

```bash
python -m unittest discover -s tests -v
```

The test suite covers allocation, compatibility, multiple floors, full capacity, duplicate entry, ticket validation and reuse, fee minimum/rounding/rates, availability and invalid input/configuration. The test count and execution result should be taken from the actual test run; no coverage percentage is claimed.

## 20. Example Input and Output

Running `python main.py` parks one car at 09:00 and exits at 10:20. Expected output (the fee and location are deterministic):

```text
Parked KA-01-AB-1234 at Floor-1/F1-C1
Parking fee: INR 80
Available spots: {'Floor-1': {<SpotType.MOTORCYCLE: 'motorcycle'>: 0, <SpotType.COMPACT: 'compact'>: 1, <SpotType.LARGE: 'large'>: 0}, 'Floor-2': {<SpotType.MOTORCYCLE: 'motorcycle'>: 0, <SpotType.COMPACT: 'compact'>: 0, <SpotType.LARGE: 'large'>: 1}}
```

Ticket UUID text is generated dynamically and is not printed by the demo.

## 21. Design Trade-offs and Limitations

This is in-memory and single-process. A restart loses active tickets and occupancy. There is no locking: two concurrent entry requests could select the same spot or race on duplicate vehicle checks. Fee settlement is returned as an integer and does not integrate with a payment provider. Exit resolves its floor and spot with scans. It does not model reservations, accessibility, EV charging, vehicle dimensions beyond categories, time zones/business calendars, or multiple entrances.

## 22. Future Improvements

- Persist tickets, floors and spot state in a transactional database; add unique constraints for active plates and spot occupancy.
- Use a transaction/lock or atomic reservation operation around allocation and ticket creation.
- Add indexed spot registries, allocation policies and observability.
- Add pricing policies for caps, weekends, lost tickets and grace periods.
- Integrate payment authorization/settlement and idempotent exit handling.
- Validate timezone-aware timestamps and inject a clock abstraction for production services.
- Introduce API boundaries and authentication for entry/exit terminals.

## 23. Interview Questions and Answers

1. **Why separate vehicle from spot?** A vehicle describes what can park and how it is priced; a spot owns occupancy and fit validation.
2. **Why make `Vehicle` abstract?** It requires each concrete type to provide the category and fit contract used by the lot.
3. **Why not store available spots in one list?** A floor's ordered spots are the source of truth; a separate availability list could become stale unless carefully synchronized.
4. **How are duplicates prevented?** A normalized plate maps to its active ticket ID, providing average O(1) checks.
5. **Why use a ticket ID?** It provides an opaque, unique handle for validating and consuming one parking session.
6. **What happens when the lot is full?** Search finishes without a match and `LotFullError` is raised; no spot or ticket is changed.
7. **How are fees rounded?** `ceil` rounds any positive partial hour upward, and `max(1, ...)` enforces the one-hour minimum.
8. **Why use a pricing strategy?** It keeps policy changes isolated and lets the lot depend on an abstraction.
9. **How would you add a new vehicle?** Add a `Vehicle` subtype with a type and ordered compatible spot types, then configure its rate.
10. **How would you support different pricing?** Implement `PricingStrategy` and inject it when constructing the lot.
11. **What if two cars arrive concurrently for one space?** The current code is not thread-safe; protect allocation and occupancy plus ticket registration with one lock or database transaction.
12. **How would persistence work?** Store floor/spot records and active parking sessions; enforce unique active plate and spot constraints transactionally.
13. **How would you scale spot allocation?** Index free spots by type and floor, updating the index atomically whenever a spot is occupied or freed.
14. **Why not use one large `if` chain?** Type-specific fit rules and fee policies would accumulate in the coordinator, increasing coupling and making extensions riskier.
15. **Which SOLID principles are most visible?** SRP in spot/floor/lot/pricing responsibilities and DIP in the injected pricing interface; the vehicle hierarchy also applies OCP and LSP.
16. **Why is the lot responsible for ticket storage?** It coordinates the lifecycle and needs ticket-to-space mappings for exits; a larger system could extract a repository.
17. **What if fee calculation fails?** It happens before spot release and active-index deletion, so the session remains active for retry/diagnosis.
18. **What is the complexity of parking?** O(F·S) scan for F floors with up to S spaces; a free-space index can reduce selection time.
19. **Would you use a database lock?** In a multi-instance deployment, an atomic database transaction or distributed coordination is required; a process-local lock is insufficient.
20. **What production concerns are missing?** Durable state, concurrency control, payment integration, audit events, observability, authorization and operational recovery.
