# Vending Machine Using the State Design Pattern

## 1. Project Overview

This project models a small vending machine that lists products and integer INR prices, accepts money, validates a selection, dispenses one unit, returns change, supports cancellation/refunds, tracks inventory and refills an empty machine. State-specific operations are delegated to separate state objects. The implementation is synchronous and in memory.

## 2. Problem Statement

Implement a vending machine whose behavior depends on whether it is idle, holding customer money, dispensing, or out of stock. Invalid actions must fail consistently without losing the customer's balance or decrementing inventory. The machine must distinguish a single unavailable product from the condition where every product is gone.

## 3. Functional Requirements

- Display products, integer prices and stock counts.
- Insert positive integer monetary amounts and accumulate a transaction balance.
- Select a configured, available product only when the balance covers its price.
- Dispense one unit, return excess money as change and reset the transaction balance.
- Cancel an active transaction and return the inserted balance.
- Refill stock and transition an entirely empty machine back to service.
- Reject invalid products, insufficient funds, unavailable stock and invalid state operations.

## 4. Non-Functional Requirements

- **Implemented:** state-specific behavior is delegated to state classes, prices and balances use integer units, validation precedes inventory decrement, and the model runs synchronously with deterministic tests.
- **Not implemented:** physical actuator control, payment-provider integration, durable stock, concurrency control, fault recovery, authentication, telemetry or guarantees about cash handling hardware.

## 5. Assumptions and Business Rules

- Monetary values are integer INR units (the demo treats them as whole rupees); floats and booleans are rejected for inserted money and prices.
- Product prices must be positive. Refill quantities must be positive integers.
- Inventory is considered empty only when the total count across all products is zero. A zero-stock product can coexist with other available products.
- Idle accepts money only when a product is stocked. HasMoney accepts additional money, preserves balance on invalid selection, and supports cancellation.
- Selection is synchronous: the selection call enters `DispensingState`, performs the in-memory dispense, settles change and enters the next state before returning. The Dispensing state is therefore brief and not observed by another caller in this single-threaded model.
- A successful purchase decrements one unit only after product and balance checks. It resets balance to zero and retains the last dispensed product for demonstration/inspection.
- The in-memory model does not represent physical vending, payment authorization, coin denominations, change-maker availability or hardware failures.

## 6. Approach and Design Thinking

### Finite-state machine and State pattern

A finite-state machine consists of a finite set of states and defined transitions triggered by events. The current state and event determine the next behavior/state. Here, events include inserting money, selecting a product, cancelling and refilling.

The **State Design Pattern** represents each state as an object implementing a common state interface. The context (`VendingMachine`) delegates state-dependent operations to its current state object. Each concrete state decides which operations are valid and performs or coordinates the transition. Runtime polymorphism selects behavior through the active state object rather than a single conditional over a state enum.

The vending machine fits this pattern because the same operation has different validity based on machine state. For example, money insertion is accepted while idle or holding money, selection requires a balance, and selection is rejected when the entire machine is empty.

### Naive conditional design and its limits

A basic implementation could hold `state = "idle"` and write `if state == ...` branches inside each operation. As features are added, product selection, cancellation, refills and failures introduce nested conditions across every method. That makes transition rules difficult to find, easier to implement inconsistently, and harder to extend without editing a large central switch. The concrete state classes keep those rules near the behavior they govern.

### Context, state interface and concrete states

`VendingMachine` is the context: it owns inventory, balance, the current state and the last dispensed product. `VendingMachineState` defines the state operation interface and rejects invalid operations by default. `IdleState`, `HasMoneyState`, `DispensingState` and `OutOfStockState` implement the transitions and rules for their own condition. Calling `machine.select_product(...)` invokes the same method on whichever concrete object is active; Python dispatches to that implementation at runtime.

### Inventory and transaction integrity

`Inventory` owns product definitions and stock counts in dictionaries keyed by product ID. A total-units counter makes the whole-machine empty check O(1). A selection first checks the whole machine, product ID, individual stock and balance. Only then does the state enter dispensing and `Inventory.dispense` decrement stock. Invalid selection leaves balance and inventory unchanged. Cancellation returns the full balance before setting it to zero. Successful dispense computes change, decrements one unit, stores the dispensed product, resets balance and selects Idle or OutOfStock.

