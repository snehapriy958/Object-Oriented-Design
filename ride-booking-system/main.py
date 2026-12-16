"""Run a deterministic, in-memory ride booking demonstration."""
from ride_booking import (
    Location, NearestDriverStrategy, NotificationService,
    RatingAwareMatchingStrategy, RideRequest, RideService, Vehicle, VehicleCategory,
)


def main() -> None:
    service = RideService()
    notifications = NotificationService()
    service.publisher.subscribe(notifications.notify)
    service.register_rider("rider-1", "Asha")
    service.register_driver(
        "driver-1", "Dev", Vehicle("vehicle-1", VehicleCategory.ECONOMY, "DEMO-01"),
        Location(1, 1), rating=4.8,
    )
    request = RideRequest(
        "rider-1", Location(2, 2), Location(12, 7),
        VehicleCategory.ECONOMY, 5, "demo-request-1",
    )
    ride = service.request_ride(request)
    print(f"Ride {ride.ride_id}: {ride.status.value}, driver={ride.driver_id}")
    driver_id = ride.driver_id
    if driver_id is None:
        raise RuntimeError("demo driver was not matched")
    service.accept(ride.ride_id, driver_id)
    service.arrive(ride.ride_id, driver_id)
    service.start(ride.ride_id, driver_id)
    payment = service.complete(ride.ride_id, driver_id, actual_distance=10.0,
                               duration_minutes=18)
    print(f"Ride status: {ride.status.value}")
    print(f"Fare: {ride.final_fare.total_minor} minor units")
    print(f"Payment: {payment.status.value}; notifications={len(notifications.notifications)}")

    comparison = RideService()
    comparison.register_driver("near-low", "Near", Vehicle(
        "v-near", VehicleCategory.ECONOMY, "NEAR-01"), Location(1, 0), rating=2.0)
    comparison.register_driver("far-high", "Far", Vehicle(
        "v-far", VehicleCategory.ECONOMY, "FAR-01"), Location(4, 0), rating=5.0)
    candidates = comparison.discover_nearby(Location(0, 0), VehicleCategory.ECONOMY, 10)
    nearest = NearestDriverStrategy().select(candidates)
    rating_policy = RatingAwareMatchingStrategy(alpha=.5, beta=.5, max_distance=10)
    rating_choice = rating_policy.select(candidates)
    print(f"Matching comparison: nearest={nearest.driver.driver_id}; "
          f"rating-aware={rating_choice.driver.driver_id} "
          f"(near score={rating_policy.score(candidates[0]):.2f}, "
          f"far score={rating_policy.score(candidates[1]):.2f})")


if __name__ == "__main__":
    main()
