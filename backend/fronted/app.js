var API_BASE = (window.QUORIX_API_BASE || "").replace(/\/$/, "");
var activeOrg = "org_demo";
var selAreaIdx = 0;
var selLevel = "Operativo";
var selFn = "Ingresos y Vinculación de Personal";
var AREAS_DATA = [{ key: "hr", name: "01. Talento Humano y Nómina" }];

function apiUrl(path) {
  return API_BASE + path;
}

function selectHrFn(fnName) {
  selFn = fnName;
  if (typeof renderAreaForm === "function") renderAreaForm();
}
