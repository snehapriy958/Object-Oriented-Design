"""In-memory, multi-channel notification dispatch with retries and idempotency."""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from types import MappingProxyType
from typing import Any, Callable, Iterable, Mapping, Optional
from uuid import uuid4


class NotificationError(Exception):
    """Base class for notification domain errors."""


class TransientDeliveryError(NotificationError):
    """A delivery failure that may succeed on a later attempt."""


class PermanentDeliveryError(NotificationError):
    """A delivery failure that should not be retried unchanged."""


class TemplateRenderError(NotificationError):
    """Raised when a template is missing required contextual data."""


class ChannelType(Enum):
    EMAIL = "email"
    SMS = "sms"
    PUSH = "push"


class DeliveryStatus(Enum):
    PENDING = "pending"
    RETRY_SCHEDULED = "retry_scheduled"
    DELIVERED = "delivered"
    FAILED_PERMANENT = "failed_permanent"
    FAILED_RETRY_EXHAUSTED = "failed_retry_exhausted"


class FailureKind(Enum):
    TRANSIENT = "transient"
    PERMANENT = "permanent"


@dataclass(frozen=True)
class Event:
    """Published event and payload. `idempotency_key` identifies duplicate publishes."""

    event_id: str
    event_type: str
    payload: Mapping[str, Any]
    idempotency_key: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.event_id, str) or not self.event_id.strip():
            raise ValueError("Event ID cannot be empty.")
        if not isinstance(self.event_type, str) or not self.event_type.strip():
            raise ValueError("Event type cannot be empty.")
        if not isinstance(self.payload, Mapping):
            raise ValueError("Event payload must be a mapping.")
        key = self.event_id if self.idempotency_key is None else self.idempotency_key
        if not isinstance(key, str) or not key.strip():
            raise ValueError("Event idempotency key cannot be empty.")
        object.__setattr__(self, "event_id", self.event_id.strip())
        object.__setattr__(self, "event_type", self.event_type.strip())
        object.__setattr__(self, "idempotency_key", key.strip())
        object.__setattr__(self, "payload", MappingProxyType(dict(self.payload)))


class User:
    """Registered recipient with destinations and per-event channel preferences."""

    def __init__(self, user_id: str, name: str,
                 destinations: Optional[Mapping[ChannelType, str]] = None,
                 preferences: Optional[Mapping[str, Iterable[ChannelType]]] = None) -> None:
        if not user_id or not user_id.strip():
            raise ValueError("User ID cannot be empty.")
        if not name or not name.strip():
            raise ValueError("User name cannot be empty.")
        self.user_id = user_id.strip()
        self.name = name.strip()
        self._lock = threading.RLock()
        self._destinations: dict[ChannelType, str] = {}
        self._preferences: dict[str, frozenset[ChannelType]] = {}
        for channel, destination in (destinations or {}).items():
            self.set_destination(channel, destination)
        for event_type, channels in (preferences or {}).items():
            self.set_preferences(event_type, channels)

    def set_destination(self, channel: ChannelType, destination: str) -> None:
        if not isinstance(channel, ChannelType):
            raise ValueError("Destination channel must be a ChannelType.")
        if not isinstance(destination, str) or not destination.strip():
            raise ValueError("Destination cannot be empty.")
        with self._lock:
            self._destinations[channel] = destination.strip()

    def destination_for(self, channel: ChannelType) -> Optional[str]:
        with self._lock:
            return self._destinations.get(channel)

    def set_preferences(self, event_type: str, channels: Iterable[ChannelType]) -> None:
        if not event_type or not event_type.strip():
            raise ValueError("Preference event type cannot be empty.")
        selected = frozenset(channels)
        if any(not isinstance(channel, ChannelType) for channel in selected):
            raise ValueError("Preferences must contain ChannelType values.")
        with self._lock:
            self._preferences[event_type.strip()] = selected

    def channels_for(self, event_type: str) -> frozenset[ChannelType]:
        with self._lock:
            return self._preferences.get(event_type.strip(), frozenset())