## 7. Class Diagram

```mermaid
classDiagram
    class Product {
      +product_id: str
      +name: str
      +price: int
    }
    class Inventory {
      -products: dict
      -stock: dict
      -total_units: int
      +refill(product, quantity)
      +get_product(product_id) Product
      +stock_for(product_id) int
      +is_available(product_id) bool
      +is_empty bool
      +dispense(product_id) Product
      +display_products() list
    }
    class VendingMachine {
      -inventory: Inventory
      -balance: int
      -state: VendingMachineState
      -last_dispensed_product: Product
      +display_products() list
      +insert_money(amount)
      +select_product(product_id) int
      +cancel_transaction() int
      +refill(product, quantity)
    }
    class VendingMachineState {
      <<abstract>>
      +name str
      +insert_money(machine, amount)
      +select_product(machine, product_id) int
      +cancel(machine) int
      +refill(machine, product, quantity)
      +dispense(machine, product) int
    }
    class IdleState
    class HasMoneyState
    class DispensingState
    class OutOfStockState
    VendingMachine "1" *-- "1" Inventory : owns
    Inventory "1" *-- "0..*" Product : catalog
    VendingMachine "1" o-- "1" VendingMachineState : current state
    VendingMachineState <|-- IdleState
    VendingMachineState <|-- HasMoneyState
    VendingMachineState <|-- DispensingState
    VendingMachineState <|-- OutOfStockState
```

## 8. Class-by-Class Explanation

| Class | Responsibility and relationships |
|---|---|
| `Product` | Immutable product identity, display name and integer price; validates its own data. |
| `Inventory` | Catalog and stock-count owner. Uses ID-keyed dictionaries and a total-unit counter. Refill and dispense operations enforce stock rules. |
| `VendingMachine` | Context that owns the inventory, current transaction balance, current state and last dispensed product. Public operations delegate to the state object. |
| `VendingMachineState` | Abstract state contract with default invalid-operation behavior. |
| `IdleState` | Accepts money and refills; successful insertion transitions to HasMoney. |
| `HasMoneyState` | Accepts more money, validates selection, delegates successful purchase to dispensing, or refunds/cancels. Failed selection leaves this state and balance intact. |
| `DispensingState` | Synchronously decrements the validated stock, settles change, resets balance and chooses Idle or OutOfStock. |
| `OutOfStockState` | Rejects selections as machine-wide empty and accepts refill, transitioning to Idle. |
| Domain exceptions | Specific errors describe invalid state action, invalid money, unknown product, one product unavailable, whole machine empty and insufficient balance. |

The machine composes an inventory and holds one active state object. Inventory associates product IDs with immutable product definitions and stock quantities.

## 9. System Workflow

### State diagram

```mermaid
stateDiagram-v2
    [*] --> Idle: inventory has stock
    [*] --> OutOfStock: inventory empty
    Idle --> HasMoney: insert valid money
    Idle --> Idle: refill product
    HasMoney --> HasMoney: insert additional money
    HasMoney --> HasMoney: insufficient balance / unavailable / invalid product
    HasMoney --> Idle: cancel / refund
    HasMoney --> Dispensing: valid in-stock product and sufficient balance
    Dispensing --> Idle: dispense succeeds / stock remains
    Dispensing --> OutOfStock: dispense succeeds / total stock reaches zero
    OutOfStock --> Idle: refill inventory
```

### Successful purchase sequence

```mermaid
sequenceDiagram
    participant User
    participant Machine as VendingMachine
    participant State as HasMoneyState
    participant Stock as Inventory
    participant Dispense as DispensingState
    User->>Machine: insert_money(amount)
    Machine->>IdleState: delegate insertion
    IdleState->>Machine: add balance and set HasMoney
    User->>Machine: select_product(id)
    Machine->>State: delegate selection
    State->>Stock: verify product and stock
    State->>State: verify balance >= price
    State->>Machine: set DispensingState
    Machine->>Dispense: dispense(product)
    Dispense->>Stock: decrement one unit
    Dispense->>Machine: settle change, clear balance, set next state
    Machine-->>User: change amount
```

