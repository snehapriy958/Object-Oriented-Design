"""Thread-safe, in-memory ride booking domain and application services.

Coordinates and fares are deliberately educational approximations. This module
does not connect to maps, a payment network, or vehicle hardware.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from enum import Enum
from math import isfinite, sqrt
from threading import Lock
from typing import Callable, Iterable, Protocol
from uuid import uuid4


class RideBookingError(Exception):
    """Base class for expected domain errors."""


class ValidationError(RideBookingError):
    """Raised when input violates a domain constraint."""


class InvalidTransition(RideBookingError):
    """Raised when a ride cannot make the requested transition."""


class IdempotencyConflict(RideBookingError):
    """Raised when an idempotency key is reused for different input."""


class VehicleCategory(str, Enum):
    BIKE = "bike"
    AUTO = "auto"
    ECONOMY = "economy"
    PREMIUM = "premium"
    SUV = "suv"


class DriverStatus(str, Enum):
    OFFLINE = "offline"
    AVAILABLE = "available"
    RESERVED = "reserved"
    ON_TRIP = "on_trip"


class RideStatus(str, Enum):
    REQUESTED = "requested"
    DRIVER_ASSIGNED = "driver_assigned"
    ACCEPTED = "accepted"
    DRIVER_ARRIVED = "driver_arrived"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    NO_DRIVER_AVAILABLE = "no_driver_available"


class PaymentStatus(str, Enum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class Location:
    """Immutable planar coordinate in caller-defined distance units."""

    x: float
    y: float

    def __post_init__(self) -> None:
        if not isfinite(self.x) or not isfinite(self.y):
            raise ValidationError("coordinates must be finite")

    def distance_to(self, other: "Location") -> float:
        """Return Euclidean distance in the coordinate system's units."""
        return sqrt((self.x - other.x) ** 2 + (self.y - other.y) ** 2)


@dataclass(frozen=True, slots=True)
class Vehicle:
    vehicle_id: str
    category: VehicleCategory
    registration: str

    def __post_init__(self) -> None:
        if not self.vehicle_id.strip() or not self.registration.strip():
            raise ValidationError("vehicle id and registration are required")
        if not isinstance(self.category, VehicleCategory):
            raise ValidationError("invalid vehicle category")


@dataclass(slots=True)
class Rider:
    rider_id: str
    name: str
    ride_history: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Driver:
    driver_id: str
    name: str
    vehicle: Vehicle
    location: Location
    rating: float = 5.0
    status: DriverStatus = DriverStatus.OFFLINE
    ride_history: list[str] = field(default_factory=list)
    active_ride_id: str | None = None

    def __post_init__(self) -> None:
        if not self.driver_id.strip() or not self.name.strip():
            raise ValidationError("driver id and name are required")
        if not isfinite(self.rating) or not 0 <= self.rating <= 5:
            raise ValidationError("driver rating must be between 0 and 5")


@dataclass(frozen=True, slots=True)
class FareBreakdown:
    """Immutable fare snapshot, with all currency values in minor units."""

    base_minor: int
    distance_minor: int
    time_minor: int
    subtotal_minor: int
    surge_multiplier: Decimal
    total_minor: int
    distance_units: float
    duration_minutes: int

    def __post_init__(self) -> None:
        amounts = (self.base_minor, self.distance_minor, self.time_minor,
                   self.subtotal_minor, self.total_minor)
        if any(not isinstance(amount, int) or amount < 0 for amount in amounts):
            raise ValidationError("fare amounts must be nonnegative integer minor units")
        if not isfinite(self.distance_units) or self.distance_units < 0 or self.duration_minutes < 0:
            raise ValidationError("fare distance and duration must be nonnegative")


@dataclass(frozen=True, slots=True)
class PricingConfig:
    base_minor: int = 200
    distance_rate_minor: int = 100
    time_rate_minor: int = 25
    minimum_fare_minor: int = 300
    cancellation_fee_minor: int = 150

    def __post_init__(self) -> None:
        values = (self.base_minor, self.distance_rate_minor, self.time_rate_minor,
                  self.minimum_fare_minor, self.cancellation_fee_minor)
        if any(not isinstance(value, int) or value < 0 for value in values):
            raise ValidationError("pricing values must be nonnegative integer minor units")


