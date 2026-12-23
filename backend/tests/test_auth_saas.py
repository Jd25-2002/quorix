from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_saas_auth_org_users_and_token_identity():
    super_res = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@quorix.app", "password": "QuorixSuperAdmin123!"},
    )
    assert super_res.status_code == 200
    super_token = super_res.json()["access_token"]
    assert super_res.json()["user"]["role"] == "superadmin"

    users_res = client.get("/api/v1/auth/users", headers={"Authorization": f"Bearer {super_token}"})
    assert users_res.status_code == 200
    assert len(users_res.json()["users"]) >= 1

    owner_res = client.post(
        "/api/v1/auth/login",
        json={"email": "owner@demo.quorix.app", "password": "QuorixDemo123!", "org_id": "org-demo"},
    )
    assert owner_res.status_code == 200
    owner_token = owner_res.json()["access_token"]

    cross_org = client.post(
        "/api/v1/auth/users",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={
            "org_id": "org-siigo-client",
            "email": "intruder@andina.com",
            "full_name": "Intruso",
            "password": "Password123!",
            "role": "viewer",
        },
    )
    assert cross_org.status_code == 403
