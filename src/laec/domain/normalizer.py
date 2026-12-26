"""Normalización y pre-filtrado de datos sucios provenientes de Google Forms."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import datetime

from laec.config import RulesConfig
from laec.domain.models import ApplicationStatus, NormalizedApplication, RawFormRow

_EMAIL_RE = re.compile(r"^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$")
_DNI_8_RE = re.compile(r"^[0-9]{8}$")
_DUMMY_DNIS = {
    "00000000",
    "11111111",
    "22222222",
    "33333333",
    "44444444",
    "55555555",
    "66666666",
    "77777777",
    "88888888",
    "99999999",
    "12345678",
    "87654321",
}
_FOREIGN_PREFIXES = ("54", "57", "593", "505", "52", "56", "58", "591", "55", "34", "1")


def strip_accents(value: str) -> str:
    nfd = unicodedata.normalize("NFD", value)
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")


def normalize_text(value: str | None) -> str:
    if not value:
        return ""
    cleaned = strip_accents(str(value)).upper()
    cleaned = re.sub(r"[^A-Z0-9\s]", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def mask_dni(dni: str | None) -> str:
    if not dni:
        return "SIN_DNI"
    s = str(dni).strip()
    if len(s) <= 4:
        return "****"
    return f"****{s[-4:]}"


def parse_timestamp(raw: str | None) -> datetime | None:
    if not raw or not str(raw).strip():
        return None
    text = str(raw).strip()
    formats = (
        "%m/%d/%Y %H:%M:%S",
        "%d/%m/%Y %H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%m/%d/%Y %H:%M",
        "%d/%m/%Y %H:%M",
    )
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def normalize_email(raw: str | None) -> str | None:
    if not raw:
        return None
    text = str(raw).strip().lower()
    # Limpia espacios accidentales alrededor de @ o puntos (visto en Form Responses 1)
    text = re.sub(r"\s*@\s*", "@", text)
    text = re.sub(r"\s*\.\s*", ".", text)
    if _EMAIL_RE.match(text):
        return text
    return None


def normalize_dni(raw: str | int | None) -> tuple[str | None, str | None]:
    """Valida y limpia DNI peruano preservando ceros a la izquierda.

    Retorna `(dni_8_digitos, codigo_observacion)`.
    """
    if raw is None:
        return None, "SIN_DNI"
    text = str(raw).strip()
    if not text:
        return None, "SIN_DNI"

    # Evitar pérdida de formato si vino como float de Excel ej. '46763340.0'
    if re.fullmatch(r"\d+\.0+", text):
        text = text.split(".", 1)[0]

    upper = text.upper()
    if any(marker in upper for marker in ("CE", "CARNET", "PASAPORTE", "PTP")):
        return None, "EXTRANJERO_O_CE"

    # Letras mezcladas (ej. documento nicaragüense 0012801850040R o basura 'x')
    digits_only = re.sub(r"[\s.\-]", "", text)
    if not digits_only.isdigit():
        if any(c.isdigit() for c in digits_only) and len(digits_only) >= 8:
            return None, "EXTRANJERO_O_CE"
        return None, "DNI_NO_NUMERICO"

    if len(digits_only) == 9 and digits_only.startswith("9"):
        return None, "POSIBLE_TELEFONO_EN_DNI"

    if len(digits_only) == 9 and digits_only.startswith("00"):
        return None, "EXTRANJERO_O_CE"

    if not _DNI_8_RE.match(digits_only):
        return None, "DNI_LONGITUD_INVALIDA"

    if digits_only in _DUMMY_DNIS:
        return None, "DNI_INVALIDO"

    return digits_only, None


def normalize_phone_pe(raw: str | int | None) -> tuple[str | None, bool, str | None]:
    """Normaliza número de WhatsApp a formato E.164 peruano (+519XXXXXXXX).

    Retorna `(phone_e164, is_foreign, issue_code)`.
    """
    if raw is None:
        return None, False, "SIN_TELEFONO"
    text = str(raw).strip()
    if not text:
        return None, False, "SIN_TELEFONO"

    # Si hay varios números separados por coma o slash, evaluar el primero
    first_part = re.split(r"[,/;]", text)[0].strip()
    first_part = first_part.lstrip("=").rstrip("*").strip()
    if re.fullmatch(r"\d+\.0+", first_part):
        first_part = first_part.split(".", 1)[0]

    if first_part.startswith("@") or not any(ch.isdigit() for ch in first_part):
        return None, False, "TELEFONO_INVALIDO"

    has_plus = first_part.startswith("+")
    digits = re.sub(r"\D", "", first_part)
    if not digits:
        return None, False, "TELEFONO_INVALIDO"

    # Caso explícito con '+'
    if has_plus:
        if digits.startswith("51") and len(digits) == 11 and digits[2] == "9":
            return f"+{digits}", False, None
        if not digits.startswith("51") and len(digits) >= 8:
            return f"+{digits}", True, "TELEFONO_EXTRANJERO"
        return None, False, "TELEFONO_INVALIDO"

    # Sin '+': celular peruano estándar de 9 dígitos
    if len(digits) == 9 and digits.startswith("9"):
        return f"+51{digits}", False, None

    # Sin '+': con prefijo 51 + celular peruano
    if len(digits) == 11 and digits.startswith("519"):
        return f"+{digits}", False, None

    # Extranjeros comunes sin '+' (ej. 573012731000, 0996600441, 13177483101)
    if len(digits) >= 10:
        if digits.startswith("09") and len(digits) == 10:
            return f"+593{digits[1:]}", True, "TELEFONO_EXTRANJERO"
        if any(digits.startswith(prefix) for prefix in _FOREIGN_PREFIXES):
            return f"+{digits}", True, "TELEFONO_EXTRANJERO"

    return None, False, "TELEFONO_INVALIDO"


def is_plantel_request(communities_raw: str | None, keyword: str = "plantel") -> bool:
    if not communities_raw:
        return False
    return normalize_text(keyword) in normalize_text(communities_raw)


def is_test_row(row: RawFormRow, noise_tokens: list[str]) -> bool:
    noise_set = {normalize_text(tok) for tok in noise_tokens if tok}
    name_norm = normalize_text(row.full_name_raw)
    email_norm = normalize_text(row.email_raw)
    phone_norm = normalize_text(row.phone_raw)

    if not name_norm and not email_norm and not phone_norm:
        return True
    if name_norm in noise_set:
        return True
    if email_norm in noise_set and phone_norm in noise_set:
        return True
    if name_norm.startswith("TEST ") or name_norm == "TEST":
        return True
    return False


def make_application_id(source_row: int, timestamp_raw: str | None, fallback_key: str) -> str:
    ts = (timestamp_raw or "").strip()
    payload = f"row:{source_row}|ts:{ts}|k:{fallback_key.strip().lower()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def normalize_form_row(row: RawFormRow, rules: RulesConfig) -> NormalizedApplication | None:
    """Filtra y normaliza una fila cruda. Retorna None si no corresponde a Plantel."""
    if not is_plantel_request(row.communities_raw, rules.community.target_keyword):
        return None

    full_name_raw = (row.full_name_raw or "").strip()
    full_name_norm = normalize_text(full_name_raw)
    email_norm = normalize_email(row.email_raw)
    phone_e164, is_foreign_phone, phone_issue = normalize_phone_pe(row.phone_raw)

    dni_candidate = row.dni_raw
    if (
        (not dni_candidate or not str(dni_candidate).strip())
        and rules.community.allow_fallback_dni_column
        and row.fallback_dni_raw
    ):
        dni_candidate = row.fallback_dni_raw

    dni, dni_issue = normalize_dni(dni_candidate)
    app_id = make_application_id(
        source_row=row.source_row,
        timestamp_raw=row.timestamp_raw,
        fallback_key=dni or phone_e164 or email_norm or full_name_norm,
    )

    # Clasificación previa a SUNEDU
    status = ApplicationStatus.PENDIENTE_SUNEDU
    reason: str | None = None

    if is_test_row(row, rules.validation.test_noise_tokens):
        status = ApplicationStatus.IGNORADO_TEST
        reason = "Registro detectado como prueba interna o fila vacía."
    elif is_foreign_phone or dni_issue == "EXTRANJERO_O_CE":
        status = ApplicationStatus.RECHAZADO
        reason = (
            "Postulante extranjero o con documento distinto a DNI peruano "
            "(fuera de alcance SUNEDU/Perú)."
        )
    elif dni is None:
        if dni_issue == "SIN_DNI":
            status = ApplicationStatus.OBSERVADO
            reason = (
                "Solicitó Plantel sin DNI registrado (posible ramificación de formulario "
                "al elegir un perfil distinto a 'Profesional titulado')."
            )
        else:
            status = ApplicationStatus.OBSERVADO
            reason = (
                f"DNI inválido en formulario ({dni_issue}). "
                "Requiere corrección o verificación manual."
            )
    elif phone_e164 is None:
        # Tiene DNI válido pero teléfono mal formateado: se puede validar en SUNEDU pero advertir
        reason = f"Advertencia: número de WhatsApp inválido ({phone_issue})."

    return NormalizedApplication(
        id=app_id,
        source_row=row.source_row,
        submitted_at=parse_timestamp(row.timestamp_raw),
        full_name_raw=full_name_raw,
        full_name_norm=full_name_norm,
        email_norm=email_norm,
        phone_raw=(row.phone_raw or "").strip() or None,
        phone_e164=phone_e164,
        is_foreign_phone=is_foreign_phone,
        dni=dni,
        dni_issue=dni_issue,
        profile_raw=(row.profile_raw or "").strip() or None,
        communities_raw=(row.communities_raw or "").strip() or None,
        profession_raw=(row.profession_raw or "").strip() or None,
        degree_claimed_raw=(row.degree_claimed_raw or "").strip() or None,
        initial_status=status,
        initial_reason=reason,
    )
