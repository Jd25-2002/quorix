from starlette.responses import Response
"""Endpoints base de salud, seguridad, auditoría, informes, conectores, flujos y panel web de Quorix."""

import csv
import io
from typing import Optional, Any, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import HTMLResponse, StreamingResponse
from openpyxl import Workbook
from pydantic import BaseModel, Field
from app.connectors.base import ConnectorProvider, ConnectorStatus, SyncResult
from app.connectors.providers import connector_registry
from app.core.audit import AuditEvent, audit_logger
from app.core.security import ActorContext, get_actor_context, has_permission
from app.modules.flow_models import FlowExecutionResult
from app.modules.flows import flow_engine
from app.modules.reports import Department, DoubleLayerReport, report_engine

router = APIRouter(prefix="/api/v1", tags=["core"])
ui_router = APIRouter(tags=["command-center-ui"])


class FlowActionRequest(BaseModel):
    """Solicitud de ejecución o evaluación de un flujo operativo, financiero o de reporte."""

    flow_name: str = Field(..., min_length=1)
    flow_type: str = Field(default="operaciones", min_length=1)
    amount: float = Field(default=0.0, ge=0.0)
    target_provider: Optional[ConnectorProvider] = None
    idempotency_key: Optional[str] = Field(default=None, min_length=3)
    approve_if_required: bool = False
    payload: Optional[dict[str, Any]] = None


class ReportGenerateRequest(BaseModel):
    """Solicitud de generación instantánea de informe de doble capa."""

    department: Department = Department.FINANCE
    industry_profile: str = "universal"
    snapshot: Optional[dict[str, Any]] = None


class ConnectorSyncRequest(BaseModel):
    """Solicitud de sincronización o exportación hacia un ecosistema conectado."""

    provider: ConnectorProvider
    operation: str = Field(default="sync_snapshot", min_length=1)
    idempotency_key: str = Field(..., min_length=3)
    payload: Optional[dict[str, Any]] = None


def _build_report_rows(report: DoubleLayerReport) -> list[list[Any]]:
    """Construye filas tabulares auditables a partir de un informe de doble capa."""
    rows: list[list[Any]] = []
    anomalies_str = " | ".join(report.technical_layer.anomalies) if report.technical_layer.anomalies else "Ninguna"
    for metric in report.technical_layer.metrics:
        rows.append([
            report.report_id,
            report.generated_at,
            report.org_id,
            report.department.value,
            report.industry_profile,
            report.executive_layer.risk_level,
            report.executive_layer.headline,
            metric.key,
            metric.label,
            metric.value,
            metric.formula_or_rule,
            metric.source_system,
            anomalies_str,
        ])
    return rows


@ui_router.get("/favicon.ico", status_code=204)
def favicon() -> Response:
    return Response(status_code=204)


