"""Pruebas automáticas del motor universal de flujos y reglas."""

from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_high_amount_cobro_requires_approval_when_not_approved():
    ops_headers = {
        "X-User-Id": "usr_ops_3",
        "X-Org-Id": "org_flows_demo",
        "X-Role": "ops",
        "X-Department": "operaciones",
    }
    res = client.post(
        "/api/v1/flows/execute",
        json={
            "flow_name": "recordatorio_cartera_mayor",
            "flow_type": "cobros",
            "amount": 9500.0,
            "approve_if_required": False,
        },
        headers=ops_headers,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "pending_approval"
    assert body["requires_approval"] is True


def test_owner_can_approve_and_sync_flow_with_idempotency():
    owner_headers = {
        "X-User-Id": "usr_owner_3",
        "X-Org-Id": "org_flows_demo",
        "X-Role": "owner",
        "X-Department": "direccion",
    }
    payload = {
        "flow_name": "publicar_cierre_mensual",
        "flow_type": "reportes",
        "amount": 0.0,
        "target_provider": "power_bi",
        "idempotency_key": "idem_flow_pbi_101",
        "approve_if_required": True,
        "payload": {"records": [{"metric": "net_margin", "value": 0.24}]},
    }
    first = client.post("/api/v1/flows/execute", json=payload, headers=owner_headers)
    assert first.status_code == 200
    assert first.json()["status"] == "completed"
    assert first.json()["sync_status"] == "synced"

    second = client.post("/api/v1/flows/execute", json=payload, headers=owner_headers)
    assert second.status_code == 200
    assert second.json()["sync_status"] == "idempotent_replay"
