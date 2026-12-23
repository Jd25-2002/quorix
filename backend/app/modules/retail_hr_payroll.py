from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core.tx_core import resolve_db_paths, tx_scope
from app.modules.retail_co_integration import _append_step, _ensure_tables

router = APIRouter(prefix="/api/v1/erp/co/hr", tags=["quorix-co-hr-payroll"])


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _db_path() -> Path:
    root = Path(__file__).resolve().parents[2]
    return resolve_db_paths(root)["erp"]


def _ensure_hr_tables(conn: sqlite3.Connection) -> None:
    _ensure_tables(conn)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS qx_hr_employees (
            employee_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            branch_code TEXT NOT NULL,
            full_name TEXT NOT NULL,
            doc_number TEXT NOT NULL,
            email TEXT NOT NULL DEFAULT '',
            role_title TEXT NOT NULL,
            contract_type TEXT NOT NULL,
            start_date TEXT NOT NULL DEFAULT '',
            base_salary_cop REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'ACTIVE',
            created_at TEXT NOT NULL
        )
        """
    )
    existing_emp_cols = {r[1] for r in conn.execute("PRAGMA table_info(qx_hr_employees)").fetchall()}
    if "email" not in existing_emp_cols:
        conn.execute("ALTER TABLE qx_hr_employees ADD COLUMN email TEXT NOT NULL DEFAULT ''")
    if "start_date" not in existing_emp_cols:
        conn.execute("ALTER TABLE qx_hr_employees ADD COLUMN start_date TEXT NOT NULL DEFAULT ''")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS qx_hr_supports (
            support_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            doc_type TEXT NOT NULL,
            file_ref TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS qx_hr_shifts_attendance (
            record_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            branch_code TEXT NOT NULL,
            record_kind TEXT NOT NULL,
            week_or_date TEXT NOT NULL,
            hours_val REAL NOT NULL DEFAULT 0.0,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS qx_hr_leave_evals (
            request_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'APPROVED',
            detail_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS qx_hr_payroll_runs (
            run_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            branch_code TEXT NOT NULL,
            period_label TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            total_base_cop REAL NOT NULL,
            overtime_cop REAL NOT NULL,
            commissions_cop REAL NOT NULL,
            total_payroll_cop REAL NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )


def _append_hr_security_movement(
    conn: sqlite3.Connection,
    org_id: str,
    actor: str,
    action: str,
    detail: str,
    severity: str = "info",
) -> None:
    """Registra trazabilidad en qx_security_ledger si la tabla existe en la BD."""
    tbl = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='qx_security_ledger'"
    ).fetchone()
    if not tbl:
        return
    cols = {r[1] for r in conn.execute("PRAGMA table_info(qx_security_ledger)").fetchall()}
    prev = conn.execute(
        "SELECT event_hash FROM qx_security_ledger WHERE org_id = ? ORDER BY rowid DESC LIMIT 1",
        (org_id,),
    ).fetchone()
    prev_hash = prev[0] if prev and prev[0] else "GENESIS"
    now = _now_iso()
    ev_id = f"sec_{uuid.uuid4().hex[:12]}"
    raw_chain = f"{prev_hash}|{org_id}|{actor}|01_Talento_Nomina|{action}|{detail}|{now}"
    ev_hash = hashlib.sha256(raw_chain.encode("utf-8")).hexdigest()

    row_map = {
        "event_id": ev_id,
        "org_id": org_id,
        "actor": actor,
        "role": "hr_operator",
        "industry": "retail",
        "area": "01. Talento Humano y Nómina",
        "action": action,
        "detail": detail,
        "severity": severity,
        "prev_hash": prev_hash,
        "event_hash": ev_hash,
        "created_at": now,
    }
    chosen = [c for c in row_map if c in cols]
    if chosen:
        conn.execute(
            f"INSERT INTO qx_security_ledger ({', '.join(chosen)}) VALUES ({', '.join('?' for _ in chosen)})",
            [row_map[c] for c in chosen],
        )


class EmployeeOnboardInput(BaseModel):
    org_id: str = "org_demo"
    branch_code: str = "SUC-01"
    full_name: str
    doc_number: str
    email: str = ""
    role_title: str = "Asesor Comercial / POS"
    contract_type: str = "Término Indefinido"
    start_date: str = ""
    base_salary_cop: float = Field(gt=0)


class SupportUploadInput(BaseModel):
    org_id: str = "org_demo"
    employee_id: str
    doc_type: str = "CONTRATO"
    file_ref: str


class ShiftAttendanceInput(BaseModel):
    org_id: str = "org_demo"
    employee_id: str
    branch_code: str = "SUC-01"
    record_kind: str = "TURNO_SEMANAL"
    week_or_date: str = "2026-W51"
    hours_val: float = Field(ge=0, default=44.0)
    notes: str = ""


class LeaveEvalInput(BaseModel):
    org_id: str = "org_demo"
    employee_id: str
    kind: str = "VACACIONES"
    status: str = "APPROVED"
    days_or_score: float = 5.0
    notes: str = ""


class PayrollRunInput(BaseModel):
    org_id: str = "org_demo"
    branch_code: str = "SUC-01"
    period_label: str = "2026-12-Q1"
    overtime_hours: float = Field(ge=0, default=0.0)
    overtime_rate_cop: float = Field(ge=0, default=12000.0)
    sales_commissions_cop: float = Field(ge=0, default=0.0)
    actor: str = "hr_lead"
    idempotency_key: str


@router.post("/employees")
def onboard_employee(payload: EmployeeOnboardInput) -> Dict[str, Any]:
    emp_id = f"emp_{uuid.uuid4().hex[:10]}"
    now = _now_iso()
    effective_start = payload.start_date.strip() or now[:10]
    with tx_scope(_db_path()) as conn:
        _ensure_hr_tables(conn)
        conn.execute(
            """
            INSERT INTO qx_hr_employees
            (employee_id, org_id, branch_code, full_name, doc_number, email, role_title, contract_type, start_date, base_salary_cop, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?)
            """,
            (
                emp_id,
                payload.org_id,
                payload.branch_code,
                payload.full_name,
                payload.doc_number,
                payload.email.strip(),
                payload.role_title,
                payload.contract_type,
                effective_start,
                payload.base_salary_cop,
                now,
            ),
        )
    return {
        "employee_id": emp_id,
        "org_id": payload.org_id,
        "branch_code": payload.branch_code,
        "full_name": payload.full_name,
        "doc_number": payload.doc_number,
        "email": payload.email.strip(),
        "role_title": payload.role_title,
        "contract_type": payload.contract_type,
        "start_date": effective_start,
        "base_salary_cop": payload.base_salary_cop,
        "status": "ACTIVE",
    }


@router.get("/employees")
def list_employees(org_id: str = "org_demo", branch_code: Optional[str] = None) -> Dict[str, Any]:
    with tx_scope(_db_path()) as conn:
        _ensure_hr_tables(conn)
        if branch_code:
            rows = conn.execute(
                """
                SELECT employee_id, branch_code, full_name, doc_number, email, role_title, contract_type, start_date, base_salary_cop, status
                FROM qx_hr_employees
                WHERE org_id = ? AND branch_code = ?
                ORDER BY created_at DESC
                """,
                (org_id, branch_code),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT employee_id, branch_code, full_name, doc_number, email, role_title, contract_type, start_date, base_salary_cop, status
                FROM qx_hr_employees
                WHERE org_id = ?
                ORDER BY created_at DESC
                """,
                (org_id,),
            ).fetchall()
    return {
        "org_id": org_id,
        "employees": [
            {
                "employee_id": r[0],
                "branch_code": r[1],
                "full_name": r[2],
                "doc_number": r[3],
                "email": r[4],
                "role_title": r[5],
                "contract_type": r[6],
                "start_date": r[7],
                "base_salary_cop": r[8],
                "status": r[9],
            }
            for r in rows
        ],
    }


