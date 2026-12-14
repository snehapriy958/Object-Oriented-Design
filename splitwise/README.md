# Splitwise Expense Sharing System

A Python 3 educational expense-sharing model with group-isolated net balances, configurable split strategies, partial settlements and heap-based debt recommendations. Every monetary amount in the API is an integer **minor unit**: for INR, ₹1.00 is `100` paise. No financial calculation uses `float`.

## 1. Project Overview

The project separates people and groups from financial operations. `ExpenseService` validates and records immutable expense details through injected splitting strategies. `BalanceSheet` tracks per-group net balances. `SettlementService` records payments, while `DebtSimplifier` proposes a set of net transfers without rewriting expense history. A shared in-memory lock protects financial operations.

## 2. Problem Statement

When people share bills, one person often pays while several people owe their allocated shares. Repeated expenses create many pairwise obligations, and participants need a clear, conserved balance, accurate payment history and a practical way to settle. The system must support several split rules and concurrent submissions without losing or duplicating obligations.

## 3. Functional Requirements

- Register users, create groups and manage group membership.
- Record group and individual expenses with payer, participants, description, category and unique ID.
- Split by equal amounts, exact minor-unit shares, Decimal percentages or integer weights.
- Track net balances by group and across groups, plus a net pairwise debtor/creditor view.
- Record partial and full settlements and prevent payment beyond current net obligation.
- Generate greedy, heap-based settlement recommendations without applying them automatically.
- Record append-only expense, settlement and transaction histories.
- Make expense/settlement requests idempotent and coordinate atomic in-memory financial updates.

## 4. Non-Functional Requirements

Amounts are exact integer minor units. Results and rounding are deterministic for a given participant order. Operations use only the standard library and can be tested without external services. The concurrency and rollback guarantees are process-local and do not claim database durability or regulatory compliance.

## 5. Assumptions and Business Rules

- All API monetary values are positive integer minor units; for INR, divide by 100 for rupees. Boolean values are rejected even though Python treats `bool` as an integer subtype.
- Every expense participant and payer must be registered. In a group expense they must all be current group members. An individual expense uses `group_id=None`.
- Participants are unique and ordered. Equal split remainders go to earlier participants in that supplied order. Percentage/share remainders use largest fractional remainder, with participant order breaking ties.
- Percentage values accept `Decimal`, integer or decimal string; binary floats are rejected. Percentages must sum exactly to 100. Share weights are positive integers. Exact shares are non-negative integer minor units summing exactly to the total.
- Positive net balance means the participant should receive money; negative means the participant owes. For a group, every expense and settlement adds equal and opposite changes, so net balances sum to zero.
- Pairwise balances are a **netted exposure view** derived deterministically from the group's debtors and creditors. Original expense shares remain in immutable expense records; the pairwise view does not claim to reproduce each gross historical IOU.
- A member can be removed only when their net balance in that group is zero. Removal leaves historical expenses and settlements untouched. A user can still appear in those old records as a participant.
- Idempotency keys are globally unique across expense and settlement operations in the shared transaction repository. The signature includes operation kind and normalized payload/allocation. Identical replay returns the original entity; conflicting reuse fails. An injected failure is retained for that key; a client must use a new key for a new attempt after investigating the failure.
- Debt simplification returns recommendations only. It neither creates settlements nor modifies balance sheets or expense history until `SettlementService.record` is explicitly called.

## 6. Approach and Design Thinking

### From naive implementation to explicit financial model

A naive implementation might store a list of “Alice owes Bob” strings and update those strings directly. It quickly creates duplicate reverse debts, loses track of why money is owed and becomes difficult to update atomically. A single class with `if split_type == ...` also grows with every new split policy.

The implementation instead stores immutable expenses and settlement records, calculates exact allocations through independent strategies and maintains signed net balances per group. Pairwise exposure and debt simplification are views derived from those net balances. A transaction repository holds final outcomes and idempotency signatures.

### Architecture derivation

1. Model `User`, `Group`, `Expense`, `Split`, `Balance`, `Settlement` and `Transaction` as separate domain entities/value objects.
2. Put registration and membership in repositories/services, not the balance algorithm.
3. Define one `SplitStrategy` contract and separate equal/exact/percentage/share algorithms.
4. Store exact shares in each immutable expense, then post balanced net deltas.
5. Let settlement reduce the debtor's negative position and creditor's positive position by the same amount.
6. Generate simplified transfers using max-debtor and max-creditor heaps, without modifying financial state.
7. Use one shared domain `RLock` across group membership checks, expense posting and settlement posting; snapshot balance state before the simulated transaction update.