@ui_router.get("/command-center", response_class=HTMLResponse)
def command_center_page() -> str:
    """Entrega la vista web interactiva del Centro de Comando de Quorix con auditoría y exportaciones."""
    return """<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Quorix · Centro de Comando</title>
  <style>
    :root {
      --bg: #f3f6fa;
      --card: #ffffff;
      --primary: #0f2942;
      --accent: #1d63b8;
      --text: #16222d;
      --muted: #5a6b7c;
      --border: #dde5ee;
      --ok: #147a4b;
      --warn: #b4690e;
      --high: #b92b27;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
    }
    header {
      background: var(--primary);
      color: #fff;
      padding: 16px 24px;
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
    }
    header h1 { margin: 0; font-size: 20px; font-weight: 700; }
    header .sub { font-size: 13px; opacity: 0.85; }
    .container { max-width: 1140px; margin: 24px auto; padding: 0 16px 40px; display: grid; gap: 18px; }
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 18px 20px;
      box-shadow: 0 2px 8px rgba(15, 41, 66, 0.04);
    }
    .row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
    .dept-btn {
      border: 1px solid var(--border);
      background: #fff;
      color: var(--text);
      padding: 8px 14px;
      border-radius: 999px;
      cursor: pointer;
      font-weight: 600;
    }
    .dept-btn.active { background: var(--accent); color: #fff; border-color: var(--accent); }
    .badge {
      padding: 4px 10px;
      border-radius: 999px;
      font-size: 12px;
      font-weight: 700;
      text-transform: uppercase;
      background: #e9eff6;
      color: var(--primary);
    }
    .badge.low { background: #e3f5ec; color: var(--ok); }
    .badge.medium { background: #fff3e0; color: var(--warn); }
    .badge.high { background: #fde8e8; color: var(--high); }
    .outcome-allowed { color: var(--ok); font-weight: 700; }
    .outcome-denied { color: var(--high); font-weight: 700; }
    h2 { margin: 0 0 10px; font-size: 17px; }
    .headline { font-size: 16px; font-weight: 700; margin-bottom: 6px; }
    .muted { color: var(--muted); font-size: 14px; }
    ul { margin: 8px 0 0; padding-left: 20px; }
    li { margin-bottom: 6px; }
    .metric-box {
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 10px 12px;
      margin-top: 8px;
      background: #fafbfd;
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 12.5px;
    }
    .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 12px; }
    .conn-card {
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 12px;
      background: #fcfdff;
    }
    button.primary {
      background: var(--accent);
      color: #fff;
      border: none;
      padding: 9px 14px;
      border-radius: 8px;
      font-weight: 600;
      cursor: pointer;
    }
    button.secondary {
      background: #eef3f9;
      color: var(--primary);
      border: 1px solid var(--border);
      padding: 9px 14px;
      border-radius: 8px;
      font-weight: 600;
      cursor: pointer;
    }
    input, select {
      padding: 8px 10px;
      border: 1px solid var(--border);
      border-radius: 8px;
      font-size: 14px;
      background: #fff;
    }
    table {
      width: 100%;
      border-collapse: collapse;
      margin-top: 12px;
      font-size: 13px;
    }
    th, td {
      border: 1px solid var(--border);
      padding: 8px 10px;
      text-align: left;
    }
    th { background: #f5f8fc; color: var(--primary); }
    pre {
      background: #0f1c28;
      color: #e6eef7;
      padding: 12px;
      border-radius: 8px;
      overflow-x: auto;
      font-size: 12px;
    }
  </style>
</head>
<body>
  <header>
    <div>
      <h1>Quorix · Centro de Comando</h1>
      <div class="sub">Informes de Doble Capa · Conectores Universales · Flujos y Auditoría</div>
    </div>
    <div class="row">
      <label class="sub">Org:</label>
      <input id="orgInput" value="org_quorix_demo" />
      <label class="sub">Rol:</label>
      <select id="roleSelect">
        <option value="owner" selected>owner</option>
        <option value="finance">finance</option>
        <option value="ops">ops</option>
        <option value="viewer">viewer</option>
      </select>
      <button class="primary" onclick="refreshAll()">Actualizar</button>
    </div>
  </header>

  <main class="container">
    <section class="card">
      <div class="row" style="justify-content: space-between;">
        <h2>Departamento y Exportación</h2>
        <div class="row">
          <span id="riskBadge" class="badge">Riesgo: -</span>
          <button class="secondary" onclick="downloadReport('csv')">Exportar CSV</button>
          <button class="secondary" onclick="downloadReport('xlsx')">Exportar XLSX</button>
        </div>
      </div>
      <div class="row" id="deptButtons">
        <button class="dept-btn active" data-dept="finanzas" onclick="selectDept('finanzas')">Finanzas</button>
        <button class="dept-btn" data-dept="ventas" onclick="selectDept('ventas')">Ventas</button>
        <button class="dept-btn" data-dept="operaciones" onclick="selectDept('operaciones')">Operaciones</button>
        <button class="dept-btn" data-dept="rrhh" onclick="selectDept('rrhh')">RR. HH.</button>
        <button class="dept-btn" data-dept="soporte" onclick="selectDept('soporte')">Soporte</button>
      </div>
    </section>

    <section class="card">
      <h2>Capa Clara (Ejecutiva)</h2>
      <div id="execHeadline" class="headline">Cargando...</div>
      <div id="execSummary" class="muted"></div>
      <div style="margin-top: 12px; font-weight: 600;">Acciones recomendadas:</div>
      <ul id="execActions"></ul>
    </section>

    <section class="card">
      <div class="row" style="justify-content: space-between;">
        <h2>Capa Técnica (Métricas y Trazabilidad)</h2>
        <label class="muted">
          <input type="checkbox" id="toggleTech" checked onchange="toggleTechnicalVisibility()" />
          Mostrar detalle técnico
        </label>
      </div>
      <div id="techSection">
        <div id="techMetrics"></div>
        <div id="techAnomalies" class="muted" style="margin-top: 10px;"></div>
        <div id="techExports" class="muted" style="margin-top: 6px;"></div>
      </div>
    </section>

    <section class="card">
      <h2>Conectores Universales</h2>
      <div id="connectorsGrid" class="grid-2"></div>
    </section>

    <section class="card">
      <h2>Ejecutar Flujo</h2>
      <div class="row">
        <input id="flowName" value="sync_resumen_ejecutivo" />
        <select id="flowType">
          <option value="reportes">reportes</option>
          <option value="cobros">cobros</option>
          <option value="pagos">pagos</option>
          <option value="operaciones">operaciones</option>
        </select>
        <input id="flowAmount" type="number" value="0" step="100" style="width: 120px;" />
        <button class="primary" onclick="runFlow()">Ejecutar Flujo</button>
      </div>
      <pre id="actionOutput">Listo para ejecutar flujos.</pre>
    </section>

    <section class="card">
      <div class="row" style="justify-content: space-between;">
        <h2>Flujos Ejecutados y Aprobaciones Pendientes</h2>
        <button class="secondary" onclick="loadExecutions()">Refrescar Flujos</button>
      </div>
      <div id="executionsStatus" class="muted" style="margin-top: 6px;">Cargando ejecuciones...</div>
      <div style="overflow-x: auto;">
        <table>
          <thead>
            <tr>
              <th>ID</th>
              <th>Flujo</th>
              <th>Tipo / Monto</th>
              <th>Estado</th>
              <th>Acción</th>
            </tr>
          </thead>
          <tbody id="executionsTableBody"></tbody>
        </table>
      </div>
    </section>

    <section class="card">
      <div class="row" style="justify-content: space-between;">
        <h2>Visor de Bitácora de Auditoría (por Organización)</h2>
        <div class="row">
          <select id="outcomeFilter" onchange="loadAudit()">
            <option value="">Todos los resultados</option>
            <option value="allowed">Solo permitidos (allowed)</option>
            <option value="denied">Solo denegados (denied)</option>
          </select>
          <button class="secondary" onclick="loadAudit()">Refrescar Auditoría</button>
        </div>
      </div>
      <div id="auditStatus" class="muted" style="margin-top: 6px;">Cargando eventos...</div>
      <div style="overflow-x: auto;">
        <table>
          <thead>
            <tr>
              <th>Hora (UTC)</th>
              <th>Usuario / Rol</th>
              <th>Acción</th>
              <th>Recurso</th>
              <th>Resultado</th>
            </tr>
          </thead>
          <tbody id="auditTableBody"></tbody>
        </table>
      </div>
    </section>
  </main>

  <script>
    let currentDept = "finanzas";

    function authHeaders() {
      return {
        "Content-Type": "application/json",
        "X-User-Id": "usr_web_console",
        "X-Org-Id": document.getElementById("orgInput").value || "org_quorix_demo",
        "X-Role": document.getElementById("roleSelect").value || "owner",
        "X-Department": currentDept,
      };
    }

    function selectDept(dept) {
      currentDept = dept;
      document.querySelectorAll(".dept-btn").forEach((btn) => {
        btn.classList.toggle("active", btn.dataset.dept === dept);
      });
      loadReport();
    }

    function toggleTechnicalVisibility() {
      const visible = document.getElementById("toggleTech").checked;
      document.getElementById("techSection").style.display = visible ? "block" : "none";
    }

    async function loadReport() {
      const res = await fetch(`/api/v1/reports/double-layer/quick?department=${currentDept}`, {
        headers: authHeaders(),
      });
      const outEl = document.getElementById("actionOutput");
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        outEl.textContent = JSON.stringify(err, null, 2);
        return;
      }
      const data = await res.json();
      const risk = data.executive_layer.risk_level || "medium";
      const badge = document.getElementById("riskBadge");
      badge.textContent = `Riesgo: ${risk}`;
      badge.className = `badge ${risk}`;

      document.getElementById("execHeadline").textContent = data.executive_layer.headline;
      document.getElementById("execSummary").textContent = data.executive_layer.summary;

      const actionsUl = document.getElementById("execActions");
      actionsUl.innerHTML = "";
      (data.executive_layer.recommended_actions || []).forEach((act) => {
        const li = document.createElement("li");
        li.textContent = act;
        actionsUl.appendChild(li);
      });

      const metricsEl = document.getElementById("techMetrics");
      metricsEl.innerHTML = "";
      (data.technical_layer.metrics || []).forEach((m) => {
        const div = document.createElement("div");
        div.className = "metric-box";
        div.textContent = `${m.label} (${m.key}): ${m.value} | Regla: ${m.formula_or_rule} | Origen: ${m.source_system}`;
        metricsEl.appendChild(div);
      });

      const anomalies = data.technical_layer.anomalies || [];
      document.getElementById("techAnomalies").textContent =
        anomalies.length ? `Anomalías detectadas: ${anomalies.join(" · ")}` : "Sin anomalías críticas reportadas.";
      document.getElementById("techExports").textContent =
        `Formatos listos para exportar: ${(data.technical_layer.export_targets || []).join(", ")}`;
    }

    async function downloadReport(fmt) {
      const endpoint = fmt === "xlsx"
        ? `/api/v1/reports/double-layer/export.xlsx?department=${currentDept}`
        : `/api/v1/reports/double-layer/export.csv?department=${currentDept}`;
      const res = await fetch(endpoint, { headers: authHeaders() });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        document.getElementById("actionOutput").textContent = JSON.stringify(err, null, 2);
        return;
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `quorix_${currentDept}_reporte.${fmt}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      loadAudit();
    }

    async function loadConnectors() {
      const grid = document.getElementById("connectorsGrid");
      const res = await fetch("/api/v1/connectors/status", { headers: authHeaders() });
      grid.innerHTML = "";
      if (!res.ok) {
        grid.innerHTML = `<div class="muted">Sin permiso para ver conectores con el rol actual.</div>`;
        return;
      }
      const list = await res.json();
      list.forEach((c) => {
        const card = document.createElement("div");
        card.className = "conn-card";
        card.innerHTML = `
          <div style="font-weight: 700;">${c.display_name}</div>
          <div class="muted" style="margin-top: 4px;">Estado: ${c.connected ? "Conectado / Listo" : "Desconectado"}</div>
          <div class="muted">Lectura: ${c.supports_read ? "Sí" : "No"} · Escritura: ${c.supports_write ? "Sí" : "No"} · Exportación: ${c.supports_export ? "Sí" : "No"}</div>
        `;
        grid.appendChild(card);
      });
    }

    async function loadExecutions() {
      const tbody = document.getElementById("executionsTableBody");
      const statusEl = document.getElementById("executionsStatus");
      const res = await fetch("/api/v1/flows/executions", { headers: authHeaders() });
      tbody.innerHTML = "";
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        statusEl.textContent = err.detail || "Sin permiso para ver ejecuciones con este rol.";
        return;
      }
      const list = await res.json();
      const pendingCount = list.filter((item) => item.status === "pending_approval").length;
      statusEl.textContent = `${list.length} ejecución(es) registrada(s) · ${pendingCount} pendiente(s) de aprobación.`;
      list.slice().reverse().forEach((item) => {
        const tr = document.createElement("tr");
        const canApprove = item.status === "pending_approval";
        const actionCell = canApprove
          ? `<button class="primary" onclick="approveExecution('${item.execution_id}')">Aprobar</button>`
          : `<span class="muted">${item.sync_status || "Listo"}</span>`;
        tr.innerHTML = `
          <td><code>${item.execution_id}</code></td>
          <td>${item.flow_name}</td>
          <td>${item.flow_type} · ${Number(item.amount || 0).toFixed(2)}</td>
          <td><strong>${item.status}</strong></td>
          <td>${actionCell}</td>
        `;
        tbody.appendChild(tr);
      });
    }

    async function approveExecution(executionId) {
      const res = await fetch(`/api/v1/flows/${executionId}/approve`, {
        method: "POST",
        headers: authHeaders(),
      });
      const data = await res.json().catch(() => ({}));
      document.getElementById("actionOutput").textContent = JSON.stringify(data, null, 2);
      loadExecutions();
      loadAudit();
    }

    async function runFlow() {
      const body = {
        flow_name: document.getElementById("flowName").value || "sync_resumen_ejecutivo",
        flow_type: document.getElementById("flowType").value,
        amount: Number(document.getElementById("flowAmount").value || 0),
        approve_if_required: false,
      };
      const res = await fetch("/api/v1/flows/execute", {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify(body),
      });
      const data = await res.json().catch(() => ({}));
      document.getElementById("actionOutput").textContent = JSON.stringify(data, null, 2);
      loadExecutions();
      loadAudit();
    }

    async function loadAudit() {
      const tbody = document.getElementById("auditTableBody");
      const statusEl = document.getElementById("auditStatus");
      const filterVal = document.getElementById("outcomeFilter").value;
      const res = await fetch("/api/v1/audit/events", { headers: authHeaders() });
      tbody.innerHTML = "";
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        statusEl.textContent = err.detail || "Acceso restringido a auditoría para este rol.";
        return;
      }
      const events = await res.json();
      const filtered = filterVal ? events.filter((e) => e.outcome === filterVal) : events;
      statusEl.textContent = `Mostrando ${filtered.length} evento(s) auditado(s) de la organización.`;
      filtered.slice().reverse().forEach((ev) => {
        const tr = document.createElement("tr");
        const outcomeClass = ev.outcome === "denied" ? "outcome-denied" : "outcome-allowed";
        tr.innerHTML = `
          <td>${ev.timestamp}</td>
          <td>${ev.user_id} (${ev.role})</td>
          <td>${ev.action}</td>
          <td>${ev.resource}</td>
          <td class="${outcomeClass}">${ev.outcome}</td>
        `;
        tbody.appendChild(tr);
      });
    }

    function refreshAll() {
      loadReport();
      loadConnectors();
      loadExecutions();
      loadAudit();
    }

    refreshAll();
  </script>
</body>
</html>
"""


