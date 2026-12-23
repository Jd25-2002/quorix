from __future__ import annotations

import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router as api_router
from app.api.routes import ui_router
from app.modules.auth_saas import router as auth_router

DEFAULT_ORIGINS = [
    "http://127.0.0.1:5500",
    "http://localhost:5500",
    "http://127.0.0.1:3000",
    "http://localhost:3000",
    "https://quorix-frontend.vercel.app",
]

extra_origins = [
    origin.strip()
    for origin in os.getenv("QUORIX_CORS_ORIGINS", "").split(",")
    if origin.strip()
]

allow_origins = list(dict.fromkeys(DEFAULT_ORIGINS + extra_origins))

app = FastAPI(
    title="Quorix Retail ERP/CRM API",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health", tags=["health"])
def health() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(ui_router)
app.include_router(auth_router)
app.include_router(api_router)
