"""Entidades y enumeraciones del dominio LAEC."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class ApplicationStatus(StrEnum):
    PENDIENTE_SUNEDU = "PENDIENTE_SUNEDU"
    APROBADO = "APROBADO"
    OBSERVADO = "OBSERVADO"
    RECHAZADO = "RECHAZADO"
    DUPLICADO = "DUPLICADO"
    IGNORADO_TEST = "IGNORADO_TEST"


class WaJoinStatus(StrEnum):
    PENDIENTE_ENVIO = "PENDIENTE_ENVIO"
    LINK_ENVIADO = "LINK_ENVIADO"
    INGRESADO = "INGRESADO"
    NO_APLICA = "NO_APLICA"


class NotificationStatus(StrEnum):
    SENT = "SENT"
    FAILED = "FAILED"
    DRY_RUN = "DRY_RUN"


class RawFormRow(BaseModel):
    """Fila cruda leída desde Form Responses 1 (Excel o Google Sheets)."""

    source_row: int
    timestamp_raw: str | None = None
    full_name_raw: str | None = None
    phone_raw: str | None = None
    email_raw: str | None = None
    profile_raw: str | None = None
    communities_raw: str | None = None
    profession_raw: str | None = None
    dni_raw: str | None = None
    fallback_dni_raw: str | None = None
    degree_claimed_raw: str | None = None
    collegiatura_raw: str | None = None
    linkedin_raw: str | None = None


class NormalizedApplication(BaseModel):
    """Representación limpia e idempotente de una solicitud para Plantel."""

    id: str
    source_row: int
    submitted_at: datetime | None = None
    full_name_raw: str
    full_name_norm: str
    email_norm: str | None = None
    phone_raw: str | None = None
    phone_e164: str | None = None
    is_foreign_phone: bool = False
    dni: str | None = None
    dni_issue: str | None = None
    profile_raw: str | None = None
    communities_raw: str | None = None
    profession_raw: str | None = None
    degree_claimed_raw: str | None = None
    initial_status: ApplicationStatus = ApplicationStatus.PENDIENTE_SUNEDU
    initial_reason: str | None = None


class SuneduDegree(BaseModel):
    """Un grado o título devuelto por SUNEDU."""

    degree_title: str
    university: str = ""
    diploma_date: str = ""


class SuneduRecord(BaseModel):
    """Resultado consolidado de la consulta a SUNEDU para un DNI."""

    dni: str
    found: bool
    full_name: str | None = None
    degrees: list[SuneduDegree] = Field(default_factory=list)
    fetched_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    note: str | None = None


class EvaluationResult(BaseModel):
    """Decisión del motor de reglas sobre una solicitud y su registro SUNEDU."""

    status: ApplicationStatus
    reason: str
    name_match_score: float = 0.0
    matched_degree: str | None = None
    matched_university: str | None = None
    sunedu_full_name: str | None = None