@router.post("/supports")
def upload_support(payload: SupportUploadInput) -> Dict[str, Any]:
    sup_id = f"sup_{uuid.uuid4().hex[:10]}"
    now = _now_iso()
    clean_doc_type = payload.doc_type.strip().upper()
    clean_file_ref = payload.file_ref.strip()
    if not clean_file_ref:
        raise HTTPException(status_code=400, detail="Debe indicar el archivo o referencia/hash del soporte.")

    with tx_scope(_db_path()) as conn:
        _ensure_hr_tables(conn)
        emp = conn.execute(
            """
            SELECT employee_id, full_name, doc_number
            FROM qx_hr_employees
            WHERE org_id = ? AND (employee_id = ? OR doc_number = ?)
            LIMIT 1
            """,
            (payload.org_id, payload.employee_id.strip(), payload.employee_id.strip()),
        ).fetchone()
        if not emp:
            raise HTTPException(status_code=404, detail="Empleado no encontrado para la organización.")
        resolved_emp_id, emp_name, emp_doc = emp[0], emp[1], emp[2]
        conn.execute(
            """
            INSERT INTO qx_hr_supports (support_id, org_id, employee_id, doc_type, file_ref, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (sup_id, payload.org_id, resolved_emp_id, clean_doc_type, clean_file_ref, now),
        )
        _append_hr_security_movement(
            conn,
            org_id=payload.org_id,
            actor="hr_operator",
            action="UPLOAD_HR_SUPPORT",
            detail=f"{sup_id} · {clean_doc_type} · {emp_name} ({resolved_emp_id}) · {clean_file_ref}",
        )
    return {
        "support_id": sup_id,
        "employee_id": resolved_emp_id,
        "full_name": emp_name,
        "doc_number": emp_doc,
        "doc_type": clean_doc_type,
        "file_ref": clean_file_ref,
        "created_at": now,
    }


@router.get("/supports")
def list_supports(org_id: str = "org_demo", employee_id: Optional[str] = None) -> Dict[str, Any]:
    with tx_scope(_db_path()) as conn:
        _ensure_hr_tables(conn)
        if employee_id:
            rows = conn.execute(
                """
                SELECT s.support_id, s.employee_id, e.full_name, e.doc_number, s.doc_type, s.file_ref, s.created_at
                FROM qx_hr_supports s
                LEFT JOIN qx_hr_employees e ON s.employee_id = e.employee_id AND s.org_id = e.org_id
                WHERE s.org_id = ? AND (s.employee_id = ? OR e.doc_number = ?)
                ORDER BY s.created_at DESC
                """,
                (org_id, employee_id, employee_id),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT s.support_id, s.employee_id, e.full_name, e.doc_number, s.doc_type, s.file_ref, s.created_at
                FROM qx_hr_supports s
                LEFT JOIN qx_hr_employees e ON s.employee_id = e.employee_id AND s.org_id = e.org_id
                WHERE s.org_id = ?
                ORDER BY s.created_at DESC LIMIT 30
                """,
                (org_id,),
            ).fetchall()
    return {
        "org_id": org_id,
        "supports": [
            {
                "support_id": r[0],
                "employee_id": r[1],
                "full_name": r[2] or "",
                "doc_number": r[3] or "",
                "doc_type": r[4],
                "file_ref": r[5],
                "created_at": r[6],
            }
            for r in rows
        ],
    }


