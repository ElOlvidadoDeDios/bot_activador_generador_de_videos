"""Mapeo resiliente de encabezados de Google Forms / Excel hacia `RawFormRow`."""

from __future__ import annotations

from collections.abc import Sequence

from laec.domain.models import RawFormRow
from laec.domain.normalizer import normalize_text


def build_header_index(headers: Sequence[object]) -> dict[str, int]:
    """Identifica las posiciones de columnas relevantes sin depender de espacios exactos."""
    mapping: dict[str, int] = {}

    for idx, raw_header in enumerate(headers):
        norm = normalize_text(str(raw_header) if raw_header is not None else "").lower()
        if not norm:
            continue

        if "timestamp" in norm or "marca temporal" in norm:
            mapping.setdefault("timestamp", idx)
        elif "nombres y apellidos" in norm:
            mapping.setdefault("full_name", idx)
        elif "numero de whatsapp" in norm or "whatsapp" in norm:
            mapping.setdefault("phone", idx)
        elif norm.startswith("correo electronico") and "oece" not in norm:
            mapping.setdefault("email", idx)
        elif "perfil principal" in norm:
            mapping.setdefault("profile", idx)
        elif "comunidades deseas solicitar acceso" in norm or "comunidades" in norm:
            mapping.setdefault("communities", idx)
        elif norm == "profesion":
            mapping.setdefault("profession", idx)
        elif "numero de dni" in norm or ("dni" in norm and "sunedu" in norm):
            mapping.setdefault("dni", idx)
        elif "reclutador independiente" in norm and "dni" in norm:
            mapping.setdefault("fallback_dni", idx)
        elif "titulado y o colegiado" in norm or "titulado" in norm and "colegiado" in norm:
            mapping.setdefault("degree_claimed", idx)
        elif "numero de colegiatura" in norm:
            mapping.setdefault("collegiatura", idx)
        elif "linkedin" in norm and "perfil profesional" in norm:
            mapping.setdefault("linkedin", idx)

    return mapping


def _cell_to_str(row: Sequence[object], idx: int | None) -> str | None:
    if idx is None or idx >= len(row):
        return None
    val = row[idx]
    if val is None:
        return None
    text = str(val).strip()
    return text if text else None


def row_to_raw_form(source_row: int, row: Sequence[object], col_map: dict[str, int]) -> RawFormRow:
    return RawFormRow(
        source_row=source_row,
        timestamp_raw=_cell_to_str(row, col_map.get("timestamp")),
        full_name_raw=_cell_to_str(row, col_map.get("full_name")),
        phone_raw=_cell_to_str(row, col_map.get("phone")),
        email_raw=_cell_to_str(row, col_map.get("email")),
        profile_raw=_cell_to_str(row, col_map.get("profile")),
        communities_raw=_cell_to_str(row, col_map.get("communities")),
        profession_raw=_cell_to_str(row, col_map.get("profession")),
        dni_raw=_cell_to_str(row, col_map.get("dni")),
        fallback_dni_raw=_cell_to_str(row, col_map.get("fallback_dni")),
        degree_claimed_raw=_cell_to_str(row, col_map.get("degree_claimed")),
        collegiatura_raw=_cell_to_str(row, col_map.get("collegiatura")),
        linkedin_raw=_cell_to_str(row, col_map.get("linkedin")),
    )
