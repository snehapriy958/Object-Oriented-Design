"""Step-driven multi-elevator simulation with LOOK stop scheduling."""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, Optional
from uuid import uuid4


class ElevatorError(Exception):
    """Base class for elevator domain errors."""


class InvalidRequestError(ElevatorError):
    """Raised for an invalid request or floor."""


class DuplicateRequestError(ElevatorError):
    """Raised when a request ID is reused for a different request."""


class NoAvailableElevatorError(ElevatorError):
    """Raised when a requested direct assignment cannot be accepted."""


class SafetyViolationError(ElevatorError):
    """Raised when an operation would violate movement/door/capacity safety."""


class Direction(Enum):
    UP = "up"
    DOWN = "down"
    IDLE = "idle"


class ElevatorState(Enum):
    IDLE = "idle"
    MOVING_UP = "moving_up"
    MOVING_DOWN = "moving_down"
    DOOR_OPEN = "door_open"
    MAINTENANCE = "maintenance"


class DoorState(Enum):
    OPEN = "open"
    CLOSED = "closed"


class RequestStatus(Enum):
    PENDING = "pending"
    ASSIGNED = "assigned"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"


@dataclass(frozen=True)
class Floor:
    """One numbered floor in a building."""

    number: int


class Building:
    """Immutable floor range used by request validation and elevators."""

    def __init__(self, lowest_floor: int = 0, highest_floor: int = 10) -> None:
        if (isinstance(lowest_floor, bool) or isinstance(highest_floor, bool)
                or not isinstance(lowest_floor, int) or not isinstance(highest_floor, int)
                or lowest_floor >= highest_floor):
            raise ValueError("Building must have an integer floor range with at least two floors.")
        self.lowest_floor = lowest_floor
        self.highest_floor = highest_floor
        self.floors = tuple(Floor(number) for number in
                            range(lowest_floor, highest_floor + 1))

    def contains(self, floor: int) -> bool:
        return (isinstance(floor, int) and not isinstance(floor, bool)
                and self.lowest_floor <= floor <= self.highest_floor)

    def validate_floor(self, floor: int) -> None:
        if not self.contains(floor):
            raise InvalidRequestError(
                f"Floor {floor!r} is outside {self.lowest_floor}..{self.highest_floor}.")


class Door:
    """Small door component; Elevator owns synchronization and safety checks."""

    def __init__(self) -> None:
        self._state = DoorState.CLOSED

    @property
    def state(self) -> DoorState:
        return self._state

    def open(self) -> None:
        self._state = DoorState.OPEN

    def close(self) -> None:
        self._state = DoorState.CLOSED


@dataclass
class ElevatorRequest(ABC):
    """Base request state shared by hall calls and car-panel requests."""

    request_id: str = field(default_factory=lambda: str(uuid4()))
    status: RequestStatus = field(default=RequestStatus.PENDING, init=False)
    assigned_elevator_id: Optional[str] = field(default=None, init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.request_id, str) or not self.request_id.strip():
            raise InvalidRequestError("Request ID cannot be empty.")
        self.request_id = self.request_id.strip()

    @abstractmethod
    def signature(self) -> tuple:
        """Immutable payload identity used for idempotent request submission."""


@dataclass
class ExternalRequest(ElevatorRequest):
    """Hall call representing pickup, travel direction and intended destination."""

    source_floor: int = 0
    direction: Direction = Direction.UP
    destination_floor: int = 1
    passengers: int = 1

    def __post_init__(self) -> None:
        super().__post_init__()
        if not isinstance(self.direction, Direction) or self.direction is Direction.IDLE:
            raise InvalidRequestError("External request direction must be UP or DOWN.")
        if (isinstance(self.passengers, bool) or not isinstance(self.passengers, int)
                or self.passengers <= 0):
            raise InvalidRequestError("Passenger count must be a positive integer.")
        if self.direction is Direction.UP and self.destination_floor <= self.source_floor:
            raise InvalidRequestError("UP request destination must be above its source floor.")
        if self.direction is Direction.DOWN and self.destination_floor >= self.source_floor:
            raise InvalidRequestError("DOWN request destination must be below its source floor.")

    def signature(self) -> tuple:
        return ("external", self.source_floor, self.direction,
                self.destination_floor, self.passengers)


