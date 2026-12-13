# Extensible Logger System

## 1. Project Overview

This project implements a small logging framework from scratch. It creates structured records with UTC timestamps, severity, logger name, message and context; filters records; then sends accepted records to console, file and in-memory handlers. Formatters are injected strategies. Handler output is protected by per-handler locks, and logger shutdown waits for active writes before closing resources.

## 2. Problem Statement

Applications need durable, searchable records of events and failures. Design a logger that supports five severity levels, configurable filtering, multiple destinations, custom rendering, thread-safe output and an explicit policy for handler failures. The framework must avoid Python's built-in `logging` module as its primary implementation.

## 3. Functional Requirements

- Support DEBUG, INFO, WARNING, ERROR and CRITICAL levels.
- Create structured records with timestamp, logger name, message and contextual metadata.
- Apply a logger-wide minimum level and independent handler minimum levels.
- Format records as human-readable text or JSON.
- Write to console, append-only file and memory destinations.
- Compose handlers in configured order; continue fan-out after a handler raises.
- Optionally raise after dispatch when a strict handler error policy is configured.
- Close handlers gracefully after active dispatches complete.

## 4. Non-Functional Requirements

- **Implemented:** thread-safe output for a shared handler instance, stable structured records, explicit close semantics, injected clock/formatter, severity filtering and diagnostic handler failure records.
- **Not implemented:** asynchronous queues, queue backpressure, file rotation, cross-process locking, remote/centralized transport, automatic sensitive-field redaction, distributed trace propagation, metrics export or guaranteed durability after process/power loss.

## 5. Assumptions and Business Rules

- Severity ordering is DEBUG < INFO < WARNING < ERROR < CRITICAL. A minimum level accepts that level and every more severe level.
- Logger filtering happens before handlers. Handler filtering is independent; a handler can be more restrictive but cannot receive a record rejected by the logger.
- Accepted records are broadcast to all handlers in registration order. A handler filtering a record does not prevent later handlers from seeing it.
- Filter-chain rejection stops the record before handler dispatch. Filter chain construction should finish before concurrent logging starts.
- Timestamps use an injected clock; the default clock returns timezone-aware UTC.
- Handler locks protect a single handler object's formatting/write/append critical section. Two separate handler objects targeting the same stream or file do not share a lock.
- Default failure behavior records handler errors and continues other handlers. Strict mode raises `HandlerDispatchError` after all handlers have been attempted.
- `Logger.close()` waits for in-flight dispatch, closes its configured handlers, and rejects later log calls. It owns the lifecycle of those handlers; shared handlers must only be closed after all logger users finish.

## 6. Approach and Design Thinking

### Why logging; logging versus print

Logging gives applications severity, timestamps, source names, structured context, filtering, destinations and lifecycle control. `print` is useful for quick local output but typically lacks filtering, metadata, consistent formatting, destination management, concurrency coordination and a way for tests or operations to inspect records. Logging is an operational interface, not just formatted text.

### Records and filtering

`LogRecord` captures the event once as structured data. Logger-wide filtering avoids creating handler output for low-severity events. A handler then applies its own threshold, allowing (for example) a console to show INFO while a file stores WARNING and above. Context is copied and exposed through a read-only mapping so top-level metadata cannot be changed after record creation.

### Chain of Responsibility versus handler broadcast

The implementation uses a chain of `LogFilter` objects. Each filter either rejects a record (stop) or forwards it to the next filter. This is Chain of Responsibility: an item moves through linked processors and any processor can stop it. After filters accept a record, the logger broadcasts it to every handler. Broadcasting is fan-out: every destination independently gets an opportunity to handle the record. A conventional chain of handlers where one handler consumes and prevents later handlers would be wrong for independent console/file/memory outputs.

### Formatting strategy and dependency injection

`LogFormatter` defines a formatting contract. `TextFormatter` and `JSONFormatter` are interchangeable strategies supplied to a handler. The logger receives its handlers, filters and clock through construction rather than creating I/O destinations internally. This is dependency injection; it also keeps the logger independent of concrete output details. The logger still uses the abstract `LogHandler` and `LogFilter` contracts for dispatch.

### Thread safety and lock scope

