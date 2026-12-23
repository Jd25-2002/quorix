"""Pruebas automáticas del Hub de Conectores e idempotencia."""

from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_connectors_status_and_idempotent_sync():
    headers = {
        "X-User-Id": "usr_ops_9",
        "X-Org-Id": "org_quorix_demo",
        "X-Role": "ops",
        "X-Department": "operaciones",
    }
    status_res = client.get("/api/v1/connectors/status", headers=headers)
    assert status_res.status_code == 200
    providers = {item["provider"] for item in status_res.json()}
    assert {"microsoft_365", "google_workspace", "power_bi", "office_files"}.issubset(providers)

    body = {
        "provider": "power_bi",
        "operation": "publish_double_layer_metrics",
        "idempotency_key": "idem_pbi_001",
        "payload": {"records": [{"kpi": "liquidity_coverage_ratio", "value": 3.0}]},
    }
    first = client.post("/api/v1/connectors/sync", json=body, headers=headers)
    assert first.status_code == 200
    assert first.json()["status"] == "synced"

    second = client.post("/api/v1/connectors/sync", json=body, headers=headers)
    assert second.status_code == 200
    assert second.json()["status"] == "idempotent_replay"
