"""Snake and Ladder game simulation and BFS minimum-throws solver."""

from __future__ import annotations

import random
from collections import deque
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Deque, Iterable, Optional


class GameError(Exception):
    """Base class for game and board errors."""


class GameFinishedError(GameError):
    """Raised when a turn is requested after a winner has been decided."""


class InvalidConfigurationError(GameError):
    """Raised for invalid board, jump, player, or dice configuration."""


@dataclass(frozen=True)
class Player:
    """Player identity and current board position (zero means before square 1)."""

    player_id: str
    name: str
    position: int = 0

    def __post_init__(self) -> None:
        if not self.player_id or not self.player_id.strip():
            raise ValueError("Player ID cannot be empty.")
        if not self.name or not self.name.strip():
            raise ValueError("Player name cannot be empty.")
        if (isinstance(self.position, bool) or not isinstance(self.position, int)
                or self.position < 0):
            raise ValueError("Player position must be a non-negative integer.")
        object.__setattr__(self, "player_id", self.player_id.strip())
        object.__setattr__(self, "name", self.name.strip())


@dataclass(frozen=True)
class Jump:
    """A directed board jump from one square to another."""

    start: int
    end: int


@dataclass(frozen=True)
class Snake(Jump):
    """A downward jump."""


@dataclass(frozen=True)
class Ladder(Jump):
    """An upward jump."""


class GameStatus(Enum):
    IN_PROGRESS = "in_progress"
    WON = "won"


class Dice:
    """N-sided die whose roll source can be injected for deterministic tests."""

    def __init__(self, sides: int = 6,
                 roll_source: Optional[Callable[[], int]] = None,
                 seed: Optional[int] = None) -> None:
        if isinstance(sides, bool) or not isinstance(sides, int) or sides <= 0:
            raise InvalidConfigurationError("Dice sides must be a positive integer.")
        if roll_source is not None and seed is not None:
            raise InvalidConfigurationError("Use either a roll source or a seed, not both.")
        self.sides = sides
        self._random = random.Random(seed)
        self._roll_source = roll_source

    def roll(self) -> int:
        """Return an integer in [1, sides], validating injected sources."""
        result = (self._roll_source() if self._roll_source is not None
                  else self._random.randint(1, self.sides))
        if isinstance(result, bool) or not isinstance(result, int) or not 1 <= result <= self.sides:
            raise InvalidConfigurationError(
                f"Dice source returned {result!r}; expected an integer from 1 to {self.sides}.")
        return result


class Board:
    """Linear numbered board with validated snakes, ladders and jump resolution."""

    def __init__(self, final_square: int = 100,
                 snakes: Iterable[Snake] = (),
                 ladders: Iterable[Ladder] = ()) -> None:
        if isinstance(final_square, bool) or not isinstance(final_square, int) or final_square < 2:
            raise InvalidConfigurationError("Final square must be an integer of at least 2.")
        self.final_square = final_square
        self.snakes = tuple(snakes)
        self.ladders = tuple(ladders)
        jumps: dict[int, int] = {}
        for snake in self.snakes:
            if not isinstance(snake, Snake):
                raise InvalidConfigurationError("Snake configuration must contain Snake objects.")
            self._validate_jump(snake, final_square, jumps)
            if snake.end >= snake.start:
                raise InvalidConfigurationError("A snake must move to a lower square.")
        for ladder in self.ladders:
            if not isinstance(ladder, Ladder):
                raise InvalidConfigurationError("Ladder configuration must contain Ladder objects.")
            self._validate_jump(ladder, final_square, jumps)
            if ladder.end <= ladder.start:
                raise InvalidConfigurationError("A ladder must move to a higher square.")
        self._jumps = jumps
        self._resolved_destinations = self._validate_and_resolve_jumps()

    @staticmethod
    def _validate_jump(jump: Jump, final_square: int,
                       jumps: dict[int, int]) -> None:
        if isinstance(jump.start, bool) or isinstance(jump.end, bool):
            raise InvalidConfigurationError("Jump positions must be integers.")
        if not isinstance(jump.start, int) or not isinstance(jump.end, int):
            raise InvalidConfigurationError("Jump positions must be integers.")
        if not 2 <= jump.start < final_square:
            raise InvalidConfigurationError(
                "Jump start must be between square 2 and the penultimate square.")
        if not 1 <= jump.end <= final_square:
            raise InvalidConfigurationError("Jump destination must be on the board.")
        if jump.start in jumps:
            raise InvalidConfigurationError(f"Multiple jumps start at square {jump.start}.")
        jumps[jump.start] = jump.end

    def _validate_and_resolve_jumps(self) -> dict[int, int]:
        """Reject directed cycles and memoize the stable destination of each jump."""
        resolved: dict[int, int] = {}
        for start in self._jumps:
            if start in resolved:
                continue
            path: list[int] = []
            path_indexes: set[int] = set()
            current = start
            while current in self._jumps and current not in resolved:
                if current in path_indexes:
                    raise InvalidConfigurationError("Jump configuration contains a cycle.")
                path_indexes.add(current)
                path.append(current)
                current = self._jumps[current]
            destination = resolved.get(current, current)
            for square in reversed(path):
                resolved[square] = destination
        return resolved

    @property
    def jumps(self) -> dict[int, int]:
        """Return a copy of the configured jump map."""
        return self._jumps.copy()

    def resolve_position(self, position: int) -> int:
        """Resolve all chained jumps using the precomputed terminal destination."""
        if (isinstance(position, bool) or not isinstance(position, int)
                or not 0 <= position <= self.final_square):
            raise ValueError("Position must be on or immediately before the board.")
        return self._resolved_destinations.get(position, position)

    def jump_path(self, position: int) -> tuple[int, ...]:
        """Return each square encountered when following jumps from a landing."""
        if (isinstance(position, bool) or not isinstance(position, int)
                or not 0 <= position <= self.final_square):
            raise ValueError("Position must be on or immediately before the board.")
        path: list[int] = []
        current = position
        while current in self._jumps:
            path.extend((current, self._jumps[current]))
            current = self._jumps[current]
        return tuple(path)


