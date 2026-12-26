"""Repositorio de persistencia para solicitudes, caché SUNEDU, notificaciones y auditoría."""

from __future__ import annotations

import json
from collections import Counter

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from laec.adapters.storage.db import (
    ApplicationORM,
    AuditLogORM,
    NotificationORM,
    SuneduCacheORM,
    utcnow,
)
from laec.domain.models import (
    ApplicationStatus,
    EvaluationResult,
    NormalizedApplication,
    NotificationStatus,
    SuneduDegree,
    SuneduRecord,
    WaJoinStatus,
)


class StateRepository:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def _log(self, session: Session, app_id: str | None, action: str, detail: str) -> None:
        session.add(AuditLogORM(application_id=app_id, action=action, detail=detail))

    def ingest_application(self, app: NormalizedApplication) -> tuple[bool, str]:
        """Inserta una solicitud nueva respetando idempotencia y deduplicación por DNI/WhatsApp.

        Retorna `(es_nueva, estado_asignado)`.
        """
        with self._session_factory() as session:
            existing = session.get(ApplicationORM, app.id)
            if existing is not None:
                return False, existing.status

            status = app.initial_status
            reason = app.initial_reason

            # Deduplicación contra registros previos válidos (no test ni duplicado)
            if status not in (ApplicationStatus.IGNORADO_TEST, ApplicationStatus.DUPLICADO):
                dup_reason = self._resolve_duplicates(session, app)
                if dup_reason is not None:
                    status = ApplicationStatus.DUPLICADO
                    reason = dup_reason

            record = ApplicationORM(
                id=app.id,
                source_row=app.source_row,
                submitted_at=app.submitted_at,
                full_name_raw=app.full_name_raw,
                full_name_norm=app.full_name_norm,
                email_norm=app.email_norm,
                phone_raw=app.phone_raw,
                phone_e164=app.phone_e164,
                is_foreign_phone=app.is_foreign_phone,
                dni=app.dni,
                dni_issue=app.dni_issue,
                profile_raw=app.profile_raw,
                communities_raw=app.communities_raw,
                profession_raw=app.profession_raw,
                degree_claimed_raw=app.degree_claimed_raw,
                status=status.value,
                decision_reason=reason,
                wa_status=WaJoinStatus.NO_APLICA.value,
            )
            session.add(record)
            self._log(
                session,
                app.id,
                "INGESTED",
                f"Fila {app.source_row} ingresada con estado {status.value}",
            )
            session.commit()
            return True, status.value

    def _resolve_duplicates(
        self, session: Session, app: NormalizedApplication
    ) -> str | None:
        ignored = (ApplicationStatus.IGNORADO_TEST.value, ApplicationStatus.DUPLICADO.value)
        if app.dni:
            stmt = (
                select(ApplicationORM.source_row)
                .where(ApplicationORM.dni == app.dni, ApplicationORM.status.notin_(ignored))
                .order_by(ApplicationORM.source_row.asc())
                .limit(1)
            )
            prev_row = session.scalar(stmt)
            if prev_row is not None:
                return f"DNI ya registrado previamente en la fila {prev_row}."

        if app.phone_e164:
            stmt_phone = (
                select(ApplicationORM)
                .where(
                    ApplicationORM.phone_e164 == app.phone_e164,
                    ApplicationORM.status.notin_(ignored),
                )
                .order_by(ApplicationORM.source_row.asc())
            )
            prev_matches = list(session.scalars(stmt_phone).all())
            if prev_matches:
                # Si el nuevo registro SÍ trae DNI válido y todos los previos con ese teléfono
                # no tenían DNI (ej. formulario antiguo o perfil Empresa), promovemos el nuevo
                # y marcamos los previos incompletos como DUPLICADO.
                if app.dni and all(m.dni is None for m in prev_matches):
                    for prev in prev_matches:
                        prev.status = ApplicationStatus.DUPLICADO.value
                        prev.decision_reason = (
                            f"Reemplazada por solicitud más completa con DNI en la fila "
                            f"{app.source_row}."
                        )
                        self._log(
                            session,
                            prev.id,
                            "SUPERSEDED_BY_DNI",
                            f"Reemplazada por fila {app.source_row}",
                        )
                    return None
                return (
                    f"Número de WhatsApp ya registrado previamente en la fila "
                    f"{prev_matches[0].source_row}."
                )

        return None

    def get_pending_dnis_without_cache(self, limit: int | None = None) -> list[tuple[str, str]]:
        """Devuelve pares únicos `(dni, nombre_referencia)` pendientes de consulta a SUNEDU."""
        with self._session_factory() as session:
            cached_subq = select(SuneduCacheORM.dni)
            stmt = (
                select(ApplicationORM.dni, ApplicationORM.full_name_raw)
                .where(
                    ApplicationORM.status == ApplicationStatus.PENDIENTE_SUNEDU.value,
                    ApplicationORM.dni.is_not(None),
                    ApplicationORM.dni.notin_(cached_subq),
                )
                .order_by(ApplicationORM.source_row.asc())
            )
            rows = session.execute(stmt).all()
            seen: set[str] = set()
            result: list[tuple[str, str]] = []
            for dni, name in rows:
                if dni and dni not in seen:
                    seen.add(dni)
                    result.append((dni, name))
                    if limit is not None and len(result) >= limit:
                        break
            return result

    def save_sunedu_record(self, record: SuneduRecord) -> None:
        degrees_payload = json.dumps(
            [deg.model_dump() for deg in record.degrees], ensure_ascii=False
        )
        with self._session_factory() as session:
            existing = session.get(SuneduCacheORM, record.dni)
            if existing is None:
                session.add(
                    SuneduCacheORM(
                        dni=record.dni,
                        found=record.found,
                        full_name_sunedu=record.full_name,
                        degrees_json=degrees_payload,
                        note=record.note,
                        fetched_at=record.fetched_at,
                    )
                )
            else:
                existing.found = record.found
                existing.full_name_sunedu = record.full_name
                existing.degrees_json = degrees_payload
                existing.note = record.note
                existing.fetched_at = record.fetched_at

            self._log(
                session,
                None,
                "SUNEDU_CACHED",
                f"Resultado guardado en caché (found={record.found}, grados={len(record.degrees)})",
            )
            session.commit()

    def get_sunedu_record(self, dni: str) -> SuneduRecord | None:
        with self._session_factory() as session:
            row = session.get(SuneduCacheORM, dni)
            if row is None:
                return None
            degrees_raw = json.loads(row.degrees_json or "[]")
            return SuneduRecord(
                dni=row.dni,
                found=row.found,
                full_name=row.full_name_sunedu,
                degrees=[SuneduDegree.model_validate(d) for d in degrees_raw],
                fetched_at=row.fetched_at,
                note=row.note,
            )

    def clear_sunedu_cache(
        self, *, dni: str | None = None, only_not_found: bool = False
    ) -> tuple[int, int]:
        """Elimina entradas de `sunedu_cache` y devuelve esas solicitudes a `PENDIENTE_SUNEDU`.

        Retorna `(cache_eliminados, solicitudes_reencoladas)`.
        """
        with self._session_factory() as session:
            stmt = select(SuneduCacheORM)
            if dni:
                stmt = stmt.where(SuneduCacheORM.dni == dni.strip())
            elif only_not_found:
                stmt = stmt.where(SuneduCacheORM.found.is_(False))
            else:
                return 0, 0

            cache_rows = list(session.scalars(stmt).all())
            dnis_cleared = [c.dni for c in cache_rows]
            for c_row in cache_rows:
                session.delete(c_row)

            requeued = 0
            if dnis_cleared:
                apps_stmt = select(ApplicationORM).where(
                    ApplicationORM.dni.in_(dnis_cleared),
                    ApplicationORM.manual_override.is_(False),
                    ApplicationORM.status.notin_(
                        (ApplicationStatus.DUPLICADO.value, ApplicationStatus.IGNORADO_TEST.value)
                    ),
                )
                for app in session.scalars(apps_stmt).all():
                    app.status = ApplicationStatus.PENDIENTE_SUNEDU.value
                    app.decision_reason = None
                    app.name_match_score = 0.0
                    app.sunedu_full_name = None
                    app.matched_degree = None
                    app.matched_university = None
                    app.assigned_group = None
                    app.validated_at = None
                    requeued += 1

            self._log(
                session,
                None,
                "SUNEDU_CACHE_CLEARED",
                f"Limpiados={len(dnis_cleared)} | Reencolados={requeued}",
            )
            session.commit()
            return len(dnis_cleared), requeued

    def list_evaluable_applications(self) -> list[ApplicationORM]:
        """Solicitudes con DNI válido que pueden (re)evaluarse contra la caché SUNEDU."""
        excluded = (
            ApplicationStatus.DUPLICADO.value,
            ApplicationStatus.IGNORADO_TEST.value,
        )
        with self._session_factory() as session:
            stmt = (
                select(ApplicationORM)
                .where(
                    ApplicationORM.dni.is_not(None),
                    ApplicationORM.manual_override.is_(False),
                    ApplicationORM.status.notin_(excluded),
                )
                .order_by(ApplicationORM.source_row.asc())
            )
            return list(session.scalars(stmt).all())

    def update_evaluation(
        self,
        app_id: str,
        result: EvaluationResult,
        assigned_group: str | None,
    ) -> None:
        with self._session_factory() as session:
            app = session.get(ApplicationORM, app_id)
            if app is None:
                return
            app.status = result.status.value
            app.decision_reason = result.reason
            app.name_match_score = result.name_match_score
            app.sunedu_full_name = result.sunedu_full_name
            app.matched_degree = result.matched_degree
            app.matched_university = result.matched_university
            app.validated_at = utcnow()

            if result.status == ApplicationStatus.APROBADO:
                app.assigned_group = assigned_group
                if app.wa_status == WaJoinStatus.NO_APLICA.value:
                    app.wa_status = WaJoinStatus.PENDIENTE_ENVIO.value
            else:
                app.assigned_group = None
                app.wa_status = WaJoinStatus.NO_APLICA.value

            self._log(
                session,
                app_id,
                "EVALUATED",
                f"Estado={result.status.value} | Score={result.name_match_score:.1f}%",
            )
            session.commit()

    def apply_manual_decision(
        self,
        app_id: str,
        status: ApplicationStatus,
        reason: str,
        assigned_group: str | None = None,
    ) -> bool:
        """Aplica resolución manual de apelación marcando `manual_override=True`."""
        with self._session_factory() as session:
            app = session.get(ApplicationORM, app_id)
            if app is None:
                return False
            app.status = status.value
            app.decision_reason = reason
            app.manual_override = True
            app.validated_at = utcnow()
            if status == ApplicationStatus.APROBADO:
                app.assigned_group = assigned_group
                if app.wa_status == WaJoinStatus.NO_APLICA.value:
                    app.wa_status = WaJoinStatus.PENDIENTE_ENVIO.value
            else:
                app.assigned_group = None
                app.wa_status = WaJoinStatus.NO_APLICA.value
            self._log(session, app_id, "MANUAL_OVERRIDE", f"Estado={status.value} | {reason}")
            session.commit()
            return True

    def count_assigned_to_group(self, group_name: str) -> int:
        with self._session_factory() as session:
            stmt = select(func.count(ApplicationORM.id)).where(
                ApplicationORM.status == ApplicationStatus.APROBADO.value,
                ApplicationORM.assigned_group == group_name,
            )
            return int(session.scalar(stmt) or 0)

    def list_all_applications(self) -> list[ApplicationORM]:
        with self._session_factory() as session:
            stmt = select(ApplicationORM).order_by(ApplicationORM.source_row.asc())
            return list(session.scalars(stmt).all())

    def list_approved_applications(self) -> list[ApplicationORM]:
        with self._session_factory() as session:
            stmt = (
                select(ApplicationORM)
                .where(ApplicationORM.status == ApplicationStatus.APROBADO.value)
                .order_by(ApplicationORM.source_row.asc())
            )
            return list(session.scalars(stmt).all())

    def has_sent_notification(self, app_id: str, template_name: str) -> bool:
        with self._session_factory() as session:
            stmt = (
                select(NotificationORM.id)
                .where(
                    NotificationORM.application_id == app_id,
                    NotificationORM.template_name == template_name,
                    NotificationORM.status == NotificationStatus.SENT.value,
                )
                .limit(1)
            )
            return session.scalar(stmt) is not None

    def get_sent_map(self) -> dict[str, str]:
        """Devuelve un mapa `application_id -> último template enviado con éxito`."""
        with self._session_factory() as session:
            stmt = (
                select(NotificationORM.application_id, NotificationORM.template_name)
                .where(NotificationORM.status == NotificationStatus.SENT.value)
                .order_by(NotificationORM.sent_at.asc())
            )
            return {app_id: tpl for app_id, tpl in session.execute(stmt).all()}

    def record_notification(
        self,
        *,
        application_id: str,
        channel: str,
        template_name: str,
        recipient: str,
        status: NotificationStatus,
        detail: str | None = None,
    ) -> None:
        with self._session_factory() as session:
            session.add(
                NotificationORM(
                    application_id=application_id,
                    channel=channel,
                    template_name=template_name,
                    recipient=recipient,
                    status=status.value,
                    detail=detail,
                )
            )
            if status == NotificationStatus.SENT and template_name == "aprobado":
                app = session.get(ApplicationORM, application_id)
                if app is not None and app.wa_status == WaJoinStatus.PENDIENTE_ENVIO.value:
                    app.wa_status = WaJoinStatus.LINK_ENVIADO.value
            session.commit()

    def get_stats(self) -> dict[str, object]:
        with self._session_factory() as session:
            statuses = session.scalars(select(ApplicationORM.status)).all()
            counts = Counter(statuses)
            cached_total = int(session.scalar(select(func.count(SuneduCacheORM.dni))) or 0)
            sent_emails = int(
                session.scalar(
                    select(func.count(NotificationORM.id)).where(
                        NotificationORM.status == NotificationStatus.SENT.value
                    )
                )
                or 0
            )
            pending_sunedu_no_cache = len(self.get_pending_dnis_without_cache())
            return {
                "total_applications": len(statuses),
                "by_status": dict(counts),
                "sunedu_cached_dnis": cached_total,
                "pending_sunedu_unique_dnis": pending_sunedu_no_cache,
                "emails_sent": sent_emails,
            }
