# ATM System

An educational Python 3 simulation of ATM sessions and in-memory banking operations. It uses concrete state objects, shared banking services, append-only transaction outcomes, idempotency keys and bounded denomination allocation. All accounts, cards and PINs are synthetic. The project does **not** connect to a bank or control cash hardware.

## 1. Project Overview

The system models one ATM terminal at a time while allowing several terminals to share a `BankService`, cash inventory and `TransactionCoordinator`. Each ATM owns an isolated session and delegates operations to its current state. The coordinator serializes financial work, checks account ownership, plans notes, commits in-memory balances and compensates simulated failures.

## 2. Problem Statement

An ATM needs to authenticate a cardholder before exposing account information or allowing financial actions. It must safely serve withdrawals and deposits while respecting account balances, available note denominations, concurrent sessions, duplicate requests and failures. A realistic design must separate the terminal session from shared banking and cash state.

## 3. Functional Requirements

- Insert/eject cards, verify PINs, count failed attempts and block after a configured threshold.
- Support balance inquiry, whole-INR withdrawal and deposit after authentication.
- Maintain an explicit session state and support cancelling a session.
- Track finite banknote inventory and allocate exact bounded denominations before dispensing.
- Track account, ATM cash and a separate deposit escrow balance.
- Maintain unique transaction IDs, idempotency-key lookup and an append-only final transaction history.
- Serialize concurrent financial mutations and restore snapshots after injected failures.
- Keep credentials out of transaction records and log output.

## 4. Non-Functional Requirements

Use integer INR units, deterministic behavior and standard-library synchronization. State and financial invariants are explicit. The in-memory coordinator offers a process-local atomic simulation only; it is not a durable ACID database, a payment-network implementation or a security-certified ATM.

## 5. Assumptions and Business Rules

- Amounts are positive integer rupees; paise/fractional units are not modeled.
- A card is synthetically registered to one account. PIN verification uses a derived PBKDF2 digest in this demo; the test PIN is never stored in a transaction.
- Three failed PIN attempts block the card by default. The card is automatically ejected and the session returns to IDLE on the blocking attempt. A successful authentication clears that card's prior failure count.
- An authentication failure below the limit keeps the card inserted in `CARD_INSERTED`; the customer may retry or eject it.
- Deposits credit the account and increase a separate deposit-box/escrow value. They do **not** become dispensable ATM notes until a later simulated cash-reconciliation/refill step (which is outside the implementation).
- A duplicate idempotency key with an identical card, account, transaction kind and amount returns the original transaction, including a prior failure. Reusing it for a different operation raises `IdempotencyConflict`.
- The coordinator creates a history record for valid, authorized financial requests, including failed insufficient-balance/cash requests. Invalid amounts and unauthorized cards are rejected before a financial transaction record is committed.
- Cancelling an authenticated session ejects the card and returns the ATM to IDLE. Financial operations are synchronous, so cancellation cannot interrupt a transaction mid-commit.

## 6. Approach and Design Thinking

### From a naive ATM to separated responsibilities

A single class with booleans such as `has_card`, `is_authenticated`, and `is_processing` can accidentally permit impossible combinations. A long conditional tree makes transition rules difficult to audit. Concrete state objects instead define which operations are legal at each stage. The ATM delegates to its current state, and state transitions happen in one session object.

### Step-by-step architecture derivation

1. Separate a **terminal session** from shared accounts and cash. Two ATMs have independent inserted-card and authentication state.
2. Add `BankService` for account/card registration and balance reads, and `AuthenticationService` for attempts and block state.
3. Model each denomination count explicitly. Plan an exact bounded note allocation without mutating inventory.
4. Add `TransactionCoordinator` as the sole financial mutation boundary. It checks ownership, takes locks in a fixed order, snapshots mutable values, applies updates and rolls back on injected/known failures.
5. Add a repository keyed by idempotency key. Identical retries return the same completed or failed result instead of debiting twice.
6. Inject services into ATM construction so behavior can be composed and tested without real credentials or providers.

### Authentication and authorization boundaries

Authentication answers “does this cardholder know the card's PIN?” Authorization answers “is this registered card allowed to operate on this account?” The ATM authenticates a card; the coordinator independently checks the registered card/account relationship before every financial operation.

### Cash allocation and chain responsibilities

`CashDispenser` creates a chain of `DenominationHandler` nodes from largest note to smallest. Each node tries bounded note counts, largest first, and passes the remaining amount to the next handler. The chain supplies a structured search path, but correctness comes from bounded backtracking across all feasible counts—not greedy selection. `plan()` is pure with respect to inventory; the coordinator changes note counts only in the commit section.

## 7. UML Class Diagram

