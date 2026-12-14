"""Deterministic behavioral and concurrency tests for Splitwise services."""

import random
import threading
import unittest
from decimal import Decimal

from splitwise import (
    BalanceSheet, DebtSimplifier, EqualSplitStrategy, ExpenseRepository,
    ExpenseService, FailurePoint, FinancialOperationFailed, GroupRepository,
    GroupService, IdempotencyConflict, NotFoundError, PercentageSplitStrategy,
    SettlementRepository, SettlementService, ShareSplitStrategy, SplitType,
    TransactionRepository, TransactionStatus, UserRepository, UserService,
    ValidationError,
)


class SplitwiseTests(unittest.TestCase):
    def setUp(self):
        self.lock = threading.RLock()
        self.users = UserRepository(self.lock)
        self.user_service = UserService(self.users)
        for user_id in ("alice", "bob", "charlie", "dana", "eve"):
            self.user_service.register(user_id, user_id.title())
        self.balance_sheet = BalanceSheet(self.lock)
        self.groups = GroupRepository(self.lock)
        self.group_service = GroupService(self.users, self.groups,
                                          self.balance_sheet, self.lock)
        self.group_service.create_group("g", "Group", ("alice", "bob", "charlie", "dana"))
        self.group_service.create_group("h", "Other", ("alice", "bob", "eve"))
        self.expenses = ExpenseRepository()
        self.settlements = SettlementRepository()
        self.transactions = TransactionRepository()
        self.expense_service = ExpenseService(
            self.users, self.groups, self.balance_sheet, self.expenses,
            self.transactions, lock=self.lock)
        self.settlement_service = SettlementService(
            self.users, self.groups, self.balance_sheet, self.settlements,
            self.transactions, lock=self.lock)

    def expense(self, key="e1", payer="alice", amount=90000,
                participants=("alice", "bob", "charlie"), group="g",
                split_type=SplitType.EQUAL, details=None, **kwargs):
        return self.expense_service.create_expense(
            idempotency_key=key, group_id=group, payer_id=payer,
            amount_minor=amount, participants=participants, split_type=split_type,
            split_details=details, description="Dinner", category="Food", **kwargs)

    def settle(self, key, payer, payee, amount, group="g", **kwargs):
        return self.settlement_service.record(
            idempotency_key=key, group_id=group, payer_id=payer, payee_id=payee,
            amount_minor=amount, **kwargs)

    def test_user_registration_and_duplicate_rejection(self):
        self.assertEqual(self.users.get("alice").name, "Alice")
        with self.assertRaises(ValidationError):
            self.user_service.register("alice", "Duplicate")
        with self.assertRaises(ValidationError):
            self.user_service.register("", "No ID")

    def test_group_creation_membership_and_member_removal_rules(self):
        with self.assertRaises(NotFoundError):
            self.group_service.create_group("invalid", "Bad", ("alice", "missing"))
        self.group_service.add_member("g", "eve")
        self.assertIn("eve", self.groups.get("g").member_ids)
        with self.assertRaises(ValidationError):
            self.group_service.add_member("g", "eve")
        self.expense(key="obligation", payer="alice", amount=1000,
                     participants=("alice", "bob"))
        with self.assertRaises(ValidationError):
            self.group_service.remove_member("g", "bob")
        self.settle("clear-bob", "bob", "alice", 500)
        self.group_service.remove_member("g", "bob")
        self.assertNotIn("bob", self.groups.get("g").member_ids)

    def test_equal_exact_percentage_and_share_splits(self):
        equal = self.expense()
        self.assertEqual([part.amount_minor for part in equal.splits], [30000, 30000, 30000])

        exact = self.expense("exact", amount=100000, split_type=SplitType.EXACT,
                             details={"alice": 20000, "bob": 30000, "charlie": 50000})
        self.assertEqual([p.amount_minor for p in exact.splits], [20000, 30000, 50000])

        percentage = self.expense("percent", amount=200000, split_type=SplitType.PERCENTAGE,
                                  details={"alice": Decimal("50"), "bob": Decimal("30"),
                                           "charlie": Decimal("20")})
        self.assertEqual([p.amount_minor for p in percentage.splits], [100000, 60000, 40000])

        shares = self.expense("shares", amount=60000, split_type=SplitType.SHARES,
                              details={"alice": 2, "bob": 1, "charlie": 3})
        self.assertEqual([p.amount_minor for p in shares.splits], [20000, 10000, 30000])

    def test_deterministic_remainder_conserves_minor_units(self):
        strategy = EqualSplitStrategy()
        allocation = strategy.split(10000, ("alice", "bob", "charlie"))
        self.assertEqual(allocation, {"alice": 3334, "bob": 3333, "charlie": 3333})
        self.assertEqual(sum(allocation.values()), 10000)
        percentage = PercentageSplitStrategy().split(
            100, ("alice", "bob", "charlie"),
            {"alice": Decimal("33.333"), "bob": Decimal("33.333"),
             "charlie": Decimal("33.334")})
        self.assertEqual(sum(percentage.values()), 100)

    def test_invalid_amounts_splits_and_percentages_are_rejected_atomically(self):
        before = self.balance_sheet.all_balances()
        invalid_calls = [
            dict(amount=0), dict(amount=-1), dict(amount=1.2), dict(amount=True),
            dict(split_type=SplitType.EXACT, details={"alice": 1, "bob": 2, "charlie": 3}),
            dict(split_type=SplitType.PERCENTAGE,
                 details={"alice": Decimal(50), "bob": Decimal(30), "charlie": Decimal(19)}),
            dict(split_type=SplitType.PERCENTAGE,
                 details={"alice": 50.0, "bob": 30.0, "charlie": 20.0}),
            dict(split_type=SplitType.SHARES, details={"alice": 0, "bob": 1, "charlie": 2}),
            dict(participants=("alice", "alice")),
        ]
        for index, arguments in enumerate(invalid_calls):
            with self.subTest(index=index), self.assertRaises(ValidationError):
                self.expense(key=f"invalid-{index}", **arguments)
        self.assertEqual(self.balance_sheet.all_balances(), before)
        self.assertEqual(self.expenses.history, ())

    def test_group_participants_must_be_members_and_users_must_exist(self):
        with self.assertRaises(ValidationError):
            self.expense("nonmember", participants=("alice", "eve"))
        with self.assertRaises(NotFoundError):
            self.expense("unknown", participants=("alice", "unknown"), group=None)

    def test_individual_expense_uses_separate_none_group_ledger(self):
        expense = self.expense("personal", group=None, payer="alice", amount=1200,
                               participants=("alice", "bob"))
        self.assertIsNone(expense.group_id)
        self.assertEqual(self.balance_sheet.group_balances(None),
                         {"alice": 600, "bob": -600})
        self.assertEqual(self.balance_sheet.group_balances("g"), {})

    def test_balances_pairwise_netting_and_conservation(self):
        expense = self.expense()
        self.assertEqual(self.balance_sheet.group_balances("g"),
                         {"alice": 60000, "bob": -30000, "charlie": -30000})
        self.assertEqual([(b.debtor_id, b.creditor_id, b.amount_minor)
                          for b in self.balance_sheet.pairwise_balances("g")],
                         [("bob", "alice", 30000), ("charlie", "alice", 30000)])
        self.assertEqual(sum(s.amount_minor for s in expense.splits), expense.amount_minor)
        self.balance_sheet.assert_conserved("g")
        self.assertEqual(sum(self.balance_sheet.group_balances("g").values()), 0)
        self.assertEqual(self.balance_sheet.individual_balance("alice"), 60000)

    def test_multiple_expenses_offset_opposite_obligations(self):
        self.expense("alice-pays", payer="alice", amount=60000,
                     participants=("alice", "bob"))
        self.expense("bob-pays", payer="bob", amount=20000,
                     participants=("alice", "bob"))
        # Alice net receives 20,000 minor units after Bob's reverse-direction expense.
        self.assertEqual(self.balance_sheet.net_balance("g", "alice"), 20000)
        self.assertEqual(self.balance_sheet.net_balance("g", "bob"), -20000)
        pair = self.balance_sheet.pairwise_balances("g")
        self.assertEqual([(b.debtor_id, b.creditor_id, b.amount_minor) for b in pair],
                         [("bob", "alice", 20000)])

    def test_group_balances_are_isolated_and_individual_balance_aggregates(self):
        self.expense("g-exp", payer="alice", amount=10000,
                     participants=("alice", "bob"), group="g")
        self.expense("h-exp", payer="bob", amount=20000,
                     participants=("alice", "bob"), group="h")
        self.assertEqual(self.balance_sheet.net_balance("g", "alice"), 5000)
        self.assertEqual(self.balance_sheet.net_balance("h", "alice"), -10000)
        self.assertEqual(self.balance_sheet.individual_balance("alice"), -5000)
        self.balance_sheet.assert_conserved("g")
        self.balance_sheet.assert_conserved("h")

    def test_debt_simplification_uses_heaps_and_preserves_original_ledger(self):
        self.expense("a-b", payer="bob", amount=100000, participants=("alice", "bob"),
                     split_type=SplitType.EXACT, details={"alice": 50000, "bob": 50000})
        self.expense("b-c", payer="charlie", amount=100000,
                     participants=("bob", "charlie"), split_type=SplitType.EXACT,
                     details={"bob": 50000, "charlie": 50000})
        self.assertEqual(self.balance_sheet.group_balances("g"),
                         {"bob": 0, "alice": -50000, "charlie": 50000})
        history_before = self.expenses.history
        balances_before = self.balance_sheet.group_balances("g")
        suggestions = DebtSimplifier(self.balance_sheet).recommendations("g")
        self.assertEqual([(s.payer_id, s.payee_id, s.amount_minor) for s in suggestions],
                         [("alice", "charlie", 50000)])
        self.assertEqual(self.expenses.history, history_before)
        self.assertEqual(self.balance_sheet.group_balances("g"), balances_before)
        self.assertEqual(self.settlements.history, ())
        self.assertEqual(sum(self.balance_sheet.group_balances("g").values()), 0)

    def test_partial_complete_and_invalid_settlements(self):
        self.expense("shared", payer="alice", amount=100000,
                     participants=("alice", "bob"))
        first = self.settle("partial", "bob", "alice", 20000)
        self.assertIs(self.settle("partial", "bob", "alice", 20000), first)
        self.assertEqual(self.balance_sheet.net_balance("g", "bob"), -30000)
        self.assertEqual(self.balance_sheet.pairwise_balances("g")[0].amount_minor, 30000)
        self.assertEqual(self.settlements.history, (first,))
        last = self.settle("complete", "bob", "alice", 30000)
        self.assertEqual(self.balance_sheet.net_balance("g", "bob"), 0)
        self.assertEqual(self.balance_sheet.net_balance("g", "alice"), 0)
        self.assertEqual(len(self.settlements.history), 2)
        with self.assertRaises(ValidationError):
            self.settle("over", "bob", "alice", 1)
        with self.assertRaises(ValidationError):
            self.settle("wrong-way", "alice", "bob", 1)

    def test_duplicate_expense_and_conflicting_idempotency(self):
        first = self.expense("same")
        second = self.expense("same")
        self.assertIs(first, second)
        self.assertEqual(len(self.expenses.history), 1)
        self.assertEqual(len(self.transactions.history), 1)
        with self.assertRaises(IdempotencyConflict):
            self.expense("same", amount=1000)
        with self.assertRaises(IdempotencyConflict):
            self.settle("same", "bob", "alice", 1)

    def test_expense_and_settlement_failure_restore_balances(self):
        before = self.balance_sheet.all_balances()
        with self.assertRaises(FinancialOperationFailed) as failed:
            self.expense("fail-exp", failure_point=FailurePoint.AFTER_BALANCE_UPDATE)
        self.assertEqual(failed.exception.record.status, TransactionStatus.FAILED)
        self.assertEqual(self.balance_sheet.all_balances(), before)
        self.assertEqual(self.expenses.history, ())

        self.expense("base", payer="alice", amount=100000,
                     participants=("alice", "bob"))
        after_expense = self.balance_sheet.all_balances()
        with self.assertRaises(FinancialOperationFailed):
            self.settle("fail-settle", "bob", "alice", 10000,
                        failure_point=FailurePoint.AFTER_BALANCE_UPDATE)
        self.assertEqual(self.balance_sheet.all_balances(), after_expense)
        self.assertEqual(self.settlements.history, ())
        self.assertEqual([t.status for t in self.transactions.history],
                         [TransactionStatus.FAILED, TransactionStatus.COMPLETED,
                          TransactionStatus.FAILED])

    def test_concurrent_expenses_have_no_lost_updates(self):
        count = 16
        barrier = threading.Barrier(count)
        errors = []

        def submit(index):
            try:
                barrier.wait()
                self.expense(f"thread-{index}", payer="alice", amount=1000,
                             participants=("alice", "bob", "charlie"))
            except Exception as error:
                errors.append(error)

        threads = [threading.Thread(target=submit, args=(i,)) for i in range(count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=4)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(len(self.expenses.history), count)
        self.assertEqual(self.balance_sheet.net_balance("g", "alice"), count * 666)
        self.assertEqual(sum(self.balance_sheet.group_balances("g").values()), 0)

    def test_concurrent_settlements_cannot_over_settle(self):
        self.expense("owed", payer="alice", amount=100000,
                     participants=("alice", "bob"))
        barrier = threading.Barrier(2)
        successes, failures = [], []

        def settle(index):
            barrier.wait()
            try:
                successes.append(self.settle(f"settle-{index}", "bob", "alice", 30000))
            except ValidationError as error:
                failures.append(error)

        threads = [threading.Thread(target=settle, args=(i,)) for i in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=3)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(failures), 1)
        self.assertEqual(self.balance_sheet.net_balance("g", "bob"), -20000)
        self.balance_sheet.assert_conserved("g")

    def test_seeded_random_expenses_and_settlements_match_reference(self):
        rng = random.Random(2026)
        members = ("alice", "bob", "charlie", "dana")
        reference = {user: 0 for user in members}
        for index in range(60):
            participants = tuple(user for user in members if rng.randrange(2))
            if not participants:
                participants = (rng.choice(members),)
            payer = rng.choice(participants)
            amount = rng.randint(1, 50000)
            base, remainder = divmod(amount, len(participants))
            allocation = {user: base + (i < remainder)
                          for i, user in enumerate(participants)}
            self.expense(f"random-{index}", payer=payer, amount=amount,
                         participants=participants)
            reference[payer] += amount
            for user, share in allocation.items():
                reference[user] -= share
            for user, value in reference.items():
                self.assertEqual(self.balance_sheet.net_balance("g", user), value)
            self.assertEqual(sum(self.balance_sheet.group_balances("g").values()), 0)

        recommendations = DebtSimplifier(self.balance_sheet).recommendations("g")
        for index, recommendation in enumerate(recommendations):
            self.settle(f"random-settle-{index}", recommendation.payer_id,
                        recommendation.payee_id, recommendation.amount_minor)
            reference[recommendation.payer_id] += recommendation.amount_minor
            reference[recommendation.payee_id] -= recommendation.amount_minor
        self.assertTrue(all(value == 0 for value in reference.values()))
        self.assertTrue(all(value == 0 for value in
                            self.balance_sheet.group_balances("g").values()))
        self.assertEqual(sum(self.balance_sheet.group_balances("g").values()), 0)


if __name__ == "__main__":
    unittest.main()
