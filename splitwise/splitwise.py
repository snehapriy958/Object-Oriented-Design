"""Thread-safe educational expense sharing, settlement and debt simplification."""

from __future__ import annotations

import heapq
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_FLOOR
from enum import Enum
from typing import Mapping, Optional, Sequence
from uuid import uuid4


class SplitwiseError(Exception):
    """Base class for expense-sharing domain failures."""


class ValidationError(SplitwiseError):
    """Input or domain invariant is invalid."""


class NotFoundError(SplitwiseError):
    """A requested user or group does not exist."""


class IdempotencyConflict(SplitwiseError):
    """An idempotency key was reused for a different operation."""


class FinancialOperationFailed(SplitwiseError):
    """A financial operation failed after starting its atomic update."""

    def __init__(self, record: "Transaction") -> None:
        self.record = record
        super().__init__(f"{record.operation.value} failed: {record.failure_reason}")


class FailurePoint(Enum):
    AFTER_BALANCE_UPDATE = "after_balance_update"


class SplitType(Enum):
    EQUAL = "equal"
    EXACT = "exact"
    PERCENTAGE = "percentage"
    SHARES = "shares"


class TransactionStatus(Enum):
    COMPLETED = "completed"
    FAILED = "failed"


class OperationType(Enum):
    EXPENSE = "expense"
    SETTLEMENT = "settlement"


@dataclass(frozen=True)
class User:
    """Registered participant identified by a stable user ID."""

    user_id: str
    name: str

    def __post_init__(self) -> None:
        if not isinstance(self.user_id, str) or not self.user_id.strip():
            raise ValidationError("User ID cannot be empty.")
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValidationError("User name cannot be empty.")


@dataclass
class Group:
    """Named group with a mutable member set controlled by GroupService."""

    group_id: str
    name: str
    _member_ids: set[str]

    @property
    def member_ids(self) -> frozenset[str]:
        return frozenset(self._member_ids)


class UserRepository:
    """In-memory user registry. Mutations are guarded by the shared domain lock."""

    def __init__(self, lock: Optional[threading.RLock] = None) -> None:
        self._users: dict[str, User] = {}
        self._lock = lock or threading.RLock()

    def add(self, user: User) -> None:
        with self._lock:
            if user.user_id in self._users:
                raise ValidationError(f"User {user.user_id} already exists.")
            self._users[user.user_id] = user

    def get(self, user_id: str) -> User:
        with self._lock:
            try:
                return self._users[user_id]
            except KeyError as error:
                raise NotFoundError(f"Unknown user {user_id}.") from error

    @property
    def users(self) -> tuple[User, ...]:
        with self._lock:
            return tuple(self._users.values())


class UserService:
    """Validates and registers users through a repository."""

    def __init__(self, repository: UserRepository) -> None:
        self.repository = repository

    def register(self, user_id: str, name: str) -> User:
        user = User(user_id.strip() if isinstance(user_id, str) else user_id,
                    name.strip() if isinstance(name, str) else name)
        self.repository.add(user)
        return user


class GroupRepository:
    """In-memory group registry controlled through GroupService."""

    def __init__(self, lock: Optional[threading.RLock] = None) -> None:
        self._groups: dict[str, Group] = {}
        self._lock = lock or threading.RLock()

    def add(self, group: Group) -> None:
        with self._lock:
            if group.group_id in self._groups:
                raise ValidationError(f"Group {group.group_id} already exists.")
            self._groups[group.group_id] = group

    def get(self, group_id: str) -> Group:
        with self._lock:
            try:
                return self._groups[group_id]
            except KeyError as error:
                raise NotFoundError(f"Unknown group {group_id}.") from error

    @property
    def groups(self) -> tuple[Group, ...]:
        with self._lock:
            return tuple(self._groups.values())