```mermaid
classDiagram
  class ATM { +state +insert_card() +authenticate() +balance_inquiry() +withdraw() +deposit() +cancel_transaction() +eject_card() }
  class ATMState { <<abstract>> +insert_card() +authenticate() +withdraw() +deposit() +cancel() }
  class IdleState
  class CardInsertedState
  class AuthenticatedState
  class TransactionProcessingState
  ATMState <|-- IdleState
  ATMState <|-- CardInsertedState
  ATMState <|-- AuthenticatedState
  ATMState <|-- TransactionProcessingState
  ATM --> ATMState
  class BankService { +add_account() +add_card() +account_balance() }
  class Account { +account_id +balance }
  class Card { +card_id +account_id +verifies() }
  class AuthenticationService { +authenticate() +is_blocked() }
  BankService o-- Account
  BankService o-- Card
  ATM --> BankService
  ATM --> AuthenticationService
  class TransactionCoordinator { +transact() }
  class CashInventory { +snapshot() +valuation() +plan() }
  class CashDispenser { +plan() }
  class DenominationHandler { +allocate() }
  class TransactionRepository { +append_once() +history }
  class Transaction { +transaction_id +idempotency_key +status +amount }
  ATM --> TransactionCoordinator
  TransactionCoordinator --> BankService
  TransactionCoordinator --> CashInventory
  TransactionCoordinator --> CashDispenser
  TransactionCoordinator --> TransactionRepository
  CashDispenser --> DenominationHandler
  TransactionRepository o-- Transaction
```

## 8. Class-by-Class Explanation

- **`ATM`:** owns a single session, current card, state object and terminal lock. Public calls delegate to the current state.
- **`ATMState`:** abstract state-specific interface whose default methods reject invalid calls. **`IdleState`** accepts a card; **`CardInsertedState`** authenticates or ends the session; **`AuthenticatedState`** permits inquiry and transactions; **`TransactionProcessingState`** disallows overlapping/cancelled work while the synchronous coordinator runs.
- **`Account`:** synthetic account ID and integer balance. Mutations are performed only by the coordinator while the bank lock is held.
- **`Card`:** card/account IDs and a non-repr PIN digest. `create` derives a verifier; `verifies` compares digests without recording the entered PIN.
- **`BankService`:** shared account/card registry and balance read boundary, protected by an `RLock`.
- **`AuthenticationService`:** shared per-card failure counter and block list, protected by its own lock.
- **`CashInventory`:** denomination counts for notes available to dispense. Deposited cash is tracked separately by the coordinator.
- **`CashDispenser`:** builds a denomination handler chain and requests a bounded exact allocation; it never decrements notes.
- **`DenominationHandler`:** chain node that tries each feasible count for one note denomination and backtracks when the residual cannot be represented.
- **`Transaction`:** unique ID, idempotency key, card/account identity, kind, amount, final status, reason and denomination plan. It contains no PIN.
- **`TransactionRepository`:** append-once history for completed and failed authorized financial requests, indexed by key.
- **`TransactionCoordinator`:** validates the operation, deduplicates it, verifies ownership, locks shared balances and inventory, commits or compensates, then publishes a final record.
- **Enums and exceptions:** make states, kinds, statuses, injection points and domain failures explicit.

## 9. System Workflow

### Architecture

```mermaid
flowchart LR
  User --> Terminal[ATM session]
  Terminal --> Auth[AuthenticationService]
  Terminal --> Bank[BankService]
  Terminal --> Coordinator[TransactionCoordinator]
  Coordinator --> Repo[TransactionRepository]
  Coordinator --> Bank
  Coordinator --> Inventory[CashInventory]
  Coordinator --> Planner[CashDispenser / bounded handlers]
  Inventory --> Hardware[Simulated note counts]
```

### ATM state transitions

```mermaid
stateDiagram-v2
  [*] --> IDLE
  IDLE --> CARD_INSERTED: recognized, unblocked card
  CARD_INSERTED --> AUTHENTICATED: valid PIN
  CARD_INSERTED --> CARD_INSERTED: invalid PIN below limit
  CARD_INSERTED --> IDLE: attempt limit; block and eject
  CARD_INSERTED --> IDLE: cancel/eject
  AUTHENTICATED --> TRANSACTION_PROCESSING: withdraw/deposit
  TRANSACTION_PROCESSING --> AUTHENTICATED: success or rollback
  AUTHENTICATED --> IDLE: cancel/eject
```

The ATM holds its session lock while delegating, so a second operation on the same terminal waits for the first synchronous operation to return. `TRANSACTION_PROCESSING` is still an explicit state boundary and protects future asynchronous implementations.

### Authentication workflow

