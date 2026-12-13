# Elevator System

A step-driven Python 3 model of a configurable building with multiple elevators. It demonstrates request validation, hall-call assignment, in-car destination handling, LOOK stop scheduling, passenger/door safety, maintenance and synchronized concurrent submissions. It is an educational simulation; it must not control real elevator hardware.

## 1. Project Overview

The implementation separates building configuration, elevator behavior, requests, dispatch strategy and deterministic simulation. A controller assigns external calls. Each car owns its own stops and uses LOOK to choose the next stop. A simulator advances cars through explicit steps instead of waiting on wall-clock timers.

## 2. Problem Statement

People on different floors request service in a direction, while passengers inside a car request destinations. The system must select an available car, collect riders, deliver them, preserve capacity and door safety, and handle multiple cars and simultaneous calls. Assignment decides **which car** takes a hall call; stop scheduling decides **which stop that car serves next**. These are separate problems.

## 3. Functional Requirements

- Configure an inclusive floor range and any positive number of uniquely named elevators.
- Submit external requests with origin, UP/DOWN direction, destination and passenger count; submit internal destination requests for onboard passengers.
- Validate floors, direction consistency, capacity, elevator availability and maintenance.
- Select cars using nearest-distance or direction-aware assignment; defer calls if no car can accept them.
- Serve stops with LOOK, opening doors to simulate passenger boarding/exiting and completing requests.
- Track request status and assigned car; reassign unserved hall calls when a car enters maintenance.
- Prevent duplicate request IDs with idempotent same-payload submission and reject conflicting reuse.
- Protect controller dispatch and per-car operations against concurrent callers.

## 4. Non-Functional Requirements

The simulation is deterministic, inspectable and uses only the Python standard library. `get`-style dispatch decisions are bounded by the number of elevators and each car's queued stops. Safety invariants are checked at operation boundaries. No timing, provider, hardware or globally optimal scheduling guarantee is claimed.

## 5. Assumptions and Business Rules

Floors are integer labels and the default range is 0 through 10. An external call represents a complete trip: it includes a source, direction, destination and party size. UP means destination is above source; DOWN means below. At a stop, existing riders exit before waiting riders board. A request's duplicate ID and identical payload returns the existing request object; the same ID with a different payload raises `DuplicateRequestError`.

Boarding and exiting are explicitly simulated as passenger-count changes while doors are open. An internal request consumes a specified number of existing onboard riders. Hall calls are capacity-reserved when assigned so the car does not accept more queued pickup passengers than it can carry; if the reservation invariant is unexpectedly broken at pickup, the hall request returns to PENDING.

Maintenance can begin only with no passengers onboard. Any assigned but unserved external pickup is removed and returned to the controller's pending pool, then dispatched to another eligible car. Internal trips cannot be stranded by maintenance. Requests still pending when all cars are unavailable remain queued for a later dispatch attempt.

## 6. Approach and Design Thinking

### From naive single-car design to the model

A single car with one target floor cannot represent multiple hall calls, car destinations, or independent cars. A FIFO list is safe but can cause avoidable backtracking. The design therefore gives each elevator a stop queue and current sweep direction. A central controller chooses an eligible car and each car independently orders stops with LOOK.

### Core entities and relationships

`Building` defines floors; `Elevator` composes a `Door` and `RequestQueue`; `ElevatorRequest` has external and internal variants; `ElevatorController` owns elevators and dispatch strategy; `ElevatorSimulator` supplies discrete ticks. Requests hold their lifecycle status and assigned elevator ID. No passenger entity is needed because the domain only needs a party count and destination.

### Assignment versus scheduling

Nearest assignment greedily minimizes current floor distance. Direction-aware assignment ranks sweep compatibility first and uses pending-stop distance as a tie-break. LOOK is the per-car scheduling rule. Changing assignment strategy does not change a car's LOOK behavior. Neither algorithm claims global optimality.

### Concurrency and dependency injection

The controller serializes request registration, duplicate detection, strategy selection and assignment under an `RLock`. Elevator mutable state and stops are protected by a per-elevator `RLock`. The assignment strategy is injected through `SchedulingStrategy`, allowing algorithms to be swapped and compared without changing controller logic.

## 7. UML Class Diagram

