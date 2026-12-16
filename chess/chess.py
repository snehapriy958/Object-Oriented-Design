"""Object-oriented chess rules for two local players.

The module implements legal move generation and common terminal states. It is
an educational rules model rather than a FIDE certification or chess engine.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import Iterable, Sequence

BOARD_SIZE = 8


class ChessError(ValueError):
    """Base class for invalid chess operations."""


class IllegalMoveError(ChessError):
    """The requested move is not legal in the current position."""


class Color(Enum):
    WHITE = "white"
    BLACK = "black"

    @property
    def opponent(self) -> Color:
        return Color.BLACK if self is Color.WHITE else Color.WHITE


class PieceKind(Enum):
    KING = "K"
    QUEEN = "Q"
    ROOK = "R"
    BISHOP = "B"
    KNIGHT = "N"
    PAWN = "P"


class GameStatus(Enum):
    IN_PROGRESS = "in_progress"
    WHITE_WON = "white_won"
    BLACK_WON = "black_won"
    STALEMATE = "stalemate"


@dataclass(frozen=True, order=True)
class Position:
    """Board position where row 0 is rank 8 and column 0 is file a."""

    row: int
    column: int

    def __post_init__(self) -> None:
        if (isinstance(self.row, bool) or isinstance(self.column, bool)
                or not isinstance(self.row, int) or not isinstance(self.column, int)
                or not 0 <= self.row < BOARD_SIZE or not 0 <= self.column < BOARD_SIZE):
            raise ChessError("Position must be inside the 8 by 8 board.")

    @classmethod
    def from_algebraic(cls, square: str) -> Position:
        if not isinstance(square, str) or len(square) != 2:
            raise ChessError("Square must use algebraic notation such as e2.")
        file_name, rank_name = square[0].lower(), square[1]
        if file_name not in "abcdefgh" or rank_name not in "12345678":
            raise ChessError(f"Invalid square {square!r}.")
        return cls(8 - int(rank_name), ord(file_name) - ord("a"))

    def to_algebraic(self) -> str:
        return f"{chr(ord('a') + self.column)}{8 - self.row}"


@dataclass(frozen=True)
class Move:
    origin: Position
    destination: Position
    promotion: PieceKind | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.origin, Position) or not isinstance(self.destination, Position):
            raise ChessError("Move endpoints must be board positions.")
        if self.origin == self.destination:
            raise ChessError("A move must change squares.")
        if self.promotion is not None and self.promotion not in {
                PieceKind.QUEEN, PieceKind.ROOK, PieceKind.BISHOP, PieceKind.KNIGHT}:
            raise ChessError("Promotion must choose a queen, rook, bishop or knight.")

    def __str__(self) -> str:
        suffix = f"={self.promotion.value}" if self.promotion else ""
        return f"{self.origin.to_algebraic()}-{self.destination.to_algebraic()}{suffix}"


class Piece(ABC):
    """Abstract chess piece; subclasses define geometry and attack patterns."""

    kind: PieceKind

    def __init__(self, color: Color) -> None:
        if not isinstance(color, Color):
            raise ChessError("Piece color must be WHITE or BLACK.")
        self.color = color
        self.position: Position | None = None

    @abstractmethod
    def pseudo_moves(self, board: Board, origin: Position) -> Iterable[Position]:
        """Generate geometric destinations, excluding friendly captures."""

    @abstractmethod
    def attacks(self, board: Board, origin: Position, target: Position) -> bool:
        """Return whether this piece attacks target, independent of pin legality."""

    def _ray_moves(self, board: Board, origin: Position,
                   directions: Sequence[tuple[int, int]]) -> Iterable[Position]:
        for row_delta, column_delta in directions:
            row, column = origin.row + row_delta, origin.column + column_delta
            while 0 <= row < BOARD_SIZE and 0 <= column < BOARD_SIZE:
                target = Position(row, column)
                occupant = board.piece_at(target)
                if occupant is None:
                    yield target
                else:
                    if occupant.color is not self.color and not isinstance(occupant, King):
                        yield target
                    break
                row += row_delta
                column += column_delta

    def _ray_attacks(self, board: Board, origin: Position, target: Position,
                     directions: Sequence[tuple[int, int]]) -> bool:
        row_delta = target.row - origin.row
        column_delta = target.column - origin.column
        if (row_delta, column_delta) == (0, 0):
            return False
        valid = any(self._aligned(row_delta, column_delta, direction)
                    for direction in directions)
        if not valid:
            return False
        step_row = 0 if row_delta == 0 else (1 if row_delta > 0 else -1)
        step_column = 0 if column_delta == 0 else (1 if column_delta > 0 else -1)
        row, column = origin.row + step_row, origin.column + step_column
        while (row, column) != (target.row, target.column):
            if board.piece_at(Position(row, column)) is not None:
                return False
            row += step_row
            column += step_column
        return True

    @staticmethod
    def _aligned(row_delta: int, column_delta: int,
                 direction: tuple[int, int]) -> bool:
        dr, dc = direction
        if dr == 0:
            return row_delta == 0 and column_delta * dc > 0
        if dc == 0:
            return column_delta == 0 and row_delta * dr > 0
        return (abs(row_delta) == abs(column_delta)
                and row_delta * dr > 0 and column_delta * dc > 0)


_ORTHOGONAL = ((1, 0), (-1, 0), (0, 1), (0, -1))
_DIAGONAL = ((1, 1), (1, -1), (-1, 1), (-1, -1))
_ALL_DIRECTIONS = _ORTHOGONAL + _DIAGONAL


class Rook(Piece):
    kind = PieceKind.ROOK

    def pseudo_moves(self, board: Board, origin: Position) -> Iterable[Position]:
        return self._ray_moves(board, origin, _ORTHOGONAL)

    def attacks(self, board: Board, origin: Position, target: Position) -> bool:
        return self._ray_attacks(board, origin, target, _ORTHOGONAL)


class Bishop(Piece):
    kind = PieceKind.BISHOP

    def pseudo_moves(self, board: Board, origin: Position) -> Iterable[Position]:
        return self._ray_moves(board, origin, _DIAGONAL)

    def attacks(self, board: Board, origin: Position, target: Position) -> bool:
        return self._ray_attacks(board, origin, target, _DIAGONAL)


class Queen(Piece):
    kind = PieceKind.QUEEN

    def pseudo_moves(self, board: Board, origin: Position) -> Iterable[Position]:
        return self._ray_moves(board, origin, _ALL_DIRECTIONS)

    def attacks(self, board: Board, origin: Position, target: Position) -> bool:
        return self._ray_attacks(board, origin, target, _ALL_DIRECTIONS)


class Knight(Piece):
    kind = PieceKind.KNIGHT
    OFFSETS = ((-2, -1), (-2, 1), (-1, -2), (-1, 2),
               (1, -2), (1, 2), (2, -1), (2, 1))

    def pseudo_moves(self, board: Board, origin: Position) -> Iterable[Position]:
        for dr, dc in self.OFFSETS:
            row, column = origin.row + dr, origin.column + dc
            if 0 <= row < BOARD_SIZE and 0 <= column < BOARD_SIZE:
                target = Position(row, column)
                occupant = board.piece_at(target)
                if occupant is None or (occupant.color is not self.color and not isinstance(occupant, King)):
                    yield target

    def attacks(self, board: Board, origin: Position, target: Position) -> bool:
        delta = (abs(origin.row - target.row), abs(origin.column - target.column))
        return delta in ((1, 2), (2, 1))


class King(Piece):
    kind = PieceKind.KING

    def pseudo_moves(self, board: Board, origin: Position) -> Iterable[Position]:
        for dr, dc in _ALL_DIRECTIONS:
            row, column = origin.row + dr, origin.column + dc
            if 0 <= row < BOARD_SIZE and 0 <= column < BOARD_SIZE:
                target = Position(row, column)
                occupant = board.piece_at(target)
                if occupant is None or (occupant.color is not self.color and not isinstance(occupant, King)):
                    yield target

    def attacks(self, board: Board, origin: Position, target: Position) -> bool:
        return max(abs(origin.row - target.row), abs(origin.column - target.column)) == 1


class Pawn(Piece):
    kind = PieceKind.PAWN

    @property
    def direction(self) -> int:
        return -1 if self.color is Color.WHITE else 1

    @property
    def starting_row(self) -> int:
        return 6 if self.color is Color.WHITE else 1

    def pseudo_moves(self, board: Board, origin: Position) -> Iterable[Position]:
        next_row = origin.row + self.direction
        if 0 <= next_row < BOARD_SIZE and board.piece_at(Position(next_row, origin.column)) is None:
            yield Position(next_row, origin.column)
            double_row = origin.row + 2 * self.direction
            if origin.row == self.starting_row and board.piece_at(Position(double_row, origin.column)) is None:
                yield Position(double_row, origin.column)
        for dc in (-1, 1):
            column = origin.column + dc
            if 0 <= next_row < BOARD_SIZE and 0 <= column < BOARD_SIZE:
                target = Position(next_row, column)
                occupant = board.piece_at(target)
                if occupant is not None and occupant.color is not self.color and not isinstance(occupant, King):
                    yield target
                elif target == board.en_passant_target:
                    adjacent = board.piece_at(Position(origin.row, column))
                    if isinstance(adjacent, Pawn) and adjacent.color is self.color.opponent:
                        yield target

    def attacks(self, board: Board, origin: Position, target: Position) -> bool:
        return (target.row - origin.row == self.direction
                and abs(target.column - origin.column) == 1)


def create_piece(kind: PieceKind, color: Color) -> Piece:
    """Construct a piece for initial setup or promotion."""
    classes = {PieceKind.KING: King, PieceKind.QUEEN: Queen, PieceKind.ROOK: Rook,
               PieceKind.BISHOP: Bishop, PieceKind.KNIGHT: Knight, PieceKind.PAWN: Pawn}
    try:
        return classes[kind](color)
    except (KeyError, TypeError) as error:
        raise ChessError("Unknown piece kind.") from error


class Board:
    """8 by 8 piece grid with algebraic square conversion and rendering."""

    def __init__(self, setup: bool = True) -> None:
        self._squares: list[list[Piece | None]] = [[None] * BOARD_SIZE for _ in range(BOARD_SIZE)]
        self.en_passant_target: Position | None = None
        if setup:
            self.setup_standard()

    def setup_standard(self) -> None:
        for row in self._squares:
            for piece in row:
                if piece is not None:
                    piece.position = None
        self._squares = [[None] * BOARD_SIZE for _ in range(BOARD_SIZE)]
        order = (PieceKind.ROOK, PieceKind.KNIGHT, PieceKind.BISHOP, PieceKind.QUEEN,
                 PieceKind.KING, PieceKind.BISHOP, PieceKind.KNIGHT, PieceKind.ROOK)
        for column, kind in enumerate(order):
            self.place_piece(create_piece(kind, Color.BLACK), Position(0, column))
            self.place_piece(create_piece(PieceKind.PAWN, Color.BLACK), Position(1, column))
            self.place_piece(create_piece(PieceKind.PAWN, Color.WHITE), Position(6, column))
            self.place_piece(create_piece(kind, Color.WHITE), Position(7, column))

    def piece_at(self, position: Position | str) -> Piece | None:
        square = Position.from_algebraic(position) if isinstance(position, str) else position
        if not isinstance(square, Position):
            raise ChessError("A valid board position is required.")
        return self._squares[square.row][square.column]

    def place_piece(self, piece: Piece, position: Position | str) -> None:
        square = Position.from_algebraic(position) if isinstance(position, str) else position
        if not isinstance(piece, Piece) or not isinstance(square, Position):
            raise ChessError("A piece and valid position are required.")
        if self.piece_at(square) is not None:
            raise ChessError("Destination square is occupied.")
        if piece.position is not None:
            raise ChessError("Piece is already placed on a board.")
        self._squares[square.row][square.column] = piece
        piece.position = square

    def remove_piece(self, position: Position | str) -> Piece:
        square = Position.from_algebraic(position) if isinstance(position, str) else position
        piece = self.piece_at(square)
        if piece is None:
            raise ChessError("Square is empty.")
        self._squares[square.row][square.column] = None
        piece.position = None
        return piece

    def move_piece(self, origin: Position, destination: Position) -> Piece:
        piece = self.remove_piece(origin)
        if self.piece_at(destination) is not None:
            self.place_piece(piece, origin)
            raise ChessError("Destination square is occupied.")
        self.place_piece(piece, destination)
        return piece

    def pieces(self, color: Color | None = None) -> tuple[tuple[Position, Piece], ...]:
        result = []
        for row in range(BOARD_SIZE):
            for column in range(BOARD_SIZE):
                piece = self._squares[row][column]
                if piece is not None and (color is None or piece.color is color):
                    result.append((Position(row, column), piece))
        return tuple(result)

    def king_position(self, color: Color) -> Position:
        for position, piece in self.pieces(color):
            if isinstance(piece, King):
                return position
        raise ChessError(f"The {color.value} king is missing.")

    def is_square_attacked(self, target: Position, by_color: Color) -> bool:
        """Use attack geometry, not legal moves, so pinned pieces still attack."""
        for origin, piece in self.pieces(by_color):
            if piece.attacks(self, origin, target):
                return True
        return False

    def render(self) -> str:
        lines = ["  a b c d e f g h"]
        for row in range(BOARD_SIZE):
            symbols = []
            for piece in self._squares[row]:
                symbol = piece.kind.value if piece is not None else "."
                symbols.append(symbol if piece is None or piece.color is Color.WHITE else symbol.lower())
            lines.append(f"{8 - row} {' '.join(symbols)} {8 - row}")
        lines.append("  a b c d e f g h")
        return "\n".join(lines)


@dataclass(frozen=True)
class Player:
    name: str
    color: Color

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip() or not isinstance(self.color, Color):
            raise ChessError("Player needs a name and valid color.")


@dataclass(frozen=True)
class MoveRecord:
    move: Move
    color: Color
    piece_kind: PieceKind
    captured_kind: PieceKind | None
    captured_color: Color | None
    move_number: int


@dataclass
class _Undo:
    piece: Piece
    original_kind: PieceKind
    captured: Piece | None
    captured_square: Position | None
    rook: Piece | None
    rook_origin: Position | None
    rook_destination: Position | None
    rights: set[tuple[Color, str]]
    en_passant_target: Position | None


class Game:
    """Single-threaded authoritative game state and legal move engine."""

    def __init__(self, white_name: str = "White", black_name: str = "Black") -> None:
        self.players = {Color.WHITE: Player(white_name, Color.WHITE),
                        Color.BLACK: Player(black_name, Color.BLACK)}
        self.board = Board()
        self.current_player = Color.WHITE
        self.move_number = 1
        self.status = GameStatus.IN_PROGRESS
        self.move_history: list[MoveRecord] = []
        self.captured_pieces: list[Piece] = []
        self.castling_rights: set[tuple[Color, str]] = {
            (color, side) for color in Color for side in ("king", "queen")}

    @classmethod
    def from_position(cls, pieces: Sequence[tuple[PieceKind, Color, str]],
                      turn: Color = Color.WHITE,
                      castling_rights: Iterable[tuple[Color, str]] = (),
                      en_passant: str | None = None) -> Game:
        """Build a validated test/example position; histories are intentionally empty."""
        game = cls()
        game.board = Board(setup=False)
        game.castling_rights = set(castling_rights)
        game.current_player = turn
        if not isinstance(turn, Color):
            raise ChessError("Invalid side to move.")
        if any(not isinstance(color, Color) or side not in ("king", "queen")
               for color, side in game.castling_rights):
            raise ChessError("Invalid castling right.")
        if en_passant is not None:
            game.board.en_passant_target = Position.from_algebraic(en_passant)
        for kind, color, square in pieces:
            if not isinstance(kind, PieceKind) or not isinstance(color, Color):
                raise ChessError("Invalid setup piece.")
            game.board.place_piece(create_piece(kind, color), square)
        for color in Color:
            if sum(isinstance(piece, King) for _, piece in game.board.pieces(color)) != 1:
                raise ChessError("A game position needs exactly one king of each color.")
        if game.board.is_square_attacked(game.board.king_position(Color.WHITE), Color.BLACK) and turn is Color.BLACK:
            raise ChessError("The side that just moved cannot have left its king in check.")
        if game.board.is_square_attacked(game.board.king_position(Color.BLACK), Color.WHITE) and turn is Color.WHITE:
            raise ChessError("The side that just moved cannot have left its king in check.")
        game._refresh_status()
        return game

    def restart(self) -> None:
        self.board = Board()
        self.current_player = Color.WHITE
        self.move_number = 1
        self.status = GameStatus.IN_PROGRESS
        self.move_history.clear()
        self.captured_pieces.clear()
        self.castling_rights = {(color, side) for color in Color for side in ("king", "queen")}

    def is_in_check(self, color: Color | None = None) -> bool:
        side = color or self.current_player
        return self.board.is_square_attacked(self.board.king_position(side), side.opponent)

    def legal_moves(self, color: Color | None = None) -> tuple[Move, ...]:
        side = color or self.current_player
        moves: list[Move] = []
        for origin, piece in self.board.pieces(side):
            for destination in piece.pseudo_moves(self.board, origin):
                for move in self._promotion_variants(piece, origin, destination):
                    undo = self._apply(move)
                    safe = not self.is_in_check(side)
                    self._unapply(move, undo)
                    if safe:
                        moves.append(move)
            if isinstance(piece, King):
                for move in self._castling_moves(side):
                    undo = self._apply(move)
                    safe = not self.is_in_check(side)
                    self._unapply(move, undo)
                    if safe:
                        moves.append(move)
        return tuple(moves)

    def legal_moves_from(self, square: str) -> tuple[Move, ...]:
        origin = Position.from_algebraic(square)
        return tuple(move for move in self.legal_moves()
                     if move.origin == origin)

    def play(self, move: Move) -> MoveRecord:
        if self.status is not GameStatus.IN_PROGRESS:
            raise IllegalMoveError("The game is already over.")
        if not isinstance(move, Move):
            raise IllegalMoveError("A Move is required.")
        piece = self.board.piece_at(move.origin)
        if piece is None:
            raise IllegalMoveError("Origin square is empty.")
        if piece.color is not self.current_player:
            raise IllegalMoveError("It is not that piece's turn.")
        if move not in self.legal_moves():
            raise IllegalMoveError(f"Illegal move {move}.")
        record = self._commit(move)
        self.current_player = self.current_player.opponent
        if record.color is Color.BLACK:
            self.move_number += 1
        self._refresh_status()
        return record

    def play_squares(self, origin: str, destination: str,
                     promotion: PieceKind | str | None = None) -> MoveRecord:
        choice = promotion
        if isinstance(choice, str):
            try:
                choice = PieceKind(choice.upper())
            except ValueError as error:
                raise IllegalMoveError("Unknown promotion piece.") from error
        return self.play(Move(Position.from_algebraic(origin),
                              Position.from_algebraic(destination), choice))

    def _promotion_variants(self, piece: Piece, origin: Position,
                            destination: Position) -> tuple[Move, ...]:
        last_row = 0 if piece.color is Color.WHITE else 7
        if isinstance(piece, Pawn) and destination.row == last_row:
            return tuple(Move(origin, destination, kind) for kind in
                         (PieceKind.QUEEN, PieceKind.ROOK, PieceKind.BISHOP, PieceKind.KNIGHT))
        return (Move(origin, destination),)

    def _castling_moves(self, color: Color) -> tuple[Move, ...]:
        row = 7 if color is Color.WHITE else 0
        king = self.board.piece_at(Position(row, 4))
        if not isinstance(king, King) or king.color is not color:
            return ()
        if self.is_in_check(color):
            return ()
        candidates = []
        for side, rook_column, transit_columns, destination_column in (
                ("king", 7, (5, 6), 6), ("queen", 0, (3, 2), 2)):
            rook = self.board.piece_at(Position(row, rook_column))
            if ((color, side) not in self.castling_rights or not isinstance(rook, Rook)
                    or rook.color is not color):
                continue
            between = range(5, 7) if side == "king" else range(1, 4)
            if any(self.board.piece_at(Position(row, column)) is not None for column in between):
                continue
            safe = True
            for column in transit_columns:
                test_move = Move(Position(row, 4), Position(row, column))
                undo = self._apply(test_move)
                if self.is_in_check(color):
                    safe = False
                self._unapply(test_move, undo)
                if not safe:
                    break
            if safe:
                candidates.append(Move(Position(row, 4), Position(row, destination_column)))
        return tuple(candidates)

    def _apply(self, move: Move) -> _Undo:
        """Temporarily apply a pseudo-legal move while recording every side effect."""
        piece = self.board.piece_at(move.origin)
        assert piece is not None
        original_kind = piece.kind
        captured_square = move.destination
        captured = self.board.piece_at(captured_square)
        if isinstance(piece, Pawn) and move.destination == self.board.en_passant_target and captured is None:
            captured_square = Position(move.origin.row, move.destination.column)
            captured = self.board.piece_at(captured_square)
        rook = rook_origin = rook_destination = None
        if isinstance(piece, King) and move.origin.row == move.destination.row and abs(move.origin.column - move.destination.column) == 2:
            row = move.origin.row
            if move.destination.column == 6:
                rook_origin, rook_destination = Position(row, 7), Position(row, 5)
            else:
                rook_origin, rook_destination = Position(row, 0), Position(row, 3)
            rook = self.board.piece_at(rook_origin)
        undo = _Undo(piece, original_kind, captured, captured_square if captured else None,
                     rook, rook_origin, rook_destination, set(self.castling_rights),
                     self.board.en_passant_target)
        self.board.remove_piece(move.origin)
        if captured is not None:
            self.board.remove_piece(captured_square)
        if rook is not None:
            self.board.move_piece(rook_origin, rook_destination)
        placed = piece
        if move.promotion is not None:
            placed = create_piece(move.promotion, piece.color)
        self.board.place_piece(placed, move.destination)
        self._update_castling_rights(piece, move, captured, captured_square)
        self.board.en_passant_target = None
        if isinstance(piece, Pawn) and abs(move.destination.row - move.origin.row) == 2:
            self.board.en_passant_target = Position((move.destination.row + move.origin.row) // 2,
                                                    move.origin.column)
        return undo

    def _unapply(self, move: Move, undo: _Undo) -> None:
        placed = self.board.piece_at(move.destination)
        assert placed is not None
        self.board.remove_piece(move.destination)
        if undo.original_kind is PieceKind.PAWN and move.promotion is not None:
            self.board.place_piece(undo.piece, move.origin)
        else:
            self.board.place_piece(undo.piece, move.origin)
        if undo.rook is not None:
            assert undo.rook_destination is not None and undo.rook_origin is not None
            self.board.move_piece(undo.rook_destination, undo.rook_origin)
        if undo.captured is not None:
            assert undo.captured_square is not None
            self.board.place_piece(undo.captured, undo.captured_square)
        self.castling_rights = undo.rights
        self.board.en_passant_target = undo.en_passant_target

    def _update_castling_rights(self, piece: Piece, move: Move,
                                captured: Piece | None, captured_square: Position) -> None:
        if isinstance(piece, King):
            self.castling_rights.discard((piece.color, "king"))
            self.castling_rights.discard((piece.color, "queen"))
        if isinstance(piece, Rook):
            self._remove_rook_right(piece.color, move.origin)
        if isinstance(captured, Rook):
            self._remove_rook_right(captured.color, captured_square)

    def _remove_rook_right(self, color: Color, square: Position) -> None:
        row = 7 if color is Color.WHITE else 0
        if square == Position(row, 7):
            self.castling_rights.discard((color, "king"))
        elif square == Position(row, 0):
            self.castling_rights.discard((color, "queen"))

    def _commit(self, move: Move) -> MoveRecord:
        piece = self.board.piece_at(move.origin)
        assert piece is not None
        captured_square = move.destination
        captured = self.board.piece_at(captured_square)
        if isinstance(piece, Pawn) and move.destination == self.board.en_passant_target and captured is None:
            captured_square = Position(move.origin.row, move.destination.column)
            captured = self.board.piece_at(captured_square)
        record = MoveRecord(move, piece.color, piece.kind,
                            captured.kind if captured else None,
                            captured.color if captured else None, self.move_number)
        undo = self._apply(move)
        # _apply has already committed; retain captured history only after validation.
        if undo.captured is not None:
            self.captured_pieces.append(undo.captured)
        self.move_history.append(record)
        return record

    def _refresh_status(self) -> None:
        if self.legal_moves(self.current_player):
            self.status = GameStatus.IN_PROGRESS
        elif self.is_in_check(self.current_player):
            self.status = (GameStatus.BLACK_WON if self.current_player is Color.WHITE
                           else GameStatus.WHITE_WON)
        else:
            self.status = GameStatus.STALEMATE


def perft(game: Game, depth: int) -> int:
    """Count legal move paths for testing; depth zero is one leaf position."""
    if isinstance(depth, bool) or not isinstance(depth, int) or depth < 0:
        raise ChessError("Perft depth must be a nonnegative integer.")
    if depth == 0:
        return 1
    total = 0
    for move in game.legal_moves():
        undo = game._apply(move)
        game.current_player = game.current_player.opponent
        total += perft(game, depth - 1)
        game.current_player = game.current_player.opponent
        game._unapply(move, undo)
    return total