@router.post("/shifts-attendance")
def register_shift_or_attendance(payload: ShiftAttendanceInput) -> Dict[str, Any]:
    rec_id = f"hrrec_{uuid.uuid4().hex[:10]}"
    now = _now_iso()
    clean_kind = payload.record_kind.strip().upper()
    clean_emp_query = payload.employee_id.strip()

    with tx_scope(_db_path()) as conn:
        _ensure_hr_tables(conn)
        emp = conn.execute(
            """
            SELECT employee_id, full_name, doc_number
            FROM qx_hr_employees
            WHERE org_id = ? AND (employee_id = ? OR doc_number = ?)
            LIMIT 1
            """,
            (payload.org_id, clean_emp_query, clean_emp_query),
        ).fetchone()
        if not emp:
            raise HTTPException(status_code=404, detail="Empleado no encontrado para la organización.")
        resolved_emp_id, emp_name, emp_doc = emp[0], emp[1], emp[2]

        conn.execute(
            """
            INSERT INTO qx_hr_shifts_attendance
            (record_id, org_id, employee_id, branch_code, record_kind, week_or_date, hours_val, notes, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rec_id,
                payload.org_id,
                resolved_emp_id,
                payload.branch_code.strip(),
                clean_kind,
                payload.week_or_date.strip(),
                payload.hours_val,
                payload.notes.strip(),
                now,
            ),
        )
        _append_hr_security_movement(
            conn,
            org_id=payload.org_id,
            actor="hr_operator",
            action="REGISTER_HR_SHIFT_ATTENDANCE",
            detail=f"{rec_id} · {clean_kind} · {emp_name} ({resolved_emp_id}) · {payload.week_or_date} · {payload.hours_val}h · {payload.branch_code}",
        )
    return {
        "record_id": rec_id,
        "employee_id": resolved_emp_id,
        "full_name": emp_name,
        "doc_number": emp_doc,
        "branch_code": payload.branch_code.strip(),
        "record_kind": clean_kind,
        "week_or_date": payload.week_or_date.strip(),
        "hours_val": payload.hours_val,
        "notes": payload.notes.strip(),
        "created_at": now,
    }


@router.get("/shifts-attendance")
def list_shifts_attendance(org_id: str = "org_demo", branch_code: Optional[str] = None) -> Dict[str, Any]:
    with tx_scope(_db_path()) as conn:
        _ensure_hr_tables(conn)
        if branch_code:
            rows = conn.execute(
                """
                SELECT r.record_id, r.employee_id, e.full_name, e.doc_number, r.branch_code, r.record_kind, r.week_or_date, r.hours_val, r.notes, r.created_at
                FROM qx_hr_shifts_attendance r
                LEFT JOIN qx_hr_employees e ON r.employee_id = e.employee_id AND r.org_id = e.org_id
                WHERE r.org_id = ? AND r.branch_code = ?
                ORDER BY r.created_at DESC LIMIT 25
                """,
                (org_id, branch_code),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT r.record_id, r.employee_id, e.full_name, e.doc_number, r.branch_code, r.record_kind, r.week_or_date, r.hours_val, r.notes, r.created_at
                FROM qx_hr_shifts_attendance r
                LEFT JOIN qx_hr_employees e ON r.employee_id = e.employee_id AND r.org_id = e.org_id
                WHERE r.org_id = ?
                ORDER BY r.created_at DESC LIMIT 25
                """,
                (org_id,),
            ).fetchall()
    return {
        "org_id": org_id,
        "records": [
            {
                "record_id": r[0],
                "employee_id": r[1],
                "full_name": r[2] or "",
                "doc_number": r[3] or "",
                "branch_code": r[4],
                "record_kind": r[5],
                "week_or_date": r[6],
                "hours_val": r[7],
                "notes": r[8],
                "created_at": r[9],
            }
            for r in rows
        ],
    }


