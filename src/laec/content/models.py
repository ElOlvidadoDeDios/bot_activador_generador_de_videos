"""Modelos de dominio para el pipeline de videos TikTok y activación de comunidad."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class ContentJobStatus(StrEnum):
    DISCOVERED = "DISCOVERED"
    SCRIPTED = "SCRIPTED"
    RENDERED = "RENDERED"
    PUBLISHED_TIKTOK = "PUBLISHED_TIKTOK"
    ACTIVATED_WA = "ACTIVATED_WA"
    FAILED = "FAILED"


class TopicCandidate(BaseModel):
    topic_hash: str
    title: str
    summary: str = ""
    source_name: str = ""
    source_url: str = ""
    published_at: datetime | None = None
    query_used: str = ""


class ScriptScene(BaseModel):
    index: int
    headline: str
    narration: str
    visual_query: str = "civil engineering construction site"
    key_fact: str = ""


class WhatsAppPoll(BaseModel):
    question: str
    options: list[str] = Field(default_factory=list)


class NarrationSegment(BaseModel):
    key: str
    headline: str
    narration: str
    visual_query: str
    key_fact: str = ""
    is_hook: bool = False
    is_cta: bool = False


class VideoScript(BaseModel):
    title: str
    hook: str
    scenes: list[ScriptScene] = Field(default_factory=list)
    cta: str
    tiktok_caption: str
    hashtags: list[str] = Field(default_factory=list)
    whatsapp_message: str
    whatsapp_debate_question: str
    whatsapp_poll: WhatsAppPoll | None = None
    source_title: str = ""
    source_url: str = ""

    def to_segments(self) -> list[NarrationSegment]:
        """Devuelve la secuencia ordenada de segmentos narrativos + visuales."""
        segments: list[NarrationSegment] = [
            NarrationSegment(
                key="00_hook",
                headline=self.title,
                narration=self.hook,
                visual_query=(
                    self.scenes[0].visual_query
                    if self.scenes
                    else "civil engineering construction"
                ),
                key_fact="ACTUALIDAD EN INGENIERÍA CIVIL",
                is_hook=True,
            )
        ]
        for idx, scene in enumerate(self.scenes, start=1):
            segments.append(
                NarrationSegment(
                    key=f"{idx:02d}_scene",
                    headline=scene.headline,
                    narration=scene.narration,
                    visual_query=scene.visual_query or "civil engineering construction",
                    key_fact=scene.key_fact,
                )
            )
        segments.append(
            NarrationSegment(
                key=f"{len(self.scenes) + 1:02d}_cta",
                headline="COMUNIDAD LAEC",
                narration=self.cta,
                visual_query="civil engineers teamwork blueprints",
                key_fact="PLANTEL PROFESIONAL TÉCNICO",
                is_cta=True,
            )
        )
        return segments

    def full_tiktok_caption(self, default_hashtags: list[str] | None = None) -> str:
        tags = list(dict.fromkeys([*self.hashtags, *(default_hashtags or [])]))
        clean_tags = [t if t.startswith("#") else f"#{t}" for t in tags if t.strip()]
        caption = self.tiktok_caption.strip()
        tags_str = " ".join(clean_tags[:8])
        return f"{caption}\n\n{tags_str}".strip()
