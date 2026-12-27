"""Subcomandos CLI `laec content` para generar videos TikTok y activar la comunidad WhatsApp."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from laec.adapters.notifications.mailer import GmailSmtpAdapter
from laec.adapters.storage.content_repository import ContentRepository
from laec.adapters.storage.db import create_db_engine, create_session_factory
from laec.config import Settings
from laec.content.tiktok_auth import run_desktop_oauth_flow, upsert_env_values
from laec.content.tts_subtitles import (
    RECOMMENDED_EDGE_VOICES,
    EdgeTtsSynthesizer,
    ElevenLabsSynthesizer,
    OpenAiTtsSynthesizer,
    SilentTestSynthesizer,
)
from laec.content.whatsapp_activator import WhatsAppActivator
from laec.logging_utils import setup_logging
from laec.services.content_pipeline import ContentPipeline, SynthesizerPort

content_app = typer.Typer(
    name="content",
    help="Generador diario de videos TikTok (Ingeniería Civil) y activación de WhatsApp.",
    no_args_is_help=True,
)
console = Console()


def _build_content_runtime(
    *,
    silent_audio: bool = False,
) -> tuple[Settings, ContentRepository, ContentPipeline]:
    settings = Settings()
    setup_logging(settings.log_level, log_file=Path("logs/laec.log"))
    content_cfg = settings.load_content_config()
    engine = create_db_engine(settings.database_url)
    repo = ContentRepository(create_session_factory(engine))

    smtp_mailer = None
    if (
        settings.wa_activation_mode == "email_digest"
        and settings.smtp_user
        and settings.smtp_password
    ):
        smtp_mailer = GmailSmtpAdapter(
            host=settings.smtp_host,
            port=settings.smtp_port,
            user=settings.smtp_user,
            password=settings.smtp_password,
            from_name=settings.mail_from_name,
            reply_to=settings.mail_reply_to,
        )

    wa_activator = WhatsAppActivator(
        mode=settings.wa_activation_mode,
        digest_email_to=settings.wa_digest_email_to,
        smtp_mailer=smtp_mailer,
        telegram_bot_token=settings.telegram_bot_token,
        telegram_chat_id=settings.telegram_chat_id,
        evolution_api_url=settings.evolution_api_url,
        evolution_api_key=settings.evolution_api_key,
        evolution_instance=settings.evolution_instance,
        evolution_group_jids=settings.evolution_group_jids,
    )

    synth: SynthesizerPort
    if silent_audio:
        synth = SilentTestSynthesizer(seconds_per_segment=2.0)
    elif settings.tts_provider == "elevenlabs":
        synth = ElevenLabsSynthesizer(
            api_key=settings.elevenlabs_api_key,
            voice_id=settings.elevenlabs_voice_id,
            model_id=settings.elevenlabs_model_id,
        )
    elif settings.tts_provider == "openai":
        synth = OpenAiTtsSynthesizer(
            api_key=settings.openai_api_key,
            voice=settings.openai_tts_voice,
        )
    else:
        synth = EdgeTtsSynthesizer(content_cfg.video)

    pipeline = ContentPipeline(
        settings=settings,
        content_cfg=content_cfg,
        repo=repo,
        synthesizer=synth,
        wa_activator=wa_activator,
    )
    return settings, repo, pipeline


@content_app.command()
def discover(
    limit: Annotated[int, typer.Option("--limit", "-n", help="Número de temas a mostrar.")] = 8,
) -> None:
    """Busca tendencias y noticias actuales de ingeniería civil en Perú/LATAM."""
    _, _, pipeline = _build_content_runtime()
    topics = pipeline.discover_topics(limit=limit)

    table = Table(title=f"Radar de Tendencias — Ingeniería Civil ({len(topics)} temas nuevos)")
    table.add_column("#", justify="right", style="cyan")
    table.add_column("Fuente", style="magenta")
    table.add_column("Título")
    table.add_column("Fecha")

    for idx, topic in enumerate(topics, start=1):
        date_str = topic.published_at.strftime("%Y-%m-%d") if topic.published_at else "-"
        table.add_row(str(idx), topic.source_name, topic.title, date_str)
    console.print(table)


@content_app.command()
def generate(
    topic: Annotated[
        str | None,
        typer.Option("--topic", "-t", help="Tema específico (si se omite, usa el radar diario)."),
    ] = None,
    no_pexels: Annotated[
        bool,
        typer.Option("--no-pexels", help="Usa tarjetas infográficas LAEC sin consultar Pexels."),
    ] = False,
    silent_audio: Annotated[
        bool,
        typer.Option("--silent-audio", help="Solo pruebas offline: audio silencioso sin edge-tts."),
    ] = False,
) -> None:
    """Genera guion (Gemini/OpenAI), voz Camila (es-PE), subtítulos y video MP4 9:16."""
    _, _, pipeline = _build_content_runtime(silent_audio=silent_audio)
    job, script = pipeline.generate_video(custom_topic=topic, use_pexels=not no_pexels)
    console.print(f"[green]Video generado con éxito:[/green] ID=[bold]{job.id}[/bold]")
    console.print(f"  Título:   {script.title}")
    console.print(f"  Duración: {job.duration_seconds:.1f}s")
    console.print(f"  MP4:      {job.video_path}")
    console.print(f"  Portada:  {job.cover_path}")


@content_app.command("publish-tiktok")
def publish_tiktok(
    job_id: Annotated[
        str | None,
        typer.Argument(help="ID del trabajo (si se omite, toma el más reciente)."),
    ] = None,
) -> None:
    """Sube el video a TikTok Content Posting API (`local`, `inbox` o `direct`)."""
    _, repo, pipeline = _build_content_runtime()
    target_id = job_id
    if not target_id:
        latest = repo.get_latest_job()
        if latest is None:
            console.print("[red]No hay videos generados todavía.[/red]")
            raise typer.Exit(code=1)
        target_id = latest.id

    res = pipeline.publish_tiktok(target_id)
    console.print(
        f"[green]TikTok ({res.mode}):[/green] estado=[bold]{res.status}[/bold] | {res.detail}"
    )


@content_app.command("activate-wa")
def activate_wa(
    job_id: Annotated[
        str | None,
        typer.Argument(help="ID del trabajo (si se omite, toma el más reciente)."),
    ] = None,
    tiktok_url: Annotated[
        str | None,
        typer.Option("--tiktok-url", "-u", help="Enlace exacto del TikTok publicado."),
    ] = None,
) -> None:
    """Genera o envía la publicación diaria de activación para la comunidad WhatsApp."""
    _, repo, pipeline = _build_content_runtime()
    target_id = job_id
    if not target_id:
        latest = repo.get_latest_job()
        if latest is None:
            console.print("[red]No hay videos generados todavía.[/red]")
            raise typer.Exit(code=1)
        target_id = latest.id

    res = pipeline.activate_whatsapp(target_id, tiktok_url=tiktok_url)
    console.print(
        f"[green]Activación WA ({res.mode}):[/green] estado=[bold]{res.status}[/bold] | "
        f"{res.detail}"
    )


@content_app.command("run-daily")
def run_daily(
    topic: Annotated[
        str | None,
        typer.Option("--topic", "-t", help="Tema opcional; si se omite usa el radar automático."),
    ] = None,
    no_pexels: Annotated[
        bool,
        typer.Option("--no-pexels", help="Renderiza usando tarjetas infográficas LAEC."),
    ] = False,
    silent_audio: Annotated[
        bool,
        typer.Option("--silent-audio", help="Solo pruebas offline sin internet."),
    ] = False,
) -> None:
    """Ejecuta el ciclo diario completo: Radar -> Guion -> Video -> TikTok -> WhatsApp."""
    _, _, pipeline = _build_content_runtime(silent_audio=silent_audio)
    result = pipeline.run_daily(custom_topic=topic, use_pexels=not no_pexels)
    console.print("[bold green]Ciclo diario LAEC completado[/bold green]")
    for k, v in result.items():
        console.print(f"  [cyan]{k}:[/cyan] {v}")


@content_app.command("tiktok-auth")
def tiktok_auth(
    port: Annotated[
        int, typer.Option("--port", help="Puerto local del Redirect URI (por defecto 8765).")
    ] = 8765,
    env_file: Annotated[
        Path, typer.Option("--env-file", help="Archivo .env donde guardar los tokens.")
    ] = Path(".env"),
    set_mode: Annotated[
        str,
        typer.Option("--set-mode", help="Modo TikTok a dejar activo: inbox o direct."),
    ] = "inbox",
) -> None:
    """Autoriza tu cuenta de TikTok (Desktop OAuth2 + PKCE) y guarda tokens en `.env`."""
    settings = Settings()
    if not settings.tiktok_client_key.strip() or not settings.tiktok_client_secret.strip():
        console.print(
            "[red]Faltan credenciales:[/red] Primero pega `LAEC_TIKTOK_CLIENT_KEY` y "
            "`LAEC_TIKTOK_CLIENT_SECRET` (de tu Sandbox o Production) en `.env`."
        )
        raise typer.Exit(code=1)

    bundle = run_desktop_oauth_flow(
        client_key=settings.tiktok_client_key,
        client_secret=settings.tiktok_client_secret,
        port=port,
    )
    upsert_env_values(
        env_file,
        {
            "LAEC_TIKTOK_ACCESS_TOKEN": bundle.access_token,
            "LAEC_TIKTOK_REFRESH_TOKEN": bundle.refresh_token,
            "LAEC_TIKTOK_MODE": set_mode,
        },
    )
    console.print(
        f"[green]Tokens guardados correctamente en {env_file}![/green] "
        f"(scopes={bundle.scope or 'ok'}, modo={set_mode})."
    )
    console.print(
        "Ya puedes probar subir tu último video con: "
        "[bold]laec content publish-tiktok[/bold]"
    )


@content_app.command("preview-voices")
def preview_voices() -> None:
    """Genera 3 muestras MP3 cortas (Salomé, Dalia, Camila) para elegir la voz más natural."""
    settings = Settings()
    content_cfg = settings.load_content_config()
    synth = EdgeTtsSynthesizer(content_cfg.video)
    out_dir = Path("output/voice_previews")
    sample = (
        "¿Sabías que un mal sustento en un adicional de obra puede frenar tu valorización "
        "por meses? Quédate, que en 45 segundos te explico cómo evitarlo en Perú."
    )
    for voice_id, label in RECOMMENDED_EDGE_VOICES:
        out_path = out_dir / f"{voice_id}.mp3"
        synth.generate_voice_preview(voice_id, sample, out_path)
        console.print(f"[green]Muestra lista:[/green] {out_path}  — {label}")
    console.print(
        "\nEscucha los 3 archivos y cambia `video.voice` en [bold]config/content.yaml[/bold] "
        "por tu favorita."
    )


@content_app.command("list")
def list_jobs(
    limit: Annotated[int, typer.Option("--limit", "-n")] = 15,
) -> None:
    """Lista el historial de videos generados y su estado en TikTok/WhatsApp."""
    _, repo, _ = _build_content_runtime()
    jobs = repo.list_jobs(limit=limit)
    table = Table(title=f"Historial de Contenido LAEC ({len(jobs)} registros)")
    table.add_column("ID", style="magenta")
    table.add_column("Estado", style="cyan")
    table.add_column("Duración", justify="right")
    table.add_column("TikTok")
    table.add_column("WhatsApp")
    table.add_column("Tema")

    for j in jobs:
        dur = f"{j.duration_seconds:.1f}s" if j.duration_seconds else "-"
        table.add_row(
            j.id,
            j.status,
            dur,
            j.tiktok_status or "-",
            j.wa_status or "-",
            j.topic_title[:55],
        )
    console.print(table)
