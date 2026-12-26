"""Activación diaria de la comunidad WhatsApp (Digest seguro, Telegram, Correo o Evolution API)."""

from __future__ import annotations

import html
import logging
from dataclasses import dataclass
from pathlib import Path

import requests

from laec.adapters.notifications.mailer import GmailSmtpAdapter
from laec.content.models import VideoScript

logger = logging.getLogger("laec.content.whatsapp")


@dataclass
class ActivationResult:
    mode: str
    status: str
    message_text: str
    digest_html_path: Path
    detail: str = ""


def format_whatsapp_activation_message(
    script: VideoScript,
    *,
    tiktok_url: str = "",
    include_poll_text: bool = True,
) -> str:
    """Construye el mensaje conversacional optimizado para dinamizar Plantel."""
    lines = [script.whatsapp_message.strip()]
    if tiktok_url.strip():
        lines.append(f"\n🎬 *Mira el video completo aquí (menos de 1 min):*\n{tiktok_url.strip()}")
    if script.whatsapp_debate_question.strip():
        lines.append(f"\n💬 *Debate del día:* {script.whatsapp_debate_question.strip()}")
    if include_poll_text and script.whatsapp_poll and script.whatsapp_poll.options:
        opts = "\n".join(f"  • {opt}" for opt in script.whatsapp_poll.options)
        lines.append(f"\n📊 *Encuesta sugerida:* {script.whatsapp_poll.question}\n{opts}")
    return "\n".join(lines).strip()


