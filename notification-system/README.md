# Notification System

## 1. Project Overview

This project demonstrates an in-memory, event-driven notification service with email, SMS and push channels. It registers users and their preferences, subscribes recipients to event types, renders channel-specific templates, calls injected simulated providers, retries transient errors with bounded exponential backoff, records per-channel status/attempts and dead-letters terminal failures. It makes no real network calls.

## 2. Problem Statement

When an application event occurs, notify the interested users through the channels they have enabled. The system must keep delivery channels independent, avoid duplicate attempts for the same recipient/channel/event key, classify failures, retry only transient ones, preserve delivery history and isolate failing subscribers or channels.

## 3. Functional Requirements

- Register users with email, phone and/or push destinations.
- Store per-event channel preferences and event subscriptions.
- Publish typed events to observers and notify matching subscribed users.
- Select channels dynamically, create the correct channel adapter and render templates with event context.
- Track each recipient/channel delivery independently.
- Retry transient provider errors with bounded exponential backoff; do not retry permanent errors.
- Store terminal failures in an in-memory dead-letter queue.
- Prevent duplicate recipient/channel deliveries under repeated or concurrent submissions with an idempotency key.
- Inject providers, renderer, clock, retry policy and retry waiter.

## 4. Non-Functional Requirements

- **Implemented:** thread-safe subscription snapshots, atomic in-memory idempotency claims, isolated observer/handler failures, deterministic fake providers and clocks, immutable top-level event/notification context.
- **Not implemented:** durable queues or idempotency, real delivery, distributed coordination, guarantees across process restarts, exactly-once delivery, persistent dead-letter replay, rate limiting, circuit breakers, metrics or tracing export.

## 5. Assumptions and Business Rules

- Preferences are opt-in per event type. A subscribed user with no preference for a channel receives no notification on that channel.
- Event publication uses a stable caller-provided idempotency key, or defaults it to `event_id`.
- Delivery idempotency key scope is `event idempotency key + recipient user ID + channel`. Email, SMS and push are independent deliveries and independent statuses.
- A duplicate key is suppressed once a record is claimed, including while its first delivery is still running. A failed record remains claimed; replay requires a new/explicit administrative workflow, not implemented here.
- Attempt numbers start at 1 for the initial preparation/provider attempt. `max_retries` counts attempts after the initial one; total provider attempts are at most `1 + max_retries`.
- The backoff retry index is zero-based: retry index 0 is the first retry after failed attempt 1. Delay is `min(max_delay, base_delay × 2^retry_index)`.
- `ImmediateRetryWaiter` records the calculated delay and proceeds immediately for this deterministic synchronous simulation. A real scheduler/waiter can be injected. Tests do not sleep.
- Template formatting uses Python brace fields. Missing fields are permanent preparation failures and go to the dead-letter queue without contacting a provider.
- `SimulatedProvider` is the only concrete provider in the demo/tests. It records each call and can raise typed failures from a deterministic outcome queue.

## 6. Approach and Design Thinking

### From a naive design to the model

A naive function might have a switch on `email`/`sms`/`push`, format strings inline, call a provider and retry in one method. As channels, user choices and failure modes grow, this couples event selection, formatting, provider APIs and recovery. A separate function per channel still duplicates lifecycle and retry logic.

The design separates event publication, subscription, recipient preference, channel creation, formatting, provider invocation, retry decisions and persistence of delivery state. Requirements map to `Event`, `Subscriber`, `User`, `Notification`, `NotificationTemplate`, `NotificationChannel`, `NotificationProvider`, `RetryPolicy`, `NotificationRepository` and `DeadLetterQueue`. Channel state is per notification rather than one global event status because one channel can succeed while another fails.

### Event-driven architecture and Observer

An event describes something that already happened (for example, an order confirmation). An event publisher keeps a one-to-many relationship with subscribers. The publisher does not need to know how each subscriber handles an event; it invokes `on_event`. This is the Observer / publisher-subscriber relationship. The `NotificationService` subscribes as a wildcard observer and filters recipients by user event subscriptions. A failing observer is captured in `PublishResult` while others continue.

This is an in-process synchronous event bus, not a durable message broker. The publishing thread invokes observers before `publish` returns. If the process exits, an event or in-flight delivery can be lost.

### Channel selection, factories and strategies