@dataclass
class InternalRequest(ElevatorRequest):
    """Car-panel destination request for passengers already inside an elevator."""

    elevator_id: str = ""
    destination_floor: int = 0
    passengers_to_exit: int = 1

    def __post_init__(self) -> None:
        super().__post_init__()
        if not isinstance(self.elevator_id, str) or not self.elevator_id.strip():
            raise InvalidRequestError("Internal request must name an elevator.")
        if (isinstance(self.passengers_to_exit, bool)
                or not isinstance(self.passengers_to_exit, int)
                or self.passengers_to_exit <= 0):
            raise InvalidRequestError("Passengers-to-exit must be a positive integer.")
        self.elevator_id = self.elevator_id.strip()

    def signature(self) -> tuple:
        return ("internal", self.elevator_id, self.destination_floor,
                self.passengers_to_exit)


@dataclass(frozen=True)
class ElevatorStep:
    """Result of one elevator simulation tick."""

    elevator_id: str
    from_floor: int
    to_floor: int
    state: ElevatorState
    serviced_request_ids: tuple[str, ...] = ()
    passengers: int = 0


class RequestQueue:
    """Per-elevator stop lists grouped by pickup, car request and drop-off."""

    def __init__(self) -> None:
        self._pickups: dict[int, list[ExternalRequest]] = {}
        self._internal: dict[int, list[InternalRequest]] = {}
        self._dropoffs: dict[int, list[ExternalRequest]] = {}

    def add_external_pickup(self, request: ExternalRequest) -> None:
        self._pickups.setdefault(request.source_floor, []).append(request)

    def add_internal(self, request: InternalRequest) -> None:
        self._internal.setdefault(request.destination_floor, []).append(request)

    def add_external_dropoff(self, request: ExternalRequest) -> None:
        self._dropoffs.setdefault(request.destination_floor, []).append(request)

    def floors(self) -> set[int]:
        return set(self._pickups) | set(self._internal) | set(self._dropoffs)

    def has_stop(self, floor: int) -> bool:
        return bool(self._pickups.get(floor) or self._internal.get(floor)
                    or self._dropoffs.get(floor))

    def pop_at(self, floor: int) -> tuple[list[ExternalRequest],
                                           list[InternalRequest],
                                           list[ExternalRequest]]:
        return (self._pickups.pop(floor, []), self._internal.pop(floor, []),
                self._dropoffs.pop(floor, []))

    def external_pickups(self) -> tuple[ExternalRequest, ...]:
        return tuple(request for requests in self._pickups.values() for request in requests)

    def reserved_internal_exits(self) -> int:
        """Return the number of onboard passengers reserved for internal stops."""
        return sum(request.passengers_to_exit
                   for requests in self._internal.values()
                   for request in requests)

    def remove_external_pickups(self) -> tuple[ExternalRequest, ...]:
        requests = self.external_pickups()
        self._pickups.clear()
        return requests


