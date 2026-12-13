"""Small extensible logger with filters and thread-safe output handlers."""

from __future__ import annotations

import json
import sys
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import IntEnum
from pathlib import Path
from string import Formatter
from types import MappingProxyType
from typing import Any, Callable, Mapping, Optional, TextIO


class LogLevel(IntEnum):
    DEBUG = 10
    INFO = 20
    WARNING = 30
    ERROR = 40
    CRITICAL = 50


class LoggerError(Exception):
    """Base class for logger-specific failures."""


class LoggerClosedError(LoggerError):
    """Raised when a closed or closing logger receives a new record."""


class HandlerClosedError(LoggerError):
    """Raised when a closed handler is asked to emit a record."""


@dataclass(frozen=True)
class LogRecord:
    """Immutable structured record passed through filters and handlers."""

    timestamp: datetime
    level: LogLevel
    logger_name: str
    message: str
    context: Mapping[str, Any]

    def __post_init__(self) -> None:
        if not isinstance(self.timestamp, datetime):
            raise ValueError("Log record timestamp must be a datetime.")
        if not isinstance(self.level, LogLevel):
            raise ValueError("Log record level must be a LogLevel.")
        if not isinstance(self.logger_name, str) or not self.logger_name.strip():
            raise ValueError("Logger name cannot be empty.")
        if not isinstance(self.message, str):
            raise ValueError("Log message must be a string.")
        if not isinstance(self.context, Mapping):
            raise ValueError("Log context must be a mapping.")
        object.__setattr__(self, "logger_name", self.logger_name.strip())
        object.__setattr__(self, "context", MappingProxyType(dict(self.context)))


class LogFormatter(ABC):
    """Strategy interface for rendering a structured log record."""

    @abstractmethod
    def format(self, record: LogRecord) -> str:
        """Render one record as a string."""


class TextFormatter(LogFormatter):
    """Human-readable formatter with an optional Python format template."""

    DEFAULT_FORMAT = "{timestamp} {level:<8} {logger_name}: {message}{context}"

    def __init__(self, format_string: Optional[str] = None) -> None:
        self._format_string = format_string or self.DEFAULT_FORMAT
        required = {"timestamp", "level", "logger_name", "message", "context"}
        try:
            fields = {name for _, name, _, _ in Formatter().parse(
                self._format_string) if name}
        except ValueError as error:
            raise ValueError("Invalid text format string.") from error
        if not fields.issubset(required):
            raise ValueError(f"Unsupported formatter fields: {sorted(fields - required)}")

    def format(self, record: LogRecord) -> str:
        context_text = (" " + json.dumps(dict(record.context), sort_keys=True, default=str)
                        if record.context else "")
        return self._format_string.format(
            timestamp=record.timestamp.isoformat(),
            level=record.level.name,
            logger_name=record.logger_name,
            message=record.message,
            context=context_text,
        )


class JSONFormatter(LogFormatter):
    """Render one record as one JSON object per line."""

    def format(self, record: LogRecord) -> str:
        return json.dumps({
            "timestamp": record.timestamp.isoformat(),
            "level": record.level.name,
            "logger_name": record.logger_name,
            "message": record.message,
            "context": dict(record.context),
        }, sort_keys=True, default=str, ensure_ascii=False)


class LogFilter(ABC):
    """One Chain of Responsibility step; rejected records stop the chain."""

    def __init__(self) -> None:
        self._next_filter: Optional[LogFilter] = None

    def set_next(self, next_filter: LogFilter) -> LogFilter:
        """Append a filter and return it for fluent chain construction."""
        if not isinstance(next_filter, LogFilter):
            raise TypeError("Next filter must implement LogFilter.")
        existing: set[int] = set()
        current: Optional[LogFilter] = self
        while current is not None:
            if id(current) in existing:
                raise ValueError("Existing filter chain contains a cycle.")
            existing.add(id(current))
            current = current._next_filter
        candidate: Optional[LogFilter] = next_filter
        candidate_ids: set[int] = set()
        while candidate is not None:
            if id(candidate) in existing or id(candidate) in candidate_ids:
                raise ValueError("Filter chain cannot contain a cycle or shared node.")
            candidate_ids.add(id(candidate))
            candidate = candidate._next_filter
        current = self
        while current._next_filter is not None:
            current = current._next_filter
        current._next_filter = next_filter
        return next_filter

    def handle(self, record: LogRecord) -> Optional[LogRecord]:
        """Process a record, forwarding it only when this step accepts it."""
        if not isinstance(record, LogRecord):
            raise TypeError("Filters accept LogRecord instances only.")
        if not self.accept(record):
            return None
        if self._next_filter is None:
            return record
        return self._next_filter.handle(record)

    @abstractmethod
    def accept(self, record: LogRecord) -> bool:
        """Return whether a record should continue through the filter chain."""