The shared resource is each handler's destination and any state it maintains. For one `MemoryHandler`, `FileHandler` or `ConsoleHandler` instance, `handle` acquires that handler's mutex, checks it is open, formats and writes/appends one complete record, then releases the lock. This prevents concurrent calls through that same handler object from interleaving its critical section. The logger condition protects handler configuration, failure diagnostics, active-dispatch accounting and shutdown. It does not serialize all output across handlers.

This is a per-process, per-handler-instance guarantee. It does not make separate handler objects targeting the same file safe together, nor does it coordinate multiple processes or machines. File `write()` plus flush under a Python lock is not an operating-system atomic transaction and cannot guarantee crash durability.

## 7. UML Class Diagram

```mermaid
classDiagram
    class Logger {
      +name: str
      +minimum_level: LogLevel
      -handlers: list[LogHandler]
      -filter_chain: LogFilter
      -condition: Condition
      -active_dispatches: int
      +log(level, message, **context) LogRecord?
      +add_handler(handler)
      +close()
    }
    class LogRecord {
      +timestamp: datetime
      +level: LogLevel
      +logger_name: str
      +message: str
      +context: Mapping
    }
    class LogFilter {
      <<abstract>>
      -next_filter: LogFilter
      +handle(record) LogRecord?
      +accept(record) bool
      +set_next(filter)
    }
    class LevelFilter
    class LogHandler {
      <<abstract>>
      +minimum_level: LogLevel
      +formatter: LogFormatter
      -lock: Lock
      +handle(record) bool
      +emit(record)
      +close()
    }
    class ConsoleHandler
    class FileHandler
    class MemoryHandler
    class LogFormatter {
      <<abstract>>
      +format(record) str
    }
    class TextFormatter
    class JSONFormatter
    class LogLevel {
      <<enumeration>>
      DEBUG
      INFO
      WARNING
      ERROR
      CRITICAL
    }
    Logger --> LogFilter : filters through
    Logger "1" o-- "0..*" LogHandler : broadcasts to
    Logger --> LogRecord : creates
    LogFilter <|-- LevelFilter
    LogFilter "1" --> "0..1" LogFilter : next
    LogHandler <|-- ConsoleHandler
    LogHandler <|-- FileHandler
    LogHandler <|-- MemoryHandler
    LogHandler --> LogFormatter : strategy
    LogFormatter <|-- TextFormatter
    LogFormatter <|-- JSONFormatter
    LogRecord --> LogLevel
```

## 8. Class-by-Class Explanation

| Class | Responsibility and relationships |
|---|---|
| `LogLevel` | Ordered `IntEnum` for severity comparisons. |
| `LogRecord` | Frozen structured event; validates core fields and copies context into a read-only top-level mapping. |
| `LogFormatter` | Formatting strategy interface. |
| `TextFormatter` | Formats text with a configurable field template and JSON-rendered context suffix. |
| `JSONFormatter` | Produces one JSON object per line, serializing unknown context objects with `str`. |
| `LogFilter` | Chain node; `accept` decides whether to stop or forward. |
| `LevelFilter` | Logger-wide minimum-level filter. |
| `LogHandler` | Applies handler-level threshold, locks, checks lifecycle and calls `emit`. |
| `ConsoleHandler` | Writes one formatted line to a stream (stdout by default) and flushes. |
| `FileHandler` | Owns a UTF-8 append stream and closes it safely. |
| `MemoryHandler` | Stores accepted structured records and exposes a thread-safe tuple snapshot. |
| `HandlerFailure` | Immutable diagnostic with failing handler name, exception class and message. |
| `HandlerDispatchError` | Strict-mode aggregate raised after all handlers have been attempted. |
| `Logger` | Creates records, applies filter chain, broadcasts in order, records failures and coordinates graceful shutdown. |

## 9. System Workflow

### Logging workflow

```mermaid
flowchart TD
    A[Logger receives level, message and context] --> B[Create structured LogRecord]
    B --> C[Logger-wide LevelFilter]
    C --> D{Any filter rejects?}
    D -- Yes --> E[Stop; no handlers called]
    D -- No --> F[Broadcast to handlers in registration order]
    F --> G{Handler threshold accepts?}
    G -- No --> H[Skip this handler]
    G -- Yes --> I[Acquire handler lock]
    I --> J[Format and write/append record]
    J --> K[Release lock]
    J -. exception .-> L[Record failure; continue to next handler]
    H --> M{More handlers?}
    K --> M
    L --> M
    M -- Yes --> F
    M -- No --> N[Return record or strict aggregate error]
```

### Filter Chain of Responsibility

