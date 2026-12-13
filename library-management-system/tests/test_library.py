"""Deterministic unit tests for the library management domain."""

import unittest
from datetime import date, timedelta

from library import (
    Book, BookItem, BookUnavailableError, BorrowingLimitError, CopyStatus,
    DuplicateEntityError, EntityNotFoundError, Library, LibraryError,
    ReservationError, ReservationStatus,
)


TODAY = date(2026, 3, 1)
TITLE = Book("978-0-TEST-001", "Designing Systems", "A. Author")


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.library = Library()
        self.library.add_book(TITLE, ["COPY-1", "COPY-2", "COPY-3", "COPY-4"])
        for member_id in ("M1", "M2", "M3", "M4", "M5"):
            self.library.register_member(member_id, f"Member {member_id}")

    def test_member_registration_and_duplicate_rejection(self):
        member = self.library.register_member("M6", "New Member")
        self.assertEqual(member.name, "New Member")
        with self.assertRaises(DuplicateEntityError):
            self.library.register_member("M6", "Duplicate")

    def test_multiple_copies_and_unique_copy_ids(self):
        added = self.library.add_book(TITLE, ["COPY-5", "COPY-6"])
        self.assertEqual(len(added), 2)
        self.assertEqual(self.library.availability(TITLE.isbn)["total"], 6)
        with self.assertRaises(DuplicateEntityError):
            self.library.add_book(TITLE, ["COPY-5"])

    def test_book_and_member_input_validation(self):
        with self.assertRaises(ValueError):
            Book(" ", "Title", "Author")
        with self.assertRaises(ValueError):
            BookItem(" ", TITLE)
        with self.assertRaises(ValueError):
            Library(borrowing_limit=0)

    def test_successful_borrow_and_due_date(self):
        loan = self.library.borrow_book("M1", TITLE.isbn, borrowed_at=TODAY)
        self.assertEqual(loan.borrowed_at, TODAY)
        self.assertEqual(loan.due_date, TODAY + timedelta(days=14))
        self.assertEqual(self.library.availability(TITLE.isbn)["on_loan"], 1)

    def test_borrowing_limit_enforcement(self):
        limited = Library(borrowing_limit=3)
        for index in range(4):
            book = Book(f"ISBN-{index}", f"Title {index}", "Author")
            limited.add_book(book, [f"COPY-{index}"])
        limited.register_member("M", "Member")
        for index in range(3):
            limited.borrow_book("M", f"ISBN-{index}", borrowed_at=TODAY)
        with self.assertRaises(BorrowingLimitError):
            limited.borrow_book("M", "ISBN-3", borrowed_at=TODAY)

    def test_unavailable_and_unknown_book_or_member(self):
        no_copies = Library()
        no_copies.add_book(TITLE, ["ONLY"])
        no_copies.register_member("M1", "Member")
        no_copies.borrow_book("M1", TITLE.isbn, borrowed_at=TODAY)
        no_copies.register_member("M2", "Member two")
        with self.assertRaises(BookUnavailableError):
            no_copies.borrow_book("M2", TITLE.isbn, borrowed_at=TODAY)
        with self.assertRaises(EntityNotFoundError):
            self.library.borrow_book("UNKNOWN", TITLE.isbn, borrowed_at=TODAY)
        with self.assertRaises(EntityNotFoundError):
            self.library.borrow_book("M1", "missing", borrowed_at=TODAY)

    def test_successful_return_and_availability(self):
        loan = self.library.borrow_book("M1", TITLE.isbn, borrowed_at=TODAY)
        self.assertEqual(self.library.return_book("M1", loan.copy_id, loan.due_date), 0)
        self.assertEqual(self.library.availability(TITLE.isbn)["available"], 4)
        self.assertIs(self.library._items[loan.copy_id].status, CopyStatus.AVAILABLE)

    def test_member_cannot_return_another_members_copy(self):
        loan = self.library.borrow_book("M1", TITLE.isbn, borrowed_at=TODAY)
        with self.assertRaises(LibraryError):
            self.library.return_book("M2", loan.copy_id, TODAY)
        self.assertIs(self.library._items[loan.copy_id].status, CopyStatus.ON_LOAN)

    def test_invalid_copy_and_duplicate_return(self):
        with self.assertRaises(EntityNotFoundError):
            self.library.return_book("M1", "missing", TODAY)
        loan = self.library.borrow_book("M1", TITLE.isbn, borrowed_at=TODAY)
        self.library.return_book("M1", loan.copy_id, TODAY)
        with self.assertRaises(LibraryError):
            self.library.return_book("M1", loan.copy_id, TODAY)

    def test_on_time_and_overdue_fines(self):
        on_time = self.library.borrow_book("M1", TITLE.isbn, borrowed_at=TODAY)
        self.assertEqual(self.library.return_book("M1", on_time.copy_id,
                                                  on_time.due_date), 0)
        overdue = self.library.borrow_book("M2", TITLE.isbn, borrowed_at=TODAY)
        return_date = overdue.due_date + timedelta(days=4)
        self.assertEqual(self.library.return_book("M2", overdue.copy_id, return_date), 20)
        self.assertEqual(overdue.calculate_fine(), 20)

    def test_active_fine_calculation_is_dynamic(self):
        loan = self.library.borrow_book("M1", TITLE.isbn, borrowed_at=TODAY)
        self.assertEqual(loan.calculate_fine(as_of=loan.due_date + timedelta(days=1)), 5)
        self.assertEqual(loan.calculate_fine(as_of=loan.due_date + timedelta(days=3)), 15)

    def test_return_date_cannot_precede_borrow_date(self):
        loan = self.library.borrow_book("M1", TITLE.isbn, borrowed_at=TODAY)
        with self.assertRaises(ValueError):
            self.library.return_book("M1", loan.copy_id, TODAY - timedelta(days=1))

    def test_reservation_creation_duplicate_prevention_and_ready_hold(self):
        for member_id in ("M1", "M2", "M3", "M4"):
            self.library.borrow_book(member_id, TITLE.isbn, borrowed_at=TODAY)
        reservation = self.library.reserve_book("M5", TITLE.isbn, reserved_at=TODAY)
        self.assertIs(reservation.status, ReservationStatus.WAITING)
        with self.assertRaises(ReservationError):
            self.library.reserve_book("M5", TITLE.isbn, reserved_at=TODAY)
        self.library.return_book("M1", "COPY-1", TODAY)
        self.assertIs(reservation.status, ReservationStatus.READY)
        self.assertEqual(self.library.availability(TITLE.isbn)["reserved"], 1)

    def test_fifo_reservation_processing_and_priority(self):
        for member_id, copy_id in zip(("M1", "M2", "M3", "M4"),
                                      ("COPY-1", "COPY-2", "COPY-3", "COPY-4")):
            self.library.borrow_book(member_id, TITLE.isbn, borrowed_at=TODAY)
        first = self.library.reserve_book("M5", TITLE.isbn, reserved_at=TODAY)
        # A fifth registered member joins behind M5.
        self.library.register_member("M6", "Member M6")
        second = self.library.reserve_book("M6", TITLE.isbn, reserved_at=TODAY)
        self.library.return_book("M1", "COPY-1", TODAY)
        self.library.return_book("M2", "COPY-2", TODAY)
        self.assertIs(first.status, ReservationStatus.READY)
        self.assertEqual(first.copy_id, "COPY-1")
        self.assertIs(second.status, ReservationStatus.READY)
        self.assertEqual(second.copy_id, "COPY-2")
        with self.assertRaises(BookUnavailableError):
            self.library.borrow_book("M1", TITLE.isbn, borrowed_at=TODAY)
        first_loan = self.library.borrow_book("M5", TITLE.isbn, borrowed_at=TODAY)
        second_loan = self.library.borrow_book("M6", TITLE.isbn, borrowed_at=TODAY)
        self.assertEqual((first_loan.copy_id, second_loan.copy_id), ("COPY-1", "COPY-2"))
        self.assertIs(first.status, ReservationStatus.FULFILLED)
        self.assertIs(second.status, ReservationStatus.FULFILLED)

    def test_reservation_for_available_copy_is_not_bypassed(self):
        reservation = self.library.reserve_book("M1", TITLE.isbn, reserved_at=TODAY)
        self.assertIs(reservation.status, ReservationStatus.READY)
        with self.assertRaises(BookUnavailableError):
            self.library.borrow_book("M2", TITLE.isbn, borrowed_at=TODAY)
        loan = self.library.borrow_book("M1", TITLE.isbn, borrowed_at=TODAY)
        self.assertEqual(loan.copy_id, reservation.copy_id or "COPY-1")

    def test_cancel_reservation_releases_hold_and_advances_queue(self):
        for member_id in ("M1", "M2", "M3", "M4"):
            self.library.borrow_book(member_id, TITLE.isbn, borrowed_at=TODAY)
        first = self.library.reserve_book("M5", TITLE.isbn, reserved_at=TODAY)
        self.library.register_member("M6", "Member M6")
        second = self.library.reserve_book("M6", TITLE.isbn, reserved_at=TODAY)
        self.library.return_book("M1", "COPY-1", TODAY)
        self.library.cancel_reservation("M5", first.reservation_id)
        self.assertIs(first.status, ReservationStatus.CANCELLED)
        self.assertIs(second.status, ReservationStatus.READY)
        self.assertEqual(second.copy_id, "COPY-1")


if __name__ == "__main__":
    unittest.main()
