"""Educational food delivery domain with simulated payments and notifications."""

from __future__ import annotations

import math
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Callable, Optional, Sequence
from uuid import uuid4


class FoodDeliveryError(Exception):
    """Base class for food delivery domain errors."""


class ValidationError(FoodDeliveryError):
    """Input or requested state transition is invalid."""


class NotFoundError(FoodDeliveryError):
    """A requested entity does not exist."""


class AuthorizationError(FoodDeliveryError):
    """The actor is not authorized to perform the requested action."""


class IdempotencyConflict(FoodDeliveryError):
    """An idempotency key was reused with different request data."""


class PaymentError(FoodDeliveryError):
    """A simulated payment or refund operation failed."""


class FoodCategory(Enum):
    STARTERS = "starters"
    MAINS = "mains"
    DESSERTS = "desserts"
    BEVERAGES = "beverages"


class OrderStatus(Enum):
    CREATED = "created"
    PAYMENT_PENDING = "payment_pending"
    PAYMENT_FAILED = "payment_failed"
    PLACED = "placed"
    ACCEPTED = "accepted"
    PREPARING = "preparing"
    READY_FOR_PICKUP = "ready_for_pickup"
    PICKED_UP = "picked_up"
    OUT_FOR_DELIVERY = "out_for_delivery"
    DELIVERED = "delivered"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class ActorRole(Enum):
    SYSTEM = "system"
    CUSTOMER = "customer"
    RESTAURANT = "restaurant"
    DELIVERY_PARTNER = "delivery_partner"


class PaymentStatus(Enum):
    PROCESSING = "processing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class RefundStatus(Enum):
    PROCESSING = "processing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class CompensationStatus(Enum):
    NOT_REQUIRED = "not_required"
    PENDING = "pending"
    COMPLETED = "completed"
    REQUIRED = "required"


class DomainEventType(Enum):
    ORDER_PLACED = "OrderPlaced"
    PAYMENT_FAILED = "PaymentFailed"
    ORDER_ACCEPTED = "OrderAccepted"
    ORDER_REJECTED = "OrderRejected"
    ORDER_PREPARING = "OrderPreparing"
    ORDER_READY = "OrderReady"
    DELIVERY_PARTNER_ASSIGNED = "DeliveryPartnerAssigned"
    ORDER_PICKED_UP = "OrderPickedUp"
    ORDER_DELIVERED = "OrderDelivered"
    ORDER_CANCELLED = "OrderCancelled"
    REFUND_COMPLETED = "RefundCompleted"
    REFUND_FAILED = "RefundFailed"


class PlacementFailurePoint(Enum):
    AFTER_PAYMENT_SUCCESS = "after_payment_success"


@dataclass(frozen=True)
class Location:
    """Integer-grid coordinate; one unit is treated as one kilometre for estimates."""

    x: int
    y: int

    def __post_init__(self) -> None:
        if any(isinstance(value, bool) or not isinstance(value, int)
               for value in (self.x, self.y)):
            raise ValidationError("Location coordinates must be integer grid units.")

    def distance_squared(self, other: "Location") -> int:
        return (self.x - other.x) ** 2 + (self.y - other.y) ** 2

    def distance_units_ceil(self, other: "Location") -> int:
        squared = self.distance_squared(other)
        floor = math.isqrt(squared)
        return floor if floor * floor == squared else floor + 1


@dataclass(frozen=True)
class Customer:
    customer_id: str
    name: str
    location: Location

    def __post_init__(self) -> None:
        _validate_identifier(self.customer_id, "Customer ID")
        _validate_identifier(self.name, "Customer name")
        if not isinstance(self.location, Location):
            raise ValidationError("Customer location is required.")


@dataclass
class MenuItem:
    item_id: str
    restaurant_id: str
    name: str
    category: FoodCategory
    unit_price_minor: int
    available: bool = True

    def __post_init__(self) -> None:
        _validate_identifier(self.item_id, "Menu item ID")
        _validate_identifier(self.restaurant_id, "Restaurant ID")
        _validate_identifier(self.name, "Menu item name")
        if not isinstance(self.category, FoodCategory):
            raise ValidationError("Unknown food category.")
        _validate_money(self.unit_price_minor, allow_zero=False)
        if not isinstance(self.available, bool):
            raise ValidationError("Menu item availability must be boolean.")


@dataclass
class Menu:
    restaurant_id: str
    _items: dict[str, MenuItem] = field(default_factory=dict)

    @property
    def items(self) -> tuple[MenuItem, ...]:
        return tuple(self._items.values())


@dataclass
class Restaurant:
    restaurant_id: str
    name: str
    location: Location
    available: bool = True
    menu: Menu = field(init=False)

    def __post_init__(self) -> None:
        _validate_identifier(self.restaurant_id, "Restaurant ID")
        _validate_identifier(self.name, "Restaurant name")
        if not isinstance(self.location, Location):
            raise ValidationError("Restaurant location is required.")
        if not isinstance(self.available, bool):
            raise ValidationError("Restaurant availability must be boolean.")
        self.menu = Menu(self.restaurant_id)


@dataclass(frozen=True)
class CartItem:
    item_id: str
    quantity: int


@dataclass
class Cart:
    cart_id: str
    customer_id: str
    restaurant_id: Optional[str] = None
    _items: dict[str, int] = field(default_factory=dict)
    checkout_order_id: Optional[str] = None
    _checkout_signatures: dict[str, tuple] = field(default_factory=dict)

    @property
    def items(self) -> tuple[CartItem, ...]:
        return tuple(CartItem(item_id, quantity) for item_id, quantity in self._items.items())


@dataclass(frozen=True)
class OrderItem:
    item_id: str
    name: str
    category: FoodCategory
    unit_price_minor: int
    quantity: int

    @property
    def line_total_minor(self) -> int:
        return self.unit_price_minor * self.quantity


