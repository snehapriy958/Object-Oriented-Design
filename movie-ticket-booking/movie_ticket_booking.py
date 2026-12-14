"""Thread-safe educational movie booking with show-scoped seat holds."""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from enum import Enum
from typing import Mapping, Optional, Sequence
from uuid import uuid4


class BookingSystemError(Exception):
    """Base exception for booking domain failures."""


class ValidationError(BookingSystemError):
    """Input or schedule configuration is invalid."""


class NotFoundError(BookingSystemError):
    """A referenced catalogue or booking entity does not exist."""


class ReservationConflict(BookingSystemError):
    """One or more requested show seats are no longer available."""


class ReservationExpired(BookingSystemError):
    """A hold reached its expiration boundary and cannot be confirmed."""


class AuthorizationError(BookingSystemError):
    """The caller does not own the reservation or booking."""


class IdempotencyConflict(BookingSystemError):
    """An idempotency key was reused for a different request."""


class PaymentError(BookingSystemError):
    """A payment or refund operation could not be completed."""


class SeatCategory(Enum):
    REGULAR = "regular"
    PREMIUM = "premium"
    VIP = "vip"


class SeatStatus(Enum):
    AVAILABLE = "available"
    HELD = "held"
    BOOKED = "booked"


class ReservationStatus(Enum):
    HELD = "held"
    CONFIRMING = "confirming"
    BOOKED = "booked"
    EXPIRED = "expired"
    RELEASED = "released"


class BookingStatus(Enum):
    PENDING_PAYMENT = "pending_payment"
    CONFIRMED = "confirmed"
    FAILED = "failed"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class PaymentStatus(Enum):
    PROCESSING = "processing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class RefundStatus(Enum):
    NONE = "none"
    PROCESSING = "processing"
    REFUNDED = "refunded"
    FAILED = "failed"


class CompensationStatus(Enum):
    NOT_REQUIRED = "not_required"
    PENDING = "pending"
    COMPLETED = "completed"
    REQUIRED = "required"


class ConfirmationFailurePoint(Enum):
    AFTER_PAYMENT_SUCCESS = "after_payment_success"


class Clock(ABC):
    """Injectable source of timezone-aware current time."""

    @abstractmethod
    def now(self) -> datetime:
        """Return current aware datetime."""


class SystemClock(Clock):
    """Production-shaped clock adapter for the local simulation."""

    def now(self) -> datetime:
        return datetime.now(timezone.utc)


@dataclass(frozen=True)
class User:
    user_id: str
    name: str

    def __post_init__(self) -> None:
        if not isinstance(self.user_id, str) or not self.user_id.strip():
            raise ValidationError("User ID cannot be empty.")
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValidationError("User name cannot be empty.")


@dataclass(frozen=True)
class City:
    city_id: str
    name: str

    def __post_init__(self) -> None:
        if not isinstance(self.city_id, str) or not self.city_id.strip():
            raise ValidationError("City ID cannot be empty.")
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValidationError("City name cannot be empty.")


@dataclass(frozen=True)
class Movie:
    movie_id: str
    title: str
    duration: timedelta

    def __post_init__(self) -> None:
        if not isinstance(self.movie_id, str) or not self.movie_id.strip():
            raise ValidationError("Movie ID cannot be empty.")
        if not isinstance(self.title, str) or not self.title.strip():
            raise ValidationError("Movie title cannot be empty.")
        if not isinstance(self.duration, timedelta) or self.duration <= timedelta(0):
            raise ValidationError("Movie duration must be positive.")


@dataclass(frozen=True)
class Seat:
    """Physical seat belonging to one screen, independent of any show."""

    seat_id: str
    row: str
    number: int
    category: SeatCategory

    def __post_init__(self) -> None:
        if not isinstance(self.seat_id, str) or not self.seat_id.strip():
            raise ValidationError("Seat ID cannot be empty.")
        if not isinstance(self.row, str) or not self.row.strip():
            raise ValidationError("Seat row cannot be empty.")
        if isinstance(self.number, bool) or not isinstance(self.number, int) or self.number <= 0:
            raise ValidationError("Seat number must be a positive integer.")
        if not isinstance(self.category, SeatCategory):
            raise ValidationError("Unknown seat category.")
        object.__setattr__(self, "seat_id", self.seat_id.strip())
        object.__setattr__(self, "row", self.row.strip())


@dataclass
class Screen:
    screen_id: str
    name: str
    _seats: dict[str, Seat]

    @property
    def seats(self) -> tuple[Seat, ...]:
        return tuple(self._seats.values())


@dataclass
class Theatre:
    theatre_id: str
    name: str
    city_id: str
    _screens: dict[str, Screen] = field(default_factory=dict)

    @property
    def screens(self) -> tuple[Screen, ...]:
        return tuple(self._screens.values())


@dataclass
class ShowSeat:
    """Seat availability instance belonging to one particular show."""

    seat: Seat
    status: SeatStatus = SeatStatus.AVAILABLE
    reservation_id: Optional[str] = None
    booking_id: Optional[str] = None

    @property
    def seat_id(self) -> str:
        return self.seat.seat_id


@dataclass(frozen=True)
class SeatAvailability:
    """Immutable query snapshot so callers cannot mutate show inventory."""

    seat_id: str
    row: str
    number: int
    category: SeatCategory
    status: SeatStatus


