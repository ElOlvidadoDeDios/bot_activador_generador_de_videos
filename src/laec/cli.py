"""Interfaz de línea de comandos (`laec`) para operar el pipeline de validación."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from laec.adapters.notifications.mailer import DryRunMailAdapter, GmailSmtpAdapter
from laec.adapters.notifications.templates import TemplateRenderer
from laec.adapters.sources.excel_adapter import ExcelLocalAdapter
from laec.adapters.sources.gsheets_adapter import GoogleSheetsAdapter
from laec.adapters.storage.db import create_db_engine, create_session_factory
from laec.adapters.storage.repository import StateRepository
from laec.adapters.verifiers.apisted_sunedu import (
    CREDITS_PER_SUNEDU_QUERY,
    ApistedSuneduAdapter,
)
from laec.adapters.verifiers.sunedu_hitl import SuneduPlaywrightHITLAdapter
from laec.cli_content import content_app
from laec.config import RulesConfig, Settings
from laec.domain.models import ApplicationStatus
from laec.domain.normalizer import mask_dni
from laec.logging_utils import setup_logging
from laec.ports import FormSourcePort, MailNotifierPort, SuneduVerifierPort
from laec.services.pipeline import ValidationPipeline

app = typer.Typer(
    name="laec",
    help="Automatizador LAEC — Validación Plantel (SUNEDU) y Generador Diario TikTok + WhatsApp.",
    no_args_is_help=True,
)
app.add_typer(content_app, name="content")
console = Console()


def _build_runtime(
    require_source: bool = False,
    require_templates: bool = False,
) -> tuple[Settings, RulesConfig, StateRepository, ValidationPipeline]:
    settings = Settings()
    setup_logging(settings.log_level, log_file=Path("logs/laec.log"))
    rules = settings.load_rules()
    engine = create_db_engine(settings.database_url)
    repo = StateRepository(create_session_factory(engine))

    source: FormSourcePort | None = None
    if require_source:
        if settings.source_mode == "gsheets":
            source = GoogleSheetsAdapter(
                credentials_path=settings.gsheets_credentials_path,
                spreadsheet_id=settings.gsheets_spreadsheet_id,
                raw_worksheet_name=settings.gsheets_raw_worksheet,
                validacion_worksheet_name=settings.gsheets_validacion_worksheet,
                wa_queue_worksheet_name=settings.gsheets_wa_queue_worksheet,
            )
        else:
            source = ExcelLocalAdapter(
                input_path=settings.excel_path,
                raw_sheet_name=settings.excel_raw_sheet,
                output_path=settings.excel_output_path,
                validacion_sheet_name=settings.gsheets_validacion_worksheet,
                wa_queue_sheet_name=settings.gsheets_wa_queue_worksheet,
            )

    renderer = TemplateRenderer(settings.templates_dir) if require_templates else None
    pipeline = ValidationPipeline(
        settings=settings,
        rules=rules,
        repo=repo,
        source=source,
        renderer=renderer,
    )
    return settings, rules, repo, pipeline


@app.command()
def sync() -> None:
    """Importa filas nuevas desde Excel/Google Sheets, normaliza y deduplica."""
    _, _, _, pipeline = _build_runtime(require_source=True)
    summary = pipeline.sync()

    table = Table(title="Resumen de Sincronización (Sync)")
    table.add_column("Métrica", style="cyan")
    table.add_column("Cantidad", justify="right", style="bold")
    table.add_row("Filas leídas de Form Responses 1", str(summary["raw_rows"]))
    table.add_row("Solicitudes a Plantel", str(summary["plantel_rows"]))
    table.add_row("Nuevas ingresadas a BD", str(summary["newly_ingested"]))
    table.add_row("Ya existentes (omitidas)", str(summary["already_known"]))
    console.print(table)

    new_by_status = summary["new_by_status"]
    if isinstance(new_by_status, dict) and new_by_status:
        console.print("[bold]Desglose de nuevas solicitudes:[/bold]", new_by_status)


@app.command("check-api")
def check_api() -> None:
    """Verifica conectividad y validez del token de ApisTED usando `/api/sunarp/zonas`."""
    settings, _, _, _ = _build_runtime()
    try:
        adapter = ApistedSuneduAdapter(
            token=settings.apisted_token,
            base_url=settings.apisted_base_url,
            timeout_seconds=settings.apisted_timeout_seconds,
        )
    except ValueError as exc:
        console.print(f"[red]Configuración incompleta:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    ok, status_code, detail = adapter.check_connection()
    if ok:
        console.print(f"[green]ApisTED OK (HTTP {status_code}):[/green] {detail}")
    else:
        console.print(f"[red]ApisTED falló (HTTP {status_code}):[/red] {detail}")
        raise typer.Exit(code=1)


@app.command()
def validate(
    limit: Annotated[
        int | None,
        typer.Option("--limit", "-n", help="Cantidad máxima de DNIs a consultar en esta sesión."),
    ] = None,
    mode: Annotated[
        str | None,
        typer.Option(
            "--mode",
            "-m",
            help="Modo de verificación: 'apisted' (API automatizada) o 'hitl' (navegador).",
        ),
    ] = None,
    debug_dom: Annotated[
        bool,
        typer.Option(
            "--debug-dom",
            help="Solo modo 'hitl': guarda estructura DOM en logs/sunedu_dom_debug.json.",
        ),
    ] = False,
) -> None:
    """Consulta DNIs pendientes sin caché en SUNEDU (por defecto vía ApisTED)."""
    settings, _, repo, pipeline = _build_runtime()
    selected_mode = (mode or settings.verifier_mode).strip().lower()

    verifier: SuneduVerifierPort
    if selected_mode == "apisted":
        pending_count = len(repo.get_pending_dnis_without_cache(limit=limit))
        est_credits = pending_count * CREDITS_PER_SUNEDU_QUERY
        console.print(
            f"[cyan]Modo ApisTED:[/cyan] {pending_count} DNI(s) por consultar "
            f"(estimado máx.: {est_credits:,} créditos a {CREDITS_PER_SUNEDU_QUERY}/consulta)."
        )
        verifier = ApistedSuneduAdapter(
            token=settings.apisted_token,
            base_url=settings.apisted_base_url,
            timeout_seconds=settings.apisted_timeout_seconds,
            delay_seconds=settings.apisted_delay_seconds,
            on_record=repo.save_sunedu_record,
        )
    elif selected_mode == "hitl":
        verifier = SuneduPlaywrightHITLAdapter(
            sunedu_url=settings.sunedu_url,
            delay_seconds=settings.sunedu_delay_seconds,
            on_record=repo.save_sunedu_record,
            debug_dom=debug_dom,
        )
    else:
        console.print("[red]Error:[/red] `--mode` debe ser `apisted` o `hitl`.")
        raise typer.Exit(code=1)

    summary = pipeline.validate_sunedu(verifier=verifier, limit=limit)
    console.print(
        f"[green]Sesión finalizada:[/green] cola={summary['queued']} | "
        f"consultados={summary['consulted']} | encontrados={summary['found']}"
    )
    console.print("Ejecuta [bold]laec evaluate[/bold] para aplicar las reglas de admisión.")


@app.command("cache-clear")
def cache_clear(
    dni: Annotated[
        str | None,
        typer.Option("--dni", help="DNI específico a limpiar de la caché SUNEDU."),
    ] = None,
    not_found: Annotated[
        bool,
        typer.Option(
            "--not-found",
            help="Limpia todos los DNIs guardados como NO ENCONTRADOS y los reencola.",
        ),
    ] = False,
) -> None:
    """Limpia caché SUNEDU de un DNI (o todos los no encontrados) para volver a consultarlos."""
    if not dni and not not_found:
        console.print("[red]Error:[/red] Indica `--dni <8_digitos>` o `--not-found`.")
        raise typer.Exit(code=1)
    _, _, repo, _ = _build_runtime()
    cleared, requeued = repo.clear_sunedu_cache(dni=dni, only_not_found=not_found)
    console.print(
        f"[green]Caché actualizada:[/green] eliminados={cleared} | "
        f"solicitudes reencoladas a PENDIENTE_SUNEDU={requeued}."
    )


@app.command()
def evaluate() -> None:
    """Aplica `config/rules.yaml` sobre los resultados guardados en caché SUNEDU."""
    _, _, _, pipeline = _build_runtime()
    summary = pipeline.evaluate()
    console.print(
        f"[green]Evaluación completada:[/green] evaluados={summary['evaluated']} | "
        f"esperando SUNEDU={summary['waiting_sunedu']} | estados={summary['by_status']}"
    )


@app.command()
def publish() -> None:
    """Publica las pestañas `Validacion_Plantel` y `Cola_WhatsApp` en Excel o Google Sheets."""
    settings, _, _, pipeline = _build_runtime(require_source=True, require_templates=True)
    summary = pipeline.publish()
    dest = (
        f"Google Sheet ({settings.gsheets_spreadsheet_id})"
        if settings.source_mode == "gsheets"
        else str(settings.excel_output_path)
    )
    console.print(
        f"[green]Publicación exitosa en {dest}:[/green] "
        f"Validacion_Plantel={summary['validacion_rows']} filas | "
        f"Cola_WhatsApp={summary['wa_queue_rows']} filas."
    )


@app.command()
def notify(
    send: Annotated[
        bool,
        typer.Option(
            "--send/--dry-run",
            help="Usa --send para envío real por SMTP; por defecto genera previsualizaciones HTML.",
        ),
    ] = False,
    limit: Annotated[
        int | None,
        typer.Option("--limit", "-n", help="Máximo de correos a procesar en esta corrida."),
    ] = None,
) -> None:
    """Genera previsualizaciones o envía correos automáticos (con protección anti-duplicados)."""
    settings, _, _, pipeline = _build_runtime(require_templates=True)

    use_real_smtp = send and settings.mail_mode == "smtp"
    if send and settings.mail_mode != "smtp":
        console.print(
            "[yellow]Aviso:[/yellow] `LAEC_MAIL_MODE` está en `dry_run`. "
            "Cámbialo a `smtp` en `.env` para habilitar envío real."
        )

    mailer: MailNotifierPort
    if use_real_smtp:
        mailer = GmailSmtpAdapter(
            host=settings.smtp_host,
            port=settings.smtp_port,
            user=settings.smtp_user,
            password=settings.smtp_password,
            from_name=settings.mail_from_name,
            reply_to=settings.mail_reply_to,
        )
    else:
        mailer = DryRunMailAdapter(outbox_dir=settings.dry_run_outbox_dir)

    summary = pipeline.notify(mailer=mailer, dry_run=not use_real_smtp, limit=limit)
    mode_label = "SMTP REAL" if use_real_smtp else f"DRY-RUN ({settings.dry_run_outbox_dir})"
    console.print(
        f"[bold]{mode_label}[/bold] -> procesados={summary['processed']} | "
        f"ok={summary['sent']} | fallidos={summary['failed']} | omitidos={summary['skipped']}"
    )


@app.command()
def review(
    status: Annotated[
        str,
        typer.Option(
            "--status", "-s", help="Filtrar por estado (ej. OBSERVADO, PENDIENTE_SUNEDU)."
        ),
    ] = ApplicationStatus.OBSERVADO.value,
    limit: Annotated[int, typer.Option("--limit", "-n")] = 30,
) -> None:
    """Lista solicitudes filtradas por estado para revisión manual o apelaciones."""
    _, _, repo, _ = _build_runtime()
    apps = [a for a in repo.list_all_applications() if a.status == status.upper()][:limit]

    table = Table(title=f"Solicitudes en estado {status.upper()} (mostrando {len(apps)})")
    table.add_column("ID", style="magenta")
    table.add_column("Fila", justify="right")
    table.add_column("Nombre")
    table.add_column("DNI")
    table.add_column("Motivo")

    for item in apps:
        table.add_row(
            item.id,
            str(item.source_row),
            item.full_name_raw,
            mask_dni(item.dni),
            (item.decision_reason or "")[:90],
        )
    console.print(table)


@app.command()
def decide(
    app_id: Annotated[str, typer.Argument(help="ID de la solicitud (visible en `laec review`).")],
    decision: Annotated[
        str,
        typer.Argument(help="Nuevo estado manual: APROBADO o RECHAZADO."),
    ],
    reason: Annotated[
        str,
        typer.Option("--reason", "-r", help="Motivo de la resolución manual/apelación."),
    ] = "Resolución manual del equipo administrador.",
) -> None:
    """Resuelve manualmente una apelación marcándola como override protegido."""
    normalized = decision.strip().upper()
    if normalized not in (ApplicationStatus.APROBADO.value, ApplicationStatus.RECHAZADO.value):
        console.print("[red]Error:[/red] La decisión debe ser APROBADO o RECHAZADO.")
        raise typer.Exit(code=1)

    _, _, _, pipeline = _build_runtime()
    ok = pipeline.manual_decide(app_id, ApplicationStatus(normalized), reason)
    if not ok:
        console.print(f"[red]No se encontró la solicitud con ID '{app_id}'.[/red]")
        raise typer.Exit(code=1)
    console.print(f"[green]Solicitud {app_id} actualizada manualmente a {normalized}.[/green]")


@app.command()
def stats() -> None:
    """Muestra métricas operativas de solicitudes, caché SUNEDU y correos."""
    _, rules, repo, _ = _build_runtime()
    data = repo.get_stats()

    table = Table(title="Estado General — Automatizador LAEC")
    table.add_column("Indicador", style="cyan")
    table.add_column("Valor", justify="right", style="bold")
    table.add_row("Total solicitudes Plantel en BD", str(data["total_applications"]))
    table.add_row("DNIs en caché SUNEDU", str(data["sunedu_cached_dnis"]))
    table.add_row("DNIs únicos pendientes de SUNEDU", str(data["pending_sunedu_unique_dnis"]))
    table.add_row("Correos enviados (SMTP real)", str(data["emails_sent"]))

    by_status = data["by_status"]
    if isinstance(by_status, dict):
        for st, count in sorted(by_status.items()):
            table.add_row(f"  Estado: {st}", str(count))

    for grp in rules.whatsapp_groups:
        assigned = repo.count_assigned_to_group(grp.display_name)
        est_total = grp.initial_members + assigned
        table.add_row(
            f"  Grupo WA: {grp.display_name}",
            f"{est_total}/{grp.max_capacity} (+{assigned} nuevos)",
        )

    console.print(table)


@app.command()
def backup() -> None:
    """Crea una copia de seguridad consistente de la base SQLite en `backups/`."""
    _, _, _, pipeline = _build_runtime()
    dest = pipeline.backup_sqlite()
    console.print(f"[green]Respaldo creado en:[/green] {dest}")


if __name__ == "__main__":
    app()
