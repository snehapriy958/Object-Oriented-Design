"""In-memory library circulation with copy-level loans and FIFO reservations."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import Enum
from typing import Deque, Dict, Iterable, Optional
from uuid import uuid4


class LibraryError(Exception):
    """Base class for expected library domain errors."""


class DuplicateEntityError(LibraryError):
    """Raised when an identifier is already registered."""


class EntityNotFoundError(LibraryError):
    """Raised when a requested member or title does not exist."""


class BookUnavailableError(LibraryError):
    """Raised when no copy can be borrowed by the requesting member."""


class BorrowingLimitError(LibraryError):
    """Raised when a member has reached the active loan limit."""


class ReservationError(LibraryError):
    """Raised for an invalid reservation operation."""


@dataclass(frozen=True)
class Book:
    """Bibliographic title data shared by all physical copies."""

    isbn: str
    title: str
    author: str

    def __post_init__(self) -> None:
        for name in ("isbn", "title", "author"):
            value = getattr(self, name)
            if not value or not value.strip():
                raise ValueError(f"{name.replace('_', ' ').title()} cannot be empty.")
        object.__setattr__(self, "isbn", self.isbn.strip())
        object.__setattr__(self, "title", self.title.strip())
        object.__setattr__(self, "author", self.author.strip())


class CopyStatus(Enum):
    AVAILABLE = "available"
    ON_LOAN = "on_loan"


@dataclass
class BookItem:
    """One uniquely identified physical copy of a bibliographic title."""

    copy_id: str
    book: Book
    _status: CopyStatus = field(default=CopyStatus.AVAILABLE, init=False, repr=False)
    _reserved_for: Optional[str] = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        if not self.copy_id or not self.copy_id.strip():
            raise ValueError("Copy ID cannot be empty.")
        self.copy_id = self.copy_id.strip()

    @property
    def status(self) -> CopyStatus:
        return self._status

    @property
    def reserved_for(self) -> Optional[str]:
        return self._reserved_for

    @property
    def is_available(self) -> bool:
        return self._status is CopyStatus.AVAILABLE and self._reserved_for is None

    def _check_out(self, member_id: str) -> None:
        if self._status is not CopyStatus.AVAILABLE:
            raise BookUnavailableError(f"Copy {self.copy_id} is already on loan.")
        if self._reserved_for not in (None, member_id):
            raise BookUnavailableError(f"Copy {self.copy_id} is reserved for another member.")
        self._status = CopyStatus.ON_LOAN
        self._reserved_for = None

    def _check_in(self) -> None:
        if self._status is not CopyStatus.ON_LOAN:
            raise LibraryError(f"Copy {self.copy_id} is not currently on loan.")
        self._status = CopyStatus.AVAILABLE

    def _reserve_for(self, member_id: str) -> None:
        if self._status is not CopyStatus.AVAILABLE or self._reserved_for is not None:
            raise BookUnavailableError(f"Copy {self.copy_id} cannot be reserved now.")
        self._reserved_for = member_id


@dataclass
class Member:
    """Registered library member with a private set of active loan IDs."""

    member_id: str
    name: str
    _active_loan_ids: set[str] = field(default_factory=set, init=False, repr=False)

    def __post_init__(self) -> None:
        if not self.member_id or not self.member_id.strip():
            raise ValueError("Member ID cannot be empty.")
        if not self.name or not self.name.strip():
            raise ValueError("Member name cannot be empty.")
        self.member_id = self.member_id.strip()
        self.name = self.name.strip()

    @property
    def active_loan_count(self) -> int:
        return len(self._active_loan_ids)


@dataclass
class Loan:
    """One active or completed loan for one physical copy."""

    loan_id: str
    member_id: str
    copy_id: str
    borrowed_at: date
    due_date: date
    returned_at: Optional[date] = None
    fine_paid: int = 0

    def calculate_fine(self, as_of: Optional[date] = None, daily_rate: int = 5) -> int:
        """Calculate current overdue fine in INR, without mutating the loan."""
        if daily_rate < 0:
            raise ValueError("Daily fine rate cannot be negative.")
        effective_date = self.returned_at or as_of or date.today()
        overdue_days = max(0, (effective_date - self.due_date).days)
        return overdue_days * daily_rate


class ReservationStatus(Enum):
    WAITING = "waiting"
    READY = "ready"
    FULFILLED = "fulfilled"
    CANCELLED = "cancelled"


@dataclass
class Reservation:
    """A member's position in the FIFO queue for one ISBN."""

    reservation_id: str
    member_id: str
    isbn: str
    created_at: date
    status: ReservationStatus = ReservationStatus.WAITING
    copy_id: Optional[str] = None


