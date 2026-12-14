"""Run a deterministic end-to-end simulated movie booking."""

from datetime import datetime, timedelta, timezone

from movie_ticket_booking import (
    BookingRepository, BookingService, CatalogueRepository, CatalogueService,
    ConfigurablePricingStrategy, PaymentService, RefundService,
    ReservationRepository, ReservationService, Seat, SeatCategory,
    SeatLockManager, ShowRepository, ShowService, SimulatedPaymentProvider,
    SystemClock,
)


def format_inr(amount_minor: int) -> str:
    rupees, paise = divmod(amount_minor, 100)
    return f"INR {rupees}.{paise:02d}"


def main() -> None:
    catalogue = CatalogueRepository()
    catalogue_service = CatalogueService(catalogue)
    catalogue_service.register_user("U1", "Asha")
    catalogue_service.add_movie("M1", "The Example", timedelta(hours=2))
    catalogue_service.add_city("C1", "Mumbai")
    catalogue_service.add_theatre("T1", "Central Cinema", "C1")
    catalogue_service.add_screen("T1", "S1", "Screen 1", (
        Seat("A1", "A", 1, SeatCategory.REGULAR),
        Seat("A2", "A", 2, SeatCategory.REGULAR),
        Seat("B1", "B", 1, SeatCategory.PREMIUM),
    ))
    shows = ShowRepository(catalogue)
    show_service = ShowService(catalogue, shows)
    starts_at = datetime.now(timezone.utc) + timedelta(days=1)
    show = show_service.schedule("SHOW1", "M1", "T1", "S1", starts_at)

    clock = SystemClock()
    reservations = ReservationRepository()
    reservation_service = ReservationService(
        catalogue, shows, reservations, SeatLockManager(), clock,
        ConfigurablePricingStrategy(
            {SeatCategory.REGULAR: 1200, SeatCategory.PREMIUM: 1800},
            booking_fee_minor=150,
        ),
    )
    provider = SimulatedPaymentProvider()
    payments = PaymentService(provider)
    bookings = BookingRepository()
    booking_service = BookingService(
        shows, reservation_service, reservations, bookings,
        payments, RefundService(payments), clock,
    )

    print(f"Discovered show: {show.show_id} in city C1")
    available = reservation_service.available_seats(show.show_id)
    print("Available seats:", ", ".join(seat.seat_id for seat in available))
    reservation = reservation_service.reserve(
        "U1", show.show_id, ("A1", "A2"), timedelta(minutes=5))
    print(f"Held seats {reservation.seat_ids}; price snapshot "
          f"{format_inr(reservation.total_price_minor)}")
    booking = booking_service.confirm(reservation.reservation_id, "U1", "demo-booking-001")
    print(f"Booking {booking.booking_id}: {booking.status.value}")
    print(f"Payment: {payments.payment(booking.payment_id).status.value}")
    print("Final seat states:", {seat.seat_id: seat.status.value for seat in show.show_seats})


if __name__ == "__main__":
    main()
