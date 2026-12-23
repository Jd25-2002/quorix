"""Modelos de datos de auditoría sin dependencias circulares."""

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4
from pydantic import BaseModel, Field


class AuditEvent(BaseModel):
    """Registro inmutable de una acción o intento de acción en Quorix."""

    event_id: str = Field(default_factory=lambda: f"aud_{uuid4().hex[:12]}")
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    org_id: str
    user_id: str
    role: str
    department: str
    action: str
    resource: str
    outcome: str  # "allowed" | "denied"
    metadata: dict[str, Any] = Field(default_factory=dict)
