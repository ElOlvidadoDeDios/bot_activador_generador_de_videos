"""Pruebas de normalización usando casos reales detectados en Form Responses 1."""

from __future__ import annotations

import pytest

from laec.config import RulesConfig
from laec.domain.models import ApplicationStatus, RawFormRow
from laec.domain.normalizer import (
    mask_dni,
    normalize_dni,
    normalize_email,
    normalize_form_row,
    normalize_phone_pe,
)


@pytest.mark.parametrize(
    ("raw", "expected_dni", "expected_issue"),
    [
        ("06684572", "06684572", None),
        ("00323197", "00323197", None),
        ("46763340.0", "46763340", None),
        ("CE 002855563", None, "EXTRANJERO_O_CE"),
        ("0012801850040R", None, "EXTRANJERO_O_CE"),
        ("003171520", None, "EXTRANJERO_O_CE"),
        ("958799902", None, "POSIBLE_TELEFONO_EN_DNI"),
        ("4845037", None, "DNI_LONGITUD_INVALIDA"),
        ("11111111", None, "DNI_INVALIDO"),
        ("", None, "SIN_DNI"),
        (None, None, "SIN_DNI"),
    ],
)
def test_normalize_dni(
    raw: str | None, expected_dni: str | None, expected_issue: str | None
) -> None:
    dni, issue = normalize_dni(raw)
    assert dni == expected_dni
    assert issue == expected_issue


@pytest.mark.parametrize(
    ("raw", "expected_phone", "expected_foreign", "expected_issue"),
    [
        ("963762230", "+51963762230", False, None),
        ("+51 957 267 769", "+51957267769", False, None),
        ("51947351927", "+51947351927", False, None),
        ("968118865, 930557769", "+51968118865", False, None),
        ("+5493412283879", "+5493412283879", True, "TELEFONO_EXTRANJERO"),
        ("+593967110610", "+593967110610", True, "TELEFONO_EXTRANJERO"),
        ("573012731000", "+573012731000", True, "TELEFONO_EXTRANJERO"),
        ("=13177483101*", "+13177483101", True, "TELEFONO_EXTRANJERO"),
        ("@luchomuente", None, False, "TELEFONO_INVALIDO"),
        ("97621147", None, False, "TELEFONO_INVALIDO"),
    ],
)
def test_normalize_phone_pe(
    raw: str,
    expected_phone: str | None,
    expected_foreign: bool,
    expected_issue: str | None,
) -> None:
    phone, is_foreign, issue = normalize_phone_pe(raw)
    assert phone == expected_phone
    assert is_foreign is expected_foreign
    assert issue == expected_issue


def test_normalize_email_handles_internal_spaces() -> None:
    expected = "jaime.casas.azcarate@hotmail.com"
    assert normalize_email("Jaime.Casas.azcarate @hotmail.com") == expected
    assert normalize_email("TEST") is None


def test_mask_dni() -> None:
    assert mask_dni("46763340") == "****3340"
    assert mask_dni(None) == "SIN_DNI"


def test_normalize_form_row_filters_non_plantel() -> None:
    rules = RulesConfig()
    row = RawFormRow(
        source_row=6,
        full_name_raw="Edward Parvina",
        phone_raw="994092065",
        email_raw="ing.parvina@gmail.com",
        communities_raw="Consorcios para Licitaciones, Proveedores",
    )
    assert normalize_form_row(row, rules) is None


def test_normalize_form_row_classifies_missing_dni_as_observado() -> None:
    rules = RulesConfig()
    row = RawFormRow(
        source_row=7,
        full_name_raw="Ricardo Portocarrero",
        phone_raw="979043051",
        email_raw="ricardo@example.com",
        profile_raw="Empresa contratista",
        communities_raw="Consorcios, Plantel Profesional Técnico",
        dni_raw=None,
    )
    app = normalize_form_row(row, rules)
    assert app is not None
    assert app.initial_status == ApplicationStatus.OBSERVADO
    assert app.dni is None