@dataclass
class Show:
    show_id: str
    movie_id: str
    theatre_id: str
    screen_id: str
    starts_at: datetime
    ends_at: datetime
    _show_seats: dict[str, ShowSeat]

    @property
    def show_seats(self) -> tuple[ShowSeat, ...]:
        return tuple(self._show_seats.values())


@dataclass(frozen=True)
class PriceQuote:
    seat_prices: tuple[tuple[str, int], ...]
    booking_fee_minor: int

    @property
    def total_minor(self) -> int:
        return sum(price for _, price in self.seat_prices) + self.booking_fee_minor


class PricingStrategy(ABC):
    """Price policy abstraction; amounts use integer minor currency units."""

    @abstractmethod
    def quote(self, show: Show, seats: Sequence[Seat]) -> PriceQuote:
        """Create a deterministic immutable price snapshot for selected seats."""


class ConfigurablePricingStrategy(PricingStrategy):
    """Category pricing with optional weekend/peak surcharges and one booking fee."""

    def __init__(self, category_prices: Mapping[SeatCategory, int],
                 booking_fee_minor: int = 0, weekend_surcharge_minor: int = 0,
                 peak_surcharge_minor: int = 0,
                 peak_start: time = time(17, 0), peak_end: time = time(22, 0)) -> None:
        self._validate_amount(booking_fee_minor, allow_zero=True)
        self._validate_amount(weekend_surcharge_minor, allow_zero=True)
        self._validate_amount(peak_surcharge_minor, allow_zero=True)
        if not category_prices or any(not isinstance(category, SeatCategory)
                                      for category in category_prices):
            raise ValidationError("Pricing requires prices for valid seat categories.")
        for amount in category_prices.values():
            self._validate_amount(amount, allow_zero=True)
        if peak_start >= peak_end:
            raise ValidationError("Peak start must be before peak end.")
        self.category_prices = dict(category_prices)
        self.booking_fee_minor = booking_fee_minor
        self.weekend_surcharge_minor = weekend_surcharge_minor
        self.peak_surcharge_minor = peak_surcharge_minor
        self.peak_start = peak_start
        self.peak_end = peak_end

    def quote(self, show: Show, seats: Sequence[Seat]) -> PriceQuote:
        weekend = show.starts_at.weekday() >= 5
        peak = self.peak_start <= show.starts_at.timetz().replace(tzinfo=None) < self.peak_end
        surcharge = ((self.weekend_surcharge_minor if weekend else 0)
                     + (self.peak_surcharge_minor if peak else 0))
        prices = []
        for seat in seats:
            if seat.category not in self.category_prices:
                raise ValidationError(f"No configured price for {seat.category.value} seats.")
            prices.append((seat.seat_id, self.category_prices[seat.category] + surcharge))
        return PriceQuote(tuple(prices), self.booking_fee_minor)

    @staticmethod
    def _validate_amount(amount: int, allow_zero: bool = False) -> None:
        minimum = 0 if allow_zero else 1
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < minimum:
            raise ValidationError("Prices and fees must be non-negative integer minor units.")


class CatalogueRepository:
    """Thread-safe catalogue storage for users, movies, cities and theatres."""

    def __init__(self) -> None:
        self.users: dict[str, User] = {}
        self.movies: dict[str, Movie] = {}
        self.cities: dict[str, City] = {}
        self.theatres: dict[str, Theatre] = {}
        self._lock = threading.RLock()


