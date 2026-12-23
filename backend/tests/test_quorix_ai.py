from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_quorix_ai_assist_respects_tenant_context():
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "owner@demo.quorix.app", "password": "QuorixDemo123!", "org_id": "org-demo"},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]

    res = client.post(
        "/api/v1/ai/assist",
        headers={"Authorization": f"Bearer {token}"},
        json={"prompt": "¿Cómo reviso los flujos y aprobaciones de finanzas?", "department": "finanzas"},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["assistant"] == "Quorix AI"
    assert data["org_id"] == "org-demo"
    assert isinstance(data["answer"], str) and len(data["answer"]) > 10