```mermaid
flowchart TD
  A[Insert card] --> B{Registered and unblocked?}
  B -- no --> C[Reject; remain IDLE]
  B -- yes --> D[CARD_INSERTED]
  D --> E[Submit PIN]
  E --> F{PIN valid?}
  F -- yes --> G[Clear failures; AUTHENTICATED]
  F -- no --> H[Increment failures]
  H --> I{At limit?}
  I -- no --> D
  I -- yes --> J[Block card; eject; IDLE]
```

### Withdrawal flow

```mermaid
flowchart TD
  A[Authenticated withdrawal] --> B[Validate integer amount and idempotency key]
  B --> C{Key already used?}
  C -- identical payload --> D[Return prior transaction]
  C -- conflicting payload --> E[Reject key conflict]
  C -- no --> F[Acquire coordinator, bank, inventory locks]
  F --> G[Verify card/account and balance]
  G --> H[Plan exact bounded note allocation]
  H --> I{Plan exists and funds sufficient?}
  I -- no --> J[Record FAILED; no financial mutation]
  I -- yes --> K[Snapshot; debit account]
  K --> L{Injected failure?}
  L -- yes --> M[Restore account and inventory snapshots]
  L -- no --> N[Decrement planned notes]
  N --> O[Record COMPLETED]
  M --> P[Record FAILED]
```

### Deposit flow

```mermaid
flowchart TD
  A[Authenticated deposit] --> B[Validate amount/key and idempotency]
  B --> C[Acquire transaction locks; verify ownership]
  C --> D[Snapshot account and deposit escrow]
  D --> E[Credit account]
  E --> F{Injected failure?}
  F -- yes --> G[Restore account and escrow]
  F -- no --> H[Increase separate deposit-box ledger]
  H --> I[Record COMPLETED]
  G --> J[Record FAILED]
```

### Cash allocation workflow

```mermaid
flowchart LR
  A[Amount + note snapshot] --> B[Largest denomination handler]
  B --> C[Try bounded note counts, high to low]
  C --> D[Pass residual to next handler]
  D --> E{Residual is zero at end?}
  E -- yes --> F[Return plan; inventory unchanged]
  E -- no --> G[Backtrack and try fewer notes]
  G --> C
  E -- exhausted --> H[No allocation]
```

### Successful transaction sequence

```mermaid
sequenceDiagram
  participant U as User
  participant A as ATM
  participant S as ATM State
  participant C as Coordinator
  participant B as Bank
  participant D as Dispenser
  participant I as Cash Inventory
  participant R as Audit Repository
  U->>A: insert card and PIN
  A->>S: delegate to CardInsertedState
  S-->>A: transition to AuthenticatedState
  U->>A: withdraw amount/key
  A->>S: delegate withdrawal
  S->>A: enter TransactionProcessingState
  A->>C: transact(card, amount, key)
  C->>B: lock, verify owner and balance
  C->>D: plan bounded denominations
  D-->>C: exact plan
  C->>B: debit account
  C->>I: decrement note counts
  C->>R: append final transaction
  C-->>A: COMPLETED
  A->>A: restore AuthenticatedState
```

### Failed transaction and rollback sequence

```mermaid
sequenceDiagram
  participant C as Coordinator
  participant B as Bank
  participant I as Inventory
  participant R as Repository
  C->>B: snapshot balance; debit
  C->>C: injected failure before note update
  C->>B: restore prior balance
  C->>I: restore prior note snapshot
  C->>R: append FAILED outcome
  C-->>C: return failure transaction
```

### Concurrent withdrawals

```mermaid
sequenceDiagram
  participant T1 as ATM Session 1
  participant T2 as ATM Session 2
  participant L as Coordinator lock
  participant B as Shared Bank
  participant I as Shared Cash
  T1->>L: acquire
  T2->>L: wait
  T1->>B: verify and debit under lock
  T1->>I: update inventory
  T1->>L: release
  T2->>L: acquire
  T2->>B: observe committed balance
  T2->>T2: succeed or fail funds check
  T2->>L: release
```

## 10. Implementation and Method-by-Method Explanation

- `Card.create` validates a synthetic four-digit PIN and stores a PBKDF2-derived digest; `Card.verifies` derives again and uses constant-time digest comparison.
- `BankService.add_account/add_card` validate unique IDs and registered ownership; `get_card` and `account_balance` provide synchronized reads.
- `AuthenticationService.authenticate` checks the block list, clears failures on success, increments on failure and blocks at the maximum.
- `CashInventory._validate_notes` verifies positive integer denominations and nonnegative integer counts. `snapshot` and `valuation` return locked observations. `plan` delegates to a side-effect-free dispenser.
- `CashDispenser.plan` sorts denominations and builds a linked chain of handlers. `DenominationHandler.allocate` enumerates each allowed count from maximum to zero and recursively handles the residual amount.
- `TransactionRepository.by_key/append_once/history` look up, publish a final transaction exactly once and return an immutable tuple snapshot.
- `TransactionCoordinator.transact` validates amount/key; checks idempotency; verifies card ownership; locks coordinator, bank then inventory; checks funds; plans cash; snapshots balances; mutates both sides; restores snapshots on failure; and appends the final result.
- State classes implement allowed operations. The base rejects them by default. Idle inserts, CardInserted authenticates or ends a session, Authenticated permits financial actions, and Processing rejects overlap/cancellation.
- ATM public methods acquire the session lock and delegate. `_process` temporarily changes state and restores AUTHENTICATED in `finally`; `_end_session` clears card and resets IDLE; `_authenticate` ends the session on block.

