import uuid
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)
HEADERS = {"X-Org-Id": "org_demo", "X-Actor": "qa@quorix.co", "X-Role": "admin"}

def test_co_sagas_and_bi():
    tag = uuid.uuid4().hex[:8]
    sale_payload = {"branch_code": "SUC-01", "warehouse_code": "BOD-CD-01", "sku": "SKU-RET-001", "qty": 1, "unit_price_cop": 50000, "discount_pct": 0, "tax_code": "IVA_GENERAL", "doc_mode": "POS_EQUIVALENTE", "payment_method": "CASH_COP", "customer_id": "CLI-1001", "idempotency_key": f"qa_sale_{tag}"}
    r1 = client.post("/api/v1/erp/co/sales/integrated-checkout", json=sale_payload, headers=HEADERS)
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["idempotent_replay"] is False

    r2 = client.post("/api/v1/erp/co/sales/integrated-checkout", json=sale_payload, headers=HEADERS)
    assert r2.status_code == 200, r2.text
    assert r2.json()["idempotent_replay"] is True
    assert r2.json()["tx_group_id"] == d1["tx_group_id"]

    ret_payload = {"origin_tx_group_id": d1["tx_group_id"], "branch_code": "SUC-01", "sku": "SKU-RET-001", "qty": 1, "refund_amount_cop": d1["total_cop"], "customer_id": "CLI-1001", "reason": "DEVOLUCION_CLIENTE", "idempotency_key": f"qa_ret_{tag}"}
    r_ret = client.post("/api/v1/erp/co/sales/return-credit-note", json=ret_payload, headers=HEADERS)
    assert r_ret.status_code == 200, r_ret.text
    assert r_ret.json()["credit_note_doc"].startswith("NC-CO-")

    pur_payload = {"supplier_nit": "900123456-7", "branch_code": "SUC-01", "warehouse_code": "BOD-CD-01", "sku": "SKU-RET-001", "qty": 2, "unit_cost_cop": 15000, "doc_mode": "DOC_SOPORTE_CO", "idempotency_key": f"qa_pur_{tag}"}
    r_pur = client.post("/api/v1/erp/co/purchases/receive", json=pur_payload, headers=HEADERS)
    assert r_pur.status_code == 200, r_pur.text
    assert r_pur.json()["subtotal_cop"] == 30000.0

    bad_sale = dict(sale_payload, qty=999999, idempotency_key=f"qa_fail_{tag}")
    r_fail = client.post("/api/v1/erp/co/sales/integrated-checkout", json=bad_sale, headers=HEADERS)
    assert r_fail.status_code == 409

    r_bi = client.get("/api/v1/erp/co/bi/summary", headers=HEADERS)
    assert r_bi.status_code == 200, r_bi.text
    assert "kpis" in r_bi.json()


def test_co_transfer_shift_and_trace():
    tag = uuid.uuid4().hex[:8]
    r_trf = client.post("/api/v1/erp/co/transfers/branch", json={"from_branch_code": "SUC-01", "to_branch_code": "SUC-02", "from_warehouse_code": "BOD-CD-01", "to_warehouse_code": "BOD-SUC-02", "sku": "SKU-RET-001", "qty": 1, "idempotency_key": f"qa_trf_{tag}"}, headers=HEADERS)
    assert r_trf.status_code == 200, r_trf.text
    tx_id = r_trf.json()["tx_group_id"]

    r_pos = client.post("/api/v1/erp/co/pos/close-shift", json={"branch_code": "SUC-01", "shift_id": "SHIFT-QA", "declared_cash_cop": 100000, "expected_cash_cop": 100000, "idempotency_key": f"qa_pos_{tag}"}, headers=HEADERS)
    assert r_pos.status_code == 200, r_pos.text

    r_tr = client.get(f"/api/v1/erp/co/transactions/{tx_id}", headers=HEADERS)
    assert r_tr.status_code == 200, r_tr.text
    assert len(r_tr.json()["steps"]) >= 2
