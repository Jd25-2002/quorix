import uuid
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)
HEADERS = {"X-Org-Id": "org_demo", "X-Actor": "qa.ops@quorix.co", "X-Role": "admin"}


def test_07_08_09_omnichannel_pricing_branch_ops():
    tag = uuid.uuid4().hex[:8]

    # 07_Omnichannel + idempotencia + trazabilidad de saga
    idem_omni = f"qa_omni_{tag}"
    r1 = client.post(
        "/api/v1/erp/co/omnichannel/orders",
        json={
            "channel": "WEB_STORE",
            "fulfillment_mode": "BOPIS",
            "branch_code": "SUC-01",
            "sku": "SKU-RET-001",
            "qty": 2,
            "unit_price_cop": 85000,
            "idempotency_key": idem_omni,
        },
        headers=HEADERS,
    )
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["order"]["total_cop"] == 170000
    assert d1["idempotent_replay"] is False
    tx_omni = d1["order"]["tx_group_id"]

    r1_rep = client.post(
        "/api/v1/erp/co/omnichannel/orders",
        json={
            "channel": "WEB_STORE",
            "fulfillment_mode": "BOPIS",
            "branch_code": "SUC-01",
            "sku": "SKU-RET-001",
            "qty": 2,
            "unit_price_cop": 85000,
            "idempotency_key": idem_omni,
        },
        headers=HEADERS,
    )
    assert r1_rep.status_code == 200, r1_rep.text
    assert r1_rep.json()["idempotent_replay"] is True

    r_tr = client.get(f"/api/v1/erp/co/transactions/{tx_omni}", headers=HEADERS)
    assert r_tr.status_code == 200, r_tr.text
    assert r_tr.json()["transaction"]["area_code"] == "07_Omnichannel"

    # 08_Pricing (100,000 COP con 10% dto -> 90,000 neto + 19% IVA 17,100 = 107,100 unitario)
    r2 = client.post(
        "/api/v1/erp/co/pricing/evaluate",
        json={
            "sku": "SKU-RET-001",
            "price_list": "RETAIL_COP_STD",
            "base_price_cop": 100000,
            "discount_pct": 10.0,
            "iva_rate": 0.19,
            "qty": 2,
        },
        headers=HEADERS,
    )
    assert r2.status_code == 200, r2.text
    ev = r2.json()["evaluation"]
    assert ev["net_unit_cop"] == 90000
    assert ev["iva_unit_cop"] == 17100
    assert ev["final_unit_cop"] == 107100
    assert ev["total_cop"] == 214200

    # 09_Branch_Ops + idempotencia
    idem_chk = f"qa_chk_{tag}"
    r3 = client.post(
        "/api/v1/erp/co/branch-ops/checklist",
        json={
            "branch_code": "SUC-01",
            "shift_phase": "OPENING",
            "items": ["POS_ONLINE", "CASH_DRAWER_SEALED"],
            "passed": True,
            "notes": "Apertura OK",
            "idempotency_key": idem_chk,
        },
        headers=HEADERS,
    )
    assert r3.status_code == 200, r3.text
    assert r3.json()["idempotent_replay"] is False

    r3_rep = client.post(
        "/api/v1/erp/co/branch-ops/checklist",
        json={
            "branch_code": "SUC-01",
            "shift_phase": "OPENING",
            "items": ["POS_ONLINE", "CASH_DRAWER_SEALED"],
            "passed": True,
            "notes": "Apertura OK",
            "idempotency_key": idem_chk,
        },
        headers=HEADERS,
    )
    assert r3_rep.status_code == 200, r3_rep.text
    assert r3_rep.json()["idempotent_replay"] is True

    # Resumen consolidado
    r4 = client.get("/api/v1/erp/co/ops-extended/summary", headers=HEADERS)
    assert r4.status_code == 200, r4.text
    assert r4.json()["omnichannel_orders_count"] >= 1
    assert r4.json()["pricing_evaluations_count"] >= 1
    assert r4.json()["branch_checklists_count"] >= 1