```mermaid
flowchart LR
    R[LogRecord] --> F1[Minimum level filter]
    F1 -- accepted --> F2[Context or policy filter]
    F1 -- rejected --> STOP[Stop processing]
    F2 -- accepted --> DISPATCH[Broadcast to all handlers]
    F2 -- rejected --> STOP
```

### Handler write sequence

```mermaid
sequenceDiagram
    participant Logger
    participant Handler
    participant Lock as Handler mutex
    participant Sink as Output destination
    Logger->>Handler: handle(record)
    Handler->>Handler: apply handler threshold
    Handler->>Lock: acquire
    Handler->>Handler: formatter.format(record)
    Handler->>Sink: write complete formatted line
    Handler->>Sink: flush (console/file)
    Handler->>Lock: release
    Handler-->>Logger: delivered
```

### Concurrent logging workflow

```mermaid
flowchart TD
    T1[Thread 1] --> L[Logger active dispatch accounting]
    T2[Thread 2] --> L
    L --> H[Shared handler]
    H --> A[Acquire handler mutex]
    A --> C[Format and write one record]
    C --> R[Release mutex]
    R --> D[Next waiting record]
```

## 10. Implementation and Method-by-Method Explanation

- `LogRecord.__post_init__` validates timestamp, level, logger name, message and context, trims the logger name and copies context into a read-only mapping.
- `TextFormatter.__init__` validates template fields. `format` maps structured fields to text and appends deterministic JSON context when non-empty.
- `JSONFormatter.format` serializes timestamp, severity, logger name, message and context into one line.
- `LogFilter.set_next` appends to a linear chain and rejects cycles. `handle` validates the record, calls `accept`, stops on rejection, or forwards it.
- `LevelFilter.accept` compares the record severity against the configured logger threshold.
- `LogHandler.handle` rejects malformed inputs, skips below-threshold records, acquires its lock and calls `emit`. The lock encloses formatting/writing in each concrete handler.
- `ConsoleHandler.emit` writes and flushes one formatted line. It does not close stdout when its handler is closed.
- `FileHandler.emit` appends and flushes one line. `close` is idempotent and releases the owned stream under its lock.
- `MemoryHandler.emit` appends the structured record while the base handler lock is held. `records` takes the same lock and returns a tuple copy.
- `Logger.log` increments in-flight work under its condition, snapshots configured handlers, constructs a record, passes it through the filter chain and broadcasts accepted records. It catches each handler exception, records the failure and continues. Strict mode raises only after fan-out completes. A `finally` block decrements the in-flight count.
- `Logger.add_handler` updates handler configuration under the condition and refuses additions during shutdown.
- `Logger.close` prevents new dispatches, waits for active calls to finish, then closes every handler. A close error is recorded and does not prevent other handlers from closing.
- Convenience methods `debug`, `info`, `warning`, `error` and `critical` call `log` with their corresponding enum.

### Handler chain versus handler list

Filters are linked because a rejection can terminate processing. Handlers are held in a list because each output is independent and should receive the record if its own level threshold accepts it. Handler order defines processing order, but one handler's successful delivery does not consume the record.

## 11. Detailed Dry Runs

### Scenario 1: Logger severity filtering

Logger minimum is INFO and a DEBUG-level memory handler is attached.

| Submitted record | Logger filter decision | Reaches handler? | Reason |
|---|---|---|---|
| DEBUG | Rejected | No | Below INFO |
| INFO | Accepted | Yes | Meets minimum |
| WARNING | Accepted | Yes | More severe than INFO |
| ERROR | Accepted | Yes | More severe than INFO |
| CRITICAL | Accepted | Yes | More severe than INFO |

Logger filtering happens once before any handler; no handler can recover a record rejected at this stage.

### Scenario 2: Multiple handlers

Assume logger minimum DEBUG, Console minimum INFO, File minimum WARNING, and Memory minimum DEBUG.

| Record level | Logger chain | Console | File | Memory |
|---|---|---|---|---|
| DEBUG | Pass | Filtered | Filtered | Receives |
| INFO | Pass | Receives | Filtered | Receives |
| WARNING | Pass | Receives | Receives | Receives |
| ERROR | Pass | Receives | Receives | Receives |
| CRITICAL | Pass | Receives | Receives | Receives |

For each accepted record the logger calls handlers in registration order. A handler-level rejection only skips that destination; fan-out continues.

