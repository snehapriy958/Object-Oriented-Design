"""In-memory car rental scheduling and pricing using calendar dates."""

from __future__ import annotations

from abc import ABC, abstractmethod
from bisect import bisect_right
from dataclasses import dataclass, replace
from datetime import date
from enum import Enum
from threading import RLock
from typing import Callable, Iterable
from uuid import uuid4


class RentalError(ValueError):
    """Base error for invalid rental operations."""


class NotFoundError(RentalError):
    """A requested record does not exist."""


class AvailabilityError(RentalError):
    """A vehicle cannot be allocated for the requested operation."""


class VehicleCategory(Enum):
    ECONOMY = "economy"
    SUV = "suv"
    LUXURY = "luxury"
    VAN = "van"


class VehicleStatus(Enum):
    AVAILABLE = "available"
    RENTED = "rented"
    MAINTENANCE = "maintenance"


class ReservationStatus(Enum):
    CONFIRMED = "confirmed"
    PICKED_UP = "picked_up"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


def _identifier(value: str, label: str) -> None:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise RentalError(f"{label} must be a nonempty string without outer spaces.")


def _positive_integer(value: int, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise RentalError(f"{label} must be a positive integer.")


def _date(value: date) -> None:
    if type(value) is not date:
        raise RentalError("Use a calendar date without a time component.")


@dataclass(frozen=True, order=True)
class DateInterval:
    """Half-open calendar interval [start, end); end is the return date."""

    start: date
    end: date

    def __post_init__(self) -> None:
        _date(self.start)
        _date(self.end)
        if self.end <= self.start:
            raise RentalError("End date must be after start date.")

    @property
    def days(self) -> int:
        return (self.end - self.start).days

    def overlaps(self, other: DateInterval) -> bool:
        """Adjacent intervals do not overlap."""
        return self.start < other.end and other.start < self.end


def select_maximum_intervals(intervals: Iterable[DateInterval]) -> tuple[DateInterval, ...]:
    """Select a maximum number of nonoverlapping intervals for one resource.

    This planning helper assumes equal value per interval and does not book cars.
    """
    candidates = list(intervals)
    if any(not isinstance(item, DateInterval) for item in candidates):
        raise RentalError("All candidates must be date intervals.")
    selected: list[DateInterval] = []
    for interval in sorted(candidates, key=lambda item: (item.end, item.start)):
        if not selected or selected[-1].end <= interval.start:
            selected.append(interval)
    return tuple(selected)


@dataclass(frozen=True)
class ValuedInterval:
    """A proposed rental interval and its independent value for planning."""

    period: DateInterval
    value_minor: int

    def __post_init__(self) -> None:
        if not isinstance(self.period, DateInterval):
            raise RentalError("A date interval is required.")
        _positive_integer(self.value_minor, "Proposal value")


def select_weighted_intervals(proposals: Iterable[ValuedInterval]) -> tuple[ValuedInterval, ...]:
    """Maximize total value for one vehicle using weighted interval scheduling.

    Equal-value alternatives retain the earlier solution in end-date order.
    This is an offline planning helper and does not mutate reservations.
    """
    items = list(proposals)
    if any(not isinstance(item, ValuedInterval) for item in items):
        raise RentalError("All proposals must be valued intervals.")
    items.sort(key=lambda item: (item.period.end, item.period.start, item.value_minor))
    ends = [item.period.end for item in items]
    predecessors = [bisect_right(ends, item.period.start, 0, i) for i, item in enumerate(items)]
    best = [0] * (len(items) + 1)
    take = [False] * len(items)
    for i, item in enumerate(items):
        included = item.value_minor + best[predecessors[i]]
        if included > best[i]:
            best[i + 1] = included
            take[i] = True
        else:
            best[i + 1] = best[i]
    selected: list[ValuedInterval] = []
    i = len(items)
    while i:
        if take[i - 1]:
            selected.append(items[i - 1])
            i = predecessors[i - 1]
        else:
            i -= 1
    return tuple(reversed(selected))


@dataclass(frozen=True)
class Customer:
    customer_id: str
    name: str

    def __post_init__(self) -> None:
        _identifier(self.customer_id, "Customer ID")
        _identifier(self.name, "Customer name")


@dataclass(frozen=True)
class RentalLocation:
    location_id: str
    name: str

    def __post_init__(self) -> None:
        _identifier(self.location_id, "Location ID")
        _identifier(self.name, "Location name")


@dataclass(frozen=True)
class Vehicle:
    vehicle_id: str
    category: VehicleCategory
    location_id: str
    daily_rate_minor: int
    status: VehicleStatus = VehicleStatus.AVAILABLE

    def __post_init__(self) -> None:
        _identifier(self.vehicle_id, "Vehicle ID")
        _identifier(self.location_id, "Location ID")
        _positive_integer(self.daily_rate_minor, "Daily rate")
        if not isinstance(self.category, VehicleCategory) or not isinstance(self.status, VehicleStatus):
            raise RentalError("Invalid vehicle category or status.")


@dataclass(frozen=True)
class PriceQuote:
    """Booking price snapshot in minor units."""

    base_minor: int
    surcharge_minor: int = 0
    discount_minor: int = 0

    def __post_init__(self) -> None:
        values = (self.base_minor, self.surcharge_minor, self.discount_minor)
        if any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in values):
            raise RentalError("Quote amounts must be nonnegative integers.")
        if self.discount_minor > self.base_minor + self.surcharge_minor:
            raise RentalError("Discount exceeds the quoted amount.")

    @property
    def total_minor(self) -> int:
        return self.base_minor + self.surcharge_minor - self.discount_minor


