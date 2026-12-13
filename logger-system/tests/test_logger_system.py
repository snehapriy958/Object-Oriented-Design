"""Deterministic tests for filtering, formatting, handlers and concurrency."""

import json
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path

from logger_system import (
    ConsoleHandler, FileHandler, HandlerClosedError, HandlerDispatchError,
    JSONFormatter, LevelFilter, LogFilter, LogHandler, LogLevel, LogRecord,
    Logger, LoggerClosedError, MemoryHandler, TextFormatter,
)


FIXED_TIME = datetime(2026, 2, 3, 4, 5, 6, tzinfo=timezone.utc)


class RecordingFilter(LogFilter):
    def __init__(self, label, seen, allow=True):
        super().__init__()
        self.label = label
        self.seen = seen
        self.allow = allow

    def accept(self, record):
        self.seen.append((self.label, record.message))
        return self.allow


class RecordingHandler(LogHandler):
    def __init__(self, label, events):
        super().__init__(name=label)
        self.events = events

    def emit(self, record):
        self.events.append((self.name, record.message))


class FailingHandler(LogHandler):
    def emit(self, record):
        raise OSError("simulated destination failure")


class LoggerSystemTests(unittest.TestCase):
    def make_logger(self, handlers, minimum_level=LogLevel.DEBUG, **kwargs):
        clock = kwargs.pop("clock", lambda: FIXED_TIME)
        return Logger("test", minimum_level=minimum_level, handlers=handlers,
                      clock=clock, **kwargs)

    def test_all_severity_levels_are_structured(self):
        memory = MemoryHandler()
        logger = self.make_logger([memory])
        levels = [LogLevel.DEBUG, LogLevel.INFO, LogLevel.WARNING,
                  LogLevel.ERROR, LogLevel.CRITICAL]
        for level in levels:
            logger.log(level, level.name.lower())
        self.assertEqual([record.level for record in memory.records], levels)
        self.assertTrue(all(record.timestamp == FIXED_TIME for record in memory.records))
        self.assertTrue(all(record.logger_name == "test" for record in memory.records))
        logger.close()

    def test_logger_level_filtering(self):
        memory = MemoryHandler()
        logger = self.make_logger([memory], minimum_level=LogLevel.INFO)
        self.assertIsNone(logger.debug("filtered"))
        self.assertIsNotNone(logger.info("kept"))
        self.assertEqual([record.message for record in memory.records], ["kept"])
        logger.close()

    def test_handler_level_filtering(self):
        memory = MemoryHandler(minimum_level=LogLevel.WARNING)
        logger = self.make_logger([memory])
        for level in (LogLevel.DEBUG, LogLevel.INFO, LogLevel.WARNING,
                      LogLevel.ERROR, LogLevel.CRITICAL):
            logger.log(level, level.name)
        self.assertEqual([record.level for record in memory.records],
                         [LogLevel.WARNING, LogLevel.ERROR, LogLevel.CRITICAL])
        logger.close()

    def test_console_output_and_text_format(self):
        import io

        output = io.StringIO()
        handler = ConsoleHandler(stream=output, formatter=TextFormatter(
            "{level} {logger_name}: {message}{context}"))
        logger = self.make_logger([handler])
        logger.info("created", item_id=9)
        self.assertEqual(output.getvalue(), 'INFO test: created {"item_id": 9}\n')
        logger.close()

    def test_file_output_uses_temporary_directory_and_closes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "application.log"
            handler = FileHandler(path, formatter=TextFormatter("{level}:{message}"))
            logger = self.make_logger([handler])
            logger.error("failed")
            logger.close()
            self.assertEqual(path.read_text(encoding="utf-8"), "ERROR:failed\n")
            with self.assertRaises(LoggerClosedError):
                logger.info("after close")

    def test_json_format_and_context(self):
        memory = MemoryHandler()
        logger = self.make_logger([memory])
        record = logger.info("request completed", request_id="r-1", status=200)
        data = json.loads(JSONFormatter().format(record))
        self.assertEqual(data, {
            "timestamp": FIXED_TIME.isoformat(),
            "level": "INFO",
            "logger_name": "test",
            "message": "request completed",
            "context": {"request_id": "r-1", "status": 200},
        })
        with self.assertRaises(TypeError):
            record.context["new"] = "value"
        logger.close()

    def test_multiple_handlers_broadcast_and_preserve_registration_order(self):
        events = []
        first = RecordingHandler("first", events)
        second = RecordingHandler("second", events)
        logger = self.make_logger([first, second])
        logger.warning("fanout")
        self.assertEqual(events, [("first", "fanout"), ("second", "fanout")])
        logger.close()

    def test_filter_chain_order_and_propagation(self):
        seen = []
        events = []
        first = RecordingFilter("first", seen)
        second = RecordingFilter("second", seen)
        first.set_next(second)
        logger = self.make_logger([RecordingHandler("out", events)], filters=[first])
        logger.info("pass")
        self.assertEqual(seen, [("first", "pass"), ("second", "pass")])
        self.assertEqual(events, [("out", "pass")])
        logger.close()

    def test_filter_can_stop_chain_and_handler_broadcast(self):
        seen = []
        events = []
        first = RecordingFilter("reject", seen, allow=False)
        first.set_next(RecordingFilter("never", seen))
        logger = self.make_logger([RecordingHandler("out", events)], filters=[first])
        self.assertIsNone(logger.info("drop"))
        self.assertEqual(seen, [("reject", "drop")])
        self.assertEqual(events, [])
        logger.close()

    def test_filter_chain_cycle_rejected(self):
        seen = []
        first = RecordingFilter("first", seen)
        second = RecordingFilter("second", seen)
        first.set_next(second)
        with self.assertRaises(ValueError):
            second.set_next(first)

    def test_invalid_configuration_and_corrupted_records(self):
        with self.assertRaises(ValueError):
            Logger(" ")
        with self.assertRaises(ValueError):
            Logger("x", minimum_level=10)
        with self.assertRaises(ValueError):
            MemoryHandler(minimum_level=10)
        with self.assertRaises(ValueError):
            TextFormatter("{unknown}")
        with self.assertRaises(ValueError):
            LogRecord(FIXED_TIME, LogLevel.INFO, "x", "message", [])
        memory = MemoryHandler()
        with self.assertRaises(TypeError):
            memory.handle(None)
        logger = self.make_logger([memory], clock=lambda: "not a timestamp")
        with self.assertRaises(ValueError):
            logger.info("bad clock")
        self.assertEqual(memory.records, ())
        logger.close()
        memory.close()
        with self.assertRaises(HandlerClosedError):
            memory.handle(LogRecord(FIXED_TIME, LogLevel.INFO, "x", "closed", {}))

    def test_handler_failure_is_recorded_and_other_handlers_continue(self):
        memory = MemoryHandler()
        logger = self.make_logger([FailingHandler(name="broken"), memory])
        logger.error("still delivered")
        self.assertEqual([record.message for record in memory.records], ["still delivered"])
        self.assertEqual(logger.handler_failures[0].handler_name, "broken")
        self.assertEqual(logger.handler_failures[0].error_type, "OSError")
        logger.close()

    def test_strict_handler_failure_raises_after_fanout(self):
        memory = MemoryHandler()
        logger = self.make_logger([FailingHandler(name="broken"), memory],
                                  raise_handler_errors=True)
        with self.assertRaises(HandlerDispatchError):
            logger.info("all handlers attempted")
        self.assertEqual(len(memory.records), 1)
        logger.close()

    def test_file_handler_close_is_idempotent_and_logger_context_closes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "context.log"
            handler = FileHandler(path)
            with self.make_logger([handler]) as logger:
                logger.info("inside")
            handler.close()
            self.assertIn("inside", path.read_text(encoding="utf-8"))
            with self.assertRaises(HandlerClosedError):
                handler.handle(LogRecord(FIXED_TIME, LogLevel.INFO, "x", "later", {}))

    def test_concurrent_logging_shared_handlers_loses_no_records(self):
        worker_count = 8
        records_per_worker = 60
        memory = MemoryHandler(formatter=JSONFormatter())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "concurrent.jsonl"
            file_handler = FileHandler(path, formatter=JSONFormatter())
            logger = self.make_logger([memory, file_handler])
            barrier = threading.Barrier(worker_count)
            thread_errors = []
            error_lock = threading.Lock()

            def write_records(worker_id):
                try:
                    barrier.wait()
                    for sequence in range(records_per_worker):
                        logger.info("concurrent event", worker=worker_id,
                                    sequence=sequence)
                except Exception as error:  # surface thread errors in the test thread
                    with error_lock:
                        thread_errors.append(error)

            threads = [threading.Thread(target=write_records, args=(worker_id,))
                       for worker_id in range(worker_count)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            logger.close()

            expected_count = worker_count * records_per_worker
            self.assertEqual(thread_errors, [])
            self.assertEqual(len(memory.records), expected_count)
            identities = {(record.context["worker"], record.context["sequence"])
                          for record in memory.records}
            self.assertEqual(len(identities), expected_count)
            file_lines = path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(file_lines), expected_count)
            parsed = [json.loads(line) for line in file_lines]
            self.assertTrue(all(item["message"] == "concurrent event" for item in parsed))
            file_identities = {(item["context"]["worker"], item["context"]["sequence"])
                               for item in parsed}
            self.assertEqual(file_identities, identities)


if __name__ == "__main__":
    unittest.main()
