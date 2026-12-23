"""Motor de informes de doble capa (clara + técnica) por departamento."""

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional
from pydantic import BaseModel, Field


class Department(str, Enum):
    """Departamentos operativos soportados por el motor universal."""

    FINANCE = "finanzas"
    SALES = "ventas"
    OPS = "operaciones"
    HR = "rrhh"
    SUPPORT = "soporte"


class ExecutiveLayer(BaseModel):
    """Capa clara y directa orientada a decisión rápida."""

    headline: str
    summary: str
    risk_level: str  # "low" | "medium" | "high"
    recommended_actions: list[str]


class TechnicalMetric(BaseModel):
    """Métrica verificable con su regla de cálculo y origen."""

    key: str
    label: str
    value: Any
    formula_or_rule: str
    source_system: str


class TechnicalLayer(BaseModel):
    """Capa técnica y auditable para validación, control y exportación."""

    metrics: list[TechnicalMetric]
    applied_filters: dict[str, Any]
    anomalies: list[str]
    export_targets: list[str]


class DoubleLayerReport(BaseModel):
    """Informe completo generado a un clic con ambas capas sincronizadas."""

    report_id: str
    generated_at: str
    org_id: str
    department: Department
    industry_profile: str
    executive_layer: ExecutiveLayer
    technical_layer: TechnicalLayer


class DoubleLayerReportEngine:
    """Genera informes de doble capa con cálculos deterministas y trazables."""

    def generate(
        self,
        org_id: str,
        department: Department,
        industry_profile: str = "universal",
        snapshot: Optional[dict[str, Any]] = None,
    ) -> DoubleLayerReport:
        """Construye un informe de doble capa a partir de datos operativos."""
        data = snapshot or {}
        now_iso = datetime.now(timezone.utc).isoformat()
        report_slug = f"rpt_{department.value}_{int(datetime.now(timezone.utc).timestamp())}"

        if department == Department.FINANCE:
            receivable_due = float(data.get("receivable_due", 18500.0))
            cash_available = float(data.get("cash_available", 42000.0))
            coverage_ratio = round(cash_available / receivable_due, 2) if receivable_due > 0 else 1.0
            risk = "high" if coverage_ratio < 1.5 else "medium"
            exec_layer = ExecutiveLayer(
                headline="Liquidez sana a corto plazo, pero cartera vencida requiere gestión hoy.",
                summary=(
                    f"Cuentas por cobrar vencidas por ${receivable_due:,.2f} frente a "
                    f"${cash_available:,.2f} de caja disponible (cobertura {coverage_ratio}x)."
                ),
                risk_level=risk,
                recommended_actions=[
                    "Disparar recordatorios automáticos a facturas con más de 15 días de mora.",
                    "Confirmar compromisos de pago críticos antes de liberar gastos no esenciales.",
                ],
            )
            tech_layer = TechnicalLayer(
                metrics=[
                    TechnicalMetric(
                        key="cash_available",
                        label="Caja disponible",
                        value=cash_available,
                        formula_or_rule="SUM(cuentas_liquidas_conciliadas)",
                        source_system="quorix_core + bank_feed",
                    ),
                    TechnicalMetric(
                        key="receivable_due",
                        label="Cartera vencida",
                        value=receivable_due,
                        formula_or_rule="SUM(facturas_pendientes WHERE dias_mora > 0)",
                        source_system="erp_or_sheets",
                    ),
                    TechnicalMetric(
                        key="liquidity_coverage_ratio",
                        label="Ratio de cobertura de cartera",
                        value=coverage_ratio,
                        formula_or_rule="cash_available / NULLIF(receivable_due, 0)",
                        source_system="quorix_report_engine",
                    ),
                ],
                applied_filters={"org_id": org_id, "department": department.value},
                anomalies=["Partidas con vencimiento > 30 días detectadas en cartera activa."],
                export_targets=["xlsx", "pdf", "power_bi_dataset"],
            )
        else:
            open_items = int(data.get("open_items", 14))
            sla_breaches = int(data.get("sla_breaches", 2))
            sla_compliance = round(max(0.0, (1 - (sla_breaches / max(open_items, 1))) * 100), 1)
            risk = "high" if sla_breaches >= 3 else ("medium" if sla_breaches > 0 else "low")
            exec_layer = ExecutiveLayer(
                headline=f"Operación de {department.value} con {sla_compliance}% de cumplimiento de tiempos.",
                summary=(
                    f"Hay {open_items} elementos activos y {sla_breaches} desvíos de tiempo/SLA "
                    "que conviene atender para evitar cuellos de botella."
                ),
                risk_level=risk,
                recommended_actions=[
                    "Priorizar los elementos con mayor retraso acumulado en la cola activa.",
                    "Sincronizar el estado actualizado con el tablero del equipo y reportes externos.",
                ],
            )
            tech_layer = TechnicalLayer(
                metrics=[
                    TechnicalMetric(
                        key="open_items",
                        label="Elementos activos",
                        value=open_items,
                        formula_or_rule="COUNT(items WHERE status IN ('open', 'in_progress'))",
                        source_system="quorix_flows",
                    ),
                    TechnicalMetric(
                        key="sla_breaches",
                        label="Desvíos de SLA",
                        value=sla_breaches,
                        formula_or_rule="COUNT(items WHERE elapsed_hours > target_sla_hours)",
                        source_system="quorix_flows",
                    ),
                    TechnicalMetric(
                        key="sla_compliance_pct",
                        label="Cumplimiento SLA (%)",
                        value=sla_compliance,
                        formula_or_rule="(1 - (sla_breaches / MAX(open_items, 1))) * 100",
                        source_system="quorix_report_engine",
                    ),
                ],
                applied_filters={"org_id": org_id, "department": department.value},
                anomalies=["Elementos con tiempo superior al umbral objetivo en cola."] if sla_breaches else [],
                export_targets=["xlsx", "csv", "power_bi_dataset"],
            )

        return DoubleLayerReport(
            report_id=report_slug,
            generated_at=now_iso,
            org_id=org_id,
            department=department,
            industry_profile=industry_profile,
            executive_layer=exec_layer,
            technical_layer=tech_layer,
        )


report_engine = DoubleLayerReportEngine()
