"""Pruebas automáticas para autenticación con token Bearer firmado."""

from fastapi.testclient import TestClient
from app.core.security import Role, issue_actor_token
from app.main import app

client = TestClient(app)


def test_bearer_token_authenticates_actor_and_enforces_role():
    token = issue_actor_token(
        user_id="usr_sso_finance",
        org_id="org_sso_demo",
        role=Role.FINANCE,
        department="finanzas",
    )
    res = client.get(
        "/api/v1/me/permissions",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["user_id"] == "usr_sso_finance"
    assert body["org_id"] == "org_sso_demo"
    assert body["role"] == "finance"

    invalid = client.get(
        "/api/v1/me/permissions",
        headers={"Authorization": "Bearer token_invalido.firma"},
    )
    assert invalid.status_code == 401