### Cancellation sequence

```mermaid
sequenceDiagram
    participant User
    participant Machine as VendingMachine
    participant HasMoney as HasMoneyState
    User->>Machine: cancel_transaction()
    Machine->>HasMoney: delegate cancellation
    HasMoney->>Machine: capture balance as refund
    HasMoney->>Machine: reset balance and transition to Idle
    Machine-->>User: full refund
```

### Selection and dispense workflow

```mermaid
flowchart TD
    A[HasMoney receives product ID] --> B{Total inventory empty?}
    B -- Yes --> C[Raise MachineEmptyError]
    B -- No --> D{Product configured?}
    D -- No --> E[Raise ProductNotFoundError]
    D -- Yes --> F{This product in stock?}
    F -- No --> G[Raise ProductUnavailableError]
    F -- Yes --> H{Balance covers price?}
    H -- No --> I[Raise InsufficientBalanceError]
    H -- Yes --> J[Enter DispensingState]
    J --> K[Decrement one unit]
    K --> L[Return change and clear balance]
    L --> M{Any stock remains?}
    M -- Yes --> N[Transition to Idle]
    M -- No --> O[Transition to OutOfStock]
```

## 10. Implementation Explanation

### Method-by-method highlights

- `Product.__post_init__` validates non-empty ID/name and positive integer price, excluding booleans.
- `Inventory.refill` validates quantity and product identity before increasing the count. Existing IDs cannot silently change product metadata.
- `Inventory.get_product`, `stock_for` and `is_available` perform ID lookup. `is_empty` reads the maintained total-unit counter. `display_products` returns a stable product-ID-sorted snapshot.
- `Inventory.dispense` checks a product's quantity, decrements exactly one and updates total stock; it raises without mutation if none is available.
- State methods in `VendingMachineState` reject operations unless a concrete state supports them.
- `IdleState.insert_money` validates the amount, adds it, then changes state to HasMoney. `IdleState.refill` permits replenishment without affecting the balance.
- `HasMoneyState.insert_money` accumulates a valid amount. `select_product` checks machine-wide stock, product existence, per-product stock and balance in that order. It does not alter balance or stock on failure. `cancel` delegates to refund/reset.
- `DispensingState.dispense` computes change, decrements inventory, records the product, resets balance and chooses the next state based on total stock.
- `OutOfStockState.select_product` raises a machine-wide empty error. `refill` adds the requested product and transitions to Idle.
- `VendingMachine` public methods delegate directly through `self._state`. `_set_state`, `_accept_money`, `_refund_transaction` and `_begin_dispensing` are internal transition helpers.

The context contains no large state conditional. For example, `select_product` calls `self._state.select_product(self, product_id)`; Python resolves that call to `HasMoneyState.select_product` or another concrete override.

### Valid and invalid transitions

Valid transitions are shown in the state diagram. Idle cannot select or cancel. HasMoney cannot refill; it can add money, reject a selection without leaving the transaction, complete a purchase, or cancel. Dispensing only accepts the internal dispense completion. OutOfStock rejects inserted money and product selection but accepts a valid refill. Default state-interface methods raise `InvalidOperationError`, so unsupported operations fail explicitly and consistently.

## 11. Dry Runs

### Scenario 1: Successful purchase

Product costs INR 40; starting stock is two. Insert INR 50.

| Operation | Current → next state | Balance | Inventory | Dispensed | Change/refund | State handler |
|---|---|---:|---|---|---:|---|
| Start | Idle → Idle | 0 | 2 | — | — | Context initialized with IdleState |
| Insert 50 | Idle → HasMoney | 50 | 2 | — | — | `IdleState.insert_money` validates and accepts |
| Select item | HasMoney → Dispensing | 50 | 2 | pending | — | `HasMoneyState.select_product` validates availability/funds |
| Dispense success | Dispensing → Idle | 0 | 1 | Product A | INR 10 change | `DispensingState.dispense` decrements once and settles transaction |