The user preference selects `ChannelType`. `NotificationFactory` looks up a creator. Each concrete `NotificationChannelCreator` overrides `create_channel()` to construct its corresponding channel, which is an actual Factory Method. The registry in `NotificationFactory` is also a Simple Factory-style lookup; it is not itself the Factory Method. Adding a channel requires a channel implementation and concrete creator, then registration; service dispatch remains unchanged.

Formatters/renderers and retry policies are strategies: the service receives `TemplateRenderer` and `RetryPolicy` interfaces, and each channel delegates provider delivery through a `NotificationChannel` adapter. These abstractions exist because rendering, backoff decisions and provider payloads vary independently.

### Reliability, idempotency and DLQ

Before provider invocation, the repository atomically claims the derived idempotency key and stores a PENDING record. Only the creator of the claim proceeds; duplicates return without dispatching. Each failure/success adds a `DeliveryAttempt` and updates that channel notification's status. Permanent failures and retry exhaustion create a `DeadLetterEntry` with notification ID, channel, attempt count, reason, final status and key.

The repository lock prevents concurrent duplicates inside this process. The in-memory claim is not durable and cannot resolve a crash after provider success but before status persistence. No exactly-once claim is made.

## 7. UML Class Diagram

```mermaid
classDiagram
    class User {
      +user_id: str
      +name: str
      -destinations: dict
      -preferences: dict
      +set_preferences(event_type, channels)
      +channels_for(event_type) frozenset
    }
    class Event {
      +event_id: str
      +event_type: str
      +payload: Mapping
      +idempotency_key: str
    }
    class Subscriber {
      <<abstract>>
      +subscriber_id str
      +on_event(event)
    }
    class EventPublisher {
      -subscribers: dict[event_type,list]
      +subscribe(event_type, subscriber)
      +unsubscribe(event_type, id)
      +publish(event) PublishResult
    }
    class NotificationService {
      -users: dict
      -event_recipients: dict
      -factory: NotificationFactory
      -renderer: TemplateRenderer
      -retry_policy: RetryPolicy
      +register_user(user)
      +subscribe_user(user_id,event_type)
      +on_event(event)
    }
    class Notification {
      +notification_id: str
      +recipient_user_id: str
      +channel: ChannelType
      +idempotency_key: str
      +status: DeliveryStatus
      +attempts: tuple[DeliveryAttempt]
    }
    class NotificationTemplate
    class NotificationRepository {
      -by_key: dict
      +create_if_absent(notification) tuple
      +get_by_key(key) Notification
    }
    class NotificationChannel {
      <<abstract>>
      +deliver(user, rendered, key)
    }
    class EmailChannel
    class SMSChannel
    class PushChannel
    class NotificationChannelCreator {
      <<abstract>>
      +create_channel() NotificationChannel
    }
    class NotificationFactory {
      -creators: dict
      +create_channel(channel_type) NotificationChannel
    }
    class NotificationProvider {
      <<abstract>>
      +send(destination,payload,key)
    }
    class RetryPolicy {
      <<abstract>>
      +should_retry(error,retries_performed) bool
      +delay_for_retry(retry_index) float
    }
    class ExponentialBackoffPolicy
    class TemplateRenderer {
      <<abstract>>
      +render(template,context) Mapping
    }
    class FormatTemplateRenderer
    class DeadLetterQueue {
      +add(entry) bool
      +entries tuple
    }
    EventPublisher --> Subscriber : notifies one-to-many
    Subscriber <|-- NotificationService
    NotificationService "1" o-- "0..*" User : registers
    NotificationService --> NotificationFactory : creates channels
    NotificationService --> NotificationRepository : claims idempotency
    NotificationService --> RetryPolicy : retries
    NotificationService --> TemplateRenderer : renders
    NotificationService --> DeadLetterQueue : terminal failures
    NotificationService "1" *-- "0..*" Notification : per-channel records
    NotificationChannel <|-- EmailChannel
    NotificationChannel <|-- SMSChannel
    NotificationChannel <|-- PushChannel
    NotificationFactory --> NotificationChannelCreator
    NotificationChannelCreator --> NotificationProvider
    RetryPolicy <|-- ExponentialBackoffPolicy
    TemplateRenderer <|-- FormatTemplateRenderer
```

## 8. Class-by-Class Explanation

