from __future__ import annotations

import json
import logging

from app.logging_setup import JsonFormatter


def _record(msg: str, **extra: object) -> logging.LogRecord:
    record = logging.makeLogRecord({"name": "queuepilot.test", "levelname": "INFO", "msg": msg})
    for key, value in extra.items():
        setattr(record, key, value)
    return record


def test_json_formatter_emits_one_parseable_object() -> None:
    line = JsonFormatter().format(_record("job claimed"))
    data = json.loads(line)
    assert data["msg"] == "job claimed"
    assert data["level"] == "INFO"
    assert data["logger"] == "queuepilot.test"
    assert "ts" in data


def test_json_formatter_includes_extra_context_fields() -> None:
    line = JsonFormatter().format(_record("job claimed", job_id="abc", worker_id="w-1"))
    data = json.loads(line)
    assert data["job_id"] == "abc"
    assert data["worker_id"] == "w-1"


def test_json_formatter_includes_exception_text() -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        import sys

        record = _record("handler crashed")
        record.exc_info = sys.exc_info()
    data = json.loads(JsonFormatter().format(record))
    assert "ValueError: boom" in data["exc"]
