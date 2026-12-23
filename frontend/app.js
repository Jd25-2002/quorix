const SESSION_KEY = "quorix_session_v1";
const API_BASE = (window.QUORIX_API_BASE || "").replace(/\/+$/, "");

const PRESET_USERS = [
  { label: "Operativo (Tienda)", username: "operador@quorix.local", role: "operativo" },
  { label: "Supervisor RR. HH.", username: "rrhh@quorix.local", role: "rrhh" },
  { label: "Gerencia / Admin", username: "admin@quorix.local", role: "gerencia" },
];

const MODULES = {
  th: {
    id: "th",
    label: "01. Talento Humano",
    title: "01. Talento Humano y Nómina",
    subitems: [
      "Ingresos y Vinculación",
      "Soportes",
      "Asistencia y Horas Extra",
      "Turnos Semanales",
      "Nómina y Comisiones",
      "Vacaciones y Evaluaciones",
      "Resumen Estratégico",
    ],
  },
  ops: {
    id: "ops",
    label: "02. Operación Retail",
    title: "02. Operación Retail y Tiendas",
    subitems: ["Apertura y Cierre", "Inventario en Piso", "Reposición", "Incidencias"],
  },
  exec: {
    id: "exec",
    label: "03. Dirección y BI",
    title: "03. Dirección, Auditoría y BI",
    subitems: ["KPIs Consolidados", "Usuarios y Roles", "Logs de API", "Exportaciones"],
  },
};

const ROLE_ACCESS = {
  operativo: { label: "Operativo", modules: ["th", "ops"], defaultModule: "th" },
  rrhh: { label: "Supervisor RR. HH.", modules: ["th", "ops"], defaultModule: "th" },
  gerencia: { label: "Gerencia / Admin", modules: ["exec", "th", "ops"], defaultModule: "exec" },
};

const state = {
  session: null,
  moduleId: "th",
  subitem: "",
  apiOnline: false,
};

const els = {
  authView: document.getElementById("auth-view"),
  appShell: document.getElementById("app-shell"),
  presetUsers: document.getElementById("preset-users"),
  loginForm: document.getElementById("login-form"),
  loginUser: document.getElementById("login-user"),
  loginSecret: document.getElementById("login-secret"),
  loginRole: document.getElementById("login-role"),
  authError: document.getElementById("auth-error"),
  authApiBadge: document.getElementById("auth-api-badge"),
  apiStatus: document.getElementById("api-status"),
  moduleSelect: document.getElementById("module-select"),
  sessionUser: document.getElementById("session-user"),
  sessionRole: document.getElementById("session-role"),
  logoutBtn: document.getElementById("logout-btn"),
  sidebarTitle: document.getElementById("sidebar-module-title"),
  subnavList: document.getElementById("subnav-list"),
  viewTitle: document.getElementById("view-title"),
  viewSubtitle: document.getElementById("view-subtitle"),
  viewModeTag: document.getElementById("view-mode-tag"),
  execBtn: document.getElementById("exec-btn"),
  refreshBtn: document.getElementById("refresh-btn"),
  resultsEmpty: document.getElementById("results-empty"),
  resultsTableWrap: document.getElementById("results-table-wrap"),
  resultsTable: document.getElementById("results-table"),
};

function showAuthError(message) {
  els.authError.textContent = message;
  els.authError.hidden = false;
}

function clearAuthError() {
  els.authError.textContent = "";
  els.authError.hidden = true;
}

function renderPresets() {
  els.presetUsers.innerHTML = "";
  PRESET_USERS.forEach((u) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "preset-btn";
    btn.textContent = u.label;
    btn.addEventListener("click", () => {
      els.loginUser.value = u.username;
      els.loginRole.value = u.role;
      clearAuthError();
    });
    els.presetUsers.appendChild(btn);
  });
}

function setApiBadges(online, text) {
  [els.authApiBadge, els.apiStatus].forEach((el) => {
    if (!el) return;
    el.textContent = text;
    el.className = `pill ${online ? "pill-ok" : "pill-warn"}`;
  });
}

async function checkApiHealth() {
  if (!API_BASE) {
    state.apiOnline = false;
    setApiBadges(false, "API no configurada");
    return;
  }
  try {
    const res = await fetch(`${API_BASE}/health`, { method: "GET" });
    state.apiOnline = res.ok;
    setApiBadges(res.ok, res.ok ? "API lista" : `API HTTP ${res.status}`);
  } catch {
    state.apiOnline = false;
    setApiBadges(false, "API sin conexión");
  }
}

function saveSession(session) {
  localStorage.setItem(SESSION_KEY, JSON.stringify(session));
}

function loadSession() {
  try {
    return JSON.parse(localStorage.getItem(SESSION_KEY) || "null");
  } catch {
    return null;
  }
}

function clearSession() {
  localStorage.removeItem(SESSION_KEY);
}

function enterShell(session) {
  state.session = session;
  const access = ROLE_ACCESS[session.role] || ROLE_ACCESS.operativo;

  els.authView.hidden = true;
  els.appShell.hidden = false;

  els.sessionUser.textContent = session.username;
  els.sessionRole.textContent = `Nivel: ${access.label}`;

  els.moduleSelect.innerHTML = "";
  access.modules.forEach((modId) => {
    const mod = MODULES[modId];
    if (!mod) return;
    const opt = document.createElement("option");
    opt.value = mod.id;
    opt.textContent = mod.label;
    els.moduleSelect.appendChild(opt);
  });

  state.moduleId = access.defaultModule;
  els.moduleSelect.value = state.moduleId;
  selectModule(state.moduleId);
}