## 11. Detailed Dry Runs

Money is INR integer units. Assume `CashInventory({2000: 3, 500: 8, 200: 10, 100: 20})` unless a scenario states otherwise. A transaction record is appended after success or a handled financial failure, not while PROCESSING.

### Scenario 1: successful withdrawal of INR 2,500

1. Start with account A1 at INR 10,000; insert registered card C1. State: IDLE → CARD_INSERTED.
2. Submit PIN. Authentication succeeds, the failure count is cleared, and state becomes AUTHENTICATED.
3. Request INR 2,500 with key `w-2500`. ATM delegates to the authenticated state; it transitions to TRANSACTION_PROCESSING.
4. Coordinator locks its transaction gate, bank registry/balance and cash inventory in that order. It verifies C1 owns A1 and checks balance ≥ 2,500.
5. Bounded denomination planning finds `{2000: 1, 500: 1}` (other denominations have zero counts). Planning has not yet changed inventory.
6. Coordinator snapshots balance and notes, debits account to INR 7,500, then decrements one INR 2,000 note and one INR 500 note. The total cash value falls exactly INR 2,500.
7. Transaction becomes COMPLETED with unique transaction ID, key, plan and amount; repository appends it. ATM returns to AUTHENTICATED. Final balance: INR 7,500.

### Scenario 2: incorrect PIN and blocking

1. Insert C1 → CARD_INSERTED. First wrong PIN increments failures to 1; authentication returns false and state remains CARD_INSERTED.
2. Second wrong PIN increments to 2; card remains inserted for a retry or explicit ejection.
3. Third wrong PIN reaches the configured maximum of 3. Authentication marks C1 blocked, ATM clears the session/card and returns IDLE.
4. Further insertion of C1 is rejected before a session begins. No PIN is included in transaction history or print output.

### Scenario 3: insufficient account funds

With A1 balance INR 10,000, request INR 12,000. Ownership is checked; the balance check fails before any debit or inventory update. A FAILED audit record is appended with reason `InsufficientFunds`. Balance remains INR 10,000 and every denomination count is unchanged.

### Scenario 4: insufficient ATM cash / no exact allocation

With sufficient account funds but notes `{500: 1}`, request INR 1,000. The bounded planner cannot make INR 1,000 from one INR 500 note, so coordinator appends FAILED `CashUnavailable`. Account and inventory are untouched. The available note value could also be below the request; both cases fail the same exact-allocation check.

### Scenario 5: greedy failure versus bounded allocation

Inventory: INR 500 × 1 and INR 200 × 3. Request INR 600. Greedy largest-first takes the sole 500 note and leaves 100, which cannot be made from the remaining 200 notes. Backtracking tries 500, finds the residual unsatisfiable, returns to the 500 handler and tries zero; it then selects three 200 notes. Plan `{500: 0, 200: 3}` totals INR 600. Only after the plan succeeds does commit decrement the inventory.

### Scenario 6: concurrent INR 800 withdrawals against INR 1,000

Two independently authenticated ATM sessions share A1 and the same coordinator. A barrier releases both worker threads together. One acquires the coordinator lock, verifies INR 1,000, commits an INR 800 debit and matching notes, and releases. The second then sees INR 200 and records insufficient funds. Exactly one succeeds; final balance is INR 200 and total dispensed-note value decreases by INR 800. Which thread wins is lock-scheduling dependent; the invariant and success count are deterministic.

### Scenario 7: injected failure between account and cash update

For a valid INR 1,000 withdrawal, coordinator snapshots account and inventory, debits account, then `AFTER_ACCOUNT_UPDATE` raises `SimulatedFailure` before notes change. The exception path restores the original balance, restores note counts from the snapshot, sets FAILED and appends the final outcome. No financial side has a net change. This is in-memory compensation, not recovery of physical notes.

### Scenario 8: duplicate transaction

First withdrawal uses key `daily-001` and commits. A repeated call with the same card, account, kind and amount returns the same Transaction object and does not debit or dispense again. Reusing `daily-001` for a different amount raises `IdempotencyConflict`.

