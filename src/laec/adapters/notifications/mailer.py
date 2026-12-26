"""Adaptadores de envío de correo: Dry-Run (archivos locales) y Gmail SMTP."""

from __future__ import annotations

import re
import smtplib
import time
from email.message import EmailMessage
from pathlib import Path


def _html_to_plain_fallback(html: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", html, flags=re.IGNORECASE)
    text = re.sub(r"</p>|</li>|</div>|</h[1-6]>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


class DryRunMailAdapter:
    """Guarda los correos renderizados como HTML locales para inspección previa al envío real."""

    def __init__(self, outbox_dir: Path) -> None:
        self._outbox_dir = outbox_dir

    def send(
        self,
        *,
        to_email: str,
        subject: str,
        html_body: str,
        application_id: str,
        template_name: str,
    ) -> tuple[bool, str | None]:
        self._outbox_dir.mkdir(parents=True, exist_ok=True)
        out_path = self._outbox_dir / f"{application_id}_{template_name}.html"
        header_comment = (
            f"<!-- DRY-RUN | To: {to_email} | Subject: {subject} -->\n"
        )
        out_path.write_text(header_comment + html_body, encoding="utf-8")
        return True, str(out_path)


class GmailSmtpAdapter:
    """Envía correos transaccionales vía Gmail SMTP con App Password."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        user: str,
        password: str,
        from_name: str,
        reply_to: str = "",
        delay_seconds: float = 1.0,
    ) -> None:
        if not user.strip() or not password.strip():
            raise ValueError(
                "Para enviar correos reales debes configurar "
                "LAEC_SMTP_USER y LAEC_SMTP_PASSWORD en `.env`."
            )
        self._host = host
        self._port = port
        self._user = user.strip()
        self._password = password.strip()
        self._from_name = from_name.strip()
        self._reply_to = reply_to.strip()
        self._delay_seconds = max(0.0, delay_seconds)

    def send(
        self,
        *,
        to_email: str,
        subject: str,
        html_body: str,
        application_id: str,
        template_name: str,
    ) -> tuple[bool, str | None]:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = f"{self._from_name} <{self._user}>"
        msg["To"] = to_email
        if self._reply_to:
            msg["Reply-To"] = self._reply_to

        msg.set_content(_html_to_plain_fallback(html_body))
        msg.add_alternative(html_body, subtype="html")

        try:
            with smtplib.SMTP(self._host, self._port, timeout=30) as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(self._user, self._password)
                server.send_message(msg)
            if self._delay_seconds > 0:
                time.sleep(self._delay_seconds)
            return True, None
        except Exception as exc:
            return False, str(exc)