class CatalogueService:
    """User, movie, city, theatre and screen registration operations."""

    def __init__(self, repository: CatalogueRepository) -> None:
        self.repository = repository

    def register_user(self, user_id: str, name: str) -> User:
        user = User(user_id.strip() if isinstance(user_id, str) else user_id,
                    name.strip() if isinstance(name, str) else name)
        with self.repository._lock:
            self._insert_unique(self.repository.users, user.user_id, user, "user")
        return user

    def add_movie(self, movie_id: str, title: str, duration: timedelta) -> Movie:
        if not isinstance(movie_id, str) or not movie_id.strip():
            raise ValidationError("Movie ID cannot be empty.")
        movie = Movie(movie_id.strip(), title.strip(), duration)
        with self.repository._lock:
            self._insert_unique(self.repository.movies, movie.movie_id, movie, "movie")
        return movie

    def add_city(self, city_id: str, name: str) -> City:
        if not isinstance(city_id, str) or not isinstance(name, str):
            raise ValidationError("City ID and name must be strings.")
        city = City(city_id.strip(), name.strip())
        with self.repository._lock:
            self._insert_unique(self.repository.cities, city.city_id, city, "city")
        return city

    def add_theatre(self, theatre_id: str, name: str, city_id: str) -> Theatre:
        if any(not isinstance(value, str) for value in (theatre_id, name, city_id)):
            raise ValidationError("Theatre fields must be strings.")
        theatre = Theatre(theatre_id.strip(), name.strip(), city_id.strip())
        if not theatre.theatre_id or not theatre.name or not theatre.city_id:
            raise ValidationError("Theatre ID, name and city are required.")
        with self.repository._lock:
            if theatre.city_id not in self.repository.cities:
                raise NotFoundError(f"Unknown city {theatre.city_id}.")
            self._insert_unique(self.repository.theatres, theatre.theatre_id, theatre, "theatre")
        return theatre

    def add_screen(self, theatre_id: str, screen_id: str, name: str,
                   seats: Sequence[Seat]) -> Screen:
        if not isinstance(theatre_id, str) or not isinstance(screen_id, str):
            raise ValidationError("Theatre and screen IDs must be strings.")
        theatre_id = theatre_id.strip()
        screen_id = screen_id.strip()
        if not isinstance(name, str) or not name.strip():
            raise ValidationError("Screen name cannot be empty.")
        seat_list = tuple(seats)
        if not seat_list or any(not isinstance(seat, Seat) for seat in seat_list):
            raise ValidationError("A screen requires at least one valid physical seat.")
        if len({seat.seat_id for seat in seat_list}) != len(seat_list):
            raise ValidationError("Physical seat IDs must be unique within a screen.")
        with self.repository._lock:
            theatre = self._get(self.repository.theatres, theatre_id, "theatre")
            if not screen_id or screen_id in theatre._screens:
                raise ValidationError("Screen ID must be non-empty and unique within its theatre.")
            screen = Screen(screen_id.strip(), name.strip(), {seat.seat_id: seat for seat in seat_list})
            theatre._screens[screen.screen_id] = screen
            return screen

    @staticmethod
    def _insert_unique(mapping: dict, key: str, value: object, label: str) -> None:
        if not key:
            raise ValidationError(f"{label.title()} ID cannot be empty.")
        if key in mapping:
            raise ValidationError(f"{label.title()} {key} already exists.")
        mapping[key] = value

    @staticmethod
    def _get(mapping: Mapping[str, object], key: str, label: str):
        try:
            return mapping[key]
        except KeyError as error:
            raise NotFoundError(f"Unknown {label} {key}.") from error


class ShowRepository:
    """Show index and schedule lookup operations."""

    def __init__(self, catalogue: CatalogueRepository) -> None:
        self.catalogue = catalogue
        self._shows: dict[str, Show] = {}
        self._lock = threading.RLock()

    def get(self, show_id: str) -> Show:
        with self._lock:
            try:
                return self._shows[show_id]
            except KeyError as error:
                raise NotFoundError(f"Unknown show {show_id}.") from error

    @property
    def shows(self) -> tuple[Show, ...]:
        with self._lock:
            return tuple(self._shows.values())


class ShowService:
    """Schedules non-overlapping movie showings on physical screens."""

    def __init__(self, catalogue: CatalogueRepository,
                 repository: ShowRepository) -> None:
        self.catalogue = catalogue
        self.repository = repository
        self._lock = threading.RLock()

    def schedule(self, show_id: str, movie_id: str, theatre_id: str, screen_id: str,
                 starts_at: datetime, ends_at: Optional[datetime] = None) -> Show:
        if any(not isinstance(value, str) for value in (show_id, movie_id, theatre_id, screen_id)):
            raise ValidationError("Show, movie, theatre and screen IDs must be strings.")
        show_id, movie_id, theatre_id, screen_id = (
            show_id.strip(), movie_id.strip(), theatre_id.strip(), screen_id.strip())
        _validate_aware_datetime(starts_at)
        with self._lock, self.catalogue._lock, self.repository._lock:
            movie = CatalogueService._get(self.catalogue.movies, movie_id, "movie")
            theatre = CatalogueService._get(self.catalogue.theatres, theatre_id, "theatre")
            screen = CatalogueService._get(theatre._screens, screen_id, "screen")
            actual_end = ends_at or (starts_at + movie.duration)
            _validate_aware_datetime(actual_end)
            if actual_end <= starts_at:
                raise ValidationError("Show end must be after its start.")
            for existing in self.repository._shows.values():
                if (existing.theatre_id == theatre_id and existing.screen_id == screen_id
                        and starts_at < existing.ends_at and actual_end > existing.starts_at):
                    raise ValidationError("Shows cannot overlap on the same screen.")
            if not show_id or show_id in self.repository._shows:
                raise ValidationError("Show ID must be non-empty and unique.")
            show = Show(show_id.strip(), movie.movie_id, theatre.theatre_id,
                        screen.screen_id, starts_at, actual_end,
                        {seat_id: ShowSeat(seat) for seat_id, seat in screen._seats.items()})
            self.repository._shows[show.show_id] = show
            return show

    def discover(self, city_id: str, movie_id: Optional[str] = None) -> tuple[Show, ...]:
        with self.catalogue._lock, self.repository._lock:
            if city_id not in self.catalogue.cities:
                raise NotFoundError(f"Unknown city {city_id}.")
            if movie_id is not None and movie_id not in self.catalogue.movies:
                raise NotFoundError(f"Unknown movie {movie_id}.")
            theatre_ids = {theatre.theatre_id for theatre in self.catalogue.theatres.values()
                           if theatre.city_id == city_id}
            return tuple(show for show in self.repository._shows.values()
                         if show.theatre_id in theatre_ids
                         and (movie_id is None or show.movie_id == movie_id))

    def occupancy_percent(self, show_id: str) -> Decimal:
        show = self.repository.get(show_id)
        if not show._show_seats:
            return Decimal(0)
        booked = sum(seat.status is SeatStatus.BOOKED for seat in show._show_seats.values())
        return Decimal(booked * 100) / Decimal(len(show._show_seats))


