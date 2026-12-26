"""Pruebas del parser de filas de la tabla de resultados de SUNEDU."""

from __future__ import annotations

from laec.adapters.verifiers.sunedu_hitl import parse_sunedu_table_rows


def test_parse_valid_sunedu_table_rows() -> None:
    rows = [
        [
            "FRANCO NIÑO CARLOS AUGUSTO\nDNI: 72732220",
            "TÍTULO PROFESIONAL DE INGENIERO CIVIL",
            "UNIVERSIDAD NACIONAL DE INGENIERIA",
            "15/06/2023",
        ],
        [
            "FRANCO NIÑO CARLOS AUGUSTO",
            "BACHILLER EN INGENIERÍA CIVIL",
            "UNIVERSIDAD NACIONAL DE INGENIERIA",
            "10/12/2021",
        ],
    ]
    rec = parse_sunedu_table_rows("72732220", rows)
    assert rec.found is True
    assert rec.full_name == "FRANCO NIÑO CARLOS AUGUSTO"
    assert len(rec.degrees) == 2
    assert rec.degrees[0].degree_title == "TÍTULO PROFESIONAL DE INGENIERO CIVIL"


def test_parse_no_results_message() -> None:
    rows = [["No se encontraron resultados para la búsqueda."]]
    rec = parse_sunedu_table_rows("70000001", rows, page_text="No se encontraron resultados")
    assert rec.found is False
    assert rec.full_name is None
    assert rec.degrees == []
    assert rec.note == "Portal indicó sin resultados."


def test_parse_indexed_sunedu_table_rows() -> None:
    rows = [
        ["1", "POMA OLIVAS MILTON MARCELO", "INGENIERO CIVIL", "UNI", "2022"],
    ]
    rec = parse_sunedu_table_rows("46763340", rows)
    assert rec.found is True
    assert rec.full_name == "POMA OLIVAS MILTON MARCELO"
    assert rec.degrees[0].degree_title == "INGENIERO CIVIL"
    assert rec.degrees[0].university == "UNI"
