"""Run a deterministic multi-handler logging demonstration."""

from datetime import datetime, timezone

from logger_system import (
    ConsoleHandler, JSONFormatter, LogLevel, Logger, MemoryHandler, TextFormatter,
)


def main() -> None:
    memory = MemoryHandler(minimum_level=LogLevel.DEBUG)
    console = ConsoleHandler(
        minimum_level=LogLevel.INFO,
        formatter=TextFormatter("{timestamp} {level} {logger_name}: {message}{context}"),
    )
    logger = Logger(
        "checkout",
        minimum_level=LogLevel.INFO,
        handlers=[console, memory],
        clock=lambda: datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
    )
    logger.debug("debug details", request_id="req-7")
    logger.info("order accepted", order_id=42)
    logger.error("payment retry scheduled", attempt=2)
    print(f"Memory handler retained {len(memory.records)} structured records.")
    logger.close()


if __name__ == "__main__":
    main()