class SeatLockManager:
    """Lazily creates one reentrant mutex per show; manager lock is never held while using it."""

    def __init__(self) -> None:
        self._locks: dict[str, threading.RLock] = {}
        self._guard = threading.Lock()

    def lock_for(self, show_id: str) -> threading.RLock:
        with self._guard:
            return self._locks.setdefault(show_id, threading.RLock())


@dataclass
class SeatReservation:
    reservation_id: str
    user_id: str
    show_id: str
    seat_ids: tuple[str, ...]
    created_at: datetime
    expires_at: datetime
    status: ReservationStatus
    price_snapshot: tuple[tuple[str, int], ...]
    booking_fee_minor: int
    booking_id: Optional[str] = None

    @property
    def total_price_minor(self) -> int:
        return sum(price for _, price in self.price_snapshot) + self.booking_fee_minor


class ReservationRepository:
    """Reservation storage and show-scoped history lookup."""

    def __init__(self) -> None:
        self._reservations: dict[str, SeatReservation] = {}
        self._by_show: dict[str, list[SeatReservation]] = {}
        self._lock = threading.RLock()

    def add(self, reservation: SeatReservation) -> None:
        with self._lock:
            if reservation.reservation_id in self._reservations:
                raise ValidationError("Duplicate reservation identifier.")
            self._reservations[reservation.reservation_id] = reservation
            self._by_show.setdefault(reservation.show_id, []).append(reservation)

    def get(self, reservation_id: str) -> SeatReservation:
        with self._lock:
            try:
                return self._reservations[reservation_id]
            except KeyError as error:
                raise NotFoundError(f"Unknown reservation {reservation_id}.") from error

    def for_show(self, show_id: str) -> tuple[SeatReservation, ...]:
        with self._lock:
            return tuple(self._by_show.get(show_id, ()))

    @property
    def history(self) -> tuple[SeatReservation, ...]:
        with self._lock:
            return tuple(self._reservations.values())


class ReservationService:
    """Atomically holds/releases show seats and expires holds using an injected clock."""

    def __init__(self, users: CatalogueRepository, shows: ShowRepository,
                 reservations: ReservationRepository, locks: SeatLockManager,
                 clock: Clock, pricing: PricingStrategy) -> None:
        self.users = users
        self.shows = shows
        self.reservations = reservations
        self.locks = locks
        self.clock = clock
        self.pricing = pricing
        self._booking_repository: Optional[BookingRepository] = None

    def bind_booking_repository(self, repository: "BookingRepository") -> None:
        self._booking_repository = repository

    def reserve(self, user_id: str, show_id: str, seat_ids: Sequence[str],
                ttl: timedelta) -> SeatReservation:
        _validate_ttl(ttl)
        if isinstance(seat_ids, (str, bytes)):
            raise ValidationError("seat_ids must be a sequence of seat IDs.")
        seat_ids = tuple(seat_ids)
        if not seat_ids:
            raise ValidationError("At least one seat must be selected.")
        if any(not isinstance(seat_id, str) or not seat_id.strip() for seat_id in seat_ids):
            raise ValidationError("Seat IDs must be non-empty strings.")
        seat_ids = tuple(seat_id.strip() for seat_id in seat_ids)
        if len(set(seat_ids)) != len(seat_ids):
            raise ValidationError("Duplicate seat IDs are not allowed in one reservation.")
        if not isinstance(user_id, str) or not user_id.strip():
            raise ValidationError("User ID cannot be empty.")
        user_id = user_id.strip()
        with self.users._lock:
            if user_id not in self.users.users:
                raise NotFoundError(f"Unknown user {user_id}.")
        show = self.shows.get(show_id)
        with self.locks.lock_for(show_id):
            now = self.clock.now()
            _validate_aware_datetime(now)
            self._expire_due_locked(show, now)
            if now >= show.starts_at:
                raise ValidationError("Seats cannot be reserved after the show has started.")
            requested: list[ShowSeat] = []
            for seat_id in seat_ids:
                show_seat = show._show_seats.get(seat_id)
                if show_seat is None:
                    raise ValidationError(f"Seat {seat_id} does not belong to show {show_id}.")
                if show_seat.status is not SeatStatus.AVAILABLE:
                    raise ReservationConflict(f"Seat {seat_id} is not available.")
                requested.append(show_seat)
            quote = self.pricing.quote(show, [show_seat.seat for show_seat in requested])
            if quote.total_minor <= 0:
                raise ValidationError("Reservation total must be positive.")
            reservation = SeatReservation(
                str(uuid4()), user_id, show_id, seat_ids, now, now + ttl,
                ReservationStatus.HELD, quote.seat_prices, quote.booking_fee_minor,
            )
            # One show lock makes validation and all seat status updates atomic.
            for show_seat in requested:
                show_seat.status = SeatStatus.HELD
                show_seat.reservation_id = reservation.reservation_id
            self.reservations.add(reservation)
            return reservation

    def available_seats(self, show_id: str) -> tuple[SeatAvailability, ...]:
        show = self.shows.get(show_id)
        with self.locks.lock_for(show_id):
            now = self.clock.now()
            _validate_aware_datetime(now)
            self._expire_due_locked(show, now)
            return tuple(SeatAvailability(seat.seat_id, seat.seat.row, seat.seat.number,
                                          seat.seat.category, seat.status)
                         for seat in show._show_seats.values()
                         if seat.status is SeatStatus.AVAILABLE)

    def release(self, reservation_id: str, user_id: str) -> SeatReservation:
        reservation = self.reservations.get(reservation_id)
        show = self.shows.get(reservation.show_id)
        with self.locks.lock_for(show.show_id):
            if reservation.user_id != user_id:
                raise AuthorizationError("Only the reservation owner can release it.")
            if reservation.status is ReservationStatus.HELD:
                self._release_locked(show, reservation, ReservationStatus.RELEASED)
                return reservation
            if reservation.status is ReservationStatus.EXPIRED:
                return reservation
            raise ValidationError(f"Cannot release reservation in {reservation.status.value} state.")

    def cleanup_expired(self, show_id: Optional[str] = None) -> int:
        target_shows = ((self.shows.get(show_id),) if show_id is not None
                        else self.shows.shows)
        expired = 0
        for show in target_shows:
            with self.locks.lock_for(show.show_id):
                now = self.clock.now()
                _validate_aware_datetime(now)
                for reservation in self.reservations.for_show(show.show_id):
                    if self._expire_one_locked(show, reservation, now):
                        expired += 1
        return expired

    def _expire_due_locked(self, show: Show, now: datetime) -> None:
        for reservation in self.reservations.for_show(show.show_id):
            self._expire_one_locked(show, reservation, now)

    def _expire_one_locked(self, show: Show, reservation: SeatReservation,
                           now: datetime) -> bool:
        if (reservation.status not in (ReservationStatus.HELD, ReservationStatus.CONFIRMING)
                or (now < reservation.expires_at and now < show.starts_at)):
            return False
        self._release_locked(show, reservation, ReservationStatus.EXPIRED)
        if reservation.booking_id and self._booking_repository is not None:
            booking = self._booking_repository.get(reservation.booking_id)
            if booking.status is BookingStatus.PENDING_PAYMENT:
                booking.status = BookingStatus.EXPIRED
        return True

    @staticmethod
    def _release_locked(show: Show, reservation: SeatReservation,
                        final_status: ReservationStatus) -> None:
        for seat_id in reservation.seat_ids:
            show_seat = show._show_seats[seat_id]
            if (show_seat.status is SeatStatus.HELD
                    and show_seat.reservation_id == reservation.reservation_id):
                show_seat.status = SeatStatus.AVAILABLE
                show_seat.reservation_id = None
                show_seat.booking_id = None
        reservation.status = final_status


