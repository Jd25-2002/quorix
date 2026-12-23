"""Modelos relacionales persistentes de auditoría y flujos en Quorix."""

from sqlalchemy import Boolean, Column, Float, Integer, String, Text
from app.db.session import Base


class AuditEventRecord(Base):
    """Registro persistente de auditoría empresarial."""

    __tablename__ = "audit_events"

    id = Column(Integer, primary_key=True, index=True)
    event_id = Column(String(64), unique=True, index=True, nullable=False)
    timestamp = Column(String(64), nullable=False)
    org_id = Column(String(128), index=True, nullable=False)
    user_id = Column(String(128), nullable=False)
    role = Column(String(32), nullable=False)
    department = Column(String(64), nullable=False)
    action = Column(String(128), nullable=False)
    resource = Column(String(256), nullable=False)
    outcome = Column(String(32), nullable=False)
    metadata_json = Column(Text, nullable=False, default="{}")


class FlowExecutionRecord(Base):
    """Registro persistente de ejecuciones de flujos universales."""

    __tablename__ = "flow_executions"

    id = Column(Integer, primary_key=True, index=True)
    execution_id = Column(String(64), unique=True, index=True, nullable=False)
    executed_at = Column(String(64), nullable=False)
    org_id = Column(String(128), index=True, nullable=False)
    flow_name = Column(String(256), nullable=False)
    flow_type = Column(String(64), nullable=False)
    status = Column(String(32), nullable=False)
    amount = Column(Float, nullable=False, default=0.0)
    target_provider = Column(String(64), nullable=False)
    requires_approval = Column(Boolean, nullable=False, default=False)
    idempotency_key = Column(String(128), nullable=True)
    sync_status = Column(String(64), nullable=True)
    summary = Column(Text, nullable=False)