class Library:
    """Coordinates catalog, physical inventory, members and circulation."""

    def __init__(self, borrowing_limit: int = 3, loan_period_days: int = 14,
                 daily_fine: int = 5) -> None:
        if borrowing_limit <= 0:
            raise ValueError("Borrowing limit must be positive.")
        if loan_period_days <= 0:
            raise ValueError("Loan period must be positive.")
        if daily_fine < 0:
            raise ValueError("Daily fine cannot be negative.")
        self.borrowing_limit = borrowing_limit
        self.loan_period_days = loan_period_days
        self.daily_fine = daily_fine
        self._books: Dict[str, Book] = {}
        self._items: Dict[str, BookItem] = {}
        self._items_by_isbn: Dict[str, list[str]] = {}
        self._members: Dict[str, Member] = {}
        self._loans: Dict[str, Loan] = {}
        self._active_loans_by_member: Dict[str, set[str]] = {}
        self._reservations: Dict[str, Reservation] = {}
        self._reservation_queues: Dict[str, Deque[str]] = {}
        self._member_reservations: Dict[str, set[str]] = {}

    def add_book(self, book: Book, copy_ids: Iterable[str]) -> list[BookItem]:
        """Add a title and one or more unique physical copies to the catalog."""
        ids = [copy_id.strip() for copy_id in copy_ids]
        if not ids:
            raise ValueError("At least one physical copy is required.")
        if any(not copy_id for copy_id in ids):
            raise ValueError("Copy IDs cannot be empty.")
        if len(ids) != len(set(ids)) or any(copy_id in self._items for copy_id in ids):
            raise DuplicateEntityError("Copy IDs must be unique in the library.")
        existing = self._books.get(book.isbn)
        if existing is not None and existing != book:
            raise DuplicateEntityError("ISBN already exists with different book metadata.")
        self._books.setdefault(book.isbn, book)
        self._items_by_isbn.setdefault(book.isbn, [])
        added: list[BookItem] = []
        for copy_id in ids:
            item = BookItem(copy_id, self._books[book.isbn])
            self._items[copy_id] = item
            self._items_by_isbn[book.isbn].append(copy_id)
            added.append(item)
        self._assign_available_copies(book.isbn)
        return added

    def register_member(self, member_id: str, name: str) -> Member:
        """Register a member by unique ID."""
        member = Member(member_id, name)
        if member.member_id in self._members:
            raise DuplicateEntityError(f"Member {member.member_id} is already registered.")
        self._members[member.member_id] = member
        self._active_loans_by_member[member.member_id] = set()
        self._member_reservations[member.member_id] = set()
        return member

    def borrow_book(self, member_id: str, isbn: str,
                    borrowed_at: Optional[date] = None) -> Loan:
        """Borrow a copy, honoring any FIFO reservation already in the queue."""
        member = self._get_member(member_id)
        book = self._get_book(isbn)
        isbn = book.isbn
        active_ids = self._active_loans_by_member[member.member_id]
        if len(active_ids) >= self.borrowing_limit:
            raise BorrowingLimitError(f"Member {member.member_id} reached the borrowing limit.")
        if any(self._loans[loan_id].copy_id in self._items_by_isbn[isbn]
               for loan_id in active_ids):
            raise LibraryError("A member cannot borrow another copy of the same ISBN.")

        reservation = self._ready_reservation_for(isbn, member.member_id)
        if reservation is not None:
            item = self._items[reservation.copy_id]  # type: ignore[index]
        else:
            if any(self._reservations[rid].status in
                   (ReservationStatus.WAITING, ReservationStatus.READY)
                   for rid in self._reservation_queues.get(isbn, ())):
                raise BookUnavailableError("A reservation queue has priority for this title.")
            item = next((self._items[cid] for cid in self._items_by_isbn[isbn]
                         if self._items[cid].is_available), None)
        if item is None:
            raise BookUnavailableError(f"No unreserved copy of ISBN {isbn} is available.")

        start = borrowed_at or date.today()
        item._check_out(member.member_id)
        loan = Loan(str(uuid4()), member.member_id, item.copy_id,
                    start, start + timedelta(days=self.loan_period_days))
        self._loans[loan.loan_id] = loan
        active_ids.add(loan.loan_id)
        member._active_loan_ids.add(loan.loan_id)
        if reservation is not None:
            reservation.status = ReservationStatus.FULFILLED
            reservation.copy_id = None
            self._member_reservations[member.member_id].discard(reservation.reservation_id)
            self._discard_reservation_from_queue(isbn, reservation.reservation_id)
        return loan

    def return_book(self, member_id: str, copy_id: str,
                    returned_at: Optional[date] = None) -> int:
        """Return a copy borrowed by this member and return its final fine."""
        member = self._get_member(member_id)
        item = self._items.get(copy_id.strip())
        if item is None:
            raise EntityNotFoundError(f"Copy {copy_id} does not exist.")
        loan = next((self._loans[loan_id] for loan_id in
                     self._active_loans_by_member[member.member_id]
                     if self._loans[loan_id].copy_id == copy_id), None)
        if loan is None:
            raise LibraryError("Member does not have this copy on loan.")
        effective_date = returned_at or date.today()
        if effective_date < loan.borrowed_at:
            raise ValueError("Return date cannot precede borrow date.")
        loan.returned_at = effective_date
        fine = loan.calculate_fine(daily_rate=self.daily_fine)
        loan.fine_paid = fine
        item._check_in()
        self._active_loans_by_member[member.member_id].remove(loan.loan_id)
        member._active_loan_ids.remove(loan.loan_id)
        self._assign_available_copies(item.book.isbn)
        return fine

    def reserve_book(self, member_id: str, isbn: str,
                     reserved_at: Optional[date] = None) -> Reservation:
        """Join the FIFO queue for a title, unless already queued by this member."""
        member = self._get_member(member_id)
        isbn = self._get_book(isbn).isbn
        if self._has_active_reservation(member.member_id, isbn):
            raise ReservationError("Member already has an active reservation for this title.")
        reservation = Reservation(str(uuid4()), member.member_id, isbn,
                                   reserved_at or date.today())
        self._reservations[reservation.reservation_id] = reservation
        self._reservation_queues.setdefault(isbn, deque()).append(reservation.reservation_id)
        self._member_reservations[member.member_id].add(reservation.reservation_id)
        self._assign_available_copies(isbn)
        return reservation

    def cancel_reservation(self, member_id: str, reservation_id: str) -> None:
        """Cancel an active reservation owned by a member, then advance the queue."""
        member = self._get_member(member_id)
        reservation = self._reservations.get(reservation_id)
        if reservation is None or reservation.member_id != member.member_id:
            raise ReservationError("Reservation does not exist for this member.")
        if reservation.status not in (ReservationStatus.WAITING, ReservationStatus.READY):
            raise ReservationError("Only active reservations can be cancelled.")
        isbn = reservation.isbn
        if reservation.status is ReservationStatus.READY and reservation.copy_id:
            self._items[reservation.copy_id]._reserved_for = None
        reservation.status = ReservationStatus.CANCELLED
        reservation.copy_id = None
        self._member_reservations[member.member_id].discard(reservation_id)
        self._discard_reservation_from_queue(isbn, reservation_id)
        self._assign_available_copies(isbn)

    def availability(self, isbn: str) -> dict[str, int]:
        """Return total, on-loan, available and reserved copy counts for an ISBN."""
        self._get_book(isbn)
        items = [self._items[cid] for cid in self._items_by_isbn[isbn]]
        return {
            "total": len(items),
            "on_loan": sum(item.status is CopyStatus.ON_LOAN for item in items),
            "available": sum(item.is_available for item in items),
            "reserved": sum(item.status is CopyStatus.AVAILABLE and
                             item.reserved_for is not None for item in items),
        }

    def list_reservations(self, isbn: str) -> list[Reservation]:
        """Return active reservations in FIFO order, including ready holds."""
        self._get_book(isbn)
        return [self._reservations[rid] for rid in self._reservation_queues.get(isbn, ())
                if self._reservations[rid].status in
                (ReservationStatus.WAITING, ReservationStatus.READY)]

    def _assign_available_copies(self, isbn: str) -> None:
        queue = self._reservation_queues.get(isbn)
        if queue is None:
            return
        while True:
            reservation = next((self._reservations[rid] for rid in queue
                                if self._reservations[rid].status is ReservationStatus.WAITING), None)
            item = next((self._items[cid] for cid in self._items_by_isbn[isbn]
                         if self._items[cid].is_available), None)
            if reservation is None or item is None:
                return
            item._reserve_for(reservation.member_id)
            reservation.status = ReservationStatus.READY
            reservation.copy_id = item.copy_id

    def _ready_reservation_for(self, isbn: str, member_id: str) -> Optional[Reservation]:
        return next((self._reservations[rid] for rid in self._reservation_queues.get(isbn, ())
                     if self._reservations[rid].member_id == member_id and
                     self._reservations[rid].status is ReservationStatus.READY), None)

    def _has_active_reservation(self, member_id: str, isbn: str) -> bool:
        return any(self._reservations[rid].isbn == isbn and
                   self._reservations[rid].status in
                   (ReservationStatus.WAITING, ReservationStatus.READY)
                   for rid in self._member_reservations[member_id])

    def _discard_reservation_from_queue(self, isbn: str, reservation_id: str) -> None:
        queue = self._reservation_queues[isbn]
        self._reservation_queues[isbn] = deque(rid for rid in queue if rid != reservation_id)

    def _get_member(self, member_id: str) -> Member:
        try:
            return self._members[member_id.strip()]
        except KeyError as error:
            raise EntityNotFoundError(f"Member {member_id} is not registered.") from error

    def _get_book(self, isbn: str) -> Book:
        try:
            return self._books[isbn.strip()]
        except KeyError as error:
            raise EntityNotFoundError(f"ISBN {isbn} is not in the catalog.") from error