| Class | Responsibility and relationships |
|---|---|
| `User` | Recipient destinations and per-event channel preference snapshots; protects changes with a lock. |
| `Event` | Immutable event ID/type/payload and external idempotency key. |
| `Subscriber` | Observer contract with stable subscriber ID and `on_event`. |
| `EventPublisher` | Thread-safe subscription registry, snapshot publishing, deduplication and per-subscriber exception isolation. |
| `NotificationService` | Observer that maps event subscriptions/preferences into independent per-channel delivery records. |
| `Notification` | Delivery state for one recipient and one channel, with idempotency key and attempt history. |
| `NotificationTemplate` | Channel-specific body and optional subject/title template for one event type. |
| `TemplateRenderer` / `FormatTemplateRenderer` | Rendering strategy; the concrete renderer raises a clear error for missing parameters. |
| `NotificationChannel` | Abstract destination/payload/provider adapter. `EmailChannel`, `SMSChannel`, and `PushChannel` build channel-specific payloads. |
| `NotificationProvider` / `SimulatedProvider` | Provider boundary and deterministic fake implementation; no network provider is included. |
| `NotificationChannelCreator` and concrete creators | Factory Method hierarchy; each creator constructs one channel implementation. |
| `NotificationFactory` | Registry-based selector that calls the appropriate creator. |
| `RetryPolicy` / `ExponentialBackoffPolicy` | Retry decision and bounded delay strategy. |
| `RetryWaiter` / `ImmediateRetryWaiter` | Scheduling seam. The current implementation records delay and does not block. |
| `DeliveryAttempt` | Immutable one-based attempt result, failure type, retry delay and stage. |
| `NotificationRepository` | Atomic in-memory idempotency-key claim and notification record index. |
| `DeadLetterQueue` | Thread-safe in-memory list of terminal failures, deduplicated by notification ID. |
| `PublishResult`, `PublishFailure`, `DeadLetterEntry`, `ProviderCall` | Immutable output/diagnostic values for publishing, delivery and tests. |

## 9. System Workflow

### Event publishing and subscription

```mermaid
sequenceDiagram
    participant Producer
    participant Publisher as EventPublisher
    participant Service as NotificationService
    participant User
    Producer->>Publisher: publish(Event)
    Publisher->>Publisher: snapshot event + wildcard subscribers
    Publisher->>Service: on_event(Event)
    Service->>Service: select subscribed user IDs
    Service->>User: read event channel preferences
    loop each enabled channel
        Service->>Service: claim per-channel idempotency key
    end
    Publisher-->>Producer: PublishResult / subscriber failures
```

### Notification dispatch

```mermaid
flowchart TD
    A[Event received] --> B[Find user subscriptions]
    B --> C[Read enabled channel preferences]
    C --> D[Derive event:user:channel idempotency key]
    D --> E{Repository claim new?}
    E -- No --> F[Suppress duplicate]
    E -- Yes --> G[Factory creates channel]
    G --> H[Find channel template and render context]
    H --> I{Preparation valid?}
    I -- No --> J[Permanent failure and DLQ]
    I -- Yes --> K[Invoke injected provider]
    K --> L{Outcome}
    L -- Success --> M[DELIVERED]
    L -- Permanent --> N[FAILED_PERMANENT and DLQ]
    L -- Transient with retries left --> O[Record delay and schedule retry]
    O --> K
    L -- Transient exhausted --> P[FAILED_RETRY_EXHAUSTED and DLQ]
```

### Observer and fan-out

```mermaid
flowchart LR
    E[EventPublisher] --> S1[Subscriber A]
    E --> S2[NotificationService]
    E --> S3[Subscriber C]
    S1 -. exception isolated .-> F[PublishResult failures]
    S2 --> U[Subscribed users]
    U --> C1[Email delivery record]
    U --> C2[SMS delivery record]
    U --> C3[Push delivery record]
```

## 10. Implementation and Method-by-Method Explanation