class GroupService:
    """Creates groups and manages membership without erasing financial history."""

    def __init__(self, users: UserRepository, groups: GroupRepository,
                 balance_sheet: "BalanceSheet",
                 lock: Optional[threading.RLock] = None) -> None:
        self.users = users
        self.groups = groups
        self.balance_sheet = balance_sheet
        self._lock = lock or balance_sheet._lock

    def create_group(self, group_id: str, name: str,
                     member_ids: Sequence[str] = ()) -> Group:
        with self._lock:
            if not isinstance(group_id, str) or not group_id.strip():
                raise ValidationError("Group ID cannot be empty.")
            if not isinstance(name, str) or not name.strip():
                raise ValidationError("Group name cannot be empty.")
            members = tuple(member_ids)
            if len(set(members)) != len(members):
                raise ValidationError("Group member IDs must be unique.")
            for member_id in members:
                self.users.get(member_id)
            group = Group(group_id.strip(), name.strip(), set(members))
            self.groups.add(group)
            return group

    def add_member(self, group_id: str, user_id: str) -> None:
        with self._lock:
            user = self.users.get(user_id)
            group = self.groups.get(group_id)
            if user.user_id in group._member_ids:
                raise ValidationError(f"{user_id} is already a group member.")
            group._member_ids.add(user.user_id)

    def remove_member(self, group_id: str, user_id: str) -> None:
        with self._lock:
            group = self.groups.get(group_id)
            if user_id not in group._member_ids:
                raise ValidationError(f"{user_id} is not a group member.")
            if self.balance_sheet.net_balance(group_id, user_id) != 0:
                raise ValidationError("Cannot remove a member with outstanding group obligations.")
            group._member_ids.remove(user_id)


@dataclass(frozen=True)
class Split:
    """One participant's exact share in integer minor currency units."""

    user_id: str
    amount_minor: int


class SplitStrategy(ABC):
    """Policy interface for distributing a positive amount among participants."""

    @abstractmethod
    def split(self, amount_minor: int, participants: Sequence[str],
              details: Optional[Mapping[str, object]] = None) -> dict[str, int]:
        """Return a participant-to-minor-units allocation summing to amount."""


def _validate_split_input(amount_minor: int, participants: Sequence[str]) -> None:
    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int) or amount_minor <= 0:
        raise ValidationError("Expense amount must be a positive integer number of minor units.")
    if isinstance(participants, (str, bytes)) or not participants:
        raise ValidationError("At least one expense participant is required.")
    if any(not isinstance(user_id, str) or not user_id.strip() for user_id in participants):
        raise ValidationError("Participant IDs must be non-empty strings.")
    try:
        unique_count = len(set(participants))
    except TypeError as error:
        raise ValidationError("Participant IDs must be hashable strings.") from error
    if unique_count != len(participants):
        raise ValidationError("Expense participant IDs must be unique.")


class EqualSplitStrategy(SplitStrategy):
    """Evenly allocate minor units; earlier participant order receives remainders."""

    def split(self, amount_minor: int, participants: Sequence[str],
              details: Optional[Mapping[str, object]] = None) -> dict[str, int]:
        _validate_split_input(amount_minor, participants)
        base, remainder = divmod(amount_minor, len(participants))
        return {user_id: base + (index < remainder)
                for index, user_id in enumerate(participants)}


class ExactSplitStrategy(SplitStrategy):
    """Use explicitly supplied integer shares, requiring an exact total."""

    def split(self, amount_minor: int, participants: Sequence[str],
              details: Optional[Mapping[str, object]] = None) -> dict[str, int]:
        _validate_split_input(amount_minor, participants)
        if not isinstance(details, Mapping) or set(details) != set(participants):
            raise ValidationError("Exact split must provide exactly one amount per participant.")
        allocation: dict[str, int] = {}
        for user_id in participants:
            value = details[user_id]
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValidationError("Exact shares must be non-negative integer minor units.")
            allocation[user_id] = value
        if sum(allocation.values()) != amount_minor:
            raise ValidationError("Exact shares must sum to the expense amount.")
        return allocation