### Scenario 9: successful deposit

Deposit INR 1,200. Coordinator verifies ownership, credits account from INR 10,000 to INR 11,200 and adds INR 1,200 to the deposit-box escrow value. The ATM's dispensable note counts do not change. A COMPLETED deposit record is appended.

### Scenario 10: cancel and eject

After card insertion or authentication, `cancel_transaction()` ends the session: card reference is cleared and state returns to IDLE. `eject_card()` returns the card object and does the same. A later balance request is rejected until another card is inserted and authenticated. A synchronous transaction already running is not interruptible; cancellation during that state is explicitly invalid.

## 12. OOP Principles

- **Encapsulation:** ATM state, auth failure counts, inventory notes and transaction coordination have controlled mutation methods; bank mutation is centralized in the coordinator.
- **Abstraction:** terminal clients see operations like `withdraw` and `balance_inquiry`, not lock/snapshot details.
- **Composition:** ATM receives services; coordinator composes inventory, dispenser and repository; dispenser composes denomination handlers.
- **Inheritance and runtime polymorphism:** concrete states override legal operations and are invoked through the `ATMState` interface.
- **Polymorphism:** same `withdraw` call is permitted in authenticated state and rejected by other states without an ATM conditional tree.

## 13. SOLID Principles

- **Single Responsibility:** ATM manages a session; authentication counts PIN failures; BankService owns registry; CashDispenser plans notes; coordinator commits financial operations.
- **Open/Closed:** add another transaction policy or dispenser implementation behind the current seam without putting banking rules into ATM states.
- **Liskov Substitution:** each concrete ATM state respects the base state contract, allowing ATM delegation to remain uniform.
- **Interface Segregation:** state operations are small; specialized payment or hardware interfaces can be introduced when actually needed.
- **Dependency Inversion:** ATM is constructed with bank, authentication and transaction services, rather than creating global dependencies internally.

## 14. Design Patterns

### State

Each concrete state defines valid operations. State changes are explicit and runtime-polymorphic. This avoids inconsistent combinations of boolean flags. The processing state is short-lived because transaction calls are synchronous; it provides a future-safe seam if processing later becomes asynchronous.

### Chain of Responsibility and bounded allocation

Handlers process denominations in descending order and pass a residual to the next handler. Unlike classic “first handler that can satisfy the request” chains, each handler must explore multiple bounded counts. A naive greedy chain can fail on the INR 600 example, so bounded backtracking is required. Chain of Responsibility provides composition/order; it does **not** by itself guarantee the allocation is correct.

### Strategy and dependency injection

Cash allocation is behind `CashDispenser.plan`, so another exact planner (for example bounded dynamic programming) can be injected later. Current ATM injects a concrete dispenser through the coordinator. Bank, auth and coordinator dependencies are supplied through constructors for testability.

### Transaction coordination patterns

The coordinator uses pessimistic locking for shared account and cash state. Idempotency behaves like a request-deduplication key. Snapshot restoration is an in-memory rollback/compensation mechanism. This is not database ACID, two-phase commit, or a distributed Saga.

## 15. Algorithms, Mathematical Analysis and Complexity

### Balance and cash invariants

- Successful withdrawal amount `W`: `balance_after = balance_before - W` and `Σ denomination × dispensed_count = W`.
- Successful deposit amount `D`: `balance_after = balance_before + D`; deposit escrow changes by `+D`; dispensable inventory is unchanged.
- Failed operation: `balance_after = balance_before`, every denomination count is unchanged, and deposit escrow is unchanged.
- For each denomination `d`, `0 ≤ inventory_after[d] ≤ inventory_before[d]` after withdrawal; no note count becomes negative.
- Inventory valuation is `V = Σ_d d × count[d]`. Successful cash dispense changes `V_after = V_before - W`.

### Bounded denomination allocation

For denominations `d₁…dₖ`, note limits `cᵢ`, and amount `A`, find integers `xᵢ` such that `0 ≤ xᵢ ≤ cᵢ` and `Σ dᵢxᵢ = A`. The implemented DFS tries `xᵢ` from `min(cᵢ, floor(remaining/dᵢ))` down to zero; a branch succeeds only when the residual is exactly zero at the final denomination.

Let `cᵢ' = min(cᵢ, floor(A/dᵢ))`. The worst-case search visits at most `Πᵢ(cᵢ' + 1)` combinations and uses O(k) recursion/plan space, excluding the returned O(k) map. Pruning by remaining value and descending denomination order improves typical cases but does not change the exponential worst case. Python recursion depth is O(k); this is intended for a small number of note types.

### Greedy and dynamic programming alternatives

