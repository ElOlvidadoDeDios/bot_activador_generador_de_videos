"""Orquestador del pipeline diario de contenido (Radar -> Guion -> Video -> TikTok -> WA)."""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from laec.adapters.storage.content_repository import ContentRepository
from laec.adapters.storage.db import ContentJobORM
from laec.config import ContentConfig, Settings
from laec.content.models import NarrationSegment, TopicCandidate, VideoScript
from laec.content.script_generator import ScriptGenerator
from laec.content.tiktok_publisher import TikTokPublisher, TikTokPublishResult
from laec.content.topic_radar import TopicRadar, make_topic_hash
from laec.content.tts_subtitles import EdgeTtsSynthesizer, SynthesizedSegment
from laec.content.video_renderer import VideoRenderer
from laec.content.whatsapp_activator import ActivationResult, WhatsAppActivator

logger = logging.getLogger("laec.content.pipeline")


class SynthesizerPort(Protocol):
    def synthesize_segments(
        self, segments: list[NarrationSegment], work_dir: Path
    ) -> list[SynthesizedSegment]: ...


def _slugify(text: str, max_len: int = 36) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", text.lower()).strip("_")
    return (slug[:max_len] or "video").strip("_")


class ContentPipeline:
    def __init__(
        self,
        *,
        settings: Settings,
        content_cfg: ContentConfig,
        repo: ContentRepository,
        radar: TopicRadar | None = None,
        script_gen: ScriptGenerator | None = None,
        synthesizer: SynthesizerPort | None = None,
        renderer: VideoRenderer | None = None,
        tiktok_publisher: TikTokPublisher | None = None,
        wa_activator: WhatsAppActivator | None = None,
    ) -> None:
        self._settings = settings
        self._cfg = content_cfg
        self._repo = repo
        self._radar = radar or TopicRadar(content_cfg.radar)
        self._script_gen = script_gen or ScriptGenerator(
            provider=settings.llm_provider,
            gemini_api_key=settings.gemini_api_key,
            gemini_model=settings.gemini_model,
            openai_api_key=settings.openai_api_key,
            openai_model=settings.openai_model,
        )
        self._synthesizer: SynthesizerPort = synthesizer or EdgeTtsSynthesizer(content_cfg.video)
        self._renderer = renderer or VideoRenderer(
            content_cfg=content_cfg,
            pixabay_api_key=settings.pixabay_api_key,
            pexels_api_key=settings.pexels_api_key,
            local_clips_dir=settings.local_clips_dir,
            background_music_path=settings.background_music_path,
        )
        self._tiktok = tiktok_publisher or TikTokPublisher(
            mode=settings.tiktok_mode,
            access_token=settings.tiktok_access_token,
            refresh_token=settings.tiktok_refresh_token,
            client_key=settings.tiktok_client_key,
            client_secret=settings.tiktok_client_secret,
            privacy_level=settings.tiktok_privacy_level,
            tiktok_cfg=content_cfg.tiktok,
        )
        self._wa = wa_activator or WhatsAppActivator(
            mode=settings.wa_activation_mode,
            digest_email_to=settings.wa_digest_email_to,
            telegram_bot_token=settings.telegram_bot_token,
            telegram_chat_id=settings.telegram_chat_id,
            evolution_api_url=settings.evolution_api_url,
            evolution_api_key=settings.evolution_api_key,
            evolution_instance=settings.evolution_instance,
            evolution_group_jids=settings.evolution_group_jids,
        )

    def discover_topics(self, limit: int = 8) -> list[TopicCandidate]:
        existing = {job.topic_hash for job in self._repo.list_jobs(limit=500)}
        return self._radar.discover(used_hashes=existing, limit=limit)

    def generate_video(
        self,
        *,
        custom_topic: str | None = None,
        use_pexels: bool = True,
    ) -> tuple[ContentJobORM, VideoScript]:
        """Descubre (o toma) un tema, escribe guion, genera voz Camila y renderiza el MP4 9:16."""
        if custom_topic and custom_topic.strip():
            title = custom_topic.strip()
            topic = TopicCandidate(
                topic_hash=make_topic_hash(title),
                title=title,
                summary="Tema definido manualmente por el equipo editorial LAEC.",
                source_name="Editorial LAEC",
            )
        else:
            candidates = self.discover_topics(limit=5)
            if not candidates:
                raise RuntimeError("No se encontraron temas nuevos para generar contenido.")
            topic = candidates[0]

        job = self._repo.create_job(topic)
        include_poll = datetime.now(UTC).weekday() in self._cfg.whatsapp_activation.poll_days

        try:
            script = self._script_gen.generate(topic, self._cfg, include_poll=include_poll)
            self._repo.save_script(job.id, script)

            stamp = datetime.now(UTC).strftime("%Y%m%d")
            folder_name = f"{stamp}_{job.id}_{_slugify(script.title)}"
            out_dir = self._settings.content_output_dir / folder_name
            work_dir = out_dir / "_work"

            segments = script.to_segments()
            synthesized = self._synthesizer.synthesize_segments(segments, work_dir)
            video_path, cover_path, duration = self._renderer.render(
                synthesized, out_dir, use_pexels=use_pexels
            )

            self._repo.save_render(
                job.id,
                output_dir=str(out_dir),
                video_path=str(video_path),
                cover_path=str(cover_path),
                duration_seconds=duration,
            )
            # Guardar también el guion y caption listos junto al MP4
            (out_dir / "script.json").write_text(
                script.model_dump_json(indent=2), encoding="utf-8"
            )
            (out_dir / "tiktok_caption.txt").write_text(
                script.full_tiktok_caption(self._cfg.tiktok.default_hashtags) + "\n",
                encoding="utf-8",
            )
            updated = self._repo.get_job(job.id)
            assert updated is not None
            return updated, script
        except Exception as exc:
            self._repo.mark_failed(job.id, str(exc))
            raise

    def publish_tiktok(self, job_id: str) -> TikTokPublishResult:
        job = self._repo.get_job(job_id)
        if job is None:
            raise ValueError(f"No existe el trabajo de contenido '{job_id}'.")
        if not job.video_path or not job.script_json:
            raise ValueError(f"El trabajo '{job_id}' aún no tiene video renderizado.")

        script = VideoScript.model_validate_json(job.script_json)
        caption = script.full_tiktok_caption(self._cfg.tiktok.default_hashtags)
        result = self._tiktok.publish(Path(job.video_path), caption)

        profile_url = (
            self._settings.tiktok_profile_url.strip()
            or self._cfg.whatsapp_activation.default_tiktok_profile_url
        )
        self._repo.save_tiktok_result(
            job.id,
            publish_id=result.publish_id,
            tiktok_status=result.status,
            tiktok_url=profile_url if result.status != "LOCAL_ONLY" else None,
        )
        return result

    def activate_whatsapp(
        self, job_id: str, *, tiktok_url: str | None = None
    ) -> ActivationResult:
        job = self._repo.get_job(job_id)
        if job is None:
            raise ValueError(f"No existe el trabajo de contenido '{job_id}'.")
        if not job.script_json or not job.output_dir:
            raise ValueError(f"El trabajo '{job_id}' aún no tiene guion/carpeta generada.")

        script = VideoScript.model_validate_json(job.script_json)
        resolved_url = (
            (tiktok_url or "").strip()
            or (job.tiktok_url or "").strip()
            or self._settings.tiktok_profile_url.strip()
            or self._cfg.whatsapp_activation.default_tiktok_profile_url
        )
        include_poll = script.whatsapp_poll is not None

        res = self._wa.activate(
            job_id=job.id,
            script=script,
            output_dir=Path(job.output_dir),
            tiktok_caption=script.full_tiktok_caption(self._cfg.tiktok.default_hashtags),
            tiktok_url=resolved_url,
            video_path=Path(job.video_path) if job.video_path else None,
            include_poll=include_poll,
        )
        self._repo.save_wa_result(
            job.id,
            wa_status=res.status,
            wa_message_text=res.message_text,
        )
        return res

    def run_daily(
        self,
        *,
        custom_topic: str | None = None,
        use_pexels: bool = True,
    ) -> dict[str, object]:
        """Ejecuta el ciclo diario completo: generar -> publicar TikTok -> activar WhatsApp."""
        job, script = self.generate_video(custom_topic=custom_topic, use_pexels=use_pexels)
        tt_res = self.publish_tiktok(job.id)
        wa_res = self.activate_whatsapp(job.id)
        return {
            "job_id": job.id,
            "title": script.title,
            "video_path": job.video_path,
            "duration_seconds": job.duration_seconds,
            "tiktok_status": tt_res.status,
            "tiktok_detail": tt_res.detail,
            "wa_status": wa_res.status,
            "wa_digest_html": str(wa_res.digest_html_path),
        }