def _largest_remainder(total: int, participants: Sequence[str],
                       numerators: Mapping[str, int], denominator: int) -> dict[str, int]:
    allocation: dict[str, int] = {}
    remainders: list[tuple[int, int, str]] = []
    used = 0
    for index, user_id in enumerate(participants):
        quotient, remainder = divmod(total * numerators[user_id], denominator)
        allocation[user_id] = quotient
        used += quotient
        remainders.append((-remainder, index, user_id))
    left = total - used
    for _, _, user_id in sorted(remainders)[:left]:
        allocation[user_id] += 1
    return allocation


class PercentageSplitStrategy(SplitStrategy):
    """Allocate by Decimal percentages using largest fractional remainder."""

    def split(self, amount_minor: int, participants: Sequence[str],
              details: Optional[Mapping[str, object]] = None) -> dict[str, int]:
        _validate_split_input(amount_minor, participants)
        if not isinstance(details, Mapping) or set(details) != set(participants):
            raise ValidationError("Percentage split must provide every participant exactly once.")
        percentages: dict[str, Decimal] = {}
        try:
            for user_id in participants:
                value = details[user_id]
                if isinstance(value, float) or isinstance(value, bool):
                    raise ValidationError("Use Decimal, integer or string percentages; floats are rejected.")
                percentage = value if isinstance(value, Decimal) else Decimal(str(value))
                if not percentage.is_finite() or percentage < 0:
                    raise ValidationError("Percentages must be finite and non-negative.")
                percentages[user_id] = percentage
        except (InvalidOperation, ValueError) as error:
            raise ValidationError("Invalid percentage value.") from error
        if sum(percentages.values(), Decimal(0)) != Decimal(100):
            raise ValidationError("Percentages must total exactly 100.")
        # Scale all percentages to a shared power of ten to avoid float arithmetic.
        places = max(max(0, -value.as_tuple().exponent) for value in percentages.values())
        scale = 10 ** places
        integer_weights = {user_id: int(value * scale) for user_id, value in percentages.items()}
        return _largest_remainder(amount_minor, participants, integer_weights, 100 * scale)


class ShareSplitStrategy(SplitStrategy):
    """Allocate by positive integer weights with deterministic largest remainders."""

    def split(self, amount_minor: int, participants: Sequence[str],
              details: Optional[Mapping[str, object]] = None) -> dict[str, int]:
        _validate_split_input(amount_minor, participants)
        if not isinstance(details, Mapping) or set(details) != set(participants):
            raise ValidationError("Share split must provide a weight for every participant.")
        weights: dict[str, int] = {}
        for user_id in participants:
            value = details[user_id]
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValidationError("Share weights must be positive integers.")
            weights[user_id] = value
        return _largest_remainder(amount_minor, participants, weights, sum(weights.values()))


@dataclass(frozen=True)
class Expense:
    """Immutable historical expense with its original participant allocations."""

    expense_id: str
    idempotency_key: str
    group_id: Optional[str]
    payer_id: str
    amount_minor: int
    description: str
    category: str
    split_type: SplitType
    participants: tuple[str, ...]
    splits: tuple[Split, ...]

    def signature(self) -> tuple:
        return (self.group_id, self.payer_id, self.amount_minor, self.description,
                self.category, self.split_type, self.participants,
                tuple((split.user_id, split.amount_minor) for split in self.splits))


class ExpenseRepository:
    """Append-only expense history indexed by unique expense identifier."""

    def __init__(self) -> None:
        self._expenses: list[Expense] = []
        self._by_id: dict[str, Expense] = {}
        self._lock = threading.RLock()

    def append(self, expense: Expense) -> None:
        with self._lock:
            if expense.expense_id in self._by_id:
                raise ValidationError("Duplicate expense identifier.")
            self._expenses.append(expense)
            self._by_id[expense.expense_id] = expense

    def get(self, expense_id: str) -> Expense:
        with self._lock:
            try:
                return self._by_id[expense_id]
            except KeyError as error:
                raise NotFoundError(f"Unknown expense {expense_id}.") from error

    @property
    def history(self) -> tuple[Expense, ...]:
        with self._lock:
            return tuple(self._expenses)