### Scenario 3: Structured JSON

Given a fixed clock and `logger.info("payment authorized", order_id=42, currency="INR")`, `LogRecord` is created first. `JSONFormatter` then renders:

```json
{"context": {"currency": "INR", "order_id": 42}, "level": "INFO", "logger_name": "payments", "message": "payment authorized", "timestamp": "2026-02-03T04:05:06+00:00"}
```

The record is formatted independently by each handler's selected formatter. JSON formatting does not alter the original structured record.

### Scenario 4: Concurrent logging

| Stage | Shared resource / action |
|---|---|
| Race possibility | Several threads call `handle` on the same handler and could otherwise interleave bytes or corrupt a shared record list. |
| Critical section | Formatting and destination write/append for one record. |
| Acquire | `LogHandler.handle` acquires that handler instance's mutex. |
| Write | The formatter produces one line; the handler writes/appends and flushes it. |
| Release | Context-manager exit releases the mutex even if formatting/write raises. |
| Guarantee | Within one process and one shared handler instance, operations are serialized; other handler instances/processes are outside that mutex. |

The test starts multiple actual threads behind a `Barrier`, writes unique `(worker, sequence)` identifiers to shared memory and file handlers, joins all threads and verifies every identifier and JSON line. No sleep timing is used.

### Scenario 5: Handler failure

If handler A raises `OSError`, the logger records a `HandlerFailure` for A and continues to handler B. Default mode returns the record after fan-out. With `raise_handler_errors=True`, the logger raises `HandlerDispatchError` after B has been attempted; the exception contains the failures. This is a best-effort logging policy: the application is not silently told that every destination succeeded.

## 12. OOP Principles

- **Abstraction:** formatter, filter and handler base classes expose narrow contracts.
- **Encapsulation:** handlers own locks/resources, the logger owns dispatch configuration, and records expose immutable top-level context.
- **Inheritance:** concrete formatters, filters and handlers implement their respective abstract bases.
- **Polymorphism:** logger calls `handle` on each handler; handler calls its configured formatter's `format` method.
- **Composition:** logger composes a filter chain and handler list; a handler composes a formatter.
- **Association:** records flow through filters and handlers without being owned by them.

## 13. SOLID Principles

- **Single Responsibility:** records hold event data; filters decide admission; formatters render; handlers write; logger coordinates dispatch and lifecycle.
- **Open-Closed:** new output destinations, formatters and filters can be added through base contracts without changing the core dispatch algorithm.
- **Liskov Substitution:** concrete handlers, filters and formatters preserve their base contracts; handler failures are isolated at the dispatch boundary.
- **Interface Segregation:** each abstract interface has one focused operation (`accept`, `format`, `emit`).
- **Dependency Inversion:** the logger uses `LogHandler` and `LogFilter` abstractions; handlers use `LogFormatter`; concrete dependencies are injected.

## 14. Design Patterns

- **Chain of Responsibility:** `LogFilter.handle` forwards accepted records to the next filter or stops on rejection.
- **Strategy:** `TextFormatter` and `JSONFormatter` provide interchangeable formatting algorithms.
- **Composition / fan-out:** the logger broadcasts to multiple independent handlers; this is distinct from CoR because no handler consumes the record for the rest.
- **Dependency Injection:** handlers, filters and clock are supplied to `Logger`; formatter is supplied to a handler.

### Singleton trade-offs

This implementation deliberately does not make `Logger` a Singleton. A global singleton hides dependencies, complicates tests and application isolation, creates shared mutable configuration, and can make multi-tenant logger naming or lifecycle difficult. A registry/factory may reuse named loggers at an application boundary, while construction remains explicit here.

## 15. Time and Space Complexity

Let H be handler count, F filter count, and R the number of records retained by memory handlers. Formatting/output costs depend on message/context size B.

| Operation | Complexity | Notes |
|---|---:|---|
| Logger level/filter chain | O(F) | Chain traverses configured filters until rejection or end. |
| Broadcast dispatch | O(H) handler calls | Each handler does O(1) threshold comparison plus destination work. |
| Text/JSON format | O(B) | Serialization is proportional to output size. |
| Memory append | Amortized O(1) | Python list append; records use O(R) total storage. |
| File/console output | O(B) plus I/O | Flush adds destination-dependent latency. |
| Add handler | O(1) amortized | List append. |
| Close | O(H + active dispatch wait) | Attempts to close each handler after in-flight operations drain. |
| Logger memory | O(H + F) | Excludes handler buffers and record data. |