- `User.set_preferences` validates channel enums and stores a `frozenset`; `channels_for` returns a safe snapshot. `set_destination` and `destination_for` synchronize destination access.
- `FormatTemplateRenderer.render` formats body and optional subject/title with event payload context. Missing keys become `TemplateRenderError`.
- `NotificationChannel.deliver` resolves the user's channel destination, classifies a missing destination as permanent, converts rendered fields to provider payload and calls the injected adapter with the idempotency key.
- `NotificationFactory.register_creator` configures channel creation; `create_channel` calls the creator's Factory Method and verifies returned type.
- `EventPublisher.subscribe` deduplicates by subscriber ID. `unsubscribe` removes a subscriber. `publish` snapshots exact-type and wildcard observers, invokes each once, and records exceptions while continuing.
- `NotificationService.register_user`, `subscribe_user`, and `unsubscribe_user` manage recipients. `on_event` snapshots matching users, checks each user's channel preferences, and dispatches each channel independently.
- `_dispatch_one` derives `event-key:user-id:channel`, atomically claims it, fetches the template, creates the channel, renders, then delegates to retry processing. Existing keys stop before provider invocation.
- `_deliver_with_retries` records one-based provider attempts. For transient failure it asks the retry strategy, records the zero-based delay/index, calls the injected waiter, and retries within the bound. Permanent and exhausted errors update status and enter the DLQ. Success records DELIVERED.
- `_put_in_dead_letter` sets terminal status and records all required DLQ fields. `_fail_before_delivery` captures preparation errors as permanent failures.
- `NotificationRepository.create_if_absent` is the in-process atomic claim. `append_attempt` and `set_status` update that channel record.
- `DeadLetterQueue.add` stores a terminal entry once per notification; `entries` returns a tuple snapshot.

## 11. Detailed Dry Runs

### Scenario 1: Successful multi-channel delivery

Event `order_confirmed` has key `evt-42`; user U1 subscribes and enables email and push, but not SMS.

| Step | Action | Result |
|---|---|---|
| 1 | Publisher receives event | Calls wildcard NotificationService observer. |
| 2 | Service selects U1 | U1 is subscribed to `order_confirmed`. |
| 3 | Preferences checked | Email and push selected; SMS omitted. |
| 4 | Idempotency claim | Claims `evt-42:U1:email` and `evt-42:U1:push`. |
| 5 | Factory and templates | EmailCreator builds EmailChannel; PushCreator builds PushChannel; each gets its channel template. |
| 6 | Render | `{order_id}` becomes `ORD-42`; email subject/body and push title/body are produced. |
| 7 | Provider call | Injected email and push fakes each record one call. SMS provider receives none. |
| 8 | Status | Two independent notification records become DELIVERED with one successful attempt each. |

### Scenario 2: Transient failure then recovery

Email provider outcomes are transient failure, transient failure, success. Base delay is 1 second; cap is 5 seconds; `max_retries=2`.

| Provider attempt | Outcome | Retries already used | Retry index | Delay | Record result |
|---:|---|---:|---:|---:|---|
| 1 | Transient error | 0 | 0 | `min(5, 1×2⁰)=1s` | Attempt 1 saved; RETRY_SCHEDULED |
| 2 | Transient error | 1 | 1 | `min(5, 1×2¹)=2s` | Attempt 2 saved; RETRY_SCHEDULED |
| 3 | Success | 2 | — | — | Attempt 3 saved; DELIVERED |

The immediate test waiter records `[1, 2]` and does not sleep. Attempt numbers count provider calls; retry indexes count retries and begin at zero. Retry exhaustion would occur only after one initial call plus two retry calls.

### Scenario 3: Permanent failure

If the user has enabled email but has no email destination, channel delivery raises `PermanentDeliveryError`. The system records attempt 1 as permanent, sets FAILED_PERMANENT and stores a DLQ entry. Retrying unchanged cannot fix invalid/missing address data, so no retry is scheduled.

### Scenario 4: Duplicate event

The first publish with key `order-42` and U1/email claims `order-42:U1:email` and invokes the provider. A second publish with the same key derives the same channel key. `create_if_absent` returns the existing record with `created=False`; no second provider call is made. The scope allows the same event to independently deliver to another user or another channel.

### Scenario 5: Partial channel failure

Email, SMS and push each get a distinct key and record. If SMS raises a permanent error, its record becomes FAILED_PERMANENT and enters the DLQ. Email and push continue and become DELIVERED. One channel status never overwrites another.

### Scenario 6: Retry exhaustion

For transient errors with `max_retries=3`, provider calls are numbered 1 through 4. Failures 1, 2 and 3 schedule retry indexes 0, 1 and 2; failure 4 has no retry remaining. The record becomes FAILED_RETRY_EXHAUSTED and a DLQ entry stores its channel, four attempts, final reason, status and idempotency key.

## 12. OOP Principles

