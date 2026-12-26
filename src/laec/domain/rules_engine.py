"""Motor declarativo de reglas de admisión y cruce difuso (Fuzzy Matching)."""

from __future__ import annotations

from rapidfuzz import fuzz

from laec.config import RulesConfig
from laec.domain.models import ApplicationStatus, EvaluationResult, SuneduDegree, SuneduRecord
from laec.domain.normalizer import normalize_text


def compute_name_similarity(form_name: str, sunedu_name: str) -> float:
    """Similitud robusta ante orden invertido y omisión de segundos nombres."""
    norm_form = normalize_text(form_name)
    norm_sunedu = normalize_text(sunedu_name)
    if not norm_form or not norm_sunedu:
        return 0.0

    # token_set_ratio tolera "CARLOS FRANCO" vs "FRANCO NINO CARLOS AUGUSTO"
    set_score = float(fuzz.token_set_ratio(norm_form, norm_sunedu))

    # También contemplar typos sin espacio como "FRANCONINO" vs "FRANCO NINO"
    spaceless_form = norm_form.replace(" ", "")
    spaceless_sunedu = norm_sunedu.replace(" ", "")
    sort_score = float(fuzz.token_sort_ratio(norm_form, norm_sunedu))
    spaceless_score = float(fuzz.ratio(spaceless_form, spaceless_sunedu))

    return round(max(set_score, sort_score, spaceless_score), 2)


def _classify_degree(degree: SuneduDegree, rules: RulesConfig) -> tuple[bool, bool, bool]:
    """Evalúa un grado SUNEDU.

    Retorna `(is_bachelor, is_professional_title, is_allowed_career)`.
    """
    norm_title = normalize_text(degree.degree_title)
    bachelor_kws = [normalize_text(k) for k in rules.validation.bachelor_degree_keywords]
    title_kws = [normalize_text(k) for k in rules.validation.accepted_degree_keywords]
    career_kws = [normalize_text(k) for k in rules.validation.allowed_career_keywords]

    is_bachelor = any(kw and kw in norm_title for kw in bachelor_kws)
    is_professional_title = (not is_bachelor) and any(kw and kw in norm_title for kw in title_kws)
    is_allowed_career = any(kw and kw in norm_title for kw in career_kws)

    return is_bachelor, is_professional_title, is_allowed_career


def evaluate_sunedu_result(
    applicant_name_raw: str,
    sunedu: SuneduRecord,
    rules: RulesConfig,
) -> EvaluationResult:
    """Aplica la matriz de reglas sobre la respuesta de SUNEDU."""
    if not sunedu.found or not sunedu.full_name:
        return EvaluationResult(
            status=ApplicationStatus.OBSERVADO,
            reason=(
                "DNI sin resultados registrados en SUNEDU. "
                "Elegible para apelación con constancia."
            ),
            name_match_score=0.0,
        )

    score = compute_name_similarity(applicant_name_raw, sunedu.full_name)
    form_tokens = normalize_text(applicant_name_raw).split()

    # Protección contra falsos positivos si el postulante escribió solo un nombre (1 palabra)
    if len(form_tokens) < 2:
        return EvaluationResult(
            status=ApplicationStatus.OBSERVADO,
            reason=(
                f"Nombre incompleto en el formulario ('{applicant_name_raw.strip()}'). "
                f"SUNEDU devuelve '{sunedu.full_name}'; requiere confirmación manual."
            ),
            name_match_score=score,
            sunedu_full_name=sunedu.full_name,
        )

    if score < rules.validation.name_match_min_score:
        return EvaluationResult(
            status=ApplicationStatus.OBSERVADO,
            reason=(
                f"Coincidencia de nombre insuficiente ({score:.1f}% < "
                f"{rules.validation.name_match_min_score:.0f}%): formulario "
                f"'{applicant_name_raw.strip()}' vs SUNEDU '{sunedu.full_name}'."
            ),
            name_match_score=score,
            sunedu_full_name=sunedu.full_name,
        )

    if not sunedu.degrees:
        return EvaluationResult(
            status=ApplicationStatus.OBSERVADO,
            reason="SUNEDU devolvió identidad pero sin grados o títulos detallados.",
            name_match_score=score,
            sunedu_full_name=sunedu.full_name,
        )

    # Analizar todos los grados para elegir el de mayor jerarquía que cumpla
    best_title_allowed: SuneduDegree | None = None
    best_bachelor_allowed: SuneduDegree | None = None
    any_title_other_career: SuneduDegree | None = None
    any_bachelor_other_career: SuneduDegree | None = None

    for deg in sunedu.degrees:
        is_bachelor, is_title, is_allowed_career = _classify_degree(deg, rules)
        if is_title and is_allowed_career and best_title_allowed is None:
            best_title_allowed = deg
        elif is_bachelor and is_allowed_career and best_bachelor_allowed is None:
            best_bachelor_allowed = deg
        elif is_title and not is_allowed_career and any_title_other_career is None:
            any_title_other_career = deg
        elif is_bachelor and not is_allowed_career and any_bachelor_other_career is None:
            any_bachelor_other_career = deg

    if best_title_allowed is not None:
        return EvaluationResult(
            status=ApplicationStatus.APROBADO,
            reason="Cumple identidad, título profesional y especialidad habilitada en SUNEDU.",
            name_match_score=score,
            matched_degree=best_title_allowed.degree_title,
            matched_university=best_title_allowed.university,
            sunedu_full_name=sunedu.full_name,
        )

    if best_bachelor_allowed is not None:
        if rules.validation.accept_bachelor:
            return EvaluationResult(
                status=ApplicationStatus.APROBADO,
                reason=(
                    "Cumple identidad, grado de Bachiller (habilitado) "
                    "y especialidad en SUNEDU."
                ),
                name_match_score=score,
                matched_degree=best_bachelor_allowed.degree_title,
                matched_university=best_bachelor_allowed.university,
                sunedu_full_name=sunedu.full_name,
            )
        return EvaluationResult(
            status=ApplicationStatus.RECHAZADO,
            reason=(
                "Solo registra grado de Bachiller en SUNEDU "
                f"({best_bachelor_allowed.degree_title}); Plantel requiere Título Profesional."
            ),
            name_match_score=score,
            matched_degree=best_bachelor_allowed.degree_title,
            matched_university=best_bachelor_allowed.university,
            sunedu_full_name=sunedu.full_name,
        )

    fallback_deg = any_title_other_career or any_bachelor_other_career or sunedu.degrees[0]
    return EvaluationResult(
        status=ApplicationStatus.RECHAZADO,
        reason=(
            f"Especialidad registrada en SUNEDU ({fallback_deg.degree_title}) "
            "no pertenece a las carreras habilitadas para Plantel."
        ),
        name_match_score=score,
        matched_degree=fallback_deg.degree_title,
        matched_university=fallback_deg.university,
        sunedu_full_name=sunedu.full_name,
    )
