"""Adaptadores iniciales para Microsoft 365, Google Workspace, Power BI y Office."""

from typing import Any, Optional
from app.connectors.base import BaseConnector, ConnectorProvider, ConnectorStatus, SyncResult


class _BaseEcosystemConnector(BaseConnector):
    """Implementación base con control de idempotencia por clave de operación."""

    supports_read: bool = True
    supports_write: bool = True
    supports_export: bool = False

    def __init__(self) -> None:
        self._processed_keys: set[tuple[str, str]] = set()

    def check_status(self, org_id: str) -> ConnectorStatus:
        return ConnectorStatus(
            provider=self.provider,
            display_name=self.display_name,
            connected=True,
            supports_read=self.supports_read,
            supports_write=self.supports_write,
            supports_export=self.supports_export,
            details={
                "org_id": org_id,
                "auth_mode": "oauth2_ready",
                "mode": "foundation_adapter",
            },
        )

    def sync(
        self,
        org_id: str,
        operation: str,
        idempotency_key: str,
        payload: Optional[dict[str, Any]] = None,
    ) -> SyncResult:
        dedupe_token = (org_id, idempotency_key)
        if dedupe_token in self._processed_keys:
            return SyncResult(
                provider=self.provider,
                operation=operation,
                idempotency_key=idempotency_key,
                status="idempotent_replay",
                records_processed=0,
                message="Operación ya procesada previamente; se evitó duplicado.",
            )

        self._processed_keys.add(dedupe_token)
        items = payload.get("records", []) if isinstance(payload, dict) else []
        count = len(items) if isinstance(items, list) else 1
        return SyncResult(
            provider=self.provider,
            operation=operation,
            idempotency_key=idempotency_key,
            status="synced",
            records_processed=count,
            message=f"{self.display_name} ejecutó '{operation}' de forma segura.",
        )


class Microsoft365Connector(_BaseEcosystemConnector):
    provider = ConnectorProvider.MICROSOFT_365
    display_name = "Microsoft 365 (Outlook, Teams, OneDrive/SharePoint)"
    supports_export = True


class GoogleWorkspaceConnector(_BaseEcosystemConnector):
    provider = ConnectorProvider.GOOGLE_WORKSPACE
    display_name = "Google Workspace (Gmail, Drive, Sheets, Calendar)"
    supports_export = True


class PowerBIConnector(_BaseEcosystemConnector):
    provider = ConnectorProvider.POWER_BI
    display_name = "Power BI (Datasets y Reportes Analíticos)"
    supports_write = False
    supports_export = True


class OfficeFilesConnector(_BaseEcosystemConnector):
    provider = ConnectorProvider.OFFICE_FILES
    display_name = "Archivos Office (Excel .xlsx, Word .docx, CSV)"
    supports_export = True


class ConnectorRegistry:
    """Registro central de conectores disponibles en Quorix."""

    def __init__(self) -> None:
        self._connectors: dict[ConnectorProvider, BaseConnector] = {
            ConnectorProvider.MICROSOFT_365: Microsoft365Connector(),
            ConnectorProvider.GOOGLE_WORKSPACE: GoogleWorkspaceConnector(),
            ConnectorProvider.POWER_BI: PowerBIConnector(),
            ConnectorProvider.OFFICE_FILES: OfficeFilesConnector(),
        }

    def get(self, provider: ConnectorProvider) -> BaseConnector:
        return self._connectors[provider]

    def list_statuses(self, org_id: str) -> list[ConnectorStatus]:
        return [conn.check_status(org_id) for conn in self._connectors.values()]


connector_registry = ConnectorRegistry()
