"""Deterministic tests for notification dispatch, retries and idempotency."""

import threading
import unittest
from datetime import datetime, timezone

from notification_system import (
    ChannelType, DeadLetterQueue, DeliveryStatus, EmailChannel, EmailChannelCreator,
    Event, EventPublisher, ExponentialBackoffPolicy, FailureKind,
    FormatTemplateRenderer, NotificationFactory, NotificationService,
    NotificationTemplate, PermanentDeliveryError, PushChannel, PushChannelCreator,
    SimulatedProvider, SMSChannel, SMSChannelCreator, Subscriber,
    TemplateRenderError, TransientDeliveryError, User,
)


NOW = datetime(2026, 4, 5, 6, 7, 8, tzinfo=timezone.utc)
EVENT = "order_confirmed"


def default_templates(event_type=EVENT):
    return [
        NotificationTemplate("email-template", event_type, ChannelType.EMAIL,
                             "Order {order_id} is confirmed.", "Confirmed {order_id}"),
        NotificationTemplate("sms-template", event_type, ChannelType.SMS,
                             "Order {order_id} confirmed."),
        NotificationTemplate("push-template", event_type, ChannelType.PUSH,
                             "Order {order_id} confirmed.", title_template="Order update"),
    ]


def build_system(outcomes=None, max_retries=2, max_delay=10.0,
                 destinations=None, preferences=None, templates=None,
                 retry_waiter=None):
    providers = {channel: SimulatedProvider((outcomes or {}).get(channel, ()))
                 for channel in ChannelType}
    factory = NotificationFactory({
        ChannelType.EMAIL: EmailChannelCreator(providers[ChannelType.EMAIL]),
        ChannelType.SMS: SMSChannelCreator(providers[ChannelType.SMS]),
        ChannelType.PUSH: PushChannelCreator(providers[ChannelType.PUSH]),
    })
    publisher = EventPublisher()
    policy = ExponentialBackoffPolicy(max_retries=max_retries,
                                      base_delay=1.0, max_delay=max_delay)
    service = NotificationService(
        publisher, factory, templates or default_templates(), retry_policy=policy,
        renderer=FormatTemplateRenderer(), clock=lambda: NOW,
        retry_waiter=retry_waiter,
    )
    user_destinations = {
        ChannelType.EMAIL: "ada@example.test",
        ChannelType.SMS: "+15551234567",
        ChannelType.PUSH: "token-1",
    } if destinations is None else destinations
    user_preferences = preferences if preferences is not None else {EVENT: set(ChannelType)}
    user = User("U1", "Ada", user_destinations, user_preferences)
    service.register_user(user)
    service.subscribe_user("U1", EVENT)
    return publisher, service, user, providers


def order_event(key="order-event-key", event_id="evt-1", payload=None):
    return Event(event_id, EVENT, payload or {"order_id": "O-9"}, key)


class TestSubscriber(Subscriber):
    def __init__(self, subscriber_id, callback):
        self._subscriber_id = subscriber_id
        self.callback = callback
        self.events = []

    @property
    def subscriber_id(self):
        return self._subscriber_id

    def on_event(self, event):
        self.events.append(event)
        self.callback(event)


class BrokenRetryWaiter:
    def wait(self, delay_seconds):
        raise RuntimeError("scheduler unavailable")


