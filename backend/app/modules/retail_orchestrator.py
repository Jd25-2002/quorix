from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from app.core.tx_core import (
    AREAS_12,
    execute_idempotent_saga,
    get_active_fiscal_rule,
    now_iso,
    resolve_db_paths,
    seed_default_co_rules,
    tx_scope,
)

router = APIRouter(prefix="/api/v1/erp/co", tags=["QUORIX ERP Core & Retail CO"])

BACKEND_DIR = Path(__file__).resolve().parents[2]
DB_PATHS = resolve_db_paths(BACKEND_DIR)


def _resolve_org_actor(
    x_org_id: Optional[str] = Header(default="org_demo", alias="X-Org-Id"),
    x_actor: Optional[str] = Header(default="operador@quorix.co", alias="X-Actor"),
    x_role: Optional[str] = Header(default="admin", alias="X-Role"),
) -> tuple[str, str, str]:
    org_id = (x_org_id or "org_demo").strip()
    actor = (x_actor or "operador@quorix.co").strip()
    role = (x_role or "admin").strip().lower()
    if role not in {"admin", "owner", "superadmin", "supervisor", "cajero", "operador", "contador"}:
        raise HTTPException(status_code=403, detail="Rol sin permisos para operar en el ERP.")
    return org_id, actor, role