class PricingStrategy(Protocol):
    """Fare calculation contract."""

    def calculate(self, distance: float, minutes: int, category: VehicleCategory,
                  surge: Decimal) -> FareBreakdown: ...


class StandardPricingStrategy:
    """Calculate a rounded fare using a frozen pricing configuration."""

    CATEGORY_MULTIPLIERS = {
        VehicleCategory.BIKE: Decimal("0.70"), VehicleCategory.AUTO: Decimal("0.85"),
        VehicleCategory.ECONOMY: Decimal("1.00"), VehicleCategory.PREMIUM: Decimal("1.70"),
        VehicleCategory.SUV: Decimal("1.50"),
    }

    def __init__(self, config: PricingConfig | None = None) -> None:
        self.config = config or PricingConfig()

    def calculate(self, distance: float, minutes: int, category: VehicleCategory,
                  surge: Decimal = Decimal("1")) -> FareBreakdown:
        if not isfinite(distance) or distance < 0 or minutes < 0:
            raise ValidationError("distance and duration must be nonnegative")
        if surge < 1:
            raise ValidationError("surge multiplier must be at least 1")
        factor = self.CATEGORY_MULTIPLIERS[category]
        base = self._money(Decimal(self.config.base_minor) * factor)
        distance_charge = self._money(Decimal(str(distance)) * self.config.distance_rate_minor * factor)
        time_charge = self._money(Decimal(minutes) * self.config.time_rate_minor * factor)
        subtotal = max(self.config.minimum_fare_minor, base + distance_charge + time_charge)
        total = self._money(Decimal(subtotal) * surge)
        return FareBreakdown(base, distance_charge, time_charge, subtotal, surge, total,
                             distance, minutes)

    @staticmethod
    def _money(amount: Decimal) -> int:
        return int(amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


class SurgePricingStrategy:
    """Deterministic demand/supply bands; pending requests drive demand."""

    def __init__(self, thresholds: tuple[tuple[float, Decimal], ...] =
                 ((1.0, Decimal("1.25")), (2.0, Decimal("1.50")),
                  (3.0, Decimal("2.00"))), maximum: Decimal = Decimal("3.00")) -> None:
        if maximum < 1 or any(ratio < 0 or multiplier < 1
                             for ratio, multiplier in thresholds):
            raise ValidationError("invalid surge policy")
        if (not maximum.is_finite()
                or any(not isfinite(ratio) or not multiplier.is_finite()
                       for ratio, multiplier in thresholds)):
            raise ValidationError("surge policy values must be finite")
        self.thresholds = tuple(sorted(thresholds, key=lambda item: item[0]))
        self.maximum = maximum

    def multiplier(self, pending_requests: int, available_drivers: int) -> Decimal:
        if pending_requests < 0 or available_drivers < 0:
            raise ValidationError("demand and supply counts must be nonnegative")
        if pending_requests == 0:
            return Decimal("1")
        ratio = float("inf") if available_drivers == 0 else pending_requests / available_drivers
        result = Decimal("1")
        for threshold, value in self.thresholds:
            if ratio >= threshold:
                result = value
        return min(result, self.maximum)


@dataclass(frozen=True, slots=True)
class DriverCandidate:
    driver: Driver
    distance: float


class DriverMatchingStrategy(Protocol):
    """Select one driver from already eligible candidates."""

    def select(self, candidates: Iterable[DriverCandidate]) -> DriverCandidate | None: ...


class NearestDriverStrategy:
    """Choose minimum pickup distance, then lexicographically smallest ID."""

    def select(self, candidates: Iterable[DriverCandidate]) -> DriverCandidate | None:
        return min(candidates, key=lambda c: (c.distance, c.driver.driver_id), default=None)


class RatingAwareMatchingStrategy:
    """Rank candidates by weighted normalized distance and rating penalty."""

    def __init__(self, alpha: float = 0.7, beta: float = 0.3,
                 max_distance: float = 10.0) -> None:
        if (not isfinite(alpha) or not isfinite(beta) or alpha < 0 or beta < 0
                or abs(alpha + beta - 1) > 1e-9 or not isfinite(max_distance)
                or max_distance <= 0):
            raise ValidationError("weights must be nonnegative and sum to 1; max distance > 0")
        self.alpha, self.beta, self.max_distance = alpha, beta, max_distance

    def score(self, candidate: DriverCandidate) -> float:
        distance_term = min(candidate.distance / self.max_distance, 1.0)
        rating_penalty = (5.0 - candidate.driver.rating) / 5.0
        return self.alpha * distance_term + self.beta * rating_penalty

    def select(self, candidates: Iterable[DriverCandidate]) -> DriverCandidate | None:
        return min(candidates, key=lambda c: (self.score(c), c.driver.driver_id), default=None)


@dataclass(frozen=True, slots=True)
class RideRequest:
    rider_id: str
    pickup: Location
    destination: Location
    category: VehicleCategory
    max_pickup_distance: float
    idempotency_key: str

    def __post_init__(self) -> None:
        if not self.rider_id or not self.idempotency_key:
            raise ValidationError("rider id and idempotency key are required")
        if not isinstance(self.category, VehicleCategory):
            raise ValidationError("invalid requested category")
        if not isfinite(self.max_pickup_distance) or self.max_pickup_distance < 0:
            raise ValidationError("pickup radius must be finite and nonnegative")


@dataclass(slots=True)
class Ride:
    ride_id: str
    rider_id: str
    pickup: Location
    destination: Location
    category: VehicleCategory
    max_pickup_distance: float
    status: RideStatus
    driver_id: str | None
    estimated_fare: FareBreakdown
    pricing_snapshot: PricingStrategy
    final_fare: FareBreakdown | None = None
    payment_id: str | None = None
    event_history: list["RideEvent"] = field(default_factory=list)
    idempotency_key: str = ""
    request_fingerprint: tuple[object, ...] = ()
    rejection_count: int = 0


@dataclass(frozen=True, slots=True)
class RideEvent:
    event_id: str
    ride_id: str
    event_type: str
    detail: str


@dataclass(frozen=True, slots=True)
class PaymentRecord:
    payment_id: str
    ride_id: str
    amount_minor: int
    status: PaymentStatus
    idempotency_key: str
    attempt: int


class EventPublisher:
    """Synchronous best-effort event publisher with subscriber isolation."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._subscribers: list[Callable[[RideEvent], None]] = []
        self.failures: list[tuple[RideEvent, Exception]] = []

    def subscribe(self, callback: Callable[[RideEvent], None]) -> None:
        with self._lock:
            self._subscribers.append(callback)

    def publish(self, event: RideEvent) -> None:
        with self._lock:
            subscribers = tuple(self._subscribers)
        for callback in subscribers:
            try:
                callback(event)
            except Exception as exc:  # subscriber errors cannot undo domain state
                with self._lock:
                    self.failures.append((event, exc))


class NotificationService:
    """Example event subscriber that retains delivered notifications."""

    def __init__(self) -> None:
        self.notifications: list[RideEvent] = []
        self._lock = Lock()

    def notify(self, event: RideEvent) -> None:
        with self._lock:
            self.notifications.append(event)


class PaymentService:
    """In-memory idempotent payment simulator with bounded retries."""

    def __init__(self, max_attempts: int = 2,
                 provider: Callable[[int, int], bool] | None = None) -> None:
        if max_attempts < 1:
            raise ValidationError("max attempts must be positive")
        self.max_attempts = max_attempts
        self.provider = provider or (lambda _amount, _attempt: True)
        self._lock = Lock()
        self._by_key: dict[str, PaymentRecord] = {}
        self.history: list[PaymentRecord] = []

    def charge(self, ride_id: str, amount_minor: int, idempotency_key: str) -> PaymentRecord:
        if not isinstance(amount_minor, int) or amount_minor < 0 or not idempotency_key:
            raise ValidationError("payment amount and idempotency key are invalid")
        with self._lock:
            existing = self._by_key.get(idempotency_key)
            if existing:
                if (existing.ride_id, existing.amount_minor) != (ride_id, amount_minor):
                    raise IdempotencyConflict("payment key reused with different payment data")
                if existing.status is PaymentStatus.SUCCEEDED:
                    return existing
            # Provider is deliberately a deterministic local fake. Its call is
            # serialized here; a network adapter must call outside this lock and
            # revalidate before persisting its result.
            for attempt in range(1, self.max_attempts + 1):
                try:
                    succeeded = bool(self.provider(amount_minor, attempt))
                except Exception:
                    succeeded = False
                record = PaymentRecord(str(uuid4()), ride_id, amount_minor,
                                       PaymentStatus.SUCCEEDED if succeeded else PaymentStatus.FAILED,
                                       idempotency_key, attempt)
                self.history.append(record)
                self._by_key[idempotency_key] = record
                if succeeded:
                    return record
            return self._by_key[idempotency_key]


class RideService:
    """Application service coordinating rides, drivers, pricing and events.

    All domain state below is process-local. A single lock makes state changes
    atomic for this educational implementation and keeps lock ordering simple.
    Subscriber callbacks are always invoked after releasing it.
    """

    _TRANSITIONS = {
        RideStatus.REQUESTED: {RideStatus.DRIVER_ASSIGNED, RideStatus.NO_DRIVER_AVAILABLE,
                               RideStatus.CANCELLED},
        RideStatus.DRIVER_ASSIGNED: {RideStatus.ACCEPTED, RideStatus.REQUESTED,
                                     RideStatus.CANCELLED},
        RideStatus.ACCEPTED: {RideStatus.DRIVER_ARRIVED, RideStatus.CANCELLED},
        RideStatus.DRIVER_ARRIVED: {RideStatus.IN_PROGRESS, RideStatus.CANCELLED},
        RideStatus.IN_PROGRESS: {RideStatus.COMPLETED},
        RideStatus.NO_DRIVER_AVAILABLE: set(), RideStatus.COMPLETED: set(),
        RideStatus.CANCELLED: set(),
    }

    def __init__(self, matching_strategy: DriverMatchingStrategy | None = None,
                 pricing_strategy: PricingStrategy | None = None,
                 surge_strategy: SurgePricingStrategy | None = None,
                 payment_service: PaymentService | None = None,
                 publisher: EventPublisher | None = None) -> None:
        self.matching_strategy = matching_strategy or NearestDriverStrategy()
        self.pricing_strategy = pricing_strategy or StandardPricingStrategy()
        self.surge_strategy = surge_strategy or SurgePricingStrategy()
        self.payment_service = payment_service or PaymentService()
        self.publisher = publisher or EventPublisher()
        self._lock = Lock()
        self.riders: dict[str, Rider] = {}
        self.drivers: dict[str, Driver] = {}
        self.rides: dict[str, Ride] = {}
        self._ride_requests: dict[str, str] = {}

    def register_rider(self, rider_id: str, name: str) -> Rider:
        if not rider_id.strip() or not name.strip():
            raise ValidationError("rider id and name are required")
        with self._lock:
            if rider_id in self.riders:
                raise ValidationError("duplicate rider id")
            rider = Rider(rider_id, name)
            self.riders[rider_id] = rider
            return rider

    def register_driver(self, driver_id: str, name: str, vehicle: Vehicle,
                        location: Location, rating: float = 5.0,
                        available: bool = True) -> Driver:
        driver = Driver(driver_id, name, vehicle, location, rating,
                        DriverStatus.AVAILABLE if available else DriverStatus.OFFLINE)
        with self._lock:
            if driver_id in self.drivers:
                raise ValidationError("duplicate driver id")
            self.drivers[driver_id] = driver
            return driver

    def set_driver_availability(self, driver_id: str, available: bool) -> None:
        with self._lock:
            driver = self._driver(driver_id)
            if driver.status in (DriverStatus.RESERVED, DriverStatus.ON_TRIP):
                raise InvalidTransition("assigned driver cannot change availability")
            driver.status = DriverStatus.AVAILABLE if available else DriverStatus.OFFLINE

    def update_driver_location(self, driver_id: str, location: Location) -> None:
        with self._lock:
            driver = self._driver(driver_id)
            driver.location = location

    def discover_nearby(self, pickup: Location, category: VehicleCategory,
                        radius: float) -> list[DriverCandidate]:
        if not isfinite(radius) or radius < 0:
            raise ValidationError("radius must be nonnegative")
        with self._lock:
            return sorted((DriverCandidate(d, d.location.distance_to(pickup))
                           for d in self.drivers.values()
                           if d.status is DriverStatus.AVAILABLE
                           and d.vehicle.category is category
                           and d.active_ride_id is None
                           and d.location.distance_to(pickup) <= radius),
                          key=lambda candidate: (candidate.distance, candidate.driver.driver_id))

    def request_ride(self, request: RideRequest) -> Ride:
        events: list[RideEvent] = []
        fingerprint = (request.rider_id, request.pickup, request.destination,
                       request.category, request.max_pickup_distance)
        with self._lock:
            rider = self.riders.get(request.rider_id)
            if rider is None:
                raise ValidationError("unknown rider")
            existing_id = self._ride_requests.get(request.idempotency_key)
            if existing_id:
                existing = self.rides[existing_id]
                if existing.request_fingerprint != fingerprint:
                    raise IdempotencyConflict("ride key reused with different request data")
                return existing
            pending = sum(ride.category is request.category and ride.status in (RideStatus.REQUESTED, RideStatus.DRIVER_ASSIGNED,
                                          RideStatus.ACCEPTED, RideStatus.DRIVER_ARRIVED,
                                          RideStatus.IN_PROGRESS) for ride in self.rides.values())
            supply = sum(d.status is DriverStatus.AVAILABLE
                         and d.vehicle.category is request.category for d in self.drivers.values())
            surge = self.surge_strategy.multiplier(pending + 1, supply)
            estimated_distance = request.pickup.distance_to(request.destination)
            fare = self.pricing_strategy.calculate(estimated_distance, 0, request.category, surge)
            ride = Ride(str(uuid4()), request.rider_id, request.pickup, request.destination,
                        request.category, request.max_pickup_distance, RideStatus.REQUESTED,
                        None, fare, self.pricing_strategy, idempotency_key=request.idempotency_key,
                        request_fingerprint=fingerprint)
            self.rides[ride.ride_id] = ride
            self._ride_requests[request.idempotency_key] = ride.ride_id
            events.append(self._event(ride, "RideRequested", "ride request created"))
            chosen = self._select_and_reserve(ride)
            if chosen is None:
                self._transition(ride, RideStatus.NO_DRIVER_AVAILABLE)
                events.append(self._event(ride, "NoDriverAvailable", "no eligible driver"))
            else:
                events.append(self._event(ride, "DriverAssigned", chosen.driver_id))
        self._publish(events)
        return ride

    def accept(self, ride_id: str, driver_id: str) -> None:
        self._driver_transition(ride_id, driver_id, RideStatus.ACCEPTED, "DriverAccepted")

    def reject(self, ride_id: str, driver_id: str) -> None:
        events: list[RideEvent] = []
        with self._lock:
            ride, driver = self._ride(ride_id), self._driver(driver_id)
            if ride.status is not RideStatus.DRIVER_ASSIGNED or ride.driver_id != driver_id:
                raise InvalidTransition("only the assigned driver can reject an unaccepted ride")
            self._release(driver, ride)
            ride.driver_id = None
            ride.rejection_count += 1
            self._transition(ride, RideStatus.REQUESTED)
            events.append(self._event(ride, "DriverRejected", driver_id))
            chosen = self._select_and_reserve(ride, excluded={driver_id})
            if chosen is None:
                self._transition(ride, RideStatus.NO_DRIVER_AVAILABLE)
                events.append(self._event(ride, "NoDriverAvailable", "reassignment exhausted"))
            else:
                events.append(self._event(ride, "DriverAssigned", chosen.driver_id))
        self._publish(events)

    def arrive(self, ride_id: str, driver_id: str) -> None:
        self._driver_transition(ride_id, driver_id, RideStatus.DRIVER_ARRIVED, "DriverArrived")

    def start(self, ride_id: str, driver_id: str) -> None:
        events: list[RideEvent] = []
        with self._lock:
            ride, driver = self._ride(ride_id), self._driver(driver_id)
            self._assert_assigned(ride, driver)
            if ride.status is not RideStatus.DRIVER_ARRIVED:
                raise InvalidTransition("ride must have an arrived driver before starting")
            driver.status = DriverStatus.ON_TRIP
            self._transition(ride, RideStatus.IN_PROGRESS)
            events.append(self._event(ride, "RideStarted", driver_id))
        self._publish(events)

    def complete(self, ride_id: str, driver_id: str, actual_distance: float,
                 duration_minutes: int, payment_succeeds: bool = True) -> PaymentRecord:
        events: list[RideEvent] = []
        with self._lock:
            ride, driver = self._ride(ride_id), self._driver(driver_id)
            self._assert_assigned(ride, driver)
            if ride.status is not RideStatus.IN_PROGRESS:
                raise InvalidTransition("only an in-progress ride can complete")
            surge = ride.estimated_fare.surge_multiplier
            final = ride.pricing_snapshot.calculate(actual_distance, duration_minutes,
                                                    ride.category, surge)
            ride.final_fare = final
            record = self.payment_service.charge(ride.ride_id, final.total_minor,
                                                 f"ride:{ride.ride_id}:final")
            ride.payment_id = record.payment_id
            if record.status is PaymentStatus.SUCCEEDED:
                self._transition(ride, RideStatus.COMPLETED)
                driver.ride_history.append(ride.ride_id)
                self._release(driver, ride, clear_ride_driver=False)
                self._rider(ride.rider_id).ride_history.append(ride.ride_id)
                events.append(self._event(ride, "RideCompleted", str(final.total_minor)))
                events.append(self._event(ride, "PaymentSucceeded", record.payment_id))
            else:
                # Physical trip is finished, but payment failure remains in the
                # payment ledger. Ride still becomes complete and is reconciled.
                self._transition(ride, RideStatus.COMPLETED)
                driver.ride_history.append(ride.ride_id)
                self._release(driver, ride, clear_ride_driver=False)
                self._rider(ride.rider_id).ride_history.append(ride.ride_id)
                events.append(self._event(ride, "RideCompleted", "payment collection pending"))
                events.append(self._event(ride, "PaymentFailed", record.payment_id))
        self._publish(events)
        return record

    def cancel_by_rider(self, ride_id: str) -> int:
        return self._cancel(ride_id, "RiderCancelled")

    def cancel_by_driver(self, ride_id: str, driver_id: str) -> int:
        with self._lock:
            ride = self._ride(ride_id)
            if ride.driver_id != driver_id:
                raise InvalidTransition("only the assigned driver may cancel")
        return self._cancel(ride_id, "DriverCancelled", expected_driver=driver_id)

    def retry_payment(self, ride_id: str, provider: Callable[[int, int], bool] | None = None) -> PaymentRecord:
        with self._lock:
            ride = self._ride(ride_id)
            if ride.status is not RideStatus.COMPLETED or ride.final_fare is None:
                raise InvalidTransition("only a completed ride can retry payment")
            if provider is not None:
                self.payment_service.provider = provider
            record = self.payment_service.charge(ride_id, ride.final_fare.total_minor,
                                                 f"ride:{ride_id}:final")
            event = self._event(ride, "PaymentSucceeded" if record.status is PaymentStatus.SUCCEEDED
                                else "PaymentFailed", record.payment_id)
        self._publish([event])
        return record

    def ride_history(self, rider_id: str) -> tuple[Ride, ...]:
        with self._lock:
            self._rider(rider_id)
            return tuple(ride for ride in self.rides.values() if ride.rider_id == rider_id)

    def _cancel(self, ride_id: str, event_type: str,
                expected_driver: str | None = None) -> int:
        events: list[RideEvent] = []
        with self._lock:
            ride = self._ride(ride_id)
            if expected_driver and ride.driver_id != expected_driver:
                raise InvalidTransition("assigned driver changed before cancellation")
            if ride.status not in (RideStatus.REQUESTED, RideStatus.DRIVER_ASSIGNED,
                                   RideStatus.ACCEPTED, RideStatus.DRIVER_ARRIVED):
                raise InvalidTransition("ride is not cancellable")
            had_driver = ride.driver_id is not None
            if ride.driver_id:
                self._release(self._driver(ride.driver_id), ride)
            fee = (self.pricing_strategy.config.cancellation_fee_minor
                   if had_driver and isinstance(self.pricing_strategy, StandardPricingStrategy) else 0)
            self._transition(ride, RideStatus.CANCELLED)
            events.append(self._event(ride, "RideCancelled", event_type))
            if fee:
                payment = self.payment_service.charge(ride.ride_id, fee,
                                                      f"ride:{ride.ride_id}:cancel")
                events.append(self._event(ride,
                    "PaymentSucceeded" if payment.status is PaymentStatus.SUCCEEDED else "PaymentFailed",
                    payment.payment_id))
        self._publish(events)
        return fee

    def _driver_transition(self, ride_id: str, driver_id: str,
                           target: RideStatus, event_type: str) -> None:
        with self._lock:
            ride, driver = self._ride(ride_id), self._driver(driver_id)
            self._assert_assigned(ride, driver)
            self._transition(ride, target)
            event = self._event(ride, event_type, driver_id)
        self._publish([event])

    def _select_and_reserve(self, ride: Ride,
                            excluded: set[str] | None = None) -> Driver | None:
        excluded = excluded or set()
        candidates = [DriverCandidate(driver, driver.location.distance_to(ride.pickup))
                      for driver in self.drivers.values()
                      if driver.driver_id not in excluded
                      and driver.status is DriverStatus.AVAILABLE
                      and driver.active_ride_id is None
                      and driver.vehicle.category is ride.category
                      and driver.location.distance_to(ride.pickup) <= ride.max_pickup_distance]
        selected = self.matching_strategy.select(candidates)
        if selected is None:
            return None
        # Selection and reservation happen under the same service lock.
        driver = selected.driver
        driver.status = DriverStatus.RESERVED
        driver.active_ride_id = ride.ride_id
        ride.driver_id = driver.driver_id
        self._transition(ride, RideStatus.DRIVER_ASSIGNED)
        return driver

    def _transition(self, ride: Ride, target: RideStatus) -> None:
        if target not in self._TRANSITIONS[ride.status]:
            raise InvalidTransition(f"cannot transition {ride.status.value} to {target.value}")
        ride.status = target

    def _release(self, driver: Driver, ride: Ride, clear_ride_driver: bool = True) -> None:
        if driver.active_ride_id == ride.ride_id:
            driver.active_ride_id = None
            driver.status = DriverStatus.AVAILABLE
        if clear_ride_driver and ride.driver_id == driver.driver_id:
            ride.driver_id = None

    def _assert_assigned(self, ride: Ride, driver: Driver) -> None:
        if ride.driver_id != driver.driver_id or driver.active_ride_id != ride.ride_id:
            raise InvalidTransition("driver is not assigned to this ride")

    def _ride(self, ride_id: str) -> Ride:
        try:
            return self.rides[ride_id]
        except KeyError as exc:
            raise ValidationError("unknown ride") from exc

    def _driver(self, driver_id: str) -> Driver:
        try:
            return self.drivers[driver_id]
        except KeyError as exc:
            raise ValidationError("unknown driver") from exc

    def _rider(self, rider_id: str) -> Rider:
        try:
            return self.riders[rider_id]
        except KeyError as exc:
            raise ValidationError("unknown rider") from exc

    @staticmethod
    def _event(ride: Ride, event_type: str, detail: str) -> RideEvent:
        event = RideEvent(str(uuid4()), ride.ride_id, event_type, detail)
        ride.event_history.append(event)
        return event

    def _publish(self, events: Iterable[RideEvent]) -> None:
        for event in events:
            self.publisher.publish(event)