@dataclass(frozen=True)
class NotificationTemplate:
    """Channel-specific content templates for one event type."""

    template_id: str
    event_type: str
    channel: ChannelType
    body_template: str
    subject_template: str = ""
    title_template: str = ""

    def __post_init__(self) -> None:
        if (not isinstance(self.template_id, str) or not self.template_id.strip()
                or not isinstance(self.event_type, str) or not self.event_type.strip()):
            raise ValueError("Template ID and event type cannot be empty.")
        if not isinstance(self.channel, ChannelType):
            raise ValueError("Template channel must be a ChannelType.")
        if (not isinstance(self.body_template, str) or not self.body_template
                or not isinstance(self.subject_template, str)
                or not isinstance(self.title_template, str)):
            raise ValueError("Body template cannot be empty.")
        object.__setattr__(self, "template_id", self.template_id.strip())
        object.__setattr__(self, "event_type", self.event_type.strip())


class TemplateRenderer(ABC):
    """Strategy interface for rendering template fields from context."""

    @abstractmethod
    def render(self, template: NotificationTemplate,
               context: Mapping[str, Any]) -> Mapping[str, str]:
        """Return rendered fields such as body, subject or title."""


class FormatTemplateRenderer(TemplateRenderer):
    """Render standard Python brace placeholders; missing keys are explicit errors."""

    @staticmethod
    def _render_field(field_template: str, context: Mapping[str, Any]) -> str:
        try:
            return field_template.format_map(context)
        except KeyError as error:
            raise TemplateRenderError(f"Missing template parameter: {error.args[0]}") from error
        except (ValueError, IndexError) as error:
            raise TemplateRenderError(f"Invalid template expression: {error}") from error

    def render(self, template: NotificationTemplate,
               context: Mapping[str, Any]) -> Mapping[str, str]:
        rendered = {"body": self._render_field(template.body_template, context)}
        if template.subject_template:
            rendered["subject"] = self._render_field(template.subject_template, context)
        if template.title_template:
            rendered["title"] = self._render_field(template.title_template, context)
        return MappingProxyType(rendered)


@dataclass(frozen=True)
class DeliveryAttempt:
    """One-based attempt record; retry_index for backoff is zero-based."""

    attempt_number: int
    started_at: datetime
    completed_at: datetime
    success: bool
    failure_kind: Optional[FailureKind] = None
    failure_reason: Optional[str] = None
    retry_delay_seconds: Optional[float] = None
    scheduled_retry_at: Optional[datetime] = None
    stage: str = "provider"


class Notification:
    """Independent per-recipient/per-channel delivery record."""

    def __init__(self, notification_id: str, event_id: str, event_type: str,
                 recipient_user_id: str, channel: ChannelType, template_id: str,
                 context: Mapping[str, Any], idempotency_key: str) -> None:
        self.notification_id = notification_id
        self.event_id = event_id
        self.event_type = event_type
        self.recipient_user_id = recipient_user_id
        self.channel = channel
        self.template_id = template_id
        self.context = MappingProxyType(dict(context))
        self.idempotency_key = idempotency_key
        self._status = DeliveryStatus.PENDING
        self._attempts: list[DeliveryAttempt] = []
        self._lock = threading.RLock()

    @property
    def status(self) -> DeliveryStatus:
        with self._lock:
            return self._status

    @property
    def attempts(self) -> tuple[DeliveryAttempt, ...]:
        with self._lock:
            return tuple(self._attempts)

    def _append_attempt(self, attempt: DeliveryAttempt) -> None:
        with self._lock:
            self._attempts.append(attempt)

    def _set_status(self, status: DeliveryStatus) -> None:
        with self._lock:
            self._status = status


@dataclass(frozen=True)
class DeadLetterEntry:
    """Terminally failed channel delivery stored for inspection/replay."""

    notification_id: str
    channel: ChannelType
    attempt_count: int
    failure_reason: str
    final_status: DeliveryStatus
    idempotency_key: str


