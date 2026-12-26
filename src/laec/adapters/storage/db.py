"""Modelos ORM y motor SQLAlchemy 2.0 (SQLite WAL en Fase 1, PostgreSQL en Fase 2)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    event,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class ApplicationORM(Base):
    __tablename__ = "applications"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    source_row: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    full_name_raw: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name_norm: Mapped[str] = mapped_column(String(255), nullable=False)
    email_norm: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    phone_raw: Mapped[str | None] = mapped_column(String(100), nullable=True)
    phone_e164: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    is_foreign_phone: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    dni: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    dni_issue: Mapped[str | None] = mapped_column(String(64), nullable=True)

    profile_raw: Mapped[str | None] = mapped_column(String(255), nullable=True)
    communities_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    profession_raw: Mapped[str | None] = mapped_column(String(255), nullable=True)
    degree_claimed_raw: Mapped[str | None] = mapped_column(String(255), nullable=True)

    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    decision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    name_match_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    sunedu_full_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    matched_degree: Mapped[str | None] = mapped_column(String(255), nullable=True)
    matched_university: Mapped[str | None] = mapped_column(String(255), nullable=True)

    assigned_group: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    wa_status: Mapped[str] = mapped_column(String(32), default="NO_APLICA", nullable=False)
    manual_override: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class SuneduCacheORM(Base):
    __tablename__ = "sunedu_cache"

    dni: Mapped[str] = mapped_column(String(16), primary_key=True)
    found: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    full_name_sunedu: Mapped[str | None] = mapped_column(String(255), nullable=True)
    degrees_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class NotificationORM(Base):
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    application_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("applications.id", ondelete="CASCADE"), index=True
    )
    channel: Mapped[str] = mapped_column(String(32), nullable=False)
    template_name: Mapped[str] = mapped_column(String(64), nullable=False)
    recipient: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditLogORM(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    application_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ContentJobORM(Base):
    __tablename__ = "content_jobs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    topic_hash: Mapped[str] = mapped_column(String(32), nullable=False, unique=True, index=True)
    topic_title: Mapped[str] = mapped_column(String(300), nullable=False)
    source_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    script_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    output_dir: Mapped[str | None] = mapped_column(Text, nullable=True)
    video_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    cover_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)

    tiktok_publish_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    tiktok_status: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tiktok_url: Mapped[str | None] = mapped_column(Text, nullable=True)

    wa_status: Mapped[str | None] = mapped_column(String(64), nullable=True)
    wa_message_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


def create_db_engine(database_url: str) -> Engine:
    if database_url.startswith("sqlite:///"):
        db_file = database_url.removeprefix("sqlite:///")
        if db_file and db_file != ":memory:":
            Path(db_file).parent.mkdir(parents=True, exist_ok=True)

    engine = create_engine(database_url, future=True)

    if database_url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_conn, _conn_record):  # type: ignore[no-untyped-def]
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.close()

    Base.metadata.create_all(engine)
    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)
