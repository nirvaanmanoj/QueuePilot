"""Every error response has the same shape and never leaks internals."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.api.main import create_app


def test_validation_error_shape() -> None:
    with TestClient(create_app()) as client:
        resp = client.post("/jobs", json={"job_type": "bad type!", "priority": 42})
    assert resp.status_code == 422
    err = resp.json()["error"]
    assert err["code"] == "validation_error"
    fields = {d["field"] for d in err["details"]}
    assert {"body.job_type", "body.priority"} <= fields


def test_malformed_json_is_422() -> None:
    with TestClient(create_app()) as client:
        resp = client.post("/jobs", content=b"{not json", headers={"content-type": "application/json"})
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"


def test_invalid_uuid_in_path_is_422() -> None:
    with TestClient(create_app()) as client:
        resp = client.get("/jobs/not-a-uuid")
    assert resp.status_code == 422


def test_unknown_route_shape() -> None:
    with TestClient(create_app()) as client:
        resp = client.get("/does-not-exist")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "not_found"


def test_unexpected_error_hides_internals() -> None:
    app = create_app()

    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("password=hunter2 at /secret/path.py")

    with TestClient(app, raise_server_exceptions=False) as client:
        resp = client.get("/boom")
    assert resp.status_code == 500
    assert resp.json() == {
        "error": {"code": "internal_error", "message": "An unexpected error occurred", "details": None}
    }
    assert "hunter2" not in resp.text