```mermaid
classDiagram
  class Building { +lowest_floor: int +highest_floor: int +validate_floor(floor) }
  class Floor { +number: int }
  class Elevator { +current_floor +direction +state +tick() +open_doors() +move_one_floor() }
  class Door { +state +open() +close() }
  class RequestQueue { +floors() +add_external_pickup() +add_internal() }
  class ElevatorRequest { +request_id +status +assigned_elevator_id +signature() }
  class ExternalRequest { +source_floor +direction +destination_floor +passengers }
  class InternalRequest { +elevator_id +destination_floor +passengers_to_exit }
  class ElevatorController { +submit_external() +submit_internal() +set_maintenance() }
  class SchedulingStrategy { <<interface>> +choose() }
  class NearestElevatorStrategy { +choose() }
  class DirectionAwareStrategy { +choose() }
  class ElevatorSimulator { +step() +step_all() +run_until_complete() }
  Building "1" o-- "1..*" Elevator
  Building "1" o-- "*" Floor
  Elevator *-- Door
  Elevator *-- RequestQueue
  ElevatorRequest <|-- ExternalRequest
  ElevatorRequest <|-- InternalRequest
  ElevatorController o-- Elevator
  ElevatorController --> SchedulingStrategy
  SchedulingStrategy <|.. NearestElevatorStrategy
  SchedulingStrategy <|.. DirectionAwareStrategy
  ElevatorSimulator --> ElevatorController
```

## 8. Class-by-Class Explanation

- **`Building` / `Floor`:** validate and represent the inclusive configured floor range. Invalid ranges and out-of-range floors fail early.
- **`Direction`, `ElevatorState`, `DoorState`, `RequestStatus`:** enums make state values finite and comparisons explicit. The elevator uses an enum state machine rather than state objects because the transitions are few and have no state-specific behavior requiring polymorphic classes.
- **`Door`:** encapsulates open/closed state. The elevator owns the lock and ensures it can only move with a closed door.
- **`ElevatorRequest`:** common request ID, lifecycle and idempotency signature. **`ExternalRequest`** models hall pickup plus trip; **`InternalRequest`** models an onboard destination.
- **`RequestQueue`:** groups pickup, internal destination and external drop-off stops by floor. It belongs to one elevator and is only accessed while that elevator lock is held.
- **`Elevator`:** owns floor, direction, state, passenger count, doors and stops. It validates movement and capacity and executes one deterministic service/movement step.
- **`SchedulingStrategy`:** injected assignment contract. **`NearestElevatorStrategy`** ranks eligible cars by distance then ID. **`DirectionAwareStrategy`** ranks compatible sweep, idle, then incompatible/reversing cars, followed by estimated pickup distance, direct distance and ID.
- **`ElevatorController`:** validates and registers requests, deduplicates, invokes the strategy and coordinates maintenance reassignment. It does not implement car movement.
- **`ElevatorSimulator`:** provides a logical tick counter and advances one or all cars; it uses no sleeps or real-time assumptions.
- **`ElevatorStep`:** immutable result snapshot for one car's tick, including movement and completed request IDs.
- **Domain exceptions:** distinguish invalid requests, duplicate IDs, unavailable cars and safety violations.

## 9. System Workflow

### Architecture

```mermaid
flowchart LR
  Client --> Controller[ElevatorController]
  Controller --> Validate[Building/request validation]
  Validate --> Strategy[Injected assignment strategy]
  Strategy --> Car[Selected Elevator]
  Car --> Queue[Per-car RequestQueue]
  Simulator[ElevatorSimulator / logical clock] --> Car
  Car --> Door[Door and passenger service]
  Car --> Status[Request lifecycle]
```

### Request assignment flow

```mermaid
flowchart TD
  A[Submit external request] --> B{ID already registered?}
  B -- same payload --> C[Return existing request]
  B -- conflicting payload --> D[Reject duplicate ID]
  B -- no --> E[Validate floors, direction and party]
  E --> F[Strategy filters unavailable or over-capacity cars]
  F --> G{Eligible car?}
  G -- no --> H[Keep PENDING]
  G -- yes --> I[Atomically queue pickup and mark ASSIGNED]
```

### Elevator movement and LOOK scheduling

