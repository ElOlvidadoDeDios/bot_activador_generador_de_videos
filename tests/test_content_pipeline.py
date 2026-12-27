"""Pruebas automatizadas del módulo diario de contenido (TikTok 9:16 + Activación WhatsApp)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from laec.adapters.storage.content_repository import ContentRepository
from laec.adapters.storage.db import create_db_engine, create_session_factory
from laec.config import ContentConfig, RadarConfig, Settings, VideoConfig
from laec.content.models import ContentJobStatus, TopicCandidate
from laec.content.script_generator import ScriptGenerator, build_offline_script
from laec.content.tiktok_auth import (
    build_authorize_url,
    exchange_code_for_tokens,
    generate_pkce_pair,
    upsert_env_values,
)
from laec.content.tiktok_publisher import TikTokPublisher
from laec.content.topic_radar import TopicRadar, make_topic_hash
from laec.content.tts_subtitles import SilentTestSynthesizer
from laec.content.whatsapp_activator import WhatsAppActivator
from laec.services.content_pipeline import ContentPipeline


class _FakeHttpResponse:
    def __init__(self, status_code: int, payload: Any = None, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text or (json.dumps(payload) if payload is not None else "")

    def json(self) -> Any:
        return self._payload


class _FakeHttpSession:
    def __init__(
        self,
        *,
        get_responses: list[_FakeHttpResponse] | None = None,
        post_responses: list[_FakeHttpResponse] | None = None,
        put_responses: list[_FakeHttpResponse] | None = None,
    ) -> None:
        self._gets = list(get_responses or [])
        self._posts = list(post_responses or [])
        self._puts = list(put_responses or [])
        self.post_calls: list[dict[str, Any]] = []
        self.put_calls: list[dict[str, Any]] = []

    def get(self, url: str, **kwargs: Any) -> _FakeHttpResponse:
        return self._gets.pop(0)

    def post(self, url: str, **kwargs: Any) -> _FakeHttpResponse:
        self.post_calls.append({"url": url, **kwargs})
        return self._posts.pop(0)

    def put(self, url: str, **kwargs: Any) -> _FakeHttpResponse:
        self.put_calls.append({"url": url, **kwargs})
        return self._puts.pop(0)


def test_topic_radar_parses_google_news_rss_and_deduplicates() -> None:
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Nueva normativa BIM para obras públicas en Perú 2026 - Diario Gestión</title>
        <link>https://example.com/bim-peru</link>
        <description>&lt;b&gt;Obligatorio&lt;/b&gt; en proyectos de inversión pública.</description>
        <source url="https://gestion.pe">Diario Gestión</source>
      </item>
      <item>
        <title>Nueva normativa BIM para obras públicas en Perú 2026 - Diario Gestión</title>
        <link>https://example.com/bim-peru-dup</link>
        <description>Duplicado.</description>
        <source url="https://gestion.pe">Diario Gestión</source>
      </item>
    </channel></rss>
    """
    sess = _FakeHttpSession(get_responses=[_FakeHttpResponse(200, text=rss_xml)])
    radar = TopicRadar(RadarConfig(queries=["BIM Perú"]), session=sess)  # type: ignore[arg-type]
    items = radar.discover(limit=5)
    assert len(items) == 1
    assert items[0].title == "Nueva normativa BIM para obras públicas en Perú 2026"
    assert items[0].source_name == "Diario Gestión"
    assert "Obligatorio" in items[0].summary


def test_script_generator_gemini_parses_json_response() -> None:
    sample_script = build_offline_script(
        TopicCandidate(topic_hash=make_topic_hash("BIM"), title="BIM en obras públicas")
    )
    gemini_payload = {
        "candidates": [
            {"content": {"parts": [{"text": sample_script.model_dump_json()}]}}
        ]
    }
    sess = _FakeHttpSession(post_responses=[_FakeHttpResponse(200, payload=gemini_payload)])
    gen = ScriptGenerator(
        provider="gemini",
        gemini_api_key="dummy-key",
        session=sess,  # type: ignore[arg-type]
    )
    topic = TopicCandidate(topic_hash="abc123", title="BIM en obras públicas")
    script = gen.generate(topic, ContentConfig())
    assert len(script.scenes) == 4
    assert "generativelanguage.googleapis.com" in sess.post_calls[0]["url"]


def test_tiktok_publisher_inbox_uploads_chunks(tmp_path: Path) -> None:
    fake_mp4 = tmp_path / "video.mp4"
    fake_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 1024)

    sess = _FakeHttpSession(
        post_responses=[
            _FakeHttpResponse(
                200,
                payload={
                    "error": {"code": "ok", "message": ""},
                    "data": {
                        "publish_id": "v_inbox_123",
                        "upload_url": "https://upload.tiktok.example/chunk",
                    },
                },
            )
        ],
        put_responses=[_FakeHttpResponse(201, text="OK")],
    )
    pub = TikTokPublisher(
        mode="inbox",
        access_token="tt_token",
        session=sess,  # type: ignore[arg-type]
    )
    res = pub.publish(fake_mp4, "Caption de prueba #LAEC")
    assert res.status == "INBOX_UPLOADED"
    assert res.publish_id == "v_inbox_123"
    assert len(sess.put_calls) == 1
    assert "inbox/video/init" in sess.post_calls[0]["url"]


