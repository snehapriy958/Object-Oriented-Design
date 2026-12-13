"""Educational ATM simulation with stateful sessions and atomic in-memory transactions."""

from __future__ import annotations

import hashlib
import hmac
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Mapping, Optional
from uuid import uuid4


class ATMError(Exception):
    """Base exception for ATM domain failures."""


class InvalidStateTransition(ATMError):
    """The requested ATM operation is invalid in its current state."""


class AuthenticationError(ATMError):
    """Card or PIN authentication failed or the card is blocked."""


class AuthorizationError(ATMError):
    """The authenticated card is not authorized for the requested account."""


class ValidationError(ATMError):
    """A transaction input is invalid."""


class InsufficientFunds(ATMError):
    """The account does not contain enough funds."""


class CashUnavailable(ATMError):
    """ATM cash cannot satisfy the requested amount."""


class IdempotencyConflict(ATMError):
    """An idempotency key was reused for a different financial operation."""


class SimulatedFailure(ATMError):
    """A deterministic failure injected to exercise transaction rollback."""


class ATMStateName(Enum):
    IDLE = "idle"
    CARD_INSERTED = "card_inserted"
    AUTHENTICATED = "authenticated"
    TRANSACTION_PROCESSING = "transaction_processing"


class TransactionType(Enum):
    WITHDRAWAL = "withdrawal"
    DEPOSIT = "deposit"


class TransactionStatus(Enum):
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class FailurePoint(Enum):
    AFTER_ACCOUNT_UPDATE = "after_account_update"


@dataclass
class Account:
    """Synthetic account whose balance is held in whole INR units."""

    account_id: str
    _balance: int

    def __post_init__(self) -> None:
        if not self.account_id or not self.account_id.strip():
            raise ValidationError("Account ID cannot be empty.")
        if isinstance(self._balance, bool) or not isinstance(self._balance, int) or self._balance < 0:
            raise ValidationError("Account balance must be a non-negative integer amount.")

    @property
    def balance(self) -> int:
        """Use BankService.account_balance for synchronized reads."""
        return self._balance


@dataclass(frozen=True)
class Card:
    """Synthetic payment card storing a derived PIN verifier, not the PIN itself."""

    card_id: str
    account_id: str
    _pin_digest: bytes = field(repr=False)

    @classmethod
    def create(cls, card_id: str, account_id: str, pin: str) -> "Card":
        if not card_id or not card_id.strip() or not account_id or not account_id.strip():
            raise ValidationError("Card and account IDs cannot be empty.")
        if not isinstance(pin, str) or not pin.isdigit() or len(pin) != 4:
            raise ValidationError("Synthetic PIN must contain exactly four digits.")
        digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), card_id.encode(), 10_000)
        return cls(card_id.strip(), account_id.strip(), digest)

    def verifies(self, pin: str) -> bool:
        if not isinstance(pin, str) or not pin.isdigit() or len(pin) != 4:
            return False
        digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), self.card_id.encode(), 10_000)
        return hmac.compare_digest(digest, self._pin_digest)


class BankService:
    """In-memory account and card registry shared by separate ATM sessions."""

    def __init__(self) -> None:
        self._accounts: dict[str, Account] = {}
        self._cards: dict[str, Card] = {}
        self._lock = threading.RLock()

    def add_account(self, account: Account) -> None:
        with self._lock:
            if account.account_id in self._accounts:
                raise ValidationError(f"Account {account.account_id} already exists.")
            self._accounts[account.account_id] = account

    def add_card(self, card: Card) -> None:
        with self._lock:
            if card.card_id in self._cards:
                raise ValidationError(f"Card {card.card_id} already exists.")
            if card.account_id not in self._accounts:
                raise ValidationError(f"Unknown account {card.account_id}.")
            self._cards[card.card_id] = card

    def get_card(self, card_id: str) -> Card:
        with self._lock:
            try:
                return self._cards[card_id]
            except KeyError as error:
                raise AuthenticationError("Card is not recognized.") from error

    def account_balance(self, account_id: str) -> int:
        with self._lock:
            try:
                return self._accounts[account_id]._balance
            except KeyError as error:
                raise AuthorizationError("Unknown account.") from error


class AuthenticationService:
    """Thread-safe failed-attempt and block tracking for synthetic cards."""

    def __init__(self, max_attempts: int = 3) -> None:
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or max_attempts <= 0:
            raise ValueError("max_attempts must be a positive integer.")
        self.max_attempts = max_attempts
        self._failures: dict[str, int] = {}
        self._blocked: set[str] = set()
        self._lock = threading.RLock()

    def is_blocked(self, card_id: str) -> bool:
        with self._lock:
            return card_id in self._blocked

    def authenticate(self, card: Card, pin: str) -> tuple[bool, bool]:
        """Return (authenticated, became_blocked); never records the supplied PIN."""
        with self._lock:
            if card.card_id in self._blocked:
                raise AuthenticationError("Card is blocked.")
            if card.verifies(pin):
                self._failures.pop(card.card_id, None)
                return True, False
            count = self._failures.get(card.card_id, 0) + 1
            self._failures[card.card_id] = count
            if count >= self.max_attempts:
                self._blocked.add(card.card_id)
                return False, True
            return False, False