```mermaid
flowchart TD
  A[Tick] --> B{Maintenance?}
  B -- yes --> Z[No movement]
  B -- no --> C{Door open?}
  C -- yes --> D[Close door]
  C -- no --> E{Stop at current floor?}
  E -- yes --> F[Open door; exit then board; update request status]
  E -- no --> G{Stops ahead in current direction?}
  G -- yes --> H[Move one floor toward nearest eligible stop]
  G -- no --> I{Any remaining stops?}
  I -- yes --> J[Reverse direction toward nearest remaining stop]
  I -- no --> K[Set IDLE]
```

LOOK chooses the furthest queued stop in a sweep before reversing only as a consequence of stops no longer existing ahead. Unlike SCAN, it never continues to the physical floor boundary without a call.

### Elevator finite-state transitions

```mermaid
stateDiagram-v2
  [*] --> IDLE
  IDLE --> MOVING_UP: eligible stop above
  IDLE --> MOVING_DOWN: eligible stop below
  MOVING_UP --> DOOR_OPEN: serve floor
  MOVING_DOWN --> DOOR_OPEN: serve floor
  DOOR_OPEN --> MOVING_UP: remaining stops / up sweep
  DOOR_OPEN --> MOVING_DOWN: remaining stops / down sweep
  DOOR_OPEN --> IDLE: no remaining stops
  IDLE --> MAINTENANCE: enter with empty car
  MAINTENANCE --> IDLE: maintenance complete
  MOVING_UP --> MOVING_DOWN: LOOK reversal
  MOVING_DOWN --> MOVING_UP: LOOK reversal
```

### Successful request sequence

```mermaid
sequenceDiagram
  participant P as Passenger
  participant C as Controller
  participant S as Strategy
  participant E as Elevator
  participant D as Door
  P->>C: submit ExternalRequest
  C->>S: choose eligible car
  S-->>C: elevator ID
  C->>E: atomically assign pickup
  loop simulator ticks
    E->>E: LOOK chooses/moves to stop
  end
  E->>D: open at pickup
  E->>E: board passengers; queue destination
  E->>D: close
  E->>E: move to destination
  E->>D: open; passengers exit
  E-->>C: request COMPLETED
```

### Concurrent request submission

```mermaid
sequenceDiagram
  participant T1 as Thread A
  participant T2 as Thread B
  participant L as Controller RLock
  participant C as Controller
  participant E as Elevator lock
  T1->>L: acquire
  T2->>L: wait
  T1->>C: validate ID and choose car
  T1->>E: reserve pickup (controller then car lock)
  T1->>L: release
  T2->>L: acquire
  T2->>C: validate and assign distinct request
  T2->>L: release
```

### Maintenance workflow

```mermaid
flowchart LR
  A[Enable maintenance] --> B{Passengers onboard?}
  B -- yes --> C[Reject safely]
  B -- no --> D[Remove unserved hall pickups]
  D --> E[Set MAINTENANCE]
  E --> F[Return pickups to PENDING]
  F --> G[Dispatch to another eligible car]
  H[Disable maintenance] --> I[Set IDLE]
  I --> G
```

### Scheduling visualizations

For an UP sweep at floor 2 with stops `{1, 3, 5, 7}`, LOOK serves `3 → 5 → 7`, reverses, then serves `1`. SCAN would continue to the top boundary even if the last call were at 7. C-LOOK serves upward calls then wraps to the lowest remaining call without servicing intermediate floors on the wrap; it is not implemented here.

## 10. Implementation and Method-by-Method Explanation