@dataclass(frozen=True)
class ProviderResult:
    succeeded: bool
    provider_reference: Optional[str] = None
    failure_reason: Optional[str] = None


class PaymentProvider(ABC):
    """Provider boundary. Implementations must be simulated in this project."""

    @abstractmethod
    def charge(self, idempotency_key: str, amount_minor: int) -> ProviderResult:
        """Attempt a simulated charge."""

    @abstractmethod
    def refund(self, payment_id: str, amount_minor: int) -> ProviderResult:
        """Attempt a simulated refund."""


class SimulatedPaymentProvider(PaymentProvider):
    """Deterministic provider with queued boolean charge and refund outcomes."""

    def __init__(self, charge_outcomes: Sequence[bool] = (),
                 refund_outcomes: Sequence[bool] = ()) -> None:
        self._charge_outcomes = list(charge_outcomes)
        self._refund_outcomes = list(refund_outcomes)
        self._lock = threading.Lock()
        self.charge_calls = 0
        self.refund_calls = 0

    def charge(self, idempotency_key: str, amount_minor: int) -> ProviderResult:
        with self._lock:
            self.charge_calls += 1
            succeeds = self._charge_outcomes.pop(0) if self._charge_outcomes else True
        return ProviderResult(succeeds, f"sim-charge-{idempotency_key}" if succeeds else None,
                              None if succeeds else "simulated_decline")

    def refund(self, payment_id: str, amount_minor: int) -> ProviderResult:
        with self._lock:
            self.refund_calls += 1
            succeeds = self._refund_outcomes.pop(0) if self._refund_outcomes else True
        return ProviderResult(succeeds, f"sim-refund-{payment_id}" if succeeds else None,
                              None if succeeds else "simulated_refund_failure")


@dataclass
class Payment:
    payment_id: str
    idempotency_key: str
    amount_minor: int
    status: PaymentStatus = PaymentStatus.PROCESSING
    provider_reference: Optional[str] = None
    failure_reason: Optional[str] = None
    refund_status: RefundStatus = RefundStatus.NONE
    refunded_amount_minor: int = 0
    _pending_refund_minor: int = 0


@dataclass
class Refund:
    refund_id: str
    idempotency_key: str
    payment_id: str
    amount_minor: int
    status: RefundStatus = RefundStatus.PROCESSING
    provider_reference: Optional[str] = None
    failure_reason: Optional[str] = None


