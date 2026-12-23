"""Motor universal de flujos, reglas y aprobaciones de Quorix."""

from datetime import datetime, timezone
from typing import Any, Optional
from pydantic import BaseModel
from app.connectors.base import ConnectorProvider
from app.connectors.providers import connector_registry
from app.db.store import persistent_store
from app.modules.flow_models import FlowExecutionResult, FlowStatus


class FlowRulePolicy(BaseModel):
    """Regla determinista que define si un flujo requiere aprobación previa."""

    flow_type: str
    requires_approval_above_amount: float = 0.0
    default_target: ConnectorProvider = ConnectorProvider.OFFICE_FILES
    description: str


class UniversalFlowEngine:
    """Evalúa reglas de negocio y ejecuta flujos universales de forma segura."""

    def __init__(self) -> None:
        self._policies: dict[str, FlowRulePolicy] = {
            "cobros": FlowRulePolicy(
                flow_type="cobros",
                requires_approval_above_amount=5000.0,
                default_target=ConnectorProvider.GOOGLE_WORKSPACE,
                description="Gestión y seguimiento de cartera o recordatorios de cobro.",
            ),
            "pagos": FlowRulePolicy(
                flow_type="pagos",
                requires_approval_above_amount=2000.0,
                default_target=ConnectorProvider.MICROSOFT_365,
                description="Autorización y control de salidas o compromisos financieros.",
            ),
            "reportes": FlowRulePolicy(
                flow_type="reportes",
                requires_approval_above_amount=0.0,
                default_target=ConnectorProvider.POWER_BI,
                description="Publicación y sincronización de métricas hacia tableros o archivos.",
            ),
            "operaciones": FlowRulePolicy(
                flow_type="operaciones",
                requires_approval_above_amount=10000.0,
                default_target=ConnectorProvider.OFFICE_FILES,
                description="Coordinación de tareas, entregas y actualizaciones operativas.",
            ),
        }

    def get_policy(self, flow_type: str) -> FlowRulePolicy:
        """Obtiene la política del flujo o aplica una regla universal segura por defecto."""
        normalized = flow_type.strip().lower()
        return self._policies.get(
            normalized,
            FlowRulePolicy(
                flow_type=normalized or "universal",
                requires_approval_above_amount=5000.0,
                default_target=ConnectorProvider.OFFICE_FILES,
                description="Flujo universal con política estándar de control.",
            ),
        )

    def run(
        self,
        org_id: str,
        flow_name: str,
        flow_type: str = "operaciones",
        amount: float = 0.0,
        target_provider: Optional[ConnectorProvider] = None,
        idempotency_key: Optional[str] = None,
        approve_if_required: bool = False,
        payload: Optional[dict[str, Any]] = None,
    ) -> FlowExecutionResult:
        """Ejecuta un flujo aplicando reglas de umbral, aprobación e idempotencia."""
        policy = self.get_policy(flow_type)
        provider = target_provider or policy.default_target
        now_iso = datetime.now(timezone.utc).isoformat()
        exec_id = f"flw_{abs(hash((org_id, flow_name, now_iso))) % 10**10:010d}"

        requires_approval = amount > policy.requires_approval_above_amount

        if requires_approval and not approve_if_required:
            result = FlowExecutionResult(
                execution_id=exec_id,
                executed_at=now_iso,
                org_id=org_id,
                flow_name=flow_name,
                flow_type=policy.flow_type,
                status=FlowStatus.PENDING_APPROVAL,
                amount=amount,
                target_provider=provider,
                requires_approval=True,
                idempotency_key=idempotency_key,
                summary=(
                    f"El flujo '{flow_name}' por {amount:,.2f} supera el umbral de "
                    f"{policy.requires_approval_above_amount:,.2f} y quedó pendiente de aprobación."
                ),
                audit_details={
                    "threshold": policy.requires_approval_above_amount,
                    "approved": False,
                },
            )
            persistent_store.save_flow_execution(result)
            return result

        sync_status = None
        if idempotency_key:
            connector = connector_registry.get(provider)
            sync_res = connector.sync(
                org_id=org_id,
                operation=f"flow:{flow_name}",
                idempotency_key=idempotency_key,
                payload=payload,
            )
            sync_status = sync_res.status

        result = FlowExecutionResult(
            execution_id=exec_id,
            executed_at=now_iso,
            org_id=org_id,
            flow_name=flow_name,
            flow_type=policy.flow_type,
            status=FlowStatus.COMPLETED,
            amount=amount,
            target_provider=provider,
            requires_approval=requires_approval,
            idempotency_key=idempotency_key,
            sync_status=sync_status,
            summary=f"Flujo '{flow_name}' ejecutado con éxito hacia {provider.value}.",
            audit_details={
                "threshold": policy.requires_approval_above_amount,
                "approved": True if requires_approval else None,
                "sync_status": sync_status,
            },
        )
        persistent_store.save_flow_execution(result)
        return result

    def approve_execution(self, org_id: str, execution_id: str) -> Optional[FlowExecutionResult]:
        """Aprueba una ejecución pendiente dentro de la organización indicada."""
        return persistent_store.approve_flow_execution(org_id=org_id, execution_id=execution_id)

    def list_by_org(self, org_id: str) -> list[FlowExecutionResult]:
        """Lista las ejecuciones persistentes de flujos pertenecientes a una organización."""
        return persistent_store.list_flow_executions(org_id)


flow_engine = UniversalFlowEngine()