class PricingStrategy(ABC):
    """Calculate a booking quote without mutating inventory."""

    @abstractmethod
    def quote(self, vehicle: Vehicle, period: DateInterval) -> PriceQuote:
        """Return an immutable quote for the entire interval."""


class DailyPricing(PricingStrategy):
    def quote(self, vehicle: Vehicle, period: DateInterval) -> PriceQuote:
        return PriceQuote(vehicle.daily_rate_minor * period.days)


class WeekendPricing(PricingStrategy):
    """Apply a basis-point surcharge to Saturday and Sunday rental days."""

    def __init__(self, surcharge_bps: int = 2000) -> None:
        if isinstance(surcharge_bps, bool) or not isinstance(surcharge_bps, int) or surcharge_bps < 0:
            raise RentalError("Weekend surcharge must be nonnegative basis points.")
        self.surcharge_bps = surcharge_bps

    def quote(self, vehicle: Vehicle, period: DateInterval) -> PriceQuote:
        weeks, remainder = divmod(period.days, 7)
        weekends = weeks * 2 + sum(
            (period.start.weekday() + offset) % 7 >= 5 for offset in range(remainder)
        )
        surcharge = (vehicle.daily_rate_minor * weekends * self.surcharge_bps + 5000) // 10000
        return PriceQuote(vehicle.daily_rate_minor * period.days, surcharge)


class DurationDiscountPricing(PricingStrategy):
    """Discount the base price when a rental reaches the configured duration."""

    def __init__(self, minimum_days: int = 7, discount_bps: int = 1000) -> None:
        _positive_integer(minimum_days, "Minimum days")
        if isinstance(discount_bps, bool) or not isinstance(discount_bps, int) or not 0 <= discount_bps <= 10000:
            raise RentalError("Discount must be between 0 and 10000 basis points.")
        self.minimum_days = minimum_days
        self.discount_bps = discount_bps

    def quote(self, vehicle: Vehicle, period: DateInterval) -> PriceQuote:
        base = vehicle.daily_rate_minor * period.days
        discount = (base * self.discount_bps + 5000) // 10000 if period.days >= self.minimum_days else 0
        return PriceQuote(base, discount_minor=discount)


@dataclass(frozen=True)
class Reservation:
    reservation_id: str
    customer_id: str
    vehicle_id: str
    period: DateInterval
    quote: PriceQuote
    late_daily_minor: int
    status: ReservationStatus = ReservationStatus.CONFIRMED