@router.get("/health")
def health_check() -> dict[str, str]:
    """Verifica que el servicio esté activo y respondiendo."""
    return {"status": "ok", "service": "quorix-backend"}


@router.get("/me/permissions")
def get_my_permissions(actor: ActorContext = Depends(get_actor_context)) -> dict:
    """Devuelve la identidad activa, organización y permisos asignados."""
    from app.core.security import ROLE_PERMISSIONS

    return {
        "user_id": actor.user_id,
        "org_id": actor.org_id,
        "role": actor.role.value,
        "department": actor.department,
        "permissions": sorted(ROLE_PERMISSIONS.get(actor.role, set())),
    }


@router.post("/flows/execute", response_model=FlowExecutionResult)
def execute_flow(
    payload: FlowActionRequest,
    actor: ActorContext = Depends(get_actor_context),
) -> FlowExecutionResult:
    """Ejecuta o evalúa un flujo protegido por RBAC, reglas de umbral y auditoría."""
    required_permission = "flows:execute"
    if not has_permission(actor.role, required_permission):
        audit_logger.record(
            actor=actor,
            action=required_permission,
            resource=f"flow:{payload.flow_name}",
            outcome="denied",
            metadata={"flow_type": payload.flow_type, "amount": payload.amount},
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Acción denegada para el rol '{actor.role.value}'. El intento quedó auditado.",
        )

    policy = flow_engine.get_policy(payload.flow_type)
    needs_approval = payload.amount > policy.requires_approval_above_amount
    can_approve = has_permission(actor.role, "flows:approve")

    if needs_approval and payload.approve_if_required and not can_approve:
        audit_logger.record(
            actor=actor,
            action="flows:approve",
            resource=f"flow:{payload.flow_name}",
            outcome="denied",
            metadata={"amount": payload.amount, "threshold": policy.requires_approval_above_amount},
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tu rol no tiene permiso 'flows:approve' para autorizar este monto.",
        )

    effective_approval = bool(payload.approve_if_required and can_approve)
    result = flow_engine.run(
        org_id=actor.org_id,
        flow_name=payload.flow_name,
        flow_type=payload.flow_type,
        amount=payload.amount,
        target_provider=payload.target_provider,
        idempotency_key=payload.idempotency_key,
        approve_if_required=effective_approval,
        payload=payload.payload,
    )

    audit_logger.record(
        actor=actor,
        action=required_permission,
        resource=f"flow:{payload.flow_name}",
        outcome="allowed",
        metadata={
            "execution_id": result.execution_id,
            "status": result.status.value,
            "amount": payload.amount,
            "target_provider": result.target_provider.value,
        },
    )
    return result


