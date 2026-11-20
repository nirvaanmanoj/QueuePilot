"""Request ids, access logging and HTTP metrics (no services needed)."""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from app.api.main import create_app
from app.logging_setup import RequestIdFilter, request_id_var


def _count(route: str, status: str, method: str = "GET") -> float:
    return REGISTRY.get_sample_value(
        "queuepilot_http_requests_total", {"method": method, "route": route, "status": status}
    ) or 0.0


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def test_request_id_is_generated_and_returned(client: TestClient) -> None:
    rid = client.get("/").headers["x-request-id"]
    assert len(rid) == 32
    assert client.get("/").headers["x-request-id"] != rid  # unique per request


def test_callers_request_id_is_propagated(client: TestClient) -> None:
    assert client.get("/", headers={"X-Request-ID": "trace-abc.123"}).headers["x-request-id"] == "trace-abc.123"


@pytest.mark.parametrize("bad", ["has spaces", "x" * 101, "semi;colon", "<script>"])
def test_unsafe_request_ids_are_replaced(client: TestClient, bad: str) -> None:
    assert client.get("/", headers={"X-Request-ID": bad}).headers["x-request-id"] != bad


def test_metrics_use_route_templates_not_raw_paths(client: TestClient) -> None:
    """Labels must be bounded: /jobs/{job_id}, never one series per job id."""
    before = _count("/jobs/{job_id}", "422")
    client.get("/jobs/not-a-uuid-1")
    client.get("/jobs/not-a-uuid-2")
    assert _count("/jobs/{job_id}", "422") == before + 2


def test_unknown_paths_share_one_label(client: TestClient) -> None:
    before = _count("unmatched", "404")
    client.get("/nope/1")
    client.get("/nope/2")
    assert _count("unmatched", "404") == before + 2


def test_latency_is_recorded(client: TestClient) -> None:
    labels = {"method": "GET", "route": "/"}
    before = REGISTRY.get_sample_value("queuepilot_http_request_duration_seconds_count", labels) or 0
    client.get("/")
    assert REGISTRY.get_sample_value("queuepilot_http_request_duration_seconds_count", labels) == before + 1


def test_access_log_line_carries_request_id(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="queuepilot.access")
    client.get("/jobs/not-a-uuid", headers={"X-Request-ID": "trace-log-1"})
    [record] = [r for r in caplog.records if r.name == "queuepilot.access"]
    assert record.route == "/jobs/{job_id}"  # type: ignore[attr-defined]
    assert record.status == 422  # type: ignore[attr-defined]
    assert record.request_id == "trace-log-1"  # type: ignore[attr-defined]


def test_request_id_filter_tags_records_only_inside_a_request() -> None:
    f = RequestIdFilter()
    outside = logging.makeLogRecord({"msg": "x"})
    f.filter(outside)
    assert not hasattr(outside, "request_id")

    token = request_id_var.set("rid-1")
    try:
        inside = logging.makeLogRecord({"msg": "y"})
        f.filter(inside)
        assert inside.request_id == "rid-1"  # type: ignore[attr-defined]
    finally:
        request_id_var.reset(token)
