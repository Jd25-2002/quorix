"""Seguridad base, roles (RBAC), contexto de actor y soporte de token Bearer en Quorix."""

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass
from enum import Enum
from typing import Optional
from fastapi import Header, HTTPException, status
from app.core.config import settings


class Role(str, Enum):
    """Roles base del sistema."""

    OWNER = "owner"
    ADMIN = "admin"
    FINANCE = "finance"
    OPS = "ops"
    VIEWER = "viewer"


ROLE_PERMISSIONS: dict[Role, set[str]] = {
    Role.OWNER: {
        "org:manage",
        "users:manage",
        "connectors:manage",
        "flows:execute",
        "flows:approve",
        "flows:read",
        "reports:read",
        "audit:read",
    },
    Role.ADMIN: {
        "users:manage",
        "connectors:manage",
        "flows:execute",
        "flows:approve",
        "flows:read",
        "reports:read",
        "audit:read",
    },
    Role.FINANCE: {
        "flows:execute",
        "flows:approve",
        "flows:read",
        "reports:read",
    },
    Role.OPS: {
        "connectors:manage",
        "flows:execute",
        "flows:read",
        "reports:read",
    },
    Role.VIEWER: {
        "flows:read",
        "reports:read",
    },
}


@dataclass(frozen=True)
class ActorContext:
    """Identidad y contexto organizacional de quien ejecuta una acción."""

    user_id: str
    org_id: str
    role: Role
    department: str = "general"


def issue_actor_token(user_id: str, org_id: str, role: Role, department: str = "general") -> str:
    """Genera un token firmado HMAC-SHA256 para pruebas o integración SSO/API."""
    payload = {
        "uid": user_id,
        "org": org_id,
        "role": role.value,
        "dept": department,
    }
    raw = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii")
    sig = hmac.new(settings.secret_key.encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{raw}.{sig}"


def _parse_actor_token(token: str) -> Optional[ActorContext]:
    """Valida y decodifica un token firmado HMAC-SHA256."""
    if "." not in token:
        return None
    raw, sig = token.rsplit(".", 1)
    expected = hmac.new(settings.secret_key.encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        padded = raw + "=" * (-len(raw) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        role = Role(str(data.get("role", Role.VIEWER.value)).strip().lower())
        user_id = str(data.get("uid") or "").strip()
        org_id = str(data.get("org") or "").strip()
        dept = str(data.get("dept") or "general").strip().lower()
        if not user_id or not org_id:
            return None
        return ActorContext(user_id=user_id, org_id=org_id, role=role, department=dept)
    except Exception:
        return None


def has_permission(role: Role, permission: str) -> bool:
    """Verifica si un rol posee un permiso específico."""
    return permission in ROLE_PERMISSIONS.get(role, set())


def get_actor_context(
    authorization: Optional[str] = Header(default=None, alias="Authorization"),
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
    x_org_id: Optional[str] = Header(default=None, alias="X-Org-Id"),
    x_role: Optional[str] = Header(default=None, alias="X-Role"),
    x_department: Optional[str] = Header(default=None, alias="X-Department"),
) -> ActorContext:
    """
    Resuelve el contexto del actor desde Bearer token (si viene) o desde cabeceras
    desarrolladas para multitenencia y pruebas locales.
    """
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        parsed = _parse_actor_token(token)
        if not parsed:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token Bearer inválido o expirado.",
            )
        return parsed

    resolved_user = (x_user_id or "usr_demo").strip()
    resolved_org = (x_org_id or "org_quorix_demo").strip()
    resolved_dept = (x_department or "general").strip().lower()
    raw_role = (x_role or Role.VIEWER.value).strip().lower()

    try:
        resolved_role = Role(raw_role)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Rol no válido '{raw_role}'. Roles permitidos: {[r.value for r in Role]}.",
        ) from exc

    if not resolved_user or not resolved_org:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Faltan credenciales o identificador de organización.",
        )

    return ActorContext(
        user_id=resolved_user,
        org_id=resolved_org,
        role=resolved_role,
        department=resolved_dept,
    )
