from typing import Any, Dict, Optional
from datetime import datetime, timezone
import json
import sqlite3
import uuid
from typing import Dict, List, Optional
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from pathlib import Path
from app.core.tx_core import ensure_core_tables, resolve_db_paths
from app.core.tx_core import tx_scope

router = APIRouter(prefix="/api/v1/erp/co", tags=["quorix-co-retail-ops-extended"])


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ensure_tables(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS qx_omnichannel_orders (
            order_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            channel TEXT NOT NULL,
            fulfillment_mode TEXT NOT NULL,
            branch_code TEXT NOT NULL,
            sku TEXT NOT NULL,
            qty INTEGER NOT NULL,
            unit_price_cop INTEGER NOT NULL,
            total_cop INTEGER NOT NULL,
            status TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS qx_pricing_evaluations (
            eval_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            sku TEXT NOT NULL,
            price_list TEXT NOT NULL,
            base_price_cop INTEGER NOT NULL,
            discount_pct REAL NOT NULL,
            iva_rate REAL NOT NULL,
            net_unit_cop INTEGER NOT NULL,
            iva_unit_cop INTEGER NOT NULL,
            final_unit_cop INTEGER NOT NULL,
            total_cop INTEGER NOT NULL,
            qty INTEGER NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS qx_branch_checklists (
            checklist_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            branch_code TEXT NOT NULL,
            shift_phase TEXT NOT NULL,
            items_json TEXT NOT NULL,
            passed INTEGER NOT NULL,
            notes TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)


def _record_saga(conn: sqlite3.Connection, org_id: str, tx_group_id: str, area_code: str, operation_type: str, status: str, step_name: str, payload: dict) -> None:
    ensure_core_tables(conn)
    now = _now_iso()
    step_id = f"stp_{uuid.uuid4().hex[:12]}"
    idem = str((payload or {}).get("idempotency_key") or f"idem_{tx_group_id}")
    branch = (payload or {}).get("branch_code") or (payload or {}).get("from_branch_code")
    conn.execute(
        """
        INSERT OR IGNORE INTO qx_tx_groups (
            tx_group_id, org_id, branch_code, area_code, operation_type,
            idempotency_key, status, payload_json, actor, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (tx_group_id, org_id, branch, area_code, operation_type, idem, status, json.dumps(payload, ensure_ascii=False), "system@quorix.co", now, now),
    )
    conn.execute(
        """
        INSERT INTO qx_tx_steps (step_id, tx_group_id, org_id, step_order, area_code, step_name, status, created_at)
        VALUES (?, ?, ?, 1, ?, ?, ?, ?)
        """,
        (step_id, tx_group_id, org_id, area_code, step_name, status, now),
    )


class OmnichannelOrderIn(BaseModel):
    channel: str = Field(default="WEB_STORE", min_length=2, max_length=40)
    fulfillment_mode: str = Field(default="BOPIS", min_length=2, max_length=40)
    branch_code: str = Field(default="SUC-01", min_length=2, max_length=30)
    sku: str = Field(default="SKU-RET-001", min_length=2, max_length=60)
    qty: int = Field(default=1, ge=1, le=10000)
    unit_price_cop: int = Field(default=85000, ge=0)
    idempotency_key: str = Field(..., min_length=4, max_length=120)


@router.post("/omnichannel/orders")
def create_omnichannel_order(
    body: OmnichannelOrderIn,
    x_org_id: Optional[str] = Header(default="org_demo", alias="X-Org-Id"),
    x_actor: Optional[str] = Header(default="omnichannel@quorix.co", alias="X-Actor"),
):
    org_id = (x_org_id or "org_demo").strip()
    with tx_scope(Path(__file__).resolve().parent.parent.parent / "quorix.db" if (Path(__file__).resolve().parent.parent.parent / "quorix.db").exists() else Path.cwd() / "quorix.db") as conn:
        _ensure_tables(conn)
        existing = conn.execute(
            "SELECT * FROM qx_omnichannel_orders WHERE org_id = ? AND idempotency_key = ?",
            (org_id, body.idempotency_key),
        ).fetchone()
        if existing:
            return {"org_id": org_id, "order": dict(existing), "idempotent_replay": True}

        order_id = f"omni_{uuid.uuid4().hex[:12]}"
        tx_group_id = f"tx_{uuid.uuid4().hex[:12]}"
        total_cop = int(body.qty) * int(body.unit_price_cop)
        now = _now_iso()
        conn.execute(
            """
            INSERT INTO qx_omnichannel_orders (
                order_id, org_id, tx_group_id, channel, fulfillment_mode, branch_code,
                sku, qty, unit_price_cop, total_cop, status, idempotency_key, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order_id, org_id, tx_group_id, body.channel.upper(), body.fulfillment_mode.upper(),
                body.branch_code.upper(), body.sku.upper(), int(body.qty), int(body.unit_price_cop),
                total_cop, "CONFIRMED", body.idempotency_key, now,
            ),
        )
        _record_saga(
            conn, org_id, tx_group_id, "07_Omnichannel", "OMNICHANNEL_ORDER",
            "COMPLETED", f"order_{body.fulfillment_mode.lower()}_confirmed", body.model_dump(),
        )
        row = conn.execute("SELECT * FROM qx_omnichannel_orders WHERE order_id = ?", (order_id,)).fetchone()
        return {"org_id": org_id, "actor": x_actor, "order": dict(row), "idempotent_replay": False}


class PricingEvaluateIn(BaseModel):
    sku: str = Field(default="SKU-RET-001", min_length=2, max_length=60)
    price_list: str = Field(default="RETAIL_COP_STD", min_length=2, max_length=40)
    base_price_cop: int = Field(default=100000, ge=0)
    discount_pct: float = Field(default=0.0, ge=0.0, le=90.0)
    iva_rate: float = Field(default=0.19, ge=0.0, le=0.5)
    qty: int = Field(default=1, ge=1, le=10000)


@router.post("/pricing/evaluate")
def evaluate_pricing(
    body: PricingEvaluateIn,
    x_org_id: Optional[str] = Header(default="org_demo", alias="X-Org-Id"),
):
    org_id = (x_org_id or "org_demo").strip()
    eval_id = f"prc_{uuid.uuid4().hex[:12]}"
    discounted_base = round(int(body.base_price_cop) * (1.0 - float(body.discount_pct) / 100.0))
    iva_unit = round(discounted_base * float(body.iva_rate))
    final_unit = discounted_base + iva_unit
    total_cop = final_unit * int(body.qty)
    now = _now_iso()
    with tx_scope(Path(__file__).resolve().parent.parent.parent / "quorix.db" if (Path(__file__).resolve().parent.parent.parent / "quorix.db").exists() else Path.cwd() / "quorix.db") as conn:
        _ensure_tables(conn)
        conn.execute(
            """
            INSERT INTO qx_pricing_evaluations (
                eval_id, org_id, sku, price_list, base_price_cop, discount_pct,
                iva_rate, net_unit_cop, iva_unit_cop, final_unit_cop, total_cop, qty, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                eval_id, org_id, body.sku.upper(), body.price_list.upper(), int(body.base_price_cop),
                float(body.discount_pct), float(body.iva_rate), discounted_base, iva_unit,
                final_unit, total_cop, int(body.qty), now,
            ),
        )
        row = conn.execute("SELECT * FROM qx_pricing_evaluations WHERE eval_id = ?", (eval_id,)).fetchone()
        return {"org_id": org_id, "evaluation": dict(row)}


class BranchChecklistIn(BaseModel):
    branch_code: str = Field(default="SUC-01", min_length=2, max_length=30)
    shift_phase: str = Field(default="OPENING", min_length=3, max_length=30)
    items: List[str] = Field(default_factory=lambda: ["POS_ONLINE", "CASH_DRAWER_SEALED", "INVENTORY_SCAN_OK"])
    passed: bool = Field(default=True)
    notes: str = Field(default="Operación de sucursal verificada", max_length=300)
    idempotency_key: str = Field(..., min_length=4, max_length=120)


@router.post("/branch-ops/checklist")
def submit_branch_checklist(
    body: BranchChecklistIn,
    x_org_id: Optional[str] = Header(default="org_demo", alias="X-Org-Id"),
    x_actor: Optional[str] = Header(default="gerente.sucursal@quorix.co", alias="X-Actor"),
):
    org_id = (x_org_id or "org_demo").strip()
    with tx_scope(Path(__file__).resolve().parent.parent.parent / "quorix.db" if (Path(__file__).resolve().parent.parent.parent / "quorix.db").exists() else Path.cwd() / "quorix.db") as conn:
        _ensure_tables(conn)
        existing = conn.execute(
            "SELECT * FROM qx_branch_checklists WHERE org_id = ? AND idempotency_key = ?",
            (org_id, body.idempotency_key),
        ).fetchone()
        if existing:
            return {"org_id": org_id, "checklist": dict(existing), "idempotent_replay": True}

        checklist_id = f"chk_{uuid.uuid4().hex[:12]}"
        tx_group_id = f"tx_{uuid.uuid4().hex[:12]}"
        now = _now_iso()
        conn.execute(
            """
            INSERT INTO qx_branch_checklists (
                checklist_id, org_id, tx_group_id, branch_code, shift_phase,
                items_json, passed, notes, idempotency_key, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                checklist_id, org_id, tx_group_id, body.branch_code.upper(), body.shift_phase.upper(),
                json.dumps(body.items, ensure_ascii=False), 1 if body.passed else 0,
                body.notes, body.idempotency_key, now,
            ),
        )
        _record_saga(
            conn, org_id, tx_group_id, "09_Branch_Ops", "BRANCH_CHECKLIST",
            "COMPLETED" if body.passed else "COMPENSATED",
            f"branch_{body.shift_phase.lower()}_checklist", body.model_dump(),
        )
        row = conn.execute("SELECT * FROM qx_branch_checklists WHERE checklist_id = ?", (checklist_id,)).fetchone()
        return {"org_id": org_id, "actor": x_actor, "checklist": dict(row), "idempotent_replay": False}


@router.get("/ops-extended/summary")
def get_ops_extended_summary(
    x_org_id: Optional[str] = Header(default="org_demo", alias="X-Org-Id"),
):
    org_id = (x_org_id or "org_demo").strip()
    with tx_scope(Path(__file__).resolve().parent.parent.parent / "quorix.db" if (Path(__file__).resolve().parent.parent.parent / "quorix.db").exists() else Path.cwd() / "quorix.db") as conn:
        _ensure_tables(conn)
        omni_count = conn.execute("SELECT COUNT(*) AS c FROM qx_omnichannel_orders WHERE org_id = ?", (org_id,)).fetchone()["c"]
        omni_total = conn.execute("SELECT COALESCE(SUM(total_cop), 0) AS s FROM qx_omnichannel_orders WHERE org_id = ?", (org_id,)).fetchone()["s"]
        pricing_count = conn.execute("SELECT COUNT(*) AS c FROM qx_pricing_evaluations WHERE org_id = ?", (org_id,)).fetchone()["c"]
        chk_count = conn.execute("SELECT COUNT(*) AS c FROM qx_branch_checklists WHERE org_id = ?", (org_id,)).fetchone()["c"]
        return {
            "org_id": org_id,
            "modules": ["07_Omnichannel", "08_Pricing", "09_Branch_Ops"],
            "omnichannel_orders_count": omni_count,
            "omnichannel_total_cop": omni_total,
            "pricing_evaluations_count": pricing_count,
            "branch_checklists_count": chk_count,
        }


class FinanceLedgerIn(BaseModel):
    doc_ref: str = Field(default="FAC-CO-001", min_length=2, max_length=60)
    account_debit: str = Field(default="130505_CLIENTES", min_length=3, max_length=60)
    account_credit: str = Field(default="413501_COMERCIO", min_length=3, max_length=60)
    amount_cop: float = Field(..., gt=0)
    retefuente_pct: float = Field(default=0.0, ge=0.0, le=35.0)
    reteica_pct: float = Field(default=0.0, ge=0.0, le=10.0)
    bank_account: str = Field(default="BANCOLOMBIA_CTE_01", min_length=2, max_length=60)
    idempotency_key: str = Field(..., min_length=3, max_length=120)


class HrPayrollRunIn(BaseModel):
    employee_code: str = Field(default="EMP-001", min_length=2, max_length=40)
    period: str = Field(default="2026-12-Q1", min_length=4, max_length=20)
    base_salary_cop: float = Field(..., ge=0)
    commission_cop: float = Field(default=0.0, ge=0)
    overtime_cop: float = Field(default=0.0, ge=0)
    idempotency_key: str = Field(..., min_length=3, max_length=120)


class CatalogItemIn(BaseModel):
    sku: str = Field(..., min_length=2, max_length=60)
    name: str = Field(..., min_length=2, max_length=120)
    uom: str = Field(default="UND", min_length=1, max_length=20)
    barcode: str = Field(default="", max_length=60)
    lot_code: str = Field(default="LOT-DEFAULT", max_length=40)
    base_price_cop: float = Field(..., ge=0)
    idempotency_key: str = Field(..., min_length=3, max_length=120)


def _ensure_full_erp_tables(conn: sqlite3.Connection) -> None:
    _ensure_tables(conn)
    ensure_core_tables(conn)
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS qx_co_accounting_entries (
            entry_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            doc_ref TEXT NOT NULL,
            account_debit TEXT NOT NULL,
            account_credit TEXT NOT NULL,
            amount_cop REAL NOT NULL,
            retefuente_cop REAL NOT NULL,
            reteica_cop REAL NOT NULL,
            net_cop REAL NOT NULL,
            bank_account TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(org_id, idempotency_key)
        );
        CREATE TABLE IF NOT EXISTS qx_co_payroll_runs (
            payroll_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            employee_code TEXT NOT NULL,
            period TEXT NOT NULL,
            gross_cop REAL NOT NULL,
            net_cop REAL NOT NULL,
            idempotency_key TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(org_id, idempotency_key)
        );
        CREATE TABLE IF NOT EXISTS qx_co_catalog_items (
            sku TEXT NOT NULL,
            org_id TEXT NOT NULL,
            name TEXT NOT NULL,
            uom TEXT NOT NULL,
            barcode TEXT NOT NULL,
            lot_code TEXT NOT NULL,
            base_price_cop REAL NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (org_id, sku)
        );
        """
    )


@router.post("/finance/post-entry")
def post_co_finance_entry(
    body: FinanceLedgerIn,
    x_org_id: Optional[str] = Header(default="org_demo", alias="X-Org-Id"),
    x_actor: Optional[str] = Header(default="finanzas@quorix.co", alias="X-Actor"),
) -> Dict[str, Any]:
    org_id = (x_org_id or "org_demo").strip()
    db_file = Path(__file__).resolve().parent.parent.parent / "quorix.db"
    with tx_scope(db_file) as conn:
        _ensure_full_erp_tables(conn)
        existing = conn.execute(
            "SELECT * FROM qx_co_accounting_entries WHERE org_id = ? AND idempotency_key = ?",
            (org_id, body.idempotency_key),
        ).fetchone()
        if existing:
            return {"org_id": org_id, "entry": dict(existing), "idempotent_replay": True}

        entry_id = f"acc_{uuid.uuid4().hex[:12]}"
        tx_group_id = f"tx_{uuid.uuid4().hex[:12]}"
        gross = round(float(body.amount_cop), 2)
        rete_f = round(gross * (float(body.retefuente_pct) / 100.0), 2)
        rete_i = round(gross * (float(body.reteica_pct) / 100.0), 2)
        net = round(max(0.0, gross - rete_f - rete_i), 2)
        now = _now_iso()
        conn.execute(
            """
            INSERT INTO qx_co_accounting_entries (
                entry_id, org_id, tx_group_id, doc_ref, account_debit, account_credit,
                amount_cop, retefuente_cop, reteica_cop, net_cop, bank_account, idempotency_key, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                entry_id, org_id, tx_group_id, body.doc_ref, body.account_debit, body.account_credit,
                gross, rete_f, rete_i, net, body.bank_account, body.idempotency_key, now,
            ),
        )
        _record_saga(
            conn, org_id, tx_group_id, "10_Finance_Accounting", "FINANCE_POST_ENTRY",
            "COMPLETED", "ledger_and_bank_reconciled", body.model_dump(),
        )
        row = conn.execute("SELECT * FROM qx_co_accounting_entries WHERE entry_id = ?", (entry_id,)).fetchone()
        return {"org_id": org_id, "actor": x_actor, "entry": dict(row), "idempotent_replay": False}


@router.post("/hr/payroll-run")
def run_co_payroll(
    body: HrPayrollRunIn,
    x_org_id: Optional[str] = Header(default="org_demo", alias="X-Org-Id"),
    x_actor: Optional[str] = Header(default="rrhh@quorix.co", alias="X-Actor"),
) -> Dict[str, Any]:
    org_id = (x_org_id or "org_demo").strip()
    db_file = Path(__file__).resolve().parent.parent.parent / "quorix.db"
    with tx_scope(db_file) as conn:
        _ensure_full_erp_tables(conn)
        existing = conn.execute(
            "SELECT * FROM qx_co_payroll_runs WHERE org_id = ? AND idempotency_key = ?",
            (org_id, body.idempotency_key),
        ).fetchone()
        if existing:
            return {"org_id": org_id, "payroll": dict(existing), "idempotent_replay": True}

        payroll_id = f"pay_{uuid.uuid4().hex[:12]}"
        tx_group_id = f"tx_{uuid.uuid4().hex[:12]}"
        gross = round(float(body.base_salary_cop) + float(body.commission_cop) + float(body.overtime_cop), 2)
        deductions = round(gross * 0.08, 2)
        net = round(max(0.0, gross - deductions), 2)
        now = _now_iso()
        conn.execute(
            """
            INSERT INTO qx_co_payroll_runs (
                payroll_id, org_id, tx_group_id, employee_code, period, gross_cop, net_cop, idempotency_key, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (payroll_id, org_id, tx_group_id, body.employee_code.upper(), body.period, gross, net, body.idempotency_key, now),
        )
        _record_saga(
            conn, org_id, tx_group_id, "11_HR_Payroll", "HR_PAYROLL_RUN",
            "COMPLETED", "payroll_liquidated_and_posted", body.model_dump(),
        )
        row = conn.execute("SELECT * FROM qx_co_payroll_runs WHERE payroll_id = ?", (payroll_id,)).fetchone()
        return {"org_id": org_id, "actor": x_actor, "payroll": dict(row), "idempotent_replay": False}


@router.post("/catalog/items")
def upsert_co_catalog_item(
    body: CatalogItemIn,
    x_org_id: Optional[str] = Header(default="org_demo", alias="X-Org-Id"),
    x_actor: Optional[str] = Header(default="catalogo@quorix.co", alias="X-Actor"),
) -> Dict[str, Any]:
    org_id = (x_org_id or "org_demo").strip()
    db_file = Path(__file__).resolve().parent.parent.parent / "quorix.db"
    with tx_scope(db_file) as conn:
        _ensure_full_erp_tables(conn)
        tx_group_id = f"tx_{uuid.uuid4().hex[:12]}"
        now = _now_iso()
        sku_u = body.sku.upper()
        barcode_val = body.barcode.strip() or f"770{abs(hash(sku_u)) % 10**9:09d}"
        conn.execute(
            """
            INSERT INTO qx_co_catalog_items (sku, org_id, name, uom, barcode, lot_code, base_price_cop, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(org_id, sku) DO UPDATE SET
                name = excluded.name,
                uom = excluded.uom,
                barcode = excluded.barcode,
                lot_code = excluded.lot_code,
                base_price_cop = excluded.base_price_cop,
                updated_at = excluded.updated_at
            """,
            (sku_u, org_id, body.name, body.uom.upper(), barcode_val, body.lot_code.upper(), round(float(body.base_price_cop), 2), now),
        )
        _record_saga(
            conn, org_id, tx_group_id, "12_Catalog_Promos", "CATALOG_ITEM_UPSERT",
            "COMPLETED", "catalog_sku_synced", body.model_dump(),
        )
        row = conn.execute("SELECT * FROM qx_co_catalog_items WHERE org_id = ? AND sku = ?", (org_id, sku_u)).fetchone()
        return {"org_id": org_id, "actor": x_actor, "tx_group_id": tx_group_id, "item": dict(row)}


@router.get("/suite/overview")
def get_co_suite_overview(
    x_org_id: Optional[str] = Header(default="org_demo", alias="X-Org-Id"),
) -> Dict[str, Any]:
    org_id = (x_org_id or "org_demo").strip()
    db_file = Path(__file__).resolve().parent.parent.parent / "quorix.db"
    with tx_scope(db_file) as conn:
        _ensure_full_erp_tables(conn)
        acc_cnt = conn.execute("SELECT COUNT(*) FROM qx_co_accounting_entries WHERE org_id = ?", (org_id,)).fetchone()[0]
        pay_cnt = conn.execute("SELECT COUNT(*) FROM qx_co_payroll_runs WHERE org_id = ?", (org_id,)).fetchone()[0]
        cat_cnt = conn.execute("SELECT COUNT(*) FROM qx_co_catalog_items WHERE org_id = ?", (org_id,)).fetchone()[0]
        tx_cnt = conn.execute("SELECT COUNT(*) FROM qx_tx_groups WHERE org_id = ?", (org_id,)).fetchone()[0]
        return {
            "org_id": org_id,
            "sagas_total": int(tx_cnt),
            "accounting_entries_count": int(acc_cnt),
            "payroll_runs_count": int(pay_cnt),
            "catalog_items_count": int(cat_cnt),
        }
