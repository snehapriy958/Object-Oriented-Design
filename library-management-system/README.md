# Library Management System

## 1. Project Overview

This project models a small library catalog and circulation desk. It tracks bibliographic titles separately from physical copies, registers members, issues loans with due dates, calculates overdue fines, and processes reservations in FIFO order. It is an interview-sized, in-memory Python implementation using the standard library.

## 2. Problem Statement

Design a library system in which one ISBN can identify a title with several physical copies. Registered members can borrow copies subject to a borrowing limit and loan period. The library must record each loan, reject invalid returns, calculate fines by the return date, and reserve titles when copies are unavailable. When copies become available, the earliest eligible reservation gets priority, including over walk-in members.

## 3. Functional Requirements

- Add a title and any number of uniquely identified physical copies.
- Register members with unique IDs.
- Borrow and return a specific copy while tracking due dates and final fines.
- Enforce the active loan limit and prevent a member from borrowing two copies of the same ISBN simultaneously.
- Create, list and cancel reservations; prevent duplicate active reservations by the same member for the same ISBN.
- Process reservations FIFO and mark allocated copies ready for the reserved member.
- Report total, on-loan, available and held copy counts.

## 4. Non-Functional Requirements

- **Implemented:** typed and separated domain objects, deterministic dates passed into operations, in-memory indexes, and clear errors for invalid operations.
- **Not implemented:** persistence, multi-process concurrency control, online notifications, reservation expiry, authentication, payment collection, audit logs, or production availability guarantees.

## 5. Assumptions and Business Rules

- ISBN is the catalog key; all copies registered under an ISBN share the same immutable title and author metadata.
- Every physical copy ID is globally unique within this library.
- A member can have at most three active loans by default. The same member cannot have two copies of one ISBN on loan at once.
- The standard loan term is 14 calendar days. The due date is the borrow date plus 14 days.
- Fine is INR 5 per calendar day after the due date. Returning on the due date incurs no fine. Fine calculation is dynamic for active loans when an `as_of` date is passed, and final on return.
- Reservations are FIFO per ISBN. A free copy is assigned to the oldest waiting reservation as a ready hold. A non-reserving member cannot take a copy while any active reservation for that ISBN remains. The ready member can borrow the copy.
- A hold does not expire in this model. A member with an active reservation may not create a duplicate one for the same ISBN.
- Date-only values are used, so the design intentionally does not represent time of day or time zones.

## 6. Approach and Design Thinking

The requirements separate catalog metadata from circulation inventory. `Book` describes a title; `BookItem` represents one copy and owns its availability/hold state. `Member` represents an account and tracks its active loans. `Loan` records a particular member-copy relationship and due/return dates. `Reservation` is a queue position and may move from waiting to ready, fulfilled or cancelled. `Library` coordinates the collections and their cross-object invariants.

The catalog and operational collections use dictionaries for direct lookup by ISBN, copy ID, member ID and loan ID. A `deque` stores reservation IDs in FIFO order. Sets track active loan IDs and reservation IDs for members. The implementation uses a simple scan over copies of a title to find a free one; this is appropriate for a small interview example. A larger system could maintain a separate free-copy queue/index, but would need to update it consistently with loans and reservations.

Reservation assignment happens when a title is added, a reservation is created, a copy returns, or a reservation is cancelled. This keeps the available-copy and waiting-queue relationship current. Assigning a returned copy immediately prevents an unrelated borrower from leapfrogging a waiting member.

## 7. Class Diagram

