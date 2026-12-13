"""Deterministic behavioral tests for ATM sessions and shared transactions."""

import threading
import unittest

from atm import (
    ATM, ATMError, ATMStateName, Account, AuthenticationError,
    AuthenticationService, AuthorizationError, BankService, Card, CashDispenser,
    CashInventory, CashUnavailable, FailurePoint, IdempotencyConflict,
    InsufficientFunds, InvalidStateTransition, SimulatedFailure,
    TransactionCoordinator, TransactionProcessingState, TransactionStatus,
    TransactionType, ValidationError,
)


class ATMTests(unittest.TestCase):
    def setUp(self):
        self.bank = BankService()
        self.account = Account("A1", 10_000)
        self.bank.add_account(self.account)
        self.card = Card.create("C1", "A1", "1234")
        self.bank.add_card(self.card)
        self.inventory = CashInventory({2000: 3, 500: 8, 200: 10, 100: 20})
        self.coordinator = TransactionCoordinator(self.bank, self.inventory)
        self.auth = AuthenticationService(max_attempts=3)
        self.atm = ATM(self.bank, self.auth, self.coordinator)

    def login(self, atm=None):
        atm = atm or self.atm
        atm.insert_card("C1")
        self.assertTrue(atm.authenticate("1234"))
        return atm

    def test_initial_state_and_invalid_state_transitions(self):
        self.assertEqual(self.atm.state, ATMStateName.IDLE)
        with self.assertRaises(InvalidStateTransition):
            self.atm.balance_inquiry()
        with self.assertRaises(InvalidStateTransition):
            self.atm.withdraw(500, "unauth")
        self.atm.insert_card("C1")
        self.assertEqual(self.atm.state, ATMStateName.CARD_INSERTED)
        with self.assertRaises(InvalidStateTransition):
            self.atm.deposit(100, "no-pin")
        with self.assertRaises(InvalidStateTransition):
            TransactionProcessingState().withdraw(self.atm, 100, "overlap", None)

    def test_invalid_card_and_invalid_credentials(self):
        with self.assertRaises(AuthenticationError):
            self.atm.insert_card("missing")
        with self.assertRaises(ValidationError):
            Card.create("C2", "A1", "12x4")
        with self.assertRaises(InvalidStateTransition):
            self.atm.authenticate("1234")

    def test_successful_authentication_balance_and_session_state(self):
        self.login()
        self.assertEqual(self.atm.state, ATMStateName.AUTHENTICATED)
        self.assertEqual(self.atm.balance_inquiry(), 10_000)

    def test_incorrect_pin_attempt_tracking_and_card_block(self):
        self.atm.insert_card("C1")
        self.assertFalse(self.atm.authenticate("0000"))
        self.assertEqual(self.atm.state, ATMStateName.CARD_INSERTED)
        self.assertFalse(self.atm.authenticate("9999"))
        self.assertEqual(self.atm.state, ATMStateName.CARD_INSERTED)
        self.assertFalse(self.atm.authenticate("1111"))
        self.assertEqual(self.atm.state, ATMStateName.IDLE)
        self.assertIsNone(self.atm.inserted_card_id)
        self.assertTrue(self.auth.is_blocked("C1"))
        with self.assertRaises(AuthenticationError):
            self.atm.insert_card("C1")

    def test_successful_withdrawal_updates_balance_inventory_and_audit(self):
        self.login()
        before = self.inventory.valuation()
        tx = self.atm.withdraw(2500, "withdraw-1")
        self.assertEqual(tx.status, TransactionStatus.COMPLETED)
        self.assertEqual(sum(d * n for d, n in tx.denomination_plan.items()), 2500)
        self.assertEqual(self.bank.account_balance("A1"), 7500)
        self.assertEqual(before - self.inventory.valuation(), 2500)
        self.assertEqual(self.coordinator.repository.history, (tx,))
        self.assertEqual(self.atm.state, ATMStateName.AUTHENTICATED)

    def test_bounded_allocation_and_greedy_counterexample(self):
        dispenser = CashDispenser()
        plan = dispenser.plan(600, {500: 1, 200: 3})
        self.assertEqual(plan, {500: 0, 200: 3})
        self.assertIsNone(dispenser.plan(400, {500: 1, 300: 1}))
        self.assertEqual(dispenser.plan(1000, {500: 2}), {500: 2})

    def test_insufficient_account_balance_changes_neither_cash_nor_balance(self):
        self.login()
        cash = self.inventory.snapshot()
        tx = self.atm.withdraw(20_000, "too-much")
        self.assertEqual(tx.status, TransactionStatus.FAILED)
        self.assertEqual(tx.failure_reason, InsufficientFunds.__name__)
        self.assertEqual(self.bank.account_balance("A1"), 10_000)
        self.assertEqual(self.inventory.snapshot(), cash)

    def test_insufficient_atm_cash_and_unavailable_combination(self):
        self.login()
        cash = self.inventory.snapshot()
        tx = self.atm.withdraw(50, "no-combination")
        self.assertEqual(tx.status, TransactionStatus.FAILED)
        self.assertEqual(tx.failure_reason, CashUnavailable.__name__)
        self.assertEqual(self.bank.account_balance("A1"), 10_000)
        self.assertEqual(self.inventory.snapshot(), cash)

        small = CashInventory({500: 1})
        bank = BankService()
        bank.add_account(Account("B", 5000))
        card = Card.create("CB", "B", "4321")
        bank.add_card(card)
        atm = ATM(bank, AuthenticationService(), TransactionCoordinator(bank, small))
        atm.insert_card("CB")
        atm.authenticate("4321")
        failed = atm.withdraw(1000, "beyond-inventory")
        self.assertEqual(failed.status, TransactionStatus.FAILED)
        self.assertEqual(small.snapshot(), {500: 1})

    def test_invalid_withdrawal_and_deposit_amounts(self):
        self.login()
        for amount in (0, -5, 1.5, True):
            with self.subTest(amount=amount):
                with self.assertRaises(ValidationError):
                    self.atm.withdraw(amount, f"w-{amount}")
                with self.assertRaises(ValidationError):
                    self.atm.deposit(amount, f"d-{amount}")

    def test_successful_deposit_uses_separate_escrow(self):
        self.login()
        cash_before = self.inventory.snapshot()
        tx = self.atm.deposit(1200, "deposit-1")
        self.assertEqual(tx.status, TransactionStatus.COMPLETED)
        self.assertEqual(self.bank.account_balance("A1"), 11_200)
        self.assertEqual(self.coordinator.deposit_box_value, 1200)
        self.assertEqual(self.inventory.snapshot(), cash_before)
        self.assertIs(self.coordinator.repository.history[-1], tx)

    def test_simulated_failure_rolls_back_withdrawal_and_deposit(self):
        self.login()
        cash_before = self.inventory.snapshot()
        withdraw = self.atm.withdraw(1000, "fault-withdraw",
                                     FailurePoint.AFTER_ACCOUNT_UPDATE)
        self.assertEqual(withdraw.status, TransactionStatus.FAILED)
        self.assertEqual(withdraw.failure_reason, SimulatedFailure.__name__)
        self.assertEqual(self.bank.account_balance("A1"), 10_000)
        self.assertEqual(self.inventory.snapshot(), cash_before)

        deposit = self.atm.deposit(500, "fault-deposit",
                                   FailurePoint.AFTER_ACCOUNT_UPDATE)
        self.assertEqual(deposit.status, TransactionStatus.FAILED)
        self.assertEqual(self.bank.account_balance("A1"), 10_000)
        self.assertEqual(self.coordinator.deposit_box_value, 0)

    def test_idempotent_replay_and_conflicting_key(self):
        self.login()
        first = self.atm.withdraw(1000, "same-key")
        cash_after_first = self.inventory.snapshot()
        second = self.atm.withdraw(1000, "same-key")
        self.assertIs(first, second)
        self.assertEqual(len(self.coordinator.repository.history), 1)
        self.assertEqual(self.bank.account_balance("A1"), 9000)
        self.assertEqual(self.inventory.snapshot(), cash_after_first)
        with self.assertRaises(IdempotencyConflict):
            self.atm.withdraw(500, "same-key")

    def test_concurrent_idempotent_replay_commits_once(self):
        atms = [self.login(ATM(self.bank, self.auth, self.coordinator)) for _ in range(2)]
        barrier = threading.Barrier(2)
        results = []
        guard = threading.Lock()

        def withdraw(atm):
            barrier.wait()
            transaction = atm.withdraw(500, "one-logical-withdrawal")
            with guard:
                results.append(transaction)

        threads = [threading.Thread(target=withdraw, args=(atm,)) for atm in atms]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=3)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertIs(results[0], results[1])
        self.assertEqual(len(self.coordinator.repository.history), 1)
        self.assertEqual(self.bank.account_balance("A1"), 9500)

    def test_account_ownership_is_verified(self):
        other = Account("A2", 9000)
        self.bank.add_account(other)
        forged = Card.create("C2", "A2", "1234")
        # A card can only operate on its registered owner through its own ATM session.
        self.login()
        with self.assertRaises(AuthorizationError):
            self.coordinator.transact(forged, TransactionType.WITHDRAWAL, 100, "forged")
        self.assertEqual(self.bank.account_balance("A2"), 9000)

    def test_cancel_and_eject_terminate_session(self):
        self.atm.insert_card("C1")
        returned = self.atm.eject_card()
        self.assertIs(returned, self.card)
        self.assertEqual(self.atm.state, ATMStateName.IDLE)
        self.login()
        self.atm.cancel_transaction()
        self.assertEqual(self.atm.state, ATMStateName.IDLE)
        self.assertIsNone(self.atm.inserted_card_id)
        with self.assertRaises(InvalidStateTransition):
            self.atm.balance_inquiry()

    def test_sessions_are_isolated_but_bank_is_shared(self):
        second = ATM(self.bank, self.auth, self.coordinator)
        self.login(self.atm)
        second.insert_card("C1")
        self.assertEqual(second.state, ATMStateName.CARD_INSERTED)
        with self.assertRaises(InvalidStateTransition):
            second.balance_inquiry()
        self.assertEqual(self.atm.balance_inquiry(), 10_000)
        second.cancel_transaction()

    def test_concurrent_withdrawals_prevent_double_spending(self):
        self.account._balance = 1000
        atms = [ATM(self.bank, AuthenticationService(), self.coordinator) for _ in range(2)]
        for atm in atms:
            self.login(atm)
        barrier = threading.Barrier(2)
        results = []
        result_lock = threading.Lock()

        def withdraw(index):
            barrier.wait()
            result = atms[index].withdraw(800, f"concurrent-{index}")
            with result_lock:
                results.append(result)

        threads = [threading.Thread(target=withdraw, args=(i,)) for i in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=3)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(sum(tx.status is TransactionStatus.COMPLETED for tx in results), 1)
        self.assertEqual(sum(tx.status is TransactionStatus.FAILED for tx in results), 1)
        self.assertEqual(self.bank.account_balance("A1"), 200)
        self.assertEqual(self.inventory.valuation(), sum(
            denomination * count for denomination, count in {2000: 3, 500: 8, 200: 10, 100: 20}.items()) - 800)

    def test_concurrent_access_to_shared_cash_inventory(self):
        bank = BankService()
        accounts = [Account("X", 1000), Account("Y", 1000)]
        cards = [Card.create("CX", "X", "1111"), Card.create("CY", "Y", "2222")]
        for account, card in zip(accounts, cards):
            bank.add_account(account)
            bank.add_card(card)
        inventory = CashInventory({500: 2})
        coordinator = TransactionCoordinator(bank, inventory)
        atms = [ATM(bank, AuthenticationService(), coordinator) for _ in range(2)]
        for atm, card in zip(atms, cards):
            atm.insert_card(card.card_id)
            atm.authenticate("1111" if card.card_id == "CX" else "2222")
        barrier = threading.Barrier(2)
        results = []

        def withdraw(index):
            barrier.wait()
            results.append(atms[index].withdraw(1000, f"cash-race-{index}"))

        threads = [threading.Thread(target=withdraw, args=(i,)) for i in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=3)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(sum(tx.status is TransactionStatus.COMPLETED for tx in results), 1)
        self.assertEqual(inventory.valuation(), 0)
        self.assertEqual(sum(bank.account_balance(a.account_id) for a in accounts), 1000)

    def test_inventory_validation_and_transaction_history_order(self):
        with self.assertRaises(ValidationError):
            CashInventory({0: 3})
        with self.assertRaises(ValidationError):
            CashInventory({100: -1})
        self.login()
        tx1 = self.atm.deposit(100, "hist-1")
        tx2 = self.atm.withdraw(200, "hist-2")
        self.assertEqual([tx.transaction_id for tx in self.coordinator.repository.history],
                         [tx1.transaction_id, tx2.transaction_id])
        self.assertNotIn("1234", repr(self.coordinator.repository.history))


if __name__ == "__main__":
    unittest.main()
