"""Demonstrate booking, adjacent intervals, pickup and a late return."""

from datetime import date

from car_rental import DateInterval, RentalService, VehicleCategory, WeekendPricing


def main() -> None:
    service = RentalService(WeekendPricing(2000), today=lambda: date(2026, 12, 14))
    service.add_location("airport", "Airport branch")
    service.add_vehicle("CAR-1", VehicleCategory.ECONOMY, "airport", 300000)
    service.register_customer("C-1", "Asha")
    period = DateInterval(date(2026, 12, 18), date(2026, 12, 21))
    print("Available:", [v.vehicle_id for v in service.search("airport", period)])
    booking = service.reserve("C-1", "CAR-1", period)
    print("Booking:", booking.status.value, "quote (paise):", booking.quote.total_minor)
    adjacent = DateInterval(date(2026, 12, 21), date(2026, 12, 23))
    print("Adjacent available:", [v.vehicle_id for v in service.search("airport", adjacent)])
    rental = service.pickup(booking.reservation_id, "C-1", period.start)
    returned = service.return_vehicle(rental.rental_id, date(2026, 12, 22))
    print("Returned; late fee (paise):", returned.late_fee_minor)
    print("Final amount (paise):", booking.quote.total_minor + returned.late_fee_minor)


if __name__ == "__main__":
    main()
