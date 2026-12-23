"""Pruebas automáticas de persistencia en base de datos para auditoría y flujos."""

from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_flow_and_audit_persist_and_can_be_listed():
    headers = {
        "X-User-Id": "usr_owner_persist",
        "X-Org-Id": "org_persist_demo",
        "X-Role": "owner",
        "X-Department": "direccion",
    }
    exec_res = client.post(
        "/api/v1/flows/execute",
        json={
            "flow_name": "conciliar_caja_diaria",
            "flow_type": "reportes",
            "amount": 0.0,
            "target_provider": "office_files",
            "approve_if_required": True,
        },
        headers=headers,
    )
    assert exec_res.status_code == 200

    list_res = client.get("/api/v1/flows/executions", headers=headers)
    assert list_res.status_code == 200
    assert any(item["flow_name"] == "conciliar_caja_diaria" for item in list_res.json())

    audit_res = client.get("/api/v1/audit/events", headers=headers)
    assert audit_res.status_code == 200
    assert any(ev["resource"] == "flow:conciliar_caja_diaria" for ev in audit_res.json())
