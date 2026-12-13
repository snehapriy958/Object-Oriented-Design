"""Run a deterministic parking lot demonstration."""

from datetime import datetime, timedelta

from parking_lot import Car, ParkingFloor, ParkingLot, ParkingSpot, SpotType


def main() -> None:
    lot = ParkingLot([
        ParkingFloor("Floor-1", [ParkingSpot("F1-C1", SpotType.COMPACT)]),
        ParkingFloor("Floor-2", [ParkingSpot("F2-L1", SpotType.LARGE)]),
    ])
    entered_at = datetime(2026, 1, 1, 9, 0)
    ticket = lot.park(Car("KA-01-AB-1234"), at=entered_at)
    print(f"Parked {ticket.license_plate} at {ticket.floor_id}/{ticket.spot_id}")
    fee = lot.exit(ticket.ticket_id, at=entered_at + timedelta(hours=1, minutes=20))
    print(f"Parking fee: INR {fee}")
    print(f"Available spots: {lot.availability()}")


if __name__ == "__main__":
    main()
