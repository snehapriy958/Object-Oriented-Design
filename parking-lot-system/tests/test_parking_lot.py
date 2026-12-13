"""Deterministic unit tests for the parking lot domain."""

import unittest
from datetime import datetime, timedelta

from parking_lot import (
    Bike, Car, DuplicateVehicleError, InvalidTicketError, LotFullError,
    ParkingFloor, ParkingLot, ParkingSpot, ParkingError, SpotType, Truck,
    VehicleType,
)


START = datetime(2026, 1, 1, 9, 0)


def make_lot(*floors):
    return ParkingLot(floors)


class ParkingLotTests(unittest.TestCase):
    def test_successful_parking_and_compatible_allocation(self):
        compact = ParkingSpot("C1", SpotType.COMPACT)
        large = ParkingSpot("L1", SpotType.LARGE)
        lot = make_lot(ParkingFloor("F1", [compact, large]))
        ticket = lot.park(Car("car-1"), at=START)
        self.assertEqual(ticket.spot_id, "C1")
        self.assertFalse(compact.is_available)
        self.assertTrue(large.is_available)

    def test_incompatible_spot_rejected(self):
        motorcycle = ParkingSpot("M1", SpotType.MOTORCYCLE)
        with self.assertRaises(LotFullError):
            make_lot(ParkingFloor("F1", [motorcycle])).park(Car("car-1"), at=START)
        self.assertTrue(motorcycle.is_available)

    def test_multiple_floors_and_full_lot(self):
        first = ParkingSpot("M1", SpotType.MOTORCYCLE)
        second = ParkingSpot("L1", SpotType.LARGE)
        lot = make_lot(ParkingFloor("F1", [first]), ParkingFloor("F2", [second]))
        ticket = lot.park(Truck("truck-1"), at=START)
        self.assertEqual((ticket.floor_id, ticket.spot_id), ("F2", "L1"))
        with self.assertRaises(LotFullError):
            lot.park(Truck("truck-2"), at=START)

    def test_duplicate_vehicle_entry(self):
        lot = make_lot(ParkingFloor("F1", [ParkingSpot("C1", SpotType.COMPACT)]))
        lot.park(Car("same"), at=START)
        with self.assertRaises(DuplicateVehicleError):
            lot.park(Car("SAME"), at=START)

    def test_exit_fee_and_invalid_or_reused_ticket(self):
        lot = make_lot(ParkingFloor("F1", [ParkingSpot("C1", SpotType.COMPACT)]))
        ticket = lot.park(Car("car-1"), at=START)
        self.assertEqual(lot.exit(ticket.ticket_id, at=START + timedelta(hours=1)), 40)
        with self.assertRaises(InvalidTicketError):
            lot.exit(ticket.ticket_id, at=START + timedelta(hours=2))
        with self.assertRaises(InvalidTicketError):
            lot.exit("not-a-ticket", at=START)

    def test_spot_reuse_after_exit(self):
        spot = ParkingSpot("C1", SpotType.COMPACT)
        lot = make_lot(ParkingFloor("F1", [spot]))
        first = lot.park(Car("car-1"), at=START)
        lot.exit(first.ticket_id, at=START)
        second = lot.park(Car("car-2"), at=START + timedelta(minutes=1))
        self.assertEqual(second.spot_id, "C1")

    def test_minimum_and_partial_hour_fees(self):
        lot = make_lot(ParkingFloor("F1", [
            ParkingSpot("C1", SpotType.COMPACT), ParkingSpot("C2", SpotType.COMPACT),
        ]))
        minimum = lot.park(Car("car-1"), at=START)
        partial = lot.park(Car("car-2"), at=START)
        self.assertEqual(lot.exit(minimum.ticket_id, at=START), 40)
        self.assertEqual(lot.exit(partial.ticket_id, at=START + timedelta(minutes=61)), 80)

    def test_vehicle_rates_and_rounding(self):
        spots = [ParkingSpot(f"S{i}", SpotType.LARGE) for i in range(3)]
        lot = make_lot(ParkingFloor("F1", spots))
        tickets = [lot.park(vehicle, at=START) for vehicle in
                   (Bike("b"), Car("c"), Truck("t"))]
        fees = [lot.exit(ticket.ticket_id, at=START + timedelta(minutes=30))
                for ticket in tickets]
        self.assertEqual(fees, [20, 40, 80])

    def test_availability_counts_and_runtime_fit(self):
        spot = ParkingSpot("M1", SpotType.MOTORCYCLE)
        lot = make_lot(ParkingFloor("F1", [spot]))
        self.assertEqual(lot.availability()["F1"][SpotType.MOTORCYCLE], 1)
        with self.assertRaises(ParkingError):
            spot.park(Car("car"))
        lot.park(Bike("bike"), at=START)
        self.assertEqual(lot.availability()["F1"][SpotType.MOTORCYCLE], 0)

    def test_invalid_time_and_invalid_configuration(self):
        lot = make_lot(ParkingFloor("F1", [ParkingSpot("C1", SpotType.COMPACT)]))
        with self.assertRaises(ValueError):
            Car("   ")
        ticket = lot.park(Car("car"), at=START)
        with self.assertRaises(ValueError):
            lot.exit(ticket.ticket_id, at=START - timedelta(seconds=1))
        with self.assertRaises(ValueError):
            ParkingLot([ParkingFloor("F1", []), ParkingFloor("F1", [])])


if __name__ == "__main__":
    unittest.main()