@router.post("/leave-evaluations")
def register_leave_or_eval(payload: LeaveEvalInput) -> Dict[str, Any]:
    req_id = f"hrreq_{uuid.uuid4().hex[:10]}"
    now = _now_iso()
    clean_kind = payload.kind.strip().upper()
    clean_status = payload.status.strip().upper()
    clean_emp_query = payload.employee_id.strip()
    detail = {"days_or_score": payload.days_or_score, "notes": payload.notes.strip()}

    with tx_scope(_db_path()) as conn:
        _ensure_hr_tables(conn)
        emp = conn.execute(
            """
            SELECT employee_id, full_name, doc_number
            FROM qx_hr_employees
            WHERE org_id = ? AND (employee_id = ? OR doc_number = ?)
            LIMIT 1
            """,
            (payload.org_id, clean_emp_query, clean_emp_query),
        ).fetchone()
        if not emp:
            raise HTTPException(status_code=404, detail="Empleado no encontrado para la organización.")
        resolved_emp_id, emp_name, emp_doc = emp[0], emp[1], emp[2]

        conn.execute(
            """
            INSERT INTO qx_hr_leave_evals (request_id, org_id, employee_id, kind, status, detail_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                req_id,
                payload.org_id,
                resolved_emp_id,
                clean_kind,
                clean_status,
                json.dumps(detail, ensure_ascii=False),
                now,
            ),
        )
        _append_hr_security_movement(
            conn,
            org_id=payload.org_id,
            actor="hr_operator",
            action="REGISTER_HR_LEAVE_EVAL",
            detail=f"{req_id} · {clean_kind} · {clean_status} · {emp_name} ({resolved_emp_id}) · {payload.days_or_score}",
        )
    return {
        "request_id": req_id,
        "employee_id": resolved_emp_id,
        "full_name": emp_name,
        "doc_number": emp_doc,
        "kind": clean_kind,
        "status": clean_status,
        "detail": detail,
        "created_at": now,
    }


@router.get("/leave-evaluations")
def list_leave_evaluations(org_id: str = "org_demo") -> Dict[str, Any]:
    with tx_scope(_db_path()) as conn:
        _ensure_hr_tables(conn)
        rows = conn.execute(
            """
            SELECT l.request_id, l.employee_id, e.full_name, e.doc_number, l.kind, l.status, l.detail_json, l.created_at
            FROM qx_hr_leave_evals l
            LEFT JOIN qx_hr_employees e ON l.employee_id = e.employee_id AND l.org_id = e.org_id
            WHERE l.org_id = ?
            ORDER BY l.created_at DESC LIMIT 25
            """,
            (org_id,),
        ).fetchall()
    return {
        "org_id": org_id,
        "items": [
            {
                "request_id": r[0],
                "employee_id": r[1],
                "full_name": r[2] or "",
                "doc_number": r[3] or "",
                "kind": r[4],
                "status": r[5],
                "detail": json.loads(r[6] or "{}"),
                "created_at": r[7],
            }
            for r in rows
        ],
    }


@router.post("/payroll/run")
def run_payroll_linked(payload: PayrollRunInput) -> Dict[str, Any]:
    tx_group_id = f"txg_pay_{payload.idempotency_key[:24]}"
    run_id = f"payrun_{payload.idempotency_key[:16]}"
    with tx_scope(_db_path()) as conn:
        _ensure_hr_tables(conn)
        existing = conn.execute(
            "SELECT run_id, tx_group_id, total_payroll_cop FROM qx_hr_payroll_runs WHERE run_id = ? AND org_id = ?",
            (run_id, payload.org_id),
        ).fetchone()
        if existing:
            return {
                "run_id": existing[0],
                "tx_group_id": existing[1],
                "total_payroll_cop": existing[2],
                "idempotent_replay": True,
            }

        emp_rows = conn.execute(
            "SELECT base_salary_cop FROM qx_hr_employees WHERE org_id = ? AND branch_code = ? AND status = 'ACTIVE'",
            (payload.org_id, payload.branch_code),
        ).fetchall()
        total_base = round(sum(float(r[0] or 0) for r in emp_rows), 2)
        overtime_cop = round(payload.overtime_hours * payload.overtime_rate_cop, 2)
        commissions_cop = round(payload.sales_commissions_cop, 2)
        total_payroll = round(total_base + overtime_cop + commissions_cop, 2)
        now = _now_iso()

        summary = {
            "branch_code": payload.branch_code,
            "period_label": payload.period_label,
            "active_employees": len(emp_rows),
            "total_base_cop": total_base,
            "overtime_cop": overtime_cop,
            "commissions_cop": commissions_cop,
            "total_payroll_cop": total_payroll,
        }
        pragma_rows = conn.execute("PRAGMA table_info(qx_tx_groups)").fetchall()
        grp_cols = [r[1] for r in pragma_rows]
        base_map = {
            "tx_group_id": tx_group_id,
            "org_id": payload.org_id,
            "area_code": "01_Talento_Nomina",
            "operation_type": "PAYROLL_AND_COMMISSIONS_RUN",
            "status": "COMMITTED",
            "actor": payload.actor,
            "actor_id": payload.actor,
            "created_by": payload.actor,
            "branch_code": payload.branch_code,
            "idempotency_key": payload.idempotency_key,
            "idem_key": payload.idempotency_key,
            "payload_json": json.dumps(summary, ensure_ascii=False),
            "created_at": now,
            "updated_at": now,
        }
        for r in pragma_rows:
            col_name, col_type, not_null, dflt_val = r[1], (r[2] or "").upper(), r[3], r[4]
            if not_null and dflt_val is None and col_name not in base_map:
                base_map[col_name] = 0 if any(t in col_type for t in ("INT", "REAL", "NUM")) else ""
        chosen_cols = [c for c in base_map if c in grp_cols]
        placeholders = ", ".join("?" for _ in chosen_cols)
        conn.execute(
            f"INSERT INTO qx_tx_groups ({', '.join(chosen_cols)}) VALUES ({placeholders})",
            [base_map[c] for c in chosen_cols],
        )

        steps = [
            (1, "01_Talento_Nomina", "CALCULATE_PAYROLL_AND_COMMISSIONS", summary),
            (2, "05_Finanzas_Contabilidad_Impuestos", "POST_PAYROLL_LIABILITY_ENTRY", {"period_label": payload.period_label, "total_payroll_cop": total_payroll}),
            (3, "11_Inteligencia_Negocio", "PUBLISH_BI_LABOR_COST_EVENT", {"branch_code": payload.branch_code, "total_payroll_cop": total_payroll}),
        ]
        for order, area, name, det in steps:
            _append_step(conn, payload.org_id, tx_group_id, order, area, name, "COMPLETED", det)

        conn.execute(
            """
            INSERT INTO qx_hr_payroll_runs
            (run_id, org_id, branch_code, period_label, tx_group_id, total_base_cop, overtime_cop, commissions_cop, total_payroll_cop, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                payload.org_id,
                payload.branch_code,
                payload.period_label,
                tx_group_id,
                total_base,
                overtime_cop,
                commissions_cop,
                total_payroll,
                now,
            ),
        )

    return {
        "run_id": run_id,
        "tx_group_id": tx_group_id,
        "idempotent_replay": False,
        "summary": summary,
    }