@dataclass(frozen=True)
class TurnResult:
    """Immutable outcome of one player's turn."""

    player_id: str
    roll: int
    start_position: int
    tentative_position: int
    final_position: int
    jump_path: tuple[int, ...]
    won: bool


class Game:
    """Simulates player turns using a FIFO queue and an injected die."""

    def __init__(self, players: Iterable[Player], board: Board,
                 dice: Dice) -> None:
        player_list = list(players)
        if len(player_list) < 2:
            raise InvalidConfigurationError("At least two players are required.")
        player_ids = [player.player_id for player in player_list]
        if len(player_ids) != len(set(player_ids)):
            raise InvalidConfigurationError("Player IDs must be unique.")
        if any(player.position != 0 for player in player_list):
            raise InvalidConfigurationError("Players must start before square 1 (position 0).")
        self.board = board
        self.dice = dice
        self._players = {player.player_id: player for player in player_list}
        self._turn_queue: Deque[str] = deque(player_ids)
        self._status = GameStatus.IN_PROGRESS
        self._winner: Optional[Player] = None
        self._history: list[TurnResult] = []

    @property
    def status(self) -> GameStatus:
        return self._status

    @property
    def winner(self) -> Optional[Player]:
        return self._winner

    @property
    def current_player(self) -> Player:
        return self._players[self._turn_queue[0]]

    @property
    def players(self) -> tuple[Player, ...]:
        return tuple(self._players[player_id] for player_id in self._turn_queue)

    @property
    def history(self) -> tuple[TurnResult, ...]:
        return tuple(self._history)

    def play_turn(self) -> TurnResult:
        """Roll once, move the current player, resolve jumps and rotate queue."""
        if self._status is GameStatus.WON:
            raise GameFinishedError("The game has already been won.")
        player_id = self._turn_queue[0]
        player = self._players[player_id]
        roll = self.dice.roll()
        tentative = player.position + roll
        if tentative > self.board.final_square:
            final_position = player.position  # exact-finish rule: overshoot stays put
            jump_path: tuple[int, ...] = ()
        else:
            jump_path = self.board.jump_path(tentative)
            final_position = self.board.resolve_position(tentative)
        moved_player = Player(player.player_id, player.name, final_position)
        self._players[player_id] = moved_player
        won = final_position == self.board.final_square
        result = TurnResult(player_id, roll, player.position, tentative,
                            final_position, jump_path, won)
        self._history.append(result)
        if won:
            self._status = GameStatus.WON
            self._winner = moved_player
        else:
            self._turn_queue.rotate(-1)
        return result


class MinimumThrowsSolver:
    """BFS solver for the graph shortest path, separate from game simulation."""

    @staticmethod
    def min_throws(board: Board, dice_sides: int = 6) -> Optional[int]:
        """Return minimum throws from start position 0 to final, or None if unreachable."""
        if isinstance(dice_sides, bool) or not isinstance(dice_sides, int) or dice_sides <= 0:
            raise InvalidConfigurationError("Dice sides must be a positive integer.")
        start = 0
        destination = board.final_square
        distances: dict[int, int] = {start: 0}
        queue = deque([start])
        while queue:
            position = queue.popleft()
            for roll in range(1, dice_sides + 1):
                landing = position + roll
                if landing > destination:  # overshoots cannot improve a shortest path
                    continue
                next_position = board.resolve_position(landing)
                if next_position in distances:
                    continue
                distance = distances[position] + 1
                if next_position == destination:
                    return distance
                distances[next_position] = distance
                queue.append(next_position)
        return 0 if destination == start else None