@router.get("/flows/executions", response_model=list[FlowExecutionResult])
def list_flow_executions(actor: ActorContext = Depends(get_actor_context)) -> list[FlowExecutionResult]:
    """Consulta las ejecuciones de flujos aisladas por organización."""
    required_permission = "flows:read"
    if not has_permission(actor.role, required_permission):
        audit_logger.record(
            actor=actor,
            action=required_permission,
            resource="flows:executions",
            outcome="denied",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permiso para consultar flujos en esta organización.",
        )

    audit_logger.record(
        actor=actor,
        action=required_permission,
        resource="flows:executions",
        outcome="allowed",
    )
    return flow_engine.list_by_org(actor.org_id)


@router.get("/audit/events", response_model=list[AuditEvent])
def get_audit_events(
    outcome: Optional[str] = None,
    action: Optional[str] = None,
    actor: ActorContext = Depends(get_actor_context),
) -> list[AuditEvent]:
    """Consulta la bitácora de auditoría aislada por organización (org_id)."""
    required_permission = "audit:read"
    if not has_permission(actor.role, required_permission):
        audit_logger.record(
            actor=actor,
            action=required_permission,
            resource="audit_log",
            outcome="denied",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo roles autorizados (como 'owner') pueden consultar la auditoría.",
        )

    audit_logger.record(
        actor=actor,
        action=required_permission,
        resource="audit_log",
        outcome="allowed",
    )
    events = audit_logger.list_by_org(actor.org_id)
    if outcome:
        events = [ev for ev in events if ev.outcome == outcome]
    if action:
        events = [ev for ev in events if ev.action == action]
    return events