@dataclass(frozen=True)
class Balance:
    """A net pairwise recommendation: debtor owes creditor amount_minor."""

    debtor_id: str
    creditor_id: str
    amount_minor: int


@dataclass(frozen=True)
class Settlement:
    """Recorded transfer from a debtor to a creditor."""

    settlement_id: str
    idempotency_key: str
    group_id: Optional[str]
    payer_id: str
    payee_id: str
    amount_minor: int
    description: str = "Settlement"


class SettlementRepository:
    """Append-only record of completed settlement transfers."""

    def __init__(self) -> None:
        self._settlements: list[Settlement] = []
        self._by_id: dict[str, Settlement] = {}
        self._lock = threading.RLock()

    def append(self, settlement: Settlement) -> None:
        with self._lock:
            self._settlements.append(settlement)
            self._by_id[settlement.settlement_id] = settlement

    def get(self, settlement_id: str) -> Settlement:
        with self._lock:
            try:
                return self._by_id[settlement_id]
            except KeyError as error:
                raise NotFoundError(f"Unknown settlement {settlement_id}.") from error

    @property
    def history(self) -> tuple[Settlement, ...]:
        with self._lock:
            return tuple(self._settlements)


class BalanceSheet:
    """Group-isolated net balances; positive means the user should receive money."""

    def __init__(self, lock: Optional[threading.RLock] = None) -> None:
        self._net: dict[Optional[str], dict[str, int]] = {}
        self._lock = lock or threading.RLock()

    def _group(self, group_id: Optional[str]) -> dict[str, int]:
        return self._net.setdefault(group_id, {})

    def net_balance(self, group_id: Optional[str], user_id: str) -> int:
        with self._lock:
            return self._net.get(group_id, {}).get(user_id, 0)

    def group_balances(self, group_id: Optional[str]) -> dict[str, int]:
        with self._lock:
            return dict(self._net.get(group_id, {}))

    def individual_balance(self, user_id: str) -> int:
        with self._lock:
            return sum(group.get(user_id, 0) for group in self._net.values())

    def all_balances(self) -> dict[Optional[str], dict[str, int]]:
        with self._lock:
            return {group_id: dict(balances) for group_id, balances in self._net.items()}

    def restore(self, snapshot: Mapping[Optional[str], Mapping[str, int]]) -> None:
        with self._lock:
            self._net = {group_id: dict(balances) for group_id, balances in snapshot.items()}

    def post_expense(self, expense: Expense) -> None:
        with self._lock:
            balances = self._group(expense.group_id)
            balances[expense.payer_id] = balances.get(expense.payer_id, 0) + expense.amount_minor
            for split in expense.splits:
                balances[split.user_id] = balances.get(split.user_id, 0) - split.amount_minor

    def post_settlement(self, group_id: Optional[str], payer_id: str,
                        payee_id: str, amount_minor: int) -> None:
        with self._lock:
            balances = self._group(group_id)
            balances[payer_id] = balances.get(payer_id, 0) + amount_minor
            balances[payee_id] = balances.get(payee_id, 0) - amount_minor

    def pairwise_balances(self, group_id: Optional[str]) -> tuple[Balance, ...]:
        """Return deterministic net debtor/creditor edges derived from group totals."""
        balances = self.group_balances(group_id)
        debtors = [[user, -amount] for user, amount in balances.items() if amount < 0]
        creditors = [[user, amount] for user, amount in balances.items() if amount > 0]
        debtors.sort(key=lambda item: item[0])
        creditors.sort(key=lambda item: item[0])
        edges: list[Balance] = []
        debtor_index = creditor_index = 0
        while debtor_index < len(debtors) and creditor_index < len(creditors):
            amount = min(debtors[debtor_index][1], creditors[creditor_index][1])
            edges.append(Balance(debtors[debtor_index][0], creditors[creditor_index][0], amount))
            debtors[debtor_index][1] -= amount
            creditors[creditor_index][1] -= amount
            if debtors[debtor_index][1] == 0:
                debtor_index += 1
            if creditors[creditor_index][1] == 0:
                creditor_index += 1
        return tuple(edges)

    def assert_conserved(self, group_id: Optional[str]) -> None:
        balances = self.group_balances(group_id)
        if sum(balances.values()) != 0:
            raise AssertionError(f"Group {group_id!r} balances do not sum to zero.")


