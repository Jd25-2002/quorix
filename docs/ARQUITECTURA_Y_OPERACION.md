# Arquitectura y Operación — Quorix

## 1. Visión General
**Quorix** es una plataforma operativa y de inteligencia empresarial unificada diseñada para actuar como centro de comando multi-departamento y multi-industria, con:
- **Seguridad por diseño:** control de acceso basado en roles (**RBAC**), aislamiento por organización (`org_id`) y **bitácora de auditoría** de acciones permitidas y denegadas.
- **Informes de Doble Capa:** cada informe combina una **Capa Clara (Ejecutiva)** (diagnóstico, nivel de riesgo y acciones recomendadas) con una **Capa Técnica** (métricas exactas, fórmulas/reglas, origen de datos, anomalías y formatos de exportación).
- **Hub de Conectores Universales:** interfaz estándar con control de **idempotencia** para **Microsoft 365**, **Google Workspace**, **Power BI** y **archivos Office** (`.xlsx`, `.docx`, `.csv`).
- **Motor Universal de Flujos:** evaluación de umbrales, aprobaciones por rol y sincronización trazable.

---

## 2. Estructura de Carpetas
- `backend/app/core/`: configuración (`config.py`), seguridad/RBAC (`security.py`), modelos de auditoría (`audit_models.py`) y registro de auditoría (`audit.py`).
- `backend/app/db/`: conexión SQLAlchemy (`session.py`), modelos relacionales (`models.py`) y repositorio persistente (`store.py`).
- `backend/app/modules/`: modelos de flujos (`flow_models.py`), motor de flujos (`flows.py`) y motor de informes de doble capa (`reports.py`).
- `backend/app/connectors/`: contrato base (`base.py`) y adaptadores (`providers.py`).
- `backend/app/api/`: rutas HTTP versionadas (`routes.py`) y punto de entrada (`main.py`).
- `backend/tests/`: pruebas automáticas con `pytest`.
- `frontend/lib/`: estructura multiplataforma en Flutter (`core`, `features/command_center`).
- `docs/`: documentación técnica y guías operativas.

---

## 3. Operación Local en macOS

### Ejecutar pruebas automáticas
```bash
cd "$HOME/Library/Mobile Documents/com~apple~CloudDocs/Quorix/backend"
source .venv/bin/activate
PYTHONPATH=. pytest -v