```mermaid
classDiagram
    class Book {
      +isbn: str
      +title: str
      +author: str
    }
    class BookItem {
      +copy_id: str
      +book: Book
      -status: CopyStatus
      -reserved_for: str
      +is_available bool
    }
    class Member {
      +member_id: str
      +name: str
      -active_loan_ids: set
      +active_loan_count int
    }
    class Loan {
      +loan_id: str
      +member_id: str
      +copy_id: str
      +borrowed_at: date
      +due_date: date
      +returned_at: date
      +calculate_fine(as_of, daily_rate) int
    }
    class Reservation {
      +reservation_id: str
      +member_id: str
      +isbn: str
      +created_at: date
      +status: ReservationStatus
      +copy_id: str
    }
    class Library {
      -books: dict
      -items: dict
      -members: dict
      -loans: dict
      -reservation_queues: dict[str, deque]
      +add_book(book, copy_ids) list
      +register_member(member_id, name) Member
      +borrow_book(member_id, isbn, borrowed_at) Loan
      +return_book(member_id, copy_id, returned_at) int
      +reserve_book(member_id, isbn, reserved_at) Reservation
      +cancel_reservation(member_id, reservation_id)
      +availability(isbn) dict
    }
    class CopyStatus {
      <<enumeration>>
    }
    class ReservationStatus {
      <<enumeration>>
    }
    Library "1" *-- "1" Book : catalog by ISBN
    Library "1" *-- "0..*" BookItem : physical inventory
    Book "1" <-- "0..*" BookItem : describes
    Library "1" o-- "0..*" Member : registers
    Member "1" --> "0..*" Loan : borrows
    BookItem "1" --> "0..*" Loan : loan history
    Member "1" --> "0..*" Reservation : places
    Book "1" --> "0..*" Reservation : requested by ISBN
    BookItem --> CopyStatus
    Reservation --> ReservationStatus
```

The library's dictionaries and queue are implementation-owned collections. `Loan` stores member and copy IDs to keep the historical record independent of the mutable copy state.

## 8. Class-by-Class Explanation

| Class | Responsibility, attributes and relationships |
|---|---|
| `Book` | Immutable title metadata keyed by ISBN. Multiple items refer to the same `Book`. |
| `BookItem` | One copy with unique `copy_id`, a `Book`, copy status and optional `reserved_for`. Private transition methods enforce checkout, check-in and hold rules. |
| `Member` | Registered identity and private active loan ID set; provides an active loan count. |
| `Loan` | Historical member-copy relationship, borrow date, due date, optional return date and paid fine; calculates overdue fees. |
| `Reservation` | FIFO request for an ISBN, including member, date, lifecycle status and optional copy allocated as a ready hold. |
| `Library` | Coordinates registration, catalog/inventory, borrowing, returns, fine settlement and reservation queues. |
| `CopyStatus`, `ReservationStatus` | Enums constrain state values and make transition checks explicit. |
| Domain exceptions | `LibraryError` and specialized subclasses distinguish unavailable inventory, duplicate IDs, missing entities, limits and reservation violations. |

`Library` is composed of its catalog, inventory and in-memory indexes. `BookItem` references its title; loans and reservations associate members and copies/titles through stable IDs. The `Book` object is frozen so title metadata cannot drift between copies.

## 9. System Workflow

### Borrow / return sequence

```mermaid
sequenceDiagram
    participant Member
    participant Library
    participant Queue as Reservation queue
    participant Copy as BookItem
    participant Loan
    Member->>Library: borrow_book(member_id, ISBN, date)
    Library->>Library: validate member, title and limit
    Library->>Queue: check this member's ready reservation
    alt Ready hold belongs to member
        Queue-->>Library: assigned copy ID
    else No member hold
        Library->>Queue: check active queue
        Queue-->>Library: block walk-in if reservations remain
        Library->>Copy: find available unreserved item
    end
    Library->>Copy: checkout(member)
    Library->>Loan: create borrow date and due date
    Library-->>Member: loan receipt
    Member->>Library: return_book(member_id, copy_id, date)
    Library->>Loan: calculate final overdue fine
    Library->>Copy: check in
    Library->>Queue: assign free copy to oldest waiting request
    Library-->>Member: fine amount
```

### Reservation allocation flow

```mermaid
flowchart TD
    A[Copy becomes available] --> B{Waiting reservations?}
    B -- No --> C[Copy remains available]
    B -- Yes --> D[Choose oldest waiting reservation]
    D --> E[Mark copy held for that member]
    E --> F[Reservation becomes READY]
    F --> G{Member claims copy?}
    G -- Yes --> H[Create loan and mark reservation FULFILLED]
    G -- No --> I[Hold remains reserved until claimed or cancelled]
```

## 10. Implementation Explanation

### Method-by-method highlights