@dataclass(frozen=True)
class Transaction:
    """Final append-only record of one expense or settlement operation."""

    transaction_id: str
    idempotency_key: str
    operation: OperationType
    signature: tuple
    entity_id: str
    amount_minor: int
    status: TransactionStatus
    failure_reason: Optional[str] = None


class TransactionRepository:
    """Globally scoped idempotency index and append-only operation history."""

    def __init__(self) -> None:
        self._records: list[Transaction] = []
        self._by_key: dict[str, Transaction] = {}
        self._lock = threading.RLock()

    def get_by_key(self, key: str) -> Optional[Transaction]:
        with self._lock:
            return self._by_key.get(key)

    def append(self, transaction: Transaction) -> None:
        with self._lock:
            if transaction.idempotency_key in self._by_key:
                raise IdempotencyConflict("Idempotency key was already recorded.")
            self._records.append(transaction)
            self._by_key[transaction.idempotency_key] = transaction

    @property
    def history(self) -> tuple[Transaction, ...]:
        with self._lock:
            return tuple(self._records)


class ExpenseService:
    """Validates splits and atomically records expenses and net balance effects."""

    def __init__(self, users: UserRepository, groups: GroupRepository,
                 balance_sheet: BalanceSheet, expenses: ExpenseRepository,
                 transactions: TransactionRepository,
                 strategies: Optional[Mapping[SplitType, SplitStrategy]] = None,
                 lock: Optional[threading.RLock] = None) -> None:
        self.users = users
        self.groups = groups
        self.balance_sheet = balance_sheet
        self.expenses = expenses
        self.transactions = transactions
        self._strategies: dict[SplitType, SplitStrategy] = dict(strategies or {
            SplitType.EQUAL: EqualSplitStrategy(),
            SplitType.EXACT: ExactSplitStrategy(),
            SplitType.PERCENTAGE: PercentageSplitStrategy(),
            SplitType.SHARES: ShareSplitStrategy(),
        })
        self._lock = lock or balance_sheet._lock

    def add_strategy(self, split_type: SplitType, strategy: SplitStrategy) -> None:
        if not isinstance(split_type, SplitType) or not isinstance(strategy, SplitStrategy):
            raise TypeError("Provide a SplitType and SplitStrategy implementation.")
        with self._lock:
            self._strategies[split_type] = strategy

    def create_expense(self, *, idempotency_key: str, payer_id: str,
                       amount_minor: int, participants: Sequence[str],
                       split_type: SplitType = SplitType.EQUAL,
                       split_details: Optional[Mapping[str, object]] = None,
                       description: str, category: str,
                       group_id: Optional[str] = None,
                       failure_point: Optional[FailurePoint] = None) -> Expense:
        with self._lock:
            _validate_key(idempotency_key)
            idempotency_key = idempotency_key.strip()
            _validate_amount(amount_minor)
            _validate_failure_point(failure_point)
            if not isinstance(description, str) or not description.strip():
                raise ValidationError("Expense description cannot be empty.")
            if not isinstance(category, str) or not category.strip():
                raise ValidationError("Expense category cannot be empty.")
            if not isinstance(split_type, SplitType):
                raise ValidationError("Unsupported split type.")
            if isinstance(participants, (str, bytes)):
                raise ValidationError("participants must be a sequence of user IDs.")
            try:
                participant_ids = tuple(participants)
            except TypeError as error:
                raise ValidationError("participants must be an iterable of user IDs.") from error
            _validate_split_input(amount_minor, participant_ids)
            self.users.get(payer_id)
            for user_id in participant_ids:
                self.users.get(user_id)
            if group_id is not None:
                group = self.groups.get(group_id)
                if payer_id not in group._member_ids or any(
                        user_id not in group._member_ids for user_id in participant_ids):
                    raise ValidationError("Group expense payer and participants must be group members.")
            strategy = self._strategies.get(split_type)
            if strategy is None:
                raise ValidationError(f"No strategy registered for {split_type.value}.")
            allocation = strategy.split(amount_minor, participant_ids, split_details)
            if set(allocation) != set(participant_ids) or sum(allocation.values()) != amount_minor:
                raise ValidationError("Split strategy violated the amount conservation contract.")
            signature = (group_id, payer_id, amount_minor, description.strip(), category.strip(),
                         split_type, participant_ids, tuple((user, allocation[user])
                                                            for user in participant_ids))
            previous = self.transactions.get_by_key(idempotency_key)
            if previous is not None:
                return self._resolve_duplicate(previous, signature, OperationType.EXPENSE,
                                               self.expenses)

            expense_id = str(uuid4())
            expense = Expense(expense_id, idempotency_key, group_id, payer_id,
                              amount_minor, description.strip(), category.strip(), split_type,
                              participant_ids,
                              tuple(Split(user, allocation[user]) for user in participant_ids))
            before = self.balance_sheet.all_balances()
            try:
                self.balance_sheet.post_expense(expense)
                if failure_point is FailurePoint.AFTER_BALANCE_UPDATE:
                    raise RuntimeError("Injected failure after expense balance posting.")
                self.balance_sheet.assert_conserved(group_id)
            except Exception as error:
                self.balance_sheet.restore(before)
                record = Transaction(str(uuid4()), idempotency_key, OperationType.EXPENSE,
                                     signature, expense_id, amount_minor,
                                     TransactionStatus.FAILED, type(error).__name__)
                self.transactions.append(record)
                raise FinancialOperationFailed(record) from error

            self.expenses.append(expense)
            record = Transaction(str(uuid4()), idempotency_key, OperationType.EXPENSE,
                                 signature, expense_id, amount_minor,
                                 TransactionStatus.COMPLETED)
            self.transactions.append(record)
            return expense

    def _resolve_duplicate(self, previous: Transaction, signature: tuple,
                           operation: OperationType, repository: ExpenseRepository) -> Expense:
        if previous.operation is not operation or previous.signature != signature:
            raise IdempotencyConflict("Idempotency key belongs to a different operation or payload.")
        if previous.status is TransactionStatus.FAILED:
            raise FinancialOperationFailed(previous)
        return repository.get(previous.entity_id)