### Scenario 2: Insufficient balance, then purchase

Product costs INR 40; starting stock is two.

| Operation | Current → next state | Balance | Inventory | Dispensed | Change/refund | State handler |
|---|---|---:|---:|---|---:|---|
| Insert 20 | Idle → HasMoney | 20 | 2 | — | — | IdleState accepts money |
| Select item | HasMoney → HasMoney | 20 | 2 | — | — | HasMoneyState raises insufficient balance; no mutation |
| Insert 20 more | HasMoney → HasMoney | 40 | 2 | — | — | HasMoneyState accumulates |
| Select item | HasMoney → Dispensing → Idle | 0 | 1 | Product A | INR 0 | HasMoneyState validates; DispensingState completes |

### Scenario 3: Cancellation

| Operation | Current → next state | Balance | Inventory | Dispensed | Change/refund | State handler |
|---|---|---:|---:|---|---:|---|
| Insert 100 | Idle → HasMoney | 100 | unchanged | — | — | IdleState accepts money |
| Cancel | HasMoney → Idle | 0 | unchanged | — | INR 100 refunded | HasMoneyState delegates to refund/reset |

### Scenario 4: Out of stock and refill

Assume Product A is the final unit in the machine.

| Operation | Current → next state | Balance | Inventory | Dispensed | Change/refund | State handler |
|---|---|---:|---:|---|---:|---|
| Insert exact price | Idle → HasMoney | price | 1 | — | — | IdleState accepts |
| Select A | HasMoney → Dispensing → OutOfStock | 0 | 0 | Product A | 0 | HasMoneyState checks; DispensingState decrements final unit |
| Try another selection | OutOfStock → OutOfStock | 0 | 0 | — | — | OutOfStockState raises `MachineEmptyError` |
| Refill A by 3 | OutOfStock → Idle | 0 | 3 | — | — | OutOfStockState refills and transitions |

## 12. OOP Principles

- **Abstraction:** `VendingMachineState` defines the interface through which the context delegates.
- **Encapsulation:** the machine's balance/state and inventory dictionaries are private; state transitions and stock changes use methods.
- **Inheritance:** each concrete state inherits the abstract state interface and specializes behavior.
- **Polymorphism:** identical context calls resolve to different state implementations at runtime.
- **Composition:** `VendingMachine` owns an `Inventory` and current state object.
- **Association:** inventory maps product identifiers to product objects and counts.

## 13. SOLID Principles

- **Single Responsibility:** `Product` validates product data, `Inventory` manages stock, state classes manage state-dependent transitions, and the machine context delegates operations.
- **Open-Closed:** new state behavior can be added as a new `VendingMachineState` subtype and transitions can target it. Existing classes may need a targeted transition update when introducing a new state.
- **Liskov Substitution:** every concrete state is usable through the state interface and honors its operation contract by acting or raising the defined invalid-operation error.
- **Interface Segregation:** the state interface is small and limited to machine operations relevant to transition behavior; default errors avoid forcing duplicated boilerplate.
- **Dependency Inversion:** the context delegates through the abstract state type, though it creates concrete states directly. A state factory could be injected if state construction/configuration becomes variable.

## 14. Design Patterns

The **State pattern** is implemented directly: `VendingMachine` is the context, `VendingMachineState` is the abstract state, and four concrete states encapsulate state-dependent behavior. Its benefit is local transition logic and runtime dispatch; the cost is several small classes and explicit state objects.

### State versus Strategy

Both patterns delegate behavior through composition and an interface. A **Strategy** is generally selected by a caller/context to choose an interchangeable algorithm (for example, one pricing algorithm for a request). A **State** represents the context's current condition; operations can change that condition, and the next calls behave differently. Here, insert/select/cancel events drive transitions, so State is appropriate.

### State classes versus an Enum state machine

An enum plus a transition table can be compact when there are few states and behavior is mostly data-driven. It often moves branching back into context methods. Separate state classes keep behavior with each state and scale when operations have different rules. For a tiny fixed machine, an enum implementation may be simpler; the class approach demonstrates the requested pattern and makes state behaviors independently testable.