## 16. Edge Cases and Error Handling

- Invalid severity, logger name, message, timestamp, context, formatter field or handler/filter type is rejected.
- Handler thresholds filter independently. Logger-filtered records never reach handlers.
- A missing/corrupted record passed directly to a handler/filter raises `TypeError` instead of being partially written.
- Formatter and I/O exceptions are caught per handler, recorded and isolated so later handlers continue.
- Strict failure mode raises after the full fan-out attempt.
- Closed handlers reject direct writes. Closed/closing loggers reject new records.
- `Logger.close` waits for in-flight dispatches, closes every handler and records close failures; file close is idempotent.
- Context metadata is copied at the top level; nested objects are caller-owned and should be immutable or treated as snapshots.

## 17. Repository Structure

```text
logger-system/
├── README.md
├── logger_system.py
├── main.py
└── tests/
    └── test_logger_system.py
```

The implementation is one module because the interfaces and concrete handlers are compact and are independently instantiable. Tests use temporary directories and standard-library threading primitives.

## 18. How to Run

From this directory:

```bash
python main.py
```

## 19. Testing

```bash
python -m unittest discover -s tests -v
```

Tests cover severity levels, logger/handler filtering, console/file/memory output, text/JSON format, contextual metadata, multiple handler order, filter chain propagation/rejection, invalid and corrupted records, default/strict handler failure, cleanup and actual concurrent writes. Concurrency uses a barrier and joins, not sleeps. No test coverage percentage is claimed.

## 20. Example Input and Output

The demo sets the logger to INFO, adds an INFO console handler and a DEBUG memory handler, then submits DEBUG, INFO and ERROR records:

```text
2026-01-01T12:00:00+00:00 INFO checkout: order accepted {"order_id": 42}
2026-01-01T12:00:00+00:00 ERROR checkout: payment retry scheduled {"attempt": 2}
Memory handler retained 2 structured records.
```

DEBUG is rejected by the logger before either handler. The memory handler's lower threshold cannot override the logger minimum.

## 21. Design Trade-offs and Limitations

Synchronous handlers are simple and naturally apply backpressure by blocking the caller. Slow disk or console output increases request latency. Per-handler locks serialize writes to one handler but do not coordinate separate handler instances or processes targeting the same path. A thread crash/process crash may still lose buffered output. There is no rotation, retention, redaction, sampling, queue, batching, remote transport, parent logger propagation or formatter error fallback. Handler errors are retained in memory and that failure list is not bounded.

## 22. Future Improvements and Production Considerations

### Synchronous, asynchronous and queue-based logging

The current design is synchronous: the application thread filters, formats and writes. Synchronous output is easy to reason about but blocking I/O can hurt latency. An asynchronous design would enqueue records and use a producer-consumer worker to write batches. The producer may block, drop low-priority records, or apply bounded-queue backpressure when full; each policy affects reliability. A queue introduces shutdown/drain semantics, worker failure handling and ordering choices. It is not implemented here.

### Rotation, centralized logging and observability

File rotation limits disk usage by size/time and needs coordinated rename/reopen behavior; it is not implemented. Centralized systems ship records to services such as Elasticsearch or Grafana Loki for search/retention. OpenTelemetry can correlate logs with traces and metrics; this implementation has no exporter or trace context propagation. Correlation IDs can be supplied as context by callers.

Observability combines logs (event details), metrics (numeric aggregates such as error rate/latency), and traces (causal spans across services). They complement one another; logging every metric sample or using logs as a tracing system is inefficient.

### Sensitive data and performance

Do not place passwords, tokens, payment data or personal information in messages/context. This implementation does not redact fields, so callers must scrub before logging; production systems should apply allowlists/redaction before formatters and restrict access/retention. Logging has costs for record allocation, locks, formatting, serialization, flushes and storage. Avoid expensive context construction for filtered debug events by checking level before computing it, sampling high-volume events and measuring overhead.

### Atomic writes and lock granularity

The handler mutex protects a critical section for threads sharing one handler object. It does not provide cross-process atomicity, durable commit, or safety if multiple handler instances write the same destination. A process-wide shared lock/central writer or OS-level coordination would be needed for those cases. Keeping locks per handler avoids serializing unrelated destinations globally; each handler still serializes its own output.