class Elevator:
    """One elevator car with encapsulated doors, load, state and LOOK stops."""

    def __init__(self, elevator_id: str, building: Building, capacity: int = 8,
                 initial_floor: int = 0, initial_passengers: int = 0) -> None:
        if not elevator_id or not elevator_id.strip():
            raise ValueError("Elevator ID cannot be empty.")
        if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity <= 0:
            raise ValueError("Elevator capacity must be a positive integer.")
        building.validate_floor(initial_floor)
        if (isinstance(initial_passengers, bool) or not isinstance(initial_passengers, int)
                or not 0 <= initial_passengers <= capacity):
            raise ValueError("Initial passenger count must be within elevator capacity.")
        self.elevator_id = elevator_id.strip()
        self.building = building
        self.capacity = capacity
        self._floor = initial_floor
        self._passengers = initial_passengers
        self._direction = Direction.IDLE
        self._state = ElevatorState.IDLE
        self._door = Door()
        self._requests = RequestQueue()
        self._lock = threading.RLock()

    @property
    def current_floor(self) -> int:
        with self._lock:
            return self._floor

    @property
    def direction(self) -> Direction:
        with self._lock:
            return self._direction

    @property
    def state(self) -> ElevatorState:
        with self._lock:
            return self._state

    @property
    def door_state(self) -> DoorState:
        with self._lock:
            return self._door.state

    @property
    def passenger_count(self) -> int:
        with self._lock:
            return self._passengers

    @property
    def pending_stops(self) -> tuple[int, ...]:
        with self._lock:
            return tuple(sorted(self._requests.floors()))

    @property
    def is_available(self) -> bool:
        with self._lock:
            return self._state is not ElevatorState.MAINTENANCE

    def _reserved_pickup_passengers(self) -> int:
        return sum(request.passengers for request in self._requests.external_pickups())

    def _reserved_internal_exits(self) -> int:
        return self._requests.reserved_internal_exits()

    def can_accept_external(self, request: ExternalRequest) -> bool:
        with self._lock:
            return (self._state is not ElevatorState.MAINTENANCE
                    and self._passengers + self._reserved_pickup_passengers()
                    + request.passengers <= self.capacity)

    def estimated_pickup_distance(self, floor: int) -> int:
        with self._lock:
            between = sum(1 for stop in self._requests.floors()
                          if min(self._floor, floor) < stop < max(self._floor, floor))
            return abs(self._floor - floor) + between

    def is_sweeping_toward(self, request: ExternalRequest) -> bool:
        with self._lock:
            if self._direction is not request.direction:
                return False
            if self._direction is Direction.UP:
                return request.source_floor >= self._floor
            if self._direction is Direction.DOWN:
                return request.source_floor <= self._floor
            return False

    def assign_external(self, request: ExternalRequest) -> None:
        with self._lock:
            if not self.can_accept_external(request):
                raise NoAvailableElevatorError(
                    f"Elevator {self.elevator_id} cannot accept this request.")
            self._requests.add_external_pickup(request)
            request.assigned_elevator_id = self.elevator_id
            request.status = RequestStatus.ASSIGNED

    def assign_internal(self, request: InternalRequest) -> None:
        with self._lock:
            if self._state is ElevatorState.MAINTENANCE:
                raise NoAvailableElevatorError("Elevator is in maintenance.")
            if self._passengers - self._reserved_internal_exits() < request.passengers_to_exit:
                raise SafetyViolationError("Internal request exceeds onboard passenger count.")
            self._requests.add_internal(request)
            request.assigned_elevator_id = self.elevator_id
            request.status = RequestStatus.ASSIGNED

    def open_doors(self) -> None:
        with self._lock:
            if self._state is ElevatorState.MAINTENANCE:
                raise SafetyViolationError("Doors cannot be opened in maintenance mode.")
            if self._state in (ElevatorState.MOVING_UP, ElevatorState.MOVING_DOWN):
                raise SafetyViolationError("Doors cannot open while the elevator is moving.")
            self._door.open()
            self._state = ElevatorState.DOOR_OPEN

    def close_doors(self) -> None:
        with self._lock:
            self._door.close()
            if self._state is ElevatorState.DOOR_OPEN:
                self._state = ElevatorState.IDLE if not self._requests.floors() else self._moving_state()

    def board_passengers(self, passengers: int) -> None:
        with self._lock:
            if self._door.state is not DoorState.OPEN:
                raise SafetyViolationError("Passengers can board only while doors are open.")
            if isinstance(passengers, bool) or not isinstance(passengers, int) or passengers <= 0:
                raise SafetyViolationError("Boarding count must be a positive integer.")
            if self._passengers + passengers > self.capacity:
                raise SafetyViolationError("Elevator capacity would be exceeded.")
            self._passengers += passengers

    def exit_passengers(self, passengers: int) -> None:
        with self._lock:
            if self._door.state is not DoorState.OPEN:
                raise SafetyViolationError("Passengers can exit only while doors are open.")
            if isinstance(passengers, bool) or not isinstance(passengers, int) or passengers <= 0:
                raise SafetyViolationError("Exit count must be a positive integer.")
            if passengers > self._passengers:
                raise SafetyViolationError("Passenger count cannot become negative.")
            self._passengers -= passengers

    def move_one_floor(self) -> int:
        """Move one floor in the current direction, enforcing door/boundary safety."""
        with self._lock:
            if self._door.state is DoorState.OPEN or self._state is ElevatorState.DOOR_OPEN:
                raise SafetyViolationError("Elevator cannot move while doors are open.")
            if self._state is ElevatorState.MAINTENANCE:
                raise SafetyViolationError("Elevator cannot move in maintenance mode.")
            if self._direction is Direction.IDLE:
                raise SafetyViolationError("Elevator has no movement direction.")
            next_floor = self._floor + (1 if self._direction is Direction.UP else -1)
            self.building.validate_floor(next_floor)
            self._floor = next_floor
            self._state = self._moving_state()
            return self._floor

    def tick(self) -> ElevatorStep:
        """Advance one deterministic simulation step (service, close, or move)."""
        with self._lock:
            start_floor = self._floor
            if self._state is ElevatorState.MAINTENANCE:
                return ElevatorStep(self.elevator_id, start_floor, start_floor, self._state,
                                    passengers=self._passengers)
            if self._door.state is DoorState.OPEN:
                self._door.close()
                self._state = self._moving_state() if self._requests.floors() else ElevatorState.IDLE
                if self._state is ElevatorState.IDLE:
                    self._direction = Direction.IDLE
                return ElevatorStep(self.elevator_id, start_floor, self._floor, self._state,
                                    passengers=self._passengers)
            if self._requests.has_stop(self._floor):
                self._door.open()
                self._state = ElevatorState.DOOR_OPEN
                serviced = self._serve_current_floor()
                return ElevatorStep(self.elevator_id, start_floor, self._floor, self._state,
                                    serviced, self._passengers)
            target, direction = self._next_stop()
            if target is None:
                self._state = ElevatorState.IDLE
                self._direction = Direction.IDLE
                return ElevatorStep(self.elevator_id, start_floor, self._floor, self._state,
                                    passengers=self._passengers)
            self._direction = direction
            self._state = self._moving_state()
            self.move_one_floor()
            return ElevatorStep(self.elevator_id, start_floor, self._floor, self._state,
                                passengers=self._passengers)

    def _serve_current_floor(self) -> tuple[str, ...]:
        pickups, internal, dropoffs = self._requests.pop_at(self._floor)
        completed: list[str] = []
        # People leave before new riders board, maximizing usable capacity at this stop.
        for request in (*dropoffs, *internal):
            if isinstance(request, ExternalRequest):
                self.exit_passengers(request.passengers)
            else:
                self.exit_passengers(request.passengers_to_exit)
                request.status = RequestStatus.COMPLETED
            if isinstance(request, ExternalRequest):
                request.status = RequestStatus.COMPLETED
            completed.append(request.request_id)
        for request in pickups:
            if self._passengers + request.passengers > self.capacity:
                # Capacity was reserved at assignment; this guard catches invariant drift.
                request.status = RequestStatus.PENDING
                request.assigned_elevator_id = None
                continue
            self.board_passengers(request.passengers)
            request.status = RequestStatus.IN_PROGRESS
            self._requests.add_external_dropoff(request)
        return tuple(completed)

    def _next_stop(self) -> tuple[Optional[int], Direction]:
        stops = self._requests.floors()
        if not stops:
            return None, Direction.IDLE
        if self._direction is Direction.UP:
            ahead = [floor for floor in stops if floor > self._floor]
            if ahead:
                return min(ahead), Direction.UP
            behind = [floor for floor in stops if floor < self._floor]
            if behind:
                return max(behind), Direction.DOWN
        elif self._direction is Direction.DOWN:
            ahead = [floor for floor in stops if floor < self._floor]
            if ahead:
                return max(ahead), Direction.DOWN
            behind = [floor for floor in stops if floor > self._floor]
            if behind:
                return min(behind), Direction.UP
        target = min(stops, key=lambda floor: (abs(floor - self._floor), floor))
        direction = Direction.UP if target > self._floor else Direction.DOWN
        return target, direction

    def _moving_state(self) -> ElevatorState:
        if self._direction is Direction.UP:
            return ElevatorState.MOVING_UP
        if self._direction is Direction.DOWN:
            return ElevatorState.MOVING_DOWN
        return ElevatorState.IDLE

    def enter_maintenance(self) -> tuple[ExternalRequest, ...]:
        with self._lock:
            if self._passengers:
                raise SafetyViolationError("Elevator cannot enter maintenance with passengers onboard.")
            if self._door.state is DoorState.OPEN:
                self._door.close()
            unserved = self._requests.remove_external_pickups()
            self._state = ElevatorState.MAINTENANCE
            self._direction = Direction.IDLE
            return unserved

    def exit_maintenance(self) -> None:
        with self._lock:
            if self._state is not ElevatorState.MAINTENANCE:
                raise SafetyViolationError("Elevator is not in maintenance mode.")
            self._state = ElevatorState.IDLE
            self._direction = Direction.IDLE