## 15. Time and Space Complexity

Let `P` be the number of configured products.

| Operation | Average time | Notes |
|---|---:|---|
| Product lookup / stock lookup | O(1) | Dictionary lookup average; pathological hash worst case O(P). |
| Insert money / cancel | O(1) | Integer arithmetic and a state replacement. |
| Product selection / dispense | O(1) | Constant dictionary operations and integer counter updates; no inventory-wide scan. |
| Refill | O(1) average | Dictionary updates; worst-case hash collisions can degrade lookup. |
| Display products | O(P log P) | Sort IDs for deterministic display; an unsorted snapshot could be O(P). |
| Storage | O(P) | One product and count entry per configured product, plus constant machine/state data. |

The total-unit counter keeps whole-machine empty checks O(1) rather than scanning products on each purchase.

## 16. Edge Cases and Error Handling

- Empty product IDs/names, non-positive/non-integer prices and invalid refill quantities are rejected.
- Zero, negative, float and boolean inserted amounts are rejected without changing balance.
- Unknown IDs raise `ProductNotFoundError`; one unavailable product raises `ProductUnavailableError`; zero total inventory raises `MachineEmptyError`.
- Insufficient funds raises `InsufficientBalanceError` and preserves the transaction balance and inventory.
- Invalid actions in a state raise `InvalidOperationError`.
- Cancellation with no active balance is invalid; cancellation with balance returns all of it and resets to Idle.
- Exact payment returns zero change; excess payment returns the integer difference.
- Stock is checked before decrement and cannot become negative through the inventory API.

## 17. Repository Structure

```text
vending-machine/
├── README.md
├── vending_machine.py
├── main.py
└── tests/
    └── test_vending_machine.py
```

`vending_machine.py` contains product, inventory, context, states and domain errors. `main.py` demonstrates a purchase. `tests/test_vending_machine.py` exercises transitions and transaction invariants using `unittest`.

## 18. How to Run

From this directory:

```bash
python main.py
```

## 19. Testing

```bash
python -m unittest discover -s tests -v
```

Tests cover initialization, product display, money validation, accumulation, exact/excess change, insufficient balance, invalid/unavailable selection, refunds, stock decrement, machine-wide empty transition, refill, state errors and repeated transactions. Test totals should be taken from the executed command; no coverage percentage is claimed.

## 20. Example Input and Output

The demonstration loads two units at INR 40, inserts INR 50 and buys one:

```text
Products:
- Sparkling water: INR 40 (stock: 2)
Dispensed: Sparkling water
Change returned: INR 10
Balance: INR 0; state: Idle
Remaining stock: 1
```

## 21. Design Trade-offs and Limitations

This model is synchronous and in-memory. It assumes inventory decrement means a successful dispense; it does not control or verify a physical motor, chute sensor, coin/bill acceptor or change dispenser. A real hardware failure after payment could require a refund/compensation flow and durable transaction record; this code does not claim to handle that. There is no locking, so concurrent users can race. Integer amounts avoid floating-point errors but do not model supported denominations or whether exact change exists. A single total count can identify machine-wide empty state; displaying all products sorts every ID.

## 22. Future Improvements

- Add `MaintenanceState` to reject customer operations during technician access, and transition back to Idle or OutOfStock after service.
- Add `PaymentFailedState` for asynchronous gateway failures, with explicit retry/refund transitions and idempotency keys.
- Use a payment adapter, physical hardware adapter and durable transaction journal. Reserve stock before an external actuation and commit only after sensor confirmation; define compensation when either side fails.
- Add locks or an atomic transaction around balance, stock and state transitions for concurrent callers.
- Persist catalog/stock/transactions and make refill/audit actions attributable.
- Model denominations and change availability, taxes, product pricing rules, hardware timeouts and operational alerts.
- Add observability for state transitions, failed selections, dispenses, refunds and stock levels.

### Transaction consistency and failure handling

Validation errors occur before inventory decrement and retain the customer's balance for retry or cancellation. Cancellation clears the balance only after capturing the refund amount. Successful in-memory dispense decrements stock and resets balance as one synchronous call sequence. There is no rollback across external systems because neither hardware nor payment is integrated. Production systems need idempotent transaction IDs, durable state transitions, locking/transactions and compensation for partial failure.