### Production logging architecture

A production pipeline commonly has application APIs, structured records, redaction/filtering, a bounded asynchronous queue, batched exporters, local fallback, centralized storage, retention policies and dashboards/alerts. OpenTelemetry context can add trace/span IDs; correlation IDs connect records across requests. Elasticsearch/Loki are storage/search options, Grafana is commonly used for querying/visualization, and OpenTelemetry provides instrumentation/export conventions. None is integrated here.

## 23. Interview Questions and Answers

### Beginner

1. **Why use logging instead of print?** Logging adds levels, filtering, structured context, destinations and operational lifecycle behavior.
2. **What is a log level?** An ordered severity classification used to decide which events should be emitted.
3. **What does minimum INFO mean?** INFO and more severe records pass; DEBUG is rejected.
4. **What is a structured log record?** An event represented as fields rather than only a preformatted string.
5. **Why include timestamp and logger name?** They help order events and identify their emitting component.
6. **What is a handler?** A destination-specific component that filters and writes accepted records.

### Intermediate

7. **What is Chain of Responsibility here?** Filters forward accepted records through a chain and stop on rejection.
8. **How is handler broadcast different?** Every handler independently gets the record; one destination does not consume it for others.
9. **What is Strategy used for?** The handler delegates formatting to an interchangeable text or JSON formatter.
10. **What is dependency injection?** The caller supplies clock, handlers and filters instead of the logger constructing those dependencies.
11. **How do logger and handler thresholds differ?** Logger threshold is a global early filter; handler threshold is a destination-specific additional filter.
12. **Why keep the record structured until formatting?** Multiple handlers can render the same event differently without reparsing text.
13. **What happens when one handler fails?** The logger records the failure and continues other handlers; strict mode raises after fan-out.
14. **Why not make Logger a Singleton?** Global hidden state hurts isolation, testing, configuration and lifecycle management.
15. **How is context protected?** A top-level copy is wrapped in a read-only mapping; nested objects should be treated as caller-owned.
16. **What is the handler lock protecting?** Formatting and writing/appending to that handler's shared destination/state.

### Advanced concurrency and failure handling

17. **Does a Python lock make file writes atomic across processes?** No; it coordinates threads sharing that same lock object only.
18. **What race can occur without a handler lock?** Concurrent output can interleave or mutable handler state can be corrupted.
19. **Why not use one global lock?** It serializes unrelated destinations and increases contention; per-handler locks narrow the critical section.
20. **What does close wait for?** Logger in-flight dispatches, then it closes each configured handler.
21. **What if a thread is currently writing when close begins?** The active-dispatch count keeps close waiting until dispatch finishes.
22. **What if a handler close raises?** The failure is recorded and remaining handlers still receive close attempts.
23. **What is backpressure?** A mechanism that slows or rejects producers when a downstream queue/destination cannot keep up.
24. **Why might asynchronous logging lose records?** Bounded queues may drop, and abrupt termination may occur before queued records flush.
25. **How would you design queue shutdown?** Stop accepting, drain or explicitly discard pending records, join workers and close destinations with a timeout/policy.

### Production and trade-offs

26. **What is log rotation?** Closing/renaming or segmenting output by size/time to bound disk use and retention.
27. **How do logs differ from metrics and traces?** Logs describe events, metrics aggregate numeric behavior, and traces connect causal spans across components.
28. **What is a correlation ID?** A request identifier propagated through services to associate related log records.
29. **How should secrets be handled?** Avoid logging them and apply field-level allowlists/redaction before storage.
30. **How would this integrate with Elasticsearch or Loki?** Add an exporter handler, define retries/buffering and secure transport; neither backend is part of this implementation.
31. **What does OpenTelemetry add?** Common instrumentation and context/export conventions for traces, metrics and correlated logs.
32. **How can logging overhead be reduced?** Filter early, avoid eager debug context construction, batch asynchronously where acceptable and measure serialization/I/O cost.
33. **Why does synchronous logging block?** The caller performs formatting and destination I/O before returning.
34. **How could multiple processes safely write one file?** Use a single collector process, IPC queue, OS-level file lock or centralized logging service.
35. **What if JSON context contains an unsupported object?** The current formatter converts unknown values with `str`; production schemas may instead reject or normalize them.
36. **Does the framework guarantee durability?** No; flush is not equivalent to fsync or remote durable acknowledgement.