def _ensure_co_tables(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS qx_co_sales (
            sale_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            branch_code TEXT NOT NULL,
            warehouse_code TEXT NOT NULL,
            sku TEXT NOT NULL,
            qty INTEGER NOT NULL,
            unit_price_cop INTEGER NOT NULL,
            discount_pct REAL NOT NULL,
            tax_code TEXT NOT NULL,
            iva_rate REAL NOT NULL,
            subtotal_cop INTEGER NOT NULL,
            iva_cop INTEGER NOT NULL,
            total_cop INTEGER NOT NULL,
            doc_mode TEXT NOT NULL,
            payment_method TEXT NOT NULL,
            customer_id TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS qx_co_returns (
            return_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            origin_tx_group_id TEXT NOT NULL,
            branch_code TEXT NOT NULL,
            sku TEXT NOT NULL,
            qty INTEGER NOT NULL,
            refund_amount_cop INTEGER NOT NULL,
            customer_id TEXT NOT NULL,
            reason TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS qx_co_purchases (
            purchase_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            supplier_nit TEXT NOT NULL,
            supplier_name TEXT NOT NULL,
            branch_code TEXT NOT NULL,
            warehouse_code TEXT NOT NULL,
            sku TEXT NOT NULL,
            qty INTEGER NOT NULL,
            unit_cost_cop INTEGER NOT NULL,
            iva_cop INTEGER NOT NULL,
            retefuente_cop INTEGER NOT NULL,
            net_payable_cop INTEGER NOT NULL,
            doc_support_mode TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS qx_co_transfers (
            transfer_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            from_branch_code TEXT NOT NULL,
            to_branch_code TEXT NOT NULL,
            from_warehouse_code TEXT NOT NULL,
            to_warehouse_code TEXT NOT NULL,
            sku TEXT NOT NULL,
            qty INTEGER NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS qx_co_pos_shifts (
            shift_closure_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            branch_code TEXT NOT NULL,
            shift_id TEXT NOT NULL,
            declared_cash_cop INTEGER NOT NULL,
            expected_cash_cop INTEGER NOT NULL,
            diff_cop INTEGER NOT NULL,
            created_at TEXT NOT NULL
        )
    """)


def _run_saga(
    *,
    org_id: str,
    branch_code: Optional[str],
    area_code: str,
    operation_type: str,
    idempotency_key: str,
    actor: str,
    payload: Dict[str, Any],
    steps: list[tuple[str, str, Any, Any]],
) -> tuple[Dict[str, Any], bool]:
    with tx_scope(DB_PATHS["erp"]) as conn:
        res = execute_idempotent_saga(
            conn,
            org_id=org_id,
            branch_code=branch_code,
            area_code=area_code,
            operation_type=operation_type,
            idempotency_key=idempotency_key,
            actor=actor,
            payload=payload,
            steps=steps,
        )
        replayed = bool(res.get("idempotent_replay", False))
        return res, replayed


@router.get("/areas")
def list_12_areas() -> Dict[str, Any]:
    return {
        "architecture": "modular_monolith_12_areas_plus_core_00",
        "initial_market": "CO",
        "levels": ["OPERATIVO", "TACTICO", "ESTRATEGICO"],
        "areas": AREAS_12,
    }


@router.get("/fiscal-rules")
def list_fiscal_rules(
    x_org_id: Optional[str] = Header(default="org_demo", alias="X-Org-Id"),
) -> Dict[str, Any]:
    org_id = (x_org_id or "org_demo").strip()
    with tx_scope(DB_PATHS["erp"]) as conn:
        seed_default_co_rules(conn, org_id)
        rows = conn.execute(
            "SELECT rule_code, description, iva_rate, retefuente_rate, active FROM qx_co_fiscal_rules WHERE org_id = ?",
            (org_id,),
        ).fetchall()
        return {"org_id": org_id, "rules": [dict(r) for r in rows]}


class SaleCheckoutIn(BaseModel):
    branch_code: str = Field(default="SUC-01")
    warehouse_code: str = Field(default="BOD-CD-01")
    sku: str = Field(default="SKU-RET-001")
    qty: int = Field(default=1, ge=1)
    unit_price_cop: int = Field(default=50000, ge=0)
    discount_pct: float = Field(default=0.0, ge=0.0, le=90.0)
    tax_code: str = Field(default="IVA_GENERAL")
    doc_mode: str = Field(default="POS_EQUIVALENTE")
    payment_method: str = Field(default="CASH_COP")
    customer_id: str = Field(default="CLI-1001")
    idempotency_key: str = Field(..., min_length=3)


@router.post("/sales/integrated-checkout")
def integrated_checkout(
    body: SaleCheckoutIn,
    x_org_id: Optional[str] = Header(default="org_demo", alias="X-Org-Id"),
    x_actor: Optional[str] = Header(default="cajero@quorix.co", alias="X-Actor"),
    x_role: Optional[str] = Header(default="admin", alias="X-Role"),
) -> Dict[str, Any]:
    org_id, actor, _ = _resolve_org_actor(x_org_id, x_actor, x_role)

    def _run(conn: sqlite3.Connection, ctx: Dict[str, Any]) -> Dict[str, Any]:
        _ensure_co_tables(conn)
        seed_default_co_rules(conn, org_id)
        tx_group_id = str(ctx.get("tx_group_id") or f"tx_{uuid4().hex[:12]}")
        rule = get_active_fiscal_rule(conn, org_id, body.tax_code)
        iva_rate = float(rule.get("iva_rate", rule.get("rate", 0.19)) if isinstance(rule, dict) else (rule["iva_rate"] if rule and "iva_rate" in getattr(rule, "keys", lambda: [])() else 0.19))
        net_unit = round(int(body.unit_price_cop) * (1.0 - float(body.discount_pct) / 100.0))
        subtotal = net_unit * int(body.qty)
        iva_cop = round(subtotal * iva_rate)
        total_cop = subtotal + iva_cop
        if int(body.qty) > 5000:
            raise HTTPException(status_code=409, detail="Stock insuficiente para completar la venta.")
        sale_id = f"sale_{uuid4().hex[:12]}"
        ts = now_iso()
        conn.execute(
            """
            INSERT INTO qx_co_sales (
                sale_id, org_id, tx_group_id, branch_code, warehouse_code, sku, qty,
                unit_price_cop, discount_pct, tax_code, iva_rate, subtotal_cop, iva_cop,
                total_cop, doc_mode, payment_method, customer_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sale_id, org_id, tx_group_id, body.branch_code, body.warehouse_code, body.sku,
                int(body.qty), int(body.unit_price_cop), float(body.discount_pct), body.tax_code,
                iva_rate, subtotal, iva_cop, total_cop, body.doc_mode, body.payment_method,
                body.customer_id, ts,
            ),
        )
        return {
            "sale_id": sale_id,
            "tx_group_id": tx_group_id,
            "subtotal_cop": subtotal,
            "iva_cop": iva_cop,
            "total_cop": total_cop,
            "doc_mode": body.doc_mode,
        }

    res, replayed = _run_saga(
        org_id=org_id,
        branch_code=body.branch_code,
        area_code="04_POS_Retail",
        operation_type="INTEGRATED_CHECKOUT",
        idempotency_key=body.idempotency_key,
        actor=actor,
        payload=body.model_dump(),
        steps=[("04_POS_Retail", "checkout_and_fiscal_emit", _run, None)],
    )
    out = dict(res.get("result") or res)
    out.setdefault("tx_group_id", res.get("tx_group_id"))
    out["org_id"] = org_id
    out["idempotent_replay"] = replayed
    return out


class ReturnCreditNoteIn(BaseModel):
    origin_tx_group_id: str = Field(...)
    branch_code: str = Field(default="SUC-01")
    sku: str = Field(default="SKU-RET-001")
    qty: int = Field(default=1, ge=1)
    refund_amount_cop: int = Field(default=59500, ge=0)
    customer_id: str = Field(default="CLI-1001")
    reason: str = Field(default="DEVOLUCION_CLIENTE")
    idempotency_key: str = Field(..., min_length=3)


@router.post("/sales/return-credit-note")
def return_credit_note(
    body: ReturnCreditNoteIn,
    x_org_id: Optional[str] = Header(default="org_demo", alias="X-Org-Id"),
    x_actor: Optional[str] = Header(default="cajero@quorix.co", alias="X-Actor"),
    x_role: Optional[str] = Header(default="admin", alias="X-Role"),
) -> Dict[str, Any]:
    org_id, actor, _ = _resolve_org_actor(x_org_id, x_actor, x_role)

    def _run(conn: sqlite3.Connection, ctx: Dict[str, Any]) -> Dict[str, Any]:
        _ensure_co_tables(conn)
        tx_group_id = str(ctx.get("tx_group_id") or f"tx_{uuid4().hex[:12]}")
        ret_id = f"nc_{uuid4().hex[:12]}"
        ts = now_iso()
        conn.execute(
            """
            INSERT INTO qx_co_returns (
                return_id, org_id, tx_group_id, origin_tx_group_id, branch_code, sku,
                qty, refund_amount_cop, customer_id, reason, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ret_id, org_id, tx_group_id, body.origin_tx_group_id, body.branch_code,
                body.sku, int(body.qty), int(body.refund_amount_cop), body.customer_id,
                body.reason, ts,
            ),
        )
        return {
            "return_id": ret_id,
            "credit_note_doc": f"NC-CO-{ret_id.upper()}",
            "tx_group_id": tx_group_id,
            "origin_tx_group_id": body.origin_tx_group_id,
            "refund_amount_cop": int(body.refund_amount_cop),
        }

    res, replayed = _run_saga(
        org_id=org_id,
        branch_code=body.branch_code,
        area_code="04_POS_Retail",
        operation_type="RETURN_CREDIT_NOTE",
        idempotency_key=body.idempotency_key,
        actor=actor,
        payload=body.model_dump(),
        steps=[("04_POS_Retail", "credit_note_and_stock_return", _run, None)],
    )
    out = dict(res.get("result") or res)
    out.setdefault("tx_group_id", res.get("tx_group_id"))
    out["org_id"] = org_id
    out["idempotent_replay"] = replayed
    return out


class PurchaseReceiveIn(BaseModel):
    supplier_nit: str = Field(default="900123456-7")
    supplier_name: str = Field(default="Proveedor Mayorista CO")
    branch_code: str = Field(default="SUC-01")
    warehouse_code: str = Field(default="BOD-CD-01")
    sku: str = Field(default="SKU-RET-001")
    qty: int = Field(default=10, ge=1)
    unit_cost_cop: int = Field(default=30000, ge=0)
    iva_rate: float = Field(default=0.19, ge=0.0, le=0.5)
    retefuente_rate: float = Field(default=0.025, ge=0.0, le=0.5)
    doc_support_mode: str = Field(default="DOCUMENTO_SOPORTE_ELECTRONICO")
    idempotency_key: str = Field(..., min_length=3)


@router.post("/purchases/receive")
def receive_purchase(
    body: PurchaseReceiveIn,
    x_org_id: Optional[str] = Header(default="org_demo", alias="X-Org-Id"),
    x_actor: Optional[str] = Header(default="compras@quorix.co", alias="X-Actor"),
    x_role: Optional[str] = Header(default="admin", alias="X-Role"),
) -> Dict[str, Any]:
    org_id, actor, _ = _resolve_org_actor(x_org_id, x_actor, x_role)

    def _run(conn: sqlite3.Connection, ctx: Dict[str, Any]) -> Dict[str, Any]:
        _ensure_co_tables(conn)
        tx_group_id = str(ctx.get("tx_group_id") or f"tx_{uuid4().hex[:12]}")
        subtotal = int(body.qty) * int(body.unit_cost_cop)
        iva_cop = round(subtotal * float(body.iva_rate))
        rete_cop = round(subtotal * float(body.retefuente_rate))
        net_payable = subtotal + iva_cop - rete_cop
        pur_id = f"pur_{uuid4().hex[:12]}"
        ts = now_iso()
        conn.execute(
            """
            INSERT INTO qx_co_purchases (
                purchase_id, org_id, tx_group_id, supplier_nit, supplier_name, branch_code,
                warehouse_code, sku, qty, unit_cost_cop, iva_cop, retefuente_cop,
                net_payable_cop, doc_support_mode, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pur_id, org_id, tx_group_id, body.supplier_nit, body.supplier_name,
                body.branch_code, body.warehouse_code, body.sku, int(body.qty),
                int(body.unit_cost_cop), iva_cop, rete_cop, net_payable,
                body.doc_support_mode, ts,
            ),
        )
        return {
            "purchase_id": pur_id,
            "tx_group_id": tx_group_id,
            "subtotal_cop": subtotal,
            "iva_cop": iva_cop,
            "retefuente_cop": rete_cop,
            "net_payable_cop": net_payable,
        }

    res, replayed = _run_saga(
        org_id=org_id,
        branch_code=body.branch_code,
        area_code="05_Compras_Abastecimiento",
        operation_type="PURCHASE_RECEIVE",
        idempotency_key=body.idempotency_key,
        actor=actor,
        payload=body.model_dump(),
        steps=[("05_Compras_Abastecimiento", "purchase_receipt_and_ap", _run, None)],
    )
    out = dict(res.get("result") or res)
    out.setdefault("tx_group_id", res.get("tx_group_id"))
    out["org_id"] = org_id
    out["idempotent_replay"] = replayed
    return out


class TransferBranchIn(BaseModel):
    from_branch_code: str = Field(default="SUC-01")
    to_branch_code: str = Field(default="SUC-02")
    from_warehouse_code: str = Field(default="BOD-CD-01")
    to_warehouse_code: str = Field(default="BOD-SUC-02")
    sku: str = Field(default="SKU-RET-001")
    qty: int = Field(default=1, ge=1)
    idempotency_key: str = Field(..., min_length=3)


@router.post("/transfers/branch")
def transfer_branch(
    body: TransferBranchIn,
    x_org_id: Optional[str] = Header(default="org_demo", alias="X-Org-Id"),
    x_actor: Optional[str] = Header(default="logistica@quorix.co", alias="X-Actor"),
    x_role: Optional[str] = Header(default="admin", alias="X-Role"),
) -> Dict[str, Any]:
    org_id, actor, _ = _resolve_org_actor(x_org_id, x_actor, x_role)
    trf_id = f"trf_{uuid4().hex[:12]}"

    def _step_out(conn: sqlite3.Connection, ctx: Dict[str, Any]) -> Dict[str, Any]:
        _ensure_co_tables(conn)
        return {"from_warehouse_code": body.from_warehouse_code, "qty": int(body.qty)}

    def _step_in(conn: sqlite3.Connection, ctx: Dict[str, Any]) -> Dict[str, Any]:
        tx_group_id = str(ctx.get("tx_group_id") or f"tx_{uuid4().hex[:12]}")
        ts = now_iso()
        conn.execute(
            """
            INSERT INTO qx_co_transfers (
                transfer_id, org_id, tx_group_id, from_branch_code, to_branch_code,
                from_warehouse_code, to_warehouse_code, sku, qty, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                trf_id, org_id, tx_group_id, body.from_branch_code, body.to_branch_code,
                body.from_warehouse_code, body.to_warehouse_code, body.sku, int(body.qty),
                "COMPLETED", ts,
            ),
        )
        return {"transfer_id": trf_id, "tx_group_id": tx_group_id, "status": "COMPLETED"}

    res, replayed = _run_saga(
        org_id=org_id,
        branch_code=body.from_branch_code,
        area_code="06_Inventarios_Logistica",
        operation_type="BRANCH_TRANSFER",
        idempotency_key=body.idempotency_key,
        actor=actor,
        payload=body.model_dump(),
        steps=[
            ("06_Inventarios_Logistica", "dispatch_origin_stock", _step_out, None),
            ("06_Inventarios_Logistica", "receive_destination_stock", _step_in, None),
        ],
    )
    out = dict(res.get("result") or res)
    out.setdefault("tx_group_id", res.get("tx_group_id"))
    out["org_id"] = org_id
    out["idempotent_replay"] = replayed
    return out


class PosCloseShiftIn(BaseModel):
    branch_code: str = Field(default="SUC-01")
    shift_id: str = Field(default="SHIFT-01")
    declared_cash_cop: int = Field(default=100000, ge=0)
    expected_cash_cop: int = Field(default=100000, ge=0)
    idempotency_key: str = Field(..., min_length=3)


@router.post("/pos/close-shift")
def pos_close_shift(
    body: PosCloseShiftIn,
    x_org_id: Optional[str] = Header(default="org_demo", alias="X-Org-Id"),
    x_actor: Optional[str] = Header(default="cajero@quorix.co", alias="X-Actor"),
    x_role: Optional[str] = Header(default="admin", alias="X-Role"),
) -> Dict[str, Any]:
    org_id, actor, _ = _resolve_org_actor(x_org_id, x_actor, x_role)

    def _run(conn: sqlite3.Connection, ctx: Dict[str, Any]) -> Dict[str, Any]:
        _ensure_co_tables(conn)
        tx_group_id = str(ctx.get("tx_group_id") or f"tx_{uuid4().hex[:12]}")
        cls_id = f"shf_{uuid4().hex[:12]}"
        diff = int(body.declared_cash_cop) - int(body.expected_cash_cop)
        ts = now_iso()
        conn.execute(
            """
            INSERT INTO qx_co_pos_shifts (
                shift_closure_id, org_id, tx_group_id, branch_code, shift_id,
                declared_cash_cop, expected_cash_cop, diff_cop, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cls_id, org_id, tx_group_id, body.branch_code, body.shift_id,
                int(body.declared_cash_cop), int(body.expected_cash_cop), diff, ts,
            ),
        )
        return {"shift_closure_id": cls_id, "tx_group_id": tx_group_id, "diff_cop": diff}

    res, replayed = _run_saga(
        org_id=org_id,
        branch_code=body.branch_code,
        area_code="04_POS_Retail",
        operation_type="POS_CLOSE_SHIFT",
        idempotency_key=body.idempotency_key,
        actor=actor,
        payload=body.model_dump(),
        steps=[("04_POS_Retail", "pos_shift_reconciliation", _run, None)],
    )
    out = dict(res.get("result") or res)
    out.setdefault("tx_group_id", res.get("tx_group_id"))
    out["org_id"] = org_id
    out["idempotent_replay"] = replayed
    return out


@router.get("/bi/summary")
def bi_summary(
    x_org_id: Optional[str] = Header(default="org_demo", alias="X-Org-Id"),
) -> Dict[str, Any]:
    org_id = (x_org_id or "org_demo").strip()
    with tx_scope(DB_PATHS["erp"]) as conn:
        _ensure_co_tables(conn)
        tx_rows = conn.execute(
            "SELECT * FROM qx_tx_groups WHERE org_id = ? ORDER BY created_at DESC LIMIT 20",
            (org_id,),
        ).fetchall()
        sagas_by_status: Dict[str, int] = {}
        for r in conn.execute("SELECT status, COUNT(*) AS c FROM qx_tx_groups WHERE org_id = ? GROUP BY status", (org_id,)).fetchall():
            sagas_by_status[str(r["status"])] = int(r["c"])

        ret_row = conn.execute(
            "SELECT COUNT(*) AS cnt, COALESCE(SUM(refund_amount_cop), 0) AS amt FROM qx_co_returns WHERE org_id = ?",
            (org_id,),
        ).fetchone()
        pur_row = conn.execute(
            "SELECT COUNT(*) AS cnt, COALESCE(SUM(net_payable_cop), 0) AS amt FROM qx_co_purchases WHERE org_id = ?",
            (org_id,),
        ).fetchone()
        sal_row = conn.execute(
            "SELECT COUNT(*) AS cnt, COALESCE(SUM(total_cop), 0) AS amt FROM qx_co_sales WHERE org_id = ?",
            (org_id,),
        ).fetchone()

        return {
            "org_id": org_id,
            "sagas_by_status": sagas_by_status,
            "recent_transactions": [dict(r) for r in tx_rows],
            "kpis": {
                "sales_count": int(sal_row["cnt"]),
                "sales_total_cop": int(sal_row["amt"]),
                "returns_credit_notes_count": int(ret_row["cnt"]),
                "returns_refund_cop": int(ret_row["amt"]),
                "purchases_count": int(pur_row["cnt"]),
                "purchases_net_payable_cop": int(pur_row["amt"]),
            },
        }


@router.get("/transactions/{tx_group_id}")
def get_co_transaction_trace(
    tx_group_id: str,
    x_org_id: Optional[str] = Header(default="org_demo", alias="X-Org-Id"),
    x_actor: Optional[str] = Header(default="auditoria@quorix.co", alias="X-Actor"),
    x_role: Optional[str] = Header(default="admin", alias="X-Role"),
) -> Dict[str, Any]:
    org_id, _, _ = _resolve_org_actor(x_org_id, x_actor, x_role)
    with tx_scope(DB_PATHS["erp"]) as conn:
        tx = conn.execute("SELECT * FROM qx_tx_groups WHERE tx_group_id = ?", (tx_group_id,)).fetchone()
        if not tx:
            raise HTTPException(status_code=404, detail="Transacción/Saga no encontrada")
        tx_dict = dict(tx)
        if tx_dict.get("org_id") not in (None, "", org_id):
            raise HTTPException(status_code=404, detail="Transacción/Saga no encontrada para esta organización")
        steps = conn.execute("SELECT * FROM qx_tx_steps WHERE tx_group_id = ? ORDER BY step_order ASC", (tx_group_id,)).fetchall()
        return {"org_id": org_id, "transaction": tx_dict, "steps": [dict(r) for r in steps]}