Greedy uses O(k) choices but is correct only under suitable denomination systems and unlimited availability; bounded stock makes it fail even for common denominations. Bounded dynamic programming can track reachable sums up to A and store predecessor/count decisions, typically O(kA) time and O(A) space with a bounded-count optimization; direct note expansion is O(A Σcᵢ) in the simple form. DP can be preferable for many denominations/stock combinations and moderate amounts; backtracking is compact and practical for the small configured cash set here.

### Other operation complexity

| Operation | Complexity | Notes |
|---|---:|---|
| Card/account lookup | O(1) average | Dictionary lookup under service lock. |
| PIN verify | O(iterations) | PBKDF2 with fixed demo iteration count; not a production PIN verifier. |
| Balance inquiry | O(1) | Read under bank registry lock. |
| Idempotency lookup/append | O(1) average | Keyed dictionary plus append-only list. |
| Inventory value/snapshot | O(k) | k distinct denominations. |
| Withdrawal planning | O(Π(cᵢ' + 1)) worst case | Bounded DFS as above. |
| Transaction commit | O(k) plus planner | Snapshot and update each denomination under locks. |
| Storage | O(Ac + C + k + T) | Accounts, cards, denominations and retained transaction history. |

## 16. Error Handling and Edge Cases

Unknown/blocked cards, bad PINs, invalid amounts, unknown accounts, ownership mismatch, insufficient funds, unavailable cash, impossible denomination combinations, conflicting idempotency keys and invalid state calls are distinct errors or failed transaction reasons. A business failure creates a final FAILED record and leaves balances untouched. Invalid authentication or pre-transaction authorization does not expose the PIN or mutate finances. Internal unexpected exceptions should be surfaced during development; production code would need durable error handling and reconciliation.

## 17. Repository Structure

```text
atm-system/
├── README.md
├── atm.py
├── main.py
└── tests/
    └── test_atm.py
```

## 18. How to Run

From this directory:

```bash
python main.py
python -m unittest discover -s tests -v
```

The example uses a synthetic card and account, performs authentication and one withdrawal, prints the denomination plan and final balance, then ejects the card. It never emits the PIN.

## 19. Testing

The deterministic `unittest` suite covers initial and invalid state operations, card validation, successful/failed authentication and blocking, balance inquiry, ownership, exact and impossible note plans, greedy counterexample, successful and failed withdrawals/deposits, rollback, duplicate/conflicting keys, session isolation, cancellation/ejection, append-only final history, PIN redaction, shared cash inventory and actual concurrent threads synchronized with barriers. No arbitrary sleeps are used.

## 20. Example Input and Output

```python
bank = BankService()
bank.add_account(Account("A1", 10_000))
card = Card.create("C1", "A1", "1234")
bank.add_card(card)
cash = CashInventory({500: 4, 200: 10, 100: 20})
coordinator = TransactionCoordinator(bank, cash)
atm = ATM(bank, AuthenticationService(), coordinator)
atm.insert_card("C1")
atm.authenticate("1234")
transaction = atm.withdraw(800, "request-001")
print(transaction.status)  # TransactionStatus.COMPLETED
```

## 21. Concurrency, Consistency and Limitations

### Shared state and lock order

The coordinator uses pessimistic serialization. The lock order is coordinator lock → BankService registry/balance lock → CashInventory lock → TransactionRepository lock. Authentication uses an independent lock. A component never calls back upward into the coordinator while holding a lower-level lock. ATM session locks are held around state delegation; the coordinator does not call into ATM, avoiding reverse lock acquisition. This order prevents the lock cycle in the implemented code paths.

Coordinator serialization prevents double spending and over-dispensing across ATM sessions sharing that coordinator. BankService and CashInventory locks also protect reads and mutations that use their public APIs. Multiple independent coordinators sharing the same services are **not** a supported topology: they could each serialize separately and violate cross-resource atomicity. Construct one coordinator per shared in-memory bank/cash domain.

### Isolation terminology

The global coordinator lock resembles coarse-grained pessimistic serial execution: financial operations observe one-at-a-time state. Optimistic concurrency would read versions and commit only if versions are unchanged, retrying conflicts; it can increase throughput but needs version checks across both account and inventory. The in-memory locks do not implement database isolation levels such as READ COMMITTED or SERIALIZABLE in a durable database.

### What the rollback guarantees

The coordinator snapshots the account amount, all note counts and deposit escrow while holding their locks. If a supported or injected failure occurs, it restores those snapshots before publishing a FAILED record. Thus an in-memory simulated operation has all-or-nothing balance/inventory effects in this single-process, single-coordinator model. The history is append-only at the final outcome boundary, not a durable write-ahead log.

It cannot pull banknotes back after a real dispenser has physically released them. A hardware dispense error requires device sensors, escrow/retract capability, durable command IDs, bank authorization reversal/compensation and financial reconciliation. The simulation's inventory decrement rollback only restores Python values; it does not prove a physical cash reversal.

## 22. Security and Production Architecture

### Implemented demo security boundaries

Authentication gates balance and financial operations; the coordinator verifies card/account ownership again; attempt limits block cards; sessions end on cancellation, ejection or block; inputs are validated; audit records contain card/account IDs and transaction details but no PIN. These are teaching controls only. Fixed synthetic credentials, local state and a demo hash do not make a secure banking system.

### Production security and banking components

- **ATM terminal:** tamper-resistant device, secure boot, encrypted communications, authenticated commands and certified cash-dispenser/sensor integration.
- **PIN security:** secure PIN entry device and hardware security module (HSM) for PIN translation/verification; never log or store clear PIN. The demo PBKDF2 scheme is not equivalent to payment PIN handling.
- **Network and card:** mutually authenticated TLS, EMV chip processing, tokenization, key rotation and strict separation of card data from application logs.
- **Bank servers/core banking:** authenticated API gateway, authorization service, account ledger and payment-network adapters. PostgreSQL transactions and row-level/account locking can durably coordinate account updates; inventory still requires separate device state.
- **Durability/idempotency:** write-ahead transaction records, unique idempotency constraints, outbox/command status and replay-safe APIs.
- **Physical cash:** send a dispense command with unique ID; consume sensor acknowledgements for presented/retracted notes; reconcile requested, counted and actually delivered values. Reverse/compensate the account authorization according to bank policy if delivery differs.
- **Distributed coordination:** two-phase commit is rarely appropriate across a bank database and physical ATM. A Saga-like workflow may authorize, command dispense, finalize or compensate, with durable state and manual reconciliation paths.
- **Fraud and reliability:** velocity checks, anomaly/fraud detection, rate limits, alerting, secure audit trails, health monitoring, observability, redundant networks, safe device state and disaster recovery.
- **Compliance:** production systems need payment and privacy controls such as PCI DSS scope management and jurisdiction-specific banking rules. This project claims no regulatory compliance.

### Clearly unimplemented production features

There is no real bank connection, durable database, network protocol, physical card reader, EMV flow, secure PIN pad/HSM, TLS, tokenization, cash sensor, ATM hardware recovery, fraud model, distributed lock, transaction isolation level, two-phase commit, Saga engine or production-grade audit retention. Those are design directions, not working features here.

## 23. Interview Questions and Answers

### Beginner

1. **What are the main ATM components?** Terminal/session, card/authentication, bank/account services, cash inventory/dispenser, transaction coordinator and audit repository.
2. **Why is ATM state explicit?** It makes legal operations and transitions testable and prevents invalid combinations of booleans.
3. **What is authentication?** Verifying identity/knowledge, here checking a card's PIN verifier.
4. **What is authorization?** Checking the authenticated identity may access the requested account; coordinator verifies registered ownership.
5. **Why are PINs absent from transactions?** Audit history must not expose authentication secrets.
6. **What happens after a wrong PIN?** Failures increment; below the limit card remains inserted; at the limit it is blocked and ejected.
7. **Why use integer INR?** Integer rupees avoid floating point rounding; a paise-aware system could use integer paise or Decimal.
8. **What is a session?** Per-terminal temporary card/authentication state, isolated from other ATMs.
9. **What does a withdrawal transaction contain?** Unique transaction ID, idempotency key, account/card IDs, amount, kind, status and note plan.
10. **Why is ATM cash tracked by denomination?** The machine must make the exact amount from finite note counts, not just total cash value.

### OOP, state and algorithm questions

11. **How does the State pattern work here?** ATM delegates each operation to an object representing its current state; that object performs or rejects the behavior.
12. **Why concrete states instead of an enum with conditionals?** State-specific methods provide runtime polymorphism and centralize each state's allowed operations.
13. **Why keep an enum state name too?** It provides a simple observable state for clients/tests while behavior stays in the state object.
14. **What is Chain of Responsibility in the dispenser?** Ordered denomination handlers pass remaining amount and allocation search to the next handler.
15. **Does the chain make greedy allocation correct?** No. The handlers must backtrack over bounded choices; ordering alone cannot ensure a solution is found.
16. **Give a greedy counterexample.** One 500 and three 200 notes for amount 600: taking 500 leaves impossible 100, while 3×200 works.
17. **How does bounded backtracking work?** Try each denomination count from available maximum down to zero, recurse on remainder and restore choices when a branch fails.
18. **What is bounded coin change?** Find a target sum with a limited count of each coin/note denomination.
19. **What is the planner's worst-case time?** O(Π(cᵢ'+1)) combinations, where `cᵢ'` is the usable count bound for denomination i.
20. **Why not always use dynamic programming?** DP's O(kA) state space depends on target amount; for few denominations and modest stock, backtracking is simpler.
21. **What is Strategy useful for?** Swapping allocation algorithms behind a stable dispenser interface, such as DFS versus bounded DP.
22. **What is dependency injection?** Supplying BankService, authentication and coordinator to ATM instead of constructing hidden globals.
23. **How does composition appear?** ATM has services/state; coordinator has dispenser, cash inventory and repository.
24. **Why is processing a separate state if synchronous?** It defines a clear transaction boundary and prevents overlap if implementation later becomes asynchronous.
25. **What if the card is ejected after a failed PIN?** Ejection clears terminal session; failure count remains shared until success or block policy changes it.

