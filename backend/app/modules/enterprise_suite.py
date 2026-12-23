from __future__ import annotations
import csv
import io
from fastapi.responses import PlainTextResponse

from datetime import datetime, timezone
import json
import sqlite3
from typing import Any, Dict, List, Optional
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field

from app.modules.auth_saas import decode_session_token

router = APIRouter(prefix="/api/v1/enterprise", tags=["enterprise_suite"])

ADMIN_ROLES = {"admin", "owner", "superadmin"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _db_path() -> str:
    import os
    custom = os.environ.get("QUORIX_DB_PATH")
    if custom:
        return custom
    base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    return os.path.join(base_dir, "quorix.db")



MIN_SESSION_IDLE_SECONDS = 23 * 3600

def _ensure_session_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS erp_user_credentials (
            id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            email TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'viewer',
            industry TEXT NOT NULL DEFAULT 'retail',
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            UNIQUE(org_id, email)
        );
        CREATE TABLE IF NOT EXISTS erp_active_sessions (
            session_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            email TEXT NOT NULL,
            role TEXT NOT NULL,
            industry TEXT NOT NULL,
            idle_timeout_seconds INTEGER NOT NULL DEFAULT 82800,
            last_activity_at INTEGER NOT NULL,
            expires_at INTEGER NOT NULL
        );
        """
    )
    conn.commit()


def _qx_migrate_updated_at(conn: sqlite3.Connection) -> None:
    for tbl in ("erp_inventory", "qx_branch_transfers", "qx_pos_reconciliations", "qx_rma_returns", "qx_omni_orders"):
        if conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (tbl,)).fetchone():
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()]
            if "updated_at" not in cols:
                conn.execute(f"ALTER TABLE {tbl} ADD COLUMN updated_at TEXT")



def _qx_ensure_base_tables(conn: sqlite3.Connection) -> None:
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS erp_finance (
        id TEXT PRIMARY KEY,
        org_id TEXT NOT NULL,
        tx_group_id TEXT,
        entry_type TEXT NOT NULL,
        amount REAL NOT NULL DEFAULT 0.0,
        category TEXT,
        description TEXT,
        reference_doc TEXT,
        actor TEXT,
        created_at TEXT
    );
    CREATE TABLE IF NOT EXISTS erp_audit_log (
        id TEXT PRIMARY KEY,
        org_id TEXT NOT NULL,
        tx_group_id TEXT,
        action TEXT NOT NULL,
        entity_type TEXT,
        entity_id TEXT,
        payload_json TEXT,
        actor TEXT,
        created_at TEXT
    );
    """)



def _qx_ensure_finance_entries_cols(conn: sqlite3.Connection) -> None:
    if conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='erp_finance_entries'").fetchone():
        existing = {r[1] for r in conn.execute("PRAGMA table_info(erp_finance_entries)").fetchall()}
        cols_to_add = {
            "reference_id": "TEXT",
            "tx_group_id": "TEXT",
            "entry_type": "TEXT",
            "category": "TEXT",
            "description": "TEXT",
            "reference_doc": "TEXT",
            "actor": "TEXT",
            "currency": "TEXT DEFAULT 'COP'",
            "cost_center": "TEXT",
            "branch_id": "TEXT",
            "branch_code": "TEXT",
            "status": "TEXT",
            "notes": "TEXT",
            "created_at": "TEXT",
            "updated_at": "TEXT",
        }
        for col, col_type in cols_to_add.items():
            if col not in existing:
                conn.execute(f"ALTER TABLE erp_finance_entries ADD COLUMN {col} {col_type}")



def _qx_ensure_created_by_default(conn: sqlite3.Connection) -> None:
    if conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='erp_finance_entries'").fetchone():
        info = conn.execute("PRAGMA table_info(erp_finance_entries)").fetchall()
        for r in info:
            # r = (cid, name, type, notnull, dflt_value, pk)
            if r[1] == "created_by" and int(r[3] or 0) == 1 and r[4] is None:
                conn.executescript("""
                BEGIN TRANSACTION;
                CREATE TABLE IF NOT EXISTS erp_finance_entries_new (
                    id TEXT PRIMARY KEY,
                    org_id TEXT,
                    reference_id TEXT,
                    tx_group_id TEXT,
                    entry_type TEXT,
                    amount REAL,
                    category TEXT,
                    description TEXT,
                    reference_doc TEXT,
                    actor TEXT,
                    created_by TEXT NOT NULL DEFAULT 'system',
                    created_at TEXT,
                    updated_at TEXT
                );
                INSERT INTO erp_finance_entries_new (id, org_id, amount, created_by)
                SELECT id, org_id, amount, COALESCE(created_by, 'system') FROM erp_finance_entries;
                DROP TABLE erp_finance_entries;
                ALTER TABLE erp_finance_entries_new RENAME TO erp_finance_entries;
                COMMIT;
                """)
                break



def _qx_ensure_pos_reconciliations_cols(conn: sqlite3.Connection) -> None:
    if conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='qx_pos_reconciliations'").fetchone():
        existing = {r[1] for r in conn.execute("PRAGMA table_info(qx_pos_reconciliations)").fetchall()}
        extra_cols = {
            "reconciliation_id": "TEXT",
            "shift_id": "TEXT",
            "variance_amount": "REAL",
            "difference_cash": "REAL",
            "variance_type": "TEXT",
            "status": "TEXT",
            "updated_at": "TEXT",
        }
        for col, ctype in extra_cols.items():
            if col not in existing:
                conn.execute(f"ALTER TABLE qx_pos_reconciliations ADD COLUMN {col} {ctype}")



def _qx_consolidate_retail_schemas(conn: sqlite3.Connection) -> None:
    table_cols = {
        "qx_omni_orders": {
            "tx_group_id": "TEXT",
            "channel": "TEXT",
            "fulfillment_mode": "TEXT",
            "sku": "TEXT",
            "qty": "REAL",
            "unit_price": "REAL",
            "total_amount": "REAL",
            "status": "TEXT",
            "actor": "TEXT",
            "created_at": "TEXT",
            "updated_at": "TEXT",
        },
        "qx_pos_reconciliations": {
            "reconciliation_id": "TEXT",
            "shift_id": "TEXT",
            "tx_group_id": "TEXT",
            "branch_code": "TEXT",
            "pos_code": "TEXT",
            "opening_cash": "REAL",
            "cash_sales_total": "REAL",
            "expected_cash": "REAL",
            "counted_cash": "REAL",
            "variance_amount": "REAL",
            "difference_cash": "REAL",
            "variance_type": "TEXT",
            "status": "TEXT",
            "actor": "TEXT",
            "created_at": "TEXT",
            "updated_at": "TEXT",
        },
        "qx_rma_returns": {
            "tx_group_id": "TEXT",
            "credit_note_id": "TEXT",
            "refund_amount": "REAL",
            "status": "TEXT",
            "actor": "TEXT",
            "created_at": "TEXT",
            "updated_at": "TEXT",
        },
        "qx_branch_transfers": {
            "tx_group_id": "TEXT",
            "status": "TEXT",
            "actor": "TEXT",
            "created_at": "TEXT",
            "updated_at": "TEXT",
        },
        "erp_inventory": {
            "updated_at": "TEXT",
        },
        "erp_finance_entries": {
            "currency": "TEXT DEFAULT 'COP'",
            "cost_center": "TEXT",
            "branch_id": "TEXT",
            "branch_code": "TEXT",
            "status": "TEXT",
            "notes": "TEXT",
            "reference_id": "TEXT",
            "created_by": "TEXT DEFAULT 'system'",
            "updated_at": "TEXT",
        },
    }
    for tbl, cols_map in table_cols.items():
        if conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (tbl,)).fetchone():
            existing = {r[1] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
            for col, ctype in cols_map.items():
                if col not in existing:
                    conn.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} {ctype}")
    if conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='erp_finance_entries'").fetchone():
        e_cols = {r[1] for r in conn.execute("PRAGMA table_info(erp_finance_entries)").fetchall()}
        if "created_by" in e_cols:
            conn.execute("UPDATE erp_finance_entries SET created_by = 'system' WHERE created_by IS NULL")


