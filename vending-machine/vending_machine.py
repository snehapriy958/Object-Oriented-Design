"""Synchronous, in-memory vending machine implemented with State objects."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Dict, Optional


class VendingMachineError(Exception):
    """Base class for expected vending machine errors."""


class InvalidOperationError(VendingMachineError):
    """Raised when an operation is not valid in the active state."""


class InvalidMoneyError(VendingMachineError):
    """Raised when inserted money is not a positive integer amount."""


class ProductNotFoundError(VendingMachineError):
    """Raised when a product ID is not configured in inventory."""


class ProductUnavailableError(VendingMachineError):
    """Raised when one configured product has no units remaining."""


class MachineEmptyError(VendingMachineError):
    """Raised when the entire machine has no units available."""


class InsufficientBalanceError(VendingMachineError):
    """Raised when the current balance is below the selected price."""


@dataclass(frozen=True)
class Product:
    """A vendable product with a stable ID and price in integer INR units."""

    product_id: str
    name: str
    price: int

    def __post_init__(self) -> None:
        if not self.product_id or not self.product_id.strip():
            raise ValueError("Product ID cannot be empty.")
        if not self.name or not self.name.strip():
            raise ValueError("Product name cannot be empty.")
        if isinstance(self.price, bool) or not isinstance(self.price, int) or self.price <= 0:
            raise ValueError("Product price must be a positive integer amount.")
        object.__setattr__(self, "product_id", self.product_id.strip())
        object.__setattr__(self, "name", self.name.strip())


class Inventory:
    """Owns product definitions and integer stock counts."""

    def __init__(self) -> None:
        self._products: Dict[str, Product] = {}
        self._stock: Dict[str, int] = {}
        self._total_units = 0

    def refill(self, product: Product, quantity: int) -> None:
        """Add stock, registering a new product or matching an existing one."""
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
            raise ValueError("Refill quantity must be a positive integer.")
        existing = self._products.get(product.product_id)
        if existing is not None and existing != product:
            raise ValueError("Product ID already exists with different product details.")
        self._products.setdefault(product.product_id, product)
        self._stock[product.product_id] = self._stock.get(product.product_id, 0) + quantity
        self._total_units += quantity

    def get_product(self, product_id: str) -> Product:
        """Look up a configured product or raise a domain-specific error."""
        try:
            return self._products[product_id.strip()]
        except KeyError as error:
            raise ProductNotFoundError(f"Product {product_id!r} is not configured.") from error

    def stock_for(self, product_id: str) -> int:
        product = self.get_product(product_id)
        return self._stock[product.product_id]

    def is_available(self, product_id: str) -> bool:
        return self.stock_for(product_id) > 0

    @property
    def is_empty(self) -> bool:
        return self._total_units == 0

    def dispense(self, product_id: str) -> Product:
        """Decrement one available unit and return its product definition."""
        product = self.get_product(product_id)
        if self._stock[product.product_id] <= 0:
            raise ProductUnavailableError(f"{product.name} is out of stock.")
        self._stock[product.product_id] -= 1
        self._total_units -= 1
        return product

    def display_products(self) -> list[tuple[Product, int]]:
        """Return products and stock counts in product ID order."""
        return [(self._products[product_id], self._stock[product_id])
                for product_id in sorted(self._products)]


class VendingMachineState(ABC):
    """Abstract interface for operations whose behavior depends on state."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable state name."""

    def insert_money(self, machine: VendingMachine, amount: int) -> None:
        raise InvalidOperationError(f"Cannot insert money while machine is {self.name}.")

    def select_product(self, machine: VendingMachine, product_id: str) -> int:
        raise InvalidOperationError(f"Cannot select a product while machine is {self.name}.")

    def cancel(self, machine: VendingMachine) -> int:
        raise InvalidOperationError(f"Cannot cancel while machine is {self.name}.")

    def refill(self, machine: VendingMachine, product: Product, quantity: int) -> None:
        raise InvalidOperationError(f"Cannot refill while machine is {self.name}.")

    def dispense(self, machine: VendingMachine, product: Product) -> int:
        raise InvalidOperationError(f"Cannot dispense while machine is {self.name}.")


