"""Repositorio SQLite/PostgreSQL para trabajos diarios de contenido (TikTok + WA)."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from laec.adapters.storage.db import AuditLogORM, ContentJobORM
from laec.content.models import ContentJobStatus, TopicCandidate, VideoScript


class ContentRepository:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def _log(self, session: Session, job_id: str, action: str, detail: str) -> None:
        session.add(AuditLogORM(application_id=job_id, action=action, detail=detail))

    def is_topic_used(self, topic_hash: str) -> bool:
        with self._session_factory() as session:
            stmt = select(ContentJobORM.id).where(ContentJobORM.topic_hash == topic_hash).limit(1)
            return session.scalar(stmt) is not None

    def create_job(self, topic: TopicCandidate) -> ContentJobORM:
        with self._session_factory() as session:
            existing = session.scalar(
                select(ContentJobORM).where(ContentJobORM.topic_hash == topic.topic_hash)
            )
            if existing is not None:
                return existing

            job_id = f"vid_{uuid.uuid4().hex[:10]}"
            job = ContentJobORM(
                id=job_id,
                topic_hash=topic.topic_hash,
                topic_title=topic.title[:300],
                source_name=(topic.source_name or "")[:120] or None,
                source_url=topic.source_url or None,
                status=ContentJobStatus.DISCOVERED.value,
            )
            session.add(job)
            self._log(session, job_id, "CONTENT_CREATED", f"Tema: {topic.title[:120]}")
            session.commit()
            session.refresh(job)
            return job

    def get_job(self, job_id: str) -> ContentJobORM | None:
        with self._session_factory() as session:
            return session.get(ContentJobORM, job_id)

    def get_latest_job(self) -> ContentJobORM | None:
        with self._session_factory() as session:
            stmt = select(ContentJobORM).order_by(ContentJobORM.created_at.desc()).limit(1)
            return session.scalar(stmt)

    def list_jobs(self, limit: int = 20) -> list[ContentJobORM]:
        with self._session_factory() as session:
            stmt = select(ContentJobORM).order_by(ContentJobORM.created_at.desc()).limit(limit)
            return list(session.scalars(stmt).all())

    def save_script(self, job_id: str, script: VideoScript) -> None:
        with self._session_factory() as session:
            job = session.get(ContentJobORM, job_id)
            if job is None:
                return
            job.script_json = script.model_dump_json()
            job.status = ContentJobStatus.SCRIPTED.value
            self._log(session, job_id, "CONTENT_SCRIPTED", f"Título: {script.title[:120]}")
            session.commit()

    def save_render(
        self,
        job_id: str,
        *,
        output_dir: str,
        video_path: str,
        cover_path: str | None,
        duration_seconds: float,
    ) -> None:
        with self._session_factory() as session:
            job = session.get(ContentJobORM, job_id)
            if job is None:
                return
            job.output_dir = output_dir
            job.video_path = video_path
            job.cover_path = cover_path
            job.duration_seconds = round(duration_seconds, 2)
            job.status = ContentJobStatus.RENDERED.value
            self._log(
                session,
                job_id,
                "CONTENT_RENDERED",
                f"MP4 generado ({duration_seconds:.1f}s) en {video_path}",
            )
            session.commit()

    def save_tiktok_result(
        self,
        job_id: str,
        *,
        publish_id: str | None,
        tiktok_status: str,
        tiktok_url: str | None = None,
    ) -> None:
        with self._session_factory() as session:
            job = session.get(ContentJobORM, job_id)
            if job is None:
                return
            job.tiktok_publish_id = publish_id
            job.tiktok_status = tiktok_status
            if tiktok_url:
                job.tiktok_url = tiktok_url
            if tiktok_status in ("INBOX_UPLOADED", "PUBLISHED_DIRECT", "PUBLISHED"):
                job.status = ContentJobStatus.PUBLISHED_TIKTOK.value
            self._log(session, job_id, "CONTENT_TIKTOK", f"Estado={tiktok_status}")
            session.commit()

    def save_wa_result(
        self,
        job_id: str,
        *,
        wa_status: str,
        wa_message_text: str,
    ) -> None:
        with self._session_factory() as session:
            job = session.get(ContentJobORM, job_id)
            if job is None:
                return
            job.wa_status = wa_status
            job.wa_message_text = wa_message_text
            if wa_status in (
                "DIGEST_READY",
                "SENT_EMAIL_DIGEST",
                "SENT_TELEGRAM",
                "SENT_EVOLUTION",
            ):
                job.status = ContentJobStatus.ACTIVATED_WA.value
            self._log(session, job_id, "CONTENT_WA_ACTIVATED", f"Estado WA={wa_status}")
            session.commit()

    def mark_failed(self, job_id: str, detail: str) -> None:
        with self._session_factory() as session:
            job = session.get(ContentJobORM, job_id)
            if job is None:
                return
            job.status = ContentJobStatus.FAILED.value
            job.error_detail = detail[:1000]
            self._log(session, job_id, "CONTENT_FAILED", detail[:200])
            session.commit()
