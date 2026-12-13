"""Run a deterministic library borrowing, reservation and return example."""

from datetime import date, timedelta

from library import Book, Library


def main() -> None:
    library = Library()
    book = Book("978-0132350884", "Clean Code", "Robert C. Martin")
    library.add_book(book, ["CC-001"])
    library.register_member("M-001", "Asha")
    library.register_member("M-002", "Ravi")

    borrowed_at = date(2026, 1, 1)
    loan = library.borrow_book("M-001", book.isbn, borrowed_at=borrowed_at)
    reservation = library.reserve_book("M-002", book.isbn, reserved_at=borrowed_at)
    print(f"Borrowed copy {loan.copy_id}; due {loan.due_date.isoformat()}")
    print(f"Reservation status: {reservation.status.value}")

    fine = library.return_book("M-001", loan.copy_id,
                               returned_at=loan.due_date + timedelta(days=2))
    print(f"Return fine: INR {fine}")
    print(f"Reserved copy ready for {reservation.member_id}: {reservation.copy_id}")
    print(f"Availability: {library.availability(book.isbn)}")


if __name__ == "__main__":
    main()