class DenominationHandler:
    """Chain node that enumerates bounded counts for one denomination."""

    def __init__(self, denomination: int, available: int,
                 next_handler: Optional["DenominationHandler"] = None) -> None:
        self.denomination = denomination
        self.available = available
        self.next_handler = next_handler

    def allocate(self, remaining: int, plan: dict[int, int]) -> Optional[dict[int, int]]:
        """Backtrack from the largest usable count; pass residual amount down the chain."""
        if self.next_handler is None:
            maximum = min(self.available, remaining // self.denomination)
            for count in range(maximum, -1, -1):
                if remaining - count * self.denomination == 0:
                    plan[self.denomination] = count
                    return dict(plan)
            return None
        maximum = min(self.available, remaining // self.denomination)
        for count in range(maximum, -1, -1):
            plan[self.denomination] = count
            result = self.next_handler.allocate(
                remaining - count * self.denomination, plan)
            if result is not None:
                return result
        plan.pop(self.denomination, None)
        return None


class CashDispenser:
    """Plans a bounded denomination allocation without mutating cash counts."""

    def plan(self, amount: int, inventory: Mapping[int, int]) -> Optional[dict[int, int]]:
        denominations = sorted(inventory, reverse=True)
        if not denominations:
            return {} if amount == 0 else None
        chain: Optional[DenominationHandler] = None
        for denomination in reversed(denominations):
            chain = DenominationHandler(denomination, inventory[denomination], chain)
        assert chain is not None
        return chain.allocate(amount, {})


class CashInventory:
    """ATM's dispensable notes plus separately held customer deposit cash."""

    def __init__(self, notes: Mapping[int, int]) -> None:
        self._validate_notes(notes)
        self._notes = dict(notes)
        self._lock = threading.RLock()

    @staticmethod
    def _validate_notes(notes: Mapping[int, int]) -> None:
        if not isinstance(notes, Mapping):
            raise ValidationError("Cash inventory must be a denomination-to-count mapping.")
        for denomination, count in notes.items():
            if (isinstance(denomination, bool) or not isinstance(denomination, int)
                    or denomination <= 0 or isinstance(count, bool)
                    or not isinstance(count, int) or count < 0):
                raise ValidationError("Denominations must be positive integers and counts non-negative.")

    def snapshot(self) -> dict[int, int]:
        with self._lock:
            return dict(self._notes)

    def valuation(self) -> int:
        with self._lock:
            return sum(denomination * count for denomination, count in self._notes.items())

    def plan(self, amount: int, dispenser: CashDispenser) -> Optional[dict[int, int]]:
        with self._lock:
            return dispenser.plan(amount, self._notes)


@dataclass
class Transaction:
    """Append-only audit record for one financial request."""

    transaction_id: str
    idempotency_key: str
    account_id: str
    card_id: str
    transaction_type: TransactionType
    amount: int
    status: TransactionStatus = TransactionStatus.PROCESSING
    failure_reason: Optional[str] = None
    denomination_plan: dict[int, int] = field(default_factory=dict)


class TransactionRepository:
    """Append-only in-memory transaction log, indexed by idempotency key."""

    def __init__(self) -> None:
        self._records: list[Transaction] = []
        self._by_key: dict[str, Transaction] = {}
        self._lock = threading.RLock()

    def by_key(self, key: str) -> Optional[Transaction]:
        with self._lock:
            return self._by_key.get(key)

    def append_once(self, transaction: Transaction) -> None:
        with self._lock:
            if transaction.idempotency_key in self._by_key:
                raise IdempotencyConflict("Transaction key already exists.")
            self._records.append(transaction)
            self._by_key[transaction.idempotency_key] = transaction

    @property
    def history(self) -> tuple[Transaction, ...]:
        with self._lock:
            return tuple(self._records)


class TransactionCoordinator:
    """Serializes simulated financial commits and compensates injected failures."""

    def __init__(self, bank: BankService, inventory: CashInventory,
                 dispenser: Optional[CashDispenser] = None,
                 repository: Optional[TransactionRepository] = None) -> None:
        self.bank = bank
        self.inventory = inventory
        self.dispenser = dispenser or CashDispenser()
        self.repository = repository or TransactionRepository()
        self._deposit_box_value = 0
        self._lock = threading.RLock()

    @property
    def deposit_box_value(self) -> int:
        with self._lock:
            return self._deposit_box_value

    def transact(self, card: Card, transaction_type: TransactionType, amount: int,
                 idempotency_key: str,
                 failure_point: Optional[FailurePoint] = None) -> Transaction:
        self._validate_amount(amount)
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise ValidationError("Idempotency key cannot be empty.")
        key = idempotency_key.strip()
        signature = (card.card_id, card.account_id, transaction_type, amount)
        # Global coordinator -> bank registry/balance -> cash inventory -> repository.
        # No lower-level component calls back into the coordinator.
        with self._lock:
            previous = self.repository.by_key(key)
            if previous is not None:
                if (previous.card_id, previous.account_id, previous.transaction_type,
                        previous.amount) != signature:
                    raise IdempotencyConflict("Idempotency key belongs to a different operation.")
                return previous
            tx = Transaction(str(uuid4()), key, card.account_id, card.card_id,
                             transaction_type, amount)
            with self.bank._lock:
                account = self.bank._accounts.get(card.account_id)
                if account is None:
                    raise AuthorizationError("Card does not own a registered account.")
                registered = self.bank._cards.get(card.card_id)
                if registered != card or registered.account_id != account.account_id:
                    raise AuthorizationError("Card/account ownership could not be verified.")
                with self.inventory._lock:
                    account_before = account._balance
                    notes_before = dict(self.inventory._notes)
                    deposit_before = self._deposit_box_value
                    unexpected_error: Optional[Exception] = None
                    try:
                        if transaction_type is TransactionType.WITHDRAWAL:
                            if account._balance < amount:
                                raise InsufficientFunds("Insufficient account balance.")
                            plan = self.dispenser.plan(amount, self.inventory._notes)
                            if plan is None:
                                raise CashUnavailable("ATM has no bounded note allocation for this amount.")
                            tx.denomination_plan = {d: n for d, n in plan.items() if n}
                            account._balance -= amount
                            if failure_point is FailurePoint.AFTER_ACCOUNT_UPDATE:
                                raise SimulatedFailure("Injected failure after account debit.")
                            for denomination, count in plan.items():
                                if count > self.inventory._notes.get(denomination, 0):
                                    raise CashUnavailable("Inventory changed before dispense.")
                            for denomination, count in plan.items():
                                self.inventory._notes[denomination] -= count
                        elif transaction_type is TransactionType.DEPOSIT:
                            account._balance += amount
                            if failure_point is FailurePoint.AFTER_ACCOUNT_UPDATE:
                                raise SimulatedFailure("Injected failure after account credit.")
                            # Deposited notes are accepted to a separate escrow/deposit ledger;
                            # they do not become dispensable ATM notes in this simulation.
                            self._deposit_box_value += amount
                        else:
                            raise ValidationError("Unsupported transaction type.")
                        tx.status = TransactionStatus.COMPLETED
                    except Exception as error:
                        account._balance = account_before
                        self.inventory._notes.clear()
                        self.inventory._notes.update(notes_before)
                        self._deposit_box_value = deposit_before
                        tx.status = TransactionStatus.FAILED
                        tx.failure_reason = type(error).__name__
                        if not isinstance(error, (InsufficientFunds, CashUnavailable,
                                                  SimulatedFailure, ValidationError)):
                            unexpected_error = error
                    # Publish a final immutable-in-practice outcome once the simulated
                    # commit or compensation is complete; history never exposes PROCESSING.
                    self.repository.append_once(tx)
                    if unexpected_error is not None:
                        raise unexpected_error
                    return tx

    @staticmethod
    def _validate_amount(amount: int) -> None:
        if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
            raise ValidationError("Amount must be a positive whole INR integer.")


class ATMState(ABC):
    """State-specific ATM interface; invalid operations fail by default."""

    name: ATMStateName

    def insert_card(self, atm: "ATM", card_id: str) -> None:
        raise InvalidStateTransition("A card can only be inserted while the ATM is idle.")

    def authenticate(self, atm: "ATM", pin: str) -> bool:
        raise InvalidStateTransition("PIN authentication requires an inserted card.")

    def balance(self, atm: "ATM") -> int:
        raise InvalidStateTransition("Balance inquiry requires authentication.")

    def withdraw(self, atm: "ATM", amount: int, key: str,
                 failure: Optional[FailurePoint]) -> Transaction:
        raise InvalidStateTransition("Withdrawal requires authentication.")

    def deposit(self, atm: "ATM", amount: int, key: str,
                failure: Optional[FailurePoint]) -> Transaction:
        raise InvalidStateTransition("Deposit requires authentication.")

    def cancel(self, atm: "ATM") -> None:
        raise InvalidStateTransition("There is no cancellable ATM session.")

    def eject_card(self, atm: "ATM") -> Optional[Card]:
        raise InvalidStateTransition("There is no card to eject.")


class IdleState(ATMState):
    name = ATMStateName.IDLE

    def insert_card(self, atm: "ATM", card_id: str) -> None:
        atm._insert_card(card_id)


class CardInsertedState(ATMState):
    name = ATMStateName.CARD_INSERTED

    def authenticate(self, atm: "ATM", pin: str) -> bool:
        return atm._authenticate(pin)

    def cancel(self, atm: "ATM") -> None:
        atm._end_session()

    def eject_card(self, atm: "ATM") -> Optional[Card]:
        return atm._end_session()


class AuthenticatedState(ATMState):
    name = ATMStateName.AUTHENTICATED

    def balance(self, atm: "ATM") -> int:
        assert atm._card is not None
        return atm.bank.account_balance(atm._card.account_id)

    def withdraw(self, atm: "ATM", amount: int, key: str,
                 failure: Optional[FailurePoint]) -> Transaction:
        return atm._process(TransactionType.WITHDRAWAL, amount, key, failure)

    def deposit(self, atm: "ATM", amount: int, key: str,
                failure: Optional[FailurePoint]) -> Transaction:
        return atm._process(TransactionType.DEPOSIT, amount, key, failure)

    def cancel(self, atm: "ATM") -> None:
        atm._end_session()

    def eject_card(self, atm: "ATM") -> Optional[Card]:
        return atm._end_session()


class TransactionProcessingState(ATMState):
    name = ATMStateName.TRANSACTION_PROCESSING

    def balance(self, atm: "ATM") -> int:
        raise InvalidStateTransition("Balance inquiry is unavailable during processing.")

    def withdraw(self, atm: "ATM", amount: int, key: str,
                 failure: Optional[FailurePoint]) -> Transaction:
        raise InvalidStateTransition("Another transaction is already processing.")

    def deposit(self, atm: "ATM", amount: int, key: str,
                failure: Optional[FailurePoint]) -> Transaction:
        raise InvalidStateTransition("Another transaction is already processing.")

    def cancel(self, atm: "ATM") -> None:
        raise InvalidStateTransition("A synchronous committed transaction cannot be cancelled mid-flight.")

    def eject_card(self, atm: "ATM") -> Optional[Card]:
        raise InvalidStateTransition("Card cannot be ejected while a transaction is processing.")


class ATM:
    """One ATM terminal/session; bank, inventory and coordinator may be shared."""

    def __init__(self, bank: BankService, authentication: AuthenticationService,
                 coordinator: TransactionCoordinator) -> None:
        self.bank = bank
        self.authentication = authentication
        self.coordinator = coordinator
        self._card: Optional[Card] = None
        self._state: ATMState = IdleState()
        self._lock = threading.RLock()

    @property
    def state(self) -> ATMStateName:
        with self._lock:
            return self._state.name

    @property
    def inserted_card_id(self) -> Optional[str]:
        with self._lock:
            return self._card.card_id if self._card else None

    def insert_card(self, card_id: str) -> None:
        with self._lock:
            self._state.insert_card(self, card_id)

    def authenticate(self, pin: str) -> bool:
        with self._lock:
            return self._state.authenticate(self, pin)

    def balance_inquiry(self) -> int:
        with self._lock:
            return self._state.balance(self)

    def withdraw(self, amount: int, idempotency_key: str,
                 failure_point: Optional[FailurePoint] = None) -> Transaction:
        with self._lock:
            return self._state.withdraw(self, amount, idempotency_key, failure_point)

    def deposit(self, amount: int, idempotency_key: str,
                failure_point: Optional[FailurePoint] = None) -> Transaction:
        with self._lock:
            return self._state.deposit(self, amount, idempotency_key, failure_point)

    def cancel_transaction(self) -> None:
        with self._lock:
            self._state.cancel(self)

    def eject_card(self) -> Optional[Card]:
        with self._lock:
            return self._state.eject_card(self)

    def _insert_card(self, card_id: str) -> None:
        if self.authentication.is_blocked(card_id):
            raise AuthenticationError("Card is blocked.")
        card = self.bank.get_card(card_id)
        self._card = card
        self._state = CardInsertedState()

    def _authenticate(self, pin: str) -> bool:
        assert self._card is not None
        success, blocked_now = self.authentication.authenticate(self._card, pin)
        if success:
            self._state = AuthenticatedState()
        elif blocked_now:
            self._end_session()
        return success

    def _process(self, kind: TransactionType, amount: int, key: str,
                 failure: Optional[FailurePoint]) -> Transaction:
        assert self._card is not None
        card = self._card
        self._state = TransactionProcessingState()
        try:
            return self.coordinator.transact(card, kind, amount, key, failure)
        finally:
            if self._card is card:
                self._state = AuthenticatedState()

    def _end_session(self) -> Optional[Card]:
        card = self._card
        self._card = None
        self._state = IdleState()
        return card

