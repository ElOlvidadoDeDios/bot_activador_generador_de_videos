"""Pruebas del motor de reglas declarativo y fuzzy matching."""

from __future__ import annotations

from laec.config import RulesConfig, ValidationRules
from laec.domain.models import ApplicationStatus, SuneduDegree, SuneduRecord
from laec.domain.rules_engine import compute_name_similarity, evaluate_sunedu_result


def _default_rules(accept_bachelor: bool = False) -> RulesConfig:
    return RulesConfig(
        validation=ValidationRules(
            name_match_min_score=80.0,
            name_match_review_score=60.0,
            accept_bachelor=accept_bachelor,
            accepted_degree_keywords=["titulo profesional", "ingeniero", "ingeniera"],
            bachelor_degree_keywords=["bachiller"],
            allowed_career_keywords=[
                "ingenieria civil",
                "ingeniero civil",
                "ingenieria ambiental",
                "ingeniero ambiental",
                "ingenieria sanitaria",
                "ingeniero sanitario",
            ],
        )
    )


def test_name_similarity_handles_order_and_accents() -> None:
    score = compute_name_similarity("Carlos Augusto Franco Niño", "FRANCO NIÑO CARLOS AUGUSTO")
    assert score == 100.0

    score_short = compute_name_similarity("Carlos Franco", "FRANCO NIÑO CARLOS AUGUSTO")
    assert score_short == 100.0


def test_approved_when_title_and_allowed_career_present() -> None:
    rules = _default_rules(accept_bachelor=False)
    sunedu = SuneduRecord(
        dni="72732220",
        found=True,
        full_name="FRANCO NIÑO CARLOS AUGUSTO",
        degrees=[
            SuneduDegree(
                degree_title="BACHILLER EN INGENIERÍA CIVIL",
                university="UNIVERSIDAD NACIONAL",
            ),
            SuneduDegree(
                degree_title="TÍTULO PROFESIONAL DE INGENIERO CIVIL",
                university="UNIVERSIDAD NACIONAL",
            ),
        ],
    )
    res = evaluate_sunedu_result("Carlos augusto franco niño", sunedu, rules)
    assert res.status == ApplicationStatus.APROBADO
    assert res.matched_degree == "TÍTULO PROFESIONAL DE INGENIERO CIVIL"
    assert res.name_match_score >= 95.0


def test_bachelor_only_rejected_by_default_and_approved_when_enabled() -> None:
    sunedu = SuneduRecord(
        dni="73348866",
        found=True,
        full_name="ZAPATA ZARPAN CESAR AUGUSTO",
        degrees=[
            SuneduDegree(
                degree_title="BACHILLER EN INGENIERIA CIVIL",
                university="UNPRG",
            )
        ],
    )
    res_strict = evaluate_sunedu_result(
        "César Augusto Zapata Zarpán", sunedu, _default_rules(accept_bachelor=False)
    )
    assert res_strict.status == ApplicationStatus.RECHAZADO

    res_relaxed = evaluate_sunedu_result(
        "César Augusto Zapata Zarpán", sunedu, _default_rules(accept_bachelor=True)
    )
    assert res_relaxed.status == ApplicationStatus.APROBADO


def test_disallowed_career_rejected() -> None:
    sunedu = SuneduRecord(
        dni="41408908",
        found=True,
        full_name="ALAY ALE ANGEL ELISEO",
        degrees=[
            SuneduDegree(
                degree_title="TÍTULO PROFESIONAL DE CONTADOR PÚBLICO",
                university="UNJBG",
            )
        ],
    )
    res = evaluate_sunedu_result("Angel Eliseo Alay Ale", sunedu, _default_rules())
    assert res.status == ApplicationStatus.RECHAZADO


def test_single_word_form_name_goes_to_observado() -> None:
    sunedu = SuneduRecord(
        dni="41188331",
        found=True,
        full_name="BARRAGAN TAMBINI EDUARDO",
        degrees=[
            SuneduDegree(
                degree_title="TÍTULO PROFESIONAL DE INGENIERO CIVIL",
                university="UNI",
            )
        ],
    )
    res = evaluate_sunedu_result("Eduardo", sunedu, _default_rules())
    assert res.status == ApplicationStatus.OBSERVADO


def test_not_found_in_sunedu_goes_to_observado_for_appeal() -> None:
    sunedu = SuneduRecord(dni="70675003", found=False, full_name=None, degrees=[])
    res = evaluate_sunedu_result("Liliana Quezada", sunedu, _default_rules())
    assert res.status == ApplicationStatus.OBSERVADO