- `Book.__post_init__` validates and trims title fields. `Book` is frozen after construction.
- `BookItem._check_out`, `_check_in` and `_reserve_for` guard state transitions. Callers inspect `is_available`, `status` and `reserved_for` instead of changing those fields directly.
- `Member.active_loan_count` exposes a count without exposing its mutable loan set.
- `Loan.calculate_fine(as_of, daily_rate)` uses returned date when returned, otherwise the supplied `as_of` date (or current date), and clamps early/on-time returns to zero overdue days.
- `Library.add_book` validates all copy IDs before mutation, reuses matching title metadata for subsequent additions, and then assigns any copies to waiting reservations.
- `Library.register_member` creates the account and its indexes only after validating a unique ID.
- `Library.borrow_book` validates membership/catalog/limit, prevents duplicate same-title loans, honors a member's ready hold, prevents reservation queue bypass, selects an unreserved copy, and creates a loan with a due date.
- `Library.return_book` verifies that the named member has that active copy, validates the return date, records the fine, changes copy state, updates active loan indexes, then advances the reservation queue.
- `Library.reserve_book` validates membership and title, rejects a duplicate active reservation, appends to the ISBN deque and assigns any available copy according to FIFO.
- `Library.cancel_reservation` verifies ownership and active status, releases a ready hold if present, removes the reservation from the queue, and lets the next waiting member claim the copy.
- `Library.availability` reports physical totals, on-loan count, immediately borrowable count and held count.
- `_assign_available_copies` is the single queue-advancement operation; it repeatedly pairs the oldest waiting reservation and a free copy.

The queue stores reservation IDs, not duplicated reservation objects. A dictionary remains the source for reservation status and member ownership. This allows cancellation and fulfillment to update one record while removing its queue entry.

## 11. Dry Run

Assume copy `CP-1` is the only copy. Member A borrows it on March 1, 2026. Member B reserves it while it is out.

| Step | Copy state | Reservation queue | Loan / result |
|---|---|---|---|
| Initial | CP-1 available | Empty | No active loan |
| A borrows Mar 1 | On loan to A | Empty | Due Mar 15 (14 days) |
| B reserves Mar 2 | On loan to A | B waiting | B cannot yet borrow |
| A returns Mar 18 | CP-1 held for B | B ready, assigned CP-1 | 3 overdue days × INR 5 = INR 15 |
| C requests borrow | Held for B | B ready | C is blocked; queue priority is preserved |
| B borrows | On loan to B | Queue empty; B fulfilled | New loan begins for B |

If B cancels while the copy is ready, the hold is released and the next waiting reservation is assigned. The library currently does not expire unclaimed holds automatically.

## 12. OOP Principles

- **Abstraction:** separate title, physical copy, member, loan and reservation concepts model separate real-world entities.
- **Encapsulation:** copy state transitions are private methods; member loan IDs and library indexes are private.
- **Inheritance:** no inheritance hierarchy is needed for this domain; the design avoids adding subclasses without distinct behavior.
- **Polymorphism:** no runtime subtype dispatch is required by the current requirements, so it is not forced into the design.
- **Composition:** `Library` owns catalog, inventory and circulation collections; a `BookItem` has a `Book` reference.
- **Association:** a loan links a member and copy by ID; reservations link a member and ISBN.

## 13. SOLID Principles

- **Single Responsibility:** `Book` holds metadata, `BookItem` controls copy state, `Loan` calculates fine, and `Library` coordinates workflows.
- **Open-Closed:** queue allocation lives in one method and statuses are explicit. A new fine policy could be introduced behind a policy interface if actual variation warrants it; new member types are not currently required.
- **Liskov Substitution:** there is no subtype hierarchy to substitute in this design; the principle is not directly exercised.
- **Interface Segregation:** the model uses small public methods and properties rather than a broad interface hierarchy.
- **Dependency Inversion:** the in-memory `Library` is not yet dependent on repository abstractions. For this small implementation, adding repository interfaces would be premature; production persistence can introduce them around service boundaries.

## 14. Design Patterns

The main data-structure pattern is a per-ISBN FIFO queue (`deque`) for reservations, combined with dictionaries for direct entity lookup. There is no GoF pattern imposed where it adds no value. Fine calculation is a method on `Loan` because it depends on that loan's due and return dates. If multiple fee policies appear, extract a `FinePolicy` strategy. A repository pattern would become appropriate when replacing in-memory maps with a database.

## 15. Time and Space Complexity

Let `C_i` be the number of copies of ISBN `i`, `R_i` the active reservations for ISBN `i`, `L_m` the active loans for member `m`, and `N` the total catalog/inventory records. Python dictionary/set operations below are average O(1), with O(N) worst-case hash behavior.

