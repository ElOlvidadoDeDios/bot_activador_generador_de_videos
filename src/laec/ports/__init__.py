"""Puertos (interfaces) de la arquitectura hexagonal ligera."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from laec.domain.models import RawFormRow, SuneduRecord


class FormSourcePort(Protocol):
    """Fuente de lectura de respuestas crudas y publicación de pestañas operativas."""

    def read_raw_rows(self) -> list[RawFormRow]: ...

    def publish_validation_sheet(
        self,
        headers: Sequence[str],
        rows: Sequence[Sequence[object]],
    ) -> None: ...

    def publish_wa_queue_sheet(
        self,
        headers: Sequence[str],
        rows: Sequence[Sequence[object]],
    ) -> None: ...


class SuneduVerifierPort(Protocol):
    """Verificador de grados y títulos en SUNEDU (HITL asistido o mock en tests)."""

    def verify_batch(self, items: Sequence[tuple[str, str]]) -> list[SuneduRecord]:
        """Recibe pares `(dni, nombre_referencia)` y devuelve los registros obtenidos."""
        ...


class MailNotifierPort(Protocol):
    """Canal de envío de correos transaccionales (SMTP o Dry-Run)."""

    def send(
        self,
        *,
        to_email: str,
        subject: str,
        html_body: str,
        application_id: str,
        template_name: str,
    ) -> tuple[bool, str | None]:
        """Retorna `(enviado_ok, detalle_error_o_ruta)`."""
        ...
