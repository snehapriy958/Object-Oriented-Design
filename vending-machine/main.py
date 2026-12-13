"""Run a deterministic successful purchase demonstration."""

from vending_machine import Inventory, Product, VendingMachine


def main() -> None:
    inventory = Inventory()
    inventory.refill(Product("SODA", "Sparkling water", 40), 2)
    machine = VendingMachine(inventory)
    print("Products:")
    for product, quantity in machine.display_products():
        print(f"- {product.name}: INR {product.price} (stock: {quantity})")

    machine.insert_money(50)
    change = machine.select_product("SODA")
    print(f"Dispensed: {machine.last_dispensed_product.name}")
    print(f"Change returned: INR {change}")
    print(f"Balance: INR {machine.balance}; state: {machine.state_name}")
    print(f"Remaining stock: {machine.inventory.stock_for('SODA')}")


if __name__ == "__main__":
    main()
