"""Run a deterministic event-driven multi-channel notification example."""

from datetime import datetime, timezone

from notification_system import (
    ChannelType, EmailChannelCreator, Event, EventPublisher, ExponentialBackoffPolicy,
    FormatTemplateRenderer, NotificationFactory, NotificationService,
    NotificationTemplate, PushChannelCreator, SimulatedProvider, SMSChannelCreator,
    User,
)


def main() -> None:
    publisher = EventPublisher()
    providers = {
        ChannelType.EMAIL: SimulatedProvider(),
        ChannelType.SMS: SimulatedProvider(),
        ChannelType.PUSH: SimulatedProvider(),
    }
    factory = NotificationFactory({
        ChannelType.EMAIL: EmailChannelCreator(providers[ChannelType.EMAIL]),
        ChannelType.SMS: SMSChannelCreator(providers[ChannelType.SMS]),
        ChannelType.PUSH: PushChannelCreator(providers[ChannelType.PUSH]),
    })
    templates = [
        NotificationTemplate("order-email", "order_confirmed", ChannelType.EMAIL,
                             "Your order {order_id} is confirmed.",
                             subject_template="Order confirmed"),
        NotificationTemplate("order-push", "order_confirmed", ChannelType.PUSH,
                             "Order {order_id} is confirmed.",
                             title_template="Order update"),
    ]
    service = NotificationService(
        publisher, factory, templates,
        retry_policy=ExponentialBackoffPolicy(max_retries=2, base_delay=1, max_delay=5),
        renderer=FormatTemplateRenderer(),
        clock=lambda: datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    user = User("U-17", "Asha", {
        ChannelType.EMAIL: "asha@example.test",
        ChannelType.SMS: "+15550001111",
        ChannelType.PUSH: "device-token-17",
    }, {"order_confirmed": {ChannelType.EMAIL, ChannelType.PUSH}})
    service.register_user(user)
    service.subscribe_user(user.user_id, "order_confirmed")

    result = publisher.publish(Event("evt-100", "order_confirmed",
                                     {"order_id": "ORD-42"}))
    print(f"Subscribers invoked: {result.invoked_subscribers}")
    for notification in service.repository.notifications:
        print(f"{notification.channel.value}: {notification.status.value}; "
              f"attempts={len(notification.attempts)}")
    print(f"Simulated email calls: {len(providers[ChannelType.EMAIL].calls)}")
    print(f"Simulated push calls: {len(providers[ChannelType.PUSH].calls)}")
    print(f"Simulated SMS calls: {len(providers[ChannelType.SMS].calls)}")


if __name__ == "__main__":
    main()