- `Building.__init__`, `contains`, `validate_floor`: establish one valid floor range and reusable floor checks.
- `Elevator.__init__`: validates ID, capacity, starting floor and initial passenger count; creates a private door, stop queue and reentrant lock.
- Elevator read properties: expose snapshots of current data under the car lock. `pending_stops` is sorted for a stable view.
- `can_accept_external`: filters maintenance cars and checks onboard plus reserved pickup capacity.
- `estimated_pickup_distance`: approximates travel cost as direct floor distance plus queued stops strictly between the car and call.
- `assign_external`, `assign_internal`: append stops and mark the request assigned under the per-car lock. Internal assignments reserve passenger exits.
- `open_doors`, `close_doors`, `board_passengers`, `exit_passengers`: enforce door and capacity preconditions.
- `move_one_floor`: validates closed doors, maintenance state, direction and building boundary before changing position.
- `tick`: deterministic transition: maintenance no-op, open-door close, service current stop, or move one floor toward the LOOK-selected stop.
- `_serve_current_floor`: exits drop-offs/internal riders before boarding hall pickups; external pickup becomes IN_PROGRESS and creates a destination stop.
- `_next_stop`: continue in the current sweep if any stops are ahead; otherwise reverse to the nearest remaining stop; when idle, choose nearest stop with lower-floor tie-break.
- `enter_maintenance`: rejects occupied car, clears unserved external pickups and marks maintenance. `exit_maintenance` returns the car to idle.
- `SchedulingStrategy.choose`: assignment interface. `NearestElevatorStrategy.choose` filters eligibility and minimizes `(distance, elevator_id)`. `DirectionAwareStrategy.choose` minimizes `(direction rank, estimated distance, direct distance, elevator_id)`.
- `ElevatorController.submit_external`, `submit_internal`: validate and atomically register/deduplicate then assign. `assign_pending_requests` retries deferred hall calls. `set_strategy` replaces the strategy and retries pending calls.
- `ElevatorController.set_maintenance`: transitions the selected car, requeues its unserved hall calls, and dispatches eligible pending work.
- `ElevatorSimulator.step`, `step_all`: execute one logical tick per selected car and retry pending calls afterward. `run_until_complete` uses a bounded step count and raises `TimeoutError` if the request does not finish.

## 11. Detailed Dry Runs

Notation: `[floor direction state; riders; stops]`. The simulated clock counts each call to `step` as one tick, even if the car is idle or only operates its door. For external requests, assignment is immediate and travel/door handling proceeds in later ticks.

### Scenario 1: one elevator, floor 0 to 5

1. Create `Building(0, 10)`, elevator E1 at 0 and an UP trip from 0 to 5. Controller validates and assigns it; E1 stores pickup 0 and status becomes ASSIGNED.
2. Tick 1: stop is at current floor 0. Door opens, one rider boards, request becomes IN_PROGRESS, destination 5 is queued. State is DOOR_OPEN.
3. Tick 2 closes doors. Ticks 3–7 move 0→1→2→3→4→5. Doors remain closed throughout movement.
4. Tick 8 opens at 5, rider exits, request becomes COMPLETED and passenger count returns to 0. Tick 9 closes doors and car becomes IDLE.

### Scenario 2: three elevators and both assignment strategies

Cars E0, E1, E2 start at floors 1, 6, 9. Request is from floor 5 UP to 8. Nearest scores direct distances `(4, 1, 4)` and chooses E1. Direction-aware sees all cars idle (same rank); its estimated costs are `(4, 1, 4)`, then direct distance and ID break any remaining tie, so it also chooses E1. These values come from the scoring rules; no performance benchmark is implied.

### Scenario 3: LOOK with stops 3, 5, 7 and 1

At floor 2 with UP direction and one rider reserved for each internal destination, the nearest eligible stops ahead are 3, 5, and 7. The car serves those in ascending order, each stop opens then closes the door. With no UP stop left, LOOK reverses and proceeds down to 1. It does not travel to the building's highest floor 10.

### Scenario 4: direction-aware assignment trade-off

Request is floor 8 UP. E0 is at floor 4 moving DOWN (closer in distance: 4 floors, but away); E1 is at floor 7 moving UP (distance 1, compatible). Direction-aware ranks E1 sweep-compatible (0) and E0 incompatible (2), so chooses E1. If a compatible car were much farther away, the rank-first policy still chooses it; this deliberate policy favors avoiding reversals over absolute proximity. Nearest would choose by distance alone. Neither rule is universally best.

### Scenario 5: concurrent requests

Several threads synchronize at a barrier and submit unique requests. Each enters the controller RLock for dedupe, selection and assignment, then takes the selected car's lock to reserve capacity and append its pickup. The lock order is always controller then elevator. Each request is stored once and assigned to at most one car; deterministic state does not depend on thread start ordering, but which request gets scarce capacity can depend on lock acquisition order.

### Scenario 6: maintenance mode

Suppose E0 owns an assigned pickup that has not yet been served and has no riders aboard. `set_maintenance(E0, True)` removes that pickup from its queue, changes it to PENDING, marks E0 MAINTENANCE, and runs assignment. Another eligible car takes it and status returns to ASSIGNED. If riders are already onboard, maintenance entry raises `SafetyViolationError` and leaves the car's state and requests unchanged. Internal/in-progress rider trips are not silently dropped.