class PaymentService:
    """Thread-safe idempotent simulated charge/refund boundary."""

    def __init__(self, provider: PaymentProvider) -> None:
        self.provider = provider
        self._condition = threading.Condition(threading.RLock())
        self._payments_by_key: dict[str, Payment] = {}
        self._payments_by_id: dict[str, Payment] = {}
        self._refunds_by_key: dict[str, Refund] = {}

    def charge(self, amount_minor: int, idempotency_key: str) -> Payment:
        _validate_money(amount_minor, allow_zero=False)
        _validate_key(idempotency_key)
        idempotency_key = idempotency_key.strip()
        with self._condition:
            existing = self._payments_by_key.get(idempotency_key)
            if existing is not None:
                if existing.amount_minor != amount_minor:
                    raise IdempotencyConflict("Payment key was reused with a different amount.")
                while existing.status is PaymentStatus.PROCESSING:
                    self._condition.wait()
                return existing
            payment = Payment(str(uuid4()), idempotency_key, amount_minor)
            self._payments_by_key[idempotency_key] = payment
            self._payments_by_id[payment.payment_id] = payment
        try:
            result = self.provider.charge(idempotency_key, amount_minor)
            if not isinstance(result, ProviderResult):
                raise PaymentError("Provider returned an invalid charge result.")
        except Exception as error:
            result = ProviderResult(False, failure_reason=type(error).__name__)
        with self._condition:
            payment.status = PaymentStatus.SUCCEEDED if result.succeeded else PaymentStatus.FAILED
            payment.provider_reference = result.provider_reference
            payment.failure_reason = result.failure_reason
            self._condition.notify_all()
            return payment

    def refund(self, payment_id: str, amount_minor: int,
               idempotency_key: str) -> Refund:
        _validate_money(amount_minor, allow_zero=False)
        _validate_key(idempotency_key)
        idempotency_key = idempotency_key.strip()
        with self._condition:
            payment = self._payments_by_id.get(payment_id)
            if payment is None:
                raise NotFoundError(f"Unknown payment {payment_id}.")
            existing = self._refunds_by_key.get(idempotency_key)
            if existing is not None:
                if (existing.payment_id, existing.amount_minor) != (payment_id, amount_minor):
                    raise IdempotencyConflict("Refund key was reused for a different refund.")
                while existing.status is RefundStatus.PROCESSING:
                    self._condition.wait()
                return existing
            if payment.status is not PaymentStatus.SUCCEEDED:
                raise PaymentError("Only a successful payment can be refunded.")
            if payment.refunded_amount_minor + payment._pending_refund_minor + amount_minor > payment.amount_minor:
                raise PaymentError("Refund exceeds the unrefunded payment amount.")
            refund = Refund(str(uuid4()), idempotency_key, payment_id, amount_minor)
            self._refunds_by_key[idempotency_key] = refund
            payment._pending_refund_minor += amount_minor
        try:
            result = self.provider.refund(payment_id, amount_minor)
            if not isinstance(result, ProviderResult):
                raise PaymentError("Provider returned an invalid refund result.")
        except Exception as error:
            result = ProviderResult(False, failure_reason=type(error).__name__)
        with self._condition:
            payment._pending_refund_minor -= amount_minor
            refund.status = RefundStatus.REFUNDED if result.succeeded else RefundStatus.FAILED
            refund.provider_reference = result.provider_reference
            refund.failure_reason = result.failure_reason
            payment.refund_status = refund.status
            if result.succeeded:
                payment.refunded_amount_minor += amount_minor
            self._condition.notify_all()
            return refund

    def payment(self, payment_id: str) -> Payment:
        with self._condition:
            try:
                return self._payments_by_id[payment_id]
            except KeyError as error:
                raise NotFoundError(f"Unknown payment {payment_id}.") from error

    @property
    def payment_history(self) -> tuple[Payment, ...]:
        with self._condition:
            return tuple(self._payments_by_id.values())

    @property
    def refund_history(self) -> tuple[Refund, ...]:
        with self._condition:
            return tuple(self._refunds_by_key.values())


class RefundService:
    """Applies replay-safe refunds through the injected simulated payment service."""

    def __init__(self, payments: PaymentService) -> None:
        self.payments = payments

    def refund(self, payment_id: str, amount_minor: int,
               idempotency_key: str) -> Refund:
        return self.payments.refund(payment_id, amount_minor, idempotency_key)


@dataclass
class Booking:
    booking_id: str
    idempotency_key: str
    reservation_id: str
    user_id: str
    show_id: str
    seat_ids: tuple[str, ...]
    price_snapshot: tuple[tuple[str, int], ...]
    booking_fee_minor: int
    total_price_minor: int
    created_at: datetime
    status: BookingStatus = BookingStatus.PENDING_PAYMENT
    payment_id: Optional[str] = None
    compensation_status: CompensationStatus = CompensationStatus.NOT_REQUIRED
    cancellation_key: Optional[str] = None