class SettlementService:
    """Validates and atomically records partial or complete net settlements."""

    def __init__(self, users: UserRepository, groups: GroupRepository,
                 balance_sheet: BalanceSheet, settlements: SettlementRepository,
                 transactions: TransactionRepository,
                 lock: Optional[threading.RLock] = None) -> None:
        self.users = users
        self.groups = groups
        self.balance_sheet = balance_sheet
        self.settlements = settlements
        self.transactions = transactions
        self._lock = lock or balance_sheet._lock

    def record(self, *, idempotency_key: str, group_id: Optional[str],
               payer_id: str, payee_id: str, amount_minor: int,
               description: str = "Settlement",
               failure_point: Optional[FailurePoint] = None) -> Settlement:
        with self._lock:
            _validate_key(idempotency_key)
            idempotency_key = idempotency_key.strip()
            _validate_amount(amount_minor)
            _validate_failure_point(failure_point)
            if not isinstance(description, str) or not description.strip():
                raise ValidationError("Settlement description cannot be empty.")
            if payer_id == payee_id:
                raise ValidationError("Settlement payer and payee must differ.")
            self.users.get(payer_id)
            self.users.get(payee_id)
            if group_id is not None:
                group = self.groups.get(group_id)
                if payer_id not in group._member_ids or payee_id not in group._member_ids:
                    raise ValidationError("Settlement participants must be group members.")
            signature = (group_id, payer_id, payee_id, amount_minor, description.strip())
            previous = self.transactions.get_by_key(idempotency_key)
            if previous is not None:
                if previous.operation is not OperationType.SETTLEMENT or previous.signature != signature:
                    raise IdempotencyConflict("Idempotency key belongs to a different operation or payload.")
                if previous.status is TransactionStatus.FAILED:
                    raise FinancialOperationFailed(previous)
                return self._get_settlement(previous.entity_id)
            debtor_balance = self.balance_sheet.net_balance(group_id, payer_id)
            creditor_balance = self.balance_sheet.net_balance(group_id, payee_id)
            if debtor_balance >= 0 or creditor_balance <= 0:
                raise ValidationError("Payer must be a debtor and payee must be a creditor.")
            if amount_minor > min(-debtor_balance, creditor_balance):
                raise ValidationError("Settlement exceeds the outstanding net obligation.")

            settlement_id = str(uuid4())
            settlement = Settlement(settlement_id, idempotency_key, group_id,
                                    payer_id, payee_id, amount_minor,
                                    description.strip())
            before = self.balance_sheet.all_balances()
            try:
                self.balance_sheet.post_settlement(group_id, payer_id, payee_id, amount_minor)
                if failure_point is FailurePoint.AFTER_BALANCE_UPDATE:
                    raise RuntimeError("Injected failure after settlement balance posting.")
                self.balance_sheet.assert_conserved(group_id)
            except Exception as error:
                self.balance_sheet.restore(before)
                record = Transaction(str(uuid4()), idempotency_key, OperationType.SETTLEMENT,
                                     signature, settlement_id, amount_minor,
                                     TransactionStatus.FAILED, type(error).__name__)
                self.transactions.append(record)
                raise FinancialOperationFailed(record) from error

            self.settlements.append(settlement)
            record = Transaction(str(uuid4()), idempotency_key, OperationType.SETTLEMENT,
                                 signature, settlement_id, amount_minor,
                                 TransactionStatus.COMPLETED)
            self.transactions.append(record)
            return settlement

    def _get_settlement(self, settlement_id: str) -> Settlement:
        return self.settlements.get(settlement_id)


