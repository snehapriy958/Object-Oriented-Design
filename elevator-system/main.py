"""Run a deterministic multi-elevator demonstration."""

from elevator_system import (
    Building, Direction, DirectionAwareStrategy, Elevator, ElevatorController,
    ElevatorSimulator, ExternalRequest, NearestElevatorStrategy, SchedulingStrategy,
)


def demonstrate(strategy_name: str, strategy: SchedulingStrategy) -> None:
    building = Building(0, 10)
    elevators = [
        Elevator("E1", building, initial_floor=0),
        Elevator("E2", building, initial_floor=6),
        Elevator("E3", building, initial_floor=9),
    ]
    controller = ElevatorController(building, elevators, strategy)
    simulator = ElevatorSimulator(controller)
    request = ExternalRequest(
        request_id=f"demo-{strategy_name}", source_floor=5,
        direction=Direction.UP, destination_floor=8, passengers=2,
    )
    controller.submit_external(request)
    print(f"{strategy_name}: assigned {request.assigned_elevator_id}")
    while request.status.value != "completed":
        steps = simulator.step_all()
        for step in steps:
            if step.from_floor != step.to_floor or step.serviced_request_ids:
                print(f"  tick={simulator.tick_count} {step.elevator_id}: "
                      f"{step.from_floor}->{step.to_floor}, {step.state.value}, "
                      f"passengers={step.passengers}, serviced={step.serviced_request_ids}")
    print(f"  completed in {simulator.tick_count} simulation ticks\n")


def main() -> None:
    demonstrate("Nearest", NearestElevatorStrategy())
    demonstrate("Direction-aware", DirectionAwareStrategy())


if __name__ == "__main__":
    main()
