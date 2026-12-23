"""Pruebas automáticas para aprobación de flujos pendientes con RBAC y auditoría."""

from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_approve_pending_flow_requires_permission_and_completes_for_owner():
    org = "org_approval_flow_test"
    ops_headers = {
        "X-User-Id": "usr_ops_appr",
        "X-Org-Id": org,
        "X-Role": "ops",
        "X-Department": "cobros",
    }
    owner_headers = {
        "X-User-Id": "usr_owner_appr",
        "X-Org-Id": org,
        "X-Role": "owner",
        "X-Department": "direccion",
    }

    created = client.post(
        "/api/v1/flows/execute",
        json={
            "flow_name": "cobro_cliente_corporativo",
            "flow_type": "cobros",
            "amount": 12000.0,
            "approve_if_required": False,
        },
        headers=ops_headers,
    )
    assert created.status_code == 200
    exec_id = created.json()["execution_id"]
    assert created.json()["status"] == "pending_approval"

    denied = client.post(f"/api/v1/flows/{exec_id}/approve", headers=ops_headers)
    assert denied.status_code == 403

    approved = client.post(f"/api/v1/flows/{exec_id}/approve", headers=owner_headers)
    assert approved.status_code == 200
    assert approved.json()["status"] == "completed"


def test_cannot_approve_flow_from_another_organization():
    org_a = "org_iso_a"
    org_b = "org_iso_b"
    owner_a = {
        "X-User-Id": "usr_a",
        "X-Org-Id": org_a,
        "X-Role": "owner",
        "X-Department": "finanzas",
    }
    owner_b = {
        "X-User-Id": "usr_b",
        "X-Org-Id": org_b,
        "X-Role": "owner",
        "X-Department": "finanzas",
    }

    created = client.post(
        "/api/v1/flows/execute",
        json={
            "flow_name": "pago_proveedor_a",
            "flow_type": "pagos",
            "amount": 9500.0,
            "approve_if_required": False,
        },
        headers=owner_a,
    )
    assert created.status_code == 200
    exec_id = created.json()["execution_id"]

    cross_org = client.post(f"/api/v1/flows/{exec_id}/approve", headers=owner_b)
    assert cross_org.status_code == 404

def test_approving_already_approved_flow_does_not_duplicate_badge():
    owner_headers = {
        "X-User-Id": "usr_owner_badge",
        "X-Org-Id": "org_badge_demo",
        "X-Role": "owner",
        "X-Department": "finanzas",
    }
    created = client.post(
        "/api/v1/flows/execute",
        json={
            "flow_name": "cobro_alto_badge",
            "flow_type": "cobros",
            "amount": 9000.0,
            "approve_if_required": False,
        },
        headers=owner_headers,
    )
    assert created.status_code == 200
    execution_id = created.json()["execution_id"]

    first = client.post(f"/api/v1/flows/{execution_id}/approve", json={}, headers=owner_headers)
    second = client.post(f"/api/v1/flows/{execution_id}/approve", json={}, headers=owner_headers)

    assert first.status_code == 200
    assert second.status_code == 200
    summary = second.json()["summary"]
    assert summary.count("[Aprobado en Centro de Comando]") == 1

def test_executions_list_isolates_organizations():
    headers_a = {
        "X-User-Id": "usr_owner_a",
        "X-Org-Id": "org_iso_a",
        "X-Role": "owner",
        "X-Department": "finanzas",
    }
    headers_b = {
        "X-User-Id": "usr_owner_b",
        "X-Org-Id": "org_iso_b",
        "X-Role": "owner",
        "X-Department": "finanzas",
    }

    res_a = client.post(
        "/api/v1/flows/execute",
        json={
            "flow_name": "cobro_org_a",
            "flow_type": "cobros",
            "amount": 2500.0,
            "approve_if_required": False,
        },
        headers=headers_a,
    )
    assert res_a.status_code == 200
    exec_id_a = res_a.json()["execution_id"]

    list_a = client.get("/api/v1/flows/executions", headers=headers_a)
    list_b = client.get("/api/v1/flows/executions", headers=headers_b)

    assert list_a.status_code == 200
    assert list_b.status_code == 200

    ids_a = [item["execution_id"] for item in list_a.json()]
    ids_b = [item["execution_id"] for item in list_b.json()]

    assert exec_id_a in ids_a
    assert exec_id_a not in ids_b
