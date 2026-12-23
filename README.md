# Quorix · Super App Backend & Command Center

Plataforma modular con **FastAPI + SQLAlchemy** y **Centro de Comando** (web + base Flutter en `frontend/`), diseñada con control de acceso basado en roles (**RBAC**), bitácora de auditoría por organización, informes de doble capa (ejecutiva y técnica), conectores idempotentes y flujos con aprobación.

## Estructura principal

- `backend/app/main.py`: Punto de entrada de la API FastAPI y rutas del Centro de Comando (`/command-center`, `/favicon.ico`, `/health`).
- `backend/app/api/routes.py`: Endpoints de informes de doble capa, exportaciones (CSV/XLSX), conectores, flujos, aprobaciones y auditoría.
- `backend/app/core/security.py`: Autenticación Bearer (`HMAC-SHA256`), roles y matriz de permisos (`ROLE_PERMISSIONS`).
- `backend/app/core/audit.py`: Registro de eventos auditados (`allowed` / `denied`) aislado por organización.
- `backend/app/db/session.py` y `backend/app/db/models.py`: Motor SQLAlchemy compatible con SQLite (desarrollo) y PostgreSQL (`psycopg2-binary` para producción).
- `backend/.env.example`: Plantilla de variables de entorno (`DATABASE_URL`, `AUTH_TOKEN_SECRET`, etc.).
- `frontend/lib/`: Punto de entrada (`main.dart`), tema (`core/app_theme.dart`), cliente API (`shared/quorix_api_client.dart`) y vista `CommandCenterScreen` (`features/command_center/command_center_screen.dart`).

## Comandos rápidos (desde la raíz `QUORIX/`)

```bash
make test          # Ejecuta la suite de pruebas con pytest
make run           # Inicia el servidor Uvicorn en http://127.0.0.1:8000
make health        # Consulta el estado de /health
make flutter-check # Verifica si Flutter está instalado en el equipo

