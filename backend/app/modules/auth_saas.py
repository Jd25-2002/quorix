import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

router = APIRouter(prefix="/api/v1/auth", tags=["auth-saas"])

_SECRET_KEY = os.environ.get("QUORIX_AUTH_SECRET", "quorix-dev-secret-change-in-prod").encode("utf-8")
_TOKEN_TTL_SECONDS = int(os.environ.get("QUORIX_TOKEN_TTL_SECONDS", "86400"))


def _db_path() -> Path:
    env_db = os.environ.get("QUORIX_DB_PATH", "").strip()
    if env_db:
        return Path(env_db)
    return Path(__file__).resolve().parents[2] / "quorix_saas.db"


def _connect() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    return conn


def hash_password(password: str, salt_hex: Optional[str] = None) -> str:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
    return f"{salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    if "$" not in stored_hash:
        return False
    salt_hex, digest_hex = stored_hash.split("$", 1)
    computed = hash_password(password, salt_hex).split("$", 1)[1]
    return hmac.compare_digest(computed, digest_hex)


def issue_session_token(user_id: str, org_id: str, role: str, email: str) -> str:
    payload = {
        "sub": user_id,
        "org_id": org_id,
        "role": role,
        "email": email,
        "exp": int(time.time()) + _TOKEN_TTL_SECONDS,
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    sig = hmac.new(_SECRET_KEY, raw, hashlib.sha256).digest()
    return f"{base64.urlsafe_b64encode(raw).decode('ascii')}.{base64.urlsafe_b64encode(sig).decode('ascii')}"


def decode_session_token(token: str) -> Optional[Dict[str, Any]]:
    if "." not in token:
        return None
    parts = token.split(".", 1)
    try:
        raw = base64.urlsafe_b64decode(parts[0].encode("ascii"))
        sig = base64.urlsafe_b64decode(parts[1].encode("ascii"))
    except Exception:
        return None
    expected = hmac.new(_SECRET_KEY, raw, hashlib.sha256).digest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception:
        return None
    if int(payload.get("exp", 0)) < int(time.time()):
        return None
    return payload


def init_saas_auth_db() -> None:
    with _connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS saas_organizations (
                org_id TEXT PRIMARY KEY,
                company_name TEXT NOT NULL,
                tax_id TEXT DEFAULT '',
                active INTEGER NOT NULL DEFAULT 1,
                created_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS saas_users (
                user_id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL,
                email TEXT NOT NULL,
                full_name TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'viewer',
                password_hash TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                created_at INTEGER NOT NULL,
                UNIQUE(org_id, email)
            )
            """
        )
        now = int(time.time())
        seed_orgs = [
            ("org-demo", "Quorix Demo Enterprise", "900123456-1"),
            ("org-siigo-client", "Comercializadora Andina S.A.S.", "900987654-3"),
        ]
        for org_id, name, tax_id in seed_orgs:
            conn.execute(
                """
                INSERT OR IGNORE INTO saas_organizations (org_id, company_name, tax_id, active, created_at)
                VALUES (?, ?, ?, 1, ?)
                """,
                (org_id, name, tax_id, now),
            )
        super_email = os.environ.get("QUORIX_SUPERADMIN_EMAIL", "admin@quorix.app").strip().lower()
        super_pwd = os.environ.get("QUORIX_SUPERADMIN_PASSWORD", "QuorixSuperAdmin123!")
        seed_users = [
            ("usr-platform-superadmin", "org-demo", super_email, "Administrador General Quorix", "superadmin", super_pwd),
            ("usr-demo-owner", "org-demo", "owner@demo.quorix.app", "Owner Demo", "owner", "QuorixDemo123!"),
            ("usr-demo-viewer", "org-demo", "viewer@demo.quorix.app", "Viewer Demo", "viewer", "QuorixViewer123!"),
            ("usr-andina-owner", "org-siigo-client", "gerencia@andina.com", "Gerencia Andina", "owner", "AndinaAdmin123!"),
        ]
        for uid, oid, email, fname, role, raw_pwd in seed_users:
            conn.execute(
                """
                INSERT OR IGNORE INTO saas_users (user_id, org_id, email, full_name, role, password_hash, active, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (uid, oid, email.lower(), fname, role, hash_password(raw_pwd), now),
            )
        conn.commit()


class LoginRequest(BaseModel):
    email: str
    password: str
    org_id: Optional[str] = None


class CreateUserRequest(BaseModel):
    org_id: str
    email: str
    full_name: str
    password: str
    role: str = "viewer"


@router.post("/login")
def login(req: LoginRequest) -> Dict[str, Any]:
    init_saas_auth_db()
    email_norm = req.email.strip().lower()
    with _connect() as conn:
        if req.org_id:
            row = conn.execute(
                """
                SELECT u.*, o.company_name, o.active AS org_active
                FROM saas_users u
                JOIN saas_organizations o ON o.org_id = u.org_id
                WHERE u.email = ? AND u.org_id = ?
                """,
                (email_norm, req.org_id.strip()),
            ).fetchone()
        else:
            row = conn.execute(
                """
                SELECT u.*, o.company_name, o.active AS org_active
                FROM saas_users u
                JOIN saas_organizations o ON o.org_id = u.org_id
                WHERE u.email = ?
                ORDER BY u.created_at ASC
                LIMIT 1
                """,
                (email_norm,),
            ).fetchone()

    if row is None or not verify_password(req.password, row["password_hash"]):
        raise HTTPException(status_code=401, detail="Credenciales inválidas.")
    if not row["active"] or not row["org_active"]:
        raise HTTPException(status_code=403, detail="Usuario u organización inactivos.")

    token = issue_session_token(
        user_id=row["user_id"],
        org_id=row["org_id"],
        role=row["role"],
        email=row["email"],
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": _TOKEN_TTL_SECONDS,
        "user": {
            "user_id": row["user_id"],
            "email": row["email"],
            "full_name": row["full_name"],
            "role": row["role"],
            "org_id": row["org_id"],
            "company_name": row["company_name"],
        },
    }


@router.get("/me")
def me(authorization: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    init_saas_auth_db()
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Token Bearer requerido.")
    token = authorization.split(" ", 1)[1].strip()
    payload = decode_session_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="Token inválido o expirado.")
    return {
        "authenticated": True,
        "user_id": payload.get("sub"),
        "email": payload.get("email"),
        "org_id": payload.get("org_id"),
        "role": payload.get("role"),
    }


@router.post("/users")
def create_company_user(
    req: CreateUserRequest,
    authorization: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    init_saas_auth_db()
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Token Bearer requerido.")
    caller = decode_session_token(authorization.split(" ", 1)[1].strip())
    if not caller:
        raise HTTPException(status_code=401, detail="Token inválido o expirado.")
    if caller.get("role") not in ("owner", "admin", "superadmin"):
        raise HTTPException(status_code=403, detail="Se requiere rol owner o admin.")
    if caller.get("role") != "superadmin" and caller.get("org_id") != req.org_id.strip():
        raise HTTPException(status_code=403, detail="Solo puedes crear usuarios en tu propia organización.")
    role_norm = req.role.strip().lower()
    if role_norm not in ("owner", "admin", "viewer", "superadmin"):
        raise HTTPException(status_code=400, detail="Rol no permitido.")

    user_id = f"usr-{secrets.token_hex(6)}"
    email_norm = req.email.strip().lower()
    now = int(time.time())
    with _connect() as conn:
        org_row = conn.execute(
            "SELECT org_id, company_name FROM saas_organizations WHERE org_id = ? AND active = 1",
            (req.org_id.strip(),),
        ).fetchone()
        if org_row is None:
            raise HTTPException(status_code=404, detail="Organización no encontrada.")
        existing = conn.execute(
            "SELECT user_id FROM saas_users WHERE org_id = ? AND email = ?",
            (req.org_id.strip(), email_norm),
        ).fetchone()
        if existing is not None:
            raise HTTPException(status_code=409, detail="Ya existe un usuario con ese correo en la organización.")
        conn.execute(
            """
            INSERT INTO saas_users (user_id, org_id, email, full_name, role, password_hash, active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (user_id, req.org_id.strip(), email_norm, req.full_name.strip(), role_norm, hash_password(req.password), now),
        )
        conn.commit()

    return {
        "user_id": user_id,
        "org_id": req.org_id.strip(),
        "email": email_norm,
        "full_name": req.full_name.strip(),
        "role": role_norm,
    }

class CreateOrganizationRequest(BaseModel):
    org_id: str
    company_name: str
    tax_id: str = ""
    owner_email: str
    owner_name: str
    owner_password: str


def _is_platform_authorized(authorization: Optional[str], admin_key: Optional[str]) -> bool:
    expected_key = os.environ.get("QUORIX_PLATFORM_ADMIN_KEY", "").strip()
    if expected_key and admin_key and hmac.compare_digest(admin_key.strip(), expected_key):
        return True
    if authorization and authorization.lower().startswith("bearer "):
        payload = decode_session_token(authorization.split(" ", 1)[1].strip())
        if payload and payload.get("role") in ("owner", "superadmin"):
            return True
    return False


@router.get("/organizations")
def list_organizations(
    authorization: Optional[str] = Header(default=None),
    x_platform_admin_key: Optional[str] = Header(default=None, alias="X-Platform-Admin-Key"),
) -> Dict[str, Any]:
    init_saas_auth_db()
    if not _is_platform_authorized(authorization, x_platform_admin_key):
        raise HTTPException(status_code=403, detail="No autorizado para listar organizaciones.")
    with _connect() as conn:
        rows = conn.execute(
            "SELECT org_id, company_name, tax_id, active, created_at FROM saas_organizations ORDER BY created_at DESC"
        ).fetchall()
    return {
        "organizations": [
            {
                "org_id": r["org_id"],
                "company_name": r["company_name"],
                "tax_id": r["tax_id"],
                "active": bool(r["active"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]
    }


@router.post("/organizations")
def create_organization_with_owner(
    req: CreateOrganizationRequest,
    authorization: Optional[str] = Header(default=None),
    x_platform_admin_key: Optional[str] = Header(default=None, alias="X-Platform-Admin-Key"),
) -> Dict[str, Any]:
    init_saas_auth_db()
    if not _is_platform_authorized(authorization, x_platform_admin_key):
        raise HTTPException(status_code=403, detail="Se requiere autorización de propietario o clave de plataforma.")

    org_id = req.org_id.strip()
    email_norm = req.owner_email.strip().lower()
    if not org_id or not req.company_name.strip() or not email_norm or not req.owner_password:
        raise HTTPException(status_code=400, detail="Datos de empresa o propietario incompletos.")

    user_id = f"usr-{secrets.token_hex(6)}"
    now = int(time.time())
    with _connect() as conn:
        exists_org = conn.execute(
            "SELECT org_id FROM saas_organizations WHERE org_id = ?",
            (org_id,),
        ).fetchone()
        if exists_org is not None:
            raise HTTPException(status_code=409, detail="La organización ya existe.")

        conn.execute(
            """
            INSERT INTO saas_organizations (org_id, company_name, tax_id, active, created_at)
            VALUES (?, ?, ?, 1, ?)
            """,
            (org_id, req.company_name.strip(), req.tax_id.strip(), now),
        )
        conn.execute(
            """
            INSERT INTO saas_users (user_id, org_id, email, full_name, role, password_hash, active, created_at)
            VALUES (?, ?, ?, ?, 'owner', ?, 1, ?)
            """,
            (user_id, org_id, email_norm, req.owner_name.strip(), hash_password(req.owner_password), now),
        )
        conn.commit()

    return {
        "organization": {
            "org_id": org_id,
            "company_name": req.company_name.strip(),
            "tax_id": req.tax_id.strip(),
            "active": True,
        },
        "owner_user": {
            "user_id": user_id,
            "org_id": org_id,
            "email": email_norm,
            "full_name": req.owner_name.strip(),
            "role": "owner",
        },
    }

class ToggleUserStatusRequest(BaseModel):
    active: bool


def _require_caller(authorization: Optional[str]) -> Dict[str, Any]:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Token Bearer requerido.")
    caller = decode_session_token(authorization.split(" ", 1)[1].strip())
    if not caller:
        raise HTTPException(status_code=401, detail="Token inválido o expirado.")
    return caller


@router.get("/users")
def list_company_users(
    org_id: Optional[str] = None,
    authorization: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    init_saas_auth_db()
    caller = _require_caller(authorization)
    caller_role = caller.get("role", "viewer")
    caller_org = caller.get("org_id", "")

    if caller_role not in ("owner", "admin", "superadmin"):
        raise HTTPException(status_code=403, detail="Permisos insuficientes para listar usuarios.")

    target_org = (org_id or caller_org).strip()
    if caller_role != "superadmin" and target_org != caller_org:
        raise HTTPException(status_code=403, detail="No puedes consultar usuarios de otra organización.")

    with _connect() as conn:
        if caller_role == "superadmin" and not org_id:
            rows = conn.execute(
                """
                SELECT user_id, org_id, email, full_name, role, active, created_at
                FROM saas_users
                ORDER BY created_at DESC
                """
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT user_id, org_id, email, full_name, role, active, created_at
                FROM saas_users
                WHERE org_id = ?
                ORDER BY created_at DESC
                """,
                (target_org,),
            ).fetchall()

    return {
        "users": [
            {
                "user_id": r["user_id"],
                "org_id": r["org_id"],
                "email": r["email"],
                "full_name": r["full_name"],
                "role": r["role"],
                "active": bool(r["active"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]
    }


@router.patch("/users/{user_id}/status")
def set_user_status(
    user_id: str,
    req: ToggleUserStatusRequest,
    authorization: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    init_saas_auth_db()
    caller = _require_caller(authorization)
    caller_role = caller.get("role", "viewer")
    caller_org = caller.get("org_id", "")

    if caller_role not in ("owner", "admin", "superadmin"):
        raise HTTPException(status_code=403, detail="Permisos insuficientes para modificar usuarios.")

    with _connect() as conn:
        row = conn.execute(
            "SELECT user_id, org_id, email, role, active FROM saas_users WHERE user_id = ?",
            (user_id.strip(),),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Usuario no encontrado.")
        if caller_role != "superadmin" and row["org_id"] != caller_org:
            raise HTTPException(status_code=403, detail="No puedes modificar usuarios de otra organización.")
        new_val = 1 if req.active else 0
        conn.execute(
            "UPDATE saas_users SET active = ? WHERE user_id = ?",
            (new_val, user_id.strip()),
        )
        conn.commit()

    return {
        "user_id": row["user_id"],
        "org_id": row["org_id"],
        "email": row["email"],
        "active": bool(req.active),
    }