- **Abstraction:** providers, channels, subscribers, retry policies and renderers have interfaces.
- **Encapsulation:** provider specifics stay behind channel adapters; repository and event-bus maps remain private; preferences are read through methods.
- **Inheritance:** concrete channels, creators, retry policies, renderers and subscribers implement focused abstract contracts.
- **Polymorphism:** channel factory returns one of three concrete channels; retry and rendering calls dispatch to injected strategies.
- **Composition:** NotificationService owns collaborators; EventPublisher composes subscriber collections; NotificationRepository owns delivery records.
- **Association:** event subscribers, users, templates, providers and delivery records are linked by IDs/types rather than one monolithic object graph.

## 13. SOLID Principles

- **Single Responsibility:** publisher notifies observers; service routes; factory creates; channel adapts; provider sends; renderer formats; policy calculates retry; repository claims/stores; DLQ retains terminal failures.
- **Open-Closed:** a new channel can be added with a `NotificationChannel`, concrete `NotificationChannelCreator` and registry entry; service dispatch does not branch on each provider class. The enum and template configuration still need a new channel type.
- **Liskov Substitution:** concrete channels, creators, providers, renderers, retry policies and subscribers honor their interfaces; provider errors use typed transient/permanent exceptions.
- **Interface Segregation:** interfaces expose only their focused operation (`send`, `deliver`, `render`, `on_event`, retry decisions).
- **Dependency Inversion:** service accepts provider-backed factory, template renderer, retry strategy, clock, waiter, repository and DLQ abstractions rather than owning external integrations.

## 14. Design Patterns

### Observer

`EventPublisher` is the publisher and `Subscriber` objects are observers. It supports one-to-many event propagation and duplicate-safe subscription management. It snapshots subscribers before callbacks so callbacks do not run while the registry lock is held. Each subscriber exception is isolated. The NotificationService then selects subscribed users and channel preferences.

### Factory Method versus Simple Factory

`NotificationChannelCreator.create_channel()` is the Factory Method: concrete creator subclasses override the method to instantiate EmailChannel, SMSChannel or PushChannel. `NotificationFactory` is a registry/simple-factory selector that chooses which creator to use. Calling the registry alone a Factory Method would be imprecise; the GoF Factory Method is the overridable creator method.

### Strategy

- `RetryPolicy` allows bounded exponential backoff or another retry algorithm.
- `TemplateRenderer` allows brace formatting or a localization/strict renderer.
- Channel objects provide interchangeable delivery behavior through a common interface. They are selected by user preference and created by the factory.

The abstractions reflect independently varying decisions. The transport providers themselves are injected adapters, not hard-coded strategies.

## 15. Time and Space Complexity

Let S be matching subscribers, U subscribed users for an event, C enabled channels per user, A attempts per delivery, and B template/payload size.

| Operation | Complexity | Notes |
|---|---:|---|
| Subscribe/unsubscribe | O(S) | Lists are scanned by subscriber ID. |
| Publish observer fan-out | O(S) plus callback work | Snapshot and deduplication; callbacks execute synchronously. |
| User recipient selection | O(U) | Current service stores a set per event. |
| Channel dispatch | O(C × A × B) plus provider latency | At most `1 + max_retries` calls per enabled channel. |
| Idempotency claim | O(1) average | Dict lookup/insert under a lock; pathological hash worst case O(N). |
| Retry delay calculation | O(1) for bounded normal indexes | Exponent is computed arithmetically. |
| Dead-letter insert | O(1) average | Set membership plus list append. |
| Storage | O(N + A + D) | N notification records, A attempt records and D dead letters, plus users/templates/subscriptions. |

External provider latency is not bounded by these in-memory complexity figures. Synchronous dispatch makes publisher latency the sum of observer and delivery work.

## 16. Edge Cases and Error Handling

- Empty user/event/template identifiers and invalid preference channel values are rejected.
- Missing channel configuration or template is a permanent preparation failure and goes to DLQ.
- Missing template parameters are permanent; provider is not called.
- Missing destination is permanent; the channel delivery attempt records the failure.
- Transient errors retry only while `retries_performed < max_retries`; permanent errors never retry.
- Each channel gets its own notification and attempt history. One channel's failure does not change sibling channel status.
- Subscriber callback failures are returned in `PublishResult`; remaining subscribers still run.
- Duplicate event/channel keys are atomically claimed once per process.
- Provider call history includes failed calls in `SimulatedProvider`, allowing retry attempts to be inspected.
- Invalid or unknown exception types from a provider are treated as permanent rather than retried blindly.

## 17. Repository Structure

```text
notification-system/
├── README.md
├── notification_system.py
├── main.py
└── tests/
    └── test_notification_system.py
```

