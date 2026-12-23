from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core.tx_core import resolve_db_paths, tx_scope

router = APIRouter(prefix="/api/v1/erp/co", tags=["quorix-co-integration"])


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _db_path() -> Path:
    root = Path(__file__).resolve().parents[2]
    return resolve_db_paths(root)["erp"]


def _ensure_tables(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS qx_tx_groups (
            tx_group_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            area_code TEXT NOT NULL,
            operation_type TEXT NOT NULL,
            status TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS qx_tx_steps (
            step_id TEXT PRIMARY KEY,
            tx_group_id TEXT NOT NULL,
            org_id TEXT NOT NULL,
            step_order INTEGER NOT NULL,
            area_code TEXT NOT NULL,
            step_name TEXT NOT NULL,
            status TEXT NOT NULL,
            detail_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS qx_co_rules_versioned (
            rule_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            rule_key TEXT NOT NULL,
            version_tag TEXT NOT NULL,
            config_json TEXT NOT NULL,
            effective_from TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        )
        """
    )
    existing = conn.execute("SELECT COUNT(*) FROM qx_co_rules_versioned").fetchone()[0]
    if existing == 0:
        now = _now_iso()
        default_rules = [
            (
                "rule_co_iva_2026",
                "org_demo",
                "CO_TAX_IVA",
                "DIAN-2026.1",
                json.dumps({"standard": 0.19, "reduced": 0.05, "exempt": 0.0, "country": "CO"}, ensure_ascii=False),
                "2026-01-01",
                1,
                now,
            ),
            (
                "rule_co_margin_guard",
                "org_demo",
                "RETAIL_MARGIN_GUARD",
                "RET-2026.1",
                json.dumps({"min_gross_margin_pct": 12.0, "require_manager_approval_below_pct": 15.0}, ensure_ascii=False),
                "2026-01-01",
                1,
                now,
            ),
        ]
        conn.executemany(
            """
            INSERT INTO qx_co_rules_versioned
            (rule_id, org_id, rule_key, version_tag, config_json, effective_from, active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            default_rules,
        )


def _append_step(
    conn: sqlite3.Connection,
    org_id: str,
    tx_group_id: str,
    step_order: int,
    area_code: str,
    step_name: str,
    status: str,
    detail: Optional[Dict[str, Any]] = None,
) -> None:
    cols = [r[1] for r in conn.execute("PRAGMA table_info(qx_tx_steps)").fetchall()]
    step_id = f"stp_{uuid.uuid4().hex[:12]}"
    now = _now_iso()
    detail_str = json.dumps(detail or {}, ensure_ascii=False)
    if "detail_json" in cols:
        conn.execute(
            """
            INSERT INTO qx_tx_steps (step_id, tx_group_id, org_id, step_order, area_code, step_name, status, detail_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (step_id, tx_group_id, org_id, step_order, area_code, step_name, status, detail_str, now),
        )
    else:
        conn.execute(
            """
            INSERT INTO qx_tx_steps (step_id, tx_group_id, org_id, step_order, area_code, step_name, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (step_id, tx_group_id, org_id, step_order, area_code, step_name, status, now),
        )


class LinkedSaleInput(BaseModel):
    org_id: str = "org_demo"
    branch_code: str = "SUC-01"
    actor: str = "system_co_retail"
    channel: str = "POS"
    sku: str = "SKU-RET-001"
    qty: int = Field(gt=0)
    unit_price: float = Field(gt=0)
    discount_pct: float = Field(ge=0, le=100, default=0.0)
    iva_rate: float = Field(ge=0, le=1, default=0.19)
    customer_id: Optional[str] = None
    idempotency_key: str


class CompensateSagaInput(BaseModel):
    org_id: str = "org_demo"
    tx_group_id: str
    reason: str = "RETURN_OR_REVERSAL"
    refund_amount: float = Field(ge=0, default=0.0)
    restore_qty: int = Field(ge=0, default=0)
    sku: Optional[str] = None
    idempotency_key: str


class VersionedRuleInput(BaseModel):
    org_id: str = "org_demo"
    rule_key: str
    version_tag: str
    effective_from: str
    config: Dict[str, Any]


@router.post("/sagas/linked-sale")
def execute_linked_sale(payload: LinkedSaleInput) -> Dict[str, Any]:
    gross = round(payload.qty * payload.unit_price, 2)
    discount_amt = round(gross * (payload.discount_pct / 100.0), 2)
    net_base = round(gross - discount_amt, 2)
    iva_amt = round(net_base * payload.iva_rate, 2)
    total_cop = round(net_base + iva_amt, 2)
    tx_group_id = f"txg_sale_{payload.idempotency_key[:24]}"

    with tx_scope(_db_path()) as conn:
        _ensure_tables(conn)
        existing = conn.execute(
            "SELECT tx_group_id, status, payload_json FROM qx_tx_groups WHERE tx_group_id = ? AND org_id = ?",
            (tx_group_id, payload.org_id),
        ).fetchone()
        if existing:
            return {
                "tx_group_id": existing[0],
                "status": existing[1],
                "idempotent_replay": True,
                "summary": json.loads(existing[2]),
            }

        summary = {
            "branch_code": payload.branch_code,
            "channel": payload.channel,
            "sku": payload.sku,
            "qty": payload.qty,
            "gross": gross,
            "discount_amt": discount_amt,
            "net_base": net_base,
            "iva_amt": iva_amt,
            "total_cop": total_cop,
            "customer_id": payload.customer_id,
        }
        now = _now_iso()
        pragma_rows = conn.execute("PRAGMA table_info(qx_tx_groups)").fetchall()
        grp_cols = [r[1] for r in pragma_rows]
        base_map = {
            "tx_group_id": tx_group_id,
            "org_id": payload.org_id,
            "area_code": "02_Comercial_POS_DIAN",
            "operation_type": "LINKED_SALE_CYCLE",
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
            (1, "02_Comercial_POS_DIAN", "REGISTER_SALE_AND_TAX", {"total_cop": total_cop, "iva_amt": iva_amt}),
            (2, "03_Inventarios_Logistica", "RESERVE_AND_DEDUCT_STOCK", {"sku": payload.sku, "qty": payload.qty, "branch_code": payload.branch_code}),
            (3, "05_Finanzas_Contabilidad_Impuestos", "POST_JOURNAL_AND_RECEIVABLE", {"net_base": net_base, "iva_amt": iva_amt, "total_cop": total_cop}),
            (4, "06_CRM_Fidelizacion", "UPDATE_CUSTOMER_HISTORY_AND_POINTS", {"customer_id": payload.customer_id, "points_earned": int(total_cop // 1000)}),
            (5, "11_Inteligencia_Negocio", "PUBLISH_BI_SALES_EVENT", {"channel": payload.channel, "total_cop": total_cop}),
        ]
        for order, area, name, det in steps:
            _append_step(conn, payload.org_id, tx_group_id, order, area, name, "COMPLETED", det)

    return {
        "tx_group_id": tx_group_id,
        "status": "COMMITTED",
        "idempotent_replay": False,
        "steps_recorded": 5,
        "summary": summary,
    }


@router.post("/sagas/compensate")
def compensate_saga(payload: CompensateSagaInput) -> Dict[str, Any]:
    comp_key = f"comp_{payload.idempotency_key[:24]}"
    with tx_scope(_db_path()) as conn:
        _ensure_tables(conn)
        grp = conn.execute(
            "SELECT tx_group_id, status FROM qx_tx_groups WHERE tx_group_id = ? AND org_id = ?",
            (payload.tx_group_id, payload.org_id),
        ).fetchone()
        if not grp:
            raise HTTPException(status_code=404, detail="Saga de origen no encontrada para la organización.")

        already = conn.execute(
            "SELECT 1 FROM qx_tx_steps WHERE tx_group_id = ? AND org_id = ? AND step_name = ? LIMIT 1",
            (payload.tx_group_id, payload.org_id, f"COMPENSATE:{comp_key}"),
        ).fetchone()
        if already:
            return {"tx_group_id": payload.tx_group_id, "status": "COMPENSATED", "idempotent_replay": True}

        max_order = conn.execute(
            "SELECT COALESCE(MAX(step_order), 0) FROM qx_tx_steps WHERE tx_group_id = ? AND org_id = ?",
            (payload.tx_group_id, payload.org_id),
        ).fetchone()[0]

        _append_step(
            conn,
            payload.org_id,
            payload.tx_group_id,
            max_order + 1,
            "10_Posventa_Garantias",
            f"COMPENSATE:{comp_key}",
            "COMPENSATED",
            {
                "reason": payload.reason,
                "restore_qty": payload.restore_qty,
                "sku": payload.sku,
                "refund_amount": payload.refund_amount,
            },
        )
        _append_step(
            conn,
            payload.org_id,
            payload.tx_group_id,
            max_order + 2,
            "05_Finanzas_Contabilidad_Impuestos",
            "POST_REVERSAL_CREDIT_ENTRY",
            "COMPENSATED",
            {"refund_amount": payload.refund_amount, "reason": payload.reason},
        )
        conn.execute(
            "UPDATE qx_tx_groups SET status = ?, updated_at = ? WHERE tx_group_id = ? AND org_id = ?",
            ("COMPENSATED", _now_iso(), payload.tx_group_id, payload.org_id),
        )

    return {
        "tx_group_id": payload.tx_group_id,
        "status": "COMPENSATED",
        "idempotent_replay": False,
        "compensation_key": comp_key,
    }


@router.get("/saga/{tx_group_id}/trace")
def get_saga_trace(tx_group_id: str, org_id: str = "org_demo") -> Dict[str, Any]:
    with tx_scope(_db_path()) as conn:
        _ensure_tables(conn)
        grp = conn.execute(
            "SELECT tx_group_id, org_id, area_code, operation_type, status, payload_json, created_at, updated_at FROM qx_tx_groups WHERE tx_group_id = ? AND org_id = ?",
            (tx_group_id, org_id),
        ).fetchone()
        if not grp:
            raise HTTPException(status_code=404, detail="Transacción no encontrada.")
        steps = conn.execute(
            "SELECT step_id, step_order, area_code, step_name, status, created_at FROM qx_tx_steps WHERE tx_group_id = ? AND org_id = ? ORDER BY step_order ASC, created_at ASC",
            (tx_group_id, org_id),
        ).fetchall()

    return {
        "tx_group_id": grp[0],
        "org_id": grp[1],
        "area_code": grp[2],
        "operation_type": grp[3],
        "status": grp[4],
        "payload": json.loads(grp[5] or "{}"),
        "created_at": grp[6],
        "updated_at": grp[7],
        "steps": [
            {
                "step_id": s[0],
                "step_order": s[1],
                "area_code": s[2],
                "step_name": s[3],
                "status": s[4],
                "created_at": s[5],
            }
            for s in steps
        ],
    }


@router.get("/rules/versioned")
def list_versioned_rules(org_id: str = "org_demo") -> Dict[str, Any]:
    with tx_scope(_db_path()) as conn:
        _ensure_tables(conn)
        rows = conn.execute(
            "SELECT rule_id, rule_key, version_tag, config_json, effective_from, active FROM qx_co_rules_versioned WHERE org_id = ? ORDER BY effective_from DESC",
            (org_id,),
        ).fetchall()
    return {
        "org_id": org_id,
        "rules": [
            {
                "rule_id": r[0],
                "rule_key": r[1],
                "version_tag": r[2],
                "config": json.loads(r[3]),
                "effective_from": r[4],
                "active": bool(r[5]),
            }
            for r in rows
        ],
    }


@router.post("/rules/versioned")
def upsert_versioned_rule(payload: VersionedRuleInput) -> Dict[str, Any]:
    rule_id = f"rule_{uuid.uuid4().hex[:10]}"
    now = _now_iso()
    with tx_scope(_db_path()) as conn:
        _ensure_tables(conn)
        conn.execute(
            """
            INSERT INTO qx_co_rules_versioned
            (rule_id, org_id, rule_key, version_tag, config_json, effective_from, active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (
                rule_id,
                payload.org_id,
                payload.rule_key,
                payload.version_tag,
                json.dumps(payload.config, ensure_ascii=False),
                payload.effective_from,
                now,
            ),
        )
    return {
        "rule_id": rule_id,
        "org_id": payload.org_id,
        "rule_key": payload.rule_key,
        "version_tag": payload.version_tag,
        "effective_from": payload.effective_from,
    }


class LinkedProcurementInput(BaseModel):
    org_id: str = "org_demo"
    branch_code: str = "SUC-01"
    supplier_id: str = "PROV-001"
    sku: str = "SKU-RET-001"
    qty: int = Field(gt=0)
    unit_cost: float = Field(gt=0)
    iva_rate: Optional[float] = Field(default=None, ge=0, le=1)
    actor: str = "system_co_retail"
    idempotency_key: str


@router.post("/sagas/linked-procurement")
def execute_linked_procurement(payload: LinkedProcurementInput) -> Dict[str, Any]:
    tx_group_id = f"txg_proc_{payload.idempotency_key[:24]}"
    with tx_scope(_db_path()) as conn:
        _ensure_tables(conn)
        existing = conn.execute(
            "SELECT tx_group_id, status, payload_json FROM qx_tx_groups WHERE tx_group_id = ? AND org_id = ?",
            (tx_group_id, payload.org_id),
        ).fetchone()
        if existing:
            return {
                "tx_group_id": existing[0],
                "status": existing[1],
                "idempotent_replay": True,
                "summary": json.loads(existing[2]),
            }

        iva_rate = payload.iva_rate
        if iva_rate is None:
            rule_row = conn.execute(
                "SELECT config_json FROM qx_co_rules_versioned WHERE org_id = ? AND rule_key = 'CO_TAX_IVA' AND active = 1 ORDER BY effective_from DESC LIMIT 1",
                (payload.org_id,),
            ).fetchone()
            if rule_row:
                iva_rate = float(json.loads(rule_row[0]).get("standard", 0.19))
            else:
                iva_rate = 0.19

        subtotal = round(payload.qty * payload.unit_cost, 2)
        iva_amt = round(subtotal * iva_rate, 2)
        total_payable = round(subtotal + iva_amt, 2)

        summary = {
            "branch_code": payload.branch_code,
            "supplier_id": payload.supplier_id,
            "sku": payload.sku,
            "qty": payload.qty,
            "unit_cost": payload.unit_cost,
            "iva_rate": iva_rate,
            "subtotal": subtotal,
            "iva_amt": iva_amt,
            "total_payable": total_payable,
        }
        now = _now_iso()
        pragma_rows = conn.execute("PRAGMA table_info(qx_tx_groups)").fetchall()
        grp_cols = [r[1] for r in pragma_rows]
        base_map = {
            "tx_group_id": tx_group_id,
            "org_id": payload.org_id,
            "area_code": "04_Compras_Abastecimiento",
            "operation_type": "LINKED_PROCUREMENT_CYCLE",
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
            (1, "04_Compras_Abastecimiento", "PURCHASE_ORDER_AND_RECEIPT", {"supplier_id": payload.supplier_id, "total_payable": total_payable}),
            (2, "03_Inventarios_Logistica", "POST_STOCK_RECEIPT", {"sku": payload.sku, "qty": payload.qty, "branch_code": payload.branch_code}),
            (3, "05_Finanzas_Contabilidad_Impuestos", "POST_ACCOUNTS_PAYABLE_AND_TAX", {"subtotal": subtotal, "iva_amt": iva_amt, "total_payable": total_payable}),
            (4, "11_Inteligencia_Negocio", "PUBLISH_BI_PROCUREMENT_EVENT", {"supplier_id": payload.supplier_id, "total_payable": total_payable}),
        ]
        for order, area, name, det in steps:
            _append_step(conn, payload.org_id, tx_group_id, order, area, name, "COMPLETED", det)

    return {
        "tx_group_id": tx_group_id,
        "status": "COMMITTED",
        "idempotent_replay": False,
        "steps_recorded": 4,
        "summary": summary,
    }