def write_daily_kit_files(
    *,
    output_dir: Path,
    script: VideoScript,
    wa_message: str,
    tiktok_caption: str,
    video_path: Path | None,
) -> Path:
    """Guarda archivos listos para copiar/pegar en 1 clic (`paquete_diario.html` y `.txt`)."""
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "whatsapp_post.txt").write_text(wa_message + "\n", encoding="utf-8")
    (output_dir / "tiktok_caption.txt").write_text(tiktok_caption + "\n", encoding="utf-8")

    esc_title = html.escape(script.title)
    esc_wa = html.escape(wa_message)
    esc_tt = html.escape(tiktok_caption)
    esc_video = html.escape(str(video_path or ""))

    page_html = f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8">
  <title>Paquete Diario LAEC — {esc_title}</title>
  <style>
    body {{ font-family: Arial, sans-serif; max-width: 780px; margin: 28px auto;
           padding: 0 18px; color: #1f2937; line-height: 1.5; }}
    h1 {{ color: #1b4332; }}
    .box {{ background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 10px;
            padding: 16px; margin: 16px 0; }}
    pre {{ white-space: pre-wrap; font-family: inherit; margin: 8px 0 12px; }}
    button {{ background: #1b4332; color: #fff; border: 0; padding: 10px 16px;
              border-radius: 6px; cursor: pointer; font-weight: bold; }}
    button:hover {{ background: #2d6a4f; }}
  </style>
</head>
<body>
  <h1>Paquete Diario LAEC: {esc_title}</h1>
  <p><strong>Video MP4:</strong> <code>{esc_video}</code></p>

  <div class="box">
    <h3>1. Mensaje para activar Comunidad WhatsApp</h3>
    <pre id="waText">{esc_wa}</pre>
    <button onclick="navigator.clipboard.writeText(document.getElementById('waText').innerText)">
      Copiar mensaje para WhatsApp
    </button>
  </div>

  <div class="box">
    <h3>2. Caption y Hashtags para TikTok</h3>
    <pre id="ttText">{esc_tt}</pre>
    <button onclick="navigator.clipboard.writeText(document.getElementById('ttText').innerText)">
      Copiar caption para TikTok
    </button>
  </div>
</body>
</html>
"""
    html_path = output_dir / "paquete_diario.html"
    html_path.write_text(page_html, encoding="utf-8")
    return html_path


class WhatsAppActivator:
    """Despacha la activación diaria (`digest`, `email_digest`, `telegram` o `evolution`)."""

    def __init__(
        self,
        *,
        mode: str = "digest",
        digest_email_to: str = "",
        smtp_mailer: GmailSmtpAdapter | None = None,
        telegram_bot_token: str = "",
        telegram_chat_id: str = "",
        evolution_api_url: str = "",
        evolution_api_key: str = "",
        evolution_instance: str = "",
        evolution_group_jids: str = "",
        session: requests.Session | None = None,
    ) -> None:
        self._mode = mode.strip().lower()
        self._digest_email_to = digest_email_to.strip()
        self._smtp_mailer = smtp_mailer
        self._tg_token = telegram_bot_token.strip()
        self._tg_chat_id = telegram_chat_id.strip()
        self._evo_url = evolution_api_url.strip().rstrip("/")
        self._evo_key = evolution_api_key.strip()
        self._evo_instance = evolution_instance.strip()
        self._evo_groups = [g.strip() for g in evolution_group_jids.split(",") if g.strip()]
        self._session = session or requests.Session()

    def activate(
        self,
        *,
        job_id: str,
        script: VideoScript,
        output_dir: Path,
        tiktok_caption: str,
        tiktok_url: str = "",
        video_path: Path | None = None,
        include_poll: bool = True,
    ) -> ActivationResult:
        wa_message = format_whatsapp_activation_message(
            script,
            tiktok_url=tiktok_url,
            include_poll_text=include_poll,
        )
        digest_html = write_daily_kit_files(
            output_dir=output_dir,
            script=script,
            wa_message=wa_message,
            tiktok_caption=tiktok_caption,
            video_path=video_path,
        )

        if self._mode == "digest":
            return ActivationResult(
                mode="digest",
                status="DIGEST_READY",
                message_text=wa_message,
                digest_html_path=digest_html,
                detail=f"Paquete listo para copiar/compartir en {digest_html}",
            )

        if self._mode == "email_digest":
            if not self._smtp_mailer or not self._digest_email_to:
                raise ValueError(
                    "Para `email_digest` configura LAEC_WA_DIGEST_EMAIL_TO y credenciales SMTP."
                )
            ok, err = self._smtp_mailer.send(
                to_email=self._digest_email_to,
                subject=f"[LAEC Contenido Diario] {script.title}",
                html_body=digest_html.read_text(encoding="utf-8"),
                application_id=job_id,
                template_name="content_digest",
            )
            if not ok:
                raise RuntimeError(f"Error enviando digest por correo: {err}")
            return ActivationResult(
                mode="email_digest",
                status="SENT_EMAIL_DIGEST",
                message_text=wa_message,
                digest_html_path=digest_html,
                detail=f"Paquete enviado por correo a {self._digest_email_to}",
            )

        if self._mode == "telegram":
            if not (self._tg_token and self._tg_chat_id):
                raise ValueError(
                    "Para `telegram` configura LAEC_TELEGRAM_BOT_TOKEN y LAEC_TELEGRAM_CHAT_ID."
                )
            self._send_telegram(wa_message, video_path)
            return ActivationResult(
                mode="telegram",
                status="SENT_TELEGRAM",
                message_text=wa_message,
                digest_html_path=digest_html,
                detail=f"Paquete enviado a Telegram (chat {self._tg_chat_id}).",
            )

        if self._mode == "evolution":
            if not (self._evo_url and self._evo_key and self._evo_instance and self._evo_groups):
                raise ValueError(
                    "Para `evolution` configura LAEC_EVOLUTION_API_URL, LAEC_EVOLUTION_API_KEY, "
                    "LAEC_EVOLUTION_INSTANCE y LAEC_EVOLUTION_GROUP_JIDS en `.env`."
                )
            sent_groups = self._send_evolution(
                wa_message,
                poll=script.whatsapp_poll if include_poll else None,
            )
            return ActivationResult(
                mode="evolution",
                status="SENT_EVOLUTION",
                message_text=wa_message,
                digest_html_path=digest_html,
                detail=f"Publicado vía Evolution API en {sent_groups} grupo(s).",
            )

        raise ValueError(f"LAEC_WA_ACTIVATION_MODE inválido: {self._mode}")

    def _send_telegram(self, text: str, video_path: Path | None) -> None:
        base = f"https://api.telegram.org/bot{self._tg_token}"
        resp = self._session.post(
            f"{base}/sendMessage",
            json={"chat_id": self._tg_chat_id, "text": text},
            timeout=30,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Telegram sendMessage HTTP {resp.status_code}: {resp.text[:250]}")

        if video_path is not None and video_path.exists():
            with video_path.open("rb") as fh:
                v_resp = self._session.post(
                    f"{base}/sendVideo",
                    data={"chat_id": self._tg_chat_id, "caption": "Video diario LAEC (9:16)"},
                    files={"video": fh},
                    timeout=120,
                )
            if v_resp.status_code != 200:
                logger.warning("Telegram sendVideo falló (HTTP %d)", v_resp.status_code)

    def _send_evolution(self, text: str, poll=None) -> int:  # type: ignore[no-untyped-def]
        headers = {"apikey": self._evo_key, "Content-Type": "application/json"}
        sent = 0
        for group_jid in self._evo_groups:
            resp = self._session.post(
                f"{self._evo_url}/message/sendText/{self._evo_instance}",
                headers=headers,
                json={"number": group_jid, "text": text},
                timeout=30,
            )
            if resp.status_code not in (200, 201):
                raise RuntimeError(
                    f"Evolution sendText falló para {group_jid} (HTTP {resp.status_code}): "
                    f"{resp.text[:250]}"
                )
            if poll is not None and poll.options:
                poll_resp = self._session.post(
                    f"{self._evo_url}/message/sendPoll/{self._evo_instance}",
                    headers=headers,
                    json={
                        "number": group_jid,
                        "name": poll.question,
                        "selectableCount": 1,
                        "values": poll.options[:4],
                    },
                    timeout=30,
                )
                if poll_resp.status_code not in (200, 201):
                    logger.warning("Evolution sendPoll aviso HTTP %d", poll_resp.status_code)
            sent += 1
        return sent