The implementation is self-contained because all domain abstractions and simulated adapters are small. Tests use fake providers, an injected fixed clock, an immediate retry waiter and real threads only for duplicate-claim concurrency.

## 18. How to Run

From this directory:

```bash
python main.py
```

## 19. Testing

```bash
python -m unittest discover -s tests -v
```

Tests cover user preferences, all channels, subscription operations, factory creation, rendering, missing parameters, transient/permanent failures, recovery, bounded retries, backoff cap, idempotency, channel independence, observer failure isolation, DLQ, attempt history, invalid configuration and simultaneous duplicate submissions. No external network and no sleep-based timing are used.

## 20. Example Input and Output

The demo publishes an order-confirmed event for a user who selected email and push but not SMS:

```text
Subscribers invoked: ('notification-service',)
email: delivered; attempts=1
push: delivered; attempts=1
Simulated email calls: 1
Simulated push calls: 1
Simulated SMS calls: 0
```

The fake providers record payloads in memory and do not contact external services.

## 21. Design Trade-offs and Limitations

This synchronous implementation is easy to follow and gives immediate status, but slow providers delay event publishing. The in-memory repository, event bus and DLQ disappear on restart. Idempotency claims coordinate threads in one process only. If an external provider accepts a request but the process crashes before recording success, a retry after restart may duplicate delivery. The retry waiter records/simulates delays rather than actually waiting. Failure reason storage is in memory and has no retention policy. There is no unsubscribe cleanup for empty event keys, rate limiting, circuit breaker, template versioning, localization, rendering sandbox or secret redaction.

## 22. Future Improvements and Production Integrations

### Queueing, acknowledgements and delivery semantics

A durable message queue can accept an event and acknowledge it only after persistence. A worker consumes, dispatches and acknowledges on success. At-most-once delivery avoids retries but can lose messages. At-least-once retries unacknowledged work but permits duplicates, so provider and consumer idempotency are required. Exactly-once processing across a database and external email/SMS/push provider is generally not guaranteed without cooperation/transactions across every boundary; practical systems use at-least-once plus idempotent effects.

### Broker and worker options

- **Redis:** can hold short-lived idempotency keys, queues/streams or rate-limit counters; persistence and eviction settings matter.
- **RabbitMQ:** routing keys and acknowledgements support work queues and retry/dead-letter exchanges.
- **Apache Kafka:** durable ordered partitions and consumer groups suit event streams; idempotency/offset commits still need coordination with delivery side effects.
- **Celery:** Python task workers can implement retry/backoff and scheduled tasks; task idempotency and broker semantics remain application responsibilities.
- **Amazon SQS:** managed queues with visibility timeout, redrive policy and DLQ; standard queues are at-least-once, so duplicates must be handled.
- **Firebase Cloud Messaging:** provider adapter for push tokens; tokens expire and provider responses need permanent/transient classification.
- **Email/SMS providers:** implement `NotificationProvider` adapters with authentication, quotas, webhook callbacks and provider-specific error mapping. No provider integration is included here.

### Transactional outbox and eventual consistency

If application state and event publication must agree, write the domain change and an outbox event in one database transaction. A relay publishes the outbox row and marks it sent. This avoids the dual-write gap where a transaction commits but publishing fails, or an event is published for a rolled-back transaction. Consumers remain idempotent because relays and brokers may redeliver. Delivery is eventually consistent: notification status may lag the original order transaction.

### Retry jitter, circuit breakers and backpressure

Exponential backoff reduces repeated load but synchronized clients can retry together. Add jitter such as randomizing a bounded interval around the computed delay. Circuit breakers temporarily stop calls to an unhealthy provider; rate limiters enforce quotas. A bounded producer-consumer queue supplies backpressure; the system must decide whether producers block, reject, or drop low-priority messages. These policies are conceptual extensions, not implemented.

### Horizontal scaling and observability

Partition work by recipient or idempotency key, use durable shared storage for claims and delivery status, and scale workers horizontally. Track queued count, delivered/failed rates by channel/provider, retry count, DLQ size, latency and duplicate suppression. Logs describe individual events, metrics aggregate behavior, and traces connect work across services. Correlation/trace IDs can be added to event context and propagated to provider callbacks. The current code exports none of these metrics/traces.

## 23. Interview Questions and Answers

### Beginner

