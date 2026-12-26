"""Generador de guiones TikTok (40-55s) y mensajes de activación WhatsApp (Gemini / OpenAI)."""

from __future__ import annotations

import json
import logging
import re

import requests

from laec.config import ContentConfig
from laec.content.models import ScriptScene, TopicCandidate, VideoScript, WhatsAppPoll

logger = logging.getLogger("laec.content.script")

_SYSTEM_PROMPT = """Eres una creadora técnica de TikTok para LAEC (Comunidad de la Construcción AI).
Hablas de tú a tú a ingenieros civiles, residentes y supervisores de obra en Perú con energía,
claridad y rigor técnico (como un reel viral de ingeniería, NUNCA como un noticiero rígido).
Crea un guion vertical de 40 a 55 segundos (110 a 140 palabras totales de narración).

Debes devolver ÚNICAMENTE un objeto JSON válido con esta estructura exacta:
{
  "title": "Título corto e impactante (máx 48 caracteres)",
  "hook": "Pregunta o dato chocante de 10-15 palabras para frenar el scroll en 3 segundos",
  "scenes": [
    {
      "index": 1,
      "headline": "Titular ultra corto (2-5 palabras)",
      "narration": "Frase conversacional, ágil y natural con pausas claras (16-24 palabras)",
      "visual_query": "short english keywords for stock video e.g. construction crane concrete",
      "key_fact": "Dato clave o norma breve (máx 38 caracteres)"
    }
  ],
  "cta": "Cierre natural de 12-16 palabras invitando a opinar y unirse a LAEC en el perfil",
  "tiktok_caption": "Descripción breve para TikTok (1-2 líneas) con pregunta directa",
  "hashtags": ["#IngenieriaCivil", "#ConstruccionPeru", "#ObrasPublicas", "#LAEC"],
  "whatsapp_message": "Mensaje corto (3-4 líneas, tono cercano de colegas) para Plantel",
  "whatsapp_debate_question": "Pregunta técnica concreta para detonar debate real en el grupo",
  "whatsapp_poll": {
    "question": "Pregunta corta de encuesta para WhatsApp (máx 90 caracteres)",
    "options": ["Opción 1", "Opción 2", "Opción 3"]
  }
}

Reglas estrictas:
- Incluye exactamente 4 escenas en `scenes`.
- Usa puntuación expresiva (signos de pregunta/exclamación y comas) para que la voz suene humana.
- No digas "estimados colegas" ni "en este video vamos a ver"; ve directo al gancho.
- Enfócate en el impacto práctico para obra y normativa en Perú (RNE, E.030, E.060, obras públicas).
- `visual_query` siempre en inglés (2-3 palabras concretas: bridge, concrete, crane, architect).
- Responde SOLO con el JSON, sin bloques markdown ni texto adicional.
"""


def _extract_json_object(raw_text: str) -> dict[str, object]:
    text = raw_text.strip()
    # Limpia posibles bloques ```json ... ```
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if not match:
            raise ValueError(f"El modelo no devolvió un JSON válido: {text[:200]}") from None
        parsed = json.loads(match.group(0))
    if not isinstance(parsed, dict):
        raise ValueError("El JSON devuelto por el modelo no es un objeto.")
    return parsed


def _build_user_prompt(
    topic: TopicCandidate, content_cfg: ContentConfig, include_poll: bool
) -> str:
    poll_hint = (
        "Incluye `whatsapp_poll` con 3 opciones claras."
        if include_poll
        else "Puedes dejar `whatsapp_poll` en null."
    )
    return (
        f"Tema / Noticia de actualidad: {topic.title}\n"
        f"Resumen de contexto: {topic.summary or 'Sin resumen adicional.'}\n"
        f"Fuente: {topic.source_name or 'Actualidad del sector construcción'}\n"
        f"Duración objetivo: {content_cfg.video.target_duration_min_sec}-"
        f"{content_cfg.video.target_duration_max_sec} segundos.\n"
        f"CTA de comunidad: {content_cfg.brand.community_invite_cta}.\n"
        f"{poll_hint}"
    )