### Scenario 7: movement with open doors

Call `open_doors()` on an idle elevator. Calling `move_one_floor()` raises `SafetyViolationError`; floor, door and state remain unchanged. `close_doors()` is required before a valid movement step.

### Scenario 8: capacity handling

For a capacity-2 elevator with open doors, boarding 3 raises a safety exception and leaves the passenger count unchanged. Boarding 2 succeeds; one more rider is rejected. Exiting more riders than onboard is rejected, so the count cannot become negative.

### Additional lifecycle example

For request `r` from 2 UP to 5, status moves PENDING → ASSIGNED at dispatch → IN_PROGRESS after pickup → COMPLETED at destination. Identical duplicate `r` returns the original object without adding another pickup. A conflicting payload with ID `r` is rejected.

## 12. OOP Principles

- **Encapsulation:** elevator state and stop queue are private; public methods validate movement, capacity and door transitions.
- **Abstraction:** callers use controller submission and simulator steps instead of manipulating low-level movement loops.
- **Composition:** an elevator owns a door and request queue; a controller owns cars and a strategy reference.
- **Polymorphism:** strategies implement the common `choose` operation and can be substituted.
- **Inheritance:** external and internal requests share identity/status behavior through the request base class. This is limited to a genuine shared lifecycle.

## 13. SOLID Principles

- **Single Responsibility:** building validates floors; elevator enforces car behavior; strategy ranks cars; controller dispatches; simulator advances logical time.
- **Open/Closed:** add a scheduling algorithm by implementing `SchedulingStrategy`, without editing the controller's assignment flow.
- **Liskov Substitution:** either concrete strategy satisfies the `choose` contract and may return an eligible elevator or `None`.
- **Interface Segregation:** the strategy contract contains only the selection operation; no broad hardware or persistence API is imposed.
- **Dependency Inversion:** the controller depends on the strategy abstraction and receives a concrete policy through construction or `set_strategy`.

## 14. Design Patterns

- **Strategy:** interchangeable hall-call assignment algorithms.
- **State:** an enum state machine is used. The State pattern with one object per state is unnecessary here because transition behavior is compact and shared; use state objects if states gain independent complex operations.
- **Composition:** door and request queue are owned components.
- **Dependency injection:** a strategy instance is supplied to the controller. Hardware, clocks and sensors are deliberately outside this simulation.

### Scheduling families

FIFO serves requests in arrival order and is easy to reason about, but can cause long backtracking. SSTF (Shortest Seek Time First) chooses the nearest next stop, reducing local travel but potentially starving distant requests. SCAN sweeps to the physical boundary before reversing; LOOK reverses at the last requested stop. C-SCAN services in one direction and wraps; C-LOOK wraps between outermost requested stops. Priority queues/heaps are useful when selecting a minimum or maximum priority efficiently, but ordering and cancellation for multiple stop classes may require indexed heaps or lazy invalidation. This implementation uses small sets/lists and scans rather than a heap.

## 15. Time and Space Complexity

Let `E` be elevator count, `S` the number of distinct queued stops per car, `R` requests stored by controller and `F` configured floors.

| Operation | Complexity | Explanation |
|---|---:|---|
| Nearest assignment | O(E) time | Scan eligible cars and compare current floor distance. |
| Direction-aware assignment | O(E·S) worst case | For each eligible car, estimated distance scans its stop floors. |
| Add pickup/internal/drop-off | O(1) average | Dictionary bucket append by floor. |
| Choose LOOK stop | O(S) | Stop set is scanned to find ahead/behind candidates. |
| One movement/service tick | O(S + R_at_floor) worst case | Stop selection or serving every request at current floor. |
| Duplicate check | O(1) average | Request registry is a dictionary. |
| Building creation | O(F) time and space | It materializes a `Floor` value per configured floor. |
| Controller request storage | O(R) space | Every request remains registered for status and idempotency. |
| Elevator queue storage | O(R_assigned) space | Stops and request references remain until served. |

The advertised dispatch is not O(1); it scales with cars. There is no claim that the strategies minimize total system waiting time or travel.

### Metrics and worked example