class SchedulingStrategy(ABC):
    """Assignment algorithm that selects one eligible elevator for a hall call."""

    @abstractmethod
    def choose(self, request: ExternalRequest,
               elevators: Iterable[Elevator]) -> Optional[Elevator]:
        """Choose an eligible car or return None if none can accept the request."""


class NearestElevatorStrategy(SchedulingStrategy):
    """Greedy assignment by current-floor distance with ID tie-breaking."""

    def choose(self, request: ExternalRequest,
               elevators: Iterable[Elevator]) -> Optional[Elevator]:
        candidates = [elevator for elevator in elevators
                      if elevator.can_accept_external(request)]
        if not candidates:
            return None
        return min(candidates, key=lambda elevator:
                   (abs(elevator.current_floor - request.source_floor), elevator.elevator_id))


class DirectionAwareStrategy(SchedulingStrategy):
    """Rank sweep-compatible cars first, then IDLE, then reversing cars."""

    @staticmethod
    def _direction_rank(request: ExternalRequest, elevator: Elevator) -> int:
        if elevator.is_sweeping_toward(request):
            return 0
        if elevator.direction is Direction.IDLE:
            return 1
        return 2

    def choose(self, request: ExternalRequest,
               elevators: Iterable[Elevator]) -> Optional[Elevator]:
        candidates = [elevator for elevator in elevators
                      if elevator.can_accept_external(request)]
        if not candidates:
            return None
        return min(candidates, key=lambda elevator:
                   (self._direction_rank(request, elevator),
                    elevator.estimated_pickup_distance(request.source_floor),
                    abs(elevator.current_floor - request.source_floor),
                    elevator.elevator_id))


