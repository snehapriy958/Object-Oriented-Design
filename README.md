<div align="center">

# OOPS &amp; LLD

![OOPS & LLD — The System Design Engineering Lab](assets/readme/hero-banner.svg)

**Design. Build. Test. Engineer.**<br>
*From Objects to Scalable Systems*

An implementation-first collection of twenty Python systems. Each project turns a familiar product or data-structure problem into explicit models, behaviors, invariants, tests, and documented trade-offs.

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![System designs: 20](https://img.shields.io/badge/system_designs-20-22D3EE)](#03-system-design-catalogue)
[![Unit tests: 405](https://img.shields.io/badge/unit_tests-405_recorded-10B981)](#09-testing-and-reliability)
[![Documented interview Q&As: 1,244](https://img.shields.io/badge/interview_Q%26A-1%2C244-A78BFA)](#13-technical-interview-preparation)
[![MIT License](https://img.shields.io/badge/license-MIT-94A3B8)](LICENSE)
[![GitHub Actions CI](https://github.com/snehapriy958/Object-Oriented-Design/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/snehapriy958/Object-Oriented-Design/actions/workflows/ci.yml)

System, test, and interview badges are static local audit counts; the CI badge is live GitHub Actions status. The [verified workflow run](https://github.com/snehapriy958/Object-Oriented-Design/actions/runs/50498311161) completed successfully across all eight matrix jobs.

[Systems](#03-system-design-catalogue) · [Foundations](#04-engineering-foundations) · [Patterns](#05-design-pattern-atlas) · [Testing](#09-testing-and-reliability) · [Getting started](#11-getting-started)

</div>

---

## 01. Repository Overview

This portfolio by **Sneha Kumari** explores object-oriented programming (OOP), low-level design (LLD), practical data structures, concurrency boundaries, and behavioral verification. The systems are independent educational implementations using Python's standard library; they are not production services or hardware controllers.

### Quick start

Python **3.10 or newer** is required. From a project directory, run its demo and tests; from the repository root, the shared test runner executes all twenty suites independently.

**Bash**

```bash
python3 scripts/run_all_tests.py
(cd lru-cache && python3 main.py && python3 -m unittest discover -s tests -v)
```

**PowerShell**

```powershell
python .\scripts\run_all_tests.py
Push-Location .\lru-cache
python .\main.py
python -m unittest discover -s tests -v
Pop-Location
```

See [Getting started](#11-getting-started) for clone instructions and per-system commands.

## 02. Engineering at a Glance

![Verified repository metrics](assets/readme/engineering-metrics.svg)

| Audit measure | Verified value | How it was counted |
|---|---:|---|
| Implemented systems | 20 | Twenty project directories listed below |
| Python files in systems | 60 | All `.py` files under the 20 project folders, including `main.py` and tests |
| Repository-wide Python files | 62 | The 60 system files plus the SVG generator and cross-platform test runner |
| Test files | 20 | One `tests/test_*.py` file per project |
| Collected / passing tests | 405 / 405 | Each project's `unittest` discovery command was run independently |
| Documented interview Q&As | 1,244 | Numbered question entries matching the repository README question format |
| Pattern / architecture families | 8 | Strategy, State, Observer, Chain of Responsibility, Composite, Repository, Dependency Injection, Producer–Consumer; counted only where used and documented |
| Projects with threaded synchronization code | 12 | Source imports `threading` or `queue`; listed in the concurrency section |
| Projects with complexity analysis | 20 | Each project README contains a dedicated complexity section |
| Projects with Mermaid architecture diagrams | 20 | Each project README contains Mermaid diagrams |
| README files | 21 | Twenty project READMEs plus this root README |
| Project documentation sections | 460 | Twenty project READMEs × 23 numbered sections |

The 405-test figure is the historical local audit result across the twenty independent suites. The live CI badge reflects the latest GitHub Actions result; the verified run above passed eight matrix jobs. No remote aggregate test count is inferred from the job status. Test totals do not imply a coverage percentage. Interview entries are documentation counts, not a measure of interview readiness.

**Engineering capabilities represented:** domain modeling, finite-state workflows, pricing and allocation policies, graph traversal, interval optimization, linked-structure caches, event publication, bounded queues, idempotency, synchronization, failure handling, deterministic clocks, and invariant-oriented tests.

## 03. System Design Catalogue

![Twenty-system visual catalogue](assets/readme/system-catalogue.svg)

The table is the accessible, searchable counterpart to the graphic. Each implementation link opens that system's project folder; test counts are from the independent test runs.

| No. | System | Engineering concepts | Implemented pattern(s) | Implementation | Tests |
|---:|---|---|---|---|---:|
| 01 | Parking Lot | Spot allocation, vehicle types, fee policy | Strategy | [parking-lot-system](parking-lot-system/) | 10 |
| 02 | Library Management | Physical copies, loans, due dates, FIFO reservations | FIFO queue; no forced GoF pattern | [library-management-system](library-management-system/) | 16 |
| 03 | LRU Cache | Hash map + doubly linked list; O(1) average lookup/update | Data-structure policy | [lru-cache](lru-cache/) | 11 |
| 04 | Vending Machine | Inventory, transactions, explicit state behavior | State | [vending-machine](vending-machine/) | 19 |
| 05 | Tic-Tac-Toe | Board rules, turn management, win/draw evaluation | Object composition | [tic-tac-toe](tic-tac-toe/) | 20 |
| 06 | Snake and Ladder | Queue-based turns, jump resolution, graph BFS | Dependency injection | [snake-and-ladder](snake-and-ladder/) | 17 |
| 07 | Logger System | Filters, formatting, handler fan-out | Chain of Responsibility; Strategy | [logger-system](logger-system/) | 15 |
| 08 | Notification System | Delivery channels, retries, worker queues | Producer–Consumer; policy abstractions | [notification-system](notification-system/) | 21 |
| 09 | Elevator System | Request dispatch, direction-aware scheduling, LOOK | Strategy | [elevator-system](elevator-system/) | 18 |
| 10 | ATM System | Authentication, financial invariants, bounded cash allocation | State; Chain of Responsibility | [atm-system](atm-system/) | 19 |
| 11 | Splitwise | Ledgers, split strategies, atomic financial updates | Strategy; Repository | [splitwise](splitwise/) | 17 |
| 12 | Movie Ticket Booking | Seat holds, booking lifecycle, payment idempotency | Repository; injected strategies | [movie-ticket-booking](movie-ticket-booking/) | 25 |
| 13 | Food Delivery | Order lifecycle, pricing, matching, domain events | Strategy; Observer; Repository | [food-delivery-system](food-delivery-system/) | 24 |
| 14 | Car Rental | Availability intervals, pricing, weighted selection | Strategy | [car-rental-system](car-rental-system/) | 13 |
| 15 | Rate Limiter | Four quota algorithms, per-client state, atomic decisions | Strategy | [rate-limiter](rate-limiter/) | 19 |
| 16 | LFU Cache | Frequency buckets, recency tie-break, linked lists | Data-structure policy | [lfu-cache](lfu-cache/) | 14 |
| 17 | Chess | Piece polymorphism, legal moves, check and game state | Inheritance and polymorphism | [chess](chess/) | 29 |
| 18 | Ride Booking | Fare policies, driver matching, lifecycle and idempotency | Strategy; injected policies | [ride-booking-system](ride-booking-system/) | 26 |
| 19 | In-Memory File System | Directory tree, path resolution, copy/move invariants | Composite | [in-memory-file-system](in-memory-file-system/) | 37 |
| 20 | Concurrent Task Scheduler | Delayed/priority heaps, worker pool, retries and shutdown | Producer–Consumer; injected retry policy | [task-scheduler](task-scheduler/) | 35 |

## 04. Engineering Foundations

The systems use OOP to make responsibilities visible rather than to maximize class count.

- **Encapsulation:** the cache owns its map/list invariants; the scheduler owns task transitions; the file system owns path and tree mutation rules.
- **Abstraction:** policies such as parking prices, elevator assignment, rate-limit algorithms, payment providers, and clocks expose contracts to callers.
- **Inheritance and polymorphism:** chess pieces share a piece contract with piece-specific movement; vending states implement state-specific actions; handlers and strategies have replaceable implementations.
- **Composition:** a booking service coordinates repositories, policies, payment, and lifecycle objects; an elevator controller composes elevators and a scheduling strategy.
- **Separation of concerns:** domain rules, orchestration, data structures, and external-facing adapters are distinguished in systems where those boundaries add clarity.
- **Dependency management:** clocks, payment providers, dice, strategies, and failure hooks are injected where determinism or substitutability matters.

![SOLID principles linked to concrete design choices](assets/readme/solid-principles.svg)

SOLID is used as a review lens. A stable, small rule may remain a direct method; an abstraction is introduced when policies vary, dependencies need isolation, or tests need deterministic control.

## 05. Design Pattern Atlas

![Implemented pattern families mapped to engineering problems](assets/readme/design-pattern-atlas.svg)

| Pattern / architecture family | Problem it addresses | Example |
|---|---|---|
| Strategy | Select a policy without embedding every algorithm in a coordinator | Parking prices, elevator dispatch, rate limiting, food pricing and delivery matching |
| State | Keep valid behavior and transitions with an object's current state | Vending machine and ATM workflows |
| Observer / publisher–subscriber | Notify interested components after a successful domain change | Food delivery domain events and notification subscribers |
| Chain of Responsibility | Pass a request through ordered processors/handlers | Logger filter chain and ATM denomination handlers |
| Composite | Give leaves and containers a common tree interface | Files and directories in the in-memory file system |
| Repository | Keep lookup/storage mechanics behind a collection-like boundary | Splitwise and food-delivery application services |
| Dependency Injection | Supply replaceable policies, providers, or clocks | Scheduler retry policy and clock; ATM payment/bank dependencies |
| Producer–Consumer | Separate request production from a bounded worker execution pool | Task scheduler and notification dispatch |

These labels describe patterns present in the implementation. Other READMEs discuss factories, adapters, sagas, and distributed infrastructure as possible extensions; those concepts are not counted as implemented patterns unless the code realizes them.

## 06. Architecture and Design Methodology

![Engineering workflow from requirements to documentation](assets/readme/architecture-workflow.svg)

The recurring design process is:

1. **Extract requirements and invariants.** Clarify actors, valid operations, failure cases, and what must never become inconsistent.
2. **Model the domain.** Identify entities, value objects, state, identity, and object relationships.
3. **Assign responsibilities.** Keep policy decisions, state transitions, persistence abstractions, and orchestration understandable.
4. **Choose structures and algorithms.** Use a list, hash map, queue, heap, tree, graph, or interval model because its operations fit the workload.
5. **Select patterns selectively.** Introduce a replaceable policy or state object where behavior varies; avoid pattern-shaped ceremony for one stable rule.
6. **Define synchronization and error semantics.** State which operations are atomic, what is retried, and what a failure leaves behind.
7. **Test behavior and invariants.** Cover valid flows, rejected operations, boundaries, concurrency where applicable, and deterministic reference models.
8. **Document costs and trade-offs.** Explain expected complexity, assumptions, and what a production deployment would still need.

## 07. Concurrency and Thread Safety

![Synchronization boundaries used by selected systems](assets/readme/concurrency-models.svg)

Thread synchronization is implemented in **12** systems: ATM, car rental, elevator, food delivery, in-memory file system, logger, movie booking, notification, rate limiter, ride booking, Splitwise, and task scheduler. The mechanism and lock boundary differ by project. The other eight are deterministic in-memory examples without a claim of thread safety.

| Example | Shared state protected | Concurrency design documented in the project |
|---|---|---|
| Task Scheduler | Task records, heaps, status transitions and pending capacity | Condition lock serializes admission/acquisition; callable runs outside the lock; workers use a bounded pool |
| ATM / Splitwise | Accounts, cash, ledgers and idempotency records | Critical financial check-and-update path is synchronized and tested with actual threads |
| Food Delivery / Movie Booking | Checkout, status transitions, seats, payment/idempotency state | Atomic state transition and reservation boundaries; provider callbacks are not performed under domain locks where specified |
| Car Rental / Elevator / Ride Booking | Availability, assignments, request registries | Atomic check-and-assign protects capacity and duplicate handling |
| Rate Limiter | Per-client algorithm state and quota metrics | Quota check and consumption happen in the protected operation |
| File System / Logger / Notifications | Tree mutation, handler records, delivery queue state | Locks protect mutations and queue/worker coordination |

The tests use barriers, events, and real threads where requested. Passing these tests demonstrates the exercised guarantees, not distributed locking or process-wide coordination. Python's in-memory locks do not coordinate multiple processes or machines.

## 08. Data Structures and Algorithmic Complexity

![Selected verified complexity examples](assets/readme/complexity-dashboard.svg)

| Operation | Structure / algorithm | Time | Space / qualification |
|---|---|---:|---|
| LRU `get` / `put` | Dictionary + doubly linked list | O(1) average | O(capacity) |
| LFU `get` / `put` | Key map + frequency buckets + linked lists | O(1) average | O(capacity) |
| Snake and Ladder minimum throws | BFS over board-position graph | O(V + E) | O(V), with jump preprocessing documented separately |
| Car rental weighted interval choice | Sort + predecessor search + dynamic programming | O(n log n) | O(n) |
| Task Scheduler ready/delayed queue update | Binary heaps | O(log n) per push/pop | O(n) queued entries; stale entries are compacted |
| File system path resolution | Child maps traversed by path component | O(d) expected map steps | O(d) temporary path components; `d` is component count |

These are asymptotic costs under the data structures and assumptions in the implementations. Hash operations are average-case; system-level READMEs define operation-specific costs and edge conditions.

## 09. Testing and Reliability

![Testing progression and test-run result](assets/readme/testing-strategy.svg)

The historical local audit ran `python -m unittest discover -s tests -v` from each of the 20 project directories: **405 tests passed, none failed**. Separately, the [verified GitHub Actions run](https://github.com/snehapriy958/Object-Oriented-Design/actions/runs/50498311161) completed all eight jobs successfully. The jobs ran the independent system suites and repository compilation on both Ubuntu and Windows:

| Python version | Ubuntu | Windows |
|---|---|---|
| 3.10 | Passed | Passed |
| 3.11 | Passed | Passed |
| 3.12 | Passed | Passed |
| 3.13 | Passed | Passed |

Tests include domain behavior, invalid input, boundary conditions, lifecycle transitions, data-structure invariants, and—within the 12 synchronized systems—selected concurrent operations. Seeded model tests are used where a simple reference implementation can check many operations deterministically.

To reproduce a project suite, use the command in [Getting started](#11-getting-started). The count is a run result; this repository has not been audited for a coverage percentage, mutation score, or formal proof.

## 10. Repository Structure

```text
.
├── assets/
│   └── readme/
│       ├── architecture-workflow.svg
│       ├── complexity-dashboard.svg
│       ├── concurrency-models.svg
│       ├── design-pattern-atlas.svg
│       ├── engineering-metrics.svg
│       ├── engineering-philosophy.svg
│       ├── engineering-roadmap.svg
│       ├── footer.svg
│       ├── generate_graphics.py
│       ├── hero-banner.svg
│       ├── solid-principles.svg
│       ├── system-catalogue.svg
│       └── testing-strategy.svg
├── .github/
│   └── workflows/
│       └── ci.yml
├── LICENSE
├── scripts/
│   └── run_all_tests.py
├── atm-system/
├── car-rental-system/
├── chess/
├── elevator-system/
├── food-delivery-system/
├── in-memory-file-system/
├── lfu-cache/
├── library-management-system/
├── logger-system/
├── lru-cache/
├── movie-ticket-booking/
├── notification-system/
├── parking-lot-system/
├── rate-limiter/
├── ride-booking-system/
├── snake-and-ladder/
├── splitwise/
├── task-scheduler/
├── tic-tac-toe/
└── vending-machine/
```

Every system folder contains its own Python implementation, executable demonstration, tests, and detailed README. The graphics-generation script is a self-contained standard-library tool for reproducing the SVGs.

## 11. Getting Started

**Minimum supported version:** Python 3.10. The floor follows type syntax and standard-library APIs used by the implementations; the complete source tree parses at the Python 3.10 grammar level. The current local verification interpreter is Python 3.13.14.

### Clone and run

```powershell
git clone https://github.com/snehapriy958/Object-Oriented-Design.git
Set-Location 'Object-Oriented-Design'
python --version
```

The projects use the Python standard library; no package installation is required. From the repository root, run an individual demonstration or test suite by entering its folder:

```powershell
Set-Location .\lru-cache
python .\main.py
python -m unittest discover -s tests -v
Set-Location ..
```

Replace `lru-cache` with any catalogue directory. The checked-in demonstrations are each named `main.py`.

### Run every test suite independently

Run from the repository root on Bash, PowerShell, Windows, Linux, or macOS:

```text
python scripts/run_all_tests.py
```

The runner uses the current interpreter (`sys.executable`), launches one `unittest` subprocess per system with that system as its working directory, enforces a per-suite timeout, and prints actual per-system and aggregate counts. Pass `--timeout-seconds 900` to change the default 600-second limit.

### Regenerate the portfolio SVGs

```powershell
python .\assets\readme\generate_graphics.py
```

## 12. Engineering Learning Roadmap

![Progression from OOP foundations to engineering trade-offs](assets/readme/engineering-roadmap.svg)

Suggested study order:

1. Start with direct domain rules in Tic-Tac-Toe, Parking Lot, and Library Management.
2. Study encapsulated state transitions in Vending Machine, ATM, and booking workflows.
3. Compare strategies in Parking, Elevator, Rate Limiter, Car Rental, and Ride Booking.
4. Trace the data structures in LRU/LFU Cache, Snake and Ladder BFS, the file-system tree, and Task Scheduler heaps.
5. Read the concurrency sections of the scheduler, ATM, file system, Rate Limiter, and booking systems alongside their thread tests.
6. Finish by comparing the documented alternatives, failure models, and production extensions across projects.

## 13. Technical Interview Preparation

Project READMEs contain **1,244 documented interview question-and-answer entries** using a consistent numbered-question format. They range from OOP definitions and class boundaries to cache invariants, transaction safety, scheduling, concurrency, algorithm analysis, and production trade-offs. Use the systems to explain a design from requirements through an example trace, then discuss alternatives and what would change at production scale.

The repository is useful for practicing:

- **OOP / LLD:** entities, value objects, responsibilities, state and polymorphism.
- **Design patterns:** where a pattern removes a real conditional or dependency, and when it adds needless indirection.
- **Algorithms:** operation costs, edge cases, invariants, and alternative data structures.
- **Concurrency:** shared state, atomic transitions, lock scope, idempotency, and testing races.
- **System design:** service boundaries, failure semantics, observability, and persistence or distribution extensions.
- **Communication:** draw the UML/workflow diagram, justify a choice, dry-run a case, then state limitations.

## 14. Engineering Philosophy

![Design for clarity. Build for correctness. Test for confidence.](assets/readme/engineering-philosophy.svg)

The goal is not to use every pattern. It is to make the rules visible, keep invariants enforceable, select data structures for the operations that matter, and explain the boundary between a useful simulation and a production system.

## 15. About the Author

**Sneha Kumari** is an Artificial Intelligence and Machine Learning undergraduate interested in software engineering, system design, backend development, and AI engineering.

[GitHub profile: @snehapriy958](https://github.com/snehapriy958)

## 16. Footer

![Engineered by Sneha Kumari — Software Engineering, Object-Oriented Design, Low-Level System Design, Continuous Learning](assets/readme/footer.svg)

<div align="center">

**The System Design Engineering Lab**<br>
*Design. Build. Test. Engineer.*

**License:** This repository is licensed under the [MIT License](LICENSE). Copyright (c) 2026 Sneha Kumari.

</div>