Distance in floor units: `d = |floor_b - floor_a|`. For completed trips `i`, simulated waiting time is `pickup_tick_i - submit_tick_i`; average wait is `Σ wait_i / N`, maximum wait is `max(wait_i)`. Journey time is `(dropoff_tick_i - pickup_tick_i)` and average journey time is its mean. Total movement is `Σ |position_t - position_(t-1)|` across all cars. Utilization can be defined as moving ticks / available non-maintenance ticks. Throughput is completed requests / elapsed simulated ticks.

Example: if three submitted calls are picked up after 2, 4 and 6 ticks, mean wait is `(2+4+6)/3 = 4`, maximum is 6. If cars move 3, 5 and 2 floors respectively, aggregate movement is 10 floor units. These formulas need consistent submit/pickup/completion timestamps. The current model exposes deterministic tick progression but does not store per-request timestamps or compute utilization/throughput automatically. A simulator metrics collector can derive them without changing scheduling behavior. One tick is one car action (door service, close or a one-floor move), not a real second.

## 16. Edge Cases and Error Handling

Invalid floor ranges, IDs, capacity, floor values, directions, party sizes, unknown elevators and malformed trips are rejected. A full/maintenance fleet leaves external work pending. Duplicate IDs are idempotent only when payload signatures match. Movement while doors are open, movement during maintenance, boarding with closed doors, excess capacity, negative resulting loads and maintenance with onboard riders are rejected. Ticks have no wall-clock waits; `run_until_complete` has a max-step guard.

## 17. Repository Structure

```text
elevator-system/
├── README.md
├── elevator_system.py
├── main.py
└── tests/
    └── test_elevator_system.py
```

## 18. How to Run

From this directory:

```bash
python main.py
python -m unittest discover -s tests -v
```

The demonstration runs the same trip with nearest and direction-aware assignment and prints actual selected elevator, movement, state and completion ticks.

## 19. Testing

The standard-library `unittest` suite covers building/elevator validation, invalid floors and direction, internal and external trips, assignment strategies and tie-breaks, LOOK/reversal, duplicate semantics, doors, capacity, maintenance requeue, request completion and concurrent submissions using real threads synchronized by a barrier. There are no sleeps or nondeterministic clock waits. Tests inspect public state and a few internals when constructing specific pre-existing sweep conditions.

## 20. Example Input and Output

```python
building = Building(0, 10)
car = Elevator("A", building, capacity=8, initial_floor=0)
controller = ElevatorController(building, [car], DirectionAwareStrategy())
request = ExternalRequest(source_floor=2, direction=Direction.UP,
                          destination_floor=6, passengers=1)
controller.submit_external(request)
simulator = ElevatorSimulator(controller)
simulator.run_until_complete(request.request_id)
print(request.status)  # RequestStatus.COMPLETED
```

## 21. Design Trade-offs and Limitations

Direction-aware assignment uses rank-first preference: a compatible sweep beats an idle car even if its estimated path is longer. This is transparent and deterministic but may increase wait for a distant call. Estimated distance is a simple stop-count adjustment, not a traffic model. Capacity reservation counts assigned future pickups conservatively and does not model passenger identities, wheelchair dimensions, door dwell times or per-floor boarding throughput. Pending request dispatch scans all registered requests. No request cancellation, priority class, fairness aging, persistent state or event replay is implemented.

The enum state machine is simpler than State objects but may become crowded when adding emergency modes or hardware interlocks. Lists grouped by floor are compact for this bounded simulation; high volume could require indexed heaps/queues and cancellation indexes. No global optimum is claimed.

### Scheduling performance and fairness concepts

Greedy nearest and direction-aware rules can improve local response but do not guarantee fairness. SSTF/nearest-stop can starve far stops; oldest-waiting priority or aging can mitigate starvation. Throughput measures completed calls per time, while average and maximum waiting time reveal responsiveness and tail fairness. Travel time is passenger onboard duration; utilization is the fraction of available time a car is moving or loaded, and its exact definition must be stated. Load balancing may spread work rather than always choose a locally closest car.

## 22. Future Improvements and Production Integrations

This code is not suitable for controlling real elevator hardware. Certified controllers, safety circuits and local regulations must govern actual equipment.