### Financial consistency and concurrency

26. **What is idempotency?** Repeating the same key/payload returns the same result without applying the financial effect twice.
27. **What if a key is reused for another amount?** Reject with `IdempotencyConflict`; silently returning an unrelated result would be unsafe.
28. **What is double spending?** Concurrent withdrawals both using a stale balance; serializing shared mutations prevents both spending the same funds.
29. **What is a lost update?** A write overwrites another concurrent write based on an old read; locks or version checks prevent it.
30. **What locks protect transactions?** Coordinator serialization plus bank and inventory locks, acquired in fixed coordinator→bank→inventory order.
31. **How is deadlock prevented?** No reverse nested lock acquisition, and lower-level services never call back to coordinator while holding their locks.
32. **What is pessimistic locking?** Lock shared data before validation/update so competing transactions wait; this project uses that approach.
33. **What is optimistic concurrency?** Read versions without exclusive locks, then validate versions at commit and retry if another writer changed state.
34. **Does this implement serializable database isolation?** No. It serializes operations within one coordinator process using locks; there is no database.
35. **How are failed simulated commits restored?** Snapshot account, note counts and deposit ledger, then restore them before recording FAILED.
36. **What is compensation versus rollback?** Rollback restores an uncommitted local state; compensation is a later corrective action when an external effect cannot be reversed.
37. **Why is the history append-only?** Final outcomes are appended once and retained for audit/idempotency; no transaction row is deleted.
38. **What if an operation fails before account validation?** No financial mutation occurs; invalid/auth failures are rejected before a financial audit record, while business failures receive FAILED records.
39. **Can a real banknote dispense be rolled back?** No. Physical notes require sensors, retract/escrow logic and bank-side compensation/reconciliation.
40. **Why not treat deposited notes as cash available?** The simulation keeps deposit escrow separate until counted/reconciled; unverified cash should not be promised for immediate dispense.