### Strategy pattern

```mermaid
classDiagram
  class SplitStrategy { <<interface>> +split(amount, participants, details) }
  class EqualSplitStrategy
  class ExactSplitStrategy
  class PercentageSplitStrategy
  class ShareSplitStrategy
  SplitStrategy <|.. EqualSplitStrategy
  SplitStrategy <|.. ExactSplitStrategy
  SplitStrategy <|.. PercentageSplitStrategy
  SplitStrategy <|.. ShareSplitStrategy
  ExpenseService --> SplitStrategy
```

An additional policy can be registered with `ExpenseService.add_strategy`; expense validation and posting remain unchanged.

## 7. UML Class Diagram

```mermaid
classDiagram
  class User { +user_id +name }
  class Group { +group_id +name +member_ids }
  class UserRepository { +add() +get() }
  class GroupRepository { +add() +get() }
  class UserService { +register() }
  class GroupService { +create_group() +add_member() +remove_member() }
  class Expense { +expense_id +payer_id +amount_minor +splits +signature() }
  class Split { +user_id +amount_minor }
  class ExpenseService { +create_expense() +add_strategy() }
  class ExpenseRepository { +append() +get() +history }
  class SplitStrategy { <<interface>> +split() }
  class BalanceSheet { +net_balance() +group_balances() +pairwise_balances() +post_expense() +post_settlement() }
  class Settlement { +settlement_id +payer_id +payee_id +amount_minor }
  class SettlementService { +record() }
  class SettlementRepository { +append() +history }
  class DebtSimplifier { +recommendations() }
  class Transaction { +transaction_id +idempotency_key +status }
  class TransactionRepository { +get_by_key() +append() +history }
  UserService --> UserRepository
  GroupService --> GroupRepository
  GroupService --> UserRepository
  Group "1" o-- "*" User
  ExpenseService --> ExpenseRepository
  ExpenseService --> BalanceSheet
  ExpenseService --> TransactionRepository
  ExpenseService --> SplitStrategy
  Expense "1" o-- "*" Split
  SettlementService --> BalanceSheet
  SettlementService --> TransactionRepository
  SettlementService --> SettlementRepository
  DebtSimplifier --> BalanceSheet
  TransactionRepository o-- Transaction
```

## 8. Class-by-Class Explanation

