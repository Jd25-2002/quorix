    function escapeHtml(val) {
      return String(val ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
    }

    async function safeReadJson(res) {
      const text = await res.text();
      if (!text) return {};
      try {
        return JSON.parse(text);
      } catch (_) {
        return { detail: text };
      }
    }

    function getActiveOrgSafe() {
      return (typeof activeOrg !== "undefined" && activeOrg) ? String(activeOrg) : "org_demo";
    }

    function getApiHeadersSafe() {
      const base = (typeof apiHeaders === "function") ? apiHeaders() : {};
      return Object.assign({ "Content-Type": "application/json" }, base);
    }

    async function refreshViewsSafe() {
      if (typeof refreshAllViews === "function") {
        await refreshAllViews();
      }
    }

    async function populateEmployeeSelectById(selectId) {
      const sel = document.getElementById(selectId);
      if (!sel) return;
      const org = getActiveOrgSafe();
      try {
        const res = await fetch("/api/v1/erp/co/hr/employees?org_id=" + encodeURIComponent(org));
        const data = await safeReadJson(res);
        if (!res.ok) {
          sel.innerHTML = '<option value="">Error cargando colaboradores</option>';
          return;
        }
        const emps = Array.isArray(data.employees) ? data.employees : [];
        if (!emps.length) {
          sel.innerHTML = '<option value="">Sin colaboradores activos (vincula uno primero)</option>';
          return;
        }
        const prevVal = sel.value;
        sel.innerHTML = emps.map(function (e) {
          return '<option value="' + escapeHtml(e.employee_id) + '">' +
            escapeHtml(e.full_name) + " · CC " + escapeHtml(e.doc_number) +
            " (" + escapeHtml(e.employee_id) + ")</option>";
        }).join("");
        if (prevVal && emps.some(function (e) { return e.employee_id === prevVal; })) {
          sel.value = prevVal;
        }
      } catch (_) {
        sel.innerHTML = '<option value="">No se pudo consultar colaboradores</option>';
      }
    }

    async function populateHrEmployeeSelect() {
      await populateEmployeeSelectById("fHrSupportEmp");
    }

    async function renderSupportsList(filterEmpId) {
      const listEl = document.getElementById("areaRecordsList");
      if (!listEl) return;
      const org = getActiveOrgSafe();
      const url = filterEmpId
        ? "/api/v1/erp/co/hr/supports?org_id=" + encodeURIComponent(org) + "&employee_id=" + encodeURIComponent(filterEmpId)
        : "/api/v1/erp/co/hr/supports?org_id=" + encodeURIComponent(org);
      try {
        const res = await fetch(url);
        const data = await safeReadJson(res);
        if (!res.ok) {
          listEl.innerHTML = '<div class="item" style="color:#b91c1c;"><b>Error:</b> ' + escapeHtml(data.detail || ("HTTP " + res.status)) + "</div>";
          return;
        }
        const sups = Array.isArray(data.supports) ? data.supports : [];
        if (!sups.length) {
          listEl.innerHTML = '<div class="muted">No hay soportes cargados aún para este criterio.</div>';
          return;
        }
        listEl.innerHTML = sups.map(function (s) {
          return '<div class="item"><b>' + escapeHtml(s.support_id) + "</b> · <b>" +
            escapeHtml(s.doc_type) + "</b> · " + escapeHtml(s.full_name || s.employee_id) +
            " (CC " + escapeHtml(s.doc_number || "-") + " · <code>" + escapeHtml(s.employee_id) +
            "</code>) · Ref: <b>" + escapeHtml(s.file_ref) +
            '</b> · <span class="muted">' + escapeHtml(s.created_at) + "</span></div>";
        }).join("");
      } catch (err) {
        listEl.innerHTML = '<div class="item" style="color:#b91c1c;"><b>Error de red:</b> ' + escapeHtml(err && err.message ? err.message : err) + "</div>";
      }
    }

    function handleHrSupportFileChange(inputEl) {
      const refEl = document.getElementById("fHrFileRef");
      if (!inputEl || !inputEl.files || !inputEl.files.length || !refEl) return;
      const f = inputEl.files[0];
      refEl.value = f.name + " (" + Math.max(1, Math.round(f.size / 1024)) + " KB)";
    }

    async function populateHrShiftEmployeeSelect() {
      await populateEmployeeSelectById("fHrShiftEmp");
    }

    async function renderShiftsAttendanceList(branchCode) {
      const listEl = document.getElementById("areaRecordsList");
      if (!listEl) return;
      const org = getActiveOrgSafe();
      const url = branchCode
        ? "/api/v1/erp/co/hr/shifts-attendance?org_id=" + encodeURIComponent(org) + "&branch_code=" + encodeURIComponent(branchCode)
        : "/api/v1/erp/co/hr/shifts-attendance?org_id=" + encodeURIComponent(org);
      try {
        const res = await fetch(url);
        const data = await safeReadJson(res);
        if (!res.ok) {
          listEl.innerHTML = '<div class="item" style="color:#b91c1c;"><b>Error:</b> ' + escapeHtml(data.detail || ("HTTP " + res.status)) + "</div>";
          return;
        }
        const recs = Array.isArray(data.records) ? data.records : [];
        if (!recs.length) {
          listEl.innerHTML = '<div class="muted">No hay registros de turnos, asistencia o horas extra aún.</div>';
          return;
        }
        listEl.innerHTML = recs.map(function (r) {
          const notesHtml = r.notes ? " · <i>" + escapeHtml(r.notes) + "</i>" : "";
          return '<div class="item"><b>' + escapeHtml(r.record_id) + "</b> · <b>" +
            escapeHtml(r.record_kind) + "</b> · " + escapeHtml(r.full_name || r.employee_id) +
            " (CC " + escapeHtml(r.doc_number || "-") + " · <code>" + escapeHtml(r.employee_id) +
            "</code>) · Periodo: <b>" + escapeHtml(r.week_or_date) + "</b> · <b>" +
            escapeHtml(r.hours_val) + "h</b> · Sede <b>" + escapeHtml(r.branch_code) + "</b>" + notesHtml + "</div>";
        }).join("");
      } catch (err) {
        listEl.innerHTML = '<div class="item" style="color:#b91c1c;"><b>Error de red:</b> ' + escapeHtml(err && err.message ? err.message : err) + "</div>";
      }
    }

    async function populateHrLeaveEmployeeSelect() {
      await populateEmployeeSelectById("fHrLeaveEmp");
    }

    async function renderLeaveEvaluationsList() {
      const listEl = document.getElementById("areaRecordsList");
      if (!listEl) return;
      const org = getActiveOrgSafe();
      try {
        const res = await fetch("/api/v1/erp/co/hr/leave-evaluations?org_id=" + encodeURIComponent(org));
        const data = await safeReadJson(res);
        if (!res.ok) {
          listEl.innerHTML = '<div class="item" style="color:#b91c1c;"><b>Error:</b> ' + escapeHtml(data.detail || ("HTTP " + res.status)) + "</div>";
          return;
        }
        const items = Array.isArray(data.items) ? data.items : [];
        if (!items.length) {
          listEl.innerHTML = '<div class="muted">No hay vacaciones, licencias ni evaluaciones registradas aún.</div>';
          return;
        }
        listEl.innerHTML = items.map(function (it) {
          const det = it.detail || {};
          const notesHtml = det.notes ? " · <i>" + escapeHtml(det.notes) + "</i>" : "";
          return '<div class="item"><b>' + escapeHtml(it.request_id) + "</b> · <b>" +
            escapeHtml(it.kind) + "</b> · <b>" + escapeHtml(it.status) + "</b> · " +
            escapeHtml(it.full_name || it.employee_id) + " (CC " + escapeHtml(it.doc_number || "-") +
            " · <code>" + escapeHtml(it.employee_id) + "</code>) · Valor: <b>" +
            escapeHtml(det.days_or_score ?? 0) + "</b>" + notesHtml + "</div>";
        }).join("");
      } catch (err) {
        listEl.innerHTML = '<div class="item" style="color:#b91c1c;"><b>Error de red:</b> ' + escapeHtml(err && err.message ? err.message : err) + "</div>";
      }
    }

    async function renderHrStrategicSummary(branchCode) {
      const listEl = document.getElementById("areaRecordsList");
      if (!listEl) return;
      const org = getActiveOrgSafe();
      const url = branchCode
        ? "/api/v1/erp/co/hr/strategic-summary?org_id=" + encodeURIComponent(org) + "&branch_code=" + encodeURIComponent(branchCode)
        : "/api/v1/erp/co/hr/strategic-summary?org_id=" + encodeURIComponent(org);
      try {
        const res = await fetch(url);
        const data = await safeReadJson(res);
        if (!res.ok) {
          listEl.innerHTML = '<div class="item" style="color:#b91c1c;"><b>Error:</b> ' + escapeHtml(data.detail || ("HTTP " + res.status)) + "</div>";
          return;
        }
        listEl.innerHTML =
          '<div class="item">' +
          "<b>Sede:</b> " + escapeHtml(data.branch_code || "ALL") +
          " · <b>Headcount activo:</b> " + escapeHtml(data.active_headcount ?? 0) +
          " · <b>Soportes:</b> " + escapeHtml(data.uploaded_supports ?? 0) +
          " · <b>Horas registradas:</b> " + escapeHtml(data.logged_shift_hours ?? 0) + "h<br/>" +
          "<b>Nómina acumulada:</b> $" + Number(data.accumulated_payroll_cop || 0).toLocaleString("es-CO") + " COP" +
          " · <b>Presupuesto mensual:</b> $" + Number(data.monthly_budget_cop || 0).toLocaleString("es-CO") + " COP<br/>" +
          "<b>Riesgo rotación:</b> " + escapeHtml(data.turnover_risk_pct ?? 0) + "%" +
          " · <b>Índice productividad:</b> " + escapeHtml(data.productivity_index ?? 0) +
          "</div>";
      } catch (err) {
        listEl.innerHTML = '<div class="item" style="color:#b91c1c;"><b>Error de red:</b> ' + escapeHtml(err && err.message ? err.message : err) + "</div>";
      }
    }

    function renderPayrollRunsList(lastRunData) {
      const listEl = document.getElementById("areaRecordsList");
      if (!listEl) return;
      if (!lastRunData) {
        listEl.innerHTML = '<div class="muted">Completa los parámetros y ejecuta la liquidación para generar <code>tx_group_id</code> y su empalme contable/BI.</div>';
        return;
      }
      const s = lastRunData.summary || {};
      const replayTag = lastRunData.idempotent_replay ? " · <b>Replay idempotente</b>" : "";
      listEl.innerHTML =
        '<div class="item">' +
        "<b>" + escapeHtml(lastRunData.run_id || "") + "</b> · TxGroup: <code>" + escapeHtml(lastRunData.tx_group_id || "") + "</code>" + replayTag + "<br/>" +
        "Sede <b>" + escapeHtml(s.branch_code || "") + "</b> · Periodo <b>" + escapeHtml(s.period_label || "") + "</b> · Activos: <b>" + escapeHtml(s.active_employees ?? 0) + "</b><br/>" +
        "Base: <b>$" + Number(s.total_base_cop || 0).toLocaleString("es-CO") + "</b> · " +
        "Extras: <b>$" + Number(s.overtime_cop || 0).toLocaleString("es-CO") + "</b> · " +
        "Comisiones: <b>$" + Number(s.commissions_cop || 0).toLocaleString("es-CO") + "</b> · " +
        "Total: <b>$" + Number(s.total_payroll_cop || 0).toLocaleString("es-CO") + " COP</b>" +
        "</div>";
    }

    function renderAreaForm() {
      const areas = (typeof AREAS_DATA !== "undefined" && Array.isArray(AREAS_DATA)) ? AREAS_DATA : [];
      const areaIdx = (typeof selAreaIdx !== "undefined") ? selAreaIdx : 0;
      const lvl = (typeof selLevel !== "undefined") ? selLevel : "Operativo";
      const fn = (typeof selFn !== "undefined") ? selFn : "";
      const a = areas[areaIdx] || areas[0] || { key: "hr", name: "01. Talento Humano y Nómina" };

      const titleEl = document.getElementById("areaTitle");
      const descEl = document.getElementById("areaDesc");
      const badgeEl = document.getElementById("levelBadge");
      const dynEl = document.getElementById("areaDynamicFields");
      if (titleEl) titleEl.textContent = a.name + " · " + fn;
      if (descEl) descEl.textContent = "Nivel " + lvl + " · Completa y guarda para impactar registros, finanzas/stock y bitácora.";
      if (badgeEl) badgeEl.textContent = "Nivel: " + lvl;
      if (!dynEl) return;

      if (a.key === "hr" && fn === "Ingresos y Vinculación de Personal") {
        const todayIso = new Date().toISOString().slice(0, 10);
        dynEl.innerHTML =
          '<div class="field"><label>Nombre completo</label><input id="fHrFullName" value="Juan Camilo Pérez" /></div>' +
          '<div class="field"><label>Cédula / Documento</label><input id="fHrDoc" value="1012345678" /></div>' +
          '<div class="field"><label>Correo electrónico</label><input id="fHrEmail" value="jc.perez@quorix.com.co" /></div>' +
          '<div class="field"><label>Cargo</label><input id="fHrRole" value="Asesor Comercial / POS" /></div>' +
          '<div class="field"><label>Tipo de contrato</label><select id="fHrContract">' +
            '<option value="Término Indefinido">Término Indefinido</option>' +
            '<option value="Término Fijo">Término Fijo</option>' +
            '<option value="Obra o Labor">Obra o Labor</option>' +
            '<option value="Aprendizaje">Aprendizaje</option>' +
          "</select></div>" +
          '<div class="field"><label>Fecha de ingreso</label><input id="fHrStartDate" type="date" value="' + todayIso + '" /></div>' +
          '<div class="field"><label>Sucursal</label><input id="fHrBranch" value="SUC-01" /></div>' +
          '<div class="field"><label>Salario base ($ COP)</label><input id="fHrSalary" type="number" value="2400000" min="1" /></div>';
        return;
      }

      if (a.key === "hr" && fn === "Subir soportes (fotocédula, contrato, hoja de vida)") {
        dynEl.innerHTML =
          '<div class="field"><label>Colaborador (ID o Cédula)</label><select id="fHrSupportEmp"><option value="">Cargando colaboradores...</option></select></div>' +
          '<div class="field"><label>Tipo de soporte</label><select id="fHrDocType">' +
            '<option value="FOTOCEDULA">Fotocédula</option>' +
            '<option value="CONTRATO">Contrato</option>' +
            '<option value="HOJA_DE_VIDA">Hoja de vida</option>' +
          "</select></div>" +
          '<div class="field"><label>Archivo soporte</label><input id="fHrFileInput" type="file" accept=".pdf,.png,.jpg,.jpeg,.doc,.docx" onchange="handleHrSupportFileChange(this)" /></div>' +
          '<div class="field"><label>Referencia / Hash / Nombre archivo</label><input id="fHrFileRef" value="soporte_contrato_1012345678.pdf" /></div>';
        populateHrEmployeeSelect();
        renderSupportsList();
        return;
      }

      if (a.key === "hr" && (fn === "Gestión de Asistencia y Horas Extra" || fn === "Registro de Turnos Semanales")) {
        const isShift = fn === "Registro de Turnos Semanales";
        const defaultKind = isShift ? "TURNO_SEMANAL" : "HORAS_EXTRA";
        const defaultHours = isShift ? "44" : "4";
        const defaultNotes = isShift ? "Turno comercial caja y piso" : "Cierre de inventario y soporte POS";
        dynEl.innerHTML =
          '<div class="field"><label>Colaborador (ID o Cédula)</label><select id="fHrShiftEmp"><option value="">Cargando colaboradores...</option></select></div>' +
          '<div class="field"><label>Tipo de registro</label><select id="fHrShiftKind">' +
            '<option value="TURNO_SEMANAL"' + (defaultKind === "TURNO_SEMANAL" ? " selected" : "") + ">Turno semanal</option>" +
            '<option value="ASISTENCIA"' + (defaultKind === "ASISTENCIA" ? " selected" : "") + ">Asistencia</option>" +
            '<option value="HORAS_EXTRA"' + (defaultKind === "HORAS_EXTRA" ? " selected" : "") + ">Horas extra</option>" +
          "</select></div>" +
          '<div class="field"><label>Semana o Fecha</label><input id="fHrWeekOrDate" value="2026-W51" /></div>' +
          '<div class="field"><label>Horas</label><input id="fHrHours" type="number" step="0.5" min="0" value="' + defaultHours + '" /></div>' +
          '<div class="field"><label>Sucursal</label><input id="fHrShiftBranch" value="SUC-01" /></div>' +
          '<div class="field"><label>Observaciones</label><input id="fHrShiftNotes" value="' + defaultNotes + '" /></div>';
        populateHrShiftEmployeeSelect();
        renderShiftsAttendanceList();
        return;
      }

      if (a.key === "hr" && (fn === "Cálculo de Nómina y Comisiones de Venta" || fn === "Nómina y Comisiones")) {
        const idemDefault = "pay_" + new Date().toISOString().slice(0, 10).replace(/-/g, "") + "_" + Math.random().toString(36).slice(2, 7);
        dynEl.innerHTML =
          '<div class="field"><label>Sucursal</label><input id="fHrPayBranch" value="SUC-01" /></div>' +
          '<div class="field"><label>Periodo</label><input id="fHrPayPeriod" value="2026-12-Q1" /></div>' +
          '<div class="field"><label>Horas extra</label><input id="fHrPayOtHours" type="number" min="0" step="0.5" value="0" /></div>' +
          '<div class="field"><label>Tarifa hora extra ($ COP)</label><input id="fHrPayOtRate" type="number" min="0" value="12000" /></div>' +
          '<div class="field"><label>Comisiones de ventas ($ COP)</label><input id="fHrPayCommissions" type="number" min="0" value="0" /></div>' +
          '<div class="field"><label>Idempotency Key</label><input id="fHrPayIdem" value="' + idemDefault + '" /></div>';
        renderPayrollRunsList();
        return;
      }

      if (a.key === "hr" && (fn === "Vacaciones, Licencias y Evaluaciones" || fn === "Vacaciones y Evaluaciones")) {
        dynEl.innerHTML =
          '<div class="field"><label>Colaborador (ID o Cédula)</label><select id="fHrLeaveEmp"><option value="">Cargando colaboradores...</option></select></div>' +
          '<div class="field"><label>Tipo</label><select id="fHrLeaveKind">' +
            '<option value="VACACIONES">Vacaciones</option>' +
            '<option value="LICENCIA">Licencia</option>' +
            '<option value="EVALUACION">Evaluación</option>' +
          "</select></div>" +
          '<div class="field"><label>Estado</label><select id="fHrLeaveStatus">' +
            '<option value="APPROVED">Aprobado</option>' +
            '<option value="PENDING">Pendiente</option>' +
          "</select></div>" +
          '<div class="field"><label>Días o Puntaje</label><input id="fHrLeaveVal" type="number" step="0.5" value="5" /></div>' +
          '<div class="field"><label>Observaciones</label><input id="fHrLeaveNotes" value="Solicitud revisada por RR. HH." /></div>';
        populateHrLeaveEmployeeSelect();
        renderLeaveEvaluationsList();
        return;
      }

      if (a.key === "hr" && (fn === "Resumen Estratégico RR.HH." || fn === "Rotación, Presupuesto y Productividad")) {
        dynEl.innerHTML =
          '<div class="field"><label>Sucursal (vacío = todas)</label><input id="fHrSumBranch" value="SUC-01" /></div>';
        renderHrStrategicSummary("SUC-01");
        return;
      }

      const partyDefault = a.key === "hr" ? "Juan Camilo Pérez" : "Cliente / Proveedor Retail";
      const skuDefault = a.key === "hr" ? "Analista de Operaciones" : "SKU-RET-001";
      const amtDefault = a.key === "hr" ? "2400000" : "350000";
      dynEl.innerHTML =
        '<div class="field"><label>Persona / Tercero / Cliente</label><input id="fParty" value="' + partyDefault + '" /></div>' +
        '<div class="field"><label>Cédula / NIT / Referencia</label><input id="fNit" value="1012345678" /></div>' +
        '<div class="field"><label>Cargo / SKU / Ítem</label><input id="fSku" value="' + skuDefault + '" /></div>' +
        '<div class="field"><label>Bodega / Sede / Área</label><input id="fLoc" value="Sede Principal · Bodega Central" /></div>' +
        '<div class="field"><label>Cantidad / Unidades</label><input id="fQty" type="number" value="1" min="0" /></div>' +
        '<div class="field"><label>Valor ($ COP)</label><input id="fAmount" type="number" value="' + amtDefault + '" min="0" /></div>';
    }

    var _hrActionBusy = false;

    async function submitAreaAction(btnEl) {
      if (_hrActionBusy) return;
      _hrActionBusy = true;
      if (btnEl) btnEl.disabled = true;

      try {
        const areas = (typeof AREAS_DATA !== "undefined" && Array.isArray(AREAS_DATA)) ? AREAS_DATA : [];
        const areaIdx = (typeof selAreaIdx !== "undefined") ? selAreaIdx : 0;
        const lvl = (typeof selLevel !== "undefined") ? selLevel : "Operativo";
        const fn = (typeof selFn !== "undefined") ? selFn : "";
        const a = areas[areaIdx] || areas[0] || { key: "hr", name: "01. Talento Humano y Nómina" };
        const org = getActiveOrgSafe();
        const headers = getApiHeadersSafe();
        const listEl = document.getElementById("areaRecordsList");

        if (a.key === "hr" && fn === "Ingresos y Vinculación de Personal") {
          const branchCode = (document.getElementById("fHrBranch")?.value || "SUC-01").trim();
          const fullName = (document.getElementById("fHrFullName")?.value || "").trim();
          const docNumber = (document.getElementById("fHrDoc")?.value || "").trim();
          const salary = Number(document.getElementById("fHrSalary")?.value || 0);
          if (!fullName || !docNumber || !(salary > 0)) {
            if (listEl) listEl.innerHTML = '<div class="item" style="color:#b91c1c;"><b>Error:</b> Completa nombre, documento y un salario mayor a 0.</div>';
            return;
          }
          const hrPayload = {
            org_id: org,
            branch_code: branchCode,
            full_name: fullName,
            doc_number: docNumber,
            email: (document.getElementById("fHrEmail")?.value || "").trim(),
            role_title: (document.getElementById("fHrRole")?.value || "Asesor Comercial / POS").trim(),
            contract_type: document.getElementById("fHrContract")?.value || "Término Indefinido",
            start_date: document.getElementById("fHrStartDate")?.value || "",
            base_salary_cop: salary
          };
          const res = await fetch("/api/v1/erp/co/hr/employees", { method: "POST", headers: headers, body: JSON.stringify(hrPayload) });
          const created = await safeReadJson(res);
          if (!res.ok) {
            if (listEl) listEl.innerHTML = '<div class="item" style="color:#b91c1c;"><b>Error:</b> ' + escapeHtml(created.detail || ("HTTP " + res.status)) + "</div>";
            return;
          }
          const listRes = await fetch("/api/v1/erp/co/hr/employees?org_id=" + encodeURIComponent(org) + "&branch_code=" + encodeURIComponent(branchCode));
          const listData = listRes.ok ? await safeReadJson(listRes) : { employees: [] };
          if (listEl) {
            const rowsHtml = (listData.employees || []).map(function (emp) {
              return '<div class="item"><b>' + escapeHtml(emp.employee_id) + "</b> · <b>" + escapeHtml(emp.full_name) +
                "</b> (CC " + escapeHtml(emp.doc_number) + ") · " + escapeHtml(emp.role_title) +
                " · " + escapeHtml(emp.contract_type) + " · Sede <b>" + escapeHtml(emp.branch_code) +
                "</b> · Ingreso: " + escapeHtml(emp.start_date || "-") +
                " · <b>$" + Number(emp.base_salary_cop || 0).toLocaleString("es-CO") + " COP</b></div>";
            }).join("");
            listEl.innerHTML = '<div class="item"><b>Vinculación guardada:</b> ' + escapeHtml(created.employee_id || "") + " · " + escapeHtml(created.full_name || "") + "</div>" + rowsHtml;
          }
          await refreshViewsSafe();
          return;
        }

        if (a.key === "hr" && fn === "Subir soportes (fotocédula, contrato, hoja de vida)") {
          const empId = (document.getElementById("fHrSupportEmp")?.value || "").trim();
          const docType = (document.getElementById("fHrDocType")?.value || "CONTRATO").trim();
          const fileRef = (document.getElementById("fHrFileRef")?.value || "").trim();
          if (!empId) {
            if (listEl) listEl.innerHTML = '<div class="item" style="color:#b91c1c;"><b>Error:</b> Selecciona un colaborador válido antes de subir el soporte.</div>';
            return;
          }
          const res = await fetch("/api/v1/erp/co/hr/supports", {
            method: "POST",
            headers: headers,
            body: JSON.stringify({ org_id: org, employee_id: empId, doc_type: docType, file_ref: fileRef })
          });
          const data = await safeReadJson(res);
          if (!res.ok) {
            if (listEl) listEl.innerHTML = '<div class="item" style="color:#b91c1c;"><b>Error:</b> ' + escapeHtml(data.detail || ("HTTP " + res.status)) + "</div>";
            return;
          }
          await renderSupportsList();
          await refreshViewsSafe();
          return;
        }

        if (a.key === "hr" && (fn === "Gestión de Asistencia y Horas Extra" || fn === "Registro de Turnos Semanales")) {
          const empId = (document.getElementById("fHrShiftEmp")?.value || "").trim();
          const branchCode = (document.getElementById("fHrShiftBranch")?.value || "SUC-01").trim();
          if (!empId) {
            if (listEl) listEl.innerHTML = '<div class="item" style="color:#b91c1c;"><b>Error:</b> Selecciona un colaborador válido antes de guardar.</div>';
            return;
          }
          const payload = {
            org_id: org,
            employee_id: empId,
            branch_code: branchCode,
            record_kind: (document.getElementById("fHrShiftKind")?.value || "TURNO_SEMANAL").trim(),
            week_or_date: (document.getElementById("fHrWeekOrDate")?.value || "2026-W51").trim(),
            hours_val: Number(document.getElementById("fHrHours")?.value || 0),
            notes: (document.getElementById("fHrShiftNotes")?.value || "").trim()
          };
          const res = await fetch("/api/v1/erp/co/hr/shifts-attendance", { method: "POST", headers: headers, body: JSON.stringify(payload) });
          const data = await safeReadJson(res);
          if (!res.ok) {
            if (listEl) listEl.innerHTML = '<div class="item" style="color:#b91c1c;"><b>Error:</b> ' + escapeHtml(data.detail || ("HTTP " + res.status)) + "</div>";
            return;
          }
          await renderShiftsAttendanceList();
          await refreshViewsSafe();
          return;
        }

        if (a.key === "hr" && (fn === "Cálculo de Nómina y Comisiones de Venta" || fn === "Nómina y Comisiones")) {
          const idemInput = document.getElementById("fHrPayIdem");
          const idemKey = (idemInput?.value || "").trim() || ("pay_" + Date.now());
          if (idemInput) idemInput.value = idemKey;
          const payload = {
            org_id: org,
            branch_code: (document.getElementById("fHrPayBranch")?.value || "SUC-01").trim(),
            period_label: (document.getElementById("fHrPayPeriod")?.value || "2026-12-Q1").trim(),
            overtime_hours: Number(document.getElementById("fHrPayOtHours")?.value || 0),
            overtime_rate_cop: Number(document.getElementById("fHrPayOtRate")?.value || 12000),
            sales_commissions_cop: Number(document.getElementById("fHrPayCommissions")?.value || 0),
            actor: (typeof activeActor !== "undefined" && activeActor) ? activeActor : "hr_lead",
            idempotency_key: idemKey
          };
          const res = await fetch("/api/v1/erp/co/hr/payroll/run", { method: "POST", headers: headers, body: JSON.stringify(payload) });
          const data = await safeReadJson(res);
          if (!res.ok) {
            if (listEl) listEl.innerHTML = '<div class="item" style="color:#b91c1c;"><b>Error:</b> ' + escapeHtml(data.detail || ("HTTP " + res.status)) + "</div>";
            return;
          }
          renderPayrollRunsList(data);
          await refreshViewsSafe();
          return;
        }

        if (a.key === "hr" && (fn === "Vacaciones, Licencias y Evaluaciones" || fn === "Vacaciones y Evaluaciones")) {
          const empId = (document.getElementById("fHrLeaveEmp")?.value || "").trim();
          if (!empId) {
            if (listEl) listEl.innerHTML = '<div class="item" style="color:#b91c1c;"><b>Error:</b> Selecciona un colaborador válido.</div>';
            return;
          }
          const payload = {
            org_id: org,
            employee_id: empId,
            kind: (document.getElementById("fHrLeaveKind")?.value || "VACACIONES").trim(),
            status: (document.getElementById("fHrLeaveStatus")?.value || "APPROVED").trim(),
            days_or_score: Number(document.getElementById("fHrLeaveVal")?.value || 0),
            notes: (document.getElementById("fHrLeaveNotes")?.value || "").trim()
          };
          const res = await fetch("/api/v1/erp/co/hr/leave-evaluations", { method: "POST", headers: headers, body: JSON.stringify(payload) });
          const data = await safeReadJson(res);
          if (!res.ok) {
            if (listEl) listEl.innerHTML = '<div class="item" style="color:#b91c1c;"><b>Error:</b> ' + escapeHtml(data.detail || ("HTTP " + res.status)) + "</div>";
            return;
          }
          await renderLeaveEvaluationsList();
          await refreshViewsSafe();
          return;
        }

        if (a.key === "hr" && (fn === "Resumen Estratégico RR.HH." || fn === "Rotación, Presupuesto y Productividad")) {
          const branchCode = (document.getElementById("fHrSumBranch")?.value || "").trim();
          await renderHrStrategicSummary(branchCode);
          return;
        }

        const party = document.getElementById("fParty")?.value || a.name;
        const skuOrRole = document.getElementById("fSku")?.value || fn;
        const r = await fetch("/api/v1/enterprise/department/operate?lang=es", {
          method: "POST",
          headers: headers,
          body: JSON.stringify({
            department_key: a.key,
            department_name: a.name + " · " + lvl,
            function_name: fn,
            party_name: party,
            nit_or_id: document.getElementById("fNit")?.value || "",
            sku: skuOrRole,
            warehouse: "BOD-CENTRAL",
            location: document.getElementById("fLoc")?.value || "P01-E01-N01",
            qty: Number(document.getElementById("fQty")?.value || 1),
            amount: Number(document.getElementById("fAmount")?.value || 0),
            role_or_position: skuOrRole,
            candidate_or_employee: party
          })
        });
        const data = await safeReadJson(r);
        if (!r.ok && listEl) {
          listEl.innerHTML = '<div class="item" style="color:#b91c1c;"><b>Error:</b> ' + escapeHtml(data.detail || ("HTTP " + r.status)) + "</div>";
          return;
        }
        await refreshViewsSafe();
      } catch (err) {
        const listEl = document.getElementById("areaRecordsList");
        if (listEl) listEl.innerHTML = '<div class="item" style="color:#b91c1c;"><b>Error de red:</b> ' + escapeHtml(err && err.message ? err.message : err) + "</div>";
      } finally {
        _hrActionBusy = false;
        if (btnEl) btnEl.disabled = false;
      }
    }
