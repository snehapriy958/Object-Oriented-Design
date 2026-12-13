"""Deterministic tests for the vending machine state transitions."""

import unittest

from vending_machine import (
    DispensingState, HasMoneyState, IdleState, InsufficientBalanceError,
    InvalidMoneyError, InvalidOperationError, Inventory, MachineEmptyError,
    OutOfStockState, Product, ProductNotFoundError, ProductUnavailableError,
    VendingMachine,
)


SODA = Product("SODA", "Sparkling water", 40)
CHIPS = Product("CHIPS", "Potato chips", 30)


def machine_with_stock(soda: int = 2, chips: int = 1) -> VendingMachine:
    inventory = Inventory()
    if soda:
        inventory.refill(SODA, soda)
    if chips:
        inventory.refill(CHIPS, chips)
    return VendingMachine(inventory)


class VendingMachineTests(unittest.TestCase):
    def test_initial_idle_state_and_product_display(self):
        machine = machine_with_stock()
        self.assertEqual(machine.state_name, "Idle")
        self.assertEqual([(product.product_id, quantity)
                          for product, quantity in machine.display_products()],
                         [("CHIPS", 1), ("SODA", 2)])

    def test_initial_empty_inventory_state(self):
        machine = VendingMachine()
        self.assertEqual(machine.state_name, "OutOfStock")
        with self.assertRaises(MachineEmptyError):
            machine.select_product("anything")
        with self.assertRaises(InvalidOperationError):
            machine.insert_money(10)

    def test_valid_money_and_state_transition(self):
        machine = machine_with_stock()
        machine.insert_money(20)
        self.assertEqual(machine.balance, 20)
        self.assertEqual(machine.state_name, "HasMoney")

    def test_zero_negative_and_non_integer_money_rejected_without_change(self):
        machine = machine_with_stock()
        for amount in (0, -1, 1.5, True):
            with self.subTest(amount=amount):
                with self.assertRaises(InvalidMoneyError):
                    machine.insert_money(amount)
        self.assertEqual(machine.balance, 0)
        self.assertEqual(machine.state_name, "Idle")

    def test_multiple_insertions_accumulate(self):
        machine = machine_with_stock()
        machine.insert_money(10)
        machine.insert_money(30)
        self.assertEqual(machine.balance, 40)
        self.assertEqual(machine.state_name, "HasMoney")

    def test_successful_purchase_returns_change_and_decrements_stock(self):
        machine = machine_with_stock(soda=2, chips=0)
        machine.insert_money(50)
        change = machine.select_product("SODA")
        self.assertEqual(change, 10)
        self.assertEqual(machine.last_dispensed_product, SODA)
        self.assertEqual(machine.inventory.stock_for("SODA"), 1)
        self.assertEqual(machine.balance, 0)
        self.assertEqual(machine.state_name, "Idle")

    def test_exact_payment_returns_zero_change(self):
        machine = machine_with_stock(soda=2, chips=0)
        machine.insert_money(40)
        self.assertEqual(machine.select_product("SODA"), 0)
        self.assertEqual(machine.balance, 0)

    def test_insufficient_balance_preserves_money_and_stock(self):
        machine = machine_with_stock(soda=2, chips=0)
        machine.insert_money(20)
        with self.assertRaises(InsufficientBalanceError):
            machine.select_product("SODA")
        self.assertEqual(machine.balance, 20)
        self.assertEqual(machine.inventory.stock_for("SODA"), 2)
        self.assertEqual(machine.state_name, "HasMoney")
        machine.insert_money(20)
        self.assertEqual(machine.select_product("SODA"), 0)
        self.assertEqual(machine.inventory.stock_for("SODA"), 1)

    def test_invalid_and_unavailable_selection_preserve_balance(self):
        machine = machine_with_stock(soda=1, chips=1)
        machine.insert_money(100)
        with self.assertRaises(ProductNotFoundError):
            machine.select_product("MISSING")
        self.assertEqual(machine.balance, 100)
        self.assertEqual(machine.inventory.stock_for("SODA"), 1)
        machine.inventory.dispense("SODA")  # simulate stock exhausted before selection
        with self.assertRaises(ProductUnavailableError):
            machine.select_product("SODA")
        self.assertEqual(machine.balance, 100)
        self.assertEqual(machine.state_name, "HasMoney")

    def test_cancellation_refunds_full_balance_and_resets(self):
        machine = machine_with_stock()
        machine.insert_money(60)
        machine.insert_money(40)
        refund = machine.cancel_transaction()
        self.assertEqual(refund, 100)
        self.assertEqual(machine.balance, 0)
        self.assertEqual(machine.state_name, "Idle")

    def test_cancel_without_active_transaction_is_invalid(self):
        machine = machine_with_stock()
        with self.assertRaises(InvalidOperationError):
            machine.cancel_transaction()

    def test_inventory_never_becomes_negative(self):
        machine = machine_with_stock(soda=1, chips=0)
        machine.insert_money(80)
        machine.select_product("SODA")
        self.assertEqual(machine.inventory.stock_for("SODA"), 0)
        self.assertEqual(machine.state_name, "OutOfStock")
        with self.assertRaises(MachineEmptyError):
            machine.select_product("SODA")
        self.assertEqual(machine.inventory.stock_for("SODA"), 0)

    def test_last_unit_transitions_to_out_of_stock_and_refill_to_idle(self):
        machine = machine_with_stock(soda=1, chips=0)
        machine.insert_money(40)
        machine.select_product("SODA")
        self.assertEqual(machine.state_name, "OutOfStock")
        with self.assertRaises(MachineEmptyError):
            machine.select_product("SODA")
        machine.refill(SODA, 2)
        self.assertEqual(machine.state_name, "Idle")
        self.assertEqual(machine.inventory.stock_for("SODA"), 2)

    def test_one_product_out_of_stock_is_not_entire_machine_empty(self):
        machine = machine_with_stock(soda=1, chips=1)
        machine.inventory.dispense("SODA")
        self.assertEqual(machine.state_name, "Idle")
        machine.insert_money(40)
        with self.assertRaises(ProductUnavailableError):
            machine.select_product("SODA")
        self.assertEqual(machine.balance, 40)
        self.assertEqual(machine.inventory.stock_for("CHIPS"), 1)
        self.assertEqual(machine.state_name, "HasMoney")

    def test_refill_validation_is_atomic(self):
        inventory = Inventory()
        machine = VendingMachine(inventory)
        with self.assertRaises(ValueError):
            machine.refill(SODA, 0)
        self.assertEqual(machine.state_name, "OutOfStock")
        self.assertEqual(machine.inventory.display_products(), [])
        machine.refill(SODA, 1)
        with self.assertRaises(ValueError):
            machine.refill(Product("SODA", "Other soda", 50), 2)
        self.assertEqual(machine.inventory.stock_for("SODA"), 1)

    def test_invalid_state_operations(self):
        machine = machine_with_stock()
        with self.assertRaises(InvalidOperationError):
            machine.select_product("SODA")
        machine.insert_money(1)
        with self.assertRaises(InvalidOperationError):
            machine.refill(SODA, 1)
        # Dispensing is synchronous and only exists briefly inside selection.
        # Its state class still rejects unrelated externally delegated actions.
        dispensing = DispensingState()
        with self.assertRaises(InvalidOperationError):
            dispensing.insert_money(machine, 1)
        with self.assertRaises(InvalidOperationError):
            dispensing.cancel(machine)
        with self.assertRaises(InvalidOperationError):
            dispensing.select_product(machine, "SODA")

    def test_multiple_consecutive_transactions(self):
        machine = machine_with_stock(soda=2, chips=1)
        machine.insert_money(40)
        self.assertEqual(machine.select_product("SODA"), 0)
        self.assertEqual(machine.state_name, "Idle")
        machine.insert_money(30)
        self.assertEqual(machine.select_product("CHIPS"), 0)
        self.assertEqual(machine.state_name, "Idle")
        self.assertEqual(machine.balance, 0)
        self.assertEqual(machine.inventory.stock_for("SODA"), 1)
        self.assertEqual(machine.inventory.stock_for("CHIPS"), 0)

    def test_state_classes_are_independent_and_polymorphic(self):
        machine = machine_with_stock()
        self.assertIsInstance(machine._state, IdleState)
        machine.insert_money(10)
        self.assertIsInstance(machine._state, HasMoneyState)
        self.assertIsInstance(VendingMachine()._state, OutOfStockState)

    def test_transaction_and_inventory_invariants(self):
        machine = machine_with_stock(soda=1, chips=1)
        for amount in (10, 30):
            machine.insert_money(amount)
        before = machine.inventory.stock_for("SODA")
        machine.select_product("SODA")
        self.assertEqual(machine.balance, 0)
        self.assertEqual(machine.inventory.stock_for("SODA"), before - 1)
        self.assertGreaterEqual(machine.inventory.stock_for("SODA"), 0)
        self.assertEqual(machine.state_name, "Idle")


if __name__ == "__main__":
    unittest.main()
