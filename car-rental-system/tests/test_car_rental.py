"""Deterministic tests for rental intervals, pricing and allocation."""

import itertools
import random
import threading
import unittest
from datetime import date, datetime, timedelta

from car_rental import (
    AvailabilityError, DateInterval, DailyPricing, DurationDiscountPricing,
    NotFoundError, PriceQuote, RentalError, RentalService, ReservationStatus,
    ValuedInterval, VehicleCategory, VehicleStatus, WeekendPricing,
    select_maximum_intervals, select_weighted_intervals,
)


class RentalTests(unittest.TestCase):
    def setUp(self):
        self.today = date(2026, 12, 14)
        self.service = RentalService(today=lambda: self.today)
        self.service.add_location("L", "Airport")
        self.service.add_location("M", "City")
        self.service.add_vehicle("V", VehicleCategory.ECONOMY, "L", 10000)
        self.service.register_customer("A", "Asha")
        self.service.register_customer("B", "Ben")

    def period(self, start, end):
        return DateInterval(self.today + timedelta(days=start), self.today + timedelta(days=end))

    def test_intervals_overlap_and_adjacency(self):
        first = self.period(1, 4)
        self.assertTrue(first.overlaps(self.period(3, 6)))
        self.assertTrue(first.overlaps(self.period(2, 3)))
        self.assertFalse(first.overlaps(self.period(4, 6)))
        self.assertFalse(first.overlaps(self.period(0, 1)))
        self.assertEqual(first.days, 3)

    def test_invalid_dates_and_inputs(self):
        for start, end in ((1, 1), (3, 2)):
            with self.assertRaises(RentalError):
                self.period(start, end)
        with self.assertRaises(RentalError):
            DateInterval(datetime(2026, 1, 1), date(2026, 1, 2))
        with self.assertRaises(RentalError):
            self.service.reserve("A", "V", self.period(-1, 1))
        with self.assertRaises(NotFoundError):
            self.service.reserve("missing", "V", self.period(1, 2))
        with self.assertRaises(RentalError):
            self.service.add_vehicle("bad", VehicleCategory.SUV, "L", 0)
        with self.assertRaises(RentalError):
            PriceQuote(100, discount_minor=101)

    def test_search_filters_location_category_and_reserved_dates(self):
        self.service.add_vehicle("S", VehicleCategory.SUV, "L", 20000)
        self.service.add_vehicle("C", VehicleCategory.ECONOMY, "M", 12000)
        self.service.reserve("A", "V", self.period(1, 4))
        self.assertEqual([v.vehicle_id for v in self.service.search("L", self.period(2, 3))], ["S"])
        self.assertEqual(self.service.search("L", self.period(2, 3), VehicleCategory.ECONOMY), ())
        self.assertEqual([v.vehicle_id for v in self.service.search("M", self.period(2, 3))], ["C"])

    def test_overlapping_booking_rejected_adjacent_allowed(self):
        first = self.service.reserve("A", "V", self.period(1, 4))
        with self.assertRaises(AvailabilityError):
            self.service.reserve("B", "V", self.period(3, 5))
        second = self.service.reserve("B", "V", self.period(4, 6))
        self.assertNotEqual(first.reservation_id, second.reservation_id)

    def test_cancellation_owner_and_release(self):
        booking = self.service.reserve("A", "V", self.period(1, 4))
        with self.assertRaises(RentalError):
            self.service.cancel(booking.reservation_id, "B")
        cancelled = self.service.cancel(booking.reservation_id, "A")
        self.assertEqual(cancelled.status, ReservationStatus.CANCELLED)
        self.assertEqual(len(self.service.search("L", self.period(1, 4))), 1)
        with self.assertRaises(RentalError):
            self.service.cancel(booking.reservation_id, "A")

    def test_pickup_return_and_late_fee(self):
        booking = self.service.reserve("A", "V", self.period(1, 4))
        with self.assertRaises(RentalError):
            self.service.pickup(booking.reservation_id, "B", self.period(1, 4).start)
        with self.assertRaises(RentalError):
            self.service.pickup(booking.reservation_id, "A", self.today)
        rental = self.service.pickup(booking.reservation_id, "A", self.period(1, 4).start)
        self.assertEqual(self.service.vehicle("V").status, VehicleStatus.RENTED)
        with self.assertRaises(RentalError):
            self.service.return_vehicle(rental.rental_id, self.today)
        returned = self.service.return_vehicle(rental.rental_id, self.period(6, 7).start)
        self.assertEqual(returned.late_fee_minor, 30000)
        self.assertEqual(self.service.reservation(booking.reservation_id).status, ReservationStatus.COMPLETED)
        self.assertEqual(self.service.vehicle("V").status, VehicleStatus.AVAILABLE)
        with self.assertRaises(RentalError):
            self.service.return_vehicle(rental.rental_id, self.period(7, 8).start)

    def test_active_vehicle_blocks_new_future_booking_until_return(self):
        booking = self.service.reserve("A", "V", self.period(1, 4))
        rental = self.service.pickup(booking.reservation_id, "A", self.period(1, 4).start)
        self.assertEqual(self.service.search("L", self.period(8, 9)), ())
        self.assertEqual(self.service.set_maintenance("V", False).status, VehicleStatus.RENTED)
        self.service.return_vehicle(rental.rental_id, self.period(4, 5).start)
        self.assertEqual(len(self.service.search("L", self.period(8, 9))), 1)

    def test_maintenance_excludes_vehicle_and_requires_no_live_bookings(self):
        booking = self.service.reserve("A", "V", self.period(1, 4))
        with self.assertRaises(AvailabilityError):
            self.service.set_maintenance("V", True)
        self.service.cancel(booking.reservation_id, "A")
        self.service.set_maintenance("V", True)
        self.assertEqual(self.service.search("L", self.period(1, 4)), ())
        with self.assertRaises(AvailabilityError):
            self.service.reserve("A", "V", self.period(1, 4))
        self.service.set_maintenance("V", False)
        self.assertEqual(len(self.service.search("L", self.period(1, 4))), 1)

    def test_pricing_strategies_and_quote_snapshot(self):
        vehicle = self.service.vehicle("V")
        weekend = DateInterval(date(2026, 12, 18), date(2026, 12, 21))
        self.assertEqual(DailyPricing().quote(vehicle, weekend).total_minor, 30000)
        self.assertEqual(WeekendPricing(2000).quote(vehicle, weekend).total_minor, 34000)
        self.assertEqual(DurationDiscountPricing(3, 1000).quote(vehicle, weekend).total_minor, 27000)
        service = RentalService(WeekendPricing(2000), today=lambda: self.today)
        service.add_location("L", "Airport")
        service.add_vehicle("V", VehicleCategory.ECONOMY, "L", 10000)
        service.register_customer("A", "Asha")
        booking = service.reserve("A", "V", weekend)
        self.assertEqual(booking.quote.total_minor, 34000)
        self.assertEqual(booking.late_daily_minor, 15000)

    def test_no_cancellation_or_second_pickup_after_pickup(self):
        booking = self.service.reserve("A", "V", self.period(1, 4))
        self.service.pickup(booking.reservation_id, "A", self.period(1, 4).start)
        with self.assertRaises(RentalError):
            self.service.cancel(booking.reservation_id, "A")
        with self.assertRaises(RentalError):
            self.service.pickup(booking.reservation_id, "A", self.period(1, 4).start)

    def test_concurrent_reservations_have_one_winner(self):
        barrier = threading.Barrier(11)
        results = []
        result_lock = threading.Lock()

        def reserve():
            barrier.wait()
            try:
                self.service.reserve("A", "V", self.period(1, 4))
                outcome = "confirmed"
            except AvailabilityError:
                outcome = "unavailable"
            with result_lock:
                results.append(outcome)

        threads = [threading.Thread(target=reserve) for _ in range(10)]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join(3)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(results.count("confirmed"), 1)
        self.assertEqual(results.count("unavailable"), 9)

    def test_interval_selection_matches_exhaustive_maximum(self):
        rng = random.Random(42)
        for _ in range(30):
            intervals = [self.period(start, start + rng.randint(1, 4))
                         for start in (rng.randint(0, 8) for _ in range(7))]
            chosen = select_maximum_intervals(intervals)
            self.assertTrue(all(a.end <= b.start for a, b in zip(chosen, chosen[1:])))
            maximum = max(len(subset) for size in range(8)
                          for subset in itertools.combinations(intervals, size)
                          if all(not a.overlaps(b) for a, b in itertools.combinations(subset, 2)))
            self.assertEqual(len(chosen), maximum)

    def test_weighted_interval_selection_matches_exhaustive_value(self):
        rng = random.Random(19)
        for _ in range(25):
            proposals = [ValuedInterval(self.period(start, start + rng.randint(1, 4)),
                                       rng.randint(1, 20))
                         for start in (rng.randint(0, 8) for _ in range(7))]
            selected = select_weighted_intervals(proposals)
            self.assertTrue(all(a.period.end <= b.period.start
                                for a, b in zip(selected, selected[1:])))
            maximum = max(sum(p.value_minor for p in subset) for size in range(8)
                          for subset in itertools.combinations(proposals, size)
                          if all(not a.period.overlaps(b.period)
                                 for a, b in itertools.combinations(subset, 2)))
            self.assertEqual(sum(p.value_minor for p in selected), maximum)


if __name__ == "__main__":
    unittest.main()
