"""Run a synthetic, deterministic ATM session demonstration."""

from atm import (
    ATM, Account, AuthenticationService, BankService, Card, CashInventory,
    TransactionCoordinator,
)


def main() -> None:
    bank = BankService()
    bank.add_account(Account("ACC-1001", 10_000))
    card = Card.create("CARD-1001", "ACC-1001", "1234")
    bank.add_card(card)
    inventory = CashInventory({2000: 3, 500: 8, 200: 10, 100: 20})
    coordinator = TransactionCoordinator(bank, inventory)
    atm = ATM(bank, AuthenticationService(max_attempts=3), coordinator)

    atm.insert_card(card.card_id)
    print(f"Card inserted; state={atm.state.value}")
    print(f"PIN accepted: {atm.authenticate('1234')}; state={atm.state.value}")
    print(f"Balance before: INR {atm.balance_inquiry()}")
    transaction = atm.withdraw(2500, "demo-withdrawal-001")
    print(f"Withdrawal: {transaction.status.value}; notes={transaction.denomination_plan}")
    print(f"Balance after: INR {atm.balance_inquiry()}")
    print(f"ATM cash remaining: INR {inventory.valuation()}")
    print(f"Audit transaction ID: {transaction.transaction_id}")
    atm.eject_card()
    print(f"Card ejected; state={atm.state.value}")


if __name__ == "__main__":
    main()