@dataclass(frozen=True)
class SettlementRecommendation:
    """Suggested transfer; generating it never changes balances or expense history."""

    payer_id: str
    payee_id: str
    amount_minor: int


class DebtSimplifier:
    """Greedy max-debtor/max-creditor matching over net group balances."""

    def __init__(self, balance_sheet: BalanceSheet) -> None:
        self.balance_sheet = balance_sheet

    def recommendations(self, group_id: Optional[str]) -> tuple[SettlementRecommendation, ...]:
        balances = self.balance_sheet.group_balances(group_id)
        debtors = [(amount, user) for user, amount in balances.items() if amount < 0]
        creditors = [(-amount, user) for user, amount in balances.items() if amount > 0]
        heapq.heapify(debtors)  # most negative balance first; ID breaks ties
        heapq.heapify(creditors)  # most positive balance first; ID breaks ties
        result: list[SettlementRecommendation] = []
        while debtors and creditors:
            debtor_priority, debtor = heapq.heappop(debtors)
            creditor_priority, creditor = heapq.heappop(creditors)
            debtor_amount = -debtor_priority
            creditor_amount = -creditor_priority
            payment = min(debtor_amount, creditor_amount)
            result.append(SettlementRecommendation(debtor, creditor, payment))
            debtor_remaining = debtor_amount - payment
            creditor_remaining = creditor_amount - payment
            if debtor_remaining:
                heapq.heappush(debtors, (-debtor_remaining, debtor))
            if creditor_remaining:
                heapq.heappush(creditors, (-creditor_remaining, creditor))
        return tuple(result)


def _validate_key(key: str) -> None:
    if not isinstance(key, str) or not key.strip():
        raise ValidationError("Idempotency key cannot be empty.")


def _validate_amount(amount_minor: int) -> None:
    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int) or amount_minor <= 0:
        raise ValidationError("Amount must be a positive integer number of minor units.")


def _validate_failure_point(failure_point: Optional[FailurePoint]) -> None:
    if failure_point is not None and not isinstance(failure_point, FailurePoint):
        raise ValidationError("Unknown failure injection point.")

