"""Pruebas automáticas del motor de informes de doble capa."""

from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_finance_double_layer_report_includes_executive_and_technical_layers():
    headers = {
        "X-User-Id": "usr_fin_1",
        "X-Org-Id": "org_quorix_demo",
        "X-Role": "finance",
        "X-Department": "finanzas",
    }
    res = client.post(
        "/api/v1/reports/double-layer",
        json={
            "department": "finanzas",
            "industry_profile": "retail",
            "snapshot": {"cash_available": 60000.0, "receivable_due": 20000.0},
        },
        headers=headers,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["department"] == "finanzas"
    assert body["executive_layer"]["headline"]
    assert len(body["executive_layer"]["recommended_actions"]) >= 1
    assert len(body["technical_layer"]["metrics"]) >= 2
    assert any(m["key"] == "liquidity_coverage_ratio" for m in body["technical_layer"]["metrics"])


def test_quick_report_endpoint_works_for_department():
    headers = {
        "X-User-Id": "usr_ops_2",
        "X-Org-Id": "org_quorix_demo",
        "X-Role": "ops",
        "X-Department": "operaciones",
    }
    res = client.get("/api/v1/reports/double-layer/quick?department=operaciones", headers=headers)
    assert res.status_code == 200
    assert res.json()["department"] == "operaciones"