class DeadLetterQueue:
    """Thread-safe in-memory collection of terminal notification failures."""

    def __init__(self) -> None:
        self._entries: list[DeadLetterEntry] = []
        self._notification_ids: set[str] = set()
        self._lock = threading.Lock()

    def add(self, entry: DeadLetterEntry) -> bool:
        """Add once per notification; return False for a duplicate entry."""
        with self._lock:
            if entry.notification_id in self._notification_ids:
                return False
            self._notification_ids.add(entry.notification_id)
            self._entries.append(entry)
            return True

    @property
    def entries(self) -> tuple[DeadLetterEntry, ...]:
        with self._lock:
            return tuple(self._entries)


class NotificationRepository:
    """Atomic in-memory idempotency claim and delivery-record store."""

    def __init__(self) -> None:
        self._by_key: dict[str, Notification] = {}
        self._by_id: dict[str, Notification] = {}
        self._lock = threading.Lock()

    def create_if_absent(self, notification: Notification) -> tuple[Notification, bool]:
        """Atomically claim an idempotency key; exactly one caller is the creator."""
        with self._lock:
            existing = self._by_key.get(notification.idempotency_key)
            if existing is not None:
                return existing, False
            self._by_key[notification.idempotency_key] = notification
            self._by_id[notification.notification_id] = notification
            return notification, True

    def append_attempt(self, notification_id: str, attempt: DeliveryAttempt) -> None:
        with self._lock:
            self._by_id[notification_id]._append_attempt(attempt)

    def set_status(self, notification_id: str, status: DeliveryStatus) -> None:
        with self._lock:
            self._by_id[notification_id]._set_status(status)

    def get_by_key(self, idempotency_key: str) -> Optional[Notification]:
        with self._lock:
            return self._by_key.get(idempotency_key)

    def get(self, notification_id: str) -> Optional[Notification]:
        with self._lock:
            return self._by_id.get(notification_id)

    @property
    def notifications(self) -> tuple[Notification, ...]:
        with self._lock:
            return tuple(self._by_id.values())


class RetryPolicy(ABC):
    """Strategy interface for transient-failure retry decisions and delays."""

    @property
    @abstractmethod
    def max_retries(self) -> int:
        """Maximum retries after the initial delivery attempt."""

    @abstractmethod
    def should_retry(self, error: Exception, retries_performed: int) -> bool:
        """Return whether another attempt is allowed."""

    @abstractmethod
    def delay_for_retry(self, retry_index: int) -> float:
        """Return backoff delay; retry_index zero is the first retry."""


class ExponentialBackoffPolicy(RetryPolicy):
    """Bounded exponential backoff for transient provider failures."""

    def __init__(self, max_retries: int = 2, base_delay: float = 1.0,
                 max_delay: float = 30.0) -> None:
        if isinstance(max_retries, bool) or not isinstance(max_retries, int) or max_retries < 0:
            raise ValueError("max_retries must be a non-negative integer.")
        if (isinstance(base_delay, bool) or not isinstance(base_delay, (int, float))
                or base_delay < 0):
            raise ValueError("base_delay must be non-negative.")
        if (isinstance(max_delay, bool) or not isinstance(max_delay, (int, float))
                or max_delay < 0):
            raise ValueError("max_delay must be non-negative.")
        self._max_retries = max_retries
        self.base_delay = float(base_delay)
        self.max_delay = float(max_delay)

    @property
    def max_retries(self) -> int:
        return self._max_retries

    def should_retry(self, error: Exception, retries_performed: int) -> bool:
        return isinstance(error, TransientDeliveryError) and retries_performed < self.max_retries

    def delay_for_retry(self, retry_index: int) -> float:
        if isinstance(retry_index, bool) or not isinstance(retry_index, int) or retry_index < 0:
            raise ValueError("retry_index must be a non-negative integer.")
        return min(self.max_delay, self.base_delay * (2 ** retry_index))


class RetryWaiter(ABC):
    """Scheduling seam; production can wait while tests record without sleeping."""

    @abstractmethod
    def wait(self, delay_seconds: float) -> None:
        """Wait or schedule until the next retry is eligible."""


