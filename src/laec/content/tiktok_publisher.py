"""Publicador oficial usando TikTok Content Posting API v2 (`inbox` o `direct`)."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from pathlib import Path

import requests

from laec.config import TikTokContentConfig

logger = logging.getLogger("laec.content.tiktok")

_CHUNK_SIZE_BYTES = 10 * 1024 * 1024  # 10 MiB


@dataclass
class TikTokPublishResult:
    mode: str
    status: str
    publish_id: str | None = None
    detail: str = ""


class TikTokPublisher:
    """Sube MP4 a TikTok mediante la API oficial v2 (modo `local`, `inbox` o `direct`)."""

    def __init__(
        self,
        *,
        mode: str = "local",
        access_token: str = "",
        refresh_token: str = "",
        client_key: str = "",
        client_secret: str = "",
        privacy_level: str = "SELF_ONLY",
        tiktok_cfg: TikTokContentConfig | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self._mode = mode.strip().lower()
        self._access_token = access_token.strip()
        self._refresh_token = refresh_token.strip()
        self._client_key = client_key.strip()
        self._client_secret = client_secret.strip()
        self._privacy_level = privacy_level.strip() or "SELF_ONLY"
        self._cfg = tiktok_cfg or TikTokContentConfig()
        self._session = session or requests.Session()

    def refresh_access_token(self) -> str | None:
        """Renueva el access_token OAuth2 si se configuró refresh_token + client_key/secret."""
        if not (self._refresh_token and self._client_key and self._client_secret):
            return None
        resp = self._session.post(
            "https://open.tiktokapis.com/v2/oauth/token/",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            data={
                "client_key": self._client_key,
                "client_secret": self._client_secret,
                "grant_type": "refresh_token",
                "refresh_token": self._refresh_token,
            },
            timeout=30,
        )
        if resp.status_code != 200:
            logger.warning("No se pudo renovar token TikTok (HTTP %d)", resp.status_code)
            return None
        new_token = str(resp.json().get("access_token") or "").strip()
        if new_token:
            self._access_token = new_token
        return new_token or None

    def publish(self, video_path: Path, caption: str) -> TikTokPublishResult:
        if not video_path.exists():
            raise FileNotFoundError(f"No se encontró el video MP4 en {video_path}")

        if self._mode == "local":
            return TikTokPublishResult(
                mode="local",
                status="LOCAL_ONLY",
                detail=f"Modo local activo. Video listo para subir manualmente: {video_path}",
            )

        if not self._access_token:
            self.refresh_access_token()
        if not self._access_token:
            raise ValueError(
                "LAEC_TIKTOK_ACCESS_TOKEN no está configurado en `.env`. "
                "Configura tus credenciales de TikTok Developers o usa LAEC_TIKTOK_MODE=local."
            )

        video_size = video_path.stat().st_size
        chunk_size = min(video_size, _CHUNK_SIZE_BYTES)
        total_chunks = max(1, math.ceil(video_size / chunk_size))

        source_info = {
            "source": "FILE_UPLOAD",
            "video_size": video_size,
            "chunk_size": chunk_size,
            "total_chunk_count": total_chunks,
        }

        if self._mode == "inbox":
            init_url = "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"
            init_body: dict[str, object] = {"source_info": source_info}
            success_status = "INBOX_UPLOADED"
        elif self._mode == "direct":
            init_url = "https://open.tiktokapis.com/v2/post/publish/video/init/"
            init_body = {
                "post_info": {
                    "title": caption[:2200],
                    "privacy_level": self._privacy_level,
                    "disable_duet": self._cfg.disable_duet,
                    "disable_comment": self._cfg.disable_comment,
                    "disable_stitch": self._cfg.disable_stitch,
                },
                "source_info": source_info,
            }
            success_status = "PUBLISHED_DIRECT"
        else:
            raise ValueError(f"LAEC_TIKTOK_MODE inválido: {self._mode}")

        headers = {
            "Authorization": f"Bearer {self._access_token}",
            "Content-Type": "application/json; charset=UTF-8",
        }
        init_resp = self._session.post(init_url, headers=headers, json=init_body, timeout=30)
        if init_resp.status_code == 401 and self.refresh_access_token():
            headers["Authorization"] = f"Bearer {self._access_token}"
            init_resp = self._session.post(init_url, headers=headers, json=init_body, timeout=30)

        if init_resp.status_code != 200:
            raise RuntimeError(
                f"TikTok init falló (HTTP {init_resp.status_code}): {init_resp.text[:300]}"
            )

        body = init_resp.json()
        err = body.get("error") or {}
        if err.get("code") not in (None, "", "ok"):
            raise RuntimeError(f"TikTok API error ({err.get('code')}): {err.get('message')}")

        data = body.get("data") or {}
        publish_id = str(data.get("publish_id") or "")
        upload_url = str(data.get("upload_url") or "")
        if not upload_url:
            raise RuntimeError(f"TikTok no devolvió upload_url: {body}")

        self._upload_file_chunks(video_path, upload_url, video_size, chunk_size)

        detail = (
            "Subido a la bandeja de borradores (Inbox) de tu app TikTok."
            if self._mode == "inbox"
            else f"Enviado a Direct Post (privacy={self._privacy_level})."
        )
        return TikTokPublishResult(
            mode=self._mode,
            status=success_status,
            publish_id=publish_id,
            detail=detail,
        )

    def _upload_file_chunks(
        self, video_path: Path, upload_url: str, total_size: int, chunk_size: int
    ) -> None:
        with video_path.open("rb") as fh:
            offset = 0
            while offset < total_size:
                chunk = fh.read(chunk_size)
                if not chunk:
                    break
                end_byte = offset + len(chunk) - 1
                put_headers = {
                    "Content-Type": "video/mp4",
                    "Content-Length": str(len(chunk)),
                    "Content-Range": f"bytes {offset}-{end_byte}/{total_size}",
                }
                put_resp = self._session.put(
                    upload_url, headers=put_headers, data=chunk, timeout=120
                )
                if put_resp.status_code not in (200, 201, 206):
                    raise RuntimeError(
                        f"Error subiendo chunk a TikTok (HTTP {put_resp.status_code}): "
                        f"{put_resp.text[:250]}"
                    )
                offset += len(chunk)