### Security, distributed systems and what-if follow-ups

41. **Why is demo PBKDF2 not production PIN protection?** Real payment PINs use regulated secure devices and HSM-backed key workflows; local salted hashes alone do not meet that model.
42. **What does EMV add?** Chip-card authentication and transaction cryptograms in supported card flows; it is not implemented here.
43. **Why TLS?** Protects data in transit and authenticates endpoints, but does not replace terminal, PIN or transaction controls.
44. **What is tokenization?** Replacing sensitive card data with scoped tokens to reduce exposure; the simulation uses synthetic card IDs only.
45. **What is PCI DSS?** A payment-card data security standard; this educational code makes no compliance claim.
46. **How would a PostgreSQL version protect balance?** Use a durable transaction, idempotency unique constraint, row lock/version check and atomic ledger entries.
47. **What is two-phase commit?** A distributed protocol with prepare and commit phases; coordinating a database and physical cash device this way is complex and often unsuitable.
48. **How might a Saga help?** Persist steps and compensating actions for an authorization→dispense→finalize workflow when one atomic database transaction cannot cover hardware.
49. **What if the network fails after cash dispenses but before acknowledgement?** Reconcile durable command ID with device sensors and bank ledger; do not blindly retry a non-idempotent dispense.
50. **How do you detect fraud?** Combine transaction velocity, device/account patterns, anomaly rules/models, alert review and controlled step-up authentication.
51. **How would you monitor reliability?** Track authorization/dispense outcomes, latency, device health, cash variance, retry/reconciliation queues and alert rates without logging secrets.
52. **What if inventory is shared by two coordinators?** Current guarantees no longer hold; enforce a single coordinator or move atomic reservation to a shared durable lock/transaction service.
53. **Why maintain a separate ATM session per terminal?** Card authentication state must not leak between users or terminals even though balances are shared.
54. **How would you make history durable?** Write transaction intent/outcome to a database log atomically with balance changes and use an outbox/idempotency record for downstream work.
55. **Why not claim ACID?** The process has in-memory snapshots and locks but no durable commit, crash recovery, independent database isolation or physical cash atomicity.

