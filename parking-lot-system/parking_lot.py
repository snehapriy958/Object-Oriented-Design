"""A small, in-memory, multi-floor parking lot model."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from math import ceil
from typing import Dict, Iterable, Optional
from uuid import uuid4


class VehicleType(Enum):
    """Supported vehicle categories, also used for pricing."""

    BIKE = "bike"
    CAR = "car"
    TRUCK = "truck"


class SpotType(Enum):
    """Physical parking spot sizes."""

    MOTORCYCLE = "motorcycle"
    COMPACT = "compact"
    LARGE = "large"


class ParkingError(Exception):
    """Base class for expected parking domain errors."""


class LotFullError(ParkingError):
    """Raised when no compatible spot is free."""


class DuplicateVehicleError(ParkingError):
    """Raised when a vehicle already has an active ticket."""


class InvalidTicketError(ParkingError):
    """Raised when a ticket is unknown, already used, or invalid to exit."""


class Vehicle(ABC):
    """Vehicle identity and category used by allocation and pricing."""

    def __init__(self, license_plate: str) -> None:
        normalized = license_plate.strip().upper()
        if not normalized:
            raise ValueError("License plate cannot be empty.")
        self._license_plate = normalized

    @property
    def license_plate(self) -> str:
        return self._license_plate

    @property
    @abstractmethod
    def vehicle_type(self) -> VehicleType:
        """Return the concrete vehicle category."""

    @property
    @abstractmethod
    def compatible_spot_types(self) -> tuple[SpotType, ...]:
        """Return spot types this vehicle can use, in preference order."""


class Bike(Vehicle):
    @property
    def vehicle_type(self) -> VehicleType:
        return VehicleType.BIKE

    @property
    def compatible_spot_types(self) -> tuple[SpotType, ...]:
        return (SpotType.MOTORCYCLE, SpotType.COMPACT, SpotType.LARGE)


class Car(Vehicle):
    @property
    def vehicle_type(self) -> VehicleType:
        return VehicleType.CAR

    @property
    def compatible_spot_types(self) -> tuple[SpotType, ...]:
        return (SpotType.COMPACT, SpotType.LARGE)


class Truck(Vehicle):
    @property
    def vehicle_type(self) -> VehicleType:
        return VehicleType.TRUCK

    @property
    def compatible_spot_types(self) -> tuple[SpotType, ...]:
        return (SpotType.LARGE,)


class ParkingSpot:
    """One physical spot; owns the current occupancy reference."""

    def __init__(self, spot_id: str, spot_type: SpotType) -> None:
        if not spot_id.strip():
            raise ValueError("Spot ID cannot be empty.")
        self.spot_id = spot_id
        self.spot_type = spot_type
        self._vehicle: Optional[Vehicle] = None

    @property
    def is_available(self) -> bool:
        return self._vehicle is None

    @property
    def vehicle(self) -> Optional[Vehicle]:
        return self._vehicle

    def can_fit(self, vehicle: Vehicle) -> bool:
        return self.is_available and self.spot_type in vehicle.compatible_spot_types

    def park(self, vehicle: Vehicle) -> None:
        if not self.can_fit(vehicle):
            raise ParkingError(f"Spot {self.spot_id} cannot fit this vehicle.")
        self._vehicle = vehicle

    def vacate(self, vehicle: Vehicle) -> None:
        if self._vehicle is not vehicle:
            raise ParkingError(f"Vehicle is not parked in spot {self.spot_id}.")
        self._vehicle = None


class ParkingFloor:
    """Ordered collection of spots on one floor."""

    def __init__(self, floor_id: str, spots: Iterable[ParkingSpot]) -> None:
        if not floor_id.strip():
            raise ValueError("Floor ID cannot be empty.")
        self.floor_id = floor_id
        self.spots = tuple(spots)
        ids = [spot.spot_id for spot in self.spots]
        if len(ids) != len(set(ids)):
            raise ValueError("Spot IDs must be unique within a floor.")

    def find_available_spot(self, vehicle: Vehicle) -> Optional[ParkingSpot]:
        """Find the first spot according to vehicle preference and spot order."""
        for spot_type in vehicle.compatible_spot_types:
            for spot in self.spots:
                if spot.spot_type is spot_type and spot.is_available:
                    return spot
        return None

    def availability(self) -> dict[SpotType, int]:
        counts = {spot_type: 0 for spot_type in SpotType}
        for spot in self.spots:
            if spot.is_available:
                counts[spot.spot_type] += 1
        return counts


@dataclass(frozen=True)
class Ticket:
    """Proof of an active parking session."""

    ticket_id: str
    license_plate: str
    vehicle_type: VehicleType
    floor_id: str
    spot_id: str
    issued_at: datetime


class PricingStrategy(ABC):
    """Policy interface for calculating a parking charge."""

    @abstractmethod
    def calculate_fee(self, vehicle_type: VehicleType, entry_time: datetime,
                      exit_time: datetime) -> int:
        """Return fee in whole INR rupees."""


class HourlyPricingStrategy(PricingStrategy):
    """Charge configured hourly rates, rounding up each partial hour."""

    DEFAULT_RATES = {
        VehicleType.BIKE: 20,
        VehicleType.CAR: 40,
        VehicleType.TRUCK: 80,
    }

    def __init__(self, hourly_rates: Optional[dict[VehicleType, int]] = None) -> None:
        self._rates = dict(hourly_rates or self.DEFAULT_RATES)
        if any(not isinstance(rate, int) or rate < 0 for rate in self._rates.values()):
            raise ValueError("Hourly rates must be non-negative integers.")

    def calculate_fee(self, vehicle_type: VehicleType, entry_time: datetime,
                      exit_time: datetime) -> int:
        if exit_time < entry_time:
            raise ValueError("Exit time cannot precede entry time.")
        if vehicle_type not in self._rates:
            raise ValueError(f"No hourly rate configured for {vehicle_type.value}.")
        seconds = (exit_time - entry_time).total_seconds()
        billable_hours = max(1, ceil(seconds / 3600))
        return billable_hours * self._rates[vehicle_type]


class ParkingLot:
    """Coordinates floors, tickets, vehicle uniqueness, and pricing."""

    def __init__(self, floors: Iterable[ParkingFloor],
                 pricing_strategy: Optional[PricingStrategy] = None) -> None:
        self._floors = tuple(floors)
        floor_ids = [floor.floor_id for floor in self._floors]
        if len(floor_ids) != len(set(floor_ids)):
            raise ValueError("Floor IDs must be unique.")
        all_spot_ids = [spot.spot_id for floor in self._floors for spot in floor.spots]
        if len(all_spot_ids) != len(set(all_spot_ids)):
            raise ValueError("Spot IDs must be unique across the parking lot.")
        self._pricing_strategy = pricing_strategy or HourlyPricingStrategy()
        self._active_tickets: Dict[str, Ticket] = {}
        self._vehicle_tickets: Dict[str, str] = {}

    def park(self, vehicle: Vehicle, at: Optional[datetime] = None) -> Ticket:
        """Park a vehicle and issue a ticket; searches floors in configured order."""
        if vehicle.license_plate in self._vehicle_tickets:
            raise DuplicateVehicleError(f"{vehicle.license_plate} is already parked.")
        issued_at = at or datetime.now()
        for floor in self._floors:
            spot = floor.find_available_spot(vehicle)
            if spot is not None:
                spot.park(vehicle)
                ticket = Ticket(str(uuid4()), vehicle.license_plate, vehicle.vehicle_type,
                                floor.floor_id, spot.spot_id, issued_at)
                self._active_tickets[ticket.ticket_id] = ticket
                self._vehicle_tickets[vehicle.license_plate] = ticket.ticket_id
                return ticket
        raise LotFullError(f"No compatible spot is available for {vehicle.vehicle_type.value}.")

    def exit(self, ticket_id: str, at: Optional[datetime] = None) -> int:
        """Validate and consume a ticket, vacate its spot, and return the fee."""
        ticket = self._active_tickets.get(ticket_id)
        if ticket is None:
            raise InvalidTicketError("Ticket is invalid or has already been used.")
        exit_time = at or datetime.now()
        if exit_time < ticket.issued_at:
            raise ValueError("Exit time cannot precede ticket issue time.")
        floor = next(floor for floor in self._floors if floor.floor_id == ticket.floor_id)
        spot = next(spot for spot in floor.spots if spot.spot_id == ticket.spot_id)
        parked_vehicle = spot.vehicle
        if parked_vehicle is None or parked_vehicle.license_plate != ticket.license_plate:
            raise InvalidTicketError("Ticket does not match the vehicle occupying its spot.")
        # Calculate first so a pricing error cannot release a vehicle without a fee.
        fee = self._pricing_strategy.calculate_fee(ticket.vehicle_type, ticket.issued_at, exit_time)
        spot.vacate(parked_vehicle)
        del self._active_tickets[ticket_id]
        del self._vehicle_tickets[ticket.license_plate]
        return fee

    def availability(self) -> dict[str, dict[SpotType, int]]:
        """Return available spot counts by floor and spot type."""
        return {floor.floor_id: floor.availability() for floor in self._floors}

    @property
    def active_ticket_count(self) -> int:
        return len(self._active_tickets)
