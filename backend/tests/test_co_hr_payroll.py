import uuid
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_hr_onboarding_supports_payroll_and_strategic():
    r_emp = client.post(
        "/api/v1/erp/co/hr/employees",
        json={
            "org_id": "org_demo",
            "branch_code": "SUC-01",
            "full_name": "Carlos Ruiz",
            "doc_number": f"DOC-{uuid.uuid4().hex[:6]}",
            "role_title": "Cajero POS",
            "contract_type": "Término Indefinido",
            "base_salary_cop": 1900000,
        },
    )
    assert r_emp.status_code == 200
    emp_id = r_emp.json()["employee_id"]

    r_sup = client.post(
        "/api/v1/erp/co/hr/supports",
        json={
            "org_id": "org_demo",
            "employee_id": emp_id,
            "doc_type": "FOTOCEDULA_Y_CONTRATO",
            "file_ref": "soporte_carlos_ruiz.pdf",
        },
    )
    assert r_sup.status_code == 200

    r_sh = client.post(
        "/api/v1/erp/co/hr/shifts-attendance",
        json={
            "org_id": "org_demo",
            "employee_id": emp_id,
            "branch_code": "SUC-01",
            "record_kind": "TURNO_SEMANAL",
            "week_or_date": "2026-W51",
            "hours_val": 44,
            "notes": "Turno apertura tienda",
        },
    )
    assert r_sh.status_code == 200

    r_lv = client.post(
        "/api/v1/erp/co/hr/leave-evaluations",
        json={
            "org_id": "org_demo",
            "employee_id": emp_id,
            "kind": "EVALUACION",
            "status": "APPROVED",
            "days_or_score": 4.8,
            "notes": "Excelente atención en caja",
        },
    )
    assert r_lv.status_code == 200

    idem = f"pay-{uuid.uuid4().hex[:8]}"
    r_pay = client.post(
        "/api/v1/erp/co/hr/payroll/run",
        json={
            "org_id": "org_demo",
            "branch_code": "SUC-01",
            "period_label": "2026-12",
            "overtime_hours": 2,
            "overtime_rate_cop": 15000,
            "sales_commissions_cop": 120000,
            "idempotency_key": idem,
        },
    )
    assert r_pay.status_code == 200
    d_pay = r_pay.json()
    assert d_pay["idempotent_replay"] is False
    assert d_pay["summary"]["overtime_cop"] == 30000.0
    assert d_pay["summary"]["commissions_cop"] == 120000.0

    r_strat = client.get("/api/v1/erp/co/hr/strategic-summary?org_id=org_demo&branch_code=SUC-01")
    assert r_strat.status_code == 200
    assert r_strat.json()["active_headcount"] >= 1