class ImmediateRetryWaiter(RetryWaiter):
    """Non-blocking simulation that records the delay but retries immediately."""

    def __init__(self) -> None:
        self.delays: list[float] = []
        self._lock = threading.Lock()

    def wait(self, delay_seconds: float) -> None:
        with self._lock:
            self.delays.append(delay_seconds)


class NotificationProvider(ABC):
    """Injected provider adapter; this project only supplies simulated providers."""

    @abstractmethod
    def send(self, destination: str, payload: Mapping[str, str],
             idempotency_key: str) -> None:
        """Deliver or raise a typed transient/permanent failure."""


@dataclass(frozen=True)
class ProviderCall:
    destination: str
    payload: Mapping[str, str]
    idempotency_key: str


class SimulatedProvider(NotificationProvider):
    """Thread-safe fake provider with a queued outcome per invocation."""

    def __init__(self, outcomes: Iterable[Optional[Exception]] = ()) -> None:
        self._outcomes = deque(outcomes)
        self._calls: list[ProviderCall] = []
        self._lock = threading.Lock()

    @property
    def calls(self) -> tuple[ProviderCall, ...]:
        with self._lock:
            return tuple(self._calls)

    def send(self, destination: str, payload: Mapping[str, str],
             idempotency_key: str) -> None:
        with self._lock:
            self._calls.append(ProviderCall(destination, MappingProxyType(dict(payload)),
                                            idempotency_key))
            outcome = self._outcomes.popleft() if self._outcomes else None
        if outcome is not None:
            raise outcome


class NotificationChannel(ABC):
    """Channel abstraction that validates destination and invokes a provider."""

    def __init__(self, provider: NotificationProvider) -> None:
        self.provider = provider

    @property
    @abstractmethod
    def channel_type(self) -> ChannelType:
        """Channel this adapter sends through."""

    @abstractmethod
    def payload(self, rendered: Mapping[str, str]) -> Mapping[str, str]:
        """Map generic rendered fields to channel-specific provider payload."""

    def deliver(self, user: User, rendered: Mapping[str, str],
                idempotency_key: str) -> None:
        destination = user.destination_for(self.channel_type)
        if not destination:
            raise PermanentDeliveryError(
                f"User {user.user_id} has no {self.channel_type.value} destination.")
        self.provider.send(destination, self.payload(rendered), idempotency_key)


class EmailChannel(NotificationChannel):
    @property
    def channel_type(self) -> ChannelType:
        return ChannelType.EMAIL

    def payload(self, rendered: Mapping[str, str]) -> Mapping[str, str]:
        return {"subject": rendered.get("subject", ""), "body": rendered["body"]}


class SMSChannel(NotificationChannel):
    @property
    def channel_type(self) -> ChannelType:
        return ChannelType.SMS

    def payload(self, rendered: Mapping[str, str]) -> Mapping[str, str]:
        return {"body": rendered["body"]}


class PushChannel(NotificationChannel):
    @property
    def channel_type(self) -> ChannelType:
        return ChannelType.PUSH

    def payload(self, rendered: Mapping[str, str]) -> Mapping[str, str]:
        return {"title": rendered.get("title", ""), "body": rendered["body"]}


class NotificationChannelCreator(ABC):
    """Factory Method Creator: subclasses choose a concrete channel class."""

    def __init__(self, provider: NotificationProvider) -> None:
        self.provider = provider

    @abstractmethod
    def create_channel(self) -> NotificationChannel:
        """Construct one channel implementation."""


class EmailChannelCreator(NotificationChannelCreator):
    def create_channel(self) -> NotificationChannel:
        return EmailChannel(self.provider)


class SMSChannelCreator(NotificationChannelCreator):
    def create_channel(self) -> NotificationChannel:
        return SMSChannel(self.provider)


class PushChannelCreator(NotificationChannelCreator):
    def create_channel(self) -> NotificationChannel:
        return PushChannel(self.provider)


