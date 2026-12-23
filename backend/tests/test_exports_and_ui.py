"""Pruebas automáticas para exportación CSV/XLSX y visor del Centro de Comando."""

from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_command_center_ui_renders():
    res = client.get("/command-center")
    assert res.status_code == 200
    assert "Quorix · Centro de Comando" in res.text
    assert "Visor de Bitácora de Auditoría" in res.text


def test_export_csv_and_xlsx_for_authorized_role():
    headers = {
        "X-User-Id": "usr_owner_exp",
        "X-Org-Id": "org_exp_demo",
        "X-Role": "owner",
        "X-Department": "finanzas",
    }
    csv_res = client.get("/api/v1/reports/double-layer/export.csv?department=finanzas", headers=headers)
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers.get("content-type", "")
    assert "cash_available" in csv_res.text

    xlsx_res = client.get("/api/v1/reports/double-layer/export.xlsx?department=finanzas", headers=headers)
    assert xlsx_res.status_code == 200
    assert "spreadsheetml" in xlsx_res.headers.get("content-type", "")
    assert len(xlsx_res.content) > 100

def test_export_csv_and_xlsx_with_bearer_token():
    from app.core.security import Role, issue_actor_token

    token = issue_actor_token(
        user_id="usr_bearer_exp",
        org_id="org_bearer_exp_demo",
        role=Role.OWNER,
        department="finanzas",
    )
    headers = {"Authorization": f"Bearer {token}"}

    csv_res = client.get("/api/v1/reports/double-layer/export.csv?department=finanzas", headers=headers)
    assert csv_res.status_code == 200
    assert "org_bearer_exp_demo" in csv_res.text

    xlsx_res = client.get("/api/v1/reports/double-layer/export.xlsx?department=finanzas", headers=headers)
    assert xlsx_res.status_code == 200
    assert len(xlsx_res.content) > 100