def build_offline_script(topic: TopicCandidate, include_poll: bool = True) -> VideoScript:
    """Genera un guion estructurado sin API externa (útil para pruebas locales sin costo)."""
    short_title = topic.title[:55].strip()
    summary = topic.summary or (
        "Una tendencia clave que todo ingeniero civil en obra y oficina técnica "
        "debe conocer para evitar observaciones y sobrecostos."
    )
    scenes = [
        ScriptScene(
            index=1,
            headline="¿Por qué importa hoy?",
            narration=(
                f"En el sector construcción en Perú se viene comentando fuerte sobre: "
                f"{short_title}. Esto impacta directamente la planificación y ejecución."
            ),
            visual_query="civil engineering construction site",
            key_fact="IMPACTO EN OBRA Y COSTOS",
        ),
        ScriptScene(
            index=2,
            headline="El punto técnico clave",
            narration=(
                f"{summary[:160].rstrip('.')}. Aplicar criterios técnicos actualizados "
                "marca la diferencia en supervisión y control de calidad."
            ),
            visual_query="architectural blueprints engineer",
            key_fact="CRITERIO TÉCNICO Y NORMATIVA",
        ),
        ScriptScene(
            index=3,
            headline="Riesgo más frecuente",
            narration=(
                "El error más común en campo es no documentar a tiempo los sustentos "
                "técnicos ni coordinar las especialidades antes de ejecutar la partida."
            ),
            visual_query="concrete structure building work",
            key_fact="PREVENCIÓN DE ADICIONALES",
        ),
        ScriptScene(
            index=4,
            headline="Recomendación práctica",
            narration=(
                "Revisa las bases, actualiza tus checklists de control y valida siempre "
                "con tu equipo antes de aprobar cambios críticos en obra."
            ),
            visual_query="construction engineers tablet inspection",
            key_fact="GESTIÓN DE PLANTEL TÉCNICO",
        ),
    ]
    poll = (
        WhatsAppPoll(
            question="¿En qué etapa ves más impacto de este tema en tus proyectos?",
            options=[
                "Expediente técnico / Diseño",
                "Ejecución y residencia de obra",
                "Supervisión y liquidación",
            ],
        )
        if include_poll
        else None
    )
    return VideoScript(
        title=short_title,
        hook=f"Ingeniero, ¿ya estás al tanto de esto sobre {short_title[:42]}?",
        scenes=scenes,
        cta=(
            "Cuéntanos tu experiencia en los comentarios y únete a la comunidad LAEC "
            "desde el enlace en nuestro perfil."
        ),
        tiktok_caption=(
            f"{short_title} — ¿Cómo lo manejan en tu obra o consultora? Te leemos en comentarios."
        ),
        hashtags=["#IngenieriaCivil", "#ConstruccionPeru", "#ObrasPublicas", "#LAEC"],
        whatsapp_message=(
            f"📌 *Tema técnico del día en LAEC:* {topic.title}\n\n"
            "Hoy publicamos un resumen práctico de menos de 1 minuto con los puntos clave "
            "para obra y supervisión."
        ),
        whatsapp_debate_question=(
            "¿Qué criterio técnico o lección aprendida recomendarían al grupo frente a este tema?"
        ),
        whatsapp_poll=poll,
        source_title=topic.title,
        source_url=topic.source_url,
    )


class ScriptGenerator:
    """Generador multi-proveedor: Gemini API (default), OpenAI (futuro) u offline."""

    def __init__(
        self,
        *,
        provider: str = "gemini",
        gemini_api_key: str = "",
        gemini_model: str = "gemini-3.5-flash-lite",
        openai_api_key: str = "",
        openai_model: str = "gpt-4o-mini",
        timeout_seconds: int = 45,
        session: requests.Session | None = None,
    ) -> None:
        self._provider = provider.strip().lower()
        self._gemini_api_key = gemini_api_key.strip()
        self._gemini_model = gemini_model.strip()
        self._openai_api_key = openai_api_key.strip()
        self._openai_model = openai_model.strip()
        self._timeout = timeout_seconds
        self._session = session or requests.Session()

    def generate(
        self,
        topic: TopicCandidate,
        content_cfg: ContentConfig,
        *,
        include_poll: bool = True,
    ) -> VideoScript:
        if self._provider == "offline":
            return build_offline_script(topic, include_poll=include_poll)

        user_prompt = _build_user_prompt(topic, content_cfg, include_poll=include_poll)

        if self._provider == "gemini":
            if not self._gemini_api_key:
                logger.warning(
                    "LAEC_GEMINI_API_KEY vacío; usando plantilla estructurada offline."
                )
                return build_offline_script(topic, include_poll=include_poll)
            raw_json = self._call_gemini(user_prompt)
        elif self._provider == "openai":
            if not self._openai_api_key:
                raise ValueError("LAEC_OPENAI_API_KEY no está configurado en `.env`.")
            raw_json = self._call_openai(user_prompt)
        else:
            raise ValueError(f"Proveedor LLM no soportado: {self._provider}")

        data = _extract_json_object(raw_json)
        data.setdefault("source_title", topic.title)
        data.setdefault("source_url", topic.source_url)
        return VideoScript.model_validate(data)

    def _call_gemini(self, user_prompt: str) -> str:
        payload = {
            "system_instruction": {"parts": [{"text": _SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.65,
                "responseMimeType": "application/json",
            },
        }
        headers = {
            "x-goog-api-key": self._gemini_api_key,
            "Content-Type": "application/json",
        }
        endpoints = [
            (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{self._gemini_model}:generateContent"
            ),
            (
                f"https://aiplatform.googleapis.com/v1/publishers/google/models/"
                f"{self._gemini_model}:generateContent"
            ),
        ]
        # Si la clave comienza con AQ. (Vertex AI Express / nueva clave GCP), probar Vertex primero
        if self._gemini_api_key.startswith("AQ."):
            endpoints.reverse()

        last_error = ""
        for url in endpoints:
            resp = self._session.post(
                url,
                headers=headers,
                json=payload,
                timeout=self._timeout,
            )
            if resp.status_code == 200:
                body = resp.json()
                candidates = body.get("candidates") or []
                if not candidates:
                    raise RuntimeError(f"Gemini API no devolvió candidatos: {body}")
                parts = candidates[0].get("content", {}).get("parts") or []
                return "".join(str(p.get("text", "")) for p in parts)
            last_error = f"HTTP {resp.status_code} ({url}): {resp.text[:250]}"
            if resp.status_code not in (400, 401, 403, 404):
                break

        raise RuntimeError(f"Gemini API falló: {last_error}")

    def _call_openai(self, user_prompt: str) -> str:
        url = "https://api.openai.com/v1/chat/completions"
        payload = {
            "model": self._openai_model,
            "temperature": 0.65,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        }
        resp = self._session.post(
            url,
            headers={"Authorization": f"Bearer {self._openai_api_key}"},
            json=payload,
            timeout=self._timeout,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"OpenAI API HTTP {resp.status_code}: {resp.text[:300]}")
        body = resp.json()
        choices = body.get("choices") or []
        if not choices:
            raise RuntimeError(f"OpenAI API no devolvió choices: {body}")
        return str(choices[0]["message"]["content"])
