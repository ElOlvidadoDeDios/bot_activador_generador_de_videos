"""Adaptador oficial de consulta a SUNEDU vía ApisTED (`POST /api/minedu/universitarios`).

Características de seguridad y ahorro de créditos:
- Usa token Bearer leído únicamente desde `.env` (`LAEC_APISTED_TOKEN`).
- Persiste inmediatamente cada respuesta exitosa en SQLite (`on_record`) para no gastar
  créditos dos veces si se interrumpe un lote.
- Ante errores de autenticación (401), plan insuficiente (403) o saldo agotado (402),
  detiene el lote de inmediato sin guardar falsos negativos en caché.
- Ante errores transitorios del portal (502/503/429), reintenta con backoff y si persiste
  deja el DNI como pendiente (sin marcarlo como no encontrado).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

import requests

from laec.domain.models import SuneduDegree, SuneduRecord
from laec.domain.normalizer import mask_dni, normalize_text

logger = logging.getLogger("laec.apisted")

CREDITS_PER_SUNEDU_QUERY = 60


class ApistedApiError(RuntimeError):
    """Error controlado al comunicarse con ApisTED (plan, auth, créditos o portal)."""

    def __init__(self, message: str, status_code: int | None = None, fatal: bool = False) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.fatal = fatal


def parse_apisted_sunedu_response(dni: str, payload: dict[str, object]) -> SuneduRecord:
    """Convierte el JSON de `POST /api/minedu/universitarios` en `SuneduRecord`."""
    found = bool(payload.get("encontrado"))
    raw_name = payload.get("nombre")
    full_name = str(raw_name).strip() if raw_name else None

    raw_registros = payload.get("registros")
    degrees: list[SuneduDegree] = []

    if isinstance(raw_registros, list):
        for item in raw_registros:
            if not isinstance(item, dict):
                continue
            grado = str(item.get("grado_o_titulo") or "").strip()
            tipo = str(item.get("tipo") or "").strip()
            carrera = str(item.get("carrera") or "").strip()
            universidad = str(item.get("universidad") or "").strip()
            fecha = str(item.get("fecha_diploma") or "").strip()

            title_parts = grado
            if carrera and normalize_text(carrera) not in normalize_text(title_parts):
                title_parts = f"{title_parts} - {carrera}" if title_parts else carrera
            if (
                "bachiller" in normalize_text(tipo).lower()
                and "bachiller" not in normalize_text(title_parts).lower()
            ):
                title_parts = f"BACHILLER - {title_parts}" if title_parts else "BACHILLER"

            if title_parts:
                degrees.append(
                    SuneduDegree(
                        degree_title=title_parts,
                        university=universidad,
                        diploma_date=fecha,
                    )
                )

    note: str | None = None
    if not found or not degrees:
        note = "Sin títulos universitarios inscritos en SUNEDU (ApisTED)."

    return SuneduRecord(
        dni=dni,
        found=bool(found and full_name and degrees),
        full_name=full_name if found else None,
        degrees=degrees if found else [],
        fetched_at=datetime.now(UTC),
        note=note,
    )


class ApistedSuneduAdapter:
    """Cliente HTTP para consultar grados y títulos universitarios en ApisTED."""

    def __init__(
        self,
        *,
        token: str,
        base_url: str = "https://apisted.com",
        timeout_seconds: int = 45,
        delay_seconds: float = 0.5,
        max_retries: int = 2,
        on_record: Callable[[SuneduRecord], None] | None = None,
        session: requests.Session | None = None,
    ) -> None:
        if not token.strip():
            raise ValueError(
                "LAEC_APISTED_TOKEN no está configurado en `.env`. "
                "Agrega tu token de ApisTED antes de ejecutar `laec validate`."
            )
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._delay_seconds = max(0.0, delay_seconds)
        self._max_retries = max(0, max_retries)
        self._on_record = on_record
        self._session = session or requests.Session()
        self._headers = {
            "Authorization": f"Bearer {token.strip()}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def check_connection(self) -> tuple[bool, int, str]:
        """Prueba el token contra el endpoint sin PII `GET /api/sunarp/zonas`."""
        url = f"{self._base_url}/api/sunarp/zonas"
        try:
            resp = self._session.get(url, headers=self._headers, timeout=self._timeout)
        except requests.RequestException as exc:
            return False, 0, f"Error de red: {exc}"

        if resp.status_code == 200:
            try:
                data = resp.json()
                count = len(data) if isinstance(data, list) else len(data.get("data", data))
                return True, 200, f"Conexión OK (respuesta recibida, elementos={count})."
            except ValueError:
                return True, 200, "Conexión OK (HTTP 200)."

        detail = self._extract_error_message(resp)
        return False, resp.status_code, detail

    def query_dni(self, dni: str) -> SuneduRecord:
        """Consulta un DNI individual con reintentos ante 429/502/503."""
        url = f"{self._base_url}/api/minedu/universitarios"
        payload = {"dni": dni}

        for attempt in range(self._max_retries + 1):
            try:
                resp = self._session.post(
                    url, headers=self._headers, json=payload, timeout=self._timeout
                )
            except requests.RequestException as exc:
                if attempt < self._max_retries:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise ApistedApiError(
                    f"Error de red consultando DNI {mask_dni(dni)}: {exc}",
                    fatal=False,
                ) from exc

            if resp.status_code == 200:
                data = resp.json()
                if not isinstance(data, dict):
                    raise ApistedApiError(
                        "Respuesta inesperada de ApisTED (no es un objeto JSON).",
                        status_code=200,
                        fatal=False,
                    )
                return parse_apisted_sunedu_response(dni, data)

            detail = self._extract_error_message(resp)

            if resp.status_code == 401:
                raise ApistedApiError(
                    f"Token inválido o expirado (HTTP 401): {detail}",
                    status_code=401,
                    fatal=True,
                )
            if resp.status_code == 402:
                raise ApistedApiError(
                    f"Plan requerido o créditos insuficientes en ApisTED (HTTP 402): {detail}",
                    status_code=402,
                    fatal=True,
                )
            if resp.status_code == 403:
                raise ApistedApiError(
                    f"Acceso denegado (HTTP 403 — revisa si tu plan incluye 'Desde Esencial' "
                    f"o los permisos del token): {detail}",
                    status_code=403,
                    fatal=True,
                )
            if resp.status_code == 422:
                raise ApistedApiError(
                    f"Entrada inválida para DNI {mask_dni(dni)} (HTTP 422): {detail}",
                    status_code=422,
                    fatal=False,
                )
            if resp.status_code in (429, 502, 503, 504):
                if attempt < self._max_retries:
                    wait_s = 2.0 * (attempt + 1)
                    logger.warning(
                        "HTTP %d para DNI %s (%s). Reintentando en %.1fs...",
                        resp.status_code,
                        mask_dni(dni),
                        detail,
                        wait_s,
                    )
                    time.sleep(wait_s)
                    continue
                raise ApistedApiError(
                    f"Portal/API temporalmente no disponible (HTTP {resp.status_code}): {detail}",
                    status_code=resp.status_code,
                    fatal=False,
                )

            raise ApistedApiError(
                f"Error inesperado HTTP {resp.status_code}: {detail}",
                status_code=resp.status_code,
                fatal=False,
            )

        raise ApistedApiError("Se agotaron los reintentos.", fatal=False)

    def verify_batch(self, items: Sequence[tuple[str, str]]) -> list[SuneduRecord]:
        if not items:
            return []

        records: list[SuneduRecord] = []
        total = len(items)

        for idx, (dni, ref_name) in enumerate(items, start=1):
            logger.info(
                "[%d/%d] Consultando ApisTED SUNEDU para DNI %s",
                idx,
                total,
                mask_dni(dni),
            )
            try:
                record = self.query_dni(dni)
            except ApistedApiError as exc:
                logger.error("Error en DNI %s: %s", mask_dni(dni), exc)
                print(f"  [!] DNI {mask_dni(dni)} ({ref_name}): {exc}")
                if exc.fatal:
                    print("  -> Lote detenido por error de cuenta/plan/créditos.")
                    break
                continue

            if record.found:
                summary_deg = ", ".join(d.degree_title for d in record.degrees[:2])
                print(f"  [{idx}/{total}] OK {mask_dni(dni)} -> {record.full_name} | {summary_deg}")
            else:
                print(f"  [{idx}/{total}] SIN REGISTRO {mask_dni(dni)} ({ref_name})")

            records.append(record)
            if self._on_record is not None:
                self._on_record(record)

            if idx < total and self._delay_seconds > 0:
                time.sleep(self._delay_seconds)

        return records

    @staticmethod
    def _extract_error_message(resp: requests.Response) -> str:
        try:
            body = resp.json()
            if isinstance(body, dict):
                return str(body.get("message") or body.get("error") or body)
        except ValueError:
            pass
        return (resp.text or "").strip()[:200] or f"HTTP {resp.status_code}"