class NotificationFactory:
    """Registry-backed Simple Factory that delegates to Factory Method creators."""

    def __init__(self, creators: Optional[Mapping[ChannelType, NotificationChannelCreator]] = None) -> None:
        self._creators: dict[ChannelType, NotificationChannelCreator] = {}
        for channel_type, creator in (creators or {}).items():
            self.register_creator(channel_type, creator)

    def register_creator(self, channel_type: ChannelType,
                         creator: NotificationChannelCreator) -> None:
        if not isinstance(channel_type, ChannelType):
            raise ValueError("Factory key must be a ChannelType.")
        if not isinstance(creator, NotificationChannelCreator):
            raise TypeError("Creator must implement NotificationChannelCreator.")
        self._creators[channel_type] = creator

    def create_channel(self, channel_type: ChannelType) -> NotificationChannel:
        if not isinstance(channel_type, ChannelType):
            raise ValueError("Channel type must be a ChannelType.")
        try:
            channel = self._creators[channel_type].create_channel()
        except KeyError as error:
            raise PermanentDeliveryError(
                f"No channel creator configured for {channel_type.value}.") from error
        if channel.channel_type is not channel_type:
            raise PermanentDeliveryError("Channel creator returned the wrong channel type.")
        return channel


@dataclass(frozen=True)
class PublishFailure:
    subscriber_id: str
    error_type: str
    message: str


@dataclass(frozen=True)
class PublishResult:
    event_id: str
    invoked_subscribers: tuple[str, ...]
    failures: tuple[PublishFailure, ...]


@dataclass(frozen=True)
class DispatchFailure:
    event_id: str
    user_id: str
    channel: ChannelType
    error_type: str
    message: str


class Subscriber(ABC):
    """Observer interface implemented by event consumers."""

    @property
    @abstractmethod
    def subscriber_id(self) -> str:
        """Stable ID used to deduplicate subscriptions."""

    @abstractmethod
    def on_event(self, event: Event) -> None:
        """Handle one published event."""


class EventPublisher:
    """Thread-safe event publisher with per-subscriber failure isolation."""

    WILDCARD = "*"

    def __init__(self) -> None:
        self._subscribers: dict[str, list[Subscriber]] = defaultdict(list)
        self._lock = threading.RLock()

    def subscribe(self, event_type: str, subscriber: Subscriber) -> None:
        if not event_type or not event_type.strip():
            raise ValueError("Subscription event type cannot be empty.")
        if not isinstance(subscriber, Subscriber):
            raise TypeError("Subscriber must implement Subscriber.")
        with self._lock:
            subscribers = self._subscribers[event_type.strip()]
            if all(existing.subscriber_id != subscriber.subscriber_id for existing in subscribers):
                subscribers.append(subscriber)

    def unsubscribe(self, event_type: str, subscriber_id: str) -> bool:
        event_type = event_type.strip()
        with self._lock:
            subscribers = self._subscribers.get(event_type, [])
            retained = [item for item in subscribers if item.subscriber_id != subscriber_id]
            changed = len(retained) != len(subscribers)
            self._subscribers[event_type] = retained
            return changed

    def publish(self, event: Event) -> PublishResult:
        """Notify matching observers; one subscriber exception does not stop others."""
        with self._lock:
            matching = list(self._subscribers.get(event.event_type, ()))
            matching.extend(self._subscribers.get(self.WILDCARD, ()))
        unique: dict[str, Subscriber] = {subscriber.subscriber_id: subscriber
                                        for subscriber in matching}
        invoked: list[str] = []
        failures: list[PublishFailure] = []
        for subscriber in unique.values():
            invoked.append(subscriber.subscriber_id)
            try:
                subscriber.on_event(event)
            except Exception as error:
                failures.append(PublishFailure(subscriber.subscriber_id,
                                               type(error).__name__, str(error)))
        return PublishResult(event.event_id, tuple(invoked), tuple(failures))