@router.post("/reports/double-layer", response_model=DoubleLayerReport)
def generate_double_layer_report(
    payload: ReportGenerateRequest,
    actor: ActorContext = Depends(get_actor_context),
) -> DoubleLayerReport:
    """Genera un informe de doble capa (clara + técnica) protegido por RBAC y auditado."""
    required_permission = "reports:read"
    if not has_permission(actor.role, required_permission):
        audit_logger.record(
            actor=actor,
            action=required_permission,
            resource=f"report:{payload.department.value}",
            outcome="denied",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permiso para generar informes en esta organización.",
        )

    report = report_engine.generate(
        org_id=actor.org_id,
        department=payload.department,
        industry_profile=payload.industry_profile,
        snapshot=payload.snapshot,
    )
    audit_logger.record(
        actor=actor,
        action=required_permission,
        resource=f"report:{payload.department.value}",
        outcome="allowed",
        metadata={"report_id": report.report_id, "industry_profile": payload.industry_profile},
    )
    return report


@router.get("/reports/double-layer/quick", response_model=DoubleLayerReport)
def quick_double_layer_report(
    department: Department = Query(default=Department.FINANCE),
    industry_profile: str = Query(default="universal"),
    actor: ActorContext = Depends(get_actor_context),
) -> DoubleLayerReport:
    """Atajo de consulta rápida a un clic para un departamento."""
    return generate_double_layer_report(
        payload=ReportGenerateRequest(department=department, industry_profile=industry_profile),
        actor=actor,
    )