1. **Why have a notification service?** It separates application events from channel-specific delivery and user preferences.
2. **What is an event?** A record that a domain fact occurred, carrying a type and contextual payload.
3. **What does Observer provide?** One publisher can notify many subscribers without knowing their concrete handling logic.
4. **What is a channel?** A delivery route such as email, SMS or push with its own destination and payload shape.
5. **Why use preferences?** They let recipients opt into channels per event class.
6. **What is a template?** A reusable content shape filled with event/user context at dispatch time.

### Intermediate patterns and reliability

7. **Where is Factory Method implemented?** In abstract `NotificationChannelCreator.create_channel` overridden by concrete creators; the registry selecting creators is a Simple Factory.
8. **What are the strategies?** Retry policy and template renderer; channel delivery also shares a polymorphic interface.
9. **Why inject providers?** Tests use deterministic fakes and production adapters can change without changing routing logic.
10. **What is transient failure?** A temporary condition such as timeout that may succeed on retry.
11. **What is permanent failure?** A condition such as invalid destination that should not be retried unchanged.
12. **How is backoff calculated?** `min(max_delay, base_delay × 2^retry_index)`, where the first retry index is zero.
13. **What does max_retries count?** Retries after the initial call; maximum provider calls are one plus that value.
14. **Why keep per-channel status?** One channel can fail while another succeeds for the same event and user.
15. **What is the DLQ for?** Retaining terminal failed deliveries for inspection, alerting and controlled replay.
16. **What is idempotency scope here?** One source event key, recipient and channel; sibling users/channels remain independent.
17. **Does an in-memory claim prevent duplicates across servers?** No; all workers need shared atomic durable storage.
18. **Does this guarantee exactly-once delivery?** No; provider success followed by process failure before status commit can cause a later duplicate.

### Advanced architecture and failure handling

19. **Why distinguish CoR from Observer?** CoR forwards one item through handlers that can stop it; Observer fans one event out to independent subscribers.
20. **What does the publisher return on subscriber failure?** A `PublishResult` containing per-subscriber failures while other observers still run.
21. **Why snapshot subscribers before callback?** It avoids holding the registry lock during arbitrary subscriber code and permits safe subscription changes.
22. **What is an outbox pattern?** Persist event intent in the same transaction as domain state, then relay it asynchronously.
23. **How do acknowledgements relate to at-least-once delivery?** A consumer acknowledges after work; failure before ack causes redelivery, so work must be idempotent.
24. **Why add jitter?** To prevent many clients from retrying in synchronized bursts.
25. **How does a circuit breaker help?** It temporarily stops calls to a failing provider, reducing wasted retries and protecting dependencies.
26. **What is backpressure?** A way to slow/reject producers when downstream capacity is exceeded.
27. **How would template rendering fail safely?** Validate required variables, classify the error as permanent, record it and dead-letter without calling provider.
28. **How would you support localized templates?** Resolve locale-specific template variants before rendering and version them explicitly.

### Production and scaling

29. **How could RabbitMQ be used?** Route events to channel workers, acknowledge successful processing and route terminal messages to a DLX.
30. **How does Kafka change the design?** Events are consumed by partitioned consumer groups; offset and delivery status commits need coordinated idempotency.
31. **What can SQS provide?** Managed queueing, visibility timeout and redrive/DLQ policies, while consumers still handle duplicate delivery.
32. **How would Celery fit?** Channel delivery can be a task with retry/countdown, but task IDs do not replace application idempotency.
33. **Where might Redis fit?** Shared short-lived idempotency/limiting state or queue primitives, with persistence and eviction caveats.
34. **How would FCM integrate?** Implement a push provider adapter, classify token errors and update invalid device tokens.
35. **What delivery metrics matter?** Per-channel success/failure rates, latency, retries, queue age, DLQ size and deduplication count.
36. **How do logs, metrics and traces differ?** Logs give event detail, metrics aggregate numeric signals, and traces correlate a causal request path.
37. **How do you scale horizontally?** Use durable shared claims/status, partitioned queues and idempotent workers, then add provider quotas/backpressure.
38. **How should sensitive data be handled?** Minimize context, redact before storage, restrict access and apply retention; this implementation does not redact.
39. **Why not make notification dispatch synchronous in production?** Provider latency couples request latency and outages; durable async workers isolate the user path.
40. **How would a DLQ message be replayed safely?** Inspect cause, correct configuration/data, retain or deliberately replace idempotency semantics, and replay with audit/limits.