class NotificationService(Subscriber):
    """Observer that dispatches subscribed user notifications by preference."""

    def __init__(self, publisher: EventPublisher,
                 factory: NotificationFactory,
                 templates: Iterable[NotificationTemplate],
                 retry_policy: Optional[RetryPolicy] = None,
                 renderer: Optional[TemplateRenderer] = None,
                 repository: Optional[NotificationRepository] = None,
                 dead_letters: Optional[DeadLetterQueue] = None,
                 clock: Optional[Callable[[], datetime]] = None,
                 retry_waiter: Optional[RetryWaiter] = None) -> None:
        self.publisher = publisher
        self.factory = factory
        self.retry_policy = retry_policy or ExponentialBackoffPolicy()
        self.renderer = renderer or FormatTemplateRenderer()
        self.repository = repository or NotificationRepository()
        self.dead_letters = dead_letters or DeadLetterQueue()
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.retry_waiter = retry_waiter or ImmediateRetryWaiter()
        self._templates: dict[tuple[str, ChannelType], NotificationTemplate] = {}
        for template in templates:
            template_key = (template.event_type, template.channel)
            if template_key in self._templates:
                raise ValueError("Duplicate template for event type and channel.")
            self._templates[template_key] = template
        if not self._templates:
            raise ValueError("At least one notification template is required.")
        self._users: dict[str, User] = {}
        self._event_recipients: dict[str, set[str]] = defaultdict(set)
        self._lock = threading.RLock()
        self._dispatch_failures: list[DispatchFailure] = []
        self._failure_lock = threading.Lock()
        publisher.subscribe(EventPublisher.WILDCARD, self)

    @property
    def subscriber_id(self) -> str:
        return "notification-service"

    @property
    def dispatch_failures(self) -> tuple[DispatchFailure, ...]:
        with self._failure_lock:
            return tuple(self._dispatch_failures)

    def register_user(self, user: User) -> None:
        if not isinstance(user, User):
            raise TypeError("Only User instances can be registered.")
        with self._lock:
            if user.user_id in self._users:
                raise ValueError(f"User {user.user_id} is already registered.")
            self._users[user.user_id] = user

    def subscribe_user(self, user_id: str, event_type: str) -> None:
        if not event_type or not event_type.strip():
            raise ValueError("Event type cannot be empty.")
        with self._lock:
            if user_id not in self._users:
                raise KeyError(f"User {user_id} is not registered.")
            self._event_recipients[event_type.strip()].add(user_id)

    def unsubscribe_user(self, user_id: str, event_type: str) -> bool:
        with self._lock:
            recipients = self._event_recipients.get(event_type, set())
            existed = user_id in recipients
            recipients.discard(user_id)
            return existed

    def on_event(self, event: Event) -> None:
        with self._lock:
            recipient_ids = tuple(self._event_recipients.get(event.event_type, ()))
            users = [self._users[user_id] for user_id in recipient_ids]
        for user in users:
            for channel_type in sorted(user.channels_for(event.event_type),
                                       key=lambda channel: channel.value):
                try:
                    self._dispatch_one(event, user, channel_type)
                except Exception as error:
                    failure = DispatchFailure(event.event_id, user.user_id, channel_type,
                                              type(error).__name__, str(error))
                    with self._failure_lock:
                        self._dispatch_failures.append(failure)
                    key = f"{event.idempotency_key}:{user.user_id}:{channel_type.value}"
                    notification = self.repository.get_by_key(key)
                    if notification is not None and notification.status in (
                            DeliveryStatus.PENDING, DeliveryStatus.RETRY_SCHEDULED):
                        try:
                            now = self.clock()
                            self.repository.append_attempt(notification.notification_id,
                                DeliveryAttempt(len(notification.attempts) + 1, now, now,
                                                False, FailureKind.PERMANENT,
                                                failure.message, stage="dispatcher"))
                            self._put_in_dead_letter(notification,
                                DeliveryStatus.FAILED_PERMANENT, failure.message)
                        except Exception:
                            # Keep the diagnostic even if the injected clock or storage is
                            # unhealthy, then continue dispatching other channels.
                            pass

    def _dispatch_one(self, event: Event, user: User, channel_type: ChannelType) -> None:
        key = f"{event.idempotency_key}:{user.user_id}:{channel_type.value}"
        template = self._templates.get((event.event_type, channel_type))
        notification = Notification(
            str(uuid4()), event.event_id, event.event_type, user.user_id,
            channel_type, template.template_id if template else "<missing>",
            event.payload, key,
        )
        stored, created = self.repository.create_if_absent(notification)
        if not created:
            return
        if template is None:
            self._fail_before_delivery(stored, "No template configured for event/channel.")
            return
        try:
            channel = self.factory.create_channel(channel_type)
            rendered = self.renderer.render(template, event.payload)
        except PermanentDeliveryError as error:
            self._fail_before_delivery(stored, str(error))
            return
        except TemplateRenderError as error:
            self._fail_before_delivery(stored, str(error))
            return
        except Exception as error:
            self._fail_before_delivery(
                stored, f"Channel preparation failed: {type(error).__name__}: {error}")
            return

        self._deliver_with_retries(stored, user, channel, rendered)

    def _deliver_with_retries(self, notification: Notification, user: User,
                              channel: NotificationChannel,
                              rendered: Mapping[str, str]) -> None:
        retries_performed = 0
        attempt_number = 0
        while True:
            attempt_number += 1
            started = self.clock()
            try:
                channel.deliver(user, rendered, notification.idempotency_key)
            except PermanentDeliveryError as error:
                completed = self.clock()
                self.repository.append_attempt(notification.notification_id,
                    DeliveryAttempt(attempt_number, started, completed, False,
                                    FailureKind.PERMANENT, str(error)))
                self._put_in_dead_letter(notification, DeliveryStatus.FAILED_PERMANENT,
                                         str(error))
                return
            except TransientDeliveryError as error:
                completed = self.clock()
                if self.retry_policy.should_retry(error, retries_performed):
                    delay = self.retry_policy.delay_for_retry(retries_performed)
                    scheduled = completed + timedelta(seconds=delay)
                    self.repository.append_attempt(notification.notification_id,
                        DeliveryAttempt(attempt_number, started, completed, False,
                                        FailureKind.TRANSIENT, str(error), delay,
                                        scheduled, "provider"))
                    self.repository.set_status(notification.notification_id,
                                                DeliveryStatus.RETRY_SCHEDULED)
                    self.retry_waiter.wait(delay)
                    retries_performed += 1
                    continue
                self.repository.append_attempt(notification.notification_id,
                    DeliveryAttempt(attempt_number, started, completed, False,
                                    FailureKind.TRANSIENT, str(error)))
                self._put_in_dead_letter(
                    notification, DeliveryStatus.FAILED_RETRY_EXHAUSTED, str(error))
                return
            except Exception as error:
                completed = self.clock()
                reason = f"Unexpected provider error: {type(error).__name__}: {error}"
                self.repository.append_attempt(notification.notification_id,
                    DeliveryAttempt(attempt_number, started, completed, False,
                                    FailureKind.PERMANENT, reason))
                self._put_in_dead_letter(notification, DeliveryStatus.FAILED_PERMANENT, reason)
                return
            completed = self.clock()
            self.repository.append_attempt(notification.notification_id,
                DeliveryAttempt(attempt_number, started, completed, True))
            self.repository.set_status(notification.notification_id, DeliveryStatus.DELIVERED)
            return

    def _fail_before_delivery(self, notification: Notification, reason: str) -> None:
        now = self.clock()
        self.repository.append_attempt(notification.notification_id,
            DeliveryAttempt(1, now, now, False, FailureKind.PERMANENT,
                            reason, stage="preparation"))
        self._put_in_dead_letter(notification, DeliveryStatus.FAILED_PERMANENT, reason)

    def _put_in_dead_letter(self, notification: Notification,
                            status: DeliveryStatus, reason: str) -> None:
        self.repository.set_status(notification.notification_id, status)
        self.dead_letters.add(DeadLetterEntry(
            notification.notification_id, notification.channel,
            len(notification.attempts), reason, status, notification.idempotency_key,
        ))
