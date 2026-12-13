"""Deterministic tests for elevator behavior and dispatch concurrency."""

import threading
import unittest

from elevator_system import (
    Building, Direction, DirectionAwareStrategy, DoorState, Elevator,
    ElevatorController, ElevatorSimulator, ElevatorState, ExternalRequest,
    InternalRequest, NearestElevatorStrategy, RequestStatus, SafetyViolationError,
    InvalidRequestError, DuplicateRequestError, NoAvailableElevatorError,
)


class ElevatorSystemTests(unittest.TestCase):
    def setUp(self) -> None:
        self.building = Building(0, 10)

    def make_controller(self, floors=(0,), strategy=None, capacity=8):
        elevators = [Elevator(f"E{i}", self.building, capacity, floor)
                     for i, floor in enumerate(floors)]
        return ElevatorController(self.building, elevators, strategy), elevators

    def request(self, request_id="r", source=2, dest=5, passengers=1):
        direction = Direction.UP if dest > source else Direction.DOWN
        return ExternalRequest(request_id=request_id, source_floor=source,
                               direction=direction, destination_floor=dest,
                               passengers=passengers)

    def test_building_and_elevator_validation(self):
        with self.assertRaises(ValueError):
            Building(2, 2)
        with self.assertRaises(InvalidRequestError):
            Elevator("E", self.building, initial_floor=11)
        with self.assertRaises(ValueError):
            Elevator("E", self.building, capacity=0)

    def test_external_validation_and_direction(self):
        controller, _ = self.make_controller()
        with self.assertRaises(InvalidRequestError):
            controller.submit_external(self.request(source=10, dest=12))
        with self.assertRaises(InvalidRequestError):
            ExternalRequest(source_floor=4, direction=Direction.UP, destination_floor=3)
        with self.assertRaises(InvalidRequestError):
            controller.submit_internal(InternalRequest(elevator_id="E0",
                                                        destination_floor=99))

    def test_nearest_and_deterministic_tie_break(self):
        controller, elevators = self.make_controller((0, 4, 8), NearestElevatorStrategy())
        request = self.request(source=5, dest=7)
        controller.submit_external(request)
        self.assertEqual(request.assigned_elevator_id, "E1")
        controller, _ = self.make_controller((4, 6), NearestElevatorStrategy())
        request = self.request("tie", source=5, dest=7)
        controller.submit_external(request)
        self.assertEqual(request.assigned_elevator_id, "E0")

    def test_direction_aware_prefers_compatible_sweep(self):
        controller, elevators = self.make_controller((4, 7), DirectionAwareStrategy())
        elevators[0]._direction = Direction.DOWN
        elevators[0]._state = ElevatorState.MOVING_DOWN
        elevators[1]._direction = Direction.UP
        elevators[1]._state = ElevatorState.MOVING_UP
        request = self.request(source=8, dest=10)
        controller.submit_external(request)
        self.assertEqual(request.assigned_elevator_id, "E1")

    def test_internal_request_and_trip_completion(self):
        controller, elevators = self.make_controller((0,))
        elevator = elevators[0]
        elevator._passengers = 2
        request = InternalRequest(request_id="inside", elevator_id="E0",
                                  destination_floor=3, passengers_to_exit=2)
        controller.submit_internal(request)
        simulator = ElevatorSimulator(controller)
        simulator.run_until_complete("inside")
        self.assertEqual(elevator.current_floor, 3)
        self.assertEqual(elevator.passenger_count, 0)
        self.assertEqual(request.status, RequestStatus.COMPLETED)

    def test_external_pickup_dropoff_and_completion(self):
        controller, elevators = self.make_controller((0,))
        req = self.request(source=2, dest=5, passengers=3)
        controller.submit_external(req)
        sim = ElevatorSimulator(controller)
        sim.run_until_complete(req.request_id)
        self.assertEqual(req.status, RequestStatus.COMPLETED)
        self.assertEqual(elevators[0].current_floor, 5)
        self.assertEqual(elevators[0].passenger_count, 0)

    def test_down_request_completes(self):
        controller, elevators = self.make_controller((10,))
        request = self.request("down", source=8, dest=3)
        controller.submit_external(request)
        ElevatorSimulator(controller).run_until_complete(request.request_id)
        self.assertEqual(request.status, RequestStatus.COMPLETED)
        self.assertEqual(elevators[0].current_floor, 3)

    def test_look_scheduling_and_direction_reversal(self):
        _, elevators = self.make_controller((2,))
        elevator = elevators[0]
        elevator._direction = Direction.UP
        for floor in (3, 5, 7, 1):
            req = InternalRequest(request_id=f"i{floor}", elevator_id="E0",
                                  destination_floor=floor, passengers_to_exit=1)
            # Simulate existing onboard riders for one person per destination.
            elevator._passengers += 1
            elevator.assign_internal(req)
        sim = ElevatorSimulator(ElevatorController(self.building, elevators))
        serviced = []
        for _ in range(30):
            step = sim.step("E0")
            serviced.extend(step.serviced_request_ids)
            if elevator.current_floor == 1 and elevator.state is ElevatorState.DOOR_OPEN:
                break
        self.assertEqual(serviced, ["i3", "i5", "i7", "i1"])
        self.assertEqual(elevator.direction, Direction.DOWN)

    def test_duplicate_idempotency_and_conflict(self):
        controller, _ = self.make_controller()
        first = self.request("same")
        second = self.request("same")
        self.assertIs(controller.submit_external(first), first)
        self.assertIs(controller.submit_external(second), first)
        with self.assertRaises(DuplicateRequestError):
            controller.submit_external(self.request("same", source=3, dest=4))

    def test_doors_safety_and_capacity(self):
        _, elevators = self.make_controller((0,), capacity=2)
        elevator = elevators[0]
        elevator.open_doors()
        self.assertEqual(elevator.door_state, DoorState.OPEN)
        with self.assertRaises(SafetyViolationError):
            elevator.move_one_floor()
        with self.assertRaises(SafetyViolationError):
            elevator.board_passengers(3)
        elevator.board_passengers(2)
        with self.assertRaises(SafetyViolationError):
            elevator.board_passengers(1)
        elevator.close_doors()
        with self.assertRaises(SafetyViolationError):
            elevator.exit_passengers(3)

    def test_maintenance_reassigns_unserved_pickup(self):
        controller, elevators = self.make_controller((0, 8))
        request = self.request(source=2, dest=5)
        controller.submit_external(request)
        original = request.assigned_elevator_id
        controller.set_maintenance(original, True)
        self.assertEqual(request.status, RequestStatus.ASSIGNED)
        self.assertNotEqual(request.assigned_elevator_id, original)
        occupied = Elevator("occupied", self.building, initial_passengers=1)
        with self.assertRaises(SafetyViolationError):
            occupied.enter_maintenance()
        self.assertEqual(occupied.state, ElevatorState.IDLE)

    def test_full_fleet_keeps_request_pending_then_assigns(self):
        controller, elevators = self.make_controller((0,), capacity=1)
        elevators[0]._passengers = 1
        request = self.request(source=3, dest=5, passengers=1)
        controller.submit_external(request)
        self.assertEqual(request.status, RequestStatus.PENDING)
        elevators[0].open_doors()
        elevators[0].exit_passengers(1)
        elevators[0].close_doors()
        controller.assign_pending_requests()
        self.assertEqual(request.status, RequestStatus.ASSIGNED)

    def test_pending_pickups_reserve_capacity(self):
        controller, elevators = self.make_controller((0,), capacity=3)
        first = self.request("p1", source=2, dest=4, passengers=2)
        second = self.request("p2", source=3, dest=6, passengers=2)
        controller.submit_external(first)
        controller.submit_external(second)
        self.assertEqual(first.status, RequestStatus.ASSIGNED)
        self.assertEqual(second.status, RequestStatus.PENDING)
        self.assertLessEqual(elevators[0].passenger_count, elevators[0].capacity)

    def test_state_transitions_and_floor_boundary(self):
        _, (elevator,) = self.make_controller((10,))
        elevator._direction = Direction.UP
        elevator._state = ElevatorState.MOVING_UP
        with self.assertRaises(InvalidRequestError):
            elevator.move_one_floor()
        self.assertEqual(elevator.current_floor, 10)
        elevator._direction = Direction.DOWN
        elevator._state = ElevatorState.MOVING_DOWN
        elevator.move_one_floor()
        self.assertEqual(elevator.current_floor, 9)
        self.assertEqual(elevator.state, ElevatorState.MOVING_DOWN)

    def test_duplicate_assignment_is_not_added_twice(self):
        controller, elevators = self.make_controller((0,))
        req = self.request("once", source=2, dest=4)
        controller.submit_external(req)
        controller.submit_external(self.request("once", source=2, dest=4))
        self.assertEqual(elevators[0].pending_stops, (2,))
        self.assertEqual(elevators[0]._reserved_pickup_passengers(), 1)

    def test_concurrent_submissions_are_unique_and_consistent(self):
        controller, elevators = self.make_controller((0, 5), NearestElevatorStrategy())
        barrier = threading.Barrier(12)
        results = []
        result_lock = threading.Lock()

        def submit(index):
            barrier.wait()
            request = self.request(f"c{index}", source=3, dest=6)
            result = controller.submit_external(request)
            with result_lock:
                results.append(result)

        threads = [threading.Thread(target=submit, args=(i,)) for i in range(12)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=3)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(len(results), 12)
        assigned = [r for r in results if r.status is RequestStatus.ASSIGNED]
        self.assertEqual(len({r.request_id for r in assigned}), len(assigned))
        for elevator in elevators:
            self.assertLessEqual(elevator.passenger_count, elevator.capacity)

    def test_concurrent_duplicate_submissions_assign_exactly_once(self):
        controller, elevators = self.make_controller((0,))
        barrier = threading.Barrier(8)
        results = []
        guard = threading.Lock()

        def submit():
            barrier.wait()
            result = controller.submit_external(self.request("shared", source=2, dest=4))
            with guard:
                results.append(result)

        threads = [threading.Thread(target=submit) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=3)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(len(results), 8)
        self.assertTrue(all(result is results[0] for result in results))
        self.assertEqual(elevators[0]._reserved_pickup_passengers(), 1)

    def test_strategy_comparison_identical_requests(self):
        outcomes = []
        for strategy in (NearestElevatorStrategy(), DirectionAwareStrategy()):
            controller, _ = self.make_controller((1, 6, 9), strategy)
            req = self.request("compare", source=5, dest=8)
            controller.submit_external(req)
            outcomes.append(req.assigned_elevator_id)
        self.assertEqual(outcomes, ["E1", "E1"])


if __name__ == "__main__":
    unittest.main()