| Operation | Average time | Notes |
|---|---:|---|
| Register member / find title or copy | O(1) | Direct dictionary lookup/insertion. |
| Add `k` copies | O(k + R_i) | Validate/insert copies then assign any waiting reservations; each reservation is processed once when assigned. |
| Borrow | O(L_m + C_i + R_i) worst for current implementation | Checks same-title member loans and queue status, then scans copies. Could be reduced with per-member ISBN counts and indexed free copies. |
| Return | O(L_m + R_i + C_i) | Finds the member's active loan, then assigns available copies to the queue. |
| Reserve | O(R_i + C_i) | Duplicate check for that member and attempt to assign free copies. |
| Cancel reservation | O(R_i + C_i) | Queue removal rebuilds the deque, then assignment may scan copies. |
| Availability | O(C_i) | Counts current status over copies of that title. |
| Fine calculation | O(1) | Date arithmetic and multiplication. |

Space is O(N + L + R), where `N` is catalog, copy and member data, `L` is stored loan history, and `R` is stored reservation history. Completed loans and reservations are retained to preserve history; a production retention policy would bound or archive that data.

## 16. Edge Cases and Error Handling

- Empty title metadata, copy IDs, member IDs and names are rejected.
- Duplicate member IDs and copy IDs are rejected. Re-adding the same ISBN is permitted only with matching metadata.
- Unknown members, books and copies raise `EntityNotFoundError`.
- Borrowing beyond the configured limit raises `BorrowingLimitError`; no available or reservation-eligible copy raises `BookUnavailableError`.
- A member cannot borrow another copy of the same ISBN while one is active, nor return a copy they do not have on loan.
- Duplicate active reservations and cancellation by the wrong member are rejected.
- On-time return has zero fine; each calendar day after due date adds the configured daily amount.
- Return before the borrow date and invalid library configuration are rejected.
- Add-copy validation runs before insertion so duplicate IDs in one request do not partially add inventory.

## 17. Repository Structure

```text
library-management-system/
├── README.md
├── library.py
├── main.py
└── tests/
    └── test_library.py
```

`library.py` contains the model and workflows. `main.py` runs a deterministic circulation scenario. `tests/test_library.py` contains standard-library `unittest` cases.

## 18. How to Run

From this directory:

```bash
python main.py
```

## 19. Testing

```bash
python -m unittest discover -s tests -v
```

The suite covers registration, copy uniqueness, due dates, borrowing limits, unavailable inventory, returns and ownership, fine behavior, reservation duplication and FIFO allocation, queue priority, cancellation, and availability. Results and test count should be reported from the actual run; no coverage percentage is asserted.

## 20. Example Input and Output

The demo creates one copy, lends it to Asha, gives Ravi a reservation, then returns it two days after the due date:

```text
Borrowed copy CC-001; due 2026-01-15
Reservation status: waiting
Return fine: INR 10
Reserved copy ready for M-002: CC-001
Availability: {'total': 1, 'on_loan': 0, 'available': 0, 'reserved': 1}
```

UUIDs are internal and dynamically generated; they are not printed by the example.

## 21. Design Trade-offs and Limitations

The implementation stores all state in memory, so restarts lose members, inventory and active loans. It is not thread-safe: concurrent borrowing can race for a copy, and reservation assignment is not atomic across multiple processes. Reservations do not expire, there are no renewal or lost/damaged copy workflows, and a member cannot hold multiple active copies of the same ISBN. Date-only loan rules do not model time zones, business-day calendars, or intraday returns. Historical loans and reservations remain in memory without archival.

## 22. Future Improvements

- Persist titles, copies, members, loans, reservations and fine payments using relational tables and foreign keys.
- Use a transaction with row locking or optimistic concurrency to atomically select a free copy and create a loan.
- Add a free-copy index, member loan counts by ISBN and efficient reservation-position updates.
- Add reservation expiry, notifications, renewals, fine waiver/payment records, lost/damaged inventory and audit history.
- Inject a clock and fine policy for deployment-specific behavior; validate date/time zones at the service boundary.
- Expose application service/API layers and authorization while keeping domain rules centralized.

### Data model and concurrent requests