class NotificationSystemTests(unittest.TestCase):
    def test_user_registration_and_duplicate_prevention(self):
        _, service, user, _ = build_system(preferences={EVENT: {ChannelType.EMAIL}})
        with self.assertRaises(ValueError):
            service.register_user(user)

    def test_notification_preferences_select_channels(self):
        preferences = {EVENT: {ChannelType.EMAIL, ChannelType.PUSH}}
        publisher, service, _, providers = build_system(preferences=preferences)
        publisher.publish(order_event())
        self.assertEqual(len(providers[ChannelType.EMAIL].calls), 1)
        self.assertEqual(len(providers[ChannelType.PUSH].calls), 1)
        self.assertEqual(len(providers[ChannelType.SMS].calls), 0)
        self.assertEqual({n.channel for n in service.repository.notifications},
                         {ChannelType.EMAIL, ChannelType.PUSH})

    def test_email_sms_push_channel_delivery_and_factory_creation(self):
        providers = {channel: SimulatedProvider() for channel in ChannelType}
        factory = NotificationFactory({
            ChannelType.EMAIL: EmailChannelCreator(providers[ChannelType.EMAIL]),
            ChannelType.SMS: SMSChannelCreator(providers[ChannelType.SMS]),
            ChannelType.PUSH: PushChannelCreator(providers[ChannelType.PUSH]),
        })
        self.assertIsInstance(factory.create_channel(ChannelType.EMAIL), EmailChannel)
        self.assertIsInstance(factory.create_channel(ChannelType.SMS), SMSChannel)
        self.assertIsInstance(factory.create_channel(ChannelType.PUSH), PushChannel)
        self.assertEqual(factory.create_channel(ChannelType.EMAIL).channel_type,
                         ChannelType.EMAIL)

    def test_sms_successful_provider_delivery(self):
        publisher, service, _, providers = build_system(
            preferences={EVENT: {ChannelType.SMS}})
        publisher.publish(order_event())
        notification = service.repository.notifications[0]
        self.assertEqual(notification.status, DeliveryStatus.DELIVERED)
        self.assertEqual(providers[ChannelType.SMS].calls[0].payload["body"],
                         "Order O-9 confirmed.")

    def test_event_subscription_unsubscription_and_multiple_subscribers(self):
        publisher = EventPublisher()
        received = []
        first = TestSubscriber("first", lambda event: received.append(("first", event.event_id)))
        second = TestSubscriber("second", lambda event: received.append(("second", event.event_id)))
        publisher.subscribe("created", first)
        publisher.subscribe("created", second)
        publisher.subscribe("created", first)  # idempotent subscription
        result = publisher.publish(Event("e1", "created", {}))
        self.assertEqual(len(result.invoked_subscribers), 2)
        self.assertEqual(len(received), 2)
        self.assertTrue(publisher.unsubscribe("created", "first"))
        publisher.publish(Event("e2", "created", {}))
        self.assertEqual(len(first.events), 1)
        self.assertEqual(len(second.events), 2)
        self.assertFalse(publisher.unsubscribe("created", "first"))

    def test_notification_service_user_unsubscribe(self):
        publisher, service, _, providers = build_system(
            preferences={EVENT: {ChannelType.EMAIL}})
        self.assertTrue(service.unsubscribe_user("U1", EVENT))
        publisher.publish(order_event())
        self.assertEqual(providers[ChannelType.EMAIL].calls, ())

    def test_template_rendering_and_contextual_metadata(self):
        publisher, service, _, providers = build_system(
            preferences={EVENT: {ChannelType.EMAIL}})
        publisher.publish(order_event(payload={"order_id": "ORDER-52", "region": "west"}))
        notification = service.repository.notifications[0]
        self.assertEqual(notification.context["region"], "west")
        call = providers[ChannelType.EMAIL].calls[0]
        self.assertEqual(call.payload["subject"], "Confirmed ORDER-52")
        self.assertEqual(call.payload["body"], "Order ORDER-52 is confirmed.")

    def test_missing_template_parameter_is_permanent_and_dead_lettered(self):
        publisher, service, _, providers = build_system(
            preferences={EVENT: {ChannelType.EMAIL}})
        publisher.publish(order_event(payload={"wrong": "value"}))
        notification = service.repository.notifications[0]
        self.assertEqual(notification.status, DeliveryStatus.FAILED_PERMANENT)
        self.assertEqual(notification.attempts[0].failure_kind, FailureKind.PERMANENT)
        self.assertIn("order_id", notification.attempts[0].failure_reason)
        self.assertEqual(len(providers[ChannelType.EMAIL].calls), 0)
        self.assertEqual(service.dead_letters.entries[0].attempt_count, 1)

    def test_successful_delivery_attempt_history(self):
        publisher, service, _, providers = build_system(
            preferences={EVENT: {ChannelType.EMAIL}})
        publisher.publish(order_event())
        notification = service.repository.notifications[0]
        self.assertEqual(notification.status, DeliveryStatus.DELIVERED)
        self.assertEqual(len(notification.attempts), 1)
        self.assertTrue(notification.attempts[0].success)
        self.assertEqual(len(providers[ChannelType.EMAIL].calls), 1)
        self.assertEqual(service.dead_letters.entries, ())

    def test_transient_failures_retry_then_succeed_with_backoff(self):
        publisher, service, _, providers = build_system(
            outcomes={ChannelType.EMAIL: [TransientDeliveryError("busy"),
                                          TransientDeliveryError("busy again"), None]},
            max_retries=2, preferences={EVENT: {ChannelType.EMAIL}})
        publisher.publish(order_event())
        notification = service.repository.notifications[0]
        self.assertEqual(notification.status, DeliveryStatus.DELIVERED)
        self.assertEqual([attempt.attempt_number for attempt in notification.attempts], [1, 2, 3])
        self.assertEqual([attempt.retry_delay_seconds for attempt in notification.attempts],
                         [1.0, 2.0, None])
        self.assertEqual(service.retry_waiter.delays, [1.0, 2.0])
        self.assertEqual(len(providers[ChannelType.EMAIL].calls), 3)
        self.assertEqual(service.dead_letters.entries, ())

    def test_retry_policy_formula_and_maximum_delay(self):
        policy = ExponentialBackoffPolicy(max_retries=5, base_delay=2, max_delay=5)
        self.assertEqual([policy.delay_for_retry(index) for index in range(5)],
                         [2.0, 4.0, 5.0, 5.0, 5.0])
        self.assertEqual(policy.max_retries, 5)

    def test_permanent_provider_failure_is_not_retried(self):
        publisher, service, _, providers = build_system(
            outcomes={ChannelType.EMAIL: [PermanentDeliveryError("invalid address")]},
            preferences={EVENT: {ChannelType.EMAIL}})
        publisher.publish(order_event())
        notification = service.repository.notifications[0]
        self.assertEqual(notification.status, DeliveryStatus.FAILED_PERMANENT)
        self.assertEqual(len(notification.attempts), 1)
        self.assertEqual(len(providers[ChannelType.EMAIL].calls), 1)
        self.assertEqual(service.dead_letters.entries[0].failure_reason, "invalid address")

    def test_retry_exhaustion_enters_dead_letter_queue(self):
        publisher, service, _, _ = build_system(
            outcomes={ChannelType.EMAIL: [TransientDeliveryError("timeout") for _ in range(4)]},
            max_retries=3, preferences={EVENT: {ChannelType.EMAIL}})
        publisher.publish(order_event())
        notification = service.repository.notifications[0]
        self.assertEqual(notification.status, DeliveryStatus.FAILED_RETRY_EXHAUSTED)
        self.assertEqual(len(notification.attempts), 4)  # one initial plus three retries
        entry = service.dead_letters.entries[0]
        self.assertEqual(entry.attempt_count, 4)
        self.assertEqual(entry.final_status, DeliveryStatus.FAILED_RETRY_EXHAUSTED)

    def test_duplicate_event_same_idempotency_key_is_suppressed(self):
        publisher, service, _, providers = build_system(
            preferences={EVENT: {ChannelType.EMAIL}})
        publisher.publish(order_event(key="same", event_id="evt-1"))
        publisher.publish(order_event(key="same", event_id="evt-2"))
        self.assertEqual(len(providers[ChannelType.EMAIL].calls), 1)
        self.assertEqual(len(service.repository.notifications), 1)

    def test_idempotency_is_independent_per_channel(self):
        publisher, service, _, providers = build_system(
            preferences={EVENT: {ChannelType.EMAIL, ChannelType.PUSH}})
        publisher.publish(order_event(key="multi"))
        publisher.publish(order_event(key="multi", event_id="duplicate-event"))
        self.assertEqual(len(service.repository.notifications), 2)
        self.assertEqual(len(providers[ChannelType.EMAIL].calls), 1)
        self.assertEqual(len(providers[ChannelType.PUSH].calls), 1)
        self.assertEqual(len({item.idempotency_key
                              for item in service.repository.notifications}), 2)

    def test_partial_channel_failure_isolated(self):
        publisher, service, _, providers = build_system(
            outcomes={ChannelType.SMS: [PermanentDeliveryError("blocked number")]},
            preferences={EVENT: set(ChannelType)})
        publisher.publish(order_event())
        statuses = {notification.channel: notification.status
                    for notification in service.repository.notifications}
        self.assertEqual(statuses[ChannelType.EMAIL], DeliveryStatus.DELIVERED)
        self.assertEqual(statuses[ChannelType.PUSH], DeliveryStatus.DELIVERED)
        self.assertEqual(statuses[ChannelType.SMS], DeliveryStatus.FAILED_PERMANENT)
        self.assertEqual(len(providers[ChannelType.EMAIL].calls), 1)
        self.assertEqual(len(providers[ChannelType.PUSH].calls), 1)
        self.assertEqual(len(service.dead_letters.entries), 1)

    def test_retry_scheduler_failure_isolated_from_other_channels(self):
        publisher, service, _, _ = build_system(
            outcomes={ChannelType.EMAIL: [TransientDeliveryError("temporary")]},
            preferences={EVENT: {ChannelType.EMAIL, ChannelType.PUSH}},
            retry_waiter=BrokenRetryWaiter())
        publisher.publish(order_event())
        statuses = {item.channel: item.status for item in service.repository.notifications}
        self.assertEqual(statuses[ChannelType.EMAIL], DeliveryStatus.FAILED_PERMANENT)
        self.assertEqual(statuses[ChannelType.PUSH], DeliveryStatus.DELIVERED)
        self.assertEqual(len(service.dispatch_failures), 1)
        self.assertEqual(service.dead_letters.entries[0].channel, ChannelType.EMAIL)

    def test_missing_destination_is_permanent_dead_letter(self):
        publisher, service, _, providers = build_system(
            destinations={}, preferences={EVENT: {ChannelType.EMAIL}})
        publisher.publish(order_event())
        notification = service.repository.notifications[0]
        self.assertEqual(notification.status, DeliveryStatus.FAILED_PERMANENT)
        self.assertIn("no email destination", notification.attempts[0].failure_reason)
        self.assertEqual(len(providers[ChannelType.EMAIL].calls), 0)

    def test_subscriber_failure_does_not_stop_other_subscribers(self):
        publisher = EventPublisher()
        failed = TestSubscriber("bad", lambda event: (_ for _ in ()).throw(RuntimeError("boom")))
        good = TestSubscriber("good", lambda event: None)
        publisher.subscribe("test", failed)
        publisher.subscribe("test", good)
        result = publisher.publish(Event("e1", "test", {}))
        self.assertEqual(len(result.failures), 1)
        self.assertEqual(result.failures[0].subscriber_id, "bad")
        self.assertEqual(len(good.events), 1)

    def test_factory_and_template_configuration_validation(self):
        factory = NotificationFactory()
        with self.assertRaises(PermanentDeliveryError):
            factory.create_channel(ChannelType.EMAIL)
        with self.assertRaises(ValueError):
            ExponentialBackoffPolicy(max_retries=-1)
        with self.assertRaises(ValueError):
            NotificationTemplate("", EVENT, ChannelType.EMAIL, "body")
        with self.assertRaises(ValueError):
            User("u", "name").set_preferences(EVENT, {"email"})

    def test_concurrent_duplicate_submission_claims_one_delivery(self):
        publisher, service, _, providers = build_system(
            preferences={EVENT: {ChannelType.EMAIL}})
        workers = 12
        barrier = threading.Barrier(workers)
        errors = []
        errors_lock = threading.Lock()
        event = order_event(key="concurrent-key")

        def submit():
            try:
                barrier.wait()
                publisher.publish(event)
            except Exception as error:
                with errors_lock:
                    errors.append(error)

        threads = [threading.Thread(target=submit) for _ in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(providers[ChannelType.EMAIL].calls), 1)
        self.assertEqual(len(service.repository.notifications), 1)


if __name__ == "__main__":
    unittest.main()