class ElevatorController:
    """Coordinates validated requests and atomic assignment across elevators."""

    def __init__(self, building: Building, elevators: Iterable[Elevator],
                 strategy: Optional[SchedulingStrategy] = None) -> None:
        self.building = building
        elevator_list = list(elevators)
        if not elevator_list:
            raise ValueError("At least one elevator is required.")
        if any(elevator.building is not building for elevator in elevator_list):
            raise ValueError("All elevators must belong to this Building instance.")
        ids = [elevator.elevator_id for elevator in elevator_list]
        if len(ids) != len(set(ids)):
            raise ValueError("Elevator IDs must be unique.")
        self._elevators = {elevator.elevator_id: elevator for elevator in elevator_list}
        self._strategy = strategy or NearestElevatorStrategy()
        self._requests: dict[str, ElevatorRequest] = {}
        self._lock = threading.RLock()

    @property
    def elevators(self) -> tuple[Elevator, ...]:
        with self._lock:
            return tuple(self._elevators.values())

    @property
    def requests(self) -> tuple[ElevatorRequest, ...]:
        with self._lock:
            return tuple(self._requests.values())

    @property
    def pending_requests(self) -> tuple[ElevatorRequest, ...]:
        with self._lock:
            return tuple(request for request in self._requests.values()
                         if request.status is RequestStatus.PENDING)

    def elevator(self, elevator_id: str) -> Elevator:
        with self._lock:
            try:
                return self._elevators[elevator_id]
            except KeyError as error:
                raise InvalidRequestError(f"Unknown elevator {elevator_id}.") from error

    def set_strategy(self, strategy: SchedulingStrategy) -> None:
        if not isinstance(strategy, SchedulingStrategy):
            raise TypeError("strategy must implement SchedulingStrategy.")
        with self._lock:
            self._strategy = strategy
            self._assign_pending_locked()

    def submit_external(self, request: ExternalRequest) -> ElevatorRequest:
        self._validate_external(request)
        with self._lock:
            existing = self._existing_or_register(request)
            if existing is not request:
                return existing
            self._assign_external_locked(request)
            return request

    def submit_internal(self, request: InternalRequest) -> ElevatorRequest:
        self.building.validate_floor(request.destination_floor)
        with self._lock:
            existing = self._existing_or_register(request)
            if existing is not request:
                return existing
            elevator = self._elevators.get(request.elevator_id)
            if elevator is None:
                del self._requests[request.request_id]
                raise InvalidRequestError(f"Unknown elevator {request.elevator_id}.")
            try:
                elevator.assign_internal(request)
            except Exception:
                del self._requests[request.request_id]
                raise
            return request

    def _validate_external(self, request: ExternalRequest) -> None:
        if not isinstance(request, ExternalRequest):
            raise TypeError("Expected an ExternalRequest.")
        self.building.validate_floor(request.source_floor)
        self.building.validate_floor(request.destination_floor)
        if request.source_floor == request.destination_floor:
            raise InvalidRequestError("External trip must have distinct source and destination floors.")

    def _existing_or_register(self, request: ElevatorRequest) -> ElevatorRequest:
        existing = self._requests.get(request.request_id)
        if existing is not None:
            if existing.signature() != request.signature():
                raise DuplicateRequestError(
                    f"Request ID {request.request_id} was reused with a different payload.")
            return existing
        self._requests[request.request_id] = request
        return request

    def _assign_external_locked(self, request: ExternalRequest) -> None:
        candidates = tuple(self._elevators.values())
        elevator = self._strategy.choose(request, candidates)
        if elevator is None:
            request.status = RequestStatus.PENDING
            request.assigned_elevator_id = None
            return
        elevator.assign_external(request)

    def _assign_pending_locked(self) -> None:
        for request in self._requests.values():
            if isinstance(request, ExternalRequest) and request.status is RequestStatus.PENDING:
                self._assign_external_locked(request)

    def assign_pending_requests(self) -> None:
        with self._lock:
            self._assign_pending_locked()

    def set_maintenance(self, elevator_id: str, enabled: bool) -> None:
        with self._lock:
            elevator = self._elevators.get(elevator_id)
            if elevator is None:
                raise InvalidRequestError(f"Unknown elevator {elevator_id}.")
            if enabled:
                unserved = elevator.enter_maintenance()
                for request in unserved:
                    request.status = RequestStatus.PENDING
                    request.assigned_elevator_id = None
            else:
                elevator.exit_maintenance()
            self._assign_pending_locked()


