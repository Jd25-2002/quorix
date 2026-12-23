import os
from typing import Any, Dict, Optional

from fastapi import APIRouter, Header
from pydantic import BaseModel

from app.modules.auth_saas import decode_session_token

router = APIRouter(prefix="/api/v1/ai", tags=["quorix-ai"])


class AiAssistRequest(BaseModel):
    prompt: str
    department: str = "finanzas"
    language: str = "es"
    context: Optional[Dict[str, Any]] = None


@router.post("/assist")
def quorix_ai_assist(
    req: AiAssistRequest,
    authorization: Optional[str] = Header(default=None),
    x_org_id: Optional[str] = Header(default=None, alias="X-Org-Id"),
    x_role: Optional[str] = Header(default=None, alias="X-Role"),
) -> Dict[str, Any]:
    token_payload = None
    if authorization and authorization.lower().startswith("bearer "):
        token_payload = decode_session_token(authorization.split(" ", 1)[1].strip())

    org_id = (token_payload.get("org_id") if token_payload else None) or x_org_id or "org-demo"
    role = (token_payload.get("role") if token_payload else None) or x_role or "viewer"
    prompt_clean = req.prompt.strip()
    dept_clean = req.department.strip() or "finanzas"

    provider_configured = bool(os.environ.get("OPENAI_API_KEY", "").strip() or os.environ.get("GEMINI_API_KEY", "").strip())

    lang = (req.language or "es").strip().lower()
    if lang not in ("es", "en", "pt"):
        lang = "es"

    if lang == "en":
        recommendation = (
            f"Quorix AI active for organization '{org_id}' (role '{role}', department '{dept_clean}'). "
            "I can help you review workflows, export CSV/XLSX reports, and manage company users and permissions."
        )
    elif lang == "pt":
        recommendation = (
            f"Quorix IA ativo para a organização '{org_id}' (perfil '{role}', área '{dept_clean}'). "
            "Posso ajudar a acompanhar fluxos, exportar relatórios CSV/XLSX e gerenciar usuários e permissões."
        )
    else:
        recommendation = (
            f"Quorix IA activo para la organización '{org_id}' (rol '{role}', área '{dept_clean}'). "
            "Puedo ayudarte a revisar flujos, exportar reportes CSV/XLSX y gestionar usuarios y permisos."
        )

    return {
        "assistant": "Quorix AI",
        "org_id": org_id,
        "role": role,
        "department": dept_clean,
        "provider_mode": "external_llm_ready" if provider_configured else "quorix_copilot_rules",
        "answer": recommendation,
        "suggested_actions": [
            "Consultar estado de flujos y aprobaciones pendientes",
            "Exportar reporte de doble capa (CSV / XLSX)",
            "Revisar bitácora de auditoría por organización",
        ],
    }