class IdleState(VendingMachineState):
    @property
    def name(self) -> str:
        return "Idle"

    def insert_money(self, machine: VendingMachine, amount: int) -> None:
        machine._validate_money(amount)
        machine._accept_money(amount)
        machine._set_state(HasMoneyState())

    def refill(self, machine: VendingMachine, product: Product, quantity: int) -> None:
        machine.inventory.refill(product, quantity)


class HasMoneyState(VendingMachineState):
    @property
    def name(self) -> str:
        return "HasMoney"

    def insert_money(self, machine: VendingMachine, amount: int) -> None:
        machine._validate_money(amount)
        machine._accept_money(amount)

    def select_product(self, machine: VendingMachine, product_id: str) -> int:
        if machine.inventory.is_empty:
            raise MachineEmptyError("The machine has no products in stock.")
        product = machine.inventory.get_product(product_id)
        if not machine.inventory.is_available(product.product_id):
            raise ProductUnavailableError(f"{product.name} is out of stock.")
        if machine.balance < product.price:
            raise InsufficientBalanceError(
                f"Insert INR {product.price - machine.balance} more for {product.name}.")
        return machine._begin_dispensing(product)

    def cancel(self, machine: VendingMachine) -> int:
        return machine._refund_transaction()


class DispensingState(VendingMachineState):
    @property
    def name(self) -> str:
        return "Dispensing"

    def dispense(self, machine: VendingMachine, product: Product) -> int:
        """Synchronously dispense one unit, settle change and choose next state."""
        change = machine.balance - product.price
        dispensed_product = machine.inventory.dispense(product.product_id)
        machine._last_dispensed_product = dispensed_product
        machine._balance = 0
        if machine.inventory.is_empty:
            machine._set_state(OutOfStockState())
        else:
            machine._set_state(IdleState())
        return change


class OutOfStockState(VendingMachineState):
    @property
    def name(self) -> str:
        return "OutOfStock"

    def select_product(self, machine: VendingMachine, product_id: str) -> int:
        raise MachineEmptyError("The machine is out of stock; no product can be selected.")

    def refill(self, machine: VendingMachine, product: Product, quantity: int) -> None:
        machine.inventory.refill(product, quantity)
        machine._set_state(IdleState())


class VendingMachine:
    """Context that delegates operations to its current state object."""

    def __init__(self, inventory: Optional[Inventory] = None) -> None:
        self.inventory = inventory or Inventory()
        self._balance = 0
        self._last_dispensed_product: Optional[Product] = None
        self._state: VendingMachineState = (
            OutOfStockState() if self.inventory.is_empty else IdleState())

    @property
    def state_name(self) -> str:
        return self._state.name

    @property
    def balance(self) -> int:
        return self._balance

    @property
    def last_dispensed_product(self) -> Optional[Product]:
        return self._last_dispensed_product

    def display_products(self) -> list[tuple[Product, int]]:
        """Display inventory without altering the current transaction."""
        return self.inventory.display_products()

    def insert_money(self, amount: int) -> None:
        self._state.insert_money(self, amount)

    def select_product(self, product_id: str) -> int:
        """Select and synchronously dispense; return change in integer INR."""
        return self._state.select_product(self, product_id)

    def cancel_transaction(self) -> int:
        """Cancel the active transaction and return its full inserted balance."""
        return self._state.cancel(self)

    def refill(self, product: Product, quantity: int) -> None:
        """Refill inventory through the active state's permitted transition."""
        self._state.refill(self, product, quantity)

    def _validate_money(self, amount: int) -> None:
        if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
            raise InvalidMoneyError("Inserted money must be a positive integer amount.")

    def _accept_money(self, amount: int) -> None:
        self._balance += amount

    def _set_state(self, state: VendingMachineState) -> None:
        self._state = state

    def _begin_dispensing(self, product: Product) -> int:
        self._set_state(DispensingState())
        try:
            return self._state.dispense(self, product)
        except Exception:
            # Logical inventory errors leave the customer's balance recoverable.
            self._set_state(HasMoneyState())
            raise

    def _refund_transaction(self) -> int:
        refund = self._balance
        self._balance = 0
        self._set_state(IdleState())
        return refund
