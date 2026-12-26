"""Orquestación por etapas idempotentes: sync -> validate -> evaluate -> publish -> notify."""

from __future__ import annotations

import logging
import sqlite3
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from laec.adapters.notifications.templates import TemplateRenderer, build_wa_me_link
from laec.adapters.storage.db import ApplicationORM
from laec.adapters.storage.repository import StateRepository
from laec.config import RulesConfig, Settings, WhatsAppGroupRule
from laec.domain.models import ApplicationStatus, NotificationStatus
from laec.domain.normalizer import mask_dni, normalize_form_row
from laec.domain.rules_engine import evaluate_sunedu_result
from laec.ports import FormSourcePort, MailNotifierPort, SuneduVerifierPort

logger = logging.getLogger("laec.pipeline")


class ValidationPipeline:
    def __init__(
        self,
        *,
        settings: Settings,
        rules: RulesConfig,
        repo: StateRepository,
        source: FormSourcePort | None = None,
        renderer: TemplateRenderer | None = None,
    ) -> None:
        self._settings = settings
        self._rules = rules
        self._repo = repo
        self._source = source
        self._renderer = renderer

    def sync(self) -> dict[str, object]:
        """Etapa 1: Lee respuestas crudas, filtra Plantel, normaliza y deduplica."""
        if self._source is None:
            raise RuntimeError("No se configuró una fuente de datos (FormSourcePort).")

        raw_rows = self._source.read_raw_rows()
        plantel_rows = 0
        newly_ingested = 0
        already_known = 0
        new_by_status: Counter[str] = Counter()

        for raw in raw_rows:
            app = normalize_form_row(raw, self._rules)
            if app is None:
                continue
            plantel_rows += 1
            created, status = self._repo.ingest_application(app)
            if created:
                newly_ingested += 1
                new_by_status[status] += 1
            else:
                already_known += 1

        summary = {
            "raw_rows": len(raw_rows),
            "plantel_rows": plantel_rows,
            "newly_ingested": newly_ingested,
            "already_known": already_known,
            "new_by_status": dict(new_by_status),
        }
        logger.info("Sync completado: %s", summary)
        return summary

    def validate_sunedu(
        self, verifier: SuneduVerifierPort, limit: int | None = None
    ) -> dict[str, int]:
        """Etapa 2: Consulta en SUNEDU solo DNIs pendientes que aún no están en caché."""
        pending = self._repo.get_pending_dnis_without_cache(limit=limit)
        if not pending:
            return {"queued": 0, "consulted": 0, "found": 0}

        records = verifier.verify_batch(pending)
        found_count = 0
        for rec in records:
            self._repo.save_sunedu_record(rec)
            if rec.found:
                found_count += 1

        return {
            "queued": len(pending),
            "consulted": len(records),
            "found": found_count,
        }

    def _find_group_rule(self, display_name: str | None) -> WhatsAppGroupRule | None:
        if not display_name:
            return None
        for grp in self._rules.whatsapp_groups:
            if grp.display_name == display_name or grp.code == display_name:
                return grp
        return None

    def _select_active_group(self, existing_group: str | None = None) -> str | None:
        if existing_group:
            return existing_group

        for grp in self._rules.whatsapp_groups:
            if not grp.active:
                continue
            assigned_in_db = self._repo.count_assigned_to_group(grp.display_name)
            if grp.initial_members + assigned_in_db < grp.max_capacity:
                return grp.display_name
        return None

    def evaluate(self) -> dict[str, object]:
        """Etapa 3: Aplica `rules.yaml` sobre solicitudes con resultado SUNEDU en caché."""
        apps = self._repo.list_evaluable_applications()
        evaluated = 0
        waiting_sunedu = 0
        by_status: Counter[str] = Counter()

        for app in apps:
            if not app.dni:
                continue
            sunedu = self._repo.get_sunedu_record(app.dni)
            if sunedu is None:
                waiting_sunedu += 1
                continue

            result = evaluate_sunedu_result(app.full_name_raw, sunedu, self._rules)
            assigned_group = (
                self._select_active_group(app.assigned_group)
                if result.status == ApplicationStatus.APROBADO
                else None
            )
            self._repo.update_evaluation(app.id, result, assigned_group)
            evaluated += 1
            by_status[result.status.value] += 1

        summary = {
            "evaluated": evaluated,
            "waiting_sunedu": waiting_sunedu,
            "by_status": dict(by_status),
        }
        logger.info("Evaluación completada: %s", summary)
        return summary

    def _build_wa_link_for_app(self, app: ApplicationORM) -> str:
        if not app.phone_e164 or not app.assigned_group:
            return ""
        grp = self._find_group_rule(app.assigned_group)
        invite_link = self._settings.resolve_group_link(grp) if grp else ""
        if self._renderer is not None:
            msg = self._renderer.render_text(
                "wa_mensaje.txt",
                {
                    "full_name": app.full_name_raw,
                    "group_name": app.assigned_group,
                    "group_invite_link": invite_link,
                },
            )
        else:
            msg = (
                f"Hola {app.full_name_raw}, tu perfil fue validado para "
                f"{app.assigned_group}: {invite_link}"
            )
        return build_wa_me_link(app.phone_e164, msg)

    def publish(self) -> dict[str, int]:
        """Etapa 4: Publica pestañas `Validacion_Plantel` y `Cola_WhatsApp`."""
        if self._source is None:
            raise RuntimeError("No se configuró una fuente de datos (FormSourcePort).")

        all_apps = self._repo.list_all_applications()
        sent_map = self._repo.get_sent_map()

        val_headers = [
            "ID",
            "Fila_Origen",
            "Fecha_Registro",
            "Nombre_Formulario",
            "DNI",
            "Telefono_Norm",
            "Correo",
            "Estado_Validacion",
            "Motivo",
            "Score_Nombre",
            "Nombre_SUNEDU",
            "Grado_Titulo_SUNEDU",
            "Universidad_SUNEDU",
            "Grupo_Asignado",
            "Estado_Ingreso_WA",
            "Correo_Enviado",
            "Fecha_Validacion",
        ]
        val_rows: list[list[object]] = []
        for app in all_apps:
            val_rows.append(
                [
                    app.id,
                    app.source_row,
                    app.submitted_at.strftime("%Y-%m-%d %H:%M:%S") if app.submitted_at else "",
                    app.full_name_raw,
                    app.dni or "",
                    app.phone_e164 or (app.phone_raw or ""),
                    app.email_norm or "",
                    app.status,
                    app.decision_reason or "",
                    round(app.name_match_score, 1),
                    app.sunedu_full_name or "",
                    app.matched_degree or "",
                    app.matched_university or "",
                    app.assigned_group or "",
                    app.wa_status,
                    sent_map.get(app.id, "NO"),
                    app.validated_at.strftime("%Y-%m-%d %H:%M:%S") if app.validated_at else "",
                ]
            )

        self._source.publish_validation_sheet(val_headers, val_rows)

        approved_apps = self._repo.list_approved_applications()
        wa_headers = [
            "ID",
            "Fila_Origen",
            "Nombre",
            "Telefono_Norm",
            "Grupo_Asignado",
            "Estado_WA",
            "Link_WA_Rapido",
        ]
        wa_rows: list[list[object]] = []
        for app in approved_apps:
            wa_rows.append(
                [
                    app.id,
                    app.source_row,
                    app.full_name_raw,
                    app.phone_e164 or "",
                    app.assigned_group or "",
                    app.wa_status,
                    self._build_wa_link_for_app(app),
                ]
            )

        self._source.publish_wa_queue_sheet(wa_headers, wa_rows)

        return {
            "validacion_rows": len(val_rows),
            "wa_queue_rows": len(wa_rows),
        }

    def notify(
        self,
        mailer: MailNotifierPort,
        *,
        dry_run: bool = True,
        limit: int | None = None,
    ) -> dict[str, int]:
        """Etapa 5: Envía (o previsualiza) correos respetando idempotencia por template."""
        if self._renderer is None:
            raise RuntimeError("No se configuró TemplateRenderer para notificaciones.")

        all_apps = self._repo.list_all_applications()
        processed = 0
        sent = 0
        failed = 0
        skipped = 0

        for app in all_apps:
            template_name, subject = self._resolve_notification_plan(app)
            if template_name is None or subject is None:
                continue
            if not app.email_norm:
                skipped += 1
                continue
            if self._repo.has_sent_notification(app.id, template_name):
                skipped += 1
                continue

            if limit is not None and processed >= limit:
                break

            grp = self._find_group_rule(app.assigned_group)
            invite_link = self._settings.resolve_group_link(grp) if grp else ""

            html_body = self._renderer.render_html(
                template_name,
                {
                    "full_name": app.full_name_raw,
                    "phone_e164": app.phone_e164 or (app.phone_raw or "No registrado"),
                    "group_name": app.assigned_group or "Plantel Profesional Técnico",
                    "group_invite_link": invite_link,
                    "reason": app.decision_reason or "Validación pendiente.",
                    "appeal_contact_email": self._settings.appeal_contact_email,
                },
            )

            ok, detail = mailer.send(
                to_email=app.email_norm,
                subject=subject,
                html_body=html_body,
                application_id=app.id,
                template_name=template_name,
            )
            processed += 1

            if ok:
                sent += 1
                status_enum = (
                    NotificationStatus.DRY_RUN if dry_run else NotificationStatus.SENT
                )
            else:
                failed += 1
                status_enum = NotificationStatus.FAILED
                logger.warning(
                    "Falló notificación para %s (DNI %s): %s",
                    app.id,
                    mask_dni(app.dni),
                    detail,
                )

            self._repo.record_notification(
                application_id=app.id,
                channel="EMAIL",
                template_name=template_name,
                recipient=app.email_norm,
                status=status_enum,
                detail=detail,
            )

        return {"processed": processed, "sent": sent, "failed": failed, "skipped": skipped}

    def _resolve_notification_plan(self, app: ApplicationORM) -> tuple[str | None, str | None]:
        notif = self._rules.notifications
        if app.status == ApplicationStatus.APROBADO.value and notif.send_on_approved:
            return "aprobado", notif.subjects.approved
        if app.status == ApplicationStatus.OBSERVADO.value and notif.send_on_observed:
            if app.dni is None and not notif.send_on_observed_without_dni:
                return None, None
            return "observado", notif.subjects.observed
        if app.status == ApplicationStatus.RECHAZADO.value and notif.send_on_rejected:
            return "rechazado", notif.subjects.rejected
        return None, None

    def manual_decide(
        self, app_id: str, decision: ApplicationStatus, reason: str
    ) -> bool:
        assigned_group = (
            self._select_active_group() if decision == ApplicationStatus.APROBADO else None
        )
        return self._repo.apply_manual_decision(
            app_id=app_id,
            status=decision,
            reason=reason,
            assigned_group=assigned_group,
        )

    def backup_sqlite(self, backups_dir: Path = Path("backups")) -> Path:
        if not self._settings.database_url.startswith("sqlite:///"):
            raise ValueError(
                "El respaldo automático integrado solo aplica para SQLite local "
                "(en PostgreSQL usar pg_dump)."
            )
        src_path = Path(self._settings.database_url.removeprefix("sqlite:///"))
        if not src_path.exists():
            raise FileNotFoundError(f"No existe la base SQLite en {src_path}")

        backups_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        dest_path = backups_dir / f"laec_backup_{stamp}.db"

        src_conn = sqlite3.connect(src_path)
        dst_conn = sqlite3.connect(dest_path)
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()
        return dest_path