class DiscountStrategy(ABC):
    """Calculates a nonnegative discount against an item subtotal."""

    @abstractmethod
    def discount_minor(self, subtotal_minor: int) -> int:
        """Return a discount no larger than subtotal."""


class NoDiscount(DiscountStrategy):
    def discount_minor(self, subtotal_minor: int) -> int:
        return 0


class FixedAmountDiscount(DiscountStrategy):
    def __init__(self, amount_minor: int) -> None:
        _validate_money(amount_minor, allow_zero=True)
        self.amount_minor = amount_minor

    def discount_minor(self, subtotal_minor: int) -> int:
        return min(self.amount_minor, subtotal_minor)


class PercentageDiscount(DiscountStrategy):
    """Percentage is integer basis points (100 bps is one percent)."""

    def __init__(self, basis_points: int) -> None:
        if isinstance(basis_points, bool) or not isinstance(basis_points, int) or not 0 <= basis_points <= 10_000:
            raise ValidationError("Discount basis points must be between 0 and 10000.")
        self.basis_points = basis_points

    def discount_minor(self, subtotal_minor: int) -> int:
        return min(subtotal_minor,
                   (subtotal_minor * self.basis_points + 5_000) // 10_000)


class MinimumOrderDiscount(DiscountStrategy):
    def __init__(self, minimum_minor: int, discount_minor: int) -> None:
        _validate_money(minimum_minor, allow_zero=True)
        _validate_money(discount_minor, allow_zero=True)
        self.minimum_minor = minimum_minor
        self.amount_minor = discount_minor

    def discount_minor(self, subtotal_minor: int) -> int:
        return min(self.amount_minor, subtotal_minor) if subtotal_minor >= self.minimum_minor else 0


@dataclass(frozen=True)
class PriceBreakdown:
    item_subtotal_minor: int
    discount_minor: int
    taxable_subtotal_minor: int
    tax_minor: int
    delivery_fee_minor: int
    platform_fee_minor: int
    distance_units: int

    @property
    def total_minor(self) -> int:
        return (self.taxable_subtotal_minor + self.tax_minor + self.delivery_fee_minor
                + self.platform_fee_minor)


class PricingStrategy(ABC):
    """Pricing policy abstraction applied once to produce an order snapshot."""

    @abstractmethod
    def quote(self, items: Sequence[OrderItem], restaurant: Restaurant,
              customer: Customer) -> PriceBreakdown:
        """Calculate exact minor-unit subtotal, discount, tax and fees."""


class StandardPricingStrategy(PricingStrategy):
    """Discount → tax on discounted subtotal → delivery fee → platform fee."""

    def __init__(self, discount: Optional[DiscountStrategy] = None,
                 tax_basis_points: int = 0, base_delivery_fee_minor: int = 0,
                 per_distance_unit_minor: int = 0, platform_fee_minor: int = 0) -> None:
        for amount in (base_delivery_fee_minor, per_distance_unit_minor, platform_fee_minor):
            _validate_money(amount, allow_zero=True)
        if isinstance(tax_basis_points, bool) or not isinstance(tax_basis_points, int) \
                or not 0 <= tax_basis_points <= 100_000:
            raise ValidationError("Tax basis points must be a nonnegative integer.")
        self.discount = discount or NoDiscount()
        self.tax_basis_points = tax_basis_points
        self.base_delivery_fee_minor = base_delivery_fee_minor
        self.per_distance_unit_minor = per_distance_unit_minor
        self.platform_fee_minor = platform_fee_minor

    def quote(self, items: Sequence[OrderItem], restaurant: Restaurant,
              customer: Customer) -> PriceBreakdown:
        if not items:
            raise ValidationError("Cannot price an empty order.")
        subtotal = sum(item.line_total_minor for item in items)
        discount = self.discount.discount_minor(subtotal)
        if isinstance(discount, bool) or not isinstance(discount, int) or not 0 <= discount <= subtotal:
            raise ValidationError("Discount strategy returned an invalid amount.")
        taxable = subtotal - discount
        tax = (taxable * self.tax_basis_points + 5_000) // 10_000
        distance_units = restaurant.location.distance_units_ceil(customer.location)
        delivery = self.base_delivery_fee_minor + self.per_distance_unit_minor * distance_units
        breakdown = PriceBreakdown(subtotal, discount, taxable, tax, delivery,
                                   self.platform_fee_minor, distance_units)
        if breakdown.total_minor < 0:
            raise ValidationError("Final payable amount cannot be negative.")
        return breakdown


class CustomerRepository:
    def __init__(self) -> None:
        self._customers: dict[str, Customer] = {}

    def get(self, customer_id: str) -> Customer:
        try:
            return self._customers[customer_id]
        except KeyError as error:
            raise NotFoundError(f"Unknown customer {customer_id}.") from error


class RestaurantRepository:
    def __init__(self) -> None:
        self._restaurants: dict[str, Restaurant] = {}

    def get(self, restaurant_id: str) -> Restaurant:
        try:
            return self._restaurants[restaurant_id]
        except KeyError as error:
            raise NotFoundError(f"Unknown restaurant {restaurant_id}.") from error


class CustomerService:
    def __init__(self, repository: CustomerRepository,
                 domain_lock: Optional[threading.RLock] = None) -> None:
        self.repository = repository
        self._lock = domain_lock or threading.RLock()

    def register(self, customer_id: str, name: str, location: Location) -> Customer:
        customer = Customer(customer_id.strip(), name.strip(), location)
        with self._lock:
            if customer.customer_id in self.repository._customers:
                raise ValidationError(f"Customer {customer.customer_id} already exists.")
            self.repository._customers[customer.customer_id] = customer
            return customer


class RestaurantService:
    def __init__(self, restaurants: RestaurantRepository,
                 domain_lock: Optional[threading.RLock] = None) -> None:
        self.restaurants = restaurants
        self._lock = domain_lock or threading.RLock()

    def register(self, restaurant_id: str, name: str, location: Location) -> Restaurant:
        restaurant = Restaurant(restaurant_id.strip(), name.strip(), location)
        with self._lock:
            if restaurant.restaurant_id in self.restaurants._restaurants:
                raise ValidationError(f"Restaurant {restaurant.restaurant_id} already exists.")
            self.restaurants._restaurants[restaurant.restaurant_id] = restaurant
            return restaurant

    def set_available(self, restaurant_id: str, available: bool) -> None:
        if not isinstance(available, bool):
            raise ValidationError("Restaurant availability must be boolean.")
        with self._lock:
            self.restaurants.get(restaurant_id).available = available

    def discover(self, category: Optional[FoodCategory] = None) -> tuple[Restaurant, ...]:
        with self._lock:
            results = []
            for restaurant in self.restaurants._restaurants.values():
                if restaurant.available and (category is None or any(
                        item.available and item.category is category
                        for item in restaurant.menu._items.values())):
                    results.append(restaurant)
            return tuple(results)


class MenuService:
    def __init__(self, restaurants: RestaurantRepository,
                 domain_lock: Optional[threading.RLock] = None) -> None:
        self.restaurants = restaurants
        self._lock = domain_lock or threading.RLock()

    def add_item(self, restaurant_id: str, item_id: str, name: str,
                 category: FoodCategory, unit_price_minor: int,
                 available: bool = True) -> MenuItem:
        item = MenuItem(item_id.strip(), restaurant_id.strip(), name.strip(),
                        category, unit_price_minor, available)
        with self._lock:
            restaurant = self.restaurants.get(restaurant_id)
            if item.item_id in restaurant.menu._items:
                raise ValidationError(f"Menu item {item.item_id} already exists.")
            restaurant.menu._items[item.item_id] = item
            return item

    def update_price(self, restaurant_id: str, item_id: str, price_minor: int) -> None:
        _validate_money(price_minor, allow_zero=False)
        with self._lock:
            item = self._get_item(restaurant_id, item_id)
            item.unit_price_minor = price_minor

    def set_item_available(self, restaurant_id: str, item_id: str, available: bool) -> None:
        if not isinstance(available, bool):
            raise ValidationError("Menu item availability must be boolean.")
        with self._lock:
            self._get_item(restaurant_id, item_id).available = available

    def _get_item(self, restaurant_id: str, item_id: str) -> MenuItem:
        restaurant = self.restaurants.get(restaurant_id)
        try:
            return restaurant.menu._items[item_id]
        except KeyError as error:
            raise NotFoundError(f"Unknown menu item {item_id}.") from error


class CartService:
    def __init__(self, customers: CustomerRepository, restaurants: RestaurantRepository,
                 domain_lock: threading.RLock) -> None:
        self.customers = customers
        self.restaurants = restaurants
        self._lock = domain_lock
        self._carts: dict[str, Cart] = {}

    def cart_for(self, customer_id: str) -> Cart:
        with self._lock:
            self.customers.get(customer_id)
            return self._carts.setdefault(customer_id, Cart(str(uuid4()), customer_id))

    def add_item(self, customer_id: str, restaurant_id: str,
                 item_id: str, quantity: int = 1) -> Cart:
        _validate_quantity(quantity)
        with self._lock:
            cart = self.cart_for(customer_id)
            self._ensure_editable(cart)
            restaurant = self.restaurants.get(restaurant_id)
            if not restaurant.available:
                raise ValidationError("Restaurant is currently unavailable.")
            item = self._item(restaurant, item_id)
            if not item.available:
                raise ValidationError("Menu item is currently unavailable.")
            if cart.restaurant_id not in (None, restaurant_id):
                raise ValidationError("A cart can contain items from only one restaurant.")
            cart.restaurant_id = restaurant_id
            cart._items[item_id] = cart._items.get(item_id, 0) + quantity
            return cart

    def update_quantity(self, customer_id: str, item_id: str, quantity: int) -> Cart:
        _validate_quantity(quantity)
        with self._lock:
            cart = self.cart_for(customer_id)
            self._ensure_editable(cart)
            if item_id not in cart._items:
                raise NotFoundError(f"Item {item_id} is not in the cart.")
            cart._items[item_id] = quantity
            return cart

    def remove_item(self, customer_id: str, item_id: str) -> Cart:
        with self._lock:
            cart = self.cart_for(customer_id)
            self._ensure_editable(cart)
            if item_id not in cart._items:
                raise NotFoundError(f"Item {item_id} is not in the cart.")
            del cart._items[item_id]
            if not cart._items:
                cart.restaurant_id = None
            return cart

    def clear(self, customer_id: str) -> None:
        with self._lock:
            cart = self.cart_for(customer_id)
            self._ensure_editable(cart)
            cart._items.clear()
            cart.restaurant_id = None

    @staticmethod
    def _ensure_editable(cart: Cart) -> None:
        if cart.checkout_order_id is not None:
            raise ValidationError("Cart is locked while checkout is processing.")

    @staticmethod
    def _item(restaurant: Restaurant, item_id: str) -> MenuItem:
        try:
            return restaurant.menu._items[item_id]
        except KeyError as error:
            raise NotFoundError(f"Unknown menu item {item_id}.") from error


@dataclass(frozen=True)
class PaymentProviderResult:
    succeeded: bool
    reference: Optional[str] = None
    failure_reason: Optional[str] = None


class PaymentProvider(ABC):
    @abstractmethod
    def charge(self, idempotency_key: str, amount_minor: int) -> PaymentProviderResult:
        """Perform simulated charge."""

    @abstractmethod
    def refund(self, payment_id: str, amount_minor: int) -> PaymentProviderResult:
        """Perform simulated refund."""


@dataclass
class Payment:
    payment_id: str
    idempotency_key: str
    amount_minor: int
    status: PaymentStatus = PaymentStatus.PROCESSING
    provider_reference: Optional[str] = None
    failure_reason: Optional[str] = None
    refunded_minor: int = 0
    pending_refund_minor: int = 0
    refund_status: Optional[RefundStatus] = None


@dataclass
class Refund:
    refund_id: str
    idempotency_key: str
    payment_id: str
    amount_minor: int
    status: RefundStatus = RefundStatus.PROCESSING
    failure_reason: Optional[str] = None


class SimulatedPaymentProvider(PaymentProvider):
    """Configured deterministic charge/refund outcomes; never accesses real payments."""

    def __init__(self, charge_outcomes: Sequence[bool] = (),
                 refund_outcomes: Sequence[bool] = ()) -> None:
        self._charge_outcomes = list(charge_outcomes)
        self._refund_outcomes = list(refund_outcomes)
        self._lock = threading.Lock()
        self.charge_calls = 0
        self.refund_calls = 0

    def charge(self, idempotency_key: str, amount_minor: int) -> PaymentProviderResult:
        with self._lock:
            self.charge_calls += 1
            result = self._charge_outcomes.pop(0) if self._charge_outcomes else True
        return PaymentProviderResult(result, f"charge-{idempotency_key}" if result else None,
                                     None if result else "simulated_decline")

    def refund(self, payment_id: str, amount_minor: int) -> PaymentProviderResult:
        with self._lock:
            self.refund_calls += 1
            result = self._refund_outcomes.pop(0) if self._refund_outcomes else True
        return PaymentProviderResult(result, f"refund-{payment_id}" if result else None,
                                     None if result else "simulated_refund_failure")


class PaymentService:
    """Idempotent payment/refund processing with provider calls outside the condition lock."""

    def __init__(self, provider: PaymentProvider) -> None:
        self.provider = provider
        self._condition = threading.Condition(threading.RLock())
        self._payments_by_key: dict[str, Payment] = {}
        self._payments_by_id: dict[str, Payment] = {}
        self._refunds_by_key: dict[str, Refund] = {}

    def charge(self, amount_minor: int, idempotency_key: str) -> Payment:
        _validate_money(amount_minor, allow_zero=False)
        _validate_identifier(idempotency_key, "Payment idempotency key")
        with self._condition:
            existing = self._payments_by_key.get(idempotency_key)
            if existing is not None:
                if existing.amount_minor != amount_minor:
                    raise IdempotencyConflict("Payment key was reused with a different amount.")
                while existing.status is PaymentStatus.PROCESSING:
                    self._condition.wait()
                return existing
            payment = Payment(str(uuid4()), idempotency_key, amount_minor)
            self._payments_by_key[idempotency_key] = payment
            self._payments_by_id[payment.payment_id] = payment
        try:
            result = self.provider.charge(idempotency_key, amount_minor)
            if not isinstance(result, PaymentProviderResult):
                raise PaymentError("Provider returned an invalid charge result.")
        except Exception as error:
            result = PaymentProviderResult(False, failure_reason=type(error).__name__)
        with self._condition:
            payment.status = PaymentStatus.SUCCEEDED if result.succeeded else PaymentStatus.FAILED
            payment.provider_reference = result.reference
            payment.failure_reason = result.failure_reason
            self._condition.notify_all()
            return payment

    def refund(self, payment_id: str, amount_minor: int, idempotency_key: str) -> Refund:
        _validate_money(amount_minor, allow_zero=False)
        _validate_identifier(idempotency_key, "Refund idempotency key")
        with self._condition:
            payment = self._payments_by_id.get(payment_id)
            if payment is None:
                raise NotFoundError(f"Unknown payment {payment_id}.")
            prior = self._refunds_by_key.get(idempotency_key)
            if prior is not None:
                if (prior.payment_id, prior.amount_minor) != (payment_id, amount_minor):
                    raise IdempotencyConflict("Refund key was reused with different data.")
                while prior.status is RefundStatus.PROCESSING:
                    self._condition.wait()
                return prior
            if payment.status is not PaymentStatus.SUCCEEDED:
                raise PaymentError("Only successful payments can be refunded.")
            if payment.refunded_minor + payment.pending_refund_minor + amount_minor > payment.amount_minor:
                raise PaymentError("Refund exceeds the remaining refundable amount.")
            refund = Refund(str(uuid4()), idempotency_key, payment_id, amount_minor)
            self._refunds_by_key[idempotency_key] = refund
            payment.pending_refund_minor += amount_minor
        try:
            result = self.provider.refund(payment_id, amount_minor)
            if not isinstance(result, PaymentProviderResult):
                raise PaymentError("Provider returned an invalid refund result.")
        except Exception as error:
            result = PaymentProviderResult(False, failure_reason=type(error).__name__)
        with self._condition:
            refund.status = RefundStatus.SUCCEEDED if result.succeeded else RefundStatus.FAILED
            refund.failure_reason = result.failure_reason
            payment.refund_status = refund.status
            payment.pending_refund_minor -= amount_minor
            if result.succeeded:
                payment.refunded_minor += amount_minor
            self._condition.notify_all()
            return refund

    def payment(self, payment_id: str) -> Payment:
        with self._condition:
            try:
                return self._payments_by_id[payment_id]
            except KeyError as error:
                raise NotFoundError(f"Unknown payment {payment_id}.") from error

    @property
    def payments(self) -> tuple[Payment, ...]:
        with self._condition:
            return tuple(self._payments_by_id.values())

    @property
    def refunds(self) -> tuple[Refund, ...]:
        with self._condition:
            return tuple(self._refunds_by_key.values())


@dataclass(frozen=True)
class DomainEvent:
    event_id: str
    event_type: DomainEventType
    order_id: str
    customer_id: str
    occurred_at: datetime
    details: tuple[tuple[str, str], ...] = ()


class EventPublisher:
    """Synchronous in-memory observer hub that isolates subscriber exceptions."""

    def __init__(self) -> None:
        self._subscribers: dict[Optional[DomainEventType], list[Callable[[DomainEvent], None]]] = {}
        self._seen_ids: set[str] = set()
        self._failures: list[tuple[str, str]] = []
        self._lock = threading.RLock()

    def subscribe(self, callback: Callable[[DomainEvent], None],
                  event_type: Optional[DomainEventType] = None) -> None:
        with self._lock:
            self._subscribers.setdefault(event_type, []).append(callback)

    def publish(self, event: DomainEvent) -> bool:
        with self._lock:
            if event.event_id in self._seen_ids:
                return False
            self._seen_ids.add(event.event_id)
            callbacks = tuple(self._subscribers.get(event.event_type, ())) + tuple(
                self._subscribers.get(None, ()))
        for callback in callbacks:
            try:
                callback(event)
            except Exception as error:
                with self._lock:
                    self._failures.append((event.event_id, type(error).__name__))
        return True

    @property
    def failures(self) -> tuple[tuple[str, str], ...]:
        with self._lock:
            return tuple(self._failures)


class NotificationService:
    """Notification subscriber that stores simulated delivery records."""

    def __init__(self, fail_for: Sequence[DomainEventType] = ()) -> None:
        self.fail_for = set(fail_for)
        self._events: list[DomainEvent] = []
        self._lock = threading.RLock()

    def handle(self, event: DomainEvent) -> None:
        if event.event_type in self.fail_for:
            raise RuntimeError("Simulated notification subscriber failure.")
        with self._lock:
            self._events.append(event)

    @property
    def events(self) -> tuple[DomainEvent, ...]:
        with self._lock:
            return tuple(self._events)


@dataclass
class Order:
    order_id: str
    idempotency_key: str
    request_signature: tuple
    customer_id: str
    restaurant_id: str
    items: tuple[OrderItem, ...]
    price: PriceBreakdown
    status: OrderStatus
    created_at: datetime
    payment_id: Optional[str] = None
    delivery_assignment_id: Optional[str] = None
    compensation_status: CompensationStatus = CompensationStatus.NOT_REQUIRED


class OrderRepository:
    def __init__(self) -> None:
        self._orders: dict[str, Order] = {}
        self._by_key: dict[str, Order] = {}

    def get(self, order_id: str) -> Order:
        try:
            return self._orders[order_id]
        except KeyError as error:
            raise NotFoundError(f"Unknown order {order_id}.") from error

    def by_key(self, key: str) -> Optional[Order]:
        return self._by_key.get(key)

    def add(self, order: Order) -> None:
        if order.order_id in self._orders or order.idempotency_key in self._by_key:
            raise IdempotencyConflict("Order identifier or idempotency key already exists.")
        self._orders[order.order_id] = order
        self._by_key[order.idempotency_key] = order

    @property
    def history(self) -> tuple[Order, ...]:
        return tuple(self._orders.values())

    def for_customer(self, customer_id: str) -> tuple[Order, ...]:
        return tuple(order for order in self._orders.values()
                     if order.customer_id == customer_id)


@dataclass(frozen=True)
class OrderTransition:
    source: OrderStatus
    target: OrderStatus
    allowed_roles: frozenset[ActorRole]


class OrderService:
    """Coordinates checkout/payment and authorized order lifecycle mutations."""

    TRANSITIONS = {
        (OrderStatus.CREATED, OrderStatus.PAYMENT_PENDING): frozenset({ActorRole.SYSTEM}),
        (OrderStatus.PAYMENT_PENDING, OrderStatus.PLACED): frozenset({ActorRole.SYSTEM}),
        (OrderStatus.PAYMENT_PENDING, OrderStatus.PAYMENT_FAILED): frozenset({ActorRole.SYSTEM}),
        (OrderStatus.PAYMENT_PENDING, OrderStatus.CANCELLED): frozenset({ActorRole.CUSTOMER}),
        (OrderStatus.PLACED, OrderStatus.ACCEPTED): frozenset({ActorRole.RESTAURANT}),
        (OrderStatus.PLACED, OrderStatus.REJECTED): frozenset({ActorRole.RESTAURANT}),
        (OrderStatus.PLACED, OrderStatus.CANCELLED): frozenset({ActorRole.CUSTOMER}),
        (OrderStatus.ACCEPTED, OrderStatus.PREPARING): frozenset({ActorRole.RESTAURANT}),
        (OrderStatus.ACCEPTED, OrderStatus.CANCELLED): frozenset({ActorRole.CUSTOMER}),
        (OrderStatus.PREPARING, OrderStatus.READY_FOR_PICKUP): frozenset({ActorRole.RESTAURANT}),
        (OrderStatus.READY_FOR_PICKUP, OrderStatus.PICKED_UP): frozenset({ActorRole.DELIVERY_PARTNER}),
        (OrderStatus.READY_FOR_PICKUP, OrderStatus.CANCELLED): frozenset({ActorRole.CUSTOMER}),
        (OrderStatus.PICKED_UP, OrderStatus.OUT_FOR_DELIVERY): frozenset({ActorRole.DELIVERY_PARTNER}),
        (OrderStatus.OUT_FOR_DELIVERY, OrderStatus.DELIVERED): frozenset({ActorRole.DELIVERY_PARTNER}),
    }

    def __init__(self, customers: CustomerRepository, restaurants: RestaurantRepository,
                 carts: CartService, orders: OrderRepository, pricing: PricingStrategy,
                 payments: PaymentService, publisher: EventPublisher,
                 domain_lock: threading.RLock,
                 clock: Optional[Callable[[], datetime]] = None) -> None:
        self.customers = customers
        self.restaurants = restaurants
        self.carts = carts
        self.orders = orders
        self.pricing = pricing
        self.payments = payments
        self.publisher = publisher
        self._lock = domain_lock
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._delivery_service: Optional[DeliveryService] = None

    def bind_delivery_service(self, service: "DeliveryService") -> None:
        self._delivery_service = service

    def place_order(self, customer_id: str, idempotency_key: str,
                    failure_point: Optional[PlacementFailurePoint] = None) -> Order:
        _validate_identifier(idempotency_key, "Order idempotency key")
        if failure_point is not None and not isinstance(failure_point, PlacementFailurePoint):
            raise ValidationError("Unknown placement failure point.")
        with self._lock:
            customer = self.customers.get(customer_id)
            cart = self.carts.cart_for(customer_id)
            existing = self.orders.by_key(idempotency_key)
            if existing is not None:
                if existing.customer_id != customer_id or existing.request_signature[1] != cart.cart_id:
                    raise IdempotencyConflict("Order key belongs to another customer/cart.")
                current_payload = self._cart_payload(cart)
                stored_payload = existing.request_signature[2]
                saved = cart._checkout_signatures.get(idempotency_key)
                if current_payload[1] and current_payload != stored_payload:
                    raise IdempotencyConflict("Cart changed since this idempotent checkout request.")
                if saved == existing.request_signature:
                    return existing
                raise IdempotencyConflict("Checkout request cannot be verified against the cart.")
            if cart.checkout_order_id is not None:
                raise ValidationError("This cart already has a checkout in progress.")
            if not cart._items or cart.restaurant_id is None:
                raise ValidationError("Cannot place an order from an empty cart.")
            restaurant = self.restaurants.get(cart.restaurant_id)
            if not restaurant.available:
                raise ValidationError("Restaurant became unavailable before checkout.")
            order_items: list[OrderItem] = []
            for item_id, quantity in cart._items.items():
                item = restaurant.menu._items.get(item_id)
                if item is None:
                    raise ValidationError(f"Menu item {item_id} no longer exists.")
                if not item.available:
                    raise ValidationError(f"Menu item {item_id} became unavailable before checkout.")
                _validate_quantity(quantity)
                order_items.append(OrderItem(item.item_id, item.name, item.category,
                                             item.unit_price_minor, quantity))
            payload = self._cart_payload(cart)
            signature = (customer_id, cart.cart_id, payload)
            price = self.pricing.quote(order_items, restaurant, customer)
            if price.total_minor <= 0:
                raise ValidationError("Order total must be positive.")
            now = self._clock()
            if now.tzinfo is None or now.utcoffset() is None:
                raise ValidationError("Order clock must return an aware datetime.")
            order = Order(str(uuid4()), idempotency_key, signature, customer_id,
                          restaurant.restaurant_id, tuple(order_items), price,
                          OrderStatus.CREATED, now)
            self.orders.add(order)
            self._transition(order, OrderStatus.PAYMENT_PENDING, ActorRole.SYSTEM)
            cart.checkout_order_id = order.order_id
            cart._checkout_signatures[idempotency_key] = signature

        # Payment provider call is deliberately outside the shared domain lock.
        payment = self.payments.charge(price.total_minor, f"order-payment:{order.order_id}")
        events: list[DomainEvent] = []
        needs_refund = False
        with self._lock:
            order.payment_id = payment.payment_id
            cart = self.carts.cart_for(customer_id)
            if payment.status is PaymentStatus.FAILED:
                if order.status is OrderStatus.PAYMENT_PENDING:
                    self._transition(order, OrderStatus.PAYMENT_FAILED, ActorRole.SYSTEM)
                    cart.checkout_order_id = None
                    events.append(self._event(DomainEventType.PAYMENT_FAILED, order))
            elif order.status is OrderStatus.PAYMENT_PENDING:
                if failure_point is PlacementFailurePoint.AFTER_PAYMENT_SUCCESS:
                    self._transition(order, OrderStatus.PAYMENT_FAILED, ActorRole.SYSTEM)
                    order.compensation_status = CompensationStatus.PENDING
                    cart.checkout_order_id = None
                    needs_refund = True
                    events.append(self._event(DomainEventType.PAYMENT_FAILED, order,
                                              reason="confirmation_failure"))
                else:
                    self._transition(order, OrderStatus.PLACED, ActorRole.SYSTEM)
                    cart._items.clear()
                    cart.restaurant_id = None
                    cart.checkout_order_id = None
                    events.append(self._event(DomainEventType.ORDER_PLACED, order))
            else:
                # Customer cancelled while payment was pending; successful charge needs refund.
                needs_refund = payment.status is PaymentStatus.SUCCEEDED
                if needs_refund:
                    order.compensation_status = CompensationStatus.PENDING
        self._publish(events)
        if needs_refund:
            self._refund_order(order)
        return order

    def accept(self, order_id: str, restaurant_id: str) -> Order:
        return self._restaurant_transition(order_id, restaurant_id,
                                           OrderStatus.ACCEPTED, DomainEventType.ORDER_ACCEPTED)

    def reject(self, order_id: str, restaurant_id: str) -> Order:
        order = self._restaurant_transition(order_id, restaurant_id,
                                            OrderStatus.REJECTED, DomainEventType.ORDER_REJECTED)
        if order.payment_id:
            self._refund_order(order)
        return order

    def start_preparation(self, order_id: str, restaurant_id: str) -> Order:
        return self._restaurant_transition(order_id, restaurant_id,
                                           OrderStatus.PREPARING, DomainEventType.ORDER_PREPARING)

    def mark_ready(self, order_id: str, restaurant_id: str) -> Order:
        return self._restaurant_transition(order_id, restaurant_id,
                                           OrderStatus.READY_FOR_PICKUP, DomainEventType.ORDER_READY)

    def cancel(self, order_id: str, customer_id: str) -> Order:
        events: list[DomainEvent] = []
        with self._lock:
            order = self.orders.get(order_id)
            if order.customer_id != customer_id:
                raise AuthorizationError("Only the order owner can cancel it.")
            self._transition(order, OrderStatus.CANCELLED, ActorRole.CUSTOMER)
            if self._delivery_service and order.delivery_assignment_id:
                self._delivery_service._release_locked(order)
            cart = self.carts.cart_for(customer_id)
            if cart.checkout_order_id == order.order_id:
                cart.checkout_order_id = None
            events.append(self._event(DomainEventType.ORDER_CANCELLED, order))
            should_refund = order.payment_id is not None
            if should_refund:
                order.compensation_status = CompensationStatus.PENDING
        self._publish(events)
        if should_refund:
            self._refund_order(order)
        return order

    def _restaurant_transition(self, order_id: str, restaurant_id: str,
                               target: OrderStatus,
                               event_type: DomainEventType) -> Order:
        with self._lock:
            order = self.orders.get(order_id)
            if order.restaurant_id != restaurant_id:
                raise AuthorizationError("Restaurant does not own this order.")
            if order.status is OrderStatus.PAYMENT_PENDING or order.payment_id is None:
                raise ValidationError("Restaurant cannot process an unpaid order.")
            self._transition(order, target, ActorRole.RESTAURANT)
            event = self._event(event_type, order)
        self.publisher.publish(event)
        return order

    def _refund_order(self, order: Order) -> None:
        if order.payment_id is None:
            return
        refund = self.payments.refund(
            order.payment_id, order.price.total_minor, f"order-refund:{order.order_id}")
        with self._lock:
            order.compensation_status = (
                CompensationStatus.COMPLETED if refund.status is RefundStatus.SUCCEEDED
                else CompensationStatus.REQUIRED
            )
            event_type = (DomainEventType.REFUND_COMPLETED
                          if refund.status is RefundStatus.SUCCEEDED
                          else DomainEventType.REFUND_FAILED)
            event = self._event(event_type, order,
                                reason=refund.failure_reason or "")
        self.publisher.publish(event)

    @staticmethod
    def _transition(order: Order, target: OrderStatus, actor: ActorRole) -> None:
        allowed = OrderService.TRANSITIONS.get((order.status, target))
        if allowed is None or actor not in allowed:
            raise ValidationError(f"Invalid transition {order.status.value} -> {target.value} for {actor.value}.")
        if target in (OrderStatus.PREPARING, OrderStatus.READY_FOR_PICKUP,
                      OrderStatus.PICKED_UP, OrderStatus.OUT_FOR_DELIVERY,
                      OrderStatus.DELIVERED) and order.payment_id is None:
            raise ValidationError("Unpaid order cannot progress through fulfillment.")
        order.status = target

    def _event(self, event_type: DomainEventType, order: Order, **details: str) -> DomainEvent:
        return DomainEvent(str(uuid4()), event_type, order.order_id, order.customer_id,
                           self._clock(), tuple(sorted(details.items())))

    def _publish(self, events: Sequence[DomainEvent]) -> None:
        for event in events:
            self.publisher.publish(event)

    @staticmethod
    def _cart_payload(cart: Cart) -> tuple:
        return (cart.restaurant_id,
                tuple(sorted((item_id, quantity) for item_id, quantity in cart._items.items())))

    def history_for(self, customer_id: str) -> tuple[Order, ...]:
        with self._lock:
            self.customers.get(customer_id)
            return self.orders.for_customer(customer_id)


@dataclass(frozen=True)
class DeliveryAssignmentStrategy(ABC):
    """Assignment policy contract; eligible partner is returned or None."""

    @abstractmethod
    def choose(self, order: Order, restaurant: Restaurant,
               partners: Sequence["DeliveryPartner"]) -> Optional["DeliveryPartner"]:
        """Choose a currently eligible delivery partner."""


@dataclass
class DeliveryPartner:
    partner_id: str
    name: str
    location: Location
    capacity: int = 1
    available: bool = True
    active_assignment_ids: set[str] = field(default_factory=set)
    completed_order_ids: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        _validate_identifier(self.partner_id, "Delivery partner ID")
        _validate_identifier(self.name, "Delivery partner name")
        if isinstance(self.capacity, bool) or not isinstance(self.capacity, int) or self.capacity <= 0:
            raise ValidationError("Delivery capacity must be a positive integer.")
        if not isinstance(self.available, bool):
            raise ValidationError("Partner availability must be boolean.")

    @property
    def eligible(self) -> bool:
        return self.available and len(self.active_assignment_ids) < self.capacity


@dataclass
class DeliveryAssignment:
    assignment_id: str
    order_id: str
    partner_id: str
    assigned_at: datetime
    active: bool = True
    completed_at: Optional[datetime] = None


class DeliveryPartnerRepository:
    def __init__(self) -> None:
        self._partners: dict[str, DeliveryPartner] = {}

    def add(self, partner: DeliveryPartner) -> None:
        if partner.partner_id in self._partners:
            raise ValidationError(f"Delivery partner {partner.partner_id} already exists.")
        self._partners[partner.partner_id] = partner

    def get(self, partner_id: str) -> DeliveryPartner:
        try:
            return self._partners[partner_id]
        except KeyError as error:
            raise NotFoundError(f"Unknown delivery partner {partner_id}.") from error


class NearestPartnerStrategy(DeliveryAssignmentStrategy):
    """Choose smallest squared Euclidean distance to restaurant; ID breaks ties."""

    def choose(self, order: Order, restaurant: Restaurant,
               partners: Sequence[DeliveryPartner]) -> Optional[DeliveryPartner]:
        candidates = [partner for partner in partners if partner.eligible]
        if not candidates:
            return None
        return min(candidates, key=lambda partner:
                   (partner.location.distance_squared(restaurant.location), partner.partner_id))


class LeastLoadedPartnerStrategy(DeliveryAssignmentStrategy):
    """Choose least active assignments, then nearest restaurant and partner ID."""

    def choose(self, order: Order, restaurant: Restaurant,
               partners: Sequence[DeliveryPartner]) -> Optional[DeliveryPartner]:
        candidates = [partner for partner in partners if partner.eligible]
        if not candidates:
            return None
        return min(candidates, key=lambda partner:
                   (len(partner.active_assignment_ids),
                    partner.location.distance_squared(restaurant.location), partner.partner_id))


class DeliveryService:
    """Serializes assignment capacity and fulfillment transitions under one domain mutex."""

    def __init__(self, partners: DeliveryPartnerRepository, restaurants: RestaurantRepository,
                 orders: OrderRepository, publisher: EventPublisher,
                 domain_lock: threading.RLock,
                 strategy: Optional[DeliveryAssignmentStrategy] = None,
                 clock: Optional[Callable[[], datetime]] = None) -> None:
        self.partners = partners
        self.restaurants = restaurants
        self.orders = orders
        self.publisher = publisher
        self._lock = domain_lock
        self.strategy = strategy or NearestPartnerStrategy()
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._assignments: dict[str, DeliveryAssignment] = {}
        self._by_order: dict[str, str] = {}

    def register_partner(self, partner_id: str, name: str, location: Location,
                         capacity: int = 1) -> DeliveryPartner:
        partner = DeliveryPartner(partner_id, name, location, capacity)
        with self._lock:
            self.partners.add(partner)
            return partner

    def set_available(self, partner_id: str, available: bool) -> None:
        if not isinstance(available, bool):
            raise ValidationError("Availability must be boolean.")
        with self._lock:
            partner = self.partners.get(partner_id)
            if not available and partner.active_assignment_ids:
                raise ValidationError("Cannot mark a partner unavailable with active deliveries.")
            partner.available = available

    def assign(self, order_id: str) -> Optional[DeliveryAssignment]:
        event: Optional[DomainEvent] = None
        with self._lock:
            order = self.orders.get(order_id)
            if order.status is not OrderStatus.READY_FOR_PICKUP:
                raise ValidationError("Delivery can only be assigned to a ready order.")
            if order.delivery_assignment_id:
                existing = self._assignments[order.delivery_assignment_id]
                if existing.active:
                    return existing
            restaurant = self.restaurants.get(order.restaurant_id)
            partner = self.strategy.choose(order, restaurant,
                                           tuple(self.partners._partners.values()))
            if partner is None:
                return None
            assignment = DeliveryAssignment(str(uuid4()), order.order_id, partner.partner_id,
                                            self._clock())
            self._assignments[assignment.assignment_id] = assignment
            self._by_order[order.order_id] = assignment.assignment_id
            partner.active_assignment_ids.add(assignment.assignment_id)
            order.delivery_assignment_id = assignment.assignment_id
            event = self._event(DomainEventType.DELIVERY_PARTNER_ASSIGNED, order,
                                partner_id=partner.partner_id)
        if event:
            self.publisher.publish(event)
        return assignment

    def pickup(self, order_id: str, partner_id: str) -> Order:
        return self._order_transition(order_id, partner_id, OrderStatus.PICKED_UP,
                                      DomainEventType.ORDER_PICKED_UP)

    def start_delivery(self, order_id: str, partner_id: str) -> Order:
        return self._order_transition(order_id, partner_id, OrderStatus.OUT_FOR_DELIVERY, None)

    def complete_delivery(self, order_id: str, partner_id: str) -> Order:
        event: Optional[DomainEvent] = None
        with self._lock:
            order = self.orders.get(order_id)
            self._authorize_assignment(order, partner_id)
            OrderService._transition(order, OrderStatus.DELIVERED, ActorRole.DELIVERY_PARTNER)
            self._release_locked(order, completed=True)
            event = self._event(DomainEventType.ORDER_DELIVERED, order)
        self.publisher.publish(event)
        return order

    def _order_transition(self, order_id: str, partner_id: str,
                          target: OrderStatus,
                          event_type: Optional[DomainEventType]) -> Order:
        with self._lock:
            order = self.orders.get(order_id)
            self._authorize_assignment(order, partner_id)
            OrderService._transition(order, target, ActorRole.DELIVERY_PARTNER)
            event = self._event(event_type, order) if event_type is not None else None
        if event:
            self.publisher.publish(event)
        return order

    def _authorize_assignment(self, order: Order, partner_id: str) -> DeliveryAssignment:
        if order.delivery_assignment_id is None:
            raise ValidationError("Order has no delivery partner assignment.")
        assignment = self._assignments[order.delivery_assignment_id]
        if assignment.partner_id != partner_id or not assignment.active:
            raise AuthorizationError("Delivery partner does not own the active assignment.")
        return assignment

    def _release_locked(self, order: Order, completed: bool = False) -> None:
        if order.delivery_assignment_id is None:
            return
        assignment = self._assignments[order.delivery_assignment_id]
        if not assignment.active:
            return
        partner = self.partners.get(assignment.partner_id)
        partner.active_assignment_ids.discard(assignment.assignment_id)
        assignment.active = False
        if completed:
            assignment.completed_at = self._clock()
            partner.completed_order_ids.append(order.order_id)

    def _event(self, event_type: DomainEventType, order: Order,
               **details: str) -> DomainEvent:
        return DomainEvent(str(uuid4()), event_type, order.order_id, order.customer_id,
                           self._clock(), tuple(sorted(details.items())))

    @property
    def assignments(self) -> tuple[DeliveryAssignment, ...]:
        with self._lock:
            return tuple(self._assignments.values())


class RefundService:
    """Small application service delegating refunds to the payment adapter."""

    def __init__(self, payments: PaymentService) -> None:
        self.payments = payments

    def refund_order(self, order: Order) -> Refund:
        if order.payment_id is None:
            raise PaymentError("Order has no successful payment to refund.")
        return self.payments.refund(order.payment_id, order.price.total_minor,
                                    f"order-refund:{order.order_id}")


def _validate_identifier(value: str, label: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{label} cannot be empty.")


def _validate_money(amount_minor: int, allow_zero: bool) -> None:
    minimum = 0 if allow_zero else 1
    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int) or amount_minor < minimum:
        raise ValidationError("Money must be an integer minor-unit amount in the allowed range.")


def _validate_quantity(quantity: int) -> None:
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
        raise ValidationError("Quantity must be a positive integer.")