class LevelFilter(LogFilter):
    """Reject records below a configured logger-wide severity threshold."""

    def __init__(self, minimum_level: LogLevel) -> None:
        super().__init__()
        if not isinstance(minimum_level, LogLevel):
            raise ValueError("Minimum level must be a LogLevel.")
        self.minimum_level = minimum_level

    def accept(self, record: LogRecord) -> bool:
        return record.level >= self.minimum_level


@dataclass(frozen=True)
class HandlerFailure:
    """Diagnostic summary for an exception raised by a handler."""

    handler_name: str
    error_type: str
    message: str


class LogHandler(ABC):
    """Thread-safe base handler with independent severity filtering."""

    def __init__(self, minimum_level: LogLevel = LogLevel.DEBUG,
                 formatter: Optional[LogFormatter] = None,
                 name: Optional[str] = None) -> None:
        if not isinstance(minimum_level, LogLevel):
            raise ValueError("Handler minimum level must be a LogLevel.")
        if formatter is not None and not isinstance(formatter, LogFormatter):
            raise TypeError("Formatter must implement LogFormatter.")
        self.minimum_level = minimum_level
        self.formatter = formatter or TextFormatter()
        self.name = name or type(self).__name__
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("Handler name cannot be empty.")
        self._lock = threading.Lock()
        self._closed = False

    def handle(self, record: LogRecord) -> bool:
        """Filter by handler threshold and emit atomically for this instance."""
        if not isinstance(record, LogRecord):
            raise TypeError("Handlers accept LogRecord instances only.")
        if record.level < self.minimum_level:
            return False
        with self._lock:
            if self._closed:
                raise HandlerClosedError(f"Handler {self.name} is closed.")
            self.emit(record)
        return True

    @abstractmethod
    def emit(self, record: LogRecord) -> None:
        """Write one accepted record to the handler's destination."""

    def close(self) -> None:
        """Mark the handler closed; subclasses release owned resources first."""
        with self._lock:
            self._closed = True

    def __enter__(self) -> LogHandler:
        if self._closed:
            raise HandlerClosedError(f"Handler {self.name} is closed.")
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()


