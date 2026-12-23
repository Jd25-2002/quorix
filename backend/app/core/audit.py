"""Bitácora de auditoría para trazabilidad y cumplimiento empresarial."""

from typing import Any, Optional
from app.core.audit_models import AuditEvent
from app.core.security import ActorContext
from app.db.store import persistent_store


class AuditLogger:
    """Registra eventos de auditoría en base de datos y mantiene vista por organización."""

    def record(
        self,
        actor: ActorContext,
        action: str,
        resource: str,
        outcome: str,
        metadata: Optional[dict[str, Any]] = None,
    ) -> AuditEvent:
        """Registra un evento de auditoría persistente y lo devuelve."""
        event = AuditEvent(
            org_id=actor.org_id,
            user_id=actor.user_id,
            role=actor.role.value,
            department=actor.department,
            action=action,
            resource=resource,
            outcome=outcome,
            metadata=metadata or {},
        )
        persistent_store.save_audit_event(event)
        return event

    def list_by_org(self, org_id: str) -> list[AuditEvent]:
        """Devuelve exclusivamente los eventos persistidos de la organización solicitada."""
        return persistent_store.list_audit_events(org_id)


audit_logger = AuditLogger()
