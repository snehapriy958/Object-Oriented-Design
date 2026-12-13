"""Configurable two-player N-in-a-row Tic-Tac-Toe."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional, Sequence


class Symbol(Enum):
    X = 1
    O = -1


class GameStatus(Enum):
    IN_PROGRESS = "in_progress"
    X_WON = "x_won"
    O_WON = "o_won"
    DRAW = "draw"


class TicTacToeError(Exception):
    """Base class for game domain errors."""


class InvalidMoveError(TicTacToeError):
    """Raised when coordinates are invalid or a cell is already occupied."""


class GameFinishedError(TicTacToeError):
    """Raised when a move is attempted after a win or draw."""


@dataclass(frozen=True)
class Player:
    """A player identity and the symbol they place."""

    player_id: str
    name: str
    symbol: Symbol

    def __post_init__(self) -> None:
        if not self.player_id or not self.player_id.strip():
            raise ValueError("Player ID cannot be empty.")
        if not self.name or not self.name.strip():
            raise ValueError("Player name cannot be empty.")
        if not isinstance(self.symbol, Symbol):
            raise ValueError("Player symbol must be X or O.")
        object.__setattr__(self, "player_id", self.player_id.strip())
        object.__setattr__(self, "name", self.name.strip())


@dataclass(frozen=True)
class Move:
    """A validated placement on a board, using zero-based coordinates."""

    row: int
    column: int
    symbol: Symbol


class Board:
    """N by N board with O(1) row, column and diagonal win counters."""

    def __init__(self, size: int) -> None:
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise ValueError("Board size must be a positive integer.")
        self.size = size
        self._cells: list[list[Optional[Symbol]]] = [
            [None for _ in range(size)] for _ in range(size)
        ]
        self._row_totals = [0] * size
        self._column_totals = [0] * size
        self._main_diagonal_total = 0
        self._anti_diagonal_total = 0
        self._move_count = 0

    def place(self, row: int, column: int, symbol: Symbol) -> bool:
        """Place a symbol and return whether this move completes a line."""
        if not isinstance(symbol, Symbol):
            raise InvalidMoveError("Move symbol must be X or O.")
        if (isinstance(row, bool) or isinstance(column, bool) or
                not isinstance(row, int) or not isinstance(column, int) or
                not 0 <= row < self.size or not 0 <= column < self.size):
            raise InvalidMoveError(f"Cell ({row}, {column}) is outside the board.")
        if self._cells[row][column] is not None:
            raise InvalidMoveError(f"Cell ({row}, {column}) is already occupied.")

        value = symbol.value
        self._cells[row][column] = symbol
        self._row_totals[row] += value
        self._column_totals[column] += value
        if row == column:
            self._main_diagonal_total += value
        if row + column == self.size - 1:
            self._anti_diagonal_total += value
        self._move_count += 1
        return self._has_winning_line(row, column)

    def _has_winning_line(self, row: int, column: int) -> bool:
        target = self.size
        return (
            abs(self._row_totals[row]) == target
            or abs(self._column_totals[column]) == target
            or abs(self._main_diagonal_total) == target
            or abs(self._anti_diagonal_total) == target
        )

    @property
    def is_full(self) -> bool:
        return self._move_count == self.size * self.size

    @property
    def move_count(self) -> int:
        return self._move_count

    def cell_at(self, row: int, column: int) -> Optional[Symbol]:
        """Return a cell's symbol after validating coordinates."""
        if (isinstance(row, bool) or isinstance(column, bool) or
                not isinstance(row, int) or not isinstance(column, int) or
                not 0 <= row < self.size or not 0 <= column < self.size):
            raise InvalidMoveError(f"Cell ({row}, {column}) is outside the board.")
        return self._cells[row][column]

    def render(self) -> str:
        """Render rows as text, using dots for empty cells."""
        return "\n".join(
            " | ".join(cell.name if cell is not None else "." for cell in row)
            for row in self._cells
        )

    def reset(self) -> None:
        """Clear all cells and counters."""
        self._cells = [[None for _ in range(self.size)] for _ in range(self.size)]
        self._row_totals = [0] * self.size
        self._column_totals = [0] * self.size
        self._main_diagonal_total = 0
        self._anti_diagonal_total = 0
        self._move_count = 0


class Game:
    """Coordinates two players, turns and terminal game status."""

    def __init__(self, board_size: int = 3,
                 players: Optional[Sequence[Player]] = None) -> None:
        default_players = (
            Player("P1", "Player 1", Symbol.X),
            Player("P2", "Player 2", Symbol.O),
        )
        self.players = tuple(players) if players is not None else default_players
        if len(self.players) != 2:
            raise ValueError("Exactly two players are required.")
        if {player.symbol for player in self.players} != {Symbol.X, Symbol.O}:
            raise ValueError("Players must use one X and one O symbol.")
        if len({player.player_id for player in self.players}) != 2:
            raise ValueError("Player IDs must be unique.")
        self.board = Board(board_size)
        self._starting_player_index = 0
        self._current_player_index = self._starting_player_index
        self._moves: list[Move] = []
        self._status = GameStatus.IN_PROGRESS
        self._winner: Optional[Player] = None

    @property
    def current_player(self) -> Player:
        return self.players[self._current_player_index]

    @property
    def status(self) -> GameStatus:
        return self._status

    @property
    def winner(self) -> Optional[Player]:
        return self._winner

    @property
    def moves(self) -> tuple[Move, ...]:
        return tuple(self._moves)

    def play(self, row: int, column: int) -> Move:
        """Apply the current player's move and update game status/turn."""
        if self._status is not GameStatus.IN_PROGRESS:
            raise GameFinishedError("The game is already complete.")
        player = self.current_player
        won = self.board.place(row, column, player.symbol)
        move = Move(row, column, player.symbol)
        self._moves.append(move)
        if won:
            self._status = (GameStatus.X_WON if player.symbol is Symbol.X
                            else GameStatus.O_WON)
            self._winner = player
        elif self.board.is_full:
            self._status = GameStatus.DRAW
        else:
            self._current_player_index = 1 - self._current_player_index
        return move

    def restart(self, starting_symbol: Optional[Symbol] = None) -> None:
        """Reset the board and game state, optionally selecting the first player."""
        if starting_symbol is None:
            index = self._starting_player_index
        else:
            index = next((i for i, player in enumerate(self.players)
                          if player.symbol is starting_symbol), None)
            if index is None:
                raise ValueError("Starting symbol must belong to one of the players.")
        self.board.reset()
        self._moves.clear()
        self._current_player_index = index
        self._starting_player_index = index
        self._status = GameStatus.IN_PROGRESS
        self._winner = None
