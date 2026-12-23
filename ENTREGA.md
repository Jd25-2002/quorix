# Quorix · Plataforma Multi-Empresa (SaaS ERP & Flujos)

## Estado Actual
- **Backend (FastAPI + SQLite)**: Activo en `http://127.0.0.1:8000` con `/api/v1/health`, `/command-center`, `/app` (sirviendo Flutter Web compilado) y `/api/v1/auth/*` (`login`, `me`, `users`, `organizations`) con contraseñas hasheadas en `PBKDF2-HMAC-SHA256`, aislamiento multi-tenant por `org_id` y RBAC (`owner`, `admin`, `viewer`).
- **Frontend (Flutter Web)**: Analizado (`flutter analyze`), probado (`flutter test`) y compilado (`flutter build web`), integrado con flujo de acceso empresarial.
