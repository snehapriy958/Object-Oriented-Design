"""Deterministic booking lifecycle, expiry, payment and concurrency tests."""

import threading
import unittest
from datetime import datetime, timedelta, timezone

from movie_ticket_booking import (
    AuthorizationError, BookingRepository, BookingService, BookingStatus,
    CatalogueRepository, CatalogueService, Clock, CompensationStatus,
    ConfigurablePricingStrategy, ConfirmationFailurePoint, IdempotencyConflict,
    NotFoundError, PaymentService, PaymentStatus, ProviderResult, RefundService,
    RefundStatus, ReservationConflict,
    ReservationExpired, ReservationRepository, ReservationService,
    ReservationStatus, Seat, SeatCategory, SeatLockManager, SeatStatus,
    ShowRepository, ShowService, SimulatedPaymentProvider, SystemClock,
    Theatre, ValidationError,
)


class FakeClock(Clock):
    def __init__(self, current):
        self._current = current
        self._lock = threading.Lock()

    def now(self):
        with self._lock:
            return self._current

    def advance(self, duration):
        with self._lock:
            self._current += duration


class BlockingPaymentProvider(SimulatedPaymentProvider):
    """Provider that pauses charge on events to make races deterministic."""

    def __init__(self, refund_outcomes=()):
        super().__init__(refund_outcomes=refund_outcomes)
        self.entered = threading.Event()
        self.proceed = threading.Event()

    def charge(self, idempotency_key, amount_minor):
        self.entered.set()
        if not self.proceed.wait(timeout=4):
            return ProviderResult(False, failure_reason="test provider timed out")
        return super().charge(idempotency_key, amount_minor)


class MovieTicketBookingTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock(datetime(2030, 1, 2, 9, 0, tzinfo=timezone.utc))
        self.catalogue = CatalogueRepository()
        self.catalogue_service = CatalogueService(self.catalogue)
        self.catalogue_service.register_user("alice", "Alice")
        self.catalogue_service.register_user("bob", "Bob")
        self.catalogue_service.register_user("carol", "Carol")
        self.catalogue_service.add_movie("M1", "Example Film", timedelta(hours=2))
        self.catalogue_service.add_city("C1", "Mumbai")
        self.theatre = self.catalogue_service.add_theatre("T1", "Central", "C1")
        seats = (
            Seat("A1", "A", 1, SeatCategory.REGULAR),
            Seat("A2", "A", 2, SeatCategory.REGULAR),
            Seat("A3", "A", 3, SeatCategory.REGULAR),
            Seat("B1", "B", 1, SeatCategory.PREMIUM),
            Seat("V1", "V", 1, SeatCategory.VIP),
        )
        self.screen = self.catalogue_service.add_screen("T1", "S1", "Screen 1", seats)
        self.show_repository = ShowRepository(self.catalogue)
        self.show_service = ShowService(self.catalogue, self.show_repository)
        starts = datetime(2030, 1, 2, 10, 0, tzinfo=timezone.utc)
        self.show = self.show_service.schedule("morning", "M1", "T1", "S1", starts)
        self.evening = self.show_service.schedule(
            "evening", "M1", "T1", "S1",
            datetime(2030, 1, 2, 19, 0, tzinfo=timezone.utc))
        self.pricing = ConfigurablePricingStrategy(
            {SeatCategory.REGULAR: 1000, SeatCategory.PREMIUM: 1500,
             SeatCategory.VIP: 2500}, booking_fee_minor=100,
            weekend_surcharge_minor=100, peak_surcharge_minor=200)
        self.reservation_repository = ReservationRepository()
        self.seat_locks = SeatLockManager()
        self.reservation_service = ReservationService(
            self.catalogue, self.show_repository, self.reservation_repository,
            self.seat_locks, self.clock, self.pricing)
        self.provider = SimulatedPaymentProvider()
        self.payment_service = PaymentService(self.provider)
        self.booking_repository = BookingRepository()
        self.refund_service = RefundService(self.payment_service)
        self.booking_service = BookingService(
            self.show_repository, self.reservation_service,
            self.reservation_repository, self.booking_repository,
            self.payment_service, self.refund_service, self.clock)

    def reserve(self, user="alice", seats=("A1",), ttl=timedelta(minutes=5), show="morning"):
        return self.reservation_service.reserve(user, show, seats, ttl)

    def test_catalogue_registration_show_discovery_and_screen_configuration(self):
        self.assertEqual(self.show.movie_id, "M1")
        self.assertEqual(self.show_service.discover("C1", "M1"), (self.show, self.evening))
        self.assertEqual(len(self.theatre.screens), 1)
        self.assertEqual(len(self.screen.seats), 5)
        with self.assertRaises(ValidationError):
            self.catalogue_service.register_user("alice", "Duplicate")
        with self.assertRaises(NotFoundError):
            self.show_service.discover("unknown")

    def test_invalid_show_and_overlapping_screen_schedule(self):
        with self.assertRaises(ValidationError):
            self.show_service.schedule("overlap", "M1", "T1", "S1",
                                       datetime(2030, 1, 2, 11, 0, tzinfo=timezone.utc))
        with self.assertRaises(ValidationError):
            self.show_service.schedule("naive", "M1", "T1", "S1",
                                       datetime(2030, 1, 5, 10, 0))
        with self.assertRaises(NotFoundError):
            self.show_service.schedule("bad-movie", "none", "T1", "S1",
                                       datetime(2030, 1, 5, 10, 0, tzinfo=timezone.utc))

    def test_seat_validation_categories_and_show_isolation(self):
        with self.assertRaises(ValidationError):
            Seat("", "A", 1, SeatCategory.REGULAR)
        with self.assertRaises(ValidationError):
            Seat("A0", "A", 0, SeatCategory.REGULAR)
        self.reserve(seats=("A1",), show="morning")
        self.assertEqual(self.show._show_seats["A1"].status, SeatStatus.HELD)
        evening_available = self.reservation_service.available_seats("evening")
        self.assertIn("A1", [seat.seat_id for seat in evening_available])
        self.assertNotIn("A1", [seat.seat_id for seat in
                                 self.reservation_service.available_seats("morning")])

    def test_atomic_multi_seat_reservation_and_invalid_selections(self):
        self.reserve(user="bob", seats=("A2",))
        before = {seat_id: seat.status for seat_id, seat in self.show._show_seats.items()}
        with self.assertRaises(ReservationConflict):
            self.reserve(user="alice", seats=("A1", "A2", "A3"))
        self.assertEqual({seat_id: seat.status for seat_id, seat in
                          self.show._show_seats.items()}, before)
        for invalid in (("NOPE",), ("A1", "A1"), ()):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                self.reserve(seats=invalid)

    def test_successful_multi_seat_booking_price_snapshot_and_history(self):
        reservation = self.reserve(seats=("A1", "B1"))
        self.assertEqual(reservation.price_snapshot, (("A1", 1000), ("B1", 1500)))
        self.assertEqual(reservation.total_price_minor, 2600)
        booking = self.booking_service.confirm(reservation.reservation_id, "alice", "confirm-1")
        self.assertEqual(booking.status, BookingStatus.CONFIRMED)
        self.assertEqual(booking.total_price_minor, 2600)
        self.assertEqual(self.show._show_seats["A1"].status, SeatStatus.BOOKED)
        self.assertEqual(self.show._show_seats["B1"].booking_id, booking.booking_id)
        self.assertEqual(self.booking_service.history_for("alice"), (booking,))
        self.assertEqual(self.show_service.occupancy_percent("morning"), 40)
        self.assertEqual(self.show._show_seats["A2"].status, SeatStatus.AVAILABLE)

    def test_expiry_boundary_releases_hold_and_other_user_can_reserve(self):
        reservation = self.reserve(ttl=timedelta(minutes=5))
        self.clock.advance(timedelta(minutes=5))  # expiry is inclusive: now >= expires_at
        self.assertEqual(self.reservation_service.cleanup_expired("morning"), 1)
        self.assertEqual(reservation.status, ReservationStatus.EXPIRED)
        self.assertEqual(self.show._show_seats["A1"].status, SeatStatus.AVAILABLE)
        with self.assertRaises(ReservationExpired):
            self.booking_service.confirm(reservation.reservation_id, "alice", "after-expiry")
        replacement = self.reserve(user="bob")
        self.assertEqual(replacement.status, ReservationStatus.HELD)

    def test_hold_is_also_released_when_show_starts_before_long_ttl(self):
        reservation = self.reserve(ttl=timedelta(hours=2))
        self.clock.advance(timedelta(hours=1))
        self.assertEqual(self.reservation_service.cleanup_expired("morning"), 1)
        self.assertEqual(reservation.status, ReservationStatus.EXPIRED)
        self.assertEqual(self.show._show_seats["A1"].status, SeatStatus.AVAILABLE)
        with self.assertRaises(ValidationError):
            self.reserve(user="bob")

    def test_reservation_owner_and_release_rules(self):
        reservation = self.reserve()
        with self.assertRaises(AuthorizationError):
            self.reservation_service.release(reservation.reservation_id, "bob")
        released = self.reservation_service.release(reservation.reservation_id, "alice")
        self.assertEqual(released.status, ReservationStatus.RELEASED)
        self.assertEqual(self.show._show_seats["A1"].status, SeatStatus.AVAILABLE)

    def test_failed_payment_keeps_hold_until_expiry_and_can_retry_with_new_key(self):
        reservation = self.reserve()
        provider = SimulatedPaymentProvider(charge_outcomes=(False, True))
        self._replace_payment_service(provider)
        failed = self.booking_service.confirm(reservation.reservation_id, "alice", "attempt-1")
        self.assertEqual(failed.status, BookingStatus.FAILED)
        self.assertEqual(self.payment_service.payment(failed.payment_id).status, PaymentStatus.FAILED)
        self.assertEqual(reservation.status, ReservationStatus.HELD)
        self.assertEqual(self.show._show_seats["A1"].status, SeatStatus.HELD)
        succeeded = self.booking_service.confirm(reservation.reservation_id, "alice", "attempt-2")
        self.assertEqual(succeeded.status, BookingStatus.CONFIRMED)

    def _replace_payment_service(self, provider):
        self.payment_service = PaymentService(provider)
        self.booking_service.payments = self.payment_service
        self.booking_service.refunds.payments = self.payment_service
        self.provider = provider

    def test_duplicate_confirmation_and_payment_idempotency(self):
        reservation = self.reserve()
        booking = self.booking_service.confirm(reservation.reservation_id, "alice", "same-key")
        self.assertIs(self.booking_service.confirm(
            reservation.reservation_id, "alice", "same-key"), booking)
        self.assertEqual(self.provider.charge_calls, 1)
        direct = PaymentService(SimulatedPaymentProvider())
        first = direct.charge(1000, "provider-key")
        second = direct.charge(1000, "provider-key")
        self.assertIs(first, second)
        with self.assertRaises(IdempotencyConflict):
            direct.charge(1001, "provider-key")

    def test_concurrent_duplicate_payment_key_charges_provider_once(self):
        provider = BlockingPaymentProvider()
        payment_service = PaymentService(provider)
        barrier = threading.Barrier(2)
        results = []

        def charge():
            barrier.wait()
            results.append(payment_service.charge(1000, "concurrent-payment-key"))

        threads = [threading.Thread(target=charge) for _ in range(2)]
        for thread in threads:
            thread.start()
        self.assertTrue(provider.entered.wait(timeout=2))
        provider.proceed.set()
        for thread in threads:
            thread.join(timeout=3)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertIs(results[0], results[1])
        self.assertEqual(provider.charge_calls, 1)

    def test_refund_idempotency_prevents_duplicate_refund(self):
        reservation = self.reserve()
        booking = self.booking_service.confirm(reservation.reservation_id, "alice", "paid")
        payment = self.payment_service.payment(booking.payment_id)
        first = self.payment_service.refund(payment.payment_id, payment.amount_minor, "refund-once")
        second = self.payment_service.refund(payment.payment_id, payment.amount_minor, "refund-once")
        self.assertIs(first, second)
        self.assertEqual(self.provider.refund_calls, 1)
        self.assertEqual(payment.refunded_amount_minor, payment.amount_minor)

    def test_cancelled_booking_cannot_be_confirmed_again(self):
        reservation = self.reserve()
        booking = self.booking_service.confirm(reservation.reservation_id, "alice", "initial")
        self.booking_service.cancel(booking.booking_id, "alice", "cancel")
        result = self.booking_service.confirm(reservation.reservation_id, "alice", "new-key")
        self.assertIs(result, booking)
        self.assertEqual(result.status, BookingStatus.CANCELLED)
        self.assertEqual(self.provider.charge_calls, 1)

    def test_late_success_after_expiry_is_refunded_and_seat_stays_available_to_new_holder(self):
        reservation = self.reserve(ttl=timedelta(minutes=5))
        provider = BlockingPaymentProvider()
        self._replace_payment_service(provider)
        outcome = []
        worker = threading.Thread(target=lambda: outcome.append(
            self.booking_service.confirm(reservation.reservation_id, "alice", "late")))
        worker.start()
        self.assertTrue(provider.entered.wait(timeout=2))
        self.clock.advance(timedelta(minutes=5))
        self.reservation_service.cleanup_expired("morning")
        replacement = self.reserve(user="bob")
        provider.proceed.set()
        worker.join(timeout=3)
        self.assertFalse(worker.is_alive())
        booking = outcome[0]
        self.assertEqual(booking.status, BookingStatus.EXPIRED)
        self.assertEqual(booking.compensation_status, CompensationStatus.COMPLETED)
        self.assertEqual(self.payment_service.payment(booking.payment_id).refund_status,
                         RefundStatus.REFUNDED)
        self.assertEqual(self.show._show_seats["A1"].reservation_id,
                         replacement.reservation_id)
        self.assertEqual(provider.refund_calls, 1)

    def test_confirmation_and_expiry_race_uses_one_valid_transition(self):
        reservation = self.reserve(ttl=timedelta(minutes=5))
        provider = BlockingPaymentProvider()
        self._replace_payment_service(provider)
        result = []
        thread = threading.Thread(target=lambda: result.append(
            self.booking_service.confirm(reservation.reservation_id, "alice", "race")))
        thread.start()
        self.assertTrue(provider.entered.wait(timeout=2))
        self.clock.advance(timedelta(minutes=5))
        self.reservation_service.cleanup_expired("morning")
        provider.proceed.set()
        thread.join(timeout=3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result[0].status, BookingStatus.EXPIRED)
        self.assertNotEqual(self.show._show_seats["A1"].status, SeatStatus.BOOKED)
        self.assertEqual(result[0].compensation_status, CompensationStatus.COMPLETED)

    def test_concurrent_reservation_same_seat_has_single_winner(self):
        barrier = threading.Barrier(2)
        successes, failures = [], []

        def reserve(user):
            barrier.wait()
            try:
                successes.append(self.reserve(user=user))
            except ReservationConflict as error:
                failures.append(error)

        threads = [threading.Thread(target=reserve, args=(user,))
                   for user in ("alice", "bob")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=3)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual((len(successes), len(failures)), (1, 1))
        seat = self.show._show_seats["A1"]
        self.assertEqual(seat.status, SeatStatus.HELD)
        self.assertEqual(seat.reservation_id, successes[0].reservation_id)

    def test_concurrent_overlapping_multi_seat_holds_are_atomic(self):
        barrier = threading.Barrier(2)
        successes, failures = [], []

        def reserve(user, seats):
            barrier.wait()
            try:
                successes.append(self.reserve(user=user, seats=seats))
            except ReservationConflict as error:
                failures.append(error)

        threads = [
            threading.Thread(target=reserve, args=("alice", ("A1", "A2"))),
            threading.Thread(target=reserve, args=("bob", ("A2", "A3"))),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=3)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual((len(successes), len(failures)), (1, 1))
        winner = set(successes[0].seat_ids)
        self.assertEqual({seat_id for seat_id, seat in self.show._show_seats.items()
                          if seat.status is SeatStatus.HELD}, winner)

    def test_cancellation_racing_pending_payment_compensates_once(self):
        reservation = self.reserve()
        provider = BlockingPaymentProvider()
        self._replace_payment_service(provider)
        results = []
        thread = threading.Thread(target=lambda: results.append(
            self.booking_service.confirm(reservation.reservation_id, "alice", "cancel-race")))
        thread.start()
        self.assertTrue(provider.entered.wait(timeout=2))
        booking = self.booking_repository.history[0]
        cancelled = self.booking_service.cancel(booking.booking_id, "alice", "cancel-1")
        self.assertEqual(cancelled.status, BookingStatus.CANCELLED)
        provider.proceed.set()
        thread.join(timeout=3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(results[0].status, BookingStatus.CANCELLED)
        self.assertEqual(results[0].compensation_status, CompensationStatus.COMPLETED)
        self.assertEqual(provider.refund_calls, 1)
        self.assertEqual(self.show._show_seats["A1"].status, SeatStatus.AVAILABLE)

    def test_cancellation_refunds_full_amount_and_duplicate_does_not_refund_twice(self):
        reservation = self.reserve(seats=("A1", "B1"))
        booking = self.booking_service.confirm(reservation.reservation_id, "alice", "buy")
        cancelled = self.booking_service.cancel(booking.booking_id, "alice", "cancel-key")
        self.assertEqual(cancelled.status, BookingStatus.CANCELLED)
        self.assertEqual(cancelled.compensation_status, CompensationStatus.COMPLETED)
        refund = self.payment_service.refund_history[0]
        self.assertEqual(refund.amount_minor, booking.total_price_minor)
        self.assertEqual(self.show._show_seats["A1"].status, SeatStatus.AVAILABLE)
        self.assertIs(self.booking_service.cancel(booking.booking_id, "alice", "cancel-key"),
                      booking)
        self.booking_service.cancel(booking.booking_id, "alice", "another-key")
        self.assertEqual(self.provider.refund_calls, 1)

    def test_concurrent_cancellation_issues_one_refund(self):
        reservation = self.reserve()
        booking = self.booking_service.confirm(reservation.reservation_id, "alice", "concurrent-cancel-booking")
        barrier = threading.Barrier(2)
        results = []

        def cancel(index):
            barrier.wait()
            results.append(self.booking_service.cancel(
                booking.booking_id, "alice", f"concurrent-cancel-{index}"))

        threads = [threading.Thread(target=cancel, args=(i,)) for i in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=3)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertTrue(all(item is booking for item in results))
        self.assertEqual(self.provider.refund_calls, 1)
        self.assertEqual(booking.status, BookingStatus.CANCELLED)

    def test_unauthorized_cancel_and_cancellation_after_show_start(self):
        reservation = self.reserve()
        booking = self.booking_service.confirm(reservation.reservation_id, "alice", "owner")
        with self.assertRaises(AuthorizationError):
            self.booking_service.cancel(booking.booking_id, "bob", "wrong-owner")
        self.clock.advance(timedelta(hours=1))
        with self.assertRaises(ValidationError):
            self.booking_service.cancel(booking.booking_id, "alice", "too-late")
        self.assertEqual(booking.status, BookingStatus.CONFIRMED)

    def test_payment_success_confirmation_failure_is_compensated(self):
        reservation = self.reserve()
        booking = self.booking_service.confirm(
            reservation.reservation_id, "alice", "inject-confirm",
            ConfirmationFailurePoint.AFTER_PAYMENT_SUCCESS)
        self.assertEqual(booking.status, BookingStatus.FAILED)
        self.assertEqual(booking.compensation_status, CompensationStatus.COMPLETED)
        self.assertEqual(self.payment_service.payment(booking.payment_id).refund_status,
                         RefundStatus.REFUNDED)
        self.assertEqual(self.show._show_seats["A1"].status, SeatStatus.AVAILABLE)

    def test_refund_failure_is_explicit_and_not_silently_lost(self):
        reservation = self.reserve()
        provider = SimulatedPaymentProvider(refund_outcomes=(False,))
        self._replace_payment_service(provider)
        booking = self.booking_service.confirm(
            reservation.reservation_id, "alice", "refund-fail",
            ConfirmationFailurePoint.AFTER_PAYMENT_SUCCESS)
        self.assertEqual(booking.compensation_status, CompensationStatus.REQUIRED)
        self.assertEqual(self.payment_service.payment(booking.payment_id).refund_status,
                         RefundStatus.FAILED)
        self.assertEqual(self.payment_service.refund_history[0].status, RefundStatus.FAILED)
        self.assertEqual(self.show._show_seats["A1"].status, SeatStatus.AVAILABLE)

    def test_price_snapshot_survives_pricing_strategy_change(self):
        reservation = self.reserve()
        original = reservation.total_price_minor
        self.pricing.category_prices[SeatCategory.REGULAR] = 9999
        booking = self.booking_service.confirm(reservation.reservation_id, "alice", "snapshot")
        self.assertEqual(booking.total_price_minor, original)
        self.assertEqual(booking.price_snapshot, reservation.price_snapshot)

    def test_weekend_and_peak_category_pricing_and_occupancy(self):
        saturday = self.show_service.schedule(
            "weekend", "M1", "T1", "S1",
            datetime(2030, 1, 5, 19, 0, tzinfo=timezone.utc))
        quote = self.pricing.quote(saturday, [self.screen._seats["A1"],
                                              self.screen._seats["B1"],
                                              self.screen._seats["V1"]])
        # Regular 1000 + premium 1500 + VIP 2500; each gets 100 weekend + 200 peak.
        self.assertEqual(quote.seat_prices, (("A1", 1300), ("B1", 1800), ("V1", 2800)))
        self.assertEqual(quote.total_minor, 6000)
        self.assertEqual(self.show_service.occupancy_percent("weekend"), 0)


if __name__ == "__main__":
    unittest.main()
