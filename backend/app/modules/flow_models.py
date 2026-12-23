"""Modelos de datos de flujos sin dependencias hacia conectores o persistencia."""

from enum import Enum
from typing import Any, Optional
from pydantic import BaseModel, Field
from app.connectors.base import ConnectorProvider


class FlowStatus(str, Enum):
    """Estados posibles de un flujo dentro de Quorix."""

    COMPLETED = "completed"
    PENDING_APPROVAL = "pending_approval"
    REJECTED = "rejected"


class FlowExecutionResult(BaseModel):
    """Resultado estructurado y auditable de la ejecución o evaluación de un flujo."""

    execution_id: str
    executed_at: str
    org_id: str
    flow_name: str
    flow_type: str
    status: FlowStatus
    amount: float
    target_provider: ConnectorProvider
    requires_approval: bool
    idempotency_key: Optional[str] = None
    sync_status: Optional[str] = None
    summary: str
    audit_details: dict[str, Any] = Field(default_factory=dict)
