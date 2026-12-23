"""Repositorio persistente para auditoría y flujos con respaldo seguro."""

import json
from typing import Any, Optional
from app.core.audit_models import AuditEvent
from app.db.models import AuditEventRecord, FlowExecutionRecord
from app.db.session import SessionLocal, init_db
from app.modules.flow_models import FlowExecutionResult


class PersistentStore:
    """Guarda y consulta eventos de auditoría y flujos en base de datos."""

    def __init__(self) -> None:
        self._initialized = False

    def _ensure_ready(self) -> None:
        if not self._initialized:
            init_db()
            self._initialized = True

    def save_audit_event(self, event: AuditEvent) -> None:
        self._ensure_ready()
        with SessionLocal() as db:
            record = AuditEventRecord(
                event_id=event.event_id,
                timestamp=event.timestamp,
                org_id=event.org_id,
                user_id=event.user_id,
                role=event.role,
                department=event.department,
                action=event.action,
                resource=event.resource,
                outcome=event.outcome,
                metadata_json=json.dumps(event.metadata, ensure_ascii=False),
            )
            db.add(record)
            db.commit()

    def list_audit_events(self, org_id: str) -> list[AuditEvent]:
        self._ensure_ready()
        with SessionLocal() as db:
            rows = (
                db.query(AuditEventRecord)
                .filter(AuditEventRecord.org_id == org_id)
                .order_by(AuditEventRecord.id.asc())
                .all()
            )
            events: list[AuditEvent] = []
            for row in rows:
                try:
                    meta: dict[str, Any] = json.loads(row.metadata_json or "{}")
                except Exception:
                    meta = {}
                events.append(
                    AuditEvent(
                        event_id=row.event_id,
                        timestamp=row.timestamp,
                        org_id=row.org_id,
                        user_id=row.user_id,
                        role=row.role,
                        department=row.department,
                        action=row.action,
                        resource=row.resource,
                        outcome=row.outcome,
                        metadata=meta,
                    )
                )
            return events

    def save_flow_execution(self, result: FlowExecutionResult) -> None:
        self._ensure_ready()
        with SessionLocal() as db:
            record = FlowExecutionRecord(
                execution_id=result.execution_id,
                executed_at=result.executed_at,
                org_id=result.org_id,
                flow_name=result.flow_name,
                flow_type=result.flow_type,
                status=result.status.value,
                amount=result.amount,
                target_provider=result.target_provider.value,
                requires_approval=result.requires_approval,
                idempotency_key=result.idempotency_key,
                sync_status=result.sync_status,
                summary=result.summary,
            )
            db.add(record)
            db.commit()

    def list_flow_executions(self, org_id: str) -> list[FlowExecutionResult]:
        self._ensure_ready()
        with SessionLocal() as db:
            rows = (
                db.query(FlowExecutionRecord)
                .filter(FlowExecutionRecord.org_id == org_id)
                .order_by(FlowExecutionRecord.id.asc())
                .all()
            )
            results: list[FlowExecutionResult] = []
            for row in rows:
                results.append(
                    FlowExecutionResult(
                        execution_id=row.execution_id,
                        executed_at=row.executed_at,
                        org_id=row.org_id,
                        flow_name=row.flow_name,
                        flow_type=row.flow_type,
                        status=row.status,
                        amount=row.amount,
                        target_provider=row.target_provider,
                        requires_approval=row.requires_approval,
                        idempotency_key=row.idempotency_key,
                        sync_status=row.sync_status,
                        summary=row.summary,
                    )
                )
            return results

    def approve_flow_execution(self, org_id: str, execution_id: str) -> Optional[FlowExecutionResult]:
        self._ensure_ready()
        with SessionLocal() as db:
            row = (
                db.query(FlowExecutionRecord)
                .filter(
                    FlowExecutionRecord.org_id == org_id,
                    FlowExecutionRecord.execution_id == execution_id,
                )
                .first()
            )
            if not row:
                return None
            row.status = "completed"
            row.requires_approval = False
            badge = "[Aprobado en Centro de Comando]"
            if badge not in (row.summary or ""):
                row.summary = f"{row.summary} {badge}".strip()
            db.commit()
            db.refresh(row)
            return FlowExecutionResult(
                execution_id=row.execution_id,
                executed_at=row.executed_at,
                org_id=row.org_id,
                flow_name=row.flow_name,
                flow_type=row.flow_type,
                status=row.status,
                amount=row.amount,
                target_provider=row.target_provider,
                requires_approval=row.requires_approval,
                idempotency_key=row.idempotency_key,
                sync_status=row.sync_status,
                summary=row.summary,
            )


persistent_store = PersistentStore()