function selectModule(moduleId) {
  const mod = MODULES[moduleId] || MODULES.th;
  state.moduleId = mod.id;
  state.subitem = mod.subitems[0];

  els.sidebarTitle.textContent = mod.label;
  els.viewTitle.textContent = mod.title;
  els.viewModeTag.textContent = state.apiOnline ? "API conectada" : "API sin conexión";

  els.subnavList.innerHTML = "";
  mod.subitems.forEach((item, idx) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `subnav-btn ${idx === 0 ? "is-active" : ""}`;
    btn.textContent = item;
    btn.addEventListener("click", () => {
      state.subitem = item;
      els.subnavList.querySelectorAll(".subnav-btn").forEach((b) => b.classList.remove("is-active"));
      btn.classList.add("is-active");
      els.viewSubtitle.textContent = `${mod.label} → ${item}.`;
    });
    els.subnavList.appendChild(btn);
  });

  els.viewSubtitle.textContent = `${mod.label} → ${state.subitem}.`;
}

function renderRows(rows) {
  if (!Array.isArray(rows) || !rows.length) {
    els.resultsEmpty.hidden = false;
    els.resultsTableWrap.hidden = true;
    return;
  }
  const cols = Object.keys(rows[0]);
  els.resultsTable.querySelector("thead").innerHTML =
    `<tr>${cols.map((c) => `<th>${c}</th>`).join("")}</tr>`;
  els.resultsTable.querySelector("tbody").innerHTML = rows
    .map((r) => `<tr>${cols.map((c) => `<td>${r[c] ?? ""}</td>`).join("")}</tr>`)
    .join("");

  els.resultsEmpty.hidden = true;
  els.resultsTableWrap.hidden = false;
}

function authHeaders() {
  return {
    "Content-Type": "application/json",
    ...(state.session?.token ? { Authorization: `Bearer ${state.session.token}` } : {}),
  };
}

async function handleExecute() {
  if (!API_BASE) {
    renderRows([{ Estado: "Error", Detalle: "Configura QUORIX_API_BASE para operar." }]);
    return;
  }
  if (!state.session?.token) {
    renderRows([{ Estado: "Error", Detalle: "Sesión sin token válido. Vuelve a iniciar sesión." }]);
    return;
  }

  try {
    const res = await fetch(`${API_BASE}/api/portal/execute`, {
      method: "POST",
      headers: authHeaders(),
      body: JSON.stringify({
        module: state.moduleId,
        subitem: state.subitem,
        role: state.session.role,
      }),
    });

    if (!res.ok) {
      const msg = await res.text().catch(() => "");
      renderRows([{ Estado: `HTTP ${res.status}`, Detalle: msg || "Error al ejecutar en backend." }]);
      return;
    }

    const data = await res.json();
    renderRows(Array.isArray(data.items) ? data.items : [data]);
  } catch {
    renderRows([{ Estado: "Sin conexión", Detalle: "No se pudo contactar al backend." }]);
  }
}

async function handleRefresh() {
  if (!API_BASE || !state.session?.token) {
    renderRows([{ Estado: "Error", Detalle: "API o token no disponible." }]);
    return;
  }

  try {
    const params = new URLSearchParams({
      module: state.moduleId,
      subitem: state.subitem,
    });
    const res = await fetch(`${API_BASE}/api/portal/records?${params.toString()}`, {
      method: "GET",
      headers: authHeaders(),
    });

    if (!res.ok) {
      const msg = await res.text().catch(() => "");
      renderRows([{ Estado: `HTTP ${res.status}`, Detalle: msg || "Error al consultar registros." }]);
      return;
    }

    const data = await res.json();
    renderRows(Array.isArray(data.items) ? data.items : Array.isArray(data) ? data : [data]);
  } catch {
    renderRows([{ Estado: "Sin conexión", Detalle: "No se pudo consultar el backend." }]);
  }
}

els.loginForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  clearAuthError();

  const username = els.loginUser.value.trim();
  const password = els.loginSecret.value;
  const role = els.loginRole.value;

  if (!username || !password) {
    showAuthError("Ingresa usuario y contraseña.");
    return;
  }

  if (!API_BASE) {
    showAuthError(
      "Falta configurar QUORIX_API_BASE para este origen (usa backend local o URL HTTPS)."
    );
    return;
  }

  try {
    const res = await fetch(`${API_BASE}/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password, role }),
    });

    if (!res.ok) {
      showAuthError(`Credenciales inválidas o error del servidor (HTTP ${res.status}).`);
      return;
    }

    const data = await res.json();
    const token = data.access_token || data.token || "";
    if (!token) {
      showAuthError("El backend no devolvió un token de sesión.");
      return;
    }

    const session = {
      username: data.username || username,
      role: data.role || role,
      token,
    };

    saveSession(session);
    enterShell(session);
  } catch {
    showAuthError("No se pudo conectar con el backend (revisa Uvicorn, HTTPS o CORS).");
  }
});

els.moduleSelect.addEventListener("change", (e) => selectModule(e.target.value));
els.execBtn.addEventListener("click", handleExecute);
els.refreshBtn.addEventListener("click", handleRefresh);
els.logoutBtn.addEventListener("click", () => {
  clearSession();
  state.session = null;
  els.appShell.hidden = true;
  els.authView.hidden = false;
  clearAuthError();
});

renderPresets();
checkApiHealth();

const existing = loadSession();
if (existing?.username && existing?.token) {
  enterShell(existing);
} else {
  clearSession();
}