- **`User` / `UserRepository` / `UserService`:** represent and register unique user IDs; repository lookup raises `NotFoundError`.
- **`Group` / `GroupRepository` / `GroupService`:** hold membership and validate registration. Removal is refused while a member has a nonzero outstanding group balance.
- **`Split` / `SplitType` / `SplitStrategy`:** express immutable share amounts and the polymorphic split contract.
- **`EqualSplitStrategy`:** uses quotient/remainder and participant order for exact minor-unit allocation.
- **`ExactSplitStrategy`:** accepts an exact participant-to-minor-unit map and validates its sum.
- **`PercentageSplitStrategy`:** parses exact Decimal percentages, validates 100% total and allocates fractional paise by largest remainder.
- **`ShareSplitStrategy`:** uses positive integer weights and the same deterministic largest-remainder apportionment.
- **`Expense`:** immutable historical record of payer, participants, split rule, description/category and original shares.
- **`ExpenseRepository`:** append-only records indexed by expense ID.
- **`BalanceSheet`:** stores net balances by group and user; a positive amount is receivable. It produces snapshots, pairwise net exposures and conservation checks.
- **`Settlement`:** immutable actual transfer record. **`SettlementRepository`** stores settlement history.
- **`SettlementService`:** verifies debtor/creditor positions and prevents over-settlement before posting equal-and-opposite balance changes.
- **`SettlementRecommendation`:** proposed payment only; it is not a financial mutation.
- **`DebtSimplifier`:** uses max-heaps (encoded in Python's min-heap) to greedily match largest debtors and creditors.
- **`Transaction`:** final outcome record with unique ID, key, operation, payload signature, entity ID and status.
- **`TransactionRepository`:** append-only operation history and global idempotency-key index.
- **Domain errors and enums:** distinguish validation, lookup, idempotency and simulated atomic-operation failures.

## 9. System Workflow

### System architecture

```mermaid
flowchart LR
  Client --> UserService
  Client --> GroupService
  Client --> ExpenseService
  Client --> SettlementService
  ExpenseService --> Strategy[Injected SplitStrategy]
  ExpenseService --> ExpenseRepo[ExpenseRepository]
  ExpenseService --> Ledger[BalanceSheet]
  SettlementService --> Ledger
  SettlementService --> SettlementRepo[SettlementRepository]
  DebtSimplifier --> Ledger
  ExpenseService --> TxRepo[TransactionRepository]
  SettlementService --> TxRepo
```

### Expense creation and balance update

```mermaid
flowchart TD
  A[Request expense] --> B[Validate key, amount, users and group membership]
  B --> C[Select SplitStrategy]
  C --> D[Calculate exact shares]
  D --> E{Shares sum to total?}
  E -- no --> F[Reject before mutation]
  E -- yes --> G{Idempotency key exists?}
  G -- same signature --> H[Return existing expense]
  G -- conflict --> I[Reject key reuse]
  G -- new --> J[Snapshot group net balances]
  J --> K[Post payer credit and participant debits]
  K --> L{Injected failure?}
  L -- yes --> M[Restore balance snapshot; append FAILED]
  L -- no --> N[Append expense and COMPLETED transaction]
```

### Debt graph before and after netting

Before netting, historical expense obligations can form:

```mermaid
graph LR
  Alice -->|INR 500| Bob
  Bob -->|INR 500| Charlie
```

The intermediate Bob's net is zero. Net exposure is represented as:

```mermaid
graph LR
  Alice -->|recommended INR 500| Charlie
```

No expense record is rewritten; this graph is a settlement recommendation derived from net positions.

### Heap-based simplification workflow

```mermaid
flowchart TD
  A[Read group net balances] --> B[Push debtors by descending debt magnitude]
  A --> C[Push creditors by descending credit magnitude]
  B --> D[Pop largest debtor]
  C --> E[Pop largest creditor]
  D --> F[Recommend min(debt, credit)]
  E --> F
  F --> G{Remaining balance?}
  G -- debtor remains --> B
  G -- creditor remains --> C
  G -- neither --> H[Continue until heaps empty]
```

### Settlement sequence

```mermaid
sequenceDiagram
  participant U as User
  participant S as SettlementService
  participant L as BalanceSheet
  participant T as TransactionRepository
  U->>S: record(debtor, creditor, amount, key)
  S->>S: validate key, group, users and amount
  S->>L: read current net positions under shared lock
  S->>S: reject if direction or amount is invalid
  S->>L: snapshot, apply equal/opposite changes
  S->>T: append final settlement transaction
  S-->>U: Settlement record
```

### Concurrent expense creation

```mermaid
sequenceDiagram
  participant A as Thread A
  participant B as Thread B
  participant M as Shared domain mutex
  participant L as BalanceSheet
  A->>M: acquire
  B->>M: wait
  A->>A: validate and calculate shares
  A->>L: snapshot and post net deltas
  A->>M: release
  B->>M: acquire
  B->>L: read latest balances and post
  B->>M: release
```

### Transaction rollback

```mermaid
flowchart LR
  A[Snapshot all group balances] --> B[Apply expense/settlement deltas]
  B --> C{Failure injected?}
  C -- no --> D[Append entity and COMPLETED transaction]
  C -- yes --> E[Restore snapshot]
  E --> F[Append FAILED transaction only]
```

## 10. Implementation and Method-by-Method Explanation

- `UserRepository.add/get/users` protect user storage and reject duplicates or unknown IDs. `UserService.register` normalizes strings and constructs a validated User.
- `GroupService.create_group` validates ID/name, unique known members and saves a group. `add_member` validates registration and duplicates. `remove_member` requires membership and zero net group balance.
- Each split strategy implements `split(amount_minor, participants, details)`. `_validate_split_input` checks positive integer amount and unique nonempty participants. `_largest_remainder` floors exact integer quotients, sorts leftover fractions descending and uses participant order for ties.
- `Expense.signature` defines idempotency identity from group, payer, amount, description, category, split type, participant ordering and resulting share allocation.
- `ExpenseService.add_strategy` adds/replaces a policy. `create_expense` validates all inputs and membership, computes shares before mutation, resolves idempotency, snapshots balances, applies equal-and-opposite deltas, restores on injected failure, and appends final history.
- `BalanceSheet.net_balance/group_balances/individual_balance` query one group, a group snapshot, or a user's sum across groups. `post_expense` credits payer by total and debits each participant by share. `post_settlement` credits the debtor and debits the creditor by payment amount. `pairwise_balances` matches net debtor/creditor lists deterministically. `assert_conserved` checks a group sum is zero.
- `SettlementService.record` validates both users/group membership, confirms payer is a debtor and payee a creditor, caps amount at both outstanding magnitudes, applies/rolls back, then appends settlement and transaction records.
- `DebtSimplifier.recommendations` loads net positions, heapifies largest debtors and creditors, repeatedly suggests the smaller outstanding amount and requeues any remainder. It never calls a mutating BalanceSheet method.
- `TransactionRepository.get_by_key/append/history` performs keyed idempotency lookup and returns a stable tuple history snapshot.

## 11. Detailed Dry Runs

Notation below displays rupees for readability; implementation values are paise (`₹1 = 100 minor units`). Positive net means receive; negative means owe. Pairwise debt edges are derived net exposure.

### Scenario 1: equal ₹900 expense

1. Alice creates a group expense for ₹900, paid by Alice, participants Alice/Bob/Charlie, equal split.
2. ₹900 = 90,000 paise. The strategy calculates base 30,000 paise each, no remainder.
3. Expense history stores payer Alice and original shares of ₹300 each. Ledger posts Alice `+90,000`, then all three shares `−30,000`.
4. Net balances are Alice `+₹600`, Bob `−₹300`, Charlie `−₹300`; pairwise view is Bob→Alice ₹300 and Charlie→Alice ₹300.
5. Sum of net balances is `60000−30000−30000=0` paise, conserving the entire expense.

### Scenario 2: exact ₹1,000 expense

Alice pays ₹1,000 and shares are Alice ₹200, Bob ₹300, Charlie ₹500. Exact strategy verifies all entries are nonnegative integers in minor units and sum to 100,000 paise. Net results: Alice receives ₹800; Bob owes ₹300; Charlie owes ₹500. Pairwise edges are Bob→Alice ₹300 and Charlie→Alice ₹500.

### Scenario 3: percentage ₹2,000 expense

Percentages are Alice 50%, Bob 30%, Charlie 20%. Exact shares are ₹1,000, ₹600 and ₹400. If Alice paid all ₹2,000, her net is `2000−1000=+₹1,000`; Bob is `−₹600`; Charlie is `−₹400`. Total net is zero.

### Scenario 4: rounding ₹100 among three

₹100 = 10,000 paise. `divmod(10000, 3)` gives 3,333 paise each with one paise left. In participant order Alice/Bob/Charlie, allocations are Alice ₹33.34, Bob ₹33.33 and Charlie ₹33.33. Total is exactly ₹100.00; changing participant order deterministically changes who gets the remainder.

### Scenario 5: expenses paid by different people

Alice pays ₹600 for Alice/Bob equally: Alice net +₹300, Bob −₹300. Bob later pays ₹200 for Alice/Bob equally: Bob +₹100, Alice −₹100. Accumulated net becomes Alice +₹200 and Bob −₹200. The reverse expense offsets part of the original pairwise debt; no earlier expense record is altered.

### Scenario 6: simplify Alice→Bob→Charlie

Expense A records Alice owing Bob ₹500; expense B records Bob owing Charlie ₹500. Net calculation: Alice −₹500, Bob `+₹500−₹500=₹0`, Charlie +₹500. The debtor max-heap contains Alice with magnitude 50,000 paise; creditor max-heap contains Charlie with 50,000. Pop both, recommend `min(50000,50000)=50000` paise: Alice pays Charlie ₹500. Everyone's net becomes zero after that payment. The suggestion is not automatically recorded, and both historical expenses remain unchanged.

### Scenario 7: partial settlement

Bob owes Alice ₹500 (50,000 paise). A settlement of ₹200 updates Bob from −50,000 to −30,000 and Alice from +50,000 to +30,000. Pairwise exposure is now Bob→Alice ₹300. Settlement history contains a separate ₹200 record; the original expense still says ₹500 shares/obligation.

### Scenario 8: invalid exact split

Expense amount is ₹1,000 but exact participant shares total ₹900. Strategy rejects before taking a financial snapshot or posting balances. No expense or transaction record is added; all group balances are identical to the pre-call snapshot.

### Scenario 9: duplicate expense request

First request key `meal-001` and a payload creates one Expense, one completed Transaction and one set of balance deltas. A byte-for-byte-equivalent normalized request finds the key and returns the same Expense; no second history item or balance change occurs. Reusing `meal-001` with another amount or operation raises `IdempotencyConflict`.

### Scenario 10: concurrent expense submissions

Worker threads wait on a barrier, then submit expenses against the same group. Each expense validates and mutates under the same injected domain `RLock`. A later thread observes all earlier committed deltas. The lock prevents lost read/modify/write updates; all expense and transaction records are retained and group net still sums to zero. Which thread gets the lock first is not guaranteed.

### Scenario 11: injected financial failure

For a valid expense, ledger posting occurs and the injection point raises before history commit. The service restores the complete group-balance snapshot, appends a FAILED transaction record, and raises `FinancialOperationFailed`. For settlement, the same snapshot restore returns debtor and creditor to their prior values; no Settlement entity is appended. This rollback is an in-memory simulation, not durable recovery after process crash.

### Scenario 12: overlapping groups stay isolated

Alice and Bob belong to groups G and H. In G, Alice pays ₹100 for both, giving G balances Alice +₹50/Bob −₹50. In H, Bob pays ₹200 for both, giving H balances Bob +₹100/Alice −₹100. G remains unchanged when H changes. Alice's across-group total is `+₹50−₹100=−₹50`; this aggregate does not merge the group ledgers or permit an H settlement to clear G's debt.

## 12. OOP Principles

- **Encapsulation:** repositories guard storage, Group exposes a frozen member snapshot, and `BalanceSheet` owns net mutations.
- **Abstraction:** callers request an expense or settlement without implementing share arithmetic or ledger posting.
- **Composition:** ExpenseService uses repositories, BalanceSheet and a strategy; SettlementService uses ledger and repositories; DebtSimplifier reads the ledger.
- **Runtime polymorphism:** each `SplitStrategy` can calculate the same interface with a different policy.
- **Immutable values:** Expense, Split, Settlement, Transaction and Balance are frozen records, preserving historical facts.

## 13. SOLID Principles

- **Single Responsibility:** split calculation, expense validation, group membership, net balance, settlement and debt recommendations are separate responsibilities.
- **Open/Closed:** register a new strategy instead of adding another branch to expense posting.
- **Liskov Substitution:** any `SplitStrategy` must return exactly one nonnegative allocation per participant summing to total; ExpenseService checks this contract.
- **Interface Segregation:** strategies expose only split calculation; repositories expose focused storage operations.
- **Dependency Inversion:** services receive repository, balance and strategy dependencies; they do not depend on a specific persistence engine.

## 14. Design Patterns and Algorithm Choices

- **Strategy:** equal, exact, percentage and weighted share policies are interchangeable.
- **Repository:** in-memory expense, user, group, settlement and transaction stores provide persistence seams.
- **Dependency injection:** services receive dependencies and the shared lock. The composition root in `main.py` constructs them.
- **Factory:** not needed for four simple strategy instances; the mapping from `SplitType` to injected strategy is enough. A factory becomes useful when policies require configuration or plugin discovery.
- **Greedy + heaps:** debt simplification chooses largest debtor and creditor each round. It preserves net amounts and often reduces transfer count, but is not guaranteed to produce the global minimum number of transfers.
- **Exact minimum-transfer optimization:** finding the minimum transaction count can require subset partition/dynamic programming or exponential search over participant groups; greedy matching is a practical heuristic with simpler runtime.

## 15. Complexity and Mathematical Analysis

All monetary arithmetic is integer paise except percentage input/validation, which uses `Decimal` exactly. No `float` is accepted for percentages.

### Financial formulas

For participant `u` in a group, positive means creditor/receivable and negative means debtor/payable:

`net(u) = total_paid(u) − total_owed_share(u) + settlements_paid(u) − settlements_received(u)`

For every group `g`, `Σ_u net(g,u) = 0`. Expense creation adds `+amount` to payer and `−share` to each participant. Settlement amount `s` adds `+s` to payer/debtor and `−s` to payee/creditor. Thus both conserve zero-sum balance.

Equal share is `amount_minor // n`; remainder `amount_minor % n` is assigned one unit at a time in participant order. Percentage share before rounding is `amount_minor × percentage / 100`. Weighted share is `amount_minor × weight_i / Σ weights`. The largest-remainder method floors exact rational values, then allocates the remaining minor units to largest fractional remainders, tie-broken by participant order. Allocations always sum to the original amount.

### Complexity table

Let `n` be participants/users in an operation, `G` groups, `k` number of outstanding nonzero users, `t` recommended transfers, `E` expense records, and `S` settlement records.

| Operation | Time | Space/notes |
|---|---:|---|
| User/group ID lookup | O(1) average | Hash maps. |
| Equal/exact/share split | O(n) | Allocation dictionary O(n). |
| Percentage split | O(n·p) arithmetic-digit work | `p` decimal precision/scale; typically treated as O(n) for bounded input precision. |
| Expense validation and balance posting | O(n) | Expense stores O(n) participant shares. |
| Balance for one group/user | O(1) average | Dictionary lookup. |
| Copy group balances | O(k) | Returned snapshot O(k). |
| Individual balance across groups | O(G) | One user scan per group. |
| Pairwise net balance view | O(k log k) | Sort debtors/creditors and match O(k) edges. |
| Debt simplification | O(k log k + t log k) | Heap build plus pop/reinsert; output O(t), heaps O(k). |
| Transaction history append | O(1) amortized | Retained history O(E+S). |
| Idempotency lookup | O(1) average | Global key dictionary. |

Greedy simplification reduces the number of active edges relative to many gross obligations because zero-net users disappear and each match clears a debtor or creditor. It does not prove the smallest possible number of transfers for every balance vector.

## 16. Validation, Errors and Financial Guarantees

Invalid/duplicate identities, unknown users, group nonmembers, malformed amounts, unsupported strategies, split-total mismatch, non-100 percentages, nonpositive weights, bad idempotency reuse, wrong settlement direction and over-settlement are rejected before financial mutation.

For successful operations: share sum equals expense amount; group net sums to zero; all amounts are integer minor units; settlement conserves group net; expense history is immutable; idempotent retries do not add obligations. Injected failures restore the prior `BalanceSheet` snapshot and retain a FAILED transaction outcome. Expense/settlement repositories append only after balance updates succeed.

The lock and snapshot cover this in-memory process and one shared `BalanceSheet` lock. They are not crash durable; a Python process termination between memory updates and history append loses state. Production guarantees require a durable database transaction and ledger constraints.

## 17. Repository Structure

```text
splitwise/
├── README.md
├── splitwise.py
├── main.py
└── tests/
    └── test_splitwise.py
```

## 18. How to Run

From this directory:

```bash
python main.py
python -m unittest discover -s tests -v
```

The example registers three users, creates one group expense, displays balances and recommendations, then records a partial settlement.

## 19. Testing

The deterministic suite covers user/group rules, all split strategies, rounding, financial conservation, pairwise netting, cross-group isolation, debt simplification, partial/full/invalid settlement, append-only history, idempotency conflicts, failure rollback, actual threaded expense/settlement races, and a fixed-seed sequence compared with an independent reference ledger.

## 20. Example Input and Output

```python
expense = expense_service.create_expense(
    idempotency_key="dinner-01", group_id="trip", payer_id="alice",
    amount_minor=90000, participants=("alice", "bob", "charlie"),
    split_type=SplitType.EQUAL, description="Dinner", category="Food",
)
assert sum(part.amount_minor for part in expense.splits) == 90000
```

This is INR 900.00 represented as 90,000 paise. The exact per-person share is 30,000 paise (₹300.00).

## 21. Concurrency, Audit and Limitations

`BalanceSheet` owns the shared reentrant domain lock. By default ExpenseService, SettlementService and GroupService reuse that same lock; the composition root also injects it into the user/group repositories for coordinated changes. The critical section covers validation against group membership, idempotency lookup, snapshot, ledger update, rollback and final records. This coarse-grained mutex avoids lost updates and over-settlement in a single process, at the cost of serializing unrelated groups.

Lock order is domain lock first, then repository-local locks. Repository read methods take only their own lock and never call back into the domain lock, preventing reverse acquisition cycles. `RLock` allows the same service path to call BalanceSheet methods while already inside the domain critical section. No arbitrary sleeps are involved in correctness.

Idempotency keys are global within one TransactionRepository; separate application instances/processes do not share this dictionary. For multiple processes, use a durable database uniqueness constraint. The system does not implement optimistic versioning, retries, group deletion, expense editing/deletion, settlement reversals, currencies beyond the selected minor unit, FX conversion, notifications, user authentication, payment transfer execution, or full event sourcing.

Expenses and settlements are audit facts. BalanceSheet is a materialized net projection. In production, periodically rebuild that projection from an immutable ledger and reconcile discrepancies. Current `Transaction` history is append-only and stores completed or injected-failed operations, but it is not a write-ahead log and does not survive restart.

## 22. Production Evolution

- **REST APIs:** authenticate users, authorize group roles and validate idempotency keys on all mutating endpoints.
- **PostgreSQL:** use transactions, foreign keys, unique constraints for IDs/keys, check constraints for positive amounts and ledger rows that sum to zero.
- **Ledger accounting:** append immutable debit/credit entries, derive current balances as a projection, and reconcile projections against ledger totals.
- **Concurrency:** use row locks or optimistic version columns. Unique idempotency records prevent cross-process duplicates; bounded retry handles serialization conflicts.
- **Redis:** cache read-heavy group summaries with explicit invalidation/versioning; never treat cache as the financial source of truth.
- **Queues and transactional outbox:** persist an outbox event in the same DB transaction, then asynchronously notify users or trigger payment gateway work without losing events.
- **Event sourcing:** retain domain events and rebuild projections, with schema/version management and replay controls. The current list history is not event sourcing.
- **Payment gateways:** create authenticated payment intents, process provider callbacks idempotently, handle reversals and reconcile external settlement status.
- **Multi-currency:** store currency code and integer minor units per currency; apply currency-specific fraction digits and explicit FX rates/rounding, never add unlike currencies without conversion.
- **Security and reporting:** authentication/authorization, encryption, privacy controls, financial reports, audit retention, monitoring, alerts, fraud checks and least-privilege access.
- **Horizontal scaling:** partition by group/account or use database coordination; process-local mutexes do not coordinate service replicas.

No production financial, regulatory or payment compliance is claimed by this project.

## 23. Interview Questions and Answers

### Beginner: modeling and money

1. **What does an expense record represent?** A historical fact: who paid, the total, participants, original allocations and context.
2. **What is a settlement?** A separate record that one debtor paid a creditor; it does not rewrite the expense.
3. **Why use integer paise?** Exact representation avoids binary floating-point errors in financial totals.
4. **Could Decimal be used?** Yes, with explicit scale and rounding; integer minor units make conservation checks straightforward.
5. **What is a group?** A membership boundary that scopes expense and settlement balances.
6. **What is a split?** One participant's allocated portion of an expense.
7. **Why does the payer get a positive ledger credit?** They paid the full amount upfront; their share is then subtracted like every participant's share.
8. **What is the sign convention?** Positive means net receivable; negative means net payable.
9. **Why must group balances sum to zero?** Every payment and expense share is a transfer among participants, so each credit has an equal debit.
10. **Why store expense history if net balance is enough to settle?** History explains the balance and supports audit/reconciliation.

### Split strategies and rounding

11. **How does equal split handle remainder?** Integer division gives base share; remaining paise go to participants in supplied order.
12. **Why deterministic remainder allocation?** Replays yield identical shares and total conservation is reproducible.
13. **How does exact split validate?** Each share is a nonnegative integer and all shares sum exactly to the total.
14. **How are percentages represented?** Decimal, integer or decimal string; floats are rejected and values must sum exactly to 100.
15. **How does percentage rounding work?** Floor exact proportional shares then distribute leftover minor units to the largest fractional remainders.
16. **What are share weights?** Positive integers defining relative proportions, normalized by their sum.
17. **What does Strategy add?** New splitting algorithms can be registered without changing expense posting.
18. **Why not use a Factory Pattern now?** Strategy lookup is a small enum mapping; a factory helps when construction/configuration becomes complex.
19. **What if percentage decimals have different precision?** Scale to a common power of ten and use exact integer rational allocation.
20. **Why reject float percentages?** Their binary approximation may not represent the intended decimal value or exact 100 total.

### Balances, graphs and greedy optimization

21. **How is net balance computed?** Paid minus owed share plus settlements paid minus settlements received.
22. **What is a debtor?** A participant whose signed net balance is negative.
23. **What is a creditor?** A participant with positive net balance.
24. **How is pairwise exposure represented?** Directed debtor-to-creditor edges weighted by amount, derived from current net balances.
25. **Why derive pairwise net edges instead of preserve gross edges?** It presents a compact current settlement view; gross historical allocations remain in Expense records.
26. **How does simplification use heaps?** Pop the largest debtor and largest creditor, recommend the minimum of their remaining magnitudes, then reinsert any nonzero remainder.
27. **Why use max-heaps?** Greedy pairing focuses on largest outstanding amounts; Python's min-heap uses negative priorities for this.
28. **Does the greedy method minimize number of payments globally?** No. It preserves net balances and provides a practical reduction, not a global optimum guarantee.
29. **What is the debt graph?** Users are vertices and directed weighted obligations are edges from debtor to creditor.
30. **Why can intermediate debts cancel?** If a user owes and is owed equal amounts, their net position is zero and transfers can route around them.
31. **What if one settlement exceeds the debt?** Reject it before update; it must not flip debtor/creditor roles accidentally.
32. **Does simplification mutate expenses?** No; it only returns recommendations. A user must explicitly record a settlement to change net balances.

### OOP, transactions and concurrency

33. **What is encapsulated in BalanceSheet?** Group-scoped net values, posting operations, snapshots and conservation queries.
34. **How does dependency inversion appear?** ExpenseService depends on split strategy abstraction and injected repositories/ledger.
35. **What is idempotency?** A repeated request with the same key and payload returns the original result without duplicating obligations.
36. **What if the key's payload changes?** Reject as conflict rather than guess which operation the client intended.
37. **What is atomicity in this simulation?** For handled in-memory failures, restore the balance snapshot so no partial balance change remains.
38. **Why is it not full ACID?** There is no durable storage, crash recovery, database isolation or multi-process transaction manager.
39. **What is the critical section?** Validate key/group, snapshot, apply ledger deltas and append result under the shared lock.
40. **How does the lock prevent lost updates?** A second expense/settlement waits and reads the latest posted balance before changing it.
41. **Why use one coarse lock?** It simplifies cross-entity invariants and deadlock prevention for this in-memory model.
42. **What is its cost?** Unrelated groups serialize, limiting throughput; production can partition locks or rely on database transactions.
43. **How is deadlock avoided?** Domain lock is acquired before repository locks; repositories never call back to domain services while holding their lock.
44. **What is optimistic locking?** Verify a version at commit and retry conflicts instead of holding a lock for the full calculation.
45. **How could concurrent settlement overpayment happen?** Two requests read the same outstanding amount and both pay it; serialization makes the second validate against the reduced balance.

### Production and what-if follow-ups

46. **How would you make idempotency work across replicas?** Persist keys with a unique database constraint and operation signature in the same transaction as the ledger posting.
47. **How would PostgreSQL enforce conservation?** Use a ledger transaction that inserts equal debit/credit rows and checks invariants before commit, with suitable constraints/triggers or service validation.
48. **What is a transactional outbox?** A durable event row committed with business data and delivered asynchronously, avoiding a lost-message window.
49. **What is event sourcing?** Persisting domain events as the source of truth and rebuilding projections; current immutable expense records alone are not a full event-sourced system.
50. **Why use Redis cautiously?** It can accelerate reads but a cache cannot be authoritative for money without durable consistency controls.
51. **How would payment gateway retries work?** Use provider idempotency IDs, durable operation state, callback verification and reconciliation.
52. **What if one user is removed while an expense is being created?** Shared domain locking serializes membership removal and expense validation; removal is refused if their group net is nonzero.
53. **What if a member's net is zero but historical expenses mention them?** Removal is allowed by policy; immutable past records continue to reference that user.
54. **How do multiple currencies change the model?** Include currency on every amount and ledger; convert with explicit timestamped rates and currency-specific rounding only when needed.
55. **How would you detect ledger corruption?** Rebuild projections from append-only entries, verify zero-sum transactions and compare account/group totals during reconciliation.
56. **What if an injected operation fails after ledger update?** Restore the snapshot, append a failed transaction result and require a new key for a deliberate retry.
57. **Why not rewrite old expense shares after a settlement?** Settlement is a later fact; rewriting would destroy audit meaning and make reconciliation ambiguous.
58. **How would you scale balance queries?** Maintain versioned materialized summaries, cache read projections and reconcile them against the ledger.
59. **What metrics matter?** Expense/settlement throughput, idempotency conflicts, failed operations, balance reconciliation differences, lock wait and ledger projection lag.
60. **What compliance claim is safe for this code?** None; it is an educational in-memory simulation and has no regulatory certification.