- **Physical controllers and sensors:** adapter boundary to vendor protocols, redundant position/door/load sensors, validated commands and acknowledgement handling.
- **Emergency handling:** certified emergency stop, fire service, power-loss recovery, evacuation modes and priority override designed with safety engineers.
- **Real-time scheduling:** bounded execution, deadlines, sensor feedback and hard real-time platforms; Python simulation is not a real-time guarantee.
- **Destination dispatch:** collect desired destination before assignment and optimize passenger grouping with zoning and capacity constraints.
- **Prediction and peak hours:** historical demand, up-peak/down-peak zoning and traffic prediction, evaluated against fairness metrics.
- **Energy efficiency:** regenerative braking, batching compatible trips and standby policies, constrained by wait-time and safety targets.
- **Distributed monitoring:** telemetry, health dashboards, alerts and fleet analytics; commands must remain safe under network partition.
- **Fault tolerance:** replicated monitoring, durable event logs, idempotent command IDs, controller failover and reconciliation with physical state.
- **Retries, fairness and observability:** cancellation, wait-time aging, queue backpressure, structured logs, traces, metrics and deterministic replay.

### Concurrency guarantees and boundaries

Shared controller request registry, strategy reference, and assignment are guarded by one controller `RLock`; each elevator's floor, door, state, passenger count and queue are guarded by its own `RLock`. The only nested lock order is controller then elevator. A car never calls back into the controller while holding its lock, and simulator snapshots the car list under the controller lock, releases it, ticks cars, then asks the controller to retry pending work. This avoids the reverse lock order and prevents controller/car deadlock in the provided call paths.

`Door` and `RequestQueue` are not independently thread-safe; they are safe only through their owning elevator's locked methods. Public request objects are mutable dataclasses and should be treated as controller-owned after submission. Reading a request status concurrently without a controller/elevator snapshot lock is not a fully atomic multi-field read. The model protects core submissions and car mutations, not every possible external direct mutation or compound observation. Concurrent assignment outcome for capacity contention follows lock acquisition order. No cross-process/distributed lock or persistence is provided.

### Disk scheduling analogy and where it breaks

Elevator LOOK/SCAN resembles disk-head scheduling: floors resemble cylinder positions and stops resemble pending I/O. LOOK reduces needless travel to boundaries; SSTF may starve distant requests; SCAN provides a sweep pattern. The analogy breaks because elevator requests have direction and pickup-before-dropoff constraints, passengers have destinations and capacity, doors take time, cars can serve multiple people per stop, and humans impose safety, accessibility and fairness requirements. Disk requests do not board people or require an external safety-certified controller.

## 23. Interview Questions and Answers

### Beginner

1. **What is an elevator controller?** A coordinator that accepts calls, selects a car and tracks requests; each car still controls its own movement.
2. **External versus internal request?** External is a hall pickup with direction; internal is a destination selected from inside a car.
3. **What is a cache/queue of stops here?** A per-car collection of floors at which work is pending; it is not necessarily a strict FIFO queue.
4. **What does IDLE mean?** The car has no current movement direction and no active movement; the next tick may choose a queued stop.
5. **Why track direction?** It lets the car serve compatible stops in a sweep and avoid unnecessary reversals.
6. **What is a state machine?** A finite set of states and explicitly permitted transitions.
7. **Why have a Door class?** It isolates door state and lets elevator methods enforce movement interlocks.
8. **How is passenger capacity checked?** On initial state, assignment reservation, boarding and exiting; invalid transitions raise an exception.
9. **What does a simulation tick mean?** One discrete action, such as one-floor movement, door service or door closing.
10. **Why validate direction against destination?** It prevents inconsistent trips such as an UP call whose destination is below its origin.

### Intermediate

