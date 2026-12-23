"""Contrato base y modelos comunes para conectores externos de Quorix."""

from abc import ABC, abstractmethod
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional
from pydantic import BaseModel, Field


class ConnectorProvider(str, Enum):
    """Ecosistemas soportados de forma nativa por Quorix."""

    MICROSOFT_365 = "microsoft_365"
    GOOGLE_WORKSPACE = "google_workspace"
    POWER_BI = "power_bi"
    OFFICE_FILES = "office_files"


class ConnectorStatus(BaseModel):
    """Estado actual y capacidades de un conector para una organización."""

    provider: ConnectorProvider
    display_name: str
    connected: bool
    supports_read: bool = True
    supports_write: bool = True
    supports_export: bool = False
    last_checked_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    details: dict[str, Any] = Field(default_factory=dict)


class SyncResult(BaseModel):
    """Resultado estandarizado y trazable de una sincronización o exportación."""

    provider: ConnectorProvider
    operation: str
    idempotency_key: str
    status: str  # "synced" | "idempotent_replay" | "simulated_ready"
    records_processed: int = 0
    message: str
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class BaseConnector(ABC):
    """Interfaz obligatoria para todos los conectores de Quorix."""

    provider: ConnectorProvider
    display_name: str

    @abstractmethod
    def check_status(self, org_id: str) -> ConnectorStatus:
        """Verifica si el conector está configurado y disponible para la organización."""

    @abstractmethod
    def sync(
        self,
        org_id: str,
        operation: str,
        idempotency_key: str,
        payload: Optional[dict[str, Any]] = None,
    ) -> SyncResult:
        """Ejecuta una sincronización o exportación de forma idempotente."""