class ConsoleHandler(LogHandler):
    """Write formatted records to a text stream, defaulting to stdout."""

    def __init__(self, stream: Optional[TextIO] = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._stream = stream if stream is not None else sys.stdout

    def emit(self, record: LogRecord) -> None:
        self._stream.write(self.formatter.format(record) + "\n")
        self._stream.flush()


class FileHandler(LogHandler):
    """Append formatted records to an owned UTF-8 file stream."""

    def __init__(self, path: str | Path, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.path = Path(path)
        self._stream = self.path.open("a", encoding="utf-8")

    def emit(self, record: LogRecord) -> None:
        self._stream.write(self.formatter.format(record) + "\n")
        self._stream.flush()

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                try:
                    self._stream.close()
                finally:
                    self._closed = True


class MemoryHandler(LogHandler):
    """Store accepted structured records in a thread-safe in-memory list."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._records: list[LogRecord] = []

    @property
    def records(self) -> tuple[LogRecord, ...]:
        with self._lock:
            return tuple(self._records)

    def emit(self, record: LogRecord) -> None:
        self._records.append(record)


class HandlerDispatchError(LoggerError):
    """Raised after dispatch if strict handler-error behavior was requested."""

    def __init__(self, failures: tuple[HandlerFailure, ...]) -> None:
        self.failures = failures
        super().__init__(f"{len(failures)} log handler(s) failed.")


class Logger:
    """Thread-safe logger that filters then broadcasts to handlers in order."""

    def __init__(self, name: str, minimum_level: LogLevel = LogLevel.DEBUG,
                 handlers: tuple[LogHandler, ...] | list[LogHandler] = (),
                 filters: tuple[LogFilter, ...] | list[LogFilter] = (),
                 clock: Optional[Callable[[], datetime]] = None,
                 raise_handler_errors: bool = False) -> None:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Logger name cannot be empty.")
        if not isinstance(minimum_level, LogLevel):
            raise ValueError("Logger minimum level must be a LogLevel.")
        if not isinstance(raise_handler_errors, bool):
            raise ValueError("raise_handler_errors must be bool.")
        if any(not isinstance(handler, LogHandler) for handler in handlers):
            raise TypeError("Every handler must implement LogHandler.")
        if any(not isinstance(log_filter, LogFilter) for log_filter in filters):
            raise TypeError("Every filter must implement LogFilter.")
        self.name = name.strip()
        self.minimum_level = minimum_level
        self._handlers = list(handlers)
        self._filter_chain: LogFilter = LevelFilter(minimum_level)
        current = self._filter_chain
        for log_filter in filters:
            current = current.set_next(log_filter)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._raise_handler_errors = raise_handler_errors
        self._condition = threading.Condition()
        self._active_dispatches = 0
        self._closing = False
        self._closed = False
        self._failures: list[HandlerFailure] = []

    @property
    def handler_failures(self) -> tuple[HandlerFailure, ...]:
        with self._condition:
            return tuple(self._failures)

    def add_handler(self, handler: LogHandler) -> None:
        """Append a handler; dispatch order follows registration order."""
        if not isinstance(handler, LogHandler):
            raise TypeError("Handler must implement LogHandler.")
        with self._condition:
            if self._closing or self._closed:
                raise LoggerClosedError("Cannot add a handler to a closing/closed logger.")
            self._handlers.append(handler)

    def log(self, level: LogLevel, message: str, **context: Any) -> Optional[LogRecord]:
        """Create, filter and broadcast one structured record; return it if accepted."""
        if not isinstance(level, LogLevel):
            raise ValueError("Level must be a LogLevel.")
        if not isinstance(message, str):
            raise ValueError("Message must be a string.")
        with self._condition:
            if self._closing or self._closed:
                raise LoggerClosedError("Logger is closing or closed.")
            self._active_dispatches += 1
            handlers = tuple(self._handlers)
        try:
            record = LogRecord(self._clock(), level, self.name, message, context)
            accepted = self._filter_chain.handle(record)
            if accepted is None:
                return None
            failures: list[HandlerFailure] = []
            for handler in handlers:
                try:
                    handler.handle(accepted)
                except Exception as error:  # continue fan-out; retain diagnostic details
                    failure = HandlerFailure(
                        handler.name, type(error).__name__, str(error))
                    failures.append(failure)
                    with self._condition:
                        self._failures.append(failure)
            if failures and self._raise_handler_errors:
                raise HandlerDispatchError(tuple(failures))
            return accepted
        finally:
            with self._condition:
                self._active_dispatches -= 1
                if self._active_dispatches == 0:
                    self._condition.notify_all()

    def debug(self, message: str, **context: Any) -> Optional[LogRecord]:
        return self.log(LogLevel.DEBUG, message, **context)

    def info(self, message: str, **context: Any) -> Optional[LogRecord]:
        return self.log(LogLevel.INFO, message, **context)

    def warning(self, message: str, **context: Any) -> Optional[LogRecord]:
        return self.log(LogLevel.WARNING, message, **context)

    def error(self, message: str, **context: Any) -> Optional[LogRecord]:
        return self.log(LogLevel.ERROR, message, **context)

    def critical(self, message: str, **context: Any) -> Optional[LogRecord]:
        return self.log(LogLevel.CRITICAL, message, **context)

    def close(self) -> None:
        """Wait for active dispatches, then close each handler exactly once."""
        with self._condition:
            if self._closed:
                return
            if self._closing:
                while not self._closed:
                    self._condition.wait()
                return
            self._closing = True
            while self._active_dispatches:
                self._condition.wait()
            handlers = tuple(self._handlers)

        for handler in handlers:
            try:
                handler.close()
            except Exception as error:
                failure = HandlerFailure(handler.name, type(error).__name__, str(error))
                with self._condition:
                    self._failures.append(failure)

        with self._condition:
            self._closed = True
            self._closing = False
            self._condition.notify_all()

    def __enter__(self) -> Logger:
        with self._condition:
            if self._closing or self._closed:
                raise LoggerClosedError("Logger is closing or closed.")
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()