@dataclass(frozen=True)
class Rental:
    rental_id: str
    reservation_id: str
    vehicle_id: str
    pickup_date: date
    return_date: date | None = None
    late_fee_minor: int = 0


class RentalService:
    """Coordinate inventory and reservations under one in-process mutex.

    Returned records are immutable snapshots. Search is advisory, and booking
    rechecks availability while holding the same lock used for insertion.
    """

    def __init__(self, pricing: PricingStrategy | None = None,
                 today: Callable[[], date] = date.today, late_bps: int = 15000) -> None:
        _positive_integer(late_bps, "Late rate basis points")
        self._pricing = pricing or DailyPricing()
        self._today = today
        self._late_bps = late_bps
        self._lock = RLock()
        self._customers: dict[str, Customer] = {}
        self._locations: dict[str, RentalLocation] = {}
        self._vehicles: dict[str, Vehicle] = {}
        self._reservations: dict[str, Reservation] = {}
        self._by_vehicle: dict[str, list[str]] = {}
        self._rentals: dict[str, Rental] = {}

    @staticmethod
    def _get(records: dict, key: str, label: str):
        _identifier(key, f"{label} ID")
        try:
            return records[key]
        except KeyError as error:
            raise NotFoundError(f"Unknown {label} {key}.") from error

    def register_customer(self, customer_id: str, name: str) -> Customer:
        customer = Customer(customer_id, name)
        with self._lock:
            if customer_id in self._customers:
                raise RentalError("Customer already exists.")
            self._customers[customer_id] = customer
        return customer

    def add_location(self, location_id: str, name: str) -> RentalLocation:
        location = RentalLocation(location_id, name)
        with self._lock:
            if location_id in self._locations:
                raise RentalError("Location already exists.")
            self._locations[location_id] = location
        return location

    def add_vehicle(self, vehicle_id: str, category: VehicleCategory,
                    location_id: str, daily_rate_minor: int) -> Vehicle:
        vehicle = Vehicle(vehicle_id, category, location_id, daily_rate_minor)
        with self._lock:
            self._get(self._locations, location_id, "location")
            if vehicle_id in self._vehicles:
                raise RentalError("Vehicle already exists.")
            self._vehicles[vehicle_id] = vehicle
            self._by_vehicle[vehicle_id] = []
        return vehicle

    def vehicle(self, vehicle_id: str) -> Vehicle:
        with self._lock:
            return self._get(self._vehicles, vehicle_id, "vehicle")

    def reservation(self, reservation_id: str) -> Reservation:
        with self._lock:
            return self._get(self._reservations, reservation_id, "reservation")

    def _available(self, vehicle: Vehicle, period: DateInterval) -> bool:
        if vehicle.status is VehicleStatus.MAINTENANCE:
            return False
        for reservation_id in self._by_vehicle[vehicle.vehicle_id]:
            reservation = self._reservations[reservation_id]
            if reservation.status is ReservationStatus.PICKED_UP:
                # An active vehicle has no known actual return date yet.
                if reservation.period.start < period.end:
                    return False
            elif reservation.status is ReservationStatus.CONFIRMED and reservation.period.overlaps(period):
                return False
        return True

    def search(self, location_id: str, period: DateInterval,
               category: VehicleCategory | None = None) -> tuple[Vehicle, ...]:
        if not isinstance(period, DateInterval):
            raise RentalError("A date interval is required.")
        if category is not None and not isinstance(category, VehicleCategory):
            raise RentalError("Invalid vehicle category.")
        with self._lock:
            self._get(self._locations, location_id, "location")
            return tuple(sorted((v for v in self._vehicles.values()
                                 if v.location_id == location_id
                                 and (category is None or v.category is category)
                                 and self._available(v, period)), key=lambda v: v.vehicle_id))

    def reserve(self, customer_id: str, vehicle_id: str, period: DateInterval) -> Reservation:
        if not isinstance(period, DateInterval):
            raise RentalError("A date interval is required.")
        with self._lock:
            self._get(self._customers, customer_id, "customer")
            vehicle = self._get(self._vehicles, vehicle_id, "vehicle")
            today = self._today()
            _date(today)
            if period.start < today:
                raise RentalError("Reservations cannot start in the past.")
            if not self._available(vehicle, period):
                raise AvailabilityError("Vehicle is unavailable for this interval.")
            quote = self._pricing.quote(vehicle, period)
            if not isinstance(quote, PriceQuote):
                raise RentalError("Pricing strategy must return a PriceQuote.")
            late_daily = (vehicle.daily_rate_minor * self._late_bps + 9999) // 10000
            reservation = Reservation(str(uuid4()), customer_id, vehicle_id, period, quote, late_daily)
            self._reservations[reservation.reservation_id] = reservation
            self._by_vehicle[vehicle_id].append(reservation.reservation_id)
            return reservation

    def cancel(self, reservation_id: str, customer_id: str) -> Reservation:
        with self._lock:
            reservation = self._get(self._reservations, reservation_id, "reservation")
            if reservation.customer_id != customer_id:
                raise RentalError("Only the reservation owner may cancel.")
            if reservation.status is not ReservationStatus.CONFIRMED:
                raise RentalError("Only confirmed reservations can be cancelled.")
            updated = replace(reservation, status=ReservationStatus.CANCELLED)
            self._reservations[reservation_id] = updated
            return updated

    def pickup(self, reservation_id: str, customer_id: str, on: date) -> Rental:
        _date(on)
        with self._lock:
            reservation = self._get(self._reservations, reservation_id, "reservation")
            if reservation.customer_id != customer_id:
                raise RentalError("Only the reservation owner may pick up.")
            if reservation.status is not ReservationStatus.CONFIRMED:
                raise RentalError("Only confirmed reservations can be picked up.")
            if not reservation.period.start <= on < reservation.period.end:
                raise RentalError("Pickup must occur within the reserved interval.")
            vehicle = self._vehicles[reservation.vehicle_id]
            if vehicle.status is not VehicleStatus.AVAILABLE:
                raise AvailabilityError("Vehicle is not physically available for pickup.")
            rental = Rental(str(uuid4()), reservation_id, vehicle.vehicle_id, on)
            self._rentals[rental.rental_id] = rental
            self._reservations[reservation_id] = replace(reservation, status=ReservationStatus.PICKED_UP)
            self._vehicles[vehicle.vehicle_id] = replace(vehicle, status=VehicleStatus.RENTED)
            return rental

    def return_vehicle(self, rental_id: str, on: date) -> Rental:
        _date(on)
        with self._lock:
            rental = self._get(self._rentals, rental_id, "rental")
            if rental.return_date is not None:
                raise RentalError("Rental has already been returned.")
            if on < rental.pickup_date:
                raise RentalError("Return cannot precede pickup.")
            reservation = self._reservations[rental.reservation_id]
            late_days = max(0, (on - reservation.period.end).days)
            updated = replace(rental, return_date=on, late_fee_minor=late_days * reservation.late_daily_minor)
            vehicle = self._vehicles[rental.vehicle_id]
            self._rentals[rental_id] = updated
            self._reservations[reservation.reservation_id] = replace(reservation, status=ReservationStatus.COMPLETED)
            self._vehicles[vehicle.vehicle_id] = replace(vehicle, status=VehicleStatus.AVAILABLE)
            return updated

    def set_maintenance(self, vehicle_id: str, enabled: bool) -> Vehicle:
        if not isinstance(enabled, bool):
            raise RentalError("Maintenance flag must be boolean.")
        with self._lock:
            vehicle = self._get(self._vehicles, vehicle_id, "vehicle")
            if not enabled and vehicle.status is not VehicleStatus.MAINTENANCE:
                return vehicle
            if enabled and any(self._reservations[r].status in (ReservationStatus.CONFIRMED,
                                                                 ReservationStatus.PICKED_UP)
                               for r in self._by_vehicle[vehicle_id]):
                raise AvailabilityError("Resolve live reservations before maintenance.")
            status = VehicleStatus.MAINTENANCE if enabled else VehicleStatus.AVAILABLE
            updated = replace(vehicle, status=status)
            self._vehicles[vehicle_id] = updated
            return updated
