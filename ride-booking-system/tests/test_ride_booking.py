"""Deterministic tests for ride booking, matching, pricing and concurrency."""
from __future__ import annotations

import random
import threading
import unittest
from decimal import Decimal

from ride_booking import (
    DriverCandidate, DriverStatus, EventPublisher, IdempotencyConflict, InvalidTransition,
    Location, NearestDriverStrategy, NotificationService, PaymentService,
    PaymentStatus, PricingConfig, RatingAwareMatchingStrategy, RideRequest,
    RideService, RideStatus, StandardPricingStrategy, SurgePricingStrategy,
    ValidationError, Vehicle, VehicleCategory,
)


def vehicle(driver_id: str, category: VehicleCategory = VehicleCategory.ECONOMY) -> Vehicle:
    return Vehicle(f"v-{driver_id}", category, f"REG-{driver_id}")


def setup_service(strategy=None):
    service = RideService(matching_strategy=strategy)
    service.register_rider("r1", "Rider One")
    return service


def add_driver(service, driver_id, x, y, rating=5, category=VehicleCategory.ECONOMY,
               available=True):
    return service.register_driver(driver_id, driver_id, vehicle(driver_id, category),
                                   Location(x, y), rating, available)


def request(key="k1", pickup=Location(0, 0), destination=Location(5, 0),
            category=VehicleCategory.ECONOMY, radius=10, rider="r1"):
    return RideRequest(rider, pickup, destination, category, radius, key)


