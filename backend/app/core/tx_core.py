"""Core Transaccional QUORIX (Area 00) y reglamento fiscal versionado CO."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, Optional
from uuid import uuid4

AREAS_12: Dict[str, str] = {
    "00": "Core Transaccional QUORIX",
    "01": "Talento Humano y Nomina",
    "02": "Comercial, Ventas y POS",
    "03": "Inventarios y Logistica",
    "04": "Compras y Abastecimiento",
    "05": "Finanzas, Contabilidad e Impuestos",
    "06": "CRM y Fidelizacion",
    "07": "Comercio Electronico y Omnicanalidad",
    "08": "Precios y Promociones",
    "09": "Operaciones Retail y Sucursales",
    "10": "Servicio al Cliente y Posventa",
    "11": "Inteligencia de Negocio",
    "12": "Tecnologia, Seguridad e Innovacion",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def resolve_db_paths(backend_dir: Path) -> Dict[str, Path]:
    primary = backend_dir / "quorix.db"
    return {
        "erp": primary,
        "dev": backend_dir / "quorix_dev.db",
        "saas": backend_dir / "quorix_saas.db",
    }


@contextmanager
def tx_scope(db_path: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def ensure_core_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS qx_tx_groups (
            tx_group_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            branch_code TEXT,
            area_code TEXT NOT NULL,
            operation_type TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            status TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            result_json TEXT,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT,
            UNIQUE(org_id, idempotency_key)
        );
        CREATE TABLE IF NOT EXISTS qx_tx_steps (
            step_id TEXT PRIMARY KEY,
            tx_group_id TEXT NOT NULL,
            org_id TEXT NOT NULL,
            step_order INTEGER NOT NULL,
            area_code TEXT NOT NULL,
            step_name TEXT NOT NULL,
            status TEXT NOT NULL,
            input_json TEXT,
            output_json TEXT,
            error_message TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS qx_fiscal_rules_co (
            rule_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            rule_type TEXT NOT NULL,
            code TEXT NOT NULL,
            rate REAL NOT NULL DEFAULT 0.0,
            threshold_cop REAL NOT NULL DEFAULT 0.0,
            version_tag TEXT NOT NULL,
            valid_from TEXT NOT NULL,
            valid_to TEXT,
            config_json TEXT,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS qx_crm_loyalty_ledger (
            ledger_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            customer_id TEXT NOT NULL,
            points_delta INTEGER NOT NULL DEFAULT 0,
            spend_amount REAL NOT NULL DEFAULT 0.0,
            segment_tag TEXT NOT NULL DEFAULT 'RETAIL_STD',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS qx_returns_nc_co (
            return_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            origin_tx_group_id TEXT NOT NULL,
            credit_note_doc TEXT NOT NULL,
            sku TEXT NOT NULL,
            qty REAL NOT NULL,
            refund_amount_cop REAL NOT NULL,
            reason TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS qx_purchases_co (
            purchase_id TEXT PRIMARY KEY,
            org_id TEXT NOT NULL,
            tx_group_id TEXT NOT NULL,
            supplier_nit TEXT NOT NULL,
            warehouse_code TEXT NOT NULL,
            sku TEXT NOT NULL,
            qty REAL NOT NULL,
            subtotal_cop REAL NOT NULL,
            withholding_cop REAL NOT NULL,
            net_payable_cop REAL NOT NULL,
            doc_support_ref TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )

def seed_default_co_rules(conn: sqlite3.Connection, org_id: str) -> None:
    ensure_core_tables(conn)
    existing = conn.execute(
        "SELECT COUNT(*) FROM qx_fiscal_rules_co WHERE org_id = ?",
        (org_id,),
    ).fetchone()[0]
    if existing > 0:
        return
    ts = now_iso()
    defaults = [
        (
            f"rule_{org_id}_iva_std",
            org_id,
            "IVA",
            "IVA_GENERAL",
            0.19,
            0.0,
            "CO-REG-V1",
            "2025-01-01",
            None,
            json.dumps({"dian_tax_code": "01", "configurable": True}),
            1,
        ),
        (
            f"rule_{org_id}_pos_doc",
            org_id,
            "POS_DOC",
            "DOC_EQUIV_POS",
            0.0,
            0.0,
            "CO-REG-V1",
            "2025-01-01",
            None,
            json.dumps({"doc_type": "POS_EQUIVALENTE", "dian_transmission": "CONFIGURABLE"}),
            1,
        ),
        (
            f"rule_{org_id}_dian_fe",
            org_id,
            "DIAN_FE",
            "FACTURA_ELECTRONICA",
            0.0,
            0.0,
            "CO-REG-V1",
            "2025-01-01",
            None,
            json.dumps({"doc_type": "FE_VENTA", "requires_cufe": True}),
            1,
        ),
    ]
    conn.executemany(
        """
        INSERT INTO qx_fiscal_rules_co
        (rule_id, org_id, rule_type, code, rate, threshold_cop, version_tag, valid_from, valid_to, config_json, active)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        defaults,
    )