A relational schema could use `Book(isbn PRIMARY KEY, title, author)`, `BookItem(copy_id PRIMARY KEY, isbn FOREIGN KEY, status)`, `Member(member_id PRIMARY KEY, name)`, `Loan(loan_id PRIMARY KEY, member_id FOREIGN KEY, copy_id FOREIGN KEY, borrowed_at, due_date, returned_at, fine_paid)`, and `Reservation(reservation_id PRIMARY KEY, member_id FOREIGN KEY, isbn FOREIGN KEY, created_at, status, copy_id nullable)`. Add a partial uniqueness constraint for one active loan per copy, and indexes on `(isbn, status)` and `(isbn, status, created_at)`.

For concurrent borrowing, begin a transaction, lock a candidate copy (or use `SELECT ... FOR UPDATE SKIP LOCKED` where supported), verify queue priority and member limits, create the loan, and update copy/hold state atomically. A unique constraint is the final defense against double checkout. Notifications should be emitted after commit, commonly through an outbox.

### Alternative approaches

- **Store availability only on `Book`:** simpler but cannot identify which physical copy is loaned or returned; rejected because copies have unique IDs.
- **Single list for all reservations:** FIFO across different ISBNs would be wrong; separate per-ISBN deques preserve independent queues.
- **Only a deque, no reservation map:** cancellation and member ownership checks become awkward; the dictionary plus deque gives both lookup and order.
- **Scan every loan to enforce a limit:** simple but needlessly O(total loans); active loan IDs are indexed per member.
- **Repository and service abstractions now:** useful with persistence and multiple adapters, but unnecessary indirection for this standalone model.

## 23. Interview Questions and Answers

1. **Why distinguish `Book` and `BookItem`?** A title is bibliographic metadata; each physical copy has its own identity and circulation state.
2. **Why use ISBN as a key?** It identifies the title record, while copy IDs identify lendable inventory.
3. **Why store copy IDs on loans?** The loan must identify exactly which physical copy is out and later returned.
4. **Why use a deque for reservations?** It provides FIFO queue operations without shifting all entries on normal append/iteration.
5. **Why keep a reservation dictionary too?** It supports direct state and ownership lookup while the deque preserves ordering.
6. **How does a returned copy avoid reservation bypass?** Return immediately assigns it as a ready hold to the oldest waiting reservation.
7. **Can an unrelated member borrow another free copy while a reservation exists?** This implementation blocks walk-in borrowing while any active reservation remains, preserving queue priority strictly.
8. **What happens if a reservation is cancelled after a copy is ready?** The hold is released and the next waiter is assigned the copy.
9. **Why does a member not borrow the same ISBN twice?** It simplifies duplicate circulation and ensures one member cannot consume multiple copies while others wait; this is an explicit assumption that could be changed.
10. **How is the three-book limit enforced?** Active loan IDs are kept per member and checked before a new loan is created.
11. **How are fines computed?** Positive calendar days after due date times the daily INR rate; early and on-time returns are clamped to zero.
12. **Why pass dates into operations?** It makes due dates, overdue calculations and tests deterministic without mocking system time.
13. **What if a return request names the wrong member?** The member's active loan index is searched; no matching copy raises a domain error without changing the copy.
14. **What if a copy is unavailable?** A member with a ready reservation can claim their allocated copy; otherwise the system raises `BookUnavailableError`.
15. **How would you support renewals?** Add a renewal operation that checks reservation queue priority and policy, then updates due date under transaction.
16. **How would you support multiple fine policies?** Extract a `FinePolicy` interface and inject implementations when more than one policy is required.
17. **How should concurrent borrowers be handled?** Use a database transaction and row lock or atomic conditional update; a Python process-local mutex alone fails across instances.
18. **How would you prevent duplicate checkout in a database?** Add a unique constraint for active copy loans and update the copy record within the same transaction.
19. **How would this scale to many branches?** Add branch/location IDs to copies and reservations, route requests by branch and maintain branch-scoped inventory/queues.
20. **How would users be notified when a hold is ready?** Publish an event after the hold transaction commits, using an outbox or reliable message broker.
21. **Why not represent each title as a subclass?** Title metadata does not imply different behavior; data records are more appropriate than class types.
22. **Which SOLID principles are demonstrated?** SRP appears in the entities and coordinator; the design deliberately avoids unsupported claims of inheritance, DIP or LSP use.
23. **What are the main production gaps?** Durable transactions, concurrency, authentication, reservation expiry, audit history, payment and operational monitoring.
