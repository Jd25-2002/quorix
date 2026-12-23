import uuid
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_linked_sale_idempotency_compensation_and_rules():
    idem = f"sale-idem-{uuid.uuid4().hex[:8]}"
    r1 = client.post(
        "/api/v1/erp/co/sagas/linked-sale",
        json={
            "org_id": "org_demo",
            "branch_code": "SUC-BOSA-01",
            "channel": "POS",
            "sku": "SKU-RET-001",
            "qty": 2,
            "unit_price": 50000,
            "discount_pct": 10,
            "iva_rate": 0.19,
            "customer_id": "CLI-100",
            "idempotency_key": idem,
        },
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["idempotent_replay"] is False
    assert d1["steps_recorded"] == 5
    tx_group_id = d1["tx_group_id"]

    r2 = client.post(
        "/api/v1/erp/co/sagas/linked-sale",
        json={
            "org_id": "org_demo",
            "branch_code": "SUC-BOSA-01",
            "channel": "POS",
            "sku": "SKU-RET-001",
            "qty": 2,
            "unit_price": 50000,
            "discount_pct": 10,
            "iva_rate": 0.19,
            "customer_id": "CLI-100",
            "idempotency_key": idem,
        },
    )
    assert r2.status_code == 200
    assert r2.json()["idempotent_replay"] is True

    r_comp = client.post(
        "/api/v1/erp/co/sagas/compensate",
        json={
            "org_id": "org_demo",
            "tx_group_id": tx_group_id,
            "reason": "DEVOLUCION_CLIENTE",
            "refund_amount": 107100.0,
            "restore_qty": 2,
            "sku": "SKU-RET-001",
            "idempotency_key": f"comp-{idem}",
        },
    )
    assert r_comp.status_code == 200
    assert r_comp.json()["status"] == "COMPENSATED"

    r_trace = client.get(f"/api/v1/erp/co/saga/{tx_group_id}/trace?org_id=org_demo")
    assert r_trace.status_code == 200
    trace = r_trace.json()
    assert trace["status"] == "COMPENSATED"
    assert len(trace["steps"]) == 7

    r_rules = client.get("/api/v1/erp/co/rules/versioned?org_id=org_demo")
    assert r_rules.status_code == 200
    assert len(r_rules.json()["rules"]) >= 2


def test_linked_procurement_uses_versioned_iva_and_is_idempotent():
    idem = f"proc-idem-{uuid.uuid4().hex[:8]}"
    r1 = client.post(
        "/api/v1/erp/co/sagas/linked-procurement",
        json={
            "org_id": "org_demo",
            "branch_code": "SUC-BOSA-01",
            "supplier_id": "PROV-890",
            "sku": "SKU-RET-001",
            "qty": 5,
            "unit_cost": 20000,
            "idempotency_key": idem,
        },
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["idempotent_replay"] is False
    assert d1["steps_recorded"] == 4
    assert d1["summary"]["iva_rate"] == 0.19
    assert d1["summary"]["total_payable"] == 119000.0

    r2 = client.post(
        "/api/v1/erp/co/sagas/linked-procurement",
        json={
            "org_id": "org_demo",
            "branch_code": "SUC-BOSA-01",
            "supplier_id": "PROV-890",
            "sku": "SKU-RET-001",
            "qty": 5,
            "unit_cost": 20000,
            "idempotency_key": idem,
        },
    )
    assert r2.status_code == 200
    assert r2.json()["idempotent_replay"] is True
