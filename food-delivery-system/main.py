"""Run a complete, deterministic food delivery simulation."""

import threading

from food_delivery import (
    CartService, CustomerRepository, CustomerService, DeliveryPartnerRepository,
    DeliveryService, EventPublisher, Location, MenuService, NearestPartnerStrategy,
    NotificationService, OrderRepository, OrderService, RestaurantRepository, FoodCategory,
    RestaurantService, SimulatedPaymentProvider, PaymentService,
    StandardPricingStrategy, PercentageDiscount,
)


def money(minor: int) -> str:
    whole, fraction = divmod(minor, 100)
    return f"INR {whole:,}.{fraction:02d}"


def main() -> None:
    lock = threading.RLock()
    customers, restaurants = CustomerRepository(), RestaurantRepository()
    customer_service = CustomerService(customers, lock)
    restaurant_service = RestaurantService(restaurants, lock)
    menu_service = MenuService(restaurants, lock)
    customer = customer_service.register("cust-1", "Asha", Location(3, 4))
    restaurant = restaurant_service.register("rest-1", "Spice House", Location(0, 0))
    menu_service.add_item(restaurant.restaurant_id, "meal", "Thali", FoodCategory.MAINS, 25000)

    carts = CartService(customers, restaurants, lock)
    carts.add_item(customer.customer_id, restaurant.restaurant_id, "meal", 1)
    publisher, notifications = EventPublisher(), NotificationService()
    publisher.subscribe(notifications.handle)
    payments = PaymentService(SimulatedPaymentProvider())
    order_repository = OrderRepository()
    orders = OrderService(customers, restaurants, carts, order_repository,
                          StandardPricingStrategy(PercentageDiscount(500)), payments,
                          publisher, lock)
    order = orders.place_order(customer.customer_id, "checkout-001")
    print(f"Placed {order.order_id}: {order.status.value}, total {money(order.price.total_minor)}")
    orders.accept(order.order_id, restaurant.restaurant_id)
    orders.start_preparation(order.order_id, restaurant.restaurant_id)
    orders.mark_ready(order.order_id, restaurant.restaurant_id)

    partners = DeliveryPartnerRepository()
    delivery = DeliveryService(partners, restaurants, order_repository, publisher, lock,
                              NearestPartnerStrategy())
    orders.bind_delivery_service(delivery)
    delivery.register_partner("rider-1", "Ravi", Location(1, 1))
    assignment = delivery.assign(order.order_id)
    assert assignment is not None
    delivery.pickup(order.order_id, assignment.partner_id)
    delivery.start_delivery(order.order_id, assignment.partner_id)
    delivery.complete_delivery(order.order_id, assignment.partner_id)
    print(f"Delivered {order.order_id}; payment={payments.payment(order.payment_id).status.value}")
    print(f"Simulated notification events: {len(notifications.events)}")


if __name__ == "__main__":
    main()