class BookingRepository:
    """Booking history with global confirmation and cancellation idempotency indexes."""

    def __init__(self) -> None:
        self._bookings: dict[str, Booking] = {}
        self._by_key: dict[str, Booking] = {}
        self._cancellation_keys: dict[str, tuple[str, str]] = {}
        self._lock = threading.RLock()

    def add(self, booking: Booking) -> None:
        with self._lock:
            existing = self._by_key.get(booking.idempotency_key)
            if existing is not None:
                raise IdempotencyConflict("Booking confirmation key already exists.")
            self._bookings[booking.booking_id] = booking
            self._by_key[booking.idempotency_key] = booking

    def get(self, booking_id: str) -> Booking:
        with self._lock:
            try:
                return self._bookings[booking_id]
            except KeyError as error:
                raise NotFoundError(f"Unknown booking {booking_id}.") from error

    def by_key(self, idempotency_key: str) -> Optional[Booking]:
        with self._lock:
            return self._by_key.get(idempotency_key)

    def claim_cancellation(self, key: str, booking_id: str, user_id: str) -> None:
        with self._lock:
            existing = self._cancellation_keys.get(key)
            signature = (booking_id, user_id)
            if existing is not None and existing != signature:
                raise IdempotencyConflict("Cancellation key belongs to another booking or user.")
            self._cancellation_keys[key] = signature

    def cancellation_signature(self, key: str) -> Optional[tuple[str, str]]:
        with self._lock:
            return self._cancellation_keys.get(key)

    @property
    def history(self) -> tuple[Booking, ...]:
        with self._lock:
            return tuple(self._bookings.values())

    def history_for(self, user_id: str) -> tuple[Booking, ...]:
        with self._lock:
            return tuple(booking for booking in self._bookings.values()
                         if booking.user_id == user_id)