class ElevatorSimulator:
    """Deterministic step clock; each tick advances each elevator at most one floor."""

    def __init__(self, controller: ElevatorController) -> None:
        self.controller = controller
        self.tick_count = 0

    def step(self, elevator_id: str) -> ElevatorStep:
        elevator = self.controller.elevator(elevator_id)
        result = elevator.tick()
        self.tick_count += 1
        self.controller.assign_pending_requests()
        return result

    def step_all(self) -> tuple[ElevatorStep, ...]:
        elevators = self.controller.elevators
        results = tuple(elevator.tick() for elevator in elevators)
        self.tick_count += 1
        self.controller.assign_pending_requests()
        return results

    def run_until_complete(self, request_id: str, max_steps: int = 1000) -> int:
        if isinstance(max_steps, bool) or not isinstance(max_steps, int) or max_steps <= 0:
            raise ValueError("max_steps must be a positive integer.")
        request = next((request for request in self.controller.requests
                        if request.request_id == request_id), None)
        if request is None:
            raise InvalidRequestError(f"Unknown request {request_id}.")
        start_tick = self.tick_count
        for _ in range(max_steps):
            if request.status is RequestStatus.COMPLETED:
                return self.tick_count - start_tick
            self.step_all()
        raise TimeoutError(f"Request {request_id} did not complete within {max_steps} steps.")