def test_whatsapp_activator_evolution_posts_text_and_poll(tmp_path: Path) -> None:
    script = build_offline_script(
        TopicCandidate(topic_hash="h1", title="Norma E.030 en Perú"), include_poll=True
    )
    sess = _FakeHttpSession(
        post_responses=[
            _FakeHttpResponse(201, payload={"ok": True}),
            _FakeHttpResponse(201, payload={"ok": True}),
        ]
    )
    act = WhatsAppActivator(
        mode="evolution",
        evolution_api_url="https://evo.mi-vps.com",
        evolution_api_key="evo_key",
        evolution_instance="laec_bot",
        evolution_group_jids="1203630001@g.us",
        session=sess,  # type: ignore[arg-type]
    )
    res = act.activate(
        job_id="vid_test",
        script=script,
        output_dir=tmp_path,
        tiktok_caption="Caption",
        tiktok_url="https://www.tiktok.com/@laec/video/123",
        include_poll=True,
    )
    assert res.status == "SENT_EVOLUTION"
    assert len(sess.post_calls) == 2
    assert "/message/sendText/laec_bot" in sess.post_calls[0]["url"]
    assert "/message/sendPoll/laec_bot" in sess.post_calls[1]["url"]


def test_content_pipeline_renders_real_vertical_mp4_end_to_end(tmp_path: Path) -> None:
    db_path = tmp_path / "laec_content.db"
    out_root = tmp_path / "content_out"

    settings = Settings(
        database_url=f"sqlite:///{db_path}",
        content_output_dir=out_root,
        llm_provider="offline",
        tiktok_mode="local",
        wa_activation_mode="digest",
        tiktok_profile_url="https://www.tiktok.com/@laec.construccion",
    )
    # Resolución vertical 9:16 reducida en test para render ultrarrápido (<2s)
    content_cfg = ContentConfig(
        video=VideoConfig(
            width=360,
            height=640,
            fps=15,
            voice="es-PE-CamilaNeural",
            subtitle_font_size=28,
        )
    )

    engine = create_db_engine(settings.database_url)
    repo = ContentRepository(create_session_factory(engine))
    pipeline = ContentPipeline(
        settings=settings,
        content_cfg=content_cfg,
        repo=repo,
        synthesizer=SilentTestSynthesizer(seconds_per_segment=0.8),
    )

    result = pipeline.run_daily(
        custom_topic="Claves prácticas de la norma E.030 en edificaciones peruanas",
        use_pexels=False,
    )

    video_file = Path(str(result["video_path"]))
    digest_html = Path(str(result["wa_digest_html"]))
    assert video_file.exists()
    assert video_file.stat().st_size > 10_000
    assert digest_html.exists()
    assert (digest_html.parent / "whatsapp_post.txt").exists()
    assert (digest_html.parent / "tiktok_caption.txt").exists()
    assert (digest_html.parent / "cover.png").exists()
    assert result["tiktok_status"] == "LOCAL_ONLY"
    assert result["wa_status"] == "DIGEST_READY"

    job = repo.get_job(str(result["job_id"]))
    assert job is not None
    assert job.status == ContentJobStatus.ACTIVATED_WA.value
    engine.dispose()


def test_tiktok_desktop_pkce_auth_and_env_upsert(tmp_path: Path) -> None:
    verifier, challenge = generate_pkce_pair()
    assert 43 <= len(verifier) <= 128
    assert len(challenge) == 64  # SHA-256 hex requerido por TikTok Desktop

    url = build_authorize_url(
        client_key="ck_test",
        redirect_uri="http://127.0.0.1:8765/callback",
        state="st_123",
        code_challenge=challenge,
    )
    assert "code_challenge_method=S256" in url
    assert "video.upload" in url

    sess = _FakeHttpSession(
        post_responses=[
            _FakeHttpResponse(
                200,
                payload={
                    "access_token": "act_demo",
                    "refresh_token": "rft_demo",
                    "open_id": "oid_1",
                    "scope": "user.info.basic,video.upload,video.publish",
                    "expires_in": 86400,
                },
            )
        ]
    )
    bundle = exchange_code_for_tokens(
        client_key="ck_test",
        client_secret="cs_test",
        code="auth_code",
        redirect_uri="http://127.0.0.1:8765/callback",
        code_verifier=verifier,
        session=sess,  # type: ignore[arg-type]
    )
    assert bundle.access_token == "act_demo"
    assert bundle.refresh_token == "rft_demo"
    assert sess.post_calls[0]["data"]["code_verifier"] == verifier

    env_file = tmp_path / ".env"
    env_file.write_text("# comment\nLAEC_TIKTOK_MODE=local\n", encoding="utf-8")
    upsert_env_values(
        env_file,
        {
            "LAEC_TIKTOK_MODE": "inbox",
            "LAEC_TIKTOK_ACCESS_TOKEN": "act_demo",
        },
    )
    content = env_file.read_text(encoding="utf-8")
    assert "LAEC_TIKTOK_MODE=inbox" in content
    assert "LAEC_TIKTOK_ACCESS_TOKEN=act_demo" in content
    assert "# comment" in content