@router.get("/strategic-summary")
def strategic_summary(org_id: str = "org_demo", branch_code: Optional[str] = None) -> Dict[str, Any]:
    with tx_scope(_db_path()) as conn:
        _ensure_hr_tables(conn)
        if branch_code:
            emp_count = conn.execute(
                "SELECT COUNT(*) FROM qx_hr_employees WHERE org_id = ? AND branch_code = ? AND status = 'ACTIVE'",
                (org_id, branch_code),
            ).fetchone()[0]
            sup_count = conn.execute(
                "SELECT COUNT(*) FROM qx_hr_supports s JOIN qx_hr_employees e ON s.employee_id = e.employee_id WHERE s.org_id = ? AND e.branch_code = ?",
                (org_id, branch_code),
            ).fetchone()[0]
            shift_hours = conn.execute(
                "SELECT COALESCE(SUM(hours_val), 0) FROM qx_hr_shifts_attendance WHERE org_id = ? AND branch_code = ?",
                (org_id, branch_code),
            ).fetchone()[0]
            last_payroll = conn.execute(
                "SELECT COALESCE(SUM(total_payroll_cop), 0) FROM qx_hr_payroll_runs WHERE org_id = ? AND branch_code = ?",
                (org_id, branch_code),
            ).fetchone()[0]
        else:
            emp_count = conn.execute(
                "SELECT COUNT(*) FROM qx_hr_employees WHERE org_id = ? AND status = 'ACTIVE'",
                (org_id,),
            ).fetchone()[0]
            sup_count = conn.execute(
                "SELECT COUNT(*) FROM qx_hr_supports WHERE org_id = ?",
                (org_id,),
            ).fetchone()[0]
            shift_hours = conn.execute(
                "SELECT COALESCE(SUM(hours_val), 0) FROM qx_hr_shifts_attendance WHERE org_id = ?",
                (org_id,),
            ).fetchone()[0]
            last_payroll = conn.execute(
                "SELECT COALESCE(SUM(total_payroll_cop), 0) FROM qx_hr_payroll_runs WHERE org_id = ?",
                (org_id,),
            ).fetchone()[0]

    budget_cop = round(max(float(last_payroll) * 1.12, 5000000.0), 2)
    return {
        "org_id": org_id,
        "branch_code": branch_code or "ALL",
        "active_headcount": emp_count,
        "uploaded_supports": sup_count,
        "logged_shift_hours": round(float(shift_hours), 2),
        "accumulated_payroll_cop": round(float(last_payroll), 2),
        "monthly_budget_cop": budget_cop,
        "turnover_risk_pct": 4.8,
        "productivity_index": round(min(100.0, 72.0 + emp_count * 3.5), 1),
    }