def get_active_fiscal_rule(
    conn: sqlite3.Connection,
    org_id: str,
    rule_type: str,
    code: Optional[str] = None,
) -> Dict[str, Any]:
    ensure_core_tables(conn)
    if code:
        row = conn.execute(
            """
            SELECT * FROM qx_fiscal_rules_co
            WHERE org_id = ? AND rule_type = ? AND code = ? AND active = 1
            ORDER BY valid_from DESC LIMIT 1
            """,
            (org_id, rule_type, code),
        ).fetchone()
    else:
        row = conn.execute(
            """
            SELECT * FROM qx_fiscal_rules_co
            WHERE org_id = ? AND rule_type = ? AND active = 1
            ORDER BY valid_from DESC LIMIT 1
            """,
            (org_id, rule_type),
        ).fetchone()
    if not row:
        return {
            "rule_id": "fallback_unconfigured",
            "rule_type": rule_type,
            "code": code or rule_type,
            "rate": 0.0,
            "version_tag": "UNCONFIGURED",
            "config": {},
        }
    return {
        "rule_id": row["rule_id"],
        "rule_type": row["rule_type"],
        "code": row["code"],
        "rate": float(row["rate"] or 0.0),
        "threshold_cop": float(row["threshold_cop"] or 0.0),
        "version_tag": row["version_tag"],
        "valid_from": row["valid_from"],
        "config": json.loads(row["config_json"] or "{}"),
    }


def execute_idempotent_saga(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    branch_code: Optional[str],
    area_code: str,
    operation_type: str,
    idempotency_key: str,
    actor: str,
    payload: Dict[str, Any],
    steps: list[
        tuple[
            str,
            str,
            Callable[[sqlite3.Connection, Dict[str, Any]], Dict[str, Any]],
            Optional[Callable[[sqlite3.Connection, Dict[str, Any]], None]],
        ]
    ],
) -> Dict[str, Any]:
    ensure_core_tables(conn)
    existing = conn.execute(
        "SELECT tx_group_id, status, result_json FROM qx_tx_groups WHERE org_id = ? AND idempotency_key = ?",
        (org_id, idempotency_key),
    ).fetchone()
    if existing and existing["status"] == "COMPLETED" and existing["result_json"]:
        data = json.loads(existing["result_json"])
        data["idempotent_replay"] = True
        return data

    tx_group_id = f"tx_{uuid4().hex[:12]}"
    ts = now_iso()
    conn.execute(
        """
        INSERT INTO qx_tx_groups
        (tx_group_id, org_id, branch_code, area_code, operation_type, idempotency_key, status, payload_json, result_json, actor, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, 'IN_PROGRESS', ?, NULL, ?, ?, ?)
        """,
        (
            tx_group_id,
            org_id,
            branch_code,
            area_code,
            operation_type,
            idempotency_key,
            json.dumps(payload, ensure_ascii=False),
            actor,
            ts,
            ts,
        ),
    )

    completed_compensations: list[
        tuple[int, str, str, Callable[[sqlite3.Connection, Dict[str, Any]], None], Dict[str, Any]]
    ] = []
    state: Dict[str, Any] = {"tx_group_id": tx_group_id, "payload": payload}

    try:
        for idx, (step_area, step_name, forward_fn, compensate_fn) in enumerate(steps, start=1):
            step_id = f"stp_{uuid4().hex[:10]}"
            step_out = forward_fn(conn, state)
            if isinstance(step_out, dict):
                state.update(step_out)
            comp_payload = step_out.get("compensation", {}) if isinstance(step_out, dict) else {}
            conn.execute(
                """
                INSERT INTO qx_tx_steps
                (step_id, tx_group_id, org_id, step_order, area_code, step_name, status, ref_table, ref_id, compensation_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'COMPLETED', ?, ?, ?, ?)
                """,
                (
                    step_id,
                    tx_group_id,
                    org_id,
                    idx,
                    step_area,
                    step_name,
                    step_out.get("ref_table") if isinstance(step_out, dict) else None,
                    step_out.get("ref_id") if isinstance(step_out, dict) else None,
                    json.dumps(comp_payload, ensure_ascii=False),
                    now_iso(),
                ),
            )
            if compensate_fn is not None:
                completed_compensations.append((idx, step_area, step_name, compensate_fn, comp_payload))

        final_result = {k: v for k, v in state.items() if k not in ("payload", "compensation")}
        final_result["tx_group_id"] = tx_group_id
        final_result["idempotent_replay"] = False
        conn.execute(
            "UPDATE qx_tx_groups SET status = 'COMPLETED', result_json = ?, updated_at = ? WHERE tx_group_id = ?",
            (json.dumps(final_result, ensure_ascii=False), now_iso(), tx_group_id),
        )
        return final_result
    except Exception:
        for idx, step_area, step_name, comp_fn, comp_payload in reversed(completed_compensations):
            try:
                comp_fn(conn, {"tx_group_id": tx_group_id, "compensation": comp_payload, "state": state})
                conn.execute(
                    """
                    INSERT INTO qx_tx_steps
                    (step_id, tx_group_id, org_id, step_order, area_code, step_name, status, ref_table, ref_id, compensation_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, 'COMPENSATED', NULL, NULL, ?, ?)
                    """,
                    (
                        f"stp_{uuid4().hex[:10]}",
                        tx_group_id,
                        org_id,
                        idx,
                        step_area,
                        f"COMPENSATE_{step_name}",
                        json.dumps(comp_payload, ensure_ascii=False),
                        now_iso(),
                    ),
                )
            except Exception:
                pass
        conn.execute(
            "UPDATE qx_tx_groups SET status = 'FAILED_COMPENSATED', updated_at = ? WHERE tx_group_id = ?",
            (now_iso(), tx_group_id),
        )
        raise