class RideBookingTests(unittest.TestCase):
    def test_coordinate_validation_distance_and_registration(self):
        self.assertEqual(Location(0, 0).distance_to(Location(3, 4)), 5)
        for bad in (float("nan"), float("inf"), -float("inf")):
            with self.assertRaises(ValidationError):
                Location(bad, 0)
        service = setup_service()
        with self.assertRaises(ValidationError):
            service.register_rider("r1", "duplicate")
        with self.assertRaises(ValidationError):
            add_driver(service, "d", 0, 0, rating=5.1)

    def test_vehicle_category_validation_and_filtering(self):
        with self.assertRaises(ValidationError):
            Vehicle("v", "spaceship", "x")
        service = setup_service()
        add_driver(service, "bike", 0, 0, category=VehicleCategory.BIKE)
        add_driver(service, "auto", 1, 0, category=VehicleCategory.AUTO)
        ride = service.request_ride(request(category=VehicleCategory.AUTO))
        self.assertEqual(ride.driver_id, "auto")

    def test_driver_availability_location_updates_and_exclusions(self):
        service = setup_service()
        driver = add_driver(service, "d", 100, 0)
        self.assertEqual(service.discover_nearby(Location(0, 0), VehicleCategory.ECONOMY, 5), [])
        service.update_driver_location("d", Location(2, 0))
        service.set_driver_availability("d", False)
        self.assertEqual(service.request_ride(request()).status, RideStatus.NO_DRIVER_AVAILABLE)
        service.set_driver_availability("d", True)
        ride = service.request_ride(request("k2"))
        self.assertEqual(driver.status, DriverStatus.RESERVED)
        with self.assertRaises(InvalidTransition):
            service.set_driver_availability("d", False)
        self.assertEqual(ride.driver_id, "d")

    def test_nearest_radius_inclusive_and_tie_breaking(self):
        service = setup_service()
        add_driver(service, "z", 3, 4)
        add_driver(service, "a", -3, -4)
        add_driver(service, "outside", 5.01, 0)
        ride = service.request_ride(request(radius=5))
        self.assertEqual(ride.driver_id, "a")
        self.assertEqual(len(service.discover_nearby(Location(0, 0), VehicleCategory.ECONOMY, 5)), 1)

    def test_rating_aware_scoring_and_validation(self):
        near_low = add_driver(setup_service(), "near-low", 1, 0, rating=2.0)
        far_high = add_driver(setup_service(), "far-high", 4, 0, rating=5.0)
        candidates = [
            DriverCandidate(near_low, 1.0), DriverCandidate(far_high, 4.0),
        ]
        nearest = NearestDriverStrategy().select(candidates)
        rating_strategy = RatingAwareMatchingStrategy(alpha=.5, beta=.5, max_distance=10)
        rated = rating_strategy.select(candidates)
        self.assertEqual(nearest.driver.driver_id, "near-low")
        self.assertEqual(rated.driver.driver_id, "far-high")
        self.assertAlmostEqual(rating_strategy.score(candidates[0]), .35)
        self.assertAlmostEqual(rating_strategy.score(candidates[1]), .20)
        with self.assertRaises(ValidationError):
            RatingAwareMatchingStrategy(.5, .6)
        with self.assertRaises(ValidationError):
            RatingAwareMatchingStrategy(max_distance=0)

    def test_no_eligible_driver_offline_or_reserved(self):
        service = setup_service()
        add_driver(service, "offline", 0, 0, available=False)
        ride = service.request_ride(request())
        self.assertEqual(ride.status, RideStatus.NO_DRIVER_AVAILABLE)
        self.assertIsNone(ride.driver_id)

    def test_rejection_reassignment_and_full_lifecycle(self):
        service = setup_service()
        add_driver(service, "d1", 1, 0)
        add_driver(service, "d2", 2, 0)
        ride = service.request_ride(request())
        self.assertEqual(ride.driver_id, "d1")
        service.reject(ride.ride_id, "d1")
        self.assertEqual(ride.driver_id, "d2")
        service.accept(ride.ride_id, "d2")
        service.arrive(ride.ride_id, "d2")
        service.start(ride.ride_id, "d2")
        payment = service.complete(ride.ride_id, "d2", 5, 10)
        self.assertEqual(ride.status, RideStatus.COMPLETED)
        self.assertEqual(payment.status, PaymentStatus.SUCCEEDED)
        self.assertEqual(service.drivers["d2"].status, DriverStatus.AVAILABLE)
        self.assertEqual(service.drivers["d2"].ride_history, [ride.ride_id])
        self.assertEqual(ride.driver_id, "d2")
        self.assertEqual(service.ride_history("r1"), (ride,))

    def test_invalid_transitions_leave_state_unchanged(self):
        service = setup_service()
        add_driver(service, "d", 0, 0)
        ride = service.request_ride(request())
        with self.assertRaises(InvalidTransition):
            service.start(ride.ride_id, "d")
        self.assertEqual(ride.status, RideStatus.DRIVER_ASSIGNED)
        service.accept(ride.ride_id, "d")
        with self.assertRaises(InvalidTransition):
            service.complete(ride.ride_id, "d", 4, 8)
        self.assertEqual(ride.status, RideStatus.ACCEPTED)

    def test_wrong_driver_cannot_transition(self):
        service = setup_service()
        add_driver(service, "d1", 0, 0)
        add_driver(service, "d2", 1, 0)
        ride = service.request_ride(request())
        with self.assertRaises(InvalidTransition):
            service.accept(ride.ride_id, "d2")
        self.assertEqual(ride.status, RideStatus.DRIVER_ASSIGNED)

    def test_standard_fare_minimum_surge_and_rounding(self):
        strategy = StandardPricingStrategy(PricingConfig(base_minor=101,
            distance_rate_minor=2, time_rate_minor=3, minimum_fare_minor=0))
        fare = strategy.calculate(2.5, 2, VehicleCategory.ECONOMY, Decimal("1.5"))
        self.assertEqual(fare.subtotal_minor, 112)
        self.assertEqual(fare.total_minor, 168)
        minimum = StandardPricingStrategy(PricingConfig(minimum_fare_minor=300)).calculate(
            0, 0, VehicleCategory.ECONOMY)
        self.assertEqual(minimum.total_minor, 300)
        self.assertEqual(strategy.calculate(0, 0, VehicleCategory.BIKE).base_minor, 71)
        self.assertEqual(StandardPricingStrategy._money(Decimal("2.5")), 3)
        with self.assertRaises(ValidationError):
            PricingConfig(base_minor=-1)

    def test_surge_bands_cap_zero_supply_and_empty_demand(self):
        surge = SurgePricingStrategy(maximum=Decimal("1.75"))
        self.assertEqual(surge.multiplier(0, 0), Decimal("1"))
        self.assertEqual(surge.multiplier(1, 0), Decimal("1.75"))
        self.assertEqual(surge.multiplier(10, 2), Decimal("1.75"))
        self.assertEqual(surge.multiplier(1, 2), Decimal("1"))

    def test_pricing_snapshot_and_final_fare(self):
        original = StandardPricingStrategy(PricingConfig(base_minor=100))
        service = RideService(pricing_strategy=original)
        service.register_rider("r1", "R")
        add_driver(service, "d", 0, 0)
        ride = service.request_ride(request())
        captured = ride.estimated_fare
        service.pricing_strategy = StandardPricingStrategy(PricingConfig(base_minor=9000))
        service.accept(ride.ride_id, "d")
        service.arrive(ride.ride_id, "d")
        service.start(ride.ride_id, "d")
        service.complete(ride.ride_id, "d", 5, 10)
        self.assertIs(ride.estimated_fare, captured)
        self.assertEqual(ride.final_fare.base_minor, 100)

    def test_rider_and_driver_cancellation_release_driver(self):
        service = setup_service()
        driver = add_driver(service, "d", 0, 0)
        ride = service.request_ride(request())
        self.assertEqual(service.cancel_by_rider(ride.ride_id), 150)
        self.assertEqual(ride.status, RideStatus.CANCELLED)
        self.assertEqual(driver.status, DriverStatus.AVAILABLE)
        self.assertIsNone(driver.active_ride_id)
        with self.assertRaises(InvalidTransition):
            service.cancel_by_rider(ride.ride_id)

    def test_driver_cancellation_requires_assigned_driver(self):
        service = setup_service()
        add_driver(service, "d1", 0, 0)
        add_driver(service, "d2", 1, 0)
        ride = service.request_ride(request())
        with self.assertRaises(InvalidTransition):
            service.cancel_by_driver(ride.ride_id, "d2")
        fee = service.cancel_by_driver(ride.ride_id, "d1")
        self.assertEqual(fee, 150)
        self.assertEqual(service.drivers["d1"].status, DriverStatus.AVAILABLE)

    def test_payment_failed_then_retry_and_duplicate_idempotency(self):
        payment = PaymentService(max_attempts=2, provider=lambda _amount, attempt: attempt > 1)
        record = payment.charge("ride", 500, "key")
        self.assertEqual(record.status, PaymentStatus.SUCCEEDED)
        self.assertEqual(record.attempt, 2)
        again = payment.charge("ride", 500, "key")
        self.assertEqual(again.payment_id, record.payment_id)
        self.assertEqual(len([p for p in payment.history if p.status is PaymentStatus.SUCCEEDED]), 1)
        with self.assertRaises(IdempotencyConflict):
            payment.charge("other", 500, "key")

    def test_complete_payment_failure_does_not_undo_physical_trip(self):
        service = setup_service()
        service.payment_service = PaymentService(max_attempts=1, provider=lambda *_: False)
        driver = add_driver(service, "d", 0, 0)
        ride = service.request_ride(request())
        service.accept(ride.ride_id, "d")
        service.arrive(ride.ride_id, "d")
        service.start(ride.ride_id, "d")
        failed = service.complete(ride.ride_id, "d", 5, 10)
        self.assertEqual(failed.status, PaymentStatus.FAILED)
        self.assertEqual(ride.status, RideStatus.COMPLETED)
        self.assertEqual(driver.status, DriverStatus.AVAILABLE)

    def test_ride_payment_retry_uses_same_idempotency_key(self):
        service = setup_service()
        service.payment_service = PaymentService(max_attempts=1, provider=lambda *_: False)
        add_driver(service, "d", 0, 0)
        ride = service.request_ride(request())
        service.accept(ride.ride_id, "d")
        service.arrive(ride.ride_id, "d")
        service.start(ride.ride_id, "d")
        service.complete(ride.ride_id, "d", 5, 10)
        succeeded = service.retry_payment(ride.ride_id, provider=lambda *_: True)
        duplicate = service.retry_payment(ride.ride_id, provider=lambda *_: False)
        self.assertEqual(succeeded.status, PaymentStatus.SUCCEEDED)
        self.assertEqual(duplicate.payment_id, succeeded.payment_id)
        self.assertEqual(sum(row.status is PaymentStatus.SUCCEEDED
                             for row in service.payment_service.history), 1)

    def test_idempotent_ride_creation_and_conflict(self):
        service = setup_service()
        add_driver(service, "d", 0, 0)
        first = service.request_ride(request("same"))
        second = service.request_ride(request("same"))
        self.assertIs(first, second)
        self.assertEqual(len(service.rides), 1)
        with self.assertRaises(IdempotencyConflict):
            service.request_ride(request("same", destination=Location(6, 0)))

    def test_notifications_and_subscriber_failure_isolation(self):
        publisher = EventPublisher()
        notifications = NotificationService()
        publisher.subscribe(lambda _event: (_ for _ in ()).throw(RuntimeError("subscriber")))
        publisher.subscribe(notifications.notify)
        service = RideService(publisher=publisher)
        service.register_rider("r1", "R")
        add_driver(service, "d", 0, 0)
        ride = service.request_ride(request())
        self.assertEqual(ride.status, RideStatus.DRIVER_ASSIGNED)
        self.assertEqual(len(ride.event_history), 2)
        self.assertEqual(len(publisher.failures), 2)
        self.assertEqual(len(notifications.notifications), 2)

    def test_seeded_random_nearest_against_independent_reference(self):
        rng = random.Random(982451653)
        for case in range(40):
            service = setup_service()
            rows = []
            for index in range(25):
                x, y = rng.uniform(-20, 20), rng.uniform(-20, 20)
                category = rng.choice(list(VehicleCategory))
                available = rng.choice([True, True, False])
                identifier = f"d{index:02}"
                add_driver(service, identifier, x, y, category=category, available=available)
                rows.append((identifier, x, y, category, available))
            pickup = Location(rng.uniform(-5, 5), rng.uniform(-5, 5))
            radius = rng.uniform(1, 20)
            wanted = rng.choice(list(VehicleCategory))
            eligible = [( ((x-pickup.x)**2 + (y-pickup.y)**2) ** .5, identifier)
                        for identifier, x, y, category, available in rows
                        if available and category is wanted
                        and ((x-pickup.x)**2 + (y-pickup.y)**2) ** .5 <= radius]
            expected = min(eligible)[1] if eligible else None
            rider_request = request(f"case-{case}", pickup, Location(0, 0), wanted, radius)
            actual = service.request_ride(rider_request).driver_id
            self.assertEqual(actual, expected)

    def test_ten_concurrent_riders_compete_for_one_driver(self):
        service = setup_service()
        add_driver(service, "only", 0, 0)
        barrier = threading.Barrier(10)
        results = []
        errors = []

        def work(index):
            try:
                service.register_rider(f"rider-{index}", f"R{index}")
                barrier.wait()
                results.append(service.request_ride(request(f"key-{index}", rider=f"rider-{index}")))
            except Exception as exc:  # collected for assertion on main thread
                errors.append(exc)

        threads = [threading.Thread(target=work, args=(i,)) for i in range(10)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(3)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(sum(ride.driver_id == "only" for ride in results), 1)
        self.assertEqual(sum(ride.status is RideStatus.NO_DRIVER_AVAILABLE for ride in results), 9)
        self.assertEqual(service.drivers["only"].active_ride_id,
                         next(ride.ride_id for ride in results if ride.driver_id == "only"))

    def test_concurrent_duplicate_ride_requests_create_one_ride(self):
        service = setup_service()
        add_driver(service, "d", 0, 0)
        barrier = threading.Barrier(8)
        results, errors = [], []

        def work():
            try:
                barrier.wait()
                results.append(service.request_ride(request("same-key")))
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=work) for _ in range(8)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(3)
        self.assertEqual(errors, [])
        self.assertEqual(len({ride.ride_id for ride in results}), 1)
        self.assertEqual(len(service.rides), 1)

    def test_concurrent_competing_rides_preserve_driver_uniqueness(self):
        service = setup_service()
        add_driver(service, "d1", 0, 0)
        add_driver(service, "d2", 1, 0)
        service.register_rider("r2", "R2")
        barrier = threading.Barrier(2)
        rides = []

        def work(rider, key):
            barrier.wait()
            rides.append(service.request_ride(request(key, rider=rider)))

        threads = [threading.Thread(target=work, args=("r1", "a")),
                   threading.Thread(target=work, args=("r2", "b"))]
        for thread in threads: thread.start()
        for thread in threads: thread.join(3)
        assigned = [ride.driver_id for ride in rides if ride.driver_id]
        self.assertEqual(len(assigned), 2)
        self.assertEqual(len(set(assigned)), 2)

    def test_driver_going_offline_races_with_matching(self):
        service = setup_service()
        driver = add_driver(service, "d", 0, 0)
        barrier = threading.Barrier(2)
        results, errors = [], []

        def request_thread():
            try:
                barrier.wait()
                results.append(service.request_ride(request()))
            except Exception as exc:
                errors.append(exc)

        def offline_thread():
            try:
                barrier.wait()
                service.set_driver_availability("d", False)
            except InvalidTransition:
                # Assignment won the mutex race, so reserved driver may not
                # disappear from the active ride.
                pass
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=request_thread),
                   threading.Thread(target=offline_thread)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(3)
        self.assertEqual(errors, [])
        self.assertFalse(any(thread.is_alive() for thread in threads))
        ride = results[0]
        if ride.driver_id is None:
            self.assertEqual(ride.status, RideStatus.NO_DRIVER_AVAILABLE)
            self.assertEqual(driver.status, DriverStatus.OFFLINE)
        else:
            self.assertEqual(ride.driver_id, "d")
            self.assertEqual(driver.status, DriverStatus.RESERVED)
            self.assertEqual(driver.active_ride_id, ride.ride_id)

    def test_cancellation_races_with_new_assignment_without_double_booking(self):
        service = setup_service()
        service.register_rider("r2", "R2")
        driver = add_driver(service, "d", 0, 0)
        first = service.request_ride(request("first"))
        barrier = threading.Barrier(2)
        second_results, errors = [], []

        def cancel():
            try:
                barrier.wait()
                service.cancel_by_rider(first.ride_id)
            except Exception as exc: errors.append(exc)

        def book():
            try:
                barrier.wait()
                second_results.append(service.request_ride(request("second", rider="r2")))
            except Exception as exc: errors.append(exc)

        threads = [threading.Thread(target=cancel), threading.Thread(target=book)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(3)
        self.assertEqual(errors, [])
        self.assertFalse(any(t.is_alive() for t in threads))
        active = [ride for ride in service.rides.values()
                  if ride.status in (RideStatus.DRIVER_ASSIGNED, RideStatus.ACCEPTED,
                                     RideStatus.DRIVER_ARRIVED, RideStatus.IN_PROGRESS)]
        self.assertLessEqual(len(active), 1)
        self.assertEqual(driver.active_ride_id, active[0].ride_id if active else None)

    def test_concurrent_payment_retries_are_idempotent(self):
        entered = threading.Event()
        release = threading.Event()
        calls = []

        def provider(amount, attempt):
            calls.append((amount, attempt))
            entered.set()
            release.wait(2)
            return True

        service = PaymentService(provider=provider)
        results = []
        barrier = threading.Barrier(2)

        def charge():
            barrier.wait()
            results.append(service.charge("ride", 500, "same-payment"))

        threads = [threading.Thread(target=charge) for _ in range(2)]
        for thread in threads: thread.start()
        self.assertTrue(entered.wait(2))
        release.set()
        for thread in threads: thread.join(3)
        self.assertEqual(len(calls), 1)
        self.assertEqual(results[0].payment_id, results[1].payment_id)
        self.assertEqual(len([row for row in service.history if row.status is PaymentStatus.SUCCEEDED]), 1)


if __name__ == "__main__":
    unittest.main()