class BookingService:
    """Confirms/cancels bookings while never holding show locks during provider calls."""

    def __init__(self, shows: ShowRepository, reservations: ReservationService,
                 reservation_repository: ReservationRepository,
                 bookings: BookingRepository, payments: PaymentService,
                 refunds: RefundService, clock: Clock) -> None:
        self.shows = shows
        self.reservations = reservations
        self.reservation_repository = reservation_repository
        self.bookings = bookings
        self.payments = payments
        self.refunds = refunds
        self.clock = clock
        reservations.bind_booking_repository(bookings)

    def confirm(self, reservation_id: str, user_id: str, idempotency_key: str,
                failure_point: Optional[ConfirmationFailurePoint] = None) -> Booking:
        _validate_key(idempotency_key)
        idempotency_key = idempotency_key.strip()
        if failure_point is not None and not isinstance(failure_point, ConfirmationFailurePoint):
            raise ValidationError("Unknown confirmation failure injection point.")
        reservation = self.reservation_repository.get(reservation_id)
        show = self.shows.get(reservation.show_id)
        with self.reservations.locks.lock_for(show.show_id):
            prior = self.bookings.by_key(idempotency_key)
            signature = (reservation_id, user_id)
            if prior is not None:
                if prior.user_id != user_id:
                    raise AuthorizationError("Only the booking owner can confirm it.")
                if (prior.reservation_id, prior.user_id) != signature:
                    raise IdempotencyConflict("Booking key belongs to another reservation.")
                return prior
            if reservation.user_id != user_id:
                raise AuthorizationError("Only the reservation owner can confirm it.")
            now = self.clock.now()
            _validate_aware_datetime(now)
            self.reservations._expire_one_locked(show, reservation, now)
            if reservation.status is ReservationStatus.EXPIRED:
                raise ReservationExpired("Expired reservations cannot be confirmed.")
            if reservation.status is not ReservationStatus.HELD:
                if reservation.booking_id:
                    existing_booking = self.bookings.get(reservation.booking_id)
                    if existing_booking.user_id == user_id:
                        return existing_booking
                raise ValidationError(f"Reservation is {reservation.status.value}, not held.")
            if reservation.booking_id is not None:
                return self.bookings.get(reservation.booking_id)
            booking = Booking(
                str(uuid4()), idempotency_key, reservation.reservation_id,
                user_id, show.show_id, reservation.seat_ids,
                reservation.price_snapshot, reservation.booking_fee_minor,
                reservation.total_price_minor, now,
            )
            self.bookings.add(booking)
            reservation.booking_id = booking.booking_id
            reservation.status = ReservationStatus.CONFIRMING

        # External/provider work is intentionally outside the show-scoped seat lock.
        payment = self.payments.charge(
            booking.total_price_minor, f"booking-charge:{booking.booking_id}")
        needs_compensation = False
        with self.reservations.locks.lock_for(show.show_id):
            booking.payment_id = payment.payment_id
            reservation = self.reservation_repository.get(reservation_id)
            now = self.clock.now()
            if (payment.status is PaymentStatus.SUCCEEDED
                    and (now >= reservation.expires_at or now >= show.starts_at)):
                self.reservations._expire_one_locked(show, reservation, now)
            if payment.status is PaymentStatus.FAILED:
                if booking.status is BookingStatus.PENDING_PAYMENT:
                    if now >= reservation.expires_at or now >= show.starts_at:
                        self.reservations._expire_one_locked(show, reservation, now)
                    elif reservation.status is ReservationStatus.CONFIRMING:
                        booking.status = BookingStatus.FAILED
                        reservation.status = ReservationStatus.HELD
                        reservation.booking_id = None
                return booking

            if (booking.status is BookingStatus.PENDING_PAYMENT
                    and failure_point is ConfirmationFailurePoint.AFTER_PAYMENT_SUCCESS):
                booking.status = BookingStatus.FAILED
                self.reservations._release_locked(show, reservation,
                                                  ReservationStatus.RELEASED)
                needs_compensation = True
            else:
                seats_still_held = all(
                    show._show_seats[seat_id].status is SeatStatus.HELD
                    and show._show_seats[seat_id].reservation_id == reservation_id
                    for seat_id in reservation.seat_ids
                )
                if (booking.status is BookingStatus.PENDING_PAYMENT
                        and reservation.status is ReservationStatus.CONFIRMING
                        and now < reservation.expires_at and now < show.starts_at
                        and seats_still_held):
                    for seat_id in reservation.seat_ids:
                        show_seat = show._show_seats[seat_id]
                        show_seat.status = SeatStatus.BOOKED
                        show_seat.reservation_id = None
                        show_seat.booking_id = booking.booking_id
                    reservation.status = ReservationStatus.BOOKED
                    booking.status = BookingStatus.CONFIRMED
                elif payment.status is PaymentStatus.SUCCEEDED:
                    if booking.status is BookingStatus.PENDING_PAYMENT:
                        if reservation.status is ReservationStatus.CONFIRMING:
                            booking.status = BookingStatus.FAILED
                            self.reservations._release_locked(
                                show, reservation, ReservationStatus.RELEASED)
                    if booking.status in (BookingStatus.CANCELLED, BookingStatus.EXPIRED,
                                          BookingStatus.FAILED):
                        booking.compensation_status = CompensationStatus.PENDING
                        needs_compensation = True

        if needs_compensation:
            self._compensate(booking, show)
        return booking

    def cancel(self, booking_id: str, user_id: str, idempotency_key: str) -> Booking:
        _validate_key(idempotency_key)
        idempotency_key = idempotency_key.strip()
        booking = self.bookings.get(booking_id)
        show = self.shows.get(booking.show_id)
        payment_id: Optional[str] = None
        issue_refund = False
        with self.reservations.locks.lock_for(show.show_id):
            if booking.user_id != user_id:
                raise AuthorizationError("Only the booking owner can cancel it.")
            prior_signature = self.bookings.cancellation_signature(idempotency_key)
            if prior_signature is not None and prior_signature != (booking_id, user_id):
                raise IdempotencyConflict("Cancellation key belongs to another booking or user.")
            if booking.status is BookingStatus.CANCELLED:
                return booking
            if booking.status is BookingStatus.PENDING_PAYMENT:
                self.bookings.claim_cancellation(idempotency_key, booking_id, user_id)
                reservation = self.reservation_repository.get(booking.reservation_id)
                self.reservations._release_locked(show, reservation,
                                                  ReservationStatus.RELEASED)
                booking.status = BookingStatus.CANCELLED
                booking.cancellation_key = idempotency_key
                # If charge later succeeds, confirm() detects cancellation and compensates.
                return booking
            if booking.status is not BookingStatus.CONFIRMED:
                raise ValidationError(f"Cannot cancel a {booking.status.value} booking.")
            now = self.clock.now()
            _validate_aware_datetime(now)
            if now >= show.starts_at:
                raise ValidationError("Cancellation is allowed only before the show starts.")
            self.bookings.claim_cancellation(idempotency_key, booking_id, user_id)
            for seat_id in booking.seat_ids:
                show_seat = show._show_seats[seat_id]
                if (show_seat.status is SeatStatus.BOOKED
                        and show_seat.booking_id == booking.booking_id):
                    show_seat.status = SeatStatus.AVAILABLE
                    show_seat.booking_id = None
            reservation = self.reservation_repository.get(booking.reservation_id)
            reservation.status = ReservationStatus.RELEASED
            booking.status = BookingStatus.CANCELLED
            booking.cancellation_key = idempotency_key
            booking.compensation_status = CompensationStatus.PENDING
            payment_id = booking.payment_id
            issue_refund = True

        if issue_refund:
            assert payment_id is not None
            self._compensate(booking, show, payment_id=payment_id)
        return booking

    def _compensate(self, booking: Booking, show: Show,
                    payment_id: Optional[str] = None) -> None:
        actual_payment_id = payment_id or booking.payment_id
        if actual_payment_id is None:
            with self.reservations.locks.lock_for(show.show_id):
                booking.compensation_status = CompensationStatus.REQUIRED
            return
        refund = self.refunds.refund(
            actual_payment_id, booking.total_price_minor,
            f"booking-refund:{booking.booking_id}")
        with self.reservations.locks.lock_for(show.show_id):
            booking.compensation_status = (
                CompensationStatus.COMPLETED if refund.status is RefundStatus.REFUNDED
                else CompensationStatus.REQUIRED
            )

    def history_for(self, user_id: str) -> tuple[Booking, ...]:
        return self.bookings.history_for(user_id)


def _validate_money(amount_minor: int, allow_zero: bool) -> None:
    minimum = 0 if allow_zero else 1
    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int) or amount_minor < minimum:
        raise ValidationError("Money must be an integer minor-unit amount in the allowed range.")


def _validate_key(key: str) -> None:
    if not isinstance(key, str) or not key.strip():
        raise ValidationError("Idempotency key cannot be empty.")


def _validate_ttl(ttl: timedelta) -> None:
    if not isinstance(ttl, timedelta) or ttl <= timedelta(0):
        raise ValidationError("Reservation TTL must be a positive timedelta.")


def _validate_aware_datetime(value: datetime) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValidationError("All timestamps must be timezone-aware datetimes.")