### Production concerns

Hardware integration must handle actuator acknowledgements, jams, sensor confirmation and timeouts. Payment gateways need authorization/capture/refund semantics and idempotent retries. Concurrency requires serialized transactions or atomic inventory reservations. Persistence should record transaction state before and after physical dispense, and recovery logic must reconcile uncertain outcomes. These guarantees are not present in this prototype.

## 23. Interview Questions and Answers

1. **What is a finite-state machine?** A model with finite states and transitions triggered by events.
2. **What is the State pattern?** It encapsulates state-dependent behavior in objects and lets a context delegate to its active state.
3. **Why use State for a vending machine?** Operations and valid transitions depend directly on current transaction and stock conditions.
4. **What is the context here?** `VendingMachine`, which owns inventory, balance and the active state.
5. **What does the abstract state provide?** A common operation contract and consistent rejection of unsupported actions.
6. **How does runtime polymorphism work?** The context calls a method on its current state reference; the concrete state implementation runs.
7. **Why not use a large conditional?** Branch logic across methods becomes duplicated and harder to extend or verify.
8. **When might an enum be preferable?** A very small state machine with simple, data-driven transitions may be clearer as an enum/table.
9. **How is State different from Strategy?** State changes with events and affects subsequent behavior; Strategy is usually a selected interchangeable algorithm.
10. **How is one unavailable item distinguished from an empty machine?** Per-product stock lookup raises `ProductUnavailableError`; total-unit count selects `MachineEmptyError`/OutOfStock.
11. **Why integer money?** Integer units avoid binary floating-point rounding errors.
12. **What happens after insufficient balance?** The error is raised before dispense, leaving balance, stock and HasMoney state intact.
13. **When does inventory decrement?** Only after product, stock and balance validation, inside `DispensingState`.
14. **How is change calculated?** Inserted balance minus the fixed product price, returned synchronously after successful dispense.
15. **How does cancellation work?** HasMoney returns the current balance, resets it to zero and transitions to Idle.
16. **What if the customer selects an unknown product?** A not-found error is raised before any transaction mutation.
17. **What if a machine has no stock at construction?** It starts in OutOfStock and rejects selection/money until refill.
18. **How does refill recover the machine?** OutOfStockState adds valid quantity and transitions to Idle.
19. **Why is dispensing synchronous?** It keeps the interview model deterministic and makes returned change immediate; real motors require asynchronous acknowledgements.
20. **Does this code handle a jammed motor?** No. It models logical inventory dispense only and makes no hardware failure claim.
21. **What if payment succeeds but dispense fails physically?** Production needs a durable transaction state and compensation/refund or retry policy.
22. **Is the machine thread-safe?** No. Concurrent transactions need locking or atomic storage operations.
23. **How would you add maintenance mode?** Add a `MaintenanceState` that rejects customer operations and define service completion transitions to Idle/OutOfStock.
24. **How would you model payment failure?** Add a `PaymentFailedState`, record gateway result and support explicit retry/refund transitions with idempotency.
25. **How would you persist stock?** Store product/stock and transaction rows in a database and update through a transaction or conditional decrement.
26. **How do you avoid negative stock?** Inventory checks positive quantity before decrement; production also needs an atomic database condition.
27. **What is SRP in this design?** Product data, inventory, machine context and state-specific rules each have separate responsibilities.
28. **Which principle supports adding states?** Open-Closed: state behavior can be extended with a new state subtype, though transitions still need deliberate wiring.
29. **How could change-making become realistic?** Track denominations and available coin counts, then validate a change combination before committing a sale.
30. **How would you handle duplicate requests from a client?** Add transaction IDs and idempotency checks so a retried selection cannot dispense twice.
31. **Why is a total stock counter maintained?** It allows machine-wide empty checks in O(1) without scanning all products.
32. **What are the main production risks?** Hardware/payment partial failures, concurrent requests, stale persistence and missing audit/recovery behavior.
