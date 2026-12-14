"""Deterministic behaviour and concurrency tests for the food-delivery simulation."""

import threading
import unittest

from food_delivery import (
    ActorRole, AuthorizationError, CartService, CompensationStatus, CustomerRepository,
    CustomerService, DeliveryPartnerRepository, DeliveryService, DomainEventType,
    EventPublisher, FoodCategory, IdempotencyConflict, LeastLoadedPartnerStrategy,
    Location, MenuService, NearestPartnerStrategy, NotificationService, NotFoundError, OrderRepository,
    OrderService, OrderStatus, PaymentError, PaymentService, PercentageDiscount, PlacementFailurePoint,
    RestaurantRepository, RestaurantService, SimulatedPaymentProvider,
    StandardPricingStrategy, ValidationError,
)


class FoodDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.lock = threading.RLock()
        self.customers = CustomerRepository()
        self.restaurants = RestaurantRepository()
        self.customer_service = CustomerService(self.customers, self.lock)
        self.restaurant_service = RestaurantService(self.restaurants, self.lock)
        self.menu = MenuService(self.restaurants, self.lock)
        self.customer = self.customer_service.register("c1", "Asha", Location(3, 4))
        self.restaurant = self.restaurant_service.register("r1", "Cafe", Location(0, 0))
        self.menu.add_item("r1", "tea", "Tea", FoodCategory.BEVERAGES, 1000)
        self.menu.add_item("r1", "meal", "Meal", FoodCategory.MAINS, 10000)
        self.carts = CartService(self.customers, self.restaurants, self.lock)
        self.publisher = EventPublisher()
        self.notifications = NotificationService()
        self.publisher.subscribe(self.notifications.handle)
        self.provider = SimulatedPaymentProvider()
        self.payments = PaymentService(self.provider)
        self.order_repository = OrderRepository()
        self.pricing = StandardPricingStrategy(PercentageDiscount(1000), 500,
                                               100, 20, 50)
        self.orders = OrderService(self.customers, self.restaurants, self.carts,
                                   self.order_repository, self.pricing, self.payments,
                                   self.publisher, self.lock)
        self.partner_repo = DeliveryPartnerRepository()
        self.delivery = DeliveryService(self.partner_repo, self.restaurants,
                                        self.order_repository, self.publisher, self.lock)
        self.orders.bind_delivery_service(self.delivery)

    def checkout(self, key="checkout", item="meal", quantity=1):
        self.carts.add_item("c1", "r1", item, quantity)
        return self.orders.place_order("c1", key)

    def ready_order(self, key="checkout", item="meal"):
        order = self.checkout(key, item)
        self.orders.accept(order.order_id, "r1")
        self.orders.start_preparation(order.order_id, "r1")
        self.orders.mark_ready(order.order_id, "r1")
        return order

    def test_registration_discovery_and_menu_availability(self):
        self.assertEqual(self.restaurant_service.discover(FoodCategory.MAINS), (self.restaurant,))
        self.menu.set_item_available("r1", "meal", False)
        self.assertEqual(self.restaurant_service.discover(FoodCategory.MAINS), ())
        with self.assertRaises(ValidationError):
            self.carts.add_item("c1", "r1", "meal")

    def test_cart_quantity_remove_and_single_restaurant(self):
        cart = self.carts.add_item("c1", "r1", "tea", 2)
        self.carts.update_quantity("c1", "tea", 3)
        self.assertEqual(cart.items[0].quantity, 3)
        other = self.restaurant_service.register("r2", "Other", Location(0, 1))
        self.menu.add_item("r2", "soup", "Soup", FoodCategory.STARTERS, 500)
        with self.assertRaises(ValidationError):
            self.carts.add_item("c1", other.restaurant_id, "soup")
        self.carts.remove_item("c1", "tea")
        self.assertEqual(cart.items, ())

    def test_invalid_quantities_and_cart_customer_validation(self):
        with self.assertRaises(ValidationError):
            self.carts.add_item("c1", "r1", "tea", 0)
        with self.assertRaises(NotFoundError):
            self.carts.cart_for("missing")

    def test_checkout_pricing_rounding_and_snapshot(self):
        self.carts.add_item("c1", "r1", "meal", 2)
        order = self.orders.place_order("c1", "p1")
        self.assertEqual(order.price.item_subtotal_minor, 20000)
        self.assertEqual(order.price.discount_minor, 2000)
        self.assertEqual(order.price.tax_minor, 900)
        self.assertEqual(order.price.distance_units, 5)
        self.assertEqual(order.price.delivery_fee_minor, 200)
        self.assertEqual(order.price.platform_fee_minor, 50)
        self.assertEqual(order.price.total_minor, 19150)
        self.menu.update_price("r1", "meal", 30000)
        self.assertEqual(order.items[0].unit_price_minor, 10000)

    def test_menu_or_restaurant_revalidated_at_checkout(self):
        self.carts.add_item("c1", "r1", "tea")
        self.menu.set_item_available("r1", "tea", False)
        with self.assertRaises(ValidationError):
            self.orders.place_order("c1", "nope")
        self.assertEqual(self.provider.charge_calls, 0)
        self.assertEqual(self.carts.cart_for("c1").items[0].quantity, 1)

    def test_payment_success_idempotent_order_and_history(self):
        order = self.checkout("same")
        self.assertEqual(order.status, OrderStatus.PLACED)
        replay = self.orders.place_order("c1", "same")
        self.assertIs(replay, order)
        self.assertEqual(self.provider.charge_calls, 1)
        self.assertEqual(self.orders.history_for("c1"), (order,))
        self.assertIn(DomainEventType.ORDER_PLACED,
                      tuple(event.event_type for event in self.notifications.events))

    def test_payment_service_duplicate_and_conflicting_key(self):
        first = self.payments.charge(1234, "payment-key")
        second = self.payments.charge(1234, "payment-key")
        self.assertIs(first, second)
        self.assertEqual(self.provider.charge_calls, 1)
        with self.assertRaises(IdempotencyConflict):
            self.payments.charge(1235, "payment-key")

    def test_unavailable_restaurant_at_checkout_does_not_charge(self):
        self.carts.add_item("c1", "r1", "meal")
        self.restaurant_service.set_available("r1", False)
        with self.assertRaises(ValidationError):
            self.orders.place_order("c1", "closed")
        self.assertEqual(self.provider.charge_calls, 0)

    def test_cancel_during_pending_payment_compensates_late_success(self):
        entered, release = threading.Event(), threading.Event()
        class BlockingProvider(SimulatedPaymentProvider):
            def charge(inner, key, amount):
                entered.set()
                if not release.wait(2):
                    return inner_result(False)
                return inner_result(True)
        from food_delivery import PaymentProviderResult
        def inner_result(success):
            return PaymentProviderResult(success, "ref" if success else None,
                                         None if success else "blocked-timeout")
        self.payments = PaymentService(BlockingProvider())
        self.orders.payments = self.payments
        self.carts.add_item("c1", "r1", "meal")
        result = []
        worker = threading.Thread(target=lambda: result.append(
            self.orders.place_order("c1", "pending-cancel")))
        worker.start()
        self.assertTrue(entered.wait(2))
        order = self.order_repository.history[0]
        self.orders.cancel(order.order_id, "c1")
        release.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(order.status, OrderStatus.CANCELLED)
        self.assertEqual(order.compensation_status, CompensationStatus.COMPLETED)

    def test_idempotency_key_conflicting_cart_data(self):
        order = self.checkout("same")
        self.carts.add_item("c1", "r1", "tea")
        with self.assertRaises(IdempotencyConflict):
            self.orders.place_order("c1", "same")
        self.assertEqual(self.provider.charge_calls, 1)

    def test_payment_failure_preserves_cart_and_marks_state(self):
        self.provider._charge_outcomes = [False]
        order = self.checkout()
        self.assertEqual(order.status, OrderStatus.PAYMENT_FAILED)
        self.assertIsNotNone(order.payment_id)
        self.assertEqual(self.payments.payment(order.payment_id).status.value, "failed")
        self.assertEqual(self.carts.cart_for("c1").items[0].item_id, "meal")
        with self.assertRaises(ValidationError):
            self.orders.start_preparation(order.order_id, "r1")

    def test_simulated_confirmation_failure_is_compensated(self):
        self.carts.add_item("c1", "r1", "meal")
        order = self.orders.place_order("c1", "fail-confirm",
                                        PlacementFailurePoint.AFTER_PAYMENT_SUCCESS)
        self.assertEqual(order.status, OrderStatus.PAYMENT_FAILED)
        self.assertEqual(order.compensation_status, CompensationStatus.COMPLETED)
        self.assertEqual(self.provider.refund_calls, 1)

    def test_refund_failure_is_explicit_and_duplicate_refund_is_idempotent(self):
        self.provider._refund_outcomes = [False]
        order = self.checkout()
        self.orders.reject(order.order_id, "r1")
        self.assertEqual(order.compensation_status, CompensationStatus.REQUIRED)
        self.assertEqual(self.provider.refund_calls, 1)
        self.orders._refund_order(order)
        self.assertEqual(self.provider.refund_calls, 1)

    def test_refund_amount_reservations_prevent_concurrent_over_refund(self):
        payment = self.payments.charge(1000, "charge-key")
        barrier = threading.Barrier(3)
        outcomes = []
        def refund(key):
            barrier.wait()
            try:
                outcomes.append(self.payments.refund(payment.payment_id, 700, key).status.value)
            except PaymentError:
                outcomes.append("rejected")
        threads = [threading.Thread(target=refund, args=(key,)) for key in ("r-a", "r-b")]
        for thread in threads: thread.start()
        barrier.wait()
        for thread in threads: thread.join(2)
        self.assertEqual(outcomes.count("succeeded"), 1)
        self.assertEqual(outcomes.count("rejected"), 1)
        self.assertEqual(payment.refunded_minor, 700)

    def test_restaurant_accept_prepare_and_paid_rejection_refund(self):
        order = self.checkout()
        self.orders.accept(order.order_id, "r1")
        self.orders.start_preparation(order.order_id, "r1")
        self.orders.mark_ready(order.order_id, "r1")
        self.assertEqual(order.status, OrderStatus.READY_FOR_PICKUP)
        rejected = self.checkout("second", "tea")
        self.orders.reject(rejected.order_id, "r1")
        self.assertEqual(rejected.status, OrderStatus.REJECTED)
        self.assertEqual(rejected.compensation_status, CompensationStatus.COMPLETED)
        self.assertEqual(self.provider.refund_calls, 1)

    def test_actor_authorization_and_illegal_transitions(self):
        order = self.checkout()
        with self.assertRaises(AuthorizationError):
            self.orders.accept(order.order_id, "wrong-restaurant")
        with self.assertRaises(ValidationError):
            self.orders.start_preparation(order.order_id, "r1")
        with self.assertRaises(ValidationError):
            self.delivery.complete_delivery(order.order_id, "nobody")

    def test_cancel_refunds_and_releases_partner(self):
        order = self.ready_order()
        partner = self.delivery.register_partner("d1", "Rider", Location(0, 0))
        assignment = self.delivery.assign(order.order_id)
        self.assertEqual(assignment.partner_id, partner.partner_id)
        self.orders.cancel(order.order_id, "c1")
        self.assertEqual(order.status, OrderStatus.CANCELLED)
        self.assertEqual(order.compensation_status, CompensationStatus.COMPLETED)
        self.assertFalse(assignment.active)
        self.assertFalse(partner.active_assignment_ids)
        with self.assertRaises(ValidationError):
            self.orders.cancel(order.order_id, "c1")

    def test_full_delivery_lifecycle_releases_partner(self):
        order = self.ready_order()
        partner = self.delivery.register_partner("d1", "Rider", Location(0, 0))
        assignment = self.delivery.assign(order.order_id)
        self.delivery.pickup(order.order_id, partner.partner_id)
        self.delivery.start_delivery(order.order_id, partner.partner_id)
        self.delivery.complete_delivery(order.order_id, partner.partner_id)
        self.assertEqual(order.status, OrderStatus.DELIVERED)
        self.assertFalse(assignment.active)
        self.assertEqual(partner.completed_order_ids, [order.order_id])
        with self.assertRaises(ValidationError):
            self.orders.cancel(order.order_id, "c1")

    def test_assignment_strategies_and_tie_break(self):
        order = self.ready_order()
        self.delivery.register_partner("z", "Far", Location(5, 0))
        self.delivery.register_partner("b", "Near B", Location(1, 0))
        self.delivery.register_partner("a", "Near A", Location(-1, 0))
        nearest = NearestPartnerStrategy().choose(
            order, self.restaurant, tuple(self.partner_repo._partners.values()))
        self.assertEqual(nearest.partner_id, "a")
        least = LeastLoadedPartnerStrategy().choose(
            order, self.restaurant, tuple(self.partner_repo._partners.values()))
        self.assertEqual(least.partner_id, "a")
        assigned = self.delivery.assign(order.order_id)
        self.assertEqual(assigned.partner_id, "a")
        self.assertIs(self.delivery.assign(order.order_id), assigned)

    def test_no_partner_leaves_order_ready(self):
        order = self.ready_order()
        self.delivery.register_partner("d1", "Busy", Location(0, 0))
        # Occupy partner through a second ready order first.
        second = self.ready_order("second", "tea")
        self.assertIsNotNone(self.delivery.assign(second.order_id))
        self.assertIsNone(self.delivery.assign(order.order_id))
        self.assertEqual(order.status, OrderStatus.READY_FOR_PICKUP)

    def test_subscriber_failure_is_isolated(self):
        seen = []
        self.publisher.subscribe(lambda event: (_ for _ in ()).throw(RuntimeError("offline")))
        self.publisher.subscribe(seen.append)
        order = self.checkout()
        self.assertEqual(order.status, OrderStatus.PLACED)
        self.assertTrue(seen)
        self.assertTrue(self.publisher.failures)

    def test_concurrent_assignment_never_exceeds_capacity(self):
        first, second = self.ready_order("one"), self.ready_order("two", "tea")
        partner = self.delivery.register_partner("only", "Only", Location(0, 0))
        barrier = threading.Barrier(3)
        result = []
        def assign(order):
            barrier.wait()
            result.append(self.delivery.assign(order.order_id))
        threads = [threading.Thread(target=assign, args=(order,)) for order in (first, second)]
        for thread in threads: thread.start()
        barrier.wait()
        for thread in threads: thread.join(2)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(sum(item is not None for item in result), 1)
        self.assertLessEqual(len(partner.active_assignment_ids), 1)

    def test_concurrent_duplicate_checkout_charges_once(self):
        self.carts.add_item("c1", "r1", "meal")
        barrier = threading.Barrier(3)
        result, errors = [], []
        def checkout():
            barrier.wait()
            try: result.append(self.orders.place_order("c1", "race"))
            except Exception as error: errors.append(error)
        threads = [threading.Thread(target=checkout) for _ in range(2)]
        for thread in threads: thread.start()
        barrier.wait()
        for thread in threads: thread.join(2)
        self.assertFalse(errors)
        self.assertIs(result[0], result[1])
        self.assertEqual(self.provider.charge_calls, 1)

    def test_cancel_vs_pickup_race_has_one_valid_winner(self):
        order = self.ready_order()
        partner = self.delivery.register_partner("d1", "Rider", Location(0, 0))
        self.delivery.assign(order.order_id)
        barrier = threading.Barrier(3)
        outcomes = []
        def attempt(action):
            barrier.wait()
            try:
                action()
                outcomes.append("ok")
            except (ValidationError, AuthorizationError):
                outcomes.append("rejected")
        threads = [threading.Thread(target=attempt, args=(lambda: self.orders.cancel(order.order_id, "c1"),)),
                   threading.Thread(target=attempt, args=(lambda: self.delivery.pickup(order.order_id, "d1"),))]
        for thread in threads: thread.start()
        barrier.wait()
        for thread in threads: thread.join(2)
        self.assertEqual(outcomes.count("ok"), 1)
        self.assertIn(order.status, (OrderStatus.CANCELLED, OrderStatus.PICKED_UP))


if __name__ == "__main__":
    unittest.main()
