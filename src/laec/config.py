"""Configuración tipada del sistema (.env + config/rules.yaml)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class CommunityRules(BaseModel):
    target_keyword: str = "plantel"
    allow_fallback_dni_column: bool = False


class ValidationRules(BaseModel):
    name_match_min_score: float = Field(default=80.0, ge=0.0, le=100.0)
    name_match_review_score: float = Field(default=60.0, ge=0.0, le=100.0)
    accept_bachelor: bool = False
    accepted_degree_keywords: list[str] = Field(default_factory=list)
    bachelor_degree_keywords: list[str] = Field(default_factory=lambda: ["bachiller"])
    allowed_career_keywords: list[str] = Field(default_factory=list)
    test_noise_tokens: list[str] = Field(default_factory=list)


class WhatsAppGroupRule(BaseModel):
    code: str
    display_name: str
    invite_link_env: str
    initial_members: int = 0
    max_capacity: int = 950
    active: bool = True

    def resolve_invite_link(self) -> str:
        return os.getenv(self.invite_link_env, "").strip()


class NotificationSubjects(BaseModel):
    approved: str = "¡Bienvenido(a) a Plantel Profesional Técnico — LAEC!"
    observed: str = "Revisión pendiente de tu solicitud — Plantel Profesional Técnico (LAEC)"
    rejected: str = "Actualización sobre tu solicitud — Comunidad de la Construcción AI"


class NotificationRules(BaseModel):
    send_on_approved: bool = True
    send_on_observed: bool = True
    # Evita enviar correos masivos a postulantes históricos que no dejaron DNI por ramificación
    send_on_observed_without_dni: bool = False
    send_on_rejected: bool = False
    subjects: NotificationSubjects = Field(default_factory=NotificationSubjects)


class RulesConfig(BaseModel):
    community: CommunityRules = Field(default_factory=CommunityRules)
    validation: ValidationRules = Field(default_factory=ValidationRules)
    whatsapp_groups: list[WhatsAppGroupRule] = Field(default_factory=list)
    notifications: NotificationRules = Field(default_factory=NotificationRules)


class BrandConfig(BaseModel):
    name: str = "LAEC — Comunidad de la Construcción AI"
    short_tag: str = "@LAEC.Construccion"
    watermark: str = "LAEC | Plantel Profesional Técnico"
    community_invite_cta: str = "Únete a nuestra comunidad de ingenieros en el enlace del perfil"
    primary_color_hex: str = "#1B4332"
    accent_color_hex: str = "#D97706"
    dark_bg_hex: str = "#0F172A"


class RadarConfig(BaseModel):
    queries: list[str] = Field(default_factory=list)
    language: str = "es-419"
    country: str = "PE"
    max_age_days: int = 21
    fallback_topics: list[str] = Field(default_factory=list)


class VideoConfig(BaseModel):
    width: int = 1080
    height: int = 1920
    fps: int = 30
    target_duration_min_sec: int = 40
    target_duration_max_sec: int = 55
    voice: str = "es-CO-SalomeNeural"
    voice_rate: str = "+6%"
    voice_pitch: str = "+1Hz"
    subtitle_font: str = "Arial"
    subtitle_font_size: int = 72
    background_music_volume: float = 0.10
    transition_duration_sec: float = 0.35
    enable_ken_burns: bool = True
    enable_progress_bar: bool = True


class TikTokContentConfig(BaseModel):
    default_hashtags: list[str] = Field(default_factory=list)
    disable_duet: bool = False
    disable_comment: bool = False
    disable_stitch: bool = False


class WhatsAppActivationConfig(BaseModel):
    poll_days: list[int] = Field(default_factory=lambda: [0, 3])
    group_label: str = "Plantel Profesional Técnico (LAEC)"
    default_tiktok_profile_url: str = "https://www.tiktok.com/@laec.construccion"


class ContentConfig(BaseModel):
    brand: BrandConfig = Field(default_factory=BrandConfig)
    radar: RadarConfig = Field(default_factory=RadarConfig)
    video: VideoConfig = Field(default_factory=VideoConfig)
    tiktok: TikTokContentConfig = Field(default_factory=TikTokContentConfig)
    whatsapp_activation: WhatsAppActivationConfig = Field(
        default_factory=WhatsAppActivationConfig
    )


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="LAEC_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: str = "local"
    log_level: str = "INFO"
    rules_path: Path = Path("config/rules.yaml")
    content_config_path: Path = Path("config/content.yaml")
    templates_dir: Path = Path("config/templates")
    content_output_dir: Path = Path("output/content")

    database_url: str = "sqlite:///data/laec.db"
    source_mode: Literal["excel", "gsheets"] = "excel"

    # Excel local
    excel_path: Path = Path("data/respuestas_laec.xlsx")
    excel_raw_sheet: str = "Form Responses 1"
    excel_output_path: Path = Path("output/validacion_laec.xlsx")

    # Google Sheets
    gsheets_credentials_path: Path = Path("credentials/service_account.json")
    gsheets_spreadsheet_id: str = ""
    gsheets_raw_worksheet: str = "Form Responses 1"
    gsheets_validacion_worksheet: str = "Validacion_Plantel"
    gsheets_wa_queue_worksheet: str = "Cola_WhatsApp"

    # Verificador SUNEDU: "apisted" (API automatizada) o "hitl" (navegador asistido)
    verifier_mode: Literal["apisted", "hitl"] = "apisted"

    # ApisTED (POST /api/minedu/universitarios)
    apisted_base_url: str = "https://apisted.com"
    apisted_token: str = ""
    apisted_timeout_seconds: int = 45
    apisted_delay_seconds: float = 0.5

    # SUNEDU HITL (opcional)
    sunedu_url: str = "https://enlinea.sunedu.gob.pe/verificainscripcion"
    sunedu_timeout_seconds: int = 120
    sunedu_delay_seconds: float = 1.5

    # Correo
    mail_mode: Literal["dry_run", "smtp"] = "dry_run"
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    mail_from_name: str = "Comunidad de la Construcción AI - LAEC"
    mail_reply_to: str = ""
    dry_run_outbox_dir: Path = Path("output/outbox_preview")

    # Enlaces y contacto
    wa_plantel_2_link: str = ""
    wa_plantel_3_link: str = ""
    appeal_contact_email: str = "comunidad@bancodelaconstruccion.com"

    # --- Módulo de Contenido Diario (TikTok + Activación WhatsApp) ---
    llm_provider: Literal["gemini", "openai", "offline"] = "gemini"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"

    # Visuales de stock gratuitos (Pixabay instantáneo, Pexels o clips locales en assets/clips)
    pixabay_api_key: str = ""
    pexels_api_key: str = ""
    local_clips_dir: Path = Path("assets/clips")
    background_music_path: Path | None = None

    # Motor de voz: "edge" (gratis) | "elevenlabs" (ultra-humana) | "openai"
    tts_provider: Literal["edge", "elevenlabs", "openai"] = "edge"
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = "EXAVITQu4vr4xnSDxMaL"
    elevenlabs_model_id: str = "eleven_multilingual_v2"
    openai_tts_voice: str = "nova"

    # TikTok Content Posting API v2: "local" | "inbox" (borradores) | "direct" (público auditado)
    tiktok_mode: Literal["local", "inbox", "direct"] = "local"
    tiktok_access_token: str = ""
    tiktok_refresh_token: str = ""
    tiktok_client_key: str = ""
    tiktok_client_secret: str = ""
    tiktok_privacy_level: str = "SELF_ONLY"
    tiktok_profile_url: str = ""

    # Activación Comunidad WhatsApp: "digest" (0% baneo) | "telegram" | "email_digest" | "evolution"
    wa_activation_mode: Literal["digest", "telegram", "email_digest", "evolution"] = "digest"
    wa_digest_email_to: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    evolution_api_url: str = ""
    evolution_api_key: str = ""
    evolution_instance: str = ""
    evolution_group_jids: str = ""

    def load_rules(self) -> RulesConfig:
        if not self.rules_path.exists():
            raise FileNotFoundError(
                f"No se encontró el archivo de reglas en {self.rules_path.resolve()}"
            )
        with self.rules_path.open("r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
        return RulesConfig.model_validate(raw)

    def load_content_config(self) -> ContentConfig:
        if not self.content_config_path.exists():
            return ContentConfig()
        with self.content_config_path.open("r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
        return ContentConfig.model_validate(raw)

    def resolve_group_link(self, group: WhatsAppGroupRule) -> str:
        env_key = group.invite_link_env.strip()
        # Primero intenta leer atributo tipado si corresponde a LAEC_*
        attr_name = env_key.removeprefix("LAEC_").lower()
        if hasattr(self, attr_name):
            val = str(getattr(self, attr_name) or "").strip()
            if val:
                return val
        return group.resolve_invite_link()
