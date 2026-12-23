"""Pruebas automáticas de seguridad RBAC, auditoría y aislamiento por organización."""

from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_health_endpoint():
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_viewer_cannot_execute_flow_and_denial_is_audited():
    headers = {
        "X-User-Id": "usr_viewer_1",
        "X-Org-Id": "org_acme",
        "X-Role": "viewer",
        "X-Department": "finanzas",
    }
    res = client.post(
        "/api/v1/flows/execute",
        json={"flow_name": "cobro_recordatorio", "target_system": "microsoft_365"},
        headers=headers,
    )
    assert res.status_code == 403

    owner_headers = {
        "X-User-Id": "usr_owner_1",
        "X-Org-Id": "org_acme",
        "X-Role": "owner",
        "X-Department": "direccion",
    }
    audit_res = client.get("/api/v1/audit/events", headers=owner_headers)
    assert audit_res.status_code == 200
    events = audit_res.json()
    assert any(ev["outcome"] == "denied" and ev["user_id"] == "usr_viewer_1" for ev in events)


def test_audit_isolates_organizations():
    ops_headers = {
        "X-User-Id": "usr_ops_1",
        "X-Org-Id": "org_beta",
        "X-Role": "ops",
        "X-Department": "operaciones",
    }
    exec_res = client.post(
        "/api/v1/flows/execute",
        json={"flow_name": "sync_hoja_cobros", "target_system": "google_sheets"},
        headers=ops_headers,
    )
    assert exec_res.status_code == 200

    owner_acme_headers = {
        "X-User-Id": "usr_owner_1",
        "X-Org-Id": "org_acme",
        "X-Role": "owner",
        "X-Department": "direccion",
    }
    acme_events = client.get("/api/v1/audit/events", headers=owner_acme_headers).json()
    assert all(ev["org_id"] == "org_acme" for ev in acme_events)

def test_audit_events_filters_by_outcome_and_action():
    owner_headers = {
        "X-User-Id": "usr_owner_aud_filter",
        "X-Org-Id": "org_aud_filter_demo",
        "X-Role": "owner",
        "X-Department": "finanzas",
    }
    viewer_headers = {
        "X-User-Id": "usr_viewer_aud_filter",
        "X-Org-Id": "org_aud_filter_demo",
        "X-Role": "viewer",
        "X-Department": "finanzas",
    }

    denied_res = client.post(
        "/api/v1/flows/execute",
        json={
            "flow_name": "cobro_denegado_filtro",
            "flow_type": "cobros",
            "amount": 1500.0,
            "approve_if_required": False,
        },
        headers=viewer_headers,
    )
    assert denied_res.status_code == 403

    allowed_res = client.post(
        "/api/v1/flows/execute",
        json={
            "flow_name": "cobro_permitido_filtro",
            "flow_type": "cobros",
            "amount": 1500.0,
            "approve_if_required": False,
        },
        headers=owner_headers,
    )
    assert allowed_res.status_code == 200

    res_denied = client.get("/api/v1/audit/events?outcome=denied", headers=owner_headers)
    assert res_denied.status_code == 200
    denied_events = res_denied.json()
    assert len(denied_events) >= 1
    assert all(ev.get("org_id") == "org_aud_filter_demo" for ev in denied_events)
    assert all(ev.get("outcome") == "denied" for ev in denied_events)

    res_action = client.get("/api/v1/audit/events?action=flows:execute", headers=owner_headers)
    assert res_action.status_code == 200
    action_events = res_action.json()
    assert len(action_events) >= 2
    assert all(ev.get("action") == "flows:execute" for ev in action_events)
