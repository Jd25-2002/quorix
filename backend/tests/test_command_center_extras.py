from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_favicon_returns_204():
    res = client.get("/favicon.ico")
    assert res.status_code == 204


def test_command_center_includes_audit_filter_and_executions():
    res = client.get("/command-center")
    assert res.status_code == 200
    assert "auditTableBody" in res.text
    assert "/api/v1/audit/events" in res.text
    assert "evento(s) auditado(s)" in res.text