@router.get("/reports/double-layer/export.csv")
def export_double_layer_report_csv(
    department: Department = Query(default=Department.FINANCE),
    industry_profile: str = Query(default="universal"),
    actor: ActorContext = Depends(get_actor_context),
) -> StreamingResponse:
    """Exporta un informe de doble capa en formato CSV protegido por RBAC y auditado."""
    required_permission = "reports:read"
    if not has_permission(actor.role, required_permission):
        audit_logger.record(
            actor=actor,
            action=required_permission,
            resource=f"report_export_csv:{department.value}",
            outcome="denied",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permiso para exportar informes en esta organización.",
        )

    report = report_engine.generate(
        org_id=actor.org_id,
        department=department,
        industry_profile=industry_profile,
    )
    audit_logger.record(
        actor=actor,
        action=required_permission,
        resource=f"report_export_csv:{department.value}",
        outcome="allowed",
        metadata={"report_id": report.report_id, "format": "csv"},
    )

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        "report_id", "generated_at", "org_id", "department", "industry_profile",
        "risk_level", "headline", "metric_key", "metric_label", "metric_value",
        "formula_or_rule", "source_system", "anomalies",
    ])
    writer.writerows(_build_report_rows(report))
    buffer.seek(0)
    filename = f"quorix_{department.value}_{report.report_id}.csv"
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/reports/double-layer/export.xlsx")
def export_double_layer_report_xlsx(
    department: Department = Query(default=Department.FINANCE),
    industry_profile: str = Query(default="universal"),
    actor: ActorContext = Depends(get_actor_context),
) -> StreamingResponse:
    """Exporta un informe de doble capa en formato XLSX protegido por RBAC y auditado."""
    required_permission = "reports:read"
    if not has_permission(actor.role, required_permission):
        audit_logger.record(
            actor=actor,
            action=required_permission,
            resource=f"report_export_xlsx:{department.value}",
            outcome="denied",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permiso para exportar informes en esta organización.",
        )

    report = report_engine.generate(
        org_id=actor.org_id,
        department=department,
        industry_profile=industry_profile,
    )
    audit_logger.record(
        actor=actor,
        action=required_permission,
        resource=f"report_export_xlsx:{department.value}",
        outcome="allowed",
        metadata={"report_id": report.report_id, "format": "xlsx"},
    )

    wb = Workbook()
    ws = wb.active
    ws.title = "Informe_Doble_Capa"
    ws.append([
        "report_id", "generated_at", "org_id", "department", "industry_profile",
        "risk_level", "headline", "metric_key", "metric_label", "metric_value",
        "formula_or_rule", "source_system", "anomalies",
    ])
    for row in _build_report_rows(report):
        ws.append(row)

    out_stream = io.BytesIO()
    wb.save(out_stream)
    out_stream.seek(0)
    filename = f"quorix_{department.value}_{report.report_id}.xlsx"
    return StreamingResponse(
        out_stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/connectors/status", response_model=list[ConnectorStatus])
def list_connectors_status(actor: ActorContext = Depends(get_actor_context)) -> list[ConnectorStatus]:
    """Devuelve el estado de los conectores Microsoft 365, Google Workspace, Power BI y Office."""
    required_permission = "connectors:manage"
    if not has_permission(actor.role, required_permission):
        audit_logger.record(
            actor=actor,
            action=required_permission,
            resource="connectors:status",
            outcome="denied",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permiso para consultar el estado de conectores.",
        )

    audit_logger.record(
        actor=actor,
        action=required_permission,
        resource="connectors:status",
        outcome="allowed",
    )
    return connector_registry.list_statuses(actor.org_id)


@router.post("/connectors/sync", response_model=SyncResult)
def sync_connector(
    payload: ConnectorSyncRequest,
    actor: ActorContext = Depends(get_actor_context),
) -> SyncResult:
    """Ejecuta una sincronización idempotente y auditada con un conector externo."""
    required_permission = "connectors:manage"
    if not has_permission(actor.role, required_permission):
        audit_logger.record(
            actor=actor,
            action=required_permission,
            resource=f"connector:{payload.provider.value}",
            outcome="denied",
            metadata={"idempotency_key": payload.idempotency_key},
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permiso para sincronizar conectores.",
        )

    connector = connector_registry.get(payload.provider)
    result = connector.sync(
        org_id=actor.org_id,
        operation=payload.operation,
        idempotency_key=payload.idempotency_key,
        payload=payload.payload,
    )
    audit_logger.record(
        actor=actor,
        action=required_permission,
        resource=f"connector:{payload.provider.value}",
        outcome="allowed",
        metadata={
            "operation": payload.operation,
            "idempotency_key": payload.idempotency_key,
            "sync_status": result.status,
        },
    )
    return result


@router.post("/flows/{execution_id}/approve", response_model=FlowExecutionResult)
def approve_flow(
    execution_id: str,
    actor: ActorContext = Depends(get_actor_context),
) -> FlowExecutionResult:
    """Aprueba un flujo pendiente protegido por RBAC ('flows:approve') y auditoría."""
    required_permission = "flows:approve"
    if not has_permission(actor.role, required_permission):
        audit_logger.record(
            actor=actor,
            action=required_permission,
            resource=f"flow_approval:{execution_id}",
            outcome="denied",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permiso 'flows:approve' para aprobar este flujo.",
        )

    updated = flow_engine.approve_execution(org_id=actor.org_id, execution_id=execution_id)
    if not updated:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Flujo no encontrado en tu organización.",
        )

    audit_logger.record(
        actor=actor,
        action=required_permission,
        resource=f"flow_approval:{execution_id}",
        outcome="allowed",
        metadata={"execution_id": execution_id, "new_status": updated.status.value},
    )
    return updated
