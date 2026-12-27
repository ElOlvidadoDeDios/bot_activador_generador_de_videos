"""Flujo oficial OAuth2 + PKCE (Desktop) para obtener tokens de TikTok Content Posting API."""

from __future__ import annotations

import hashlib
import secrets
import threading
import webbrowser
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import requests

_PKCE_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
_DEFAULT_SCOPES = "user.info.basic,video.upload,video.publish"


@dataclass
class TikTokTokenBundle:
    access_token: str
    refresh_token: str
    open_id: str = ""
    scope: str = ""
    expires_in: int = 0


def generate_pkce_pair(length: int = 64) -> tuple[str, str]:
    """Genera `(code_verifier, code_challenge_hex)` según especificación Desktop de TikTok."""
    verifier = "".join(secrets.choice(_PKCE_ALPHABET) for _ in range(length))
    challenge = hashlib.sha256(verifier.encode()).hexdigest()
    return verifier, challenge


def build_authorize_url(
    *,
    client_key: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
    scopes: str = _DEFAULT_SCOPES,
) -> str:
    params = {
        "client_key": client_key.strip(),
        "scope": scopes,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    return f"https://www.tiktok.com/v2/auth/authorize/?{urlencode(params)}"


def exchange_code_for_tokens(
    *,
    client_key: str,
    client_secret: str,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    session: requests.Session | None = None,
) -> TikTokTokenBundle:
    http = session or requests.Session()
    resp = http.post(
        "https://open.tiktokapis.com/v2/oauth/token/",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Cache-Control": "no-cache",
        },
        data={
            "client_key": client_key.strip(),
            "client_secret": client_secret.strip(),
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
            "code_verifier": code_verifier,
        },
        timeout=30,
    )
    if resp.status_code != 200:
        raise RuntimeError(
            f"TikTok token exchange falló (HTTP {resp.status_code}): {resp.text[:300]}"
        )
    data = resp.json()
    if data.get("error"):
        raise RuntimeError(
            f"TikTok OAuth error ({data.get('error')}): {data.get('error_description', '')}"
        )
    access_token = str(data.get("access_token") or "").strip()
    refresh_token = str(data.get("refresh_token") or "").strip()
    if not access_token:
        raise RuntimeError(f"TikTok no devolvió access_token: {data}")
    return TikTokTokenBundle(
        access_token=access_token,
        refresh_token=refresh_token,
        open_id=str(data.get("open_id") or ""),
        scope=str(data.get("scope") or ""),
        expires_in=int(data.get("expires_in") or 0),
    )


def upsert_env_values(env_path: Path, updates: dict[str, str]) -> None:
    """Actualiza o agrega claves en `.env` preservando comentarios y el resto del archivo."""
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    remaining = dict(updates)
    new_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            new_lines.append(line)
            continue
        key = line.split("=", 1)[0].strip()
        if key in remaining:
            new_lines.append(f"{key}={remaining.pop(key)}")
        else:
            new_lines.append(line)

    for key, value in remaining.items():
        new_lines.append(f"{key}={value}")

    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


def run_desktop_oauth_flow(
    *,
    client_key: str,
    client_secret: str,
    port: int = 8765,
    scopes: str = _DEFAULT_SCOPES,
    timeout_seconds: int = 180,
) -> TikTokTokenBundle:
    """Abre el navegador oficial de TikTok, captura el callback local y devuelve los tokens."""
    redirect_uri = f"http://127.0.0.1:{port}/callback"
    state = secrets.token_urlsafe(20)
    code_verifier, code_challenge = generate_pkce_pair()
    auth_url = build_authorize_url(
        client_key=client_key,
        redirect_uri=redirect_uri,
        state=state,
        code_challenge=code_challenge,
        scopes=scopes,
    )

    captured: dict[str, str] = {}
    done_event = threading.Event()

    class _CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return
            qs = parse_qs(parsed.query)
            if "error" in qs:
                captured["error"] = qs.get("error_description", qs["error"])[0]
                msg = "Autorización rechazada o cancelada. Revisa tu terminal."
            else:
                captured["code"] = (qs.get("code") or [""])[0]
                captured["state"] = (qs.get("state") or [""])[0]
                msg = "¡Autorización de TikTok recibida! Ya puedes cerrar esta pestaña."

            body = (
                "<!DOCTYPE html><html lang='es'><meta charset='utf-8'>"
                "<body style='font-family:Arial;text-align:center;padding:60px'>"
                f"<h2>{msg}</h2></body></html>"
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            done_event.set()

        def log_message(self, format: str, *args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", port), _CallbackHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        print("\nAbriendo autorización oficial de TikTok en tu navegador...")
        print(f"Si no se abre automáticamente, copia esta URL:\n{auth_url}\n")
        webbrowser.open(auth_url)

        if not done_event.wait(timeout=timeout_seconds):
            raise TimeoutError(
                f"No se recibió respuesta de TikTok en {timeout_seconds}s "
                f"(esperando en {redirect_uri})."
            )
    finally:
        server.shutdown()
        server.server_close()

    if "error" in captured:
        raise RuntimeError(f"TikTok devolvió error en autorización: {captured['error']}")
    if captured.get("state") != state:
        raise RuntimeError("Error de seguridad: el parámetro `state` no coincide.")
    code = captured.get("code", "")
    if not code:
        raise RuntimeError("TikTok no devolvió el parámetro `code` en el callback.")

    return exchange_code_for_tokens(
        client_key=client_key,
        client_secret=client_secret,
        code=code,
        redirect_uri=redirect_uri,
        code_verifier=code_verifier,
    )
