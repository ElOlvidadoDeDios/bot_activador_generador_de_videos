"""Pruebas unitarias para el adaptador ApisTED (`POST /api/minedu/universitarios`)."""

from __future__ import annotations

from typing import Any

import pytest

from laec.adapters.verifiers.apisted_sunedu import (
    ApistedApiError,
    ApistedSuneduAdapter,
    parse_apisted_sunedu_response,
)
from laec.config import RulesConfig, ValidationRules
from laec.domain.models import ApplicationStatus
from laec.domain.rules_engine import evaluate_sunedu_result


class _FakeResponse:
    def __init__(self, status_code: int, payload: Any) -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = str(payload)

    def json(self) -> Any:
        return self._payload


class _FakeSession:
    def __init__(
        self,
        get_responses: list[_FakeResponse] | None = None,
        post_responses: list[_FakeResponse] | None = None,
    ) -> None:
        self._get_responses = list(get_responses or [])
        self._post_responses = list(post_responses or [])
        self.post_calls: list[dict[str, Any]] = []

    def get(self, url: str, headers: dict[str, str], timeout: int) -> _FakeResponse:
        return self._get_responses.pop(0)

    def post(
        self, url: str, headers: dict[str, str], json: dict[str, Any], timeout: int
    ) -> _FakeResponse:
        self.post_calls.append({"url": url, "json": json})
        return self._post_responses.pop(0)


def test_parse_apisted_response_and_evaluate_rules() -> None:
    payload = {
        "consultado_por": "dni",
        "criterio": "46763340",
        "nombre": "POMA OLIVAS, MILTON MARCELO",
        "numero_documento": "46763340",
        "encontrado": True,
        "total": 2,
        "registros": [
            {
                "ambito": "nacional",
                "tipo": "grado_bachiller",
                "grado_o_titulo": "BACHILLER EN INGENIERIA CIVIL",
                "universidad": "UNIVERSIDAD NACIONAL",
                "carrera": "INGENIERIA CIVIL",
                "fecha_diploma": "10/05/2018",
            },
            {
                "ambito": "nacional",
                "tipo": "titulo_profesional",
                "grado_o_titulo": "INGENIERO CIVIL",
                "universidad": "UNIVERSIDAD NACIONAL",
                "carrera": "INGENIERIA CIVIL",
                "fecha_diploma": "20/09/2019",
            },
        ],
    }
    rec = parse_apisted_sunedu_response("46763340", payload)
    assert rec.found is True
    assert rec.full_name == "POMA OLIVAS, MILTON MARCELO"
    assert len(rec.degrees) == 2

    rules = RulesConfig(
        validation=ValidationRules(
            name_match_min_score=80.0,
            accept_bachelor=False,
            accepted_degree_keywords=["titulo profesional", "ingeniero"],
            bachelor_degree_keywords=["bachiller"],
            allowed_career_keywords=["ingeniero civil", "ingenieria civil"],
        )
    )
    eval_res = evaluate_sunedu_result("Milton Marcelo Poma Olivas", rec, rules)
    assert eval_res.status == ApplicationStatus.APROBADO
    assert eval_res.name_match_score == 100.0


def test_parse_apisted_not_found() -> None:
    rec = parse_apisted_sunedu_response(
        "70000001", {"encontrado": False, "nombre": None, "registros": []}
    )
    assert rec.found is False
    assert rec.degrees == []


def test_apisted_check_connection_ok() -> None:
    sess = _FakeSession(get_responses=[_FakeResponse(200, [{"codigo": "01", "nombre": "Piura"}])])
    adapter = ApistedSuneduAdapter(token="at_dummy", session=sess)  # type: ignore[arg-type]
    ok, code, detail = adapter.check_connection()
    assert ok is True
    assert code == 200
    assert "OK" in detail


def test_apisted_fatal_403_halts_batch_without_caching_false_negative() -> None:
    sess = _FakeSession(
        post_responses=[
            _FakeResponse(403, {"message": "Este endpoint requiere plan Esencial."}),
        ]
    )
    saved: list[Any] = []
    adapter = ApistedSuneduAdapter(
        token="at_dummy",
        delay_seconds=0.0,
        on_record=saved.append,
        session=sess,  # type: ignore[arg-type]
    )
    results = adapter.verify_batch([("46763340", "Milton"), ("10870312", "Roger")])
    assert results == []
    assert saved == []
    assert len(sess.post_calls) == 1


def test_apisted_retries_on_503_and_succeeds() -> None:
    sess = _FakeSession(
        post_responses=[
            _FakeResponse(503, {"message": "Portal no disponible"}),
            _FakeResponse(
                200,
                {
                    "encontrado": True,
                    "nombre": "LAZARO VIVAS, ROGER YOSELIN",
                    "registros": [
                        {
                            "tipo": "titulo_profesional",
                            "grado_o_titulo": "INGENIERO CIVIL",
                            "universidad": "UNI",
                            "carrera": "INGENIERIA CIVIL",
                            "fecha_diploma": "01/01/2015",
                        }
                    ],
                },
            ),
        ]
    )
    adapter = ApistedSuneduAdapter(
        token="at_dummy",
        delay_seconds=0.0,
        max_retries=1,
        session=sess,  # type: ignore[arg-type]
    )
    rec = adapter.query_dni("10870312")
    assert rec.found is True
    assert len(sess.post_calls) == 2


def test_apisted_requires_token() -> None:
    with pytest.raises(ValueError, match="LAEC_APISTED_TOKEN"):
        ApistedSuneduAdapter(token="")


def test_apisted_402_raises_fatal() -> None:
    sess = _FakeSession(post_responses=[_FakeResponse(402, {"message": "Sin créditos"})])
    adapter = ApistedSuneduAdapter(token="at_dummy", session=sess)  # type: ignore[arg-type]
    with pytest.raises(ApistedApiError) as exc_info:
        adapter.query_dni("46763340")
    assert exc_info.value.fatal is True
    assert exc_info.value.status_code == 402