11. **Assignment versus scheduling?** Assignment chooses a car for a call; scheduling orders that car's stops.
12. **How does nearest assignment work?** Filter cars that can accept the party, then minimize absolute floor distance with elevator ID as tie-break.
13. **Why can nearest be inefficient?** It ignores sweep direction, queued stops, loads and future demand, potentially sending a car away from its route.
14. **How does direction-aware scoring work here?** Rank compatible sweep 0, idle 1, other moving cars 2; then estimated pickup distance, direct distance, ID.
15. **Is the direction-aware policy optimal?** No. It is a deterministic heuristic with a rank-first trade-off.
16. **Explain LOOK.** Serve stops in the current direction; reverse at the last requested stop when no eligible stop remains ahead.
17. **LOOK versus SCAN?** SCAN continues to a physical boundary; LOOK reverses at the furthest pending stop.
18. **What is SSTF?** Greedily choose nearest next request; it can reduce average local movement but starve distant requests.
19. **What are C-SCAN and C-LOOK?** One-direction sweeps with a wrap to the opposite side; C-LOOK wraps between outermost pending requests.
20. **Why not FIFO?** Simple and often fair by arrival, but it can cause large backtracking and poor travel efficiency.
21. **When use a heap?** When repeatedly selecting minimum/maximum priority among many stops; updates and cancellations need careful index or lazy-delete handling.
22. **How do sent request duplicates work?** Same ID and payload returns the original request; conflicting payload raises an error.
23. **Why do riders exit before boarding?** It frees capacity for a new party at the same stop.
24. **How is maintenance handled?** Reject if occupied; otherwise remove unserved hall calls, mark unavailable and redispatch those calls.
25. **Why enum states over State pattern?** There are few states and compact transitions; polymorphic state objects would add indirection without behavior benefit.

### Advanced: concurrency, algorithms and metrics

26. **What is the main race condition in dispatch?** Two threads could both observe capacity and assign too many pickups; controller and car locks make selection/reservation atomic in this process.
27. **What is the lock order?** Controller lock before elevator lock; elevator code does not acquire the controller lock while holding its own lock.
28. **How is deadlock avoided?** Avoid reverse nested lock acquisition and release controller lock before simulator ticks on cars.
29. **Does this make every operation thread-safe?** No. Direct mutation of public request dataclasses and reading multiple request fields is outside the synchronization boundary.
30. **What is the trade-off of one controller lock?** Simple atomic dispatch, but concurrent submissions serialize and can become a throughput bottleneck.
31. **How would you reduce lock contention?** Partition request registries or dispatch by zones while preserving atomic capacity reservation and a documented lock order.
32. **How can starvation be mitigated?** Add age-based priority or maximum-wait guarantees, then test fairness against throughput.
33. **How do you define average/max wait?** Submission-to-pickup tick differences; report mean and maximum, and specify treatment of unfinished calls.
34. **How do you define utilization?** For example moving ticks divided by available non-maintenance ticks; loaded and door-open time may be reported separately.
35. **What is throughput?** Completed trips divided by a stated time interval, here simulated ticks.
36. **What does event-driven simulation change?** It processes state transitions at discrete events instead of advancing real time; this makes tests repeatable.
37. **Why is capacity reserved at assignment?** It prevents the dispatcher from overbooking future pickup parties based on current onboard load.
38. **What if assignment happens while another car changes state?** Car locks make eligibility/reservation atomic per car, while the controller lock serializes competing submissions.
39. **Would distributed controllers need these locks?** No; process-local locks do not coordinate machines. A distributed lease/partition strategy and durable idempotency are needed.
40. **How does the disk-scheduling analogy fail?** Passenger direction, capacity, pickup/dropoff coupling, dwell time, safety and human fairness add constraints absent from disk-head movement.

### Production and what-if follow-ups

41. **What if a sensor reports a floor inconsistent with the model?** Stop issuing motion commands, reconcile with certified controller feedback, alert and enter an explicitly safe fault mode.
42. **What if a car fails with passengers aboard?** Preserve the trip and invoke certified rescue/emergency procedures; never simply reassign the riders as if the car were empty.
43. **What if a request waits too long?** Increase its age priority, re-evaluate assignment, or apply an explicit service-level policy while measuring fairness.
44. **What if a compatible car is much farther away?** The current rank-first strategy still prefers sweep compatibility; tune weighted costs or compare against nearest using trace-based metrics.
45. **How would destination dispatch change the model?** The destination is known before assignment, enabling passenger grouping, but requires group capacity and route optimization.
46. **How would you compare strategies fairly?** Replay identical deterministic arrivals, initial positions and capacities, then compute waits, movement, journey duration and unfinished-call counts.
47. **How can real-time demand be predicted?** Estimate flows from historical and current sensor data; validate predictions and keep safe fallback policies.
48. **Why not claim globally optimal dispatch?** Multi-car routing with capacity, directions, dwell, deadlines and online arrivals is a complex dynamic optimization problem; greedy heuristics lack that guarantee.