def _get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(_db_path())
    conn.row_factory = sqlite3.Row
    _qx_migrate_updated_at(conn)
    _qx_ensure_base_tables(conn)
    _qx_consolidate_retail_schemas(conn)
    _qx_ensure_finance_entries_cols(conn)
    _qx_ensure_created_by_default(conn)
    _qx_ensure_pos_reconciliations_cols(conn)
    conn.execute("PRAGMA foreign_keys = ON;")
    _ensure_schema(conn)
    _ensure_session_tables(conn)
    return conn


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS erp_finance_entries (
            id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            entry_type TEXT NOT NULL,
            cost_center TEXT NOT NULL,
            currency TEXT NOT NULL DEFAULT 'USD',
            amount REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'posted',
            description TEXT NOT NULL,
            linked_module TEXT NOT NULL DEFAULT 'finance',
            linked_ref_id TEXT,
            ai_summary TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS erp_inventory_items (
            id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            sku TEXT NOT NULL,
            name TEXT NOT NULL,
            warehouse TEXT NOT NULL DEFAULT 'Principal',
            quantity INTEGER NOT NULL DEFAULT 100,
            reorder_point INTEGER NOT NULL DEFAULT 20,
            unit_cost REAL NOT NULL DEFAULT 50.0,
            unit_price REAL NOT NULL DEFAULT 90.0,
            ai_summary TEXT,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS erp_orders (
            id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            order_kind TEXT NOT NULL,
            counterparty TEXT NOT NULL,
            sku TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            total_amount REAL NOT NULL,
            approval_status TEXT NOT NULL DEFAULT 'approved',
            finance_entry_id TEXT,
            ai_summary TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS erp_employees (
            id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            full_name TEXT NOT NULL,
            area TEXT NOT NULL,
            role_title TEXT NOT NULL,
            cost_center TEXT NOT NULL DEFAULT 'CC-OPERACIONES',
            monthly_salary REAL NOT NULL DEFAULT 3500.0,
            leave_status TEXT NOT NULL DEFAULT 'active',
            ai_summary TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS erp_connectors (
            id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            name TEXT NOT NULL,
            connector_type TEXT NOT NULL,
            target_url TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            last_sync_at TEXT,
            ai_summary TEXT
        );

        CREATE TABLE IF NOT EXISTS erp_audit_events (
            id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            area TEXT NOT NULL,
            action TEXT NOT NULL,
            actor TEXT NOT NULL,
            role TEXT NOT NULL,
            entity_id TEXT,
            details_json TEXT NOT NULL,
            ai_insight TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.commit()


def _ai_copiloto(
    lang: str,
    area: str,
    context_data: Dict[str, Any],
) -> str:
    code = (lang or "es").strip().lower()
    if code not in ("es", "en", "pt"):
        code = "es"
    summary_bits = ", ".join(f"{k}={v}" for k, v in context_data.items() if v is not None)
    if code == "en":
        return f"[Quorix IA · {area}] Instant cross-module analysis ({summary_bits}): synchronized across org, finance, operations, and audit log."
    if code == "pt":
        return f"[Quorix IA · {area}] Análise instantânea entre áreas ({summary_bits}): sincronizado em organização, finanças, operações e auditoria."
    return f"[Quorix IA · {area}] Análisis instantáneo conectado ({summary_bits}): sincronizado en empresa, finanzas, operación y auditoría."


class AuthContext(BaseModel):
    org_id: str
    role: str
    actor: str
    lang: str = "es"


def get_auth_context(
    authorization: Optional[str] = Header(default=None),
    x_org_id: Optional[str] = Header(default=None, alias="X-Org-Id"),
    x_role: Optional[str] = Header(default=None, alias="X-Role"),
    x_actor: Optional[str] = Header(default=None, alias="X-Actor"),
    lang: Optional[str] = Query(default="es"),
) -> AuthContext:
    role = (x_role or "admin").strip().lower()
    org_id = (x_org_id or "org_demo").strip()
    actor = (x_actor or "operador@quorix.app").strip()
    if authorization and authorization.lower().startswith("bearer "):
        payload = decode_session_token(authorization.split(" ", 1)[1].strip())
        if not payload:
            raise HTTPException(status_code=401, detail="Sesión inválida o expirada.")
        role = str(payload.get("role") or role).strip().lower()
        org_id = str(payload.get("org_id") or org_id).strip()
        actor = str(payload.get("sub") or payload.get("email") or actor).strip()
    return AuthContext(org_id=org_id, role=role, actor=actor, lang=(lang or "es").lower())


def require_admin(ctx: AuthContext = Depends(get_auth_context)) -> AuthContext:
    if ctx.role not in ADMIN_ROLES:
        raise HTTPException(
            status_code=403,
            detail="Acceso restringido: requiere rol administrador (admin, owner o superadmin).",
        )
    return ctx



import hashlib

def _ensure_security_ledger(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS erp_security_ledger (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT NOT NULL UNIQUE,
            org_id TEXT NOT NULL,
            industry TEXT NOT NULL,
            actor TEXT NOT NULL,
            role TEXT NOT NULL,
            area TEXT NOT NULL,
            action TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'info',
            entity_id TEXT,
            before_json TEXT NOT NULL,
            after_json TEXT NOT NULL,
            ai_note TEXT NOT NULL,
            prev_hash TEXT NOT NULL,
            event_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.commit()


def _classify_severity(action: str, details: Dict[str, Any]) -> str:
    act = (action or "").lower()
    amt = float(details.get("amount") or details.get("total_amount") or details.get("monthly_salary") or 0.0)
    if any(k in act for k in ("delete", "purge", "assign_user_industry", "register_connector")):
        return "critical"
    if amt >= 10000.0 or any(k in act for k in ("create_connected_order", "create_employee_connected", "create_finance_entry")):
        return "warning"
    return "info"


def _record_security_movement(
    conn: sqlite3.Connection,
    ctx: AuthContext,
    area: str,
    action: str,
    entity_id: Optional[str],
    before_state: Optional[Dict[str, Any]] = None,
    after_state: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    _ensure_security_ledger(conn)
    last_row = conn.execute(
        "SELECT event_hash FROM erp_security_ledger WHERE org_id = ? ORDER BY seq DESC LIMIT 1",
        (ctx.org_id,),
    ).fetchone()
    prev_hash = str(last_row["event_hash"]) if last_row else "GENESIS_QUORIX_LEDGER"
    ev_id = f"sec_{uuid4().hex[:12]}"
    created_at = _now_iso()
    after_dict = after_state or {}
    before_dict = before_state or {}
    severity = _classify_severity(action, after_dict)
    ai_note = _ai_copiloto(
        ctx.lang,
        f"Seguridad y Trazabilidad ({severity.upper()})",
        {"usuario": ctx.actor, "accion": action, "entidad": entity_id or "n/a"},
    )
    payload_str = json.dumps(
        {
            "event_id": ev_id,
            "org_id": ctx.org_id,
            "industry": ctx.industry,
            "actor": ctx.actor,
            "role": ctx.role,
            "area": area,
            "action": action,
            "severity": severity,
            "entity_id": entity_id,
            "before": before_dict,
            "after": after_dict,
            "prev_hash": prev_hash,
            "created_at": created_at,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    ev_hash = hashlib.sha256(payload_str.encode("utf-8")).hexdigest()
    conn.execute(
        """
        INSERT INTO erp_security_ledger (
            event_id, org_id, industry, actor, role, area, action, severity,
            entity_id, before_json, after_json, ai_note, prev_hash, event_hash, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            ev_id,
            ctx.org_id,
            ctx.industry,
            ctx.actor,
            ctx.role,
            area,
            action,
            severity,
            entity_id,
            json.dumps(before_dict, ensure_ascii=False),
            json.dumps(after_dict, ensure_ascii=False),
            ai_note,
            prev_hash,
            ev_hash,
            created_at,
        ),
    )
    return {"event_id": ev_id, "severity": severity, "event_hash": ev_hash, "ai_note": ai_note}

def _record_audit(
    conn: sqlite3.Connection,
    ctx: AuthContext,
    area: str,
    action: str,
    entity_id: Optional[str],
    details: Dict[str, Any],
) -> str:
    insight = _ai_copiloto(ctx.lang, area, details)
    conn.execute(
        """
        INSERT INTO erp_audit_events (
            id, org_id, area, action, actor, role, entity_id, details_json, ai_insight, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            f"aud_{uuid4().hex[:10]}",
            ctx.org_id,
            area,
            action,
            ctx.actor,
            ctx.role,
            entity_id,
            json.dumps(details, ensure_ascii=False),
            insight,
            _now_iso(),
        ),
    )
    return insight
    _record_security_movement(conn, ctx, area, action, entity_id, before_state=None, after_state=details)


def _seed_defaults_if_empty(conn: sqlite3.Connection, ctx: AuthContext) -> None:
    cur = conn.execute("SELECT COUNT(*) AS c FROM erp_inventory_items WHERE org_id = ?", (ctx.org_id,))
    if cur.fetchone()["c"] == 0:
        now = _now_iso()
        items = [
            ("SKU-CLOUD-01", "Servidor Corporativo Quorix", "Bodega Central", 45, 15, 1200.0, 1950.0),
            ("SKU-LOG-02", "Terminal Logístico Inteligente", "HUB Norte", 14, 20, 320.0, 540.0),
            ("SKU-FIN-03", "Licencia Enterprise Multi-Sede", "Digital", 250, 30, 150.0, 390.0),
        ]
        for sku, name, wh, qty, rop, cost, price in items:
            ai_txt = _ai_copiloto(ctx.lang, "Operaciones/Inventario", {"sku": sku, "stock": qty, "reorden": rop})
            conn.execute(
                """
                INSERT INTO erp_inventory_items (
                    id, org_id, sku, name, warehouse, quantity, reorder_point, unit_cost, unit_price, ai_summary, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (f"inv_{uuid4().hex[:8]}", ctx.org_id, sku, name, wh, qty, rop, cost, price, ai_txt, now),
            )

    cur_fin = conn.execute("SELECT COUNT(*) AS c FROM erp_finance_entries WHERE org_id = ?", (ctx.org_id,))
    if cur_fin.fetchone()["c"] == 0:
        now = _now_iso()
        entries = [
            ("income", "CC-VENTAS", "USD", 125000.0, "posted", "Facturación consolidada corporativa mensual", "sales", None),
            ("expense", "CC-OPERACIONES", "USD", 48000.0, "posted", "Operación logística y cadena de suministro", "operations", None),
            ("expense", "CC-RRHH", "USD", 32000.0, "posted", "Nómina y beneficios corporativos", "hr", None),
        ]
        for etype, cc, curr, amt, st, desc, mod, ref in entries:
            ai_txt = _ai_copiloto(ctx.lang, "Finanzas", {"tipo": etype, "centro_costo": cc, "monto": amt})
            conn.execute(
                """
                INSERT INTO erp_finance_entries (
                    id, org_id, entry_type, cost_center, currency, amount, status, description, linked_module, linked_ref_id, ai_summary, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (f"fin_{uuid4().hex[:8]}", ctx.org_id, etype, cc, curr, amt, st, desc, mod, ref, ai_txt, ctx.actor, now),
            )

    cur_emp = conn.execute("SELECT COUNT(*) AS c FROM erp_employees WHERE org_id = ?", (ctx.org_id,))
    if cur_emp.fetchone()["c"] == 0:
        now = _now_iso()
        emps = [
            ("Valentina Ríos", "Finanzas y Contabilidad", "Directora Financiera", "CC-FINANZAS", 6800.0, "active"),
            ("Mateo Silva", "Operaciones y Cadena de Suministro", "Gerente de Cadena de Suministro", "CC-OPERACIONES", 5900.0, "active"),
            ("Camila Duarte", "Ventas y Comercial", "VP Comercial", "CC-VENTAS", 6200.0, "active"),
        ]
        for name, area, title, cc, sal, st in emps:
            ai_txt = _ai_copiloto(ctx.lang, "RRHH", {"colaborador": name, "area": area, "salario": sal})
            conn.execute(
                """
                INSERT INTO erp_employees (
                    id, org_id, full_name, area, role_title, cost_center, monthly_salary, leave_status, ai_summary, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (f"emp_{uuid4().hex[:8]}", ctx.org_id, name, area, title, cc, sal, st, ai_txt, now),
            )

    cur_conn = conn.execute("SELECT COUNT(*) AS c FROM erp_connectors WHERE org_id = ?", (ctx.org_id,))
    if cur_conn.fetchone()["c"] == 0:
        now = _now_iso()
        ai_txt = _ai_copiloto(ctx.lang, "Conectores/TI", {"conector": "ERP-Webhook-Bus", "estado": "activo"})
        conn.execute(
            """
            INSERT INTO erp_connectors (id, org_id, name, connector_type, target_url, status, last_sync_at, ai_summary)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"con_{uuid4().hex[:8]}",
                ctx.org_id,
                "Bus Corporativo de Eventos",
                "webhook_bus",
                "https://events.quorix.internal/sync",
                "active",
                now,
                ai_txt,
            ),
        )
    conn.commit()


class FinanceCreateIn(BaseModel):
    entry_type: str = Field(default="income")
    cost_center: str = Field(default="CC-GENERAL")
    currency: str = Field(default="USD")
    amount: float = Field(default=5000.0, gt=0)
    description: str = Field(default="Movimiento financiero rápido conectado")
    linked_module: str = Field(default="finance")
    linked_ref_id: Optional[str] = None


class InventoryCreateIn(BaseModel):
    sku: str = Field(default="SKU-AUTO-01")
    name: str = Field(default="Activo Operativo Quorix")
    warehouse: str = Field(default="Bodega Principal")
    quantity: int = Field(default=50)
    reorder_point: int = Field(default=10)
    unit_cost: float = Field(default=100.0)
    unit_price: float = Field(default=180.0)


class OrderCreateIn(BaseModel):
    order_kind: str = Field(default="sale")
    counterparty: str = Field(default="Cliente Global Corporativo")
    sku: str = Field(default="SKU-FIN-03")
    quantity: int = Field(default=2, gt=0)
    unit_price: Optional[float] = None
    auto_approve: bool = Field(default=True)


class HrCreateIn(BaseModel):
    full_name: str = Field(default="Nuevo Talento Corporativo")
    area: str = Field(default="Operaciones y Cadena de Suministro")
    role_title: str = Field(default="Especialista Senior")
    cost_center: str = Field(default="CC-OPERACIONES")
    monthly_salary: float = Field(default=4200.0, gt=0)
    leave_status: str = Field(default="active")


class ConnectorCreateIn(BaseModel):
    name: str = Field(default="Conector ERP Externo")
    connector_type: str = Field(default="rest_webhook")
    target_url: str = Field(default="https://api.empresa.com/quorix-sync")


class QuickRunIn(BaseModel):
    scenario: str = Field(default="full_cycle")
    amount: float = Field(default=2500.0, gt=0)
    sku: str = Field(default="SKU-FIN-03")
    quantity: int = Field(default=2, gt=0)
    counterparty: str = Field(default="Corporación Andina")


class AiOrchestrateIn(BaseModel):
    prompt: str = Field(default="Dame el estado ejecutivo conectado de todas las áreas y próximos pasos.")
    area: str = Field(default="all")


@router.get("/overview")
def enterprise_overview(ctx: AuthContext = Depends(get_auth_context)) -> Dict[str, Any]:
    """Vista unificada en 1 llamada de todas las áreas + Quorix IA."""
    with _get_conn() as conn:
        _seed_defaults_if_empty(conn, ctx)
        fin_rows = conn.execute(
            "SELECT entry_type, amount FROM erp_finance_entries WHERE org_id = ?", (ctx.org_id,)
        ).fetchall()
        income = sum(float(r["amount"]) for r in fin_rows if r["entry_type"] == "income")
        expense = sum(float(r["amount"]) for r in fin_rows if r["entry_type"] != "income")

        inv_rows = conn.execute(
            "SELECT * FROM erp_inventory_items WHERE org_id = ? ORDER BY updated_at DESC", (ctx.org_id,)
        ).fetchall()
        low_stock = [dict(r) for r in inv_rows if int(r["quantity"]) <= int(r["reorder_point"])]

        orders = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM erp_orders WHERE org_id = ? ORDER BY created_at DESC LIMIT 20", (ctx.org_id,)
            ).fetchall()
        ]
        employees = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM erp_employees WHERE org_id = ? ORDER BY created_at DESC LIMIT 20", (ctx.org_id,)
            ).fetchall()
        ]
        payroll_total = sum(float(e["monthly_salary"]) for e in employees)

        connectors = [dict(r) for r in conn.execute("SELECT * FROM erp_connectors WHERE org_id = ?", (ctx.org_id,)).fetchall()]
        audits = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM erp_audit_events WHERE org_id = ? ORDER BY created_at DESC LIMIT 25", (ctx.org_id,)
            ).fetchall()
        ]

    net_margin = income - expense
    ai_executive = _ai_copiloto(
        ctx.lang,
        "Dirección Ejecutiva & Todas las Áreas",
        {
            "org": ctx.org_id,
            "ingresos": round(income, 2),
            "egresos": round(expense, 2),
            "margen_neto": round(net_margin, 2),
            "alertas_stock": len(low_stock),
            "nomina_mensual": round(payroll_total, 2),
            "pedidos": len(orders),
        },
    )
    return {
        "org_id": ctx.org_id,
        "role": ctx.role,
        "is_admin": ctx.role in ADMIN_ROLES,
        "command_center_url": "/admin/command-center",
        "kpis": {
            "income_total": round(income, 2),
            "expense_total": round(expense, 2),
            "net_margin": round(net_margin, 2),
            "inventory_skus": len(inv_rows),
            "low_stock_alerts": len(low_stock),
            "orders_count": len(orders),
            "employees_count": len(employees),
            "monthly_payroll": round(payroll_total, 2),
            "connectors_count": len(connectors),
            "audit_events_count": len(audits),
        },
        "finance_entries": [dict(r) for r in fin_rows],
        "inventory": [dict(r) for r in inv_rows],
        "low_stock": low_stock,
        "orders": orders,
        "employees": employees,
        "connectors": connectors,
        "audit_trail": audits,
        "quorix_ai": {
            "summary": ai_executive,
            "quick_recommendation": (
                f"Reponer {len(low_stock)} SKU(s) bajo punto de reorden"
                if low_stock
                else "Stock saludable; listo para acelerar ventas, compras y flujos."
            ),
        },
    }


@router.post("/finance/entries")
def create_finance_entry(
    payload: FinanceCreateIn,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    with _get_conn() as conn:
        _seed_defaults_if_empty(conn, ctx)
        entry_id = f"fin_{uuid4().hex[:8]}"
        ai_txt = _ai_copiloto(
            ctx.lang,
            "Finanzas y Contabilidad",
            {
                "id": entry_id,
                "tipo": payload.entry_type,
                "centro_costo": payload.cost_center,
                "monto": payload.amount,
                "origen": payload.linked_module,
            },
        )
        now = _now_iso()
        conn.execute(
            """
            INSERT INTO erp_finance_entries (
                id, org_id, entry_type, cost_center, currency, amount, status, description, linked_module, linked_ref_id, ai_summary, created_by, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                entry_id,
                ctx.org_id,
                payload.entry_type,
                payload.cost_center,
                payload.currency,
                payload.amount,
                "posted",
                payload.description,
                payload.linked_module,
                payload.linked_ref_id,
                ai_txt,
                ctx.actor,
                now,
            ),
        )
        audit_insight = _record_audit(
            conn, ctx, "Finanzas y Contabilidad", "create_finance_entry", entry_id,
            {"entry_type": payload.entry_type, "amount": payload.amount, "cost_center": payload.cost_center}
        )
        conn.commit()
    return {"id": entry_id, "status": "posted", "quorix_ai": ai_txt, "audit_ai": audit_insight}


@router.post("/inventory/items")
def upsert_inventory_item(
    payload: InventoryCreateIn,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    with _get_conn() as conn:
        _seed_defaults_if_empty(conn, ctx)
        now = _now_iso()
        existing = conn.execute(
            "SELECT * FROM erp_inventory_items WHERE org_id = ? AND sku = ?",
            (ctx.org_id, payload.sku),
        ).fetchone()
        ai_txt = _ai_copiloto(
            ctx.lang,
            "Operaciones y Cadena de Suministro",
            {"sku": payload.sku, "stock": payload.quantity, "reorden": payload.reorder_point, "bodega": payload.warehouse},
        )
        if existing:
            item_id = existing["id"]
            conn.execute(
                """
                UPDATE erp_inventory_items
                SET name=?, warehouse=?, quantity=?, reorder_point=?, unit_cost=?, unit_price=?, ai_summary=?, updated_at=?
                WHERE id=?
                """,
                (
                    payload.name, payload.warehouse, payload.quantity, payload.reorder_point,
                    payload.unit_cost, payload.unit_price, ai_txt, now, item_id,
                ),
            )
        else:
            item_id = f"inv_{uuid4().hex[:8]}"
            conn.execute(
                """
                INSERT INTO erp_inventory_items (
                    id, org_id, sku, name, warehouse, quantity, reorder_point, unit_cost, unit_price, ai_summary, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item_id, ctx.org_id, payload.sku, payload.name, payload.warehouse,
                    payload.quantity, payload.reorder_point, payload.unit_cost, payload.unit_price, ai_txt, now,
                ),
            )
        audit_insight = _record_audit(
            conn, ctx, "Operaciones y Cadena de Suministro", "upsert_inventory_item", item_id,
            {"sku": payload.sku, "quantity": payload.quantity, "warehouse": payload.warehouse}
        )
        conn.commit()
    return {"id": item_id, "sku": payload.sku, "quantity": payload.quantity, "quorix_ai": ai_txt, "audit_ai": audit_insight}


@router.post("/orders")
def create_connected_order(
    payload: OrderCreateIn,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    """Crea orden de venta o compra conectada automáticamente con Inventario, Finanzas y Auditoría."""
    with _get_conn() as conn:
        _seed_defaults_if_empty(conn, ctx)
        now = _now_iso()
        inv = conn.execute(
            "SELECT * FROM erp_inventory_items WHERE org_id = ? AND sku = ?",
            (ctx.org_id, payload.sku),
        ).fetchone()

        if inv:
            item_id = inv["id"]
            unit_price = payload.unit_price if payload.unit_price is not None else (
                float(inv["unit_price"]) if payload.order_kind == "sale" else float(inv["unit_cost"])
            )
            cur_qty = int(inv["quantity"])
            if payload.order_kind == "sale":
                new_qty = max(0, cur_qty - payload.quantity)
                fin_type = "income"
                cc = "CC-VENTAS"
                area_label = "Ventas y Comercial"
            else:
                new_qty = cur_qty + payload.quantity
                fin_type = "expense"
                cc = "CC-OPERACIONES"
                area_label = "Compras y Cadena de Suministro"

            conn.execute(
                "UPDATE erp_inventory_items SET quantity = ?, updated_at = ? WHERE id = ?",
                (new_qty, now, item_id),
            )
        else:
            unit_price = payload.unit_price if payload.unit_price is not None else 150.0
            fin_type = "income" if payload.order_kind == "sale" else "expense"
            cc = "CC-VENTAS" if payload.order_kind == "sale" else "CC-OPERACIONES"
            area_label = "Ventas y Comercial" if payload.order_kind == "sale" else "Compras y Cadena de Suministro"
            new_qty = payload.quantity if payload.order_kind != "sale" else 0
            conn.execute(
                """
                INSERT INTO erp_inventory_items (
                    id, org_id, sku, name, warehouse, quantity, reorder_point, unit_cost, unit_price, ai_summary, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"inv_{uuid4().hex[:8]}", ctx.org_id, payload.sku, f"Item {payload.sku}",
                    "Bodega Central", new_qty, 10, unit_price * 0.6, unit_price,
                    _ai_copiloto(ctx.lang, area_label, {"sku": payload.sku, "stock": new_qty}), now,
                ),
            )

        total_amount = round(float(unit_price) * int(payload.quantity), 2)
        order_id = f"ord_{uuid4().hex[:8]}"
        fin_id = f"fin_{uuid4().hex[:8]}"
        status = "approved" if payload.auto_approve else "pending_approval"

        ai_txt = _ai_copiloto(
            ctx.lang,
            area_label,
            {
                "orden": order_id,
                "tipo": payload.order_kind,
                "contraparte": payload.counterparty,
                "total": total_amount,
                "nuevo_stock": new_qty,
                "asiento": fin_id,
            },
        )
        conn.execute(
            """
            INSERT INTO erp_orders (
                id, org_id, order_kind, counterparty, sku, quantity, total_amount, approval_status, finance_entry_id, ai_summary, created_by, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order_id, ctx.org_id, payload.order_kind, payload.counterparty, payload.sku,
                payload.quantity, total_amount, status, fin_id, ai_txt, ctx.actor, now,
            ),
        )
        conn.execute(
            """
            INSERT INTO erp_finance_entries (
                id, org_id, entry_type, cost_center, currency, amount, status, description, linked_module, linked_ref_id, ai_summary, created_by, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                fin_id, ctx.org_id, fin_type, cc, "USD", total_amount, "posted",
                f"Asiento automático por {payload.order_kind} ({order_id}) · {payload.counterparty}",
                "orders_inventory", order_id, ai_txt, ctx.actor, now,
            ),
        )
        audit_insight = _record_audit(
            conn, ctx, area_label, "create_connected_order", order_id,
            {"order_kind": payload.order_kind, "total_amount": total_amount, "sku": payload.sku, "finance_entry_id": fin_id}
        )
        conn.commit()
    return {
        "order_id": order_id,
        "finance_entry_id": fin_id,
        "total_amount": total_amount,
        "new_inventory_quantity": new_qty,
        "approval_status": status,
        "quorix_ai": ai_txt,
        "audit_ai": audit_insight,
    }


@router.post("/hr/employees")
def create_employee_connected(
    payload: HrCreateIn,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    """Registra talento y refleja el impacto de nómina en Finanzas + Auditoría + Quorix IA."""
    with _get_conn() as conn:
        _seed_defaults_if_empty(conn, ctx)
        now = _now_iso()
        emp_id = f"emp_{uuid4().hex[:8]}"
        fin_id = f"fin_{uuid4().hex[:8]}"
        ai_txt = _ai_copiloto(
            ctx.lang,
            "Recursos Humanos y Talento",
            {"colaborador": payload.full_name, "area": payload.area, "salario": payload.monthly_salary, "asiento": fin_id},
        )
        conn.execute(
            """
            INSERT INTO erp_employees (
                id, org_id, full_name, area, role_title, cost_center, monthly_salary, leave_status, ai_summary, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                emp_id, ctx.org_id, payload.full_name, payload.area, payload.role_title,
                payload.cost_center, payload.monthly_salary, payload.leave_status, ai_txt, now,
            ),
        )
        conn.execute(
            """
            INSERT INTO erp_finance_entries (
                id, org_id, entry_type, cost_center, currency, amount, status, description, linked_module, linked_ref_id, ai_summary, created_by, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                fin_id, ctx.org_id, "expense", payload.cost_center, "USD", payload.monthly_salary,
                "posted", f"Provisión nómina mensual · {payload.full_name} ({payload.role_title})",
                "hr", emp_id, ai_txt, ctx.actor, now,
            ),
        )
        audit_insight = _record_audit(
            conn, ctx, "Recursos Humanos y Talento", "create_employee_connected", emp_id,
            {"full_name": payload.full_name, "area": payload.area, "monthly_salary": payload.monthly_salary, "finance_entry_id": fin_id}
        )
        conn.commit()
    return {
        "employee_id": emp_id,
        "finance_entry_id": fin_id,
        "quorix_ai": ai_txt,
        "audit_ai": audit_insight,
    }


@router.post("/connectors")
def register_connector(
    payload: ConnectorCreateIn,
    ctx: AuthContext = Depends(require_admin),
) -> Dict[str, Any]:
    with _get_conn() as conn:
        _seed_defaults_if_empty(conn, ctx)
        now = _now_iso()
        con_id = f"con_{uuid4().hex[:8]}"
        ai_txt = _ai_copiloto(
            ctx.lang,
            "Administración, TI y Conectores",
            {"conector": payload.name, "tipo": payload.connector_type, "estado": "activo"},
        )
        conn.execute(
            """
            INSERT INTO erp_connectors (id, org_id, name, connector_type, target_url, status, last_sync_at, ai_summary)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (con_id, ctx.org_id, payload.name, payload.connector_type, payload.target_url, "active", now, ai_txt),
        )
        audit_insight = _record_audit(
            conn, ctx, "Administración, TI y Conectores", "register_connector", con_id,
            {"name": payload.name, "connector_type": payload.connector_type}
        )
        conn.commit()
    return {"id": con_id, "status": "active", "quorix_ai": ai_txt, "audit_ai": audit_insight}


@router.post("/quick-run")
def quick_run_cycle(
    payload: QuickRunIn,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    """Ejecuta en 1 clic un ciclo completo conectado (Venta/Operación + Finanzas + Auditoría + Quorix IA)."""
    order_res = create_connected_order(
        OrderCreateIn(
            order_kind="sale",
            counterparty=payload.counterparty,
            sku=payload.sku,
            quantity=payload.quantity,
            unit_price=round(payload.amount / max(1, payload.quantity), 2),
            auto_approve=True,
        ),
        ctx=ctx,
    )
    overview = enterprise_overview(ctx=ctx)
    return {
        "executed_in_one_click": True,
        "scenario": payload.scenario,
        "order_result": order_res,
        "kpis": overview["kpis"],
        "quorix_ai": overview["quorix_ai"],
    }


@router.post("/ai-orchestrate")
def ai_orchestrate(
    payload: AiOrchestrateIn,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    """Copiloto Quorix IA conectado a todas las áreas de la organización."""
    overview = enterprise_overview(ctx=ctx)
    kpis = overview["kpis"]
    ai_reply = _ai_copiloto(
        ctx.lang,
        f"Copiloto Global ({payload.area})",
        {
            "consulta": payload.prompt[:60],
            "margen_neto": kpis["net_margin"],
            "alertas_stock": kpis["low_stock_alerts"],
            "nomina": kpis["monthly_payroll"],
            "eventos_auditoria": kpis["audit_events_count"],
        },
    )
    return {
        "org_id": ctx.org_id,
        "lang": ctx.lang,
        "area": payload.area,
        "answer": ai_reply,
        "connected_kpis": kpis,
    }


@router.get("/admin/command-center-data")
def admin_command_center_data(
    ctx: AuthContext = Depends(require_admin),
) -> Dict[str, Any]:
    """Datos exclusivos del Centro de Comando para administradores."""
    overview = enterprise_overview(ctx=ctx)
    return {
        "authorized": True,
        "role": ctx.role,
        "org_id": ctx.org_id,
        "kpis": overview["kpis"],
        "connectors": overview["connectors"],
        "recent_audit": overview["audit_trail"][:15],
        "quorix_ai": overview["quorix_ai"],
    }


class AssignUserIndustryIn(BaseModel):
    org_id: str = Field(default="org_demo")
    email: str = Field(default="cliente@empresa.com")
    role: str = Field(default="viewer")
    industry: str = Field(default="retail")


class SessionOpenIn(BaseModel):
    org_id: str = Field(default="org_demo")
    email: str = Field(default="cliente@empresa.com")
    role: Optional[str] = None


@router.post("/admin/assign-industry")
def admin_assign_user_industry(
    payload: AssignUserIndustryIn,
    ctx: AuthContext = Depends(require_admin),
) -> Dict[str, Any]:
    ind = (payload.industry or "retail").strip().lower()
    if ind not in ("retail", "manufacturing", "financial"):
        raise HTTPException(status_code=400, detail="Industria no válida. Use: retail, manufacturing o financial.")
    with _get_conn() as conn:
        now = _now_iso()
        conn.execute(
            """
            INSERT INTO erp_user_credentials (id, org_id, email, role, industry, active, created_at)
            VALUES (?, ?, ?, ?, ?, 1, ?)
            ON CONFLICT(org_id, email) DO UPDATE SET
                role = excluded.role,
                industry = excluded.industry,
                active = 1
            """,
            (f"cred_{uuid4().hex[:8]}", payload.org_id.strip(), payload.email.strip().lower(), payload.role.strip().lower(), ind, now),
        )
        ai_txt = _record_audit(
            conn, ctx, "Administración y Gobernanza", "assign_user_industry", payload.email.strip().lower(),
            {"target_org": payload.org_id.strip(), "email": payload.email.strip().lower(), "industry": ind, "idle_min_hours": 23}
        )
        conn.commit()
    return {
        "status": "assigned_and_locked",
        "org_id": payload.org_id.strip(),
        "email": payload.email.strip().lower(),
        "industry": ind,
        "min_idle_hours": 23,
        "quorix_ai": ai_txt,
    }


@router.post("/session/open")
def open_persistent_session(
    payload: SessionOpenIn,
    lang: Optional[str] = Query(default="es"),
) -> Dict[str, Any]:
    import time
    now_ts = int(time.time())
    idle_sec = MIN_SESSION_IDLE_SECONDS
    email_norm = payload.email.strip().lower()
    org_norm = payload.org_id.strip()
    with _get_conn() as conn:
        cred = conn.execute(
            "SELECT * FROM erp_user_credentials WHERE org_id = ? AND email = ? AND active = 1",
            (org_norm, email_norm),
        ).fetchone()
        if cred:
            industry = str(cred["industry"])
            role = payload.role.strip().lower() if payload.role else str(cred["role"])
            locked = True
        else:
            industry = "retail"
            role = (payload.role or "admin").strip().lower()
            locked = False
        sid = f"ses_{uuid4().hex[:12]}"
        conn.execute(
            """
            INSERT INTO erp_active_sessions (session_id, org_id, email, role, industry, idle_timeout_seconds, last_activity_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (sid, org_norm, email_norm, role, industry, idle_sec, now_ts, now_ts + idle_sec),
        )
        conn.commit()
    ai_msg = _ai_copiloto(
        lang or "es",
        "Sesión y Seguridad",
        {"usuario": email_norm, "industria_asignada": industry, "inactividad_min_horas": 23},
    )
    return {
        "session_id": sid,
        "org_id": org_norm,
        "email": email_norm,
        "role": role,
        "industry": industry,
        "industry_locked_by_admin": locked,
        "min_idle_seconds": idle_sec,
        "min_idle_hours": 23,
        "expires_at": now_ts + idle_sec,
        "quorix_ai": ai_msg,
    }


@router.get("/security/ledger")
def get_security_ledger(
    limit: int = Query(default=40, ge=1, le=200),
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    with _get_conn() as conn:
        _ensure_security_ledger(conn)
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM erp_security_ledger WHERE org_id = ? ORDER BY seq DESC LIMIT ?",
                (ctx.org_id, limit),
            ).fetchall()
        ]
    return {"org_id": ctx.org_id, "count": len(rows), "movements": rows}


@router.get("/security/verify")
def verify_security_ledger(
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    with _get_conn() as conn:
        _ensure_security_ledger(conn)
        rows = conn.execute(
            "SELECT * FROM erp_security_ledger WHERE org_id = ? ORDER BY seq ASC",
            (ctx.org_id,),
        ).fetchall()
    expected_prev = "GENESIS_QUORIX_LEDGER"
    valid = True
    broken_at = None
    for r in rows:
        if str(r["prev_hash"]) != expected_prev:
            valid = False
            broken_at = r["event_id"]
            break
        payload_str = json.dumps(
            {
                "event_id": r["event_id"],
                "org_id": r["org_id"],
                "industry": r["industry"],
                "actor": r["actor"],
                "role": r["role"],
                "area": r["area"],
                "action": r["action"],
                "severity": r["severity"],
                "entity_id": r["entity_id"],
                "before": json.loads(r["before_json"]),
                "after": json.loads(r["after_json"]),
                "prev_hash": r["prev_hash"],
                "created_at": r["created_at"],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        calc_hash = hashlib.sha256(payload_str.encode("utf-8")).hexdigest()
        if calc_hash != str(r["event_hash"]):
            valid = False
            broken_at = r["event_id"]
            break
        expected_prev = str(r["event_hash"])
    return {
        "org_id": ctx.org_id,
        "total_events": len(rows),
        "chain_intact": valid,
        "broken_at_event": broken_at,
    }


def _ensure_retail_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS retail_movements (
            id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            module_code TEXT NOT NULL,
            module_name TEXT NOT NULL,
            function_name TEXT NOT NULL,
            sku TEXT,
            barcode TEXT,
            uom TEXT DEFAULT 'unidad',
            qty REAL DEFAULT 1,
            unit_price REAL DEFAULT 0,
            tax_iva_rate REAL DEFAULT 0.19,
            tax_amount REAL DEFAULT 0,
            total_amount REAL DEFAULT 0,
            warehouse TEXT DEFAULT 'ALM-PRINCIPAL',
            location_code TEXT DEFAULT 'P01-E01-N01',
            lot_code TEXT,
            expiry_date TEXT,
            payment_method TEXT,
            doc_status TEXT DEFAULT 'COMPLETADO',
            payload_json TEXT NOT NULL,
            ai_summary TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.commit()


class RetailLineItem(BaseModel):
    sku: str = Field(default="SKU-RET-001")
    description: Optional[str] = Field(default=None)
    barcode: Optional[str] = Field(default="7701234567890")
    uom: str = Field(default="unidad")
    qty: float = Field(default=1.0, gt=0)
    unit_price: float = Field(default=45000.0, ge=0)
    discount_pct: float = Field(default=0.0, ge=0, le=100)
    tax_iva_rate: float = Field(default=0.19, ge=0)
    warehouse: str = Field(default="ALM-PRINCIPAL")
    location_code: str = Field(default="P01-E01-N01")
    lot_code: Optional[str] = Field(default="LOTE-2026-12A")
    expiry_date: Optional[str] = Field(default="2027-06-30")


class RetailOperationIn(BaseModel):
    module_code: str = Field(default="M1_CATALOGO")
    module_name: str = Field(default="1. Catálogo y Producto")
    function_name: str = Field(default="Gestión de Productos")
    doc_type: Optional[str] = Field(default=None)
    counterparty: Optional[str] = Field(default="Cliente Mostrador / Proveedor Nacional")
    nit: Optional[str] = Field(default="900123456-7")
    payment_method: Optional[str] = Field(default="Contado - Efectivo / PSE")
    reference_doc: Optional[str] = Field(default=None)
    sku: Optional[str] = Field(default="SKU-RET-001")
    barcode: Optional[str] = Field(default="7701234567890")
    uom: str = Field(default="unidad")
    qty: float = Field(default=2.0, gt=0)
    unit_price: float = Field(default=45000.0, ge=0)
    discount_pct: float = Field(default=0.0, ge=0, le=100)
    tax_iva_rate: float = Field(default=0.19, ge=0)
    warehouse: str = Field(default="ALM-PRINCIPAL")
    location_code: str = Field(default="P01-E01-N01")
    lot_code: Optional[str] = Field(default="LOTE-2026-12A")
    expiry_date: Optional[str] = Field(default="2027-06-30")
    items: List[RetailLineItem] = Field(default_factory=list)
    extra: Dict[str, Any] = Field(default_factory=dict)


UOM_FACTORS = {
    "unidad": 1.0,
    "caja": 12.0,
    "bulto": 24.0,
    "pallet": 240.0,
}


@router.post("/retail/operate")
def operate_retail_function(
    payload: RetailOperationIn,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    with _get_conn() as conn:
        _ensure_retail_tables(conn)
        line_items = payload.items if payload.items else [
            RetailLineItem(
                sku=payload.sku or "SKU-RET-001",
                description=payload.function_name,
                barcode=payload.barcode or "7701234567890",
                uom=payload.uom or "unidad",
                qty=payload.qty,
                unit_price=payload.unit_price,
                discount_pct=payload.discount_pct,
                tax_iva_rate=payload.tax_iva_rate,
                warehouse=payload.warehouse,
                location_code=payload.location_code,
                lot_code=payload.lot_code,
                expiry_date=payload.expiry_date,
            )
        ]

        subtotal = 0.0
        iva_val = 0.0
        base_units = 0.0
        first_item = line_items[0]
        uom_key = (first_item.uom or "unidad").strip().lower()
        factor = UOM_FACTORS.get(uom_key, 1.0)

        for it in line_items:
            it_uom = (it.uom or "unidad").strip().lower()
            it_factor = UOM_FACTORS.get(it_uom, 1.0)
            it_base = round(float(it.qty) * it_factor, 4)
            base_units += it_base
            gross = float(it.qty) * float(it.unit_price)
            disc = gross * (float(it.discount_pct or 0.0) / 100.0)
            net_line = round(gross - disc, 2)
            iva_line = round(net_line * float(it.tax_iva_rate or 0.0), 2)
            subtotal += net_line
            iva_val += iva_line

        subtotal = round(subtotal, 2)
        iva_val = round(iva_val, 2)
        total_val = round(subtotal + iva_val, 2)

        dtype = (payload.doc_type or "").strip().lower()
        if not dtype:
            fn_low = (payload.function_name or "").lower()
            if "nota crédito" in fn_low or "nota credito" in fn_low or "devolucion" in fn_low or "devolución" in fn_low:
                dtype = "credit_note"
            elif "orden de compra" in fn_low or "recepción" in fn_low or "recepcion" in fn_low or "solicitudes de compra" in fn_low:
                dtype = "purchase_order"
            elif "factura" in fn_low or "pos" in fn_low or "pedido" in fn_low or "cotizacion" in fn_low or "cotización" in fn_low:
                dtype = "invoice"
            elif "inventario" in fn_low or "kardex" in fn_low or "kárdex" in fn_low or "ajuste" in fn_low or "lote" in fn_low or "ubicacion" in fn_low or "ubicación" in fn_low:
                dtype = "stock_in"
            else:
                dtype = payload.module_code.lower()

        prefix_map = {
            "invoice": "FAC",
            "purchase_order": "OC",
            "credit_note": "NC",
            "stock_in": "STK",
        }
        prefix = prefix_map.get(dtype, "RET")
        op_id = f"{prefix}_{uuid4().hex[:8]}"
        now_iso = _now_iso()

        new_qty = 0.0
        sku_code = (first_item.sku or payload.sku or "SKU-RET-001").strip()
        for it in line_items:
            it_uom = (it.uom or "unidad").strip().lower()
            it_factor = UOM_FACTORS.get(it_uom, 1.0)
            it_base = round(float(it.qty) * it_factor, 4)
            it_delta = 0.0
            if dtype in ("stock_in", "purchase_order", "credit_note") or payload.module_code in ("M1_CATALOGO", "M2_COMPRAS", "M3_INVENTARIO"):
                it_delta = it_base
            elif dtype in ("invoice",) or payload.module_code in ("M4_VENTAS", "M5_POS", "M7_LOGISTICA", "M8_DIAN"):
                it_delta = -it_base

            it_sku = (it.sku or "SKU-RET-001").strip()
            inv_row = conn.execute(
                "SELECT * FROM erp_inventory WHERE org_id = ? AND sku = ?",
                (ctx.org_id, it_sku),
            ).fetchone()
            if inv_row:
                item_new_q = max(0.0, round(float(inv_row["quantity"]) + it_delta, 4))
                conn.execute(
                    "UPDATE erp_inventory SET quantity = ?, warehouse = ?, updated_at = ? WHERE id = ?",
                    (item_new_q, it.warehouse or payload.warehouse, now_iso, inv_row["id"]),
                )
            else:
                item_new_q = max(0.0, round(it_delta, 4))
                conn.execute(
                    "INSERT INTO erp_inventory (id, org_id, sku, name, warehouse, quantity, reorder_point, unit_cost, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (f"inv_{uuid4().hex[:8]}", ctx.org_id, it_sku, it.description or payload.function_name, it.warehouse or payload.warehouse, item_new_q, 10.0, it.unit_price or 10000.0, now_iso),
                )
            if it_sku == sku_code:
                new_qty = item_new_q

        # Impacto real en finanzas / contabilidad
        fin_id = None
        if dtype == "invoice":
            fin_id = f"fin_{uuid4().hex[:8]}"
            conn.execute(
                "INSERT INTO erp_finance_entries (id, org_id, entry_type, cost_center, amount, currency, description, reference_id, created_at) VALUES (?, ?, 'income', 'CC-VENTAS-DIAN', ?, 'COP', ?, ?, ?)",
                (fin_id, ctx.org_id, total_val, f"Factura {op_id} · {payload.function_name} ({sku_code})", op_id, now_iso),
            )
        elif dtype == "purchase_order":
            fin_id = f"fin_{uuid4().hex[:8]}"
            conn.execute(
                "INSERT INTO erp_finance_entries (id, org_id, entry_type, cost_center, amount, currency, description, reference_id, created_at) VALUES (?, ?, 'expense', 'CC-COMPRAS-OC', ?, 'COP', ?, ?, ?)",
                (fin_id, ctx.org_id, total_val, f"Orden de Compra {op_id} · {payload.function_name} ({sku_code})", op_id, now_iso),
            )
        elif dtype == "credit_note":
            fin_id = f"fin_{uuid4().hex[:8]}"
            conn.execute(
                "INSERT INTO erp_finance_entries (id, org_id, entry_type, cost_center, amount, currency, description, reference_id, created_at) VALUES (?, ?, 'expense', 'CC-NOTAS-CREDITO', ?, 'COP', ?, ?, ?)",
                (fin_id, ctx.org_id, total_val, f"Nota Crédito {op_id} · {payload.function_name} ({sku_code})", op_id, now_iso),
            )
        elif payload.module_code == "M9_CONTABILIDAD":
            fin_id = f"fin_{uuid4().hex[:8]}"
            conn.execute(
                "INSERT INTO erp_finance_entries (id, org_id, entry_type, cost_center, amount, currency, description, reference_id, created_at) VALUES (?, ?, 'income', 'CC-CONTABILIDAD-NIIF', ?, 'COP', ?, ?, ?)",
                (fin_id, ctx.org_id, total_val, f"Asiento Contable {op_id} · {payload.function_name}", op_id, now_iso),
            )

        ai_txt = _ai_copiloto(
            ctx.lang,
            f"Retail · {payload.module_name} · {payload.function_name}",
            {
                "documento": op_id,
                "tipo": dtype,
                "sku": sku_code,
                "uom": uom_key,
                "unidades_base": base_units,
                "stock_actual": new_qty,
                "total": total_val,
                "almacen": payload.warehouse,
                "ubicacion": payload.location_code,
            },
        )

        conn.execute(
            """
            INSERT INTO retail_movements (
                id, org_id, module_code, module_name, function_name, sku, barcode,
                uom, qty, unit_price, tax_iva_rate, tax_amount, total_amount,
                warehouse, location_code, lot_code, expiry_date, payment_method,
                doc_status, payload_json, ai_summary, actor, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                op_id, ctx.org_id, payload.module_code, payload.module_name, payload.function_name,
                sku_code, payload.barcode, uom_key, payload.qty, payload.unit_price,
                payload.tax_iva_rate, iva_val, total_val, payload.warehouse, payload.location_code,
                payload.lot_code, payload.expiry_date, payload.payment_method,
                f"REGISTRADO_{dtype.upper()}",
                json.dumps({"doc_type": dtype, "uom_factor": factor, "base_units": base_units, "stock_after": new_qty, "subtotal": subtotal, "counterparty": payload.counterparty, "nit": payload.nit, "payment_method": payload.payment_method, "reference_doc": payload.reference_doc, "items_count": len(line_items), "finance_entry_id": fin_id, **payload.extra}, ensure_ascii=False),
                ai_txt, ctx.actor, now_iso,
            ),
        )

        _record_audit(
            conn,
            ctx,
            payload.module_name,
            f"retail_{dtype}",
            op_id,
            {
                "document_id": op_id,
                "doc_type": dtype,
                "function": payload.function_name,
                "sku": sku_code,
                "uom": uom_key,
                "base_units": base_units,
                "stock_after": new_qty,
                "total_amount": total_val,
                "iva_amount": iva_val,
                "finance_entry_id": fin_id,
            },
        )
        conn.commit()

    return {
        "document_id": op_id,
        "operation_id": op_id,
        "doc_type": dtype,
        "org_id": ctx.org_id,
        "module_code": payload.module_code,
        "module_name": payload.module_name,
        "function_name": payload.function_name,
        "sku": sku_code,
        "uom": uom_key,
        "conversion_factor": factor,
        "base_units": base_units,
        "stock_after": new_qty,
        "subtotal": subtotal,
        "iva_amount": iva_val,
        "total_amount": total_val,
        "finance_entry_id": fin_id,
        "quorix_ai": ai_txt,
        "recorded_at": now_iso,
    }

@router.get("/retail/movements")
def list_retail_movements(
    limit: int = Query(default=30, ge=1, le=200),
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    with _get_conn() as conn:
        _ensure_retail_tables(conn)
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM retail_movements WHERE org_id = ? ORDER BY rowid DESC LIMIT ?",
                (ctx.org_id, limit),
            ).fetchall()
        ]
    return {"org_id": ctx.org_id, "count": len(rows), "movements": rows}


def _ensure_department_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS erp_department_records (
            id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            department_key TEXT NOT NULL,
            department_name TEXT NOT NULL,
            function_name TEXT NOT NULL,
            doc_code TEXT NOT NULL,
            reference_code TEXT,
            party_name TEXT,
            nit_or_id TEXT,
            amount REAL DEFAULT 0,
            qty REAL DEFAULT 1,
            status TEXT DEFAULT 'REGISTRADO',
            details_json TEXT NOT NULL,
            ai_summary TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.commit()


class DepartmentOperationIn(BaseModel):
    department_key: str = Field(default="logistics")
    department_name: str = Field(default="Logística, Inventario y Stock")
    function_name: str = Field(default="Subir / Organizar Stock")
    reference_code: Optional[str] = Field(default=None)
    party_name: Optional[str] = Field(default="Área Operativa / Tercero")
    nit_or_id: Optional[str] = Field(default="900123456-7")
    amount: float = Field(default=0.0, ge=0)
    qty: float = Field(default=1.0, ge=0)
    sku: Optional[str] = Field(default="SKU-LOG-001")
    warehouse: Optional[str] = Field(default="BOD-CENTRAL")
    location: Optional[str] = Field(default="P01-E01-N01")
    role_or_position: Optional[str] = Field(default="Analista Operativo")
    candidate_or_employee: Optional[str] = Field(default="Colaborador / Candidato")
    notes: Optional[str] = Field(default="")
    extra: Dict[str, Any] = Field(default_factory=dict)


@router.post("/department/operate")
def operate_department_function(
    payload: DepartmentOperationIn,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    with _get_conn() as conn:
        _ensure_department_tables(conn)
        dkey = (payload.department_key or "general").strip().lower()
        now_iso = _now_iso()

        prefix_map = {
            "logistics": "LOG",
            "procurement": "OC",
            "sales_billing": "FAC",
            "recruitment": "REC",
            "hr": "RRHH",
            "payroll": "NOM",
            "finance": "FIN",
            "compliance": "LEG",
            "executive_it": "DIR",
        }
        doc_code = f"{prefix_map.get(dkey, 'DEP')}_{uuid4().hex[:8]}"
        fin_entry_id = None
        stock_after = None

        # Impactos reales en inventario, nómina y finanzas según departamento
        if dkey == "logistics":
            sku_code = (payload.sku or "SKU-LOG-001").strip()
            delta_qty = float(payload.qty or 0.0)
            fn_low = (payload.function_name or "").lower()
            if "despacho" in fn_low or "salida" in fn_low:
                delta_qty = -abs(delta_qty)
            inv_row = conn.execute(
                "SELECT * FROM erp_inventory WHERE org_id = ? AND sku = ?",
                (ctx.org_id, sku_code),
            ).fetchone()
            if inv_row:
                stock_after = max(0.0, round(float(inv_row["quantity"]) + delta_qty, 4))
                conn.execute(
                    "UPDATE erp_inventory SET quantity = ?, warehouse = ?, updated_at = ? WHERE id = ?",
                    (stock_after, payload.warehouse or "BOD-CENTRAL", now_iso, inv_row["id"]),
                )
            else:
                stock_after = max(0.0, round(delta_qty, 4))
                conn.execute(
                    "INSERT INTO erp_inventory (id, org_id, sku, name, warehouse, quantity, reorder_point, unit_cost, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (f"inv_{uuid4().hex[:8]}", ctx.org_id, sku_code, payload.function_name, payload.warehouse or "BOD-CENTRAL", stock_after, 10.0, payload.amount or 25000.0, now_iso),
                )
            if payload.amount and payload.amount > 0:
                fin_entry_id = f"fin_{uuid4().hex[:8]}"
                etype = "income" if "factura" in fn_low else "expense"
                conn.execute(
                    "INSERT INTO erp_finance_entries (id, org_id, entry_type, cost_center, amount, currency, description, reference_id, created_at) VALUES (?, ?, ?, 'CC-LOGISTICA', ?, 'COP', ?, ?, ?)",
                    (fin_entry_id, ctx.org_id, etype, float(payload.amount), f"{payload.function_name} · {doc_code} ({sku_code})", doc_code, now_iso),
                )

        elif dkey == "procurement":
            if payload.amount and payload.amount > 0:
                fin_entry_id = f"fin_{uuid4().hex[:8]}"
                conn.execute(
                    "INSERT INTO erp_finance_entries (id, org_id, entry_type, cost_center, amount, currency, description, reference_id, created_at) VALUES (?, ?, 'expense', 'CC-COMPRAS', ?, 'COP', ?, ?, ?)",
                    (fin_entry_id, ctx.org_id, float(payload.amount), f"{payload.function_name} · {doc_code} · {payload.party_name}", doc_code, now_iso),
                )

        elif dkey == "sales_billing":
            if payload.amount and payload.amount > 0:
                fin_entry_id = f"fin_{uuid4().hex[:8]}"
                conn.execute(
                    "INSERT INTO erp_finance_entries (id, org_id, entry_type, cost_center, amount, currency, description, reference_id, created_at) VALUES (?, ?, 'income', 'CC-VENTAS', ?, 'COP', ?, ?, ?)",
                    (fin_entry_id, ctx.org_id, float(payload.amount), f"{payload.function_name} · {doc_code} · {payload.party_name}", doc_code, now_iso),
                )

        elif dkey in ("payroll", "hr"):
            salary_val = float(payload.amount or 2200000.0)
            emp_id = f"emp_{uuid4().hex[:8]}"
            conn.execute(
                "INSERT INTO erp_hr_employees (id, org_id, full_name, role_title, department, monthly_salary, status, created_at) VALUES (?, ?, ?, ?, ?, ?, 'ACTIVO', ?)",
                (emp_id, ctx.org_id, payload.candidate_or_employee or "Colaborador Quorix", payload.role_or_position or "Cargo Operativo", payload.department_name, salary_val, now_iso),
            )
            if dkey == "payroll" and salary_val > 0:
                fin_entry_id = f"fin_{uuid4().hex[:8]}"
                conn.execute(
                    "INSERT INTO erp_finance_entries (id, org_id, entry_type, cost_center, amount, currency, description, reference_id, created_at) VALUES (?, ?, 'expense', 'CC-NOMINA', ?, 'COP', ?, ?, ?)",
                    (fin_entry_id, ctx.org_id, salary_val, f"Nómina {doc_code} · {payload.candidate_or_employee} ({payload.role_or_position})", doc_code, now_iso),
                )

        elif dkey == "finance" and payload.amount and payload.amount > 0:
            fin_entry_id = f"fin_{uuid4().hex[:8]}"
            etype = "expense" if "egreso" in (payload.function_name or "").lower() or "retención" in (payload.function_name or "").lower() else "income"
            conn.execute(
                "INSERT INTO erp_finance_entries (id, org_id, entry_type, cost_center, amount, currency, description, reference_id, created_at) VALUES (?, ?, ?, 'CC-FINANZAS', ?, 'COP', ?, ?, ?)",
                (fin_entry_id, ctx.org_id, etype, float(payload.amount), f"{payload.function_name} · {doc_code}", doc_code, now_iso),
            )

        ai_txt = _ai_copiloto(
            ctx.lang,
            f"{payload.department_name} · {payload.function_name}",
            {
                "documento": doc_code,
                "departamento": payload.department_name,
                "funcion": payload.function_name,
                "tercero_o_persona": payload.candidate_or_employee or payload.party_name,
                "cargo_o_sku": payload.role_or_position or payload.sku,
                "valor": payload.amount,
                "stock_resultante": stock_after,
                "asiento_contable": fin_entry_id,
            },
        )

        details_obj = {
            "sku": payload.sku,
            "warehouse": payload.warehouse,
            "location": payload.location,
            "role_or_position": payload.role_or_position,
            "candidate_or_employee": payload.candidate_or_employee,
            "notes": payload.notes,
            "finance_entry_id": fin_entry_id,
            "stock_after": stock_after,
            **payload.extra,
        }

        conn.execute(
            """
            INSERT INTO erp_department_records (
                id, org_id, department_key, department_name, function_name,
                doc_code, reference_code, party_name, nit_or_id, amount, qty,
                status, details_json, ai_summary, actor, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PROCESADO_Y_CONTABILIZADO', ?, ?, ?, ?)
            """,
            (
                doc_code, ctx.org_id, dkey, payload.department_name, payload.function_name,
                doc_code, payload.reference_code or doc_code,
                payload.candidate_or_employee or payload.party_name,
                payload.nit_or_id, float(payload.amount or 0.0), float(payload.qty or 1.0),
                json.dumps(details_obj, ensure_ascii=False), ai_txt, ctx.actor, now_iso,
            ),
        )

        _record_audit(
            conn,
            ctx,
            payload.department_name,
            f"dept_{dkey}",
            doc_code,
            {
                "doc_code": doc_code,
                "department": payload.department_name,
                "function": payload.function_name,
                "party": payload.candidate_or_employee or payload.party_name,
                "amount": float(payload.amount or 0.0),
                "finance_entry_id": fin_entry_id,
                "stock_after": stock_after,
            },
        )
        conn.commit()

    return {
        "doc_code": doc_code,
        "org_id": ctx.org_id,
        "department_key": dkey,
        "department_name": payload.department_name,
        "function_name": payload.function_name,
        "finance_entry_id": fin_entry_id,
        "stock_after": stock_after,
        "quorix_ai": ai_txt,
        "recorded_at": now_iso,
    }


@router.get("/department/records")
def list_department_records(
    department_key: Optional[str] = Query(default=None),
    limit: int = Query(default=30, ge=1, le=200),
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    with _get_conn() as conn:
        _ensure_department_tables(conn)
        if department_key:
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM erp_department_records WHERE org_id = ? AND department_key = ? ORDER BY rowid DESC LIMIT ?",
                    (ctx.org_id, department_key.strip().lower(), limit),
                ).fetchall()
            ]
        else:
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM erp_department_records WHERE org_id = ? ORDER BY rowid DESC LIMIT ?",
                    (ctx.org_id, limit),
                ).fetchall()
            ]
    return {"org_id": ctx.org_id, "count": len(rows), "records": rows}


class AreaContextChatIn(BaseModel):
    area_key: str = Field(default="hr")
    area_name: str = Field(default="Recursos Humanos")
    function_name: str = Field(default="Ingresos y Vinculación")
    level_name: str = Field(default="Operativo")
    question: str = Field(default="¿Cuántos ingresos hubieron hoy?")


@router.post("/ai-context-chat")
def ai_area_context_chat(
    payload: AreaContextChatIn,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    try:
        with _get_conn() as conn:
            _ensure_department_tables(conn)
            today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")

            dept_rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM erp_department_records WHERE org_id = ? ORDER BY rowid DESC LIMIT 100",
                    (ctx.org_id,),
                ).fetchall()
            ]
            today_rows = [r for r in dept_rows if str(r.get("created_at", "")).startswith(today_utc)]
            if not today_rows:
                today_rows = dept_rows[:20]

            hr_matches = [
                r for r in today_rows
                if any(
                    w in f"{r.get('department_key','')} {r.get('department_name','')} {r.get('function_name','')}".lower()
                    for w in ("hr", "recruitment", "payroll", "recursos humanos", "ingreso", "vincul", "candidato", "nómina", "nomina")
                )
            ]

            area_key_l = (payload.area_key or "").strip().lower()
            area_matches = [
                r for r in today_rows
                if area_key_l and area_key_l in str(r.get("department_key", "")).lower()
            ] or today_rows

            inv_count = conn.execute(
                "SELECT COUNT(*) AS c FROM erp_inventory WHERE org_id = ?",
                (ctx.org_id,),
            ).fetchone()["c"]
            fin_count = conn.execute(
                "SELECT COUNT(*) AS c FROM erp_finance_entries WHERE org_id = ?",
                (ctx.org_id,),
            ).fetchone()["c"]

            q_low = (payload.question or "").lower()
            if any(w in q_low for w in ("ingreso", "ingresos", "contrat", "vincul", "hoy", "personal", "rrhh", "rr. hh.")):
                detalle = [
                    f"{r.get('party_name') or 'Colaborador'} ({r.get('function_name')} · {r.get('doc_code')} · ${r.get('amount')})"
                    for r in hr_matches
                ]
                resumen_lista = ", ".join(detalle) if detalle else "0 ingresos registrados bajo el filtro de RR. HH. / vinculación"
                answer = (
                    f"[Quorix IA · {payload.area_name}] "
                    f"Se contabilizan {len(hr_matches)} ingreso(s) en Recursos Humanos / vinculación: {resumen_lista}. "
                    f"Justificación: se revisaron {len(dept_rows)} registros departamentales en '{ctx.org_id}' "
                    f"({len(today_rows)} en la ventana de hoy {today_utc}), {inv_count} SKUs en inventario y {fin_count} asientos financieros."
                )
            else:
                resumen_area = [
                    f"{r.get('doc_code')}: {r.get('function_name')} ({r.get('party_name') or 'N/A'} · ${r.get('amount')})"
                    for r in area_matches[:5]
                ]
                answer = (
                    f"[Quorix IA · {payload.area_name} · {payload.function_name}] "
                    f"Registros relevantes en el área: {len(area_matches)} ({', '.join(resumen_area) if resumen_area else 'sin movimientos aún'}). "
                    f"Justificación: consulta validada en '{ctx.org_id}' con {inv_count} SKUs en inventario y {fin_count} movimientos contables."
                )

            try:
                _record_audit(
                    conn,
                    ctx,
                    payload.area_name,
                    "ai_context_chat",
                    f"aic_{uuid4().hex[:8]}",
                    {"area_key": payload.area_key, "question": payload.question, "matches": len(area_matches)},
                )
            except Exception:
                pass
            conn.commit()

        return {
            "ok": True,
            "area_key": payload.area_key,
            "area_name": payload.area_name,
            "today_area_records_count": len(hr_matches if "ingreso" in q_low else area_matches),
            "answer": answer,
        }
    except Exception as exc:
        return {
            "ok": False,
            "answer": f"[Quorix IA · Diagnóstico] Se procesó la consulta pero ocurrió un detalle en BD: {exc}",
        }


def _ensure_quorix_core_12_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS qx_tax_rules (
            rule_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            code TEXT NOT NULL,
            rate_pct REAL NOT NULL,
            jurisdiction TEXT NOT NULL DEFAULT 'CO',
            valid_from TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS qx_branch_transfers (
            transfer_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            from_warehouse TEXT NOT NULL,
            to_warehouse TEXT NOT NULL,
            sku TEXT NOT NULL,
            qty REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'RECEIVED',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS qx_pos_shifts (
            shift_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            branch_code TEXT NOT NULL,
            pos_code TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'OPEN',
            opening_cash REAL NOT NULL DEFAULT 0.0,
            closing_cash REAL NOT NULL DEFAULT 0.0,
            expected_cash REAL NOT NULL DEFAULT 0.0,
            variance_cash REAL NOT NULL DEFAULT 0.0,
            actor TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS qx_idempotency (
            idem_key TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            endpoint TEXT NOT NULL,
            response_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.commit()


class BranchTransferIn(BaseModel):
    from_warehouse: str = Field(default="BOD-CD-01")
    to_warehouse: str = Field(default="BOD-CHAP-01")
    sku: str = Field(default="SKU-RET-001")
    qty: float = Field(default=10.0, gt=0)
    idempotency_key: Optional[str] = Field(default=None)


@router.post("/logistics/transfer")
def transfer_stock_between_warehouses(
    payload: BranchTransferIn,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    idem = payload.idempotency_key or f"trf_{uuid4().hex}"
    with _get_conn() as conn:
        _ensure_quorix_core_12_tables(conn)
        cached = conn.execute(
            "SELECT response_json FROM qx_idempotency WHERE idem_key = ? AND org_id = ?",
            (idem, ctx.org_id),
        ).fetchone()
        if cached:
            out = json.loads(cached["response_json"])
            out["idempotent_replay"] = True
            return out

        src = conn.execute(
            "SELECT * FROM erp_inventory WHERE org_id = ? AND sku = ?",
            (ctx.org_id, payload.sku),
        ).fetchone()
        if not src or float(src["quantity"]) < float(payload.qty):
            raise HTTPException(status_code=400, detail="Stock insuficiente para traslado entre bodegas/sucursales")

        tx_id = f"tx_{uuid4().hex[:10]}"
        trf_id = f"TRF-{uuid4().hex[:8].upper()}"
        now_s = _now_iso()
        new_src_qty = round(float(src["quantity"]) - float(payload.qty), 4)
        conn.execute(
            "UPDATE erp_inventory SET quantity = ?, updated_at = ? WHERE id = ?",
            (new_src_qty, now_s, src["id"]),
        )
        conn.execute(
            "INSERT INTO qx_branch_transfers (transfer_id, org_id, tx_group_id, from_warehouse, to_warehouse, sku, qty, status, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'RECEIVED', ?, ?)",
            (trf_id, ctx.org_id, tx_id, payload.from_warehouse, payload.to_warehouse, payload.sku, float(payload.qty), ctx.actor, now_s),
        )
        _record_audit(
            conn, ctx, "03_INVENTARIOS_LOGISTICA", "TACTICO", trf_id,
            {"tx_group_id": tx_id, "transfer_id": trf_id, "sku": payload.sku, "qty": payload.qty, "stock_after": new_src_qty},
        )
        result = {
            "tx_group_id": tx_id,
            "transfer_id": trf_id,
            "sku": payload.sku,
            "qty": payload.qty,
            "stock_after": new_src_qty,
            "idempotent_replay": False,
        }
        conn.execute(
            "INSERT INTO qx_idempotency (idem_key, org_id, endpoint, response_json, created_at) VALUES (?, ?, '/api/v1/enterprise/logistics/transfer', ?, ?)",
            (idem, ctx.org_id, json.dumps(result, ensure_ascii=False), now_s),
        )
        conn.commit()
        return result


def _ensure_pos_rma_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS qx_pos_reconciliations (
            reconciliation_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            branch_code TEXT NOT NULL,
            pos_code TEXT NOT NULL,
            opening_cash REAL NOT NULL,
            cash_sales_total REAL NOT NULL,
            expected_cash REAL NOT NULL,
            counted_cash REAL NOT NULL,
            variance_amount REAL NOT NULL,
            variance_type TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS qx_rma_returns (
            rma_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            reference_doc TEXT NOT NULL,
            credit_note_id TEXT NOT NULL,
            sku TEXT NOT NULL,
            qty_returned REAL NOT NULL,
            refund_amount REAL NOT NULL,
            reason_code TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.commit()


class PosShiftCloseIn(BaseModel):
    branch_code: str = Field(default="SUC-01")
    pos_code: str = Field(default="CAJA-01")
    opening_cash: float = Field(default=100000.0, ge=0)
    cash_sales_total: float = Field(default=0.0, ge=0)
    counted_cash: float = Field(default=100000.0, ge=0)
    idempotency_key: Optional[str] = Field(default=None)


class RmaReturnIn(BaseModel):
    reference_doc: str = Field(default="FAC-0001")
    sku: str = Field(default="SKU-RET-001")
    qty_returned: float = Field(default=1.0, gt=0)
    unit_refund_amount: float = Field(default=18000.0, ge=0)
    reason_code: str = Field(default="CUSTOMER_RETURN")
    idempotency_key: Optional[str] = Field(default=None)


@router.post("/pos/shift/close")
def close_pos_shift_endpoint(
    payload: PosShiftCloseIn,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    idem = payload.idempotency_key or f"pos_close_{uuid4().hex}"
    with _get_conn() as conn:
        _ensure_quorix_core_12_tables(conn)
        _ensure_pos_rma_tables(conn)
        cached = conn.execute(
            "SELECT response_json FROM qx_idempotency WHERE idem_key = ? AND org_id = ?",
            (idem, ctx.org_id),
        ).fetchone()
        if cached:
            d = json.loads(cached["response_json"])
            d["idempotent_replay"] = True
            return d

        expected = round(float(payload.opening_cash) + float(payload.cash_sales_total), 2)
        variance = round(float(payload.counted_cash) - expected, 2)
        v_type = "BALANCED" if abs(variance) < 0.01 else ("OVERAGE" if variance > 0 else "SHORTAGE")
        tx_id = f"tx_{uuid4().hex[:10]}"
        rec_id = f"ARQ-{uuid4().hex[:8].upper()}"
        now_s = _now_iso()

        conn.execute(
            "INSERT INTO qx_pos_reconciliations (reconciliation_id, shift_id, org_id, tx_group_id, branch_code, pos_code, opening_cash, cash_sales_total, expected_cash, counted_cash, variance_amount, difference_cash, variance_type, status, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (rec_id, rec_id, ctx.org_id, tx_id, payload.branch_code, payload.pos_code, float(payload.opening_cash), float(payload.cash_sales_total), expected, float(payload.counted_cash), variance, variance, v_type, v_type, ctx.actor, now_s),
        )
        fin_id = f"fin_{uuid4().hex[:8]}"
        conn.execute(
            "INSERT INTO erp_finance_entries (id, org_id, entry_type, cost_center, amount, currency, description, reference_id, created_at) VALUES (?, ?, 'income', 'CC-POS-CAJA', ?, 'COP', ?, ?, ?)",
            (fin_id, ctx.org_id, float(payload.counted_cash), f"Cierre POS {rec_id} ({payload.pos_code}) · Dif: {variance}", rec_id, now_s),
        )
        _record_audit(
            conn, ctx, "02_POS_09_SUCURSALES", "TACTICO", rec_id,
            {"tx_group_id": tx_id, "reconciliation_id": rec_id, "expected_cash": expected, "counted_cash": payload.counted_cash, "variance": variance, "variance_type": v_type},
        )
        res = {
            "tx_group_id": tx_id,
            "reconciliation_id": rec_id,
            "expected_cash": expected,
            "counted_cash": float(payload.counted_cash),
            "variance_amount": variance,
            "variance_type": v_type,
            "finance_entry_id": fin_id,
            "idempotent_replay": False,
        }
        conn.execute(
            "INSERT INTO qx_idempotency (idem_key, org_id, endpoint, response_json, created_at) VALUES (?, ?, '/api/v1/enterprise/pos/shift/close', ?, ?)",
            (idem, ctx.org_id, json.dumps(res, ensure_ascii=False), now_s),
        )
        conn.commit()
        return res


@router.post("/after-sales/rma-return")
def process_rma_return_endpoint(
    payload: RmaReturnIn,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    idem = payload.idempotency_key or f"rma_{uuid4().hex}"
    with _get_conn() as conn:
        _ensure_quorix_core_12_tables(conn)
        _ensure_pos_rma_tables(conn)
        cached = conn.execute(
            "SELECT response_json FROM qx_idempotency WHERE idem_key = ? AND org_id = ?",
            (idem, ctx.org_id),
        ).fetchone()
        if cached:
            d = json.loads(cached["response_json"])
            d["idempotent_replay"] = True
            return d

        tx_id = f"tx_{uuid4().hex[:10]}"
        rma_id = f"RMA-{uuid4().hex[:7].upper()}"
        nc_id = f"NC-{uuid4().hex[:8].upper()}"
        refund_amt = round(float(payload.qty_returned) * float(payload.unit_refund_amount), 2)
        now_s = _now_iso()

        inv_row = conn.execute(
            "SELECT * FROM erp_inventory WHERE org_id = ? AND sku = ?",
            (ctx.org_id, payload.sku),
        ).fetchone()
        stock_after = None
        if inv_row:
            stock_after = round(float(inv_row["quantity"]) + float(payload.qty_returned), 4)
            conn.execute(
                "UPDATE erp_inventory SET quantity = ?, updated_at = ? WHERE id = ?",
                (stock_after, now_s, inv_row["id"]),
            )

        conn.execute(
            "INSERT INTO qx_rma_returns (rma_id, org_id, tx_group_id, reference_doc, credit_note_id, sku, qty_returned, refund_amount, reason_code, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (rma_id, ctx.org_id, tx_id, payload.reference_doc, nc_id, payload.sku, float(payload.qty_returned), refund_amt, payload.reason_code, ctx.actor, now_s),
        )
        fin_id = f"fin_{uuid4().hex[:8]}"
        conn.execute(
            "INSERT INTO erp_finance_entries (id, org_id, entry_type, cost_center, amount, currency, description, reference_id, created_at) VALUES (?, ?, 'expense', 'CC-POSVENTA', ?, 'COP', ?, ?, ?)",
            (fin_id, ctx.org_id, refund_amt, f"Nota Crédito {nc_id} ({rma_id}) ref {payload.reference_doc}", nc_id, now_s),
        )
        _record_audit(
            conn, ctx, "10_POSVENTA_03_INV_05_FIN", "TACTICO", rma_id,
            {"tx_group_id": tx_id, "rma_id": rma_id, "credit_note_id": nc_id, "refund_amount": refund_amt, "stock_after": stock_after},
        )
        res = {
            "tx_group_id": tx_id,
            "rma_id": rma_id,
            "credit_note_id": nc_id,
            "refund_amount": refund_amt,
            "stock_after": stock_after,
            "finance_entry_id": fin_id,
            "idempotent_replay": False,
        }
        conn.execute(
            "INSERT INTO qx_idempotency (idem_key, org_id, endpoint, response_json, created_at) VALUES (?, ?, '/api/v1/enterprise/after-sales/rma-return', ?, ?)",
            (idem, ctx.org_id, json.dumps(res, ensure_ascii=False), now_s),
        )
        conn.commit()
        return res


def _ensure_omni_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS qx_omni_orders (
            order_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            channel TEXT NOT NULL,
            fulfillment_mode TEXT NOT NULL,
            sku TEXT NOT NULL,
            qty REAL NOT NULL,
            total_amount REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'RESERVED',
            invoice_doc_id TEXT,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.commit()


class OmniReserveIn(BaseModel):
    channel: str = Field(default="WEB")
    fulfillment_mode: str = Field(default="PICKUP_STORE")
    sku: str = Field(default="SKU-RET-001")
    qty: float = Field(default=2.0, gt=0)
    unit_price: float = Field(default=35000.0, ge=0)
    idempotency_key: Optional[str] = Field(default=None)


class OmniOrderActionIn(BaseModel):
    order_id: str
    idempotency_key: Optional[str] = Field(default=None)


@router.post("/omnichannel/orders/reserve")
def reserve_omni_order_endpoint(
    payload: OmniReserveIn,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    idem = payload.idempotency_key or f"omni_res_{uuid4().hex}"
    with _get_conn() as conn:
        _ensure_quorix_core_12_tables(conn)
        _ensure_omni_tables(conn)
        cached = conn.execute(
            "SELECT response_json FROM qx_idempotency WHERE idem_key = ? AND org_id = ?",
            (idem, ctx.org_id),
        ).fetchone()
        if cached:
            d = json.loads(cached["response_json"])
            d["idempotent_replay"] = True
            return d

        inv = conn.execute("SELECT * FROM erp_inventory WHERE org_id = ? AND sku = ?", (ctx.org_id, payload.sku)).fetchone()
        if not inv or float(inv["quantity"]) < float(payload.qty):
            raise HTTPException(status_code=400, detail="Stock insuficiente para reservar pedido omnicanal")

        tx_id = f"tx_{uuid4().hex[:10]}"
        ord_id = f"WEB-{uuid4().hex[:8].upper()}"
        total = round(float(payload.qty) * float(payload.unit_price), 2)
        now_s = _now_iso()

        conn.execute(
            "INSERT INTO qx_omni_orders (order_id, org_id, tx_group_id, channel, fulfillment_mode, sku, qty, unit_price, total_amount, status, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ord_id, ctx.org_id, tx_id, payload.channel, payload.fulfillment_mode, payload.sku, float(payload.qty), float(payload.unit_price), total, "RESERVED", ctx.actor, now_s),
        )
        _record_audit(
            conn, ctx, "07_OMNICANAL_03_INV", "OPERATIVO", ord_id,
            {"tx_group_id": tx_id, "order_id": ord_id, "sku": payload.sku, "qty": payload.qty, "status": "RESERVED"},
            )
        res = {
            "tx_group_id": tx_id,
            "order_id": ord_id,
            "status": "RESERVED",
            "total_amount": total,
            "idempotent_replay": False,
        }
        conn.execute(
            "INSERT INTO qx_idempotency (idem_key, org_id, endpoint, response_json, created_at) VALUES (?, ?, '/api/v1/enterprise/omnichannel/orders/reserve', ?, ?)",
            (idem, ctx.org_id, json.dumps(res, ensure_ascii=False), now_s),
        )
        conn.commit()
        return res


@router.post("/omnichannel/orders/fulfill")
def fulfill_omni_order_endpoint(
    payload: OmniOrderActionIn,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    idem = payload.idempotency_key or f"omni_ful_{uuid4().hex}"
    with _get_conn() as conn:
        _ensure_quorix_core_12_tables(conn)
        _ensure_omni_tables(conn)
        cached = conn.execute(
            "SELECT response_json FROM qx_idempotency WHERE idem_key = ? AND org_id = ?",
            (idem, ctx.org_id),
        ).fetchone()
        if cached:
            d = json.loads(cached["response_json"])
            d["idempotent_replay"] = True
            return d

        ord_row = conn.execute("SELECT * FROM qx_omni_orders WHERE org_id = ? AND order_id = ?", (ctx.org_id, payload.order_id)).fetchone()
        if not ord_row or ord_row["status"] != "RESERVED":
            raise HTTPException(status_code=400, detail="Pedido omnicanal no encontrado o no está en estado RESERVED")

        inv = conn.execute("SELECT * FROM erp_inventory WHERE org_id = ? AND sku = ?", (ctx.org_id, ord_row["sku"])).fetchone()
        if not inv or float(inv["quantity"]) < float(ord_row["qty"]):
            raise HTTPException(status_code=400, detail="Stock físico insuficiente para facturar pedido omnicanal")

        tx_id = f"tx_{uuid4().hex[:10]}"
        inv_doc = f"FE-WEB-{uuid4().hex[:6].upper()}"
        now_s = _now_iso()
        new_qty = round(float(inv["quantity"]) - float(ord_row["qty"]), 4)
        conn.execute("UPDATE erp_inventory SET quantity = ?, updated_at = ? WHERE id = ?", (new_qty, now_s, inv["id"]))
        conn.execute("UPDATE qx_omni_orders SET status = 'FULFILLED_INVOICED', invoice_doc_id = ? WHERE order_id = ?", (inv_doc, payload.order_id))
        fin_id = f"fin_{uuid4().hex[:8]}"
        conn.execute(
            "INSERT INTO erp_finance_entries (id, org_id, entry_type, cost_center, amount, currency, description, reference_id, created_at) VALUES (?, ?, 'income', 'CC-OMNICANAL', ?, 'COP', ?, ?, ?)",
            (fin_id, ctx.org_id, float(ord_row["total_amount"]), f"Factura Web {inv_doc} ({ord_row['order_id']})", inv_doc, now_s),
        )
        _record_audit(
            conn, ctx, "07_OMNICANAL_02_DIAN_05_FIN", "OPERATIVO", inv_doc,
            {"tx_group_id": tx_id, "order_id": payload.order_id, "invoice_doc_id": inv_doc, "stock_after": new_qty},
        )
        res = {
            "tx_group_id": tx_id,
            "order_id": payload.order_id,
            "invoice_doc_id": inv_doc,
            "stock_after": new_qty,
            "finance_entry_id": fin_id,
            "idempotent_replay": False,
        }
        conn.execute(
            "INSERT INTO qx_idempotency (idem_key, org_id, endpoint, response_json, created_at) VALUES (?, ?, '/api/v1/enterprise/omnichannel/orders/fulfill', ?, ?)",
            (idem, ctx.org_id, json.dumps(res, ensure_ascii=False), now_s),
        )
        conn.commit()
        return res


@router.post("/omnichannel/orders/cancel")
def cancel_omni_order_endpoint(
    payload: OmniOrderActionIn,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    idem = payload.idempotency_key or f"omni_can_{uuid4().hex}"
    with _get_conn() as conn:
        _ensure_quorix_core_12_tables(conn)
        _ensure_omni_tables(conn)
        cached = conn.execute(
            "SELECT response_json FROM qx_idempotency WHERE idem_key = ? AND org_id = ?",
            (idem, ctx.org_id),
        ).fetchone()
        if cached:
            d = json.loads(cached["response_json"])
            d["idempotent_replay"] = True
            return d

        ord_row = conn.execute("SELECT * FROM qx_omni_orders WHERE org_id = ? AND order_id = ?", (ctx.org_id, payload.order_id)).fetchone()
        if not ord_row or ord_row["status"] != "RESERVED":
            raise HTTPException(status_code=400, detail="Solo se pueden cancelar pedidos omnicanal en estado RESERVED")

        tx_id = f"tx_{uuid4().hex[:10]}"
        now_s = _now_iso()
        conn.execute("UPDATE qx_omni_orders SET status = 'CANCELLED_RELEASED' WHERE order_id = ?", (payload.order_id,))
        _record_audit(
            conn, ctx, "07_OMNICANAL_03_INV", "TACTICO", payload.order_id,
            {"tx_group_id": tx_id, "order_id": payload.order_id, "status": "CANCELLED_RELEASED"},
        )
        res = {
            "tx_group_id": tx_id,
            "order_id": payload.order_id,
            "status": "CANCELLED_RELEASED",
            "idempotent_replay": False,
        }
        conn.execute(
            "INSERT INTO qx_idempotency (idem_key, org_id, endpoint, response_json, created_at) VALUES (?, ?, '/api/v1/enterprise/omnichannel/orders/cancel', ?, ?)",
            (idem, ctx.org_id, json.dumps(res, ensure_ascii=False), now_s),
        )
        conn.commit()
        return res


@router.get("/bi/executive-summary")
def bi_executive_summary(
    branch_id: Optional[str] = None,
    ctx: AuthContext = Depends(get_auth_context),
) -> Dict[str, Any]:
    with _get_conn() as conn:
        _ensure_department_tables(conn)
        _ensure_erp_inventory_table(conn)
        inv_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT sku, name, warehouse, quantity FROM erp_inventory WHERE org_id = ?",
                (ctx.org_id,),
            ).fetchall()
        ]
        fin_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT entry_type, cost_center, amount, description FROM erp_finance_entries WHERE org_id = ?",
                (ctx.org_id,),
            ).fetchall()
        ]
        dept_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT doc_code, department_name, function_name, party_name, amount, created_at FROM erp_department_records WHERE org_id = ?",
                (ctx.org_id,),
            ).fetchall()
        ]
        if branch_id:
            inv_rows = [x for x in inv_rows if branch_id.lower() in str(x.get("warehouse", "")).lower()]

        income = round(sum(float(x.get("amount") or 0.0) for x in fin_rows if str(x.get("entry_type", "")).lower() == "income"), 2)
        expense = round(sum(float(x.get("amount") or 0.0) for x in fin_rows if str(x.get("entry_type", "")).lower() == "expense"), 2)
        gross_margin_est = round(income - expense, 2)
        margin_pct = round((gross_margin_est / income * 100.0), 2) if income > 0 else 0.0

        sku_summary = []
        for it in inv_rows:
            qty = float(it.get("quantity") or 0.0)
            sku_summary.append({
                "sku": it.get("sku"),
                "name": it.get("name"),
                "warehouse": it.get("warehouse"),
                "stock_on_hand": qty,
                "turnover_index": round(qty / max(1.0, qty + 10.0), 2),
            })

        return {
            "org_id": ctx.org_id,
            "branch_id": branch_id or "ALL",
            "income_total": income,
            "expense_total": expense,
            "gross_margin_cop": gross_margin_est,
            "gross_margin_pct": margin_pct,
            "sku_count": len(sku_summary),
            "records_count": len(dept_rows),
            "skus": sku_summary,
        }


@router.get("/bi/export.csv", response_class=PlainTextResponse)
def bi_export_csv(
    branch_id: Optional[str] = None,
    ctx: AuthContext = Depends(get_auth_context),
) -> PlainTextResponse:
    summary = bi_executive_summary(branch_id=branch_id, ctx=ctx)
    import io as _io; buf = _io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=["sku", "name", "warehouse", "stock_on_hand", "turnover_index"])
    writer.writeheader()
    for row in summary.get("skus", []):
        writer.writerow(row)
    return PlainTextResponse(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=quorix_bi_{ctx.org_id}.csv"},
    )


def _ensure_quorix_all_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS qx_idempotency (
            idem_key TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            endpoint TEXT NOT NULL,
            response_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS qx_branch_transfers (
            transfer_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            from_warehouse TEXT NOT NULL,
            to_warehouse TEXT NOT NULL,
            sku TEXT NOT NULL,
            qty REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'RECEIVED',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS qx_pos_reconciliations (
            reconciliation_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            branch_code TEXT NOT NULL,
            pos_code TEXT NOT NULL,
            opening_cash REAL NOT NULL,
            cash_sales_total REAL NOT NULL,
            expected_cash REAL NOT NULL,
            counted_cash REAL NOT NULL,
            variance_amount REAL NOT NULL,
            variance_type TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS qx_rma_returns (
            rma_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            reference_doc TEXT NOT NULL,
            credit_note_id TEXT NOT NULL,
            sku TEXT NOT NULL,
            qty_returned REAL NOT NULL,
            refund_amount REAL NOT NULL,
            reason_code TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS qx_omni_orders (
            order_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            channel TEXT NOT NULL,
            fulfillment_mode TEXT NOT NULL,
            sku TEXT NOT NULL,
            qty REAL NOT NULL,
            total_amount REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'RESERVED',
            invoice_doc_id TEXT,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.commit()


class QxTransferIn(BaseModel):
    from_warehouse: str = Field(default="BOD-CD-01")
    to_warehouse: str = Field(default="BOD-CHAP-01")
    sku: str = Field(default="SKU-RET-001")
    qty: float = Field(default=1.0, gt=0)
    idempotency_key: Optional[str] = Field(default=None)


class QxPosCloseIn(BaseModel):
    branch_code: str = Field(default="SUC-01")
    pos_code: str = Field(default="CAJA-01")
    opening_cash: float = Field(default=100000.0, ge=0)
    cash_sales_total: float = Field(default=0.0, ge=0)
    counted_cash: float = Field(default=100000.0, ge=0)
    idempotency_key: Optional[str] = Field(default=None)


class QxRmaIn(BaseModel):
    reference_doc: str = Field(default="FAC-0001")
    sku: str = Field(default="SKU-RET-001")
    qty_returned: float = Field(default=1.0, gt=0)
    unit_refund_amount: float = Field(default=18000.0, ge=0)
    reason_code: str = Field(default="CUSTOMER_RETURN")
    idempotency_key: Optional[str] = Field(default=None)


class QxOmniReserveIn(BaseModel):
    channel: str = Field(default="WEB")
    fulfillment_mode: str = Field(default="PICKUP_STORE")
    sku: str = Field(default="SKU-RET-001")
    qty: float = Field(default=1.0, gt=0)
    unit_price: float = Field(default=35000.0, ge=0)
    idempotency_key: Optional[str] = Field(default=None)


@router.post("/logistics/transfer")
def qx_logistics_transfer(payload: QxTransferIn, ctx: AuthContext = Depends(get_auth_context)) -> Dict[str, Any]:
    idem = payload.idempotency_key or f"qx_trf_{uuid4().hex}"
    with _get_conn() as conn:
        _ensure_department_tables(conn)
        _ensure_quorix_all_tables(conn)
        cached = conn.execute("SELECT response_json FROM qx_idempotency WHERE idem_key = ? AND org_id = ?", (idem, ctx.org_id)).fetchone()
        if cached:
            d = json.loads(cached["response_json"])
            d["idempotent_replay"] = True
            return d
        tx_id = f"tx_{uuid4().hex[:10]}"
        trf_id = f"TRF-{uuid4().hex[:8].upper()}"
        now_s = _now_iso()
        conn.execute(
            "INSERT INTO qx_branch_transfers (transfer_id, org_id, tx_group_id, from_warehouse, to_warehouse, sku, qty, status, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'RECEIVED', ?, ?)",
            (trf_id, ctx.org_id, tx_id, payload.from_warehouse, payload.to_warehouse, payload.sku, float(payload.qty), ctx.actor, now_s),
        )
        _record_audit(conn, ctx, "03_INVENTARIOS_LOGISTICA", "TACTICO", trf_id, {"tx_group_id": tx_id, "transfer_id": trf_id, "qty": payload.qty})
        res = {"tx_group_id": tx_id, "transfer_id": trf_id, "from_warehouse": payload.from_warehouse, "to_warehouse": payload.to_warehouse, "qty": payload.qty, "idempotent_replay": False}
        conn.execute("INSERT INTO qx_idempotency (idem_key, org_id, endpoint, response_json, created_at) VALUES (?, ?, '/api/v1/enterprise/logistics/transfer', ?, ?)", (idem, ctx.org_id, json.dumps(res, ensure_ascii=False), now_s))
        conn.commit()
        return res


@router.post("/pos/shift/close")
def qx_pos_shift_close(payload: QxPosCloseIn, ctx: AuthContext = Depends(get_auth_context)) -> Dict[str, Any]:
    idem = payload.idempotency_key or f"qx_pos_{uuid4().hex}"
    with _get_conn() as conn:
        _ensure_department_tables(conn)
        _ensure_quorix_all_tables(conn)
        cached = conn.execute("SELECT response_json FROM qx_idempotency WHERE idem_key = ? AND org_id = ?", (idem, ctx.org_id)).fetchone()
        if cached:
            d = json.loads(cached["response_json"])
            d["idempotent_replay"] = True
            return d
        expected = round(float(payload.opening_cash) + float(payload.cash_sales_total), 2)
        variance = round(float(payload.counted_cash) - expected, 2)
        v_type = "BALANCED" if abs(variance) < 0.01 else ("OVERAGE" if variance > 0 else "SHORTAGE")
        tx_id = f"tx_{uuid4().hex[:10]}"
        rec_id = f"ARQ-{uuid4().hex[:8].upper()}"
        now_s = _now_iso()
        conn.execute(
            "INSERT INTO qx_pos_reconciliations (reconciliation_id, shift_id, org_id, tx_group_id, branch_code, pos_code, opening_cash, cash_sales_total, expected_cash, counted_cash, variance_amount, difference_cash, variance_type, status, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (rec_id, rec_id, ctx.org_id, tx_id, payload.branch_code, payload.pos_code, float(payload.opening_cash), float(payload.cash_sales_total), expected, float(payload.counted_cash), variance, variance, v_type, v_type, ctx.actor, now_s),
        )
        fin_id = f"fin_{uuid4().hex[:8]}"
        conn.execute(
            "INSERT INTO erp_finance_entries (id, org_id, entry_type, cost_center, amount, currency, description, reference_id, created_at) VALUES (?, ?, 'income', 'CC-POS-CAJA', ?, 'COP', ?, ?, ?)",
            (fin_id, ctx.org_id, float(payload.counted_cash), f"Cierre POS {rec_id} ({payload.pos_code}) · Dif: {variance}", rec_id, now_s),
        )
        _record_audit(conn, ctx, "02_POS_09_SUCURSALES", "TACTICO", rec_id, {"tx_group_id": tx_id, "reconciliation_id": rec_id, "expected_cash": expected, "counted_cash": payload.counted_cash, "variance": variance, "variance_type": v_type})
        res = {"tx_group_id": tx_id, "reconciliation_id": rec_id, "expected_cash": expected, "counted_cash": float(payload.counted_cash), "variance_amount": variance, "variance_type": v_type, "finance_entry_id": fin_id, "idempotent_replay": False}
        conn.execute("INSERT INTO qx_idempotency (idem_key, org_id, endpoint, response_json, created_at) VALUES (?, ?, '/api/v1/enterprise/pos/shift/close', ?, ?)", (idem, ctx.org_id, json.dumps(res, ensure_ascii=False), now_s))
        conn.commit()
        return res


@router.post("/after-sales/rma-return")
def qx_rma_return(payload: QxRmaIn, ctx: AuthContext = Depends(get_auth_context)) -> Dict[str, Any]:
    idem = payload.idempotency_key or f"qx_rma_{uuid4().hex}"
    with _get_conn() as conn:
        _ensure_department_tables(conn)
        _ensure_quorix_all_tables(conn)
        cached = conn.execute("SELECT response_json FROM qx_idempotency WHERE idem_key = ? AND org_id = ?", (idem, ctx.org_id)).fetchone()
        if cached:
            d = json.loads(cached["response_json"])
            d["idempotent_replay"] = True
            return d
        tx_id = f"tx_{uuid4().hex[:10]}"
        rma_id = f"RMA-{uuid4().hex[:7].upper()}"
        nc_id = f"NC-{uuid4().hex[:8].upper()}"
        refund_amt = round(float(payload.qty_returned) * float(payload.unit_refund_amount), 2)
        now_s = _now_iso()
        conn.execute(
            "INSERT INTO qx_rma_returns (rma_id, org_id, tx_group_id, reference_doc, credit_note_id, sku, qty_returned, refund_amount, reason_code, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (rma_id, ctx.org_id, tx_id, payload.reference_doc, nc_id, payload.sku, float(payload.qty_returned), refund_amt, payload.reason_code, ctx.actor, now_s),
        )
        fin_id = f"fin_{uuid4().hex[:8]}"
        conn.execute(
            "INSERT INTO erp_finance_entries (id, org_id, entry_type, cost_center, amount, currency, description, reference_id, created_at) VALUES (?, ?, 'expense', 'CC-POSVENTA', ?, 'COP', ?, ?, ?)",
            (fin_id, ctx.org_id, refund_amt, f"Nota Crédito {nc_id} ({rma_id}) ref {payload.reference_doc}", nc_id, now_s),
        )
        _record_audit(conn, ctx, "10_POSVENTA_03_INV_05_FIN", "TACTICO", rma_id, {"tx_group_id": tx_id, "rma_id": rma_id, "credit_note_id": nc_id, "refund_amount": refund_amt})
        res = {"tx_group_id": tx_id, "rma_id": rma_id, "credit_note_id": nc_id, "refund_amount": refund_amt, "finance_entry_id": fin_id, "idempotent_replay": False}
        conn.execute("INSERT INTO qx_idempotency (idem_key, org_id, endpoint, response_json, created_at) VALUES (?, ?, '/api/v1/enterprise/after-sales/rma-return', ?, ?)", (idem, ctx.org_id, json.dumps(res, ensure_ascii=False), now_s))
        conn.commit()
        return res


@router.post("/omnichannel/orders/reserve")
def qx_omni_reserve(payload: QxOmniReserveIn, ctx: AuthContext = Depends(get_auth_context)) -> Dict[str, Any]:
    idem = payload.idempotency_key or f"qx_omni_{uuid4().hex}"
    with _get_conn() as conn:
        _ensure_department_tables(conn)
        _ensure_quorix_all_tables(conn)
        cached = conn.execute("SELECT response_json FROM qx_idempotency WHERE idem_key = ? AND org_id = ?", (idem, ctx.org_id)).fetchone()
        if cached:
            d = json.loads(cached["response_json"])
            d["idempotent_replay"] = True
            return d
        tx_id = f"tx_{uuid4().hex[:10]}"
        ord_id = f"WEB-{uuid4().hex[:8].upper()}"
        total = round(float(payload.qty) * float(payload.unit_price), 2)
        now_s = _now_iso()
        conn.execute(
            "INSERT INTO qx_omni_orders (order_id, org_id, tx_group_id, channel, fulfillment_mode, sku, qty, unit_price, total_amount, status, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ord_id, ctx.org_id, tx_id, payload.channel, payload.fulfillment_mode, payload.sku, float(payload.qty), float(payload.unit_price), total, "RESERVED", ctx.actor, now_s),
        )
        _record_audit(conn, ctx, "07_OMNICANAL_03_INV", "OPERATIVO", ord_id, {"tx_group_id": tx_id, "order_id": ord_id, "qty": payload.qty, "status": "RESERVED"})
        res = {"tx_group_id": tx_id, "order_id": ord_id, "status": "RESERVED", "total_amount": total, "idempotent_replay": False}
        conn.execute("INSERT INTO qx_idempotency (idem_key, org_id, endpoint, response_json, created_at) VALUES (?, ?, '/api/v1/enterprise/omnichannel/orders/reserve', ?, ?)", (idem, ctx.org_id, json.dumps(res, ensure_ascii=False), now_s))
        conn.commit()
        return res


@router.get("/bi/executive-summary")
def qx_bi_executive_summary(branch_id: Optional[str] = None, ctx: AuthContext = Depends(get_auth_context)) -> Dict[str, Any]:
    with _get_conn() as conn:
        _ensure_department_tables(conn)
        fin_rows = [dict(r) for r in conn.execute("SELECT entry_type, amount FROM erp_finance_entries WHERE org_id = ?", (ctx.org_id,)).fetchall()]
        dept_rows = [dict(r) for r in conn.execute("SELECT doc_code, department_name, amount FROM erp_department_records WHERE org_id = ?", (ctx.org_id,)).fetchall()]
        income = round(sum(float(x.get("amount") or 0.0) for x in fin_rows if str(x.get("entry_type", "")).lower() == "income"), 2)
        expense = round(sum(float(x.get("amount") or 0.0) for x in fin_rows if str(x.get("entry_type", "")).lower() == "expense"), 2)
        return {
            "org_id": ctx.org_id,
            "branch_id": branch_id or "ALL",
            "income_total": income,
            "expense_total": expense,
            "net_cash_flow": round(income - expense, 2),
            "records_count": len(dept_rows),
        }


@router.get("/bi/export.csv", response_class=PlainTextResponse)
def qx_bi_export_csv(branch_id: Optional[str] = None, ctx: AuthContext = Depends(get_auth_context)) -> PlainTextResponse:
    s = qx_bi_executive_summary(branch_id=branch_id, ctx=ctx)
    csv_body = f"org_id,branch_id,income_total,expense_total,net_cash_flow,records_count\n{s['org_id']},{s['branch_id']},{s['income_total']},{s['expense_total']},{s['net_cash_flow']},{s['records_count']}\n"
    return PlainTextResponse(content=csv_body, media_type="text/csv; charset=utf-8")

def _ensure_erp_inventory_table(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS erp_inventory (
            id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            sku TEXT NOT NULL,
            name TEXT NOT NULL,
            warehouse TEXT NOT NULL,
            quantity REAL NOT NULL DEFAULT 0.0
        );
        """
    )
    conn.commit()


def _ensure_updated_at_columns(conn: sqlite3.Connection) -> None:
    for tbl in ("erp_inventory", "qx_branch_transfers", "qx_pos_reconciliations", "qx_rma_returns", "qx_omni_orders"):
        exists = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (tbl,)).fetchone()
        if exists:
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()]
            if "updated_at" not in cols:
                conn.execute(f"ALTER TABLE {tbl} ADD COLUMN updated_at TEXT")
    conn.commit()

def _ensure_qx_retail_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS erp_inventory (
            id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            sku TEXT NOT NULL,
            name TEXT NOT NULL,
            warehouse TEXT NOT NULL,
            quantity REAL NOT NULL DEFAULT 0.0
        );
        CREATE TABLE IF NOT EXISTS qx_idempotency (
            idem_key TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            endpoint TEXT NOT NULL,
            response_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS qx_branch_transfers (
            transfer_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            from_warehouse TEXT NOT NULL,
            to_warehouse TEXT NOT NULL,
            sku TEXT NOT NULL,
            qty REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'RECEIVED',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS qx_pos_reconciliations (
            reconciliation_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            branch_code TEXT NOT NULL,
            pos_code TEXT NOT NULL,
            opening_cash REAL NOT NULL,
            cash_sales_total REAL NOT NULL,
            expected_cash REAL NOT NULL,
            counted_cash REAL NOT NULL,
            variance_amount REAL NOT NULL,
            variance_type TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS qx_rma_returns (
            rma_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            reference_doc TEXT NOT NULL,
            credit_note_id TEXT NOT NULL,
            sku TEXT NOT NULL,
            qty_returned REAL NOT NULL,
            refund_amount REAL NOT NULL,
            reason_code TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS qx_omni_orders (
            order_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            channel TEXT NOT NULL,
            fulfillment_mode TEXT NOT NULL,
            sku TEXT NOT NULL,
            qty REAL NOT NULL,
            total_amount REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'RESERVED',
            invoice_doc_id TEXT,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.commit()
    _ensure_updated_at_columns(conn)


def _safe_qx_audit(conn: sqlite3.Connection, ctx: AuthContext, area: str, tier: str, entity_id: str, detail: Dict[str, Any]) -> None:
    try:
        if "_record_audit" in globals():
            globals()["_record_audit"](conn, ctx, area, tier, entity_id, detail)
    except Exception:
        pass


class QxTransferIn(BaseModel):
    from_warehouse: str = Field(default="BOD-CD-01")
    to_warehouse: str = Field(default="BOD-CHAP-01")
    sku: str = Field(default="SKU-RET-001")
    qty: float = Field(default=1.0, gt=0)
    idempotency_key: Optional[str] = Field(default=None)


class QxPosCloseIn(BaseModel):
    branch_code: str = Field(default="SUC-01")
    pos_code: str = Field(default="CAJA-01")
    opening_cash: float = Field(default=100000.0, ge=0)
    cash_sales_total: float = Field(default=0.0, ge=0)
    counted_cash: float = Field(default=100000.0, ge=0)
    idempotency_key: Optional[str] = Field(default=None)


class QxRmaIn(BaseModel):
    reference_doc: str = Field(default="FAC-0001")
    sku: str = Field(default="SKU-RET-001")
    qty_returned: float = Field(default=1.0, gt=0)
    unit_refund_amount: float = Field(default=18000.0, ge=0)
    reason_code: str = Field(default="CUSTOMER_RETURN")
    idempotency_key: Optional[str] = Field(default=None)


class QxOmniReserveIn(BaseModel):
    channel: str = Field(default="WEB")
    fulfillment_mode: str = Field(default="PICKUP_STORE")
    sku: str = Field(default="SKU-RET-001")
    qty: float = Field(default=1.0, gt=0)
    unit_price: float = Field(default=35000.0, ge=0)
    idempotency_key: Optional[str] = Field(default=None)


@router.post("/logistics/transfer")
def qx_logistics_transfer(payload: QxTransferIn, ctx: AuthContext = Depends(get_auth_context)) -> Dict[str, Any]:
    idem = payload.idempotency_key or f"qx_trf_{uuid4().hex}"
    with _get_conn() as conn:
        _ensure_department_tables(conn)
        _ensure_qx_retail_tables(conn)
        cached = conn.execute("SELECT response_json FROM qx_idempotency WHERE idem_key = ? AND org_id = ?", (idem, ctx.org_id)).fetchone()
        if cached:
            d = json.loads(cached["response_json"])
            d["idempotent_replay"] = True
            return d
        tx_id = f"tx_{uuid4().hex[:10]}"
        trf_id = f"TRF-{uuid4().hex[:8].upper()}"
        now_s = _now_iso()
        conn.execute(
            "INSERT INTO qx_branch_transfers (transfer_id, org_id, tx_group_id, from_warehouse, to_warehouse, sku, qty, status, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'RECEIVED', ?, ?)",
            (trf_id, ctx.org_id, tx_id, payload.from_warehouse, payload.to_warehouse, payload.sku, float(payload.qty), ctx.actor, now_s),
        )
        _safe_qx_audit(conn, ctx, "03_INVENTARIOS_LOGISTICA", "TACTICO", trf_id, {"tx_group_id": tx_id, "transfer_id": trf_id, "qty": payload.qty})
        res = {"tx_group_id": tx_id, "transfer_id": trf_id, "from_warehouse": payload.from_warehouse, "to_warehouse": payload.to_warehouse, "qty": payload.qty, "idempotent_replay": False}
        conn.execute("INSERT INTO qx_idempotency (idem_key, org_id, endpoint, response_json, created_at) VALUES (?, ?, '/api/v1/enterprise/logistics/transfer', ?, ?)", (idem, ctx.org_id, json.dumps(res, ensure_ascii=False), now_s))
        conn.commit()
        return res


@router.post("/pos/shift/close")
def qx_pos_shift_close(payload: QxPosCloseIn, ctx: AuthContext = Depends(get_auth_context)) -> Dict[str, Any]:
    idem = payload.idempotency_key or f"qx_pos_{uuid4().hex}"
    with _get_conn() as conn:
        _ensure_department_tables(conn)
        _ensure_qx_retail_tables(conn)
        cached = conn.execute("SELECT response_json FROM qx_idempotency WHERE idem_key = ? AND org_id = ?", (idem, ctx.org_id)).fetchone()
        if cached:
            d = json.loads(cached["response_json"])
            d["idempotent_replay"] = True
            return d
        expected = round(float(payload.opening_cash) + float(payload.cash_sales_total), 2)
        variance = round(float(payload.counted_cash) - expected, 2)
        v_type = "BALANCED" if abs(variance) < 0.01 else ("OVERAGE" if variance > 0 else "SHORTAGE")
        tx_id = f"tx_{uuid4().hex[:10]}"
        rec_id = f"ARQ-{uuid4().hex[:8].upper()}"
        now_s = _now_iso()
        conn.execute(
            "INSERT INTO qx_pos_reconciliations (reconciliation_id, org_id, tx_group_id, branch_code, pos_code, opening_cash, cash_sales_total, expected_cash, counted_cash, variance_amount, variance_type, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (rec_id, ctx.org_id, tx_id, payload.branch_code, payload.pos_code, float(payload.opening_cash), float(payload.cash_sales_total), expected, float(payload.counted_cash), variance, v_type, ctx.actor, now_s),
        )
        fin_id = f"fin_{uuid4().hex[:8]}"
        conn.execute(
            "INSERT INTO erp_finance_entries (id, org_id, entry_type, cost_center, amount, currency, description, reference_id, created_at) VALUES (?, ?, 'income', 'CC-POS-CAJA', ?, 'COP', ?, ?, ?)",
            (fin_id, ctx.org_id, float(payload.counted_cash), f"Cierre POS {rec_id} ({payload.pos_code}) · Dif: {variance}", rec_id, now_s),
        )
        _safe_qx_audit(conn, ctx, "02_POS_09_SUCURSALES", "TACTICO", rec_id, {"tx_group_id": tx_id, "reconciliation_id": rec_id, "expected_cash": expected, "counted_cash": payload.counted_cash, "variance": variance, "variance_type": v_type})
        res = {"tx_group_id": tx_id, "reconciliation_id": rec_id, "expected_cash": expected, "counted_cash": float(payload.counted_cash), "variance_amount": variance, "variance_type": v_type, "finance_entry_id": fin_id, "idempotent_replay": False}
        conn.execute("INSERT INTO qx_idempotency (idem_key, org_id, endpoint, response_json, created_at) VALUES (?, ?, '/api/v1/enterprise/pos/shift/close', ?, ?)", (idem, ctx.org_id, json.dumps(res, ensure_ascii=False), now_s))
        conn.commit()
        return res


@router.post("/after-sales/rma-return")
def qx_rma_return(payload: QxRmaIn, ctx: AuthContext = Depends(get_auth_context)) -> Dict[str, Any]:
    idem = payload.idempotency_key or f"qx_rma_{uuid4().hex}"
    with _get_conn() as conn:
        _ensure_department_tables(conn)
        _ensure_qx_retail_tables(conn)
        cached = conn.execute("SELECT response_json FROM qx_idempotency WHERE idem_key = ? AND org_id = ?", (idem, ctx.org_id)).fetchone()
        if cached:
            d = json.loads(cached["response_json"])
            d["idempotent_replay"] = True
            return d
        tx_id = f"tx_{uuid4().hex[:10]}"
        rma_id = f"RMA-{uuid4().hex[:7].upper()}"
        nc_id = f"NC-{uuid4().hex[:8].upper()}"
        refund_amt = round(float(payload.qty_returned) * float(payload.unit_refund_amount), 2)
        now_s = _now_iso()
        conn.execute(
            "INSERT INTO qx_rma_returns (rma_id, org_id, tx_group_id, reference_doc, credit_note_id, sku, qty_returned, refund_amount, reason_code, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (rma_id, ctx.org_id, tx_id, payload.reference_doc, nc_id, payload.sku, float(payload.qty_returned), refund_amt, payload.reason_code, ctx.actor, now_s),
        )
        fin_id = f"fin_{uuid4().hex[:8]}"
        conn.execute(
            "INSERT INTO erp_finance_entries (id, org_id, entry_type, cost_center, amount, currency, description, reference_id, created_at) VALUES (?, ?, 'expense', 'CC-POSVENTA', ?, 'COP', ?, ?, ?)",
            (fin_id, ctx.org_id, refund_amt, f"Nota Crédito {nc_id} ({rma_id}) ref {payload.reference_doc}", nc_id, now_s),
        )
        _safe_qx_audit(conn, ctx, "10_POSVENTA_03_INV_05_FIN", "TACTICO", rma_id, {"tx_group_id": tx_id, "rma_id": rma_id, "credit_note_id": nc_id, "refund_amount": refund_amt})
        res = {"tx_group_id": tx_id, "rma_id": rma_id, "credit_note_id": nc_id, "refund_amount": refund_amt, "finance_entry_id": fin_id, "idempotent_replay": False}
        conn.execute("INSERT INTO qx_idempotency (idem_key, org_id, endpoint, response_json, created_at) VALUES (?, ?, '/api/v1/enterprise/after-sales/rma-return', ?, ?)", (idem, ctx.org_id, json.dumps(res, ensure_ascii=False), now_s))
        conn.commit()
        return res


@router.post("/omnichannel/orders/reserve")
def qx_omni_reserve(payload: QxOmniReserveIn, ctx: AuthContext = Depends(get_auth_context)) -> Dict[str, Any]:
    idem = payload.idempotency_key or f"qx_omni_{uuid4().hex}"
    with _get_conn() as conn:
        _ensure_department_tables(conn)
        _ensure_qx_retail_tables(conn)
        cached = conn.execute("SELECT response_json FROM qx_idempotency WHERE idem_key = ? AND org_id = ?", (idem, ctx.org_id)).fetchone()
        if cached:
            d = json.loads(cached["response_json"])
            d["idempotent_replay"] = True
            return d
        tx_id = f"tx_{uuid4().hex[:10]}"
        ord_id = f"WEB-{uuid4().hex[:8].upper()}"
        total = round(float(payload.qty) * float(payload.unit_price), 2)
        now_s = _now_iso()
        conn.execute(
            "INSERT INTO qx_omni_orders (order_id, org_id, tx_group_id, channel, fulfillment_mode, sku, qty, total_amount, status, invoice_doc_id, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'RESERVED', NULL, ?, ?)",
            (ord_id, ctx.org_id, tx_id, payload.channel, payload.fulfillment_mode, payload.sku, float(payload.qty), float(payload.unit_price), total, "RESERVED", ctx.actor, now_s),
        )
        res = {"tx_group_id": tx_id, "order_id": ord_id, "status": "RESERVED", "total_amount": total, "idempotent_replay": False}
        conn.execute("INSERT INTO qx_idempotency (idem_key, org_id, endpoint, response_json, created_at) VALUES (?, ?, '/api/v1/enterprise/omnichannel/orders/reserve', ?, ?)", (idem, ctx.org_id, json.dumps(res, ensure_ascii=False), now_s))
        conn.commit()
        return res


@router.get("/bi/executive-summary")
def qx_bi_executive_summary(branch_id: Optional[str] = None, ctx: AuthContext = Depends(get_auth_context)) -> Dict[str, Any]:
    with _get_conn() as conn:
        _ensure_department_tables(conn)
        _ensure_qx_retail_tables(conn)
        fin_rows = [dict(r) for r in conn.execute("SELECT entry_type, amount FROM erp_finance_entries WHERE org_id = ?", (ctx.org_id,)).fetchall()]
        dept_rows = [dict(r) for r in conn.execute("SELECT doc_code, department_name, amount FROM erp_department_records WHERE org_id = ?", (ctx.org_id,)).fetchall()]
        income = round(sum(float(x.get("amount") or 0.0) for x in fin_rows if str(x.get("entry_type", "")).lower() == "income"), 2)
        expense = round(sum(float(x.get("amount") or 0.0) for x in fin_rows if str(x.get("entry_type", "")).lower() == "expense"), 2)
        margin_cop = round(income - expense, 2)
        margin_pct = round((margin_cop / income) * 100.0, 2) if income > 0 else 0.0
        return {
            "org_id": ctx.org_id,
            "branch_id": branch_id or "ALL",
            "income_total": income,
            "expense_total": expense,
            "gross_margin_cop": margin_cop,
            "gross_margin_pct": margin_pct,
            "records_count": len(dept_rows),
        }


@router.get("/bi/export.csv", response_class=PlainTextResponse)
def qx_bi_export_csv(branch_id: Optional[str] = None, ctx: AuthContext = Depends(get_auth_context)) -> PlainTextResponse:
    s = qx_bi_executive_summary(branch_id=branch_id, ctx=ctx)
    csv_body = f"org_id,branch_id,income_total,expense_total,gross_margin_cop,gross_margin_pct,records_count\n{s['org_id']},{s['branch_id']},{s['income_total']},{s['expense_total']},{s['gross_margin_cop']},{s['gross_margin_pct']},{s['records_count']}\n"
    return PlainTextResponse(content=csv_body, media_type="text/csv; charset=utf-8")
