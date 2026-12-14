"""Run an illustrative shared-expense and settlement recommendation flow."""

import threading

from splitwise import (
    BalanceSheet, DebtSimplifier, ExpenseRepository, ExpenseService, GroupRepository,
    GroupService, SettlementRepository, SettlementService, SplitType,
    TransactionRepository, UserRepository, UserService,
)


def inr(amount_minor: int) -> str:
    return f"INR {amount_minor // 100}.{amount_minor % 100:02d}"


def main() -> None:
    domain_lock = threading.RLock()
    users = UserRepository(domain_lock)
    user_service = UserService(users)
    for user_id, name in (("alice", "Alice"), ("bob", "Bob"), ("charlie", "Charlie")):
        user_service.register(user_id, name)

    balances = BalanceSheet(domain_lock)
    groups = GroupRepository(domain_lock)
    group_service = GroupService(users, groups, balances, domain_lock)
    group_service.create_group("trip", "Trip", ("alice", "bob", "charlie"))
    expense_history = ExpenseRepository()
    settlements = SettlementRepository()
    transactions = TransactionRepository()
    expense_service = ExpenseService(users, groups, balances, expense_history,
                                     transactions, lock=domain_lock)
    settlement_service = SettlementService(users, groups, balances, settlements,
                                           transactions, lock=domain_lock)

    expense = expense_service.create_expense(
        idempotency_key="trip-dinner-001", group_id="trip", payer_id="alice",
        amount_minor=90_000, participants=("alice", "bob", "charlie"),
        split_type=SplitType.EQUAL, description="Dinner", category="Food",
    )
    print(f"Expense {expense.expense_id}: {expense.description}, {inr(expense.amount_minor)}")
    for split in expense.splits:
        print(f"  {split.user_id}: share {inr(split.amount_minor)}")

    print("Net group balances (positive receives; negative owes):")
    for user_id, amount in sorted(balances.group_balances("trip").items()):
        print(f"  {user_id}: {inr(amount)}")
    print("Suggested transfers:")
    for recommendation in DebtSimplifier(balances).recommendations("trip"):
        print(f"  {recommendation.payer_id} pays {recommendation.payee_id} "
              f"{inr(recommendation.amount_minor)}")

    # Record one deterministic partial payment against Alice's net receivable.
    settlement = settlement_service.record(
        idempotency_key="trip-settlement-001", group_id="trip", payer_id="bob",
        payee_id="alice", amount_minor=10_000, description="Partial settlement",
    )
    print(f"Recorded settlement: {settlement.payer_id} -> {settlement.payee_id} "
          f"{inr(settlement.amount_minor)}")
    print(f"Expense records: {len(expense_history.history)}; "
          f"settlement records: {len(settlements.history)}")


if __name__ == "__main__":
    main()
