"""Verificador SUNEDU en modo Human-in-the-Loop (HITL) asistido con Playwright.

Diseño ético y estable:
- Nunca automatiza ni elude el CAPTCHA de SUNEDU.
- Abre el portal oficial en Chromium visible, precarga el DNI (incluso dentro de iframes)
  para que el operador ingrese el CAPTCHA en ~2 segundos.
- Tras la búsqueda, inspecciona todos los frames/pestañas buscando la tabla de resultados
  y evita guardar falsos negativos sin confirmación del operador.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from laec.domain.models import SuneduDegree, SuneduRecord
from laec.domain.normalizer import mask_dni, normalize_text

logger = logging.getLogger("laec.sunedu")

_NO_RESULTS_MARKERS = (
    "no se encontraron resultados",
    "no se encontro informacion",
    "no existen registros",
    "sin resultados",
    "no cuenta con grados",
)


def parse_sunedu_table_rows(
    dni: str,
    table_rows: Sequence[Sequence[str]],
    page_text: str = "",
) -> SuneduRecord:
    """Parsea las filas extraídas de la tabla de resultados de SUNEDU.

    Estructura habitual de columnas en SUNEDU en Línea:
    [0] Graduado (Apellidos y Nombres) | [1] Grado o Título | [2] Institución | [3] Fecha (opcional)
    """
    cleaned_rows = [
        [re.sub(r"\s+", " ", str(cell)).strip() for cell in row]
        for row in table_rows
        if any(str(cell).strip() for cell in row)
    ]

    valid_rows: list[list[str]] = []
    for row in cleaned_rows:
        joined_norm = normalize_text(" ".join(row)).lower()
        if any(marker in joined_norm for marker in _NO_RESULTS_MARKERS):
            continue
        # Ignorar filas que sean solo encabezados repetidos
        if len(row) >= 2 and normalize_text(row[0]) in ("GRADUADO", "APELLIDOS Y NOMBRES", "NRO"):
            continue
        if len(row) >= 2 and row[0] and row[1]:
            valid_rows.append(row)

    if not valid_rows:
        norm_page = normalize_text(page_text).lower()
        explicit_empty = any(marker in norm_page for marker in _NO_RESULTS_MARKERS)
        note = (
            "Portal indicó sin resultados."
            if explicit_empty
            else "No se detectaron filas de grados en pantalla."
        )
        return SuneduRecord(
            dni=dni,
            found=False,
            full_name=None,
            degrees=[],
            fetched_at=datetime.now(UTC),
            note=note,
        )

    # Si la primera columna es un índice numérico ("1", "2"), desplazar columnas
    offset = 1 if (len(valid_rows[0]) >= 3 and valid_rows[0][0].isdigit()) else 0

    first_graduado = valid_rows[0][offset]
    first_graduado = re.sub(r"\bDNI\b[:\s\-]*\d+", "", first_graduado, flags=re.IGNORECASE).strip()

    degrees: list[SuneduDegree] = []
    for row in valid_rows:
        if len(row) <= offset + 1:
            continue
        degree_title = row[offset + 1]
        university = row[offset + 2] if len(row) > offset + 2 else ""
        diploma_date = row[offset + 3] if len(row) > offset + 3 else ""
        if degree_title:
            degrees.append(
                SuneduDegree(
                    degree_title=degree_title,
                    university=university,
                    diploma_date=diploma_date,
                )
            )

    return SuneduRecord(
        dni=dni,
        found=bool(first_graduado and degrees),
        full_name=first_graduado or None,
        degrees=degrees,
        fetched_at=datetime.now(UTC),
    )


class SuneduPlaywrightHITLAdapter:
    """Ejecuta una sesión asistida en navegador visible contra SUNEDU en Línea."""

    def __init__(
        self,
        sunedu_url: str,
        delay_seconds: float = 1.5,
        on_record: Callable[[SuneduRecord], None] | None = None,
        debug_dom: bool = False,
        debug_output_path: Path = Path("logs/sunedu_dom_debug.json"),
    ) -> None:
        self._sunedu_url = sunedu_url
        self._delay_seconds = max(0.0, delay_seconds)
        self._on_record = on_record
        self._debug_dom = debug_dom
        self._debug_output_path = debug_output_path

    def verify_batch(self, items: Sequence[tuple[str, str]]) -> list[SuneduRecord]:
        if not items:
            return []

        from playwright.sync_api import sync_playwright

        records: list[SuneduRecord] = []

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=False)
            context = browser.new_context(viewport={"width": 1280, "height": 860})
            page = context.new_page()

            logger.info("Abriendo portal oficial de SUNEDU: %s", self._sunedu_url)
            page.goto(self._sunedu_url, wait_until="domcontentloaded", timeout=60_000)
            self._wait_for_sunedu_form(context, timeout_seconds=15.0)

            total = len(items)
            for idx, (dni, ref_name) in enumerate(items, start=1):
                logger.info("Preparando consulta %d/%d para DNI %s", idx, total, mask_dni(dni))
                prefilled = self._prefill_dni_across_frames(context, dni)

                print("\n" + "=" * 72)
                print(f"[{idx}/{total}] Postulante: {ref_name} | DNI: {dni}")
                if not prefilled:
                    print("  (Nota: no se detectó automáticamente la caja DNI; ingrésalo a mano.)")
                print(
                    "  1) Ingresa el CAPTCHA en el navegador y haz clic en 'Buscar'.\n"
                    "  2) Cuando cargue el resultado en SUNEDU, presiona [Enter] aquí.\n"
                    "     (r=recargar, d=guardar diagnóstico DOM, s=saltar, q=salir)"
                )

                while True:
                    cmd = input("  Acción [Enter/r/d/s/q]: ").strip().lower()
                    if cmd == "q":
                        print(
                            "Sesión HITL finalizada por el operador. "
                            "Lo consultado ya quedó guardado."
                        )
                        browser.close()
                        return records
                    if cmd == "s":
                        print("  -> Saltado (permanecerá pendiente para la próxima sesión).")
                        record = None
                        break
                    if cmd == "r":
                        try:
                            page.reload(wait_until="domcontentloaded", timeout=60_000)
                        except Exception as exc:
                            logger.warning("Aviso al recargar página: %s", exc)
                        self._wait_for_sunedu_form(context, timeout_seconds=15.0)
                        self._prefill_dni_across_frames(context, dni)
                        print("  -> Página recargada. Completa la verificación y presiona [Enter].")
                        continue
                    if cmd == "d":
                        dump_path = self._dump_dom_diagnostics(context)
                        print(f"  -> Diagnóstico DOM guardado en: {dump_path}")
                        continue

                    table_rows, page_text = self._extract_results_across_frames(context)
                    if self._debug_dom:
                        self._dump_dom_diagnostics(context)

                    record = parse_sunedu_table_rows(
                        dni=dni, table_rows=table_rows, page_text=page_text
                    )

                    if record.found:
                        print(
                            f"  -> Capturado: {record.full_name} | "
                            f"{len(record.degrees)} grado(s): "
                            f"{', '.join(d.degree_title for d in record.degrees[:2])}"
                        )
                        break

                    if record.note == "Portal indicó sin resultados.":
                        print(f"  -> Confirmado sin registros en SUNEDU ({record.note})")
                        break

                    # Caso sospechoso: ni tabla ni mensaje explícito "sin resultados"
                    print(
                        "  [!] No se detectó tabla de grados ni mensaje 'No se encontraron "
                        "resultados'."
                    )
                    confirm = (
                        input(
                            "  ¿Confirmar? [Enter=reintentar lectura | n=guardar NO ENCONTRADO | "
                            "d=guardar diagnóstico DOM | s=saltar]: "
                        )
                        .strip()
                        .lower()
                    )
                    if confirm == "n":
                        break
                    if confirm == "d":
                        dump_path = self._dump_dom_diagnostics(context)
                        print(f"  -> Diagnóstico DOM guardado en: {dump_path}")
                        continue
                    if confirm == "s":
                        record = None
                        break
                    # Enter => reintenta lectura de pantalla sin perder el turno

                if record is not None:
                    records.append(record)
                    if self._on_record is not None:
                        self._on_record(record)

                if idx < total and self._delay_seconds > 0:
                    time.sleep(self._delay_seconds)

            browser.close()

        return records

    def _iter_sunedu_frames(self, context):  # type: ignore[no-untyped-def]
        """Itera solo sobre frames del dominio SUNEDU (nunca sobre iframes de terceros)."""
        for pg in context.pages:
            for frame in pg.frames:
                url = (frame.url or "").lower()
                if "sunedu.gob.pe" in url or url in ("", "about:blank"):
                    yield frame

    def _wait_for_sunedu_form(self, context, timeout_seconds: float = 15.0) -> bool:  # type: ignore[no-untyped-def]
        """Espera a que el iframe interno de SUNEDU (constanciasweb) renderice `input#DNI`."""
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            for frame in self._iter_sunedu_frames(context):
                try:
                    dni_loc = frame.locator(
                        "input#DNI, input#doc, input[placeholder*='Documento' i]"
                    ).first
                    if dni_loc.is_visible(timeout=300):
                        return True
                except Exception:
                    continue
            time.sleep(0.4)
        return False

    def _prefill_dni_across_frames(self, context, dni: str) -> bool:  # type: ignore[no-untyped-def]
        """Intenta llenar automáticamente el campo DNI buscando en los frames de SUNEDU."""
        selectors = [
            "input#DNI",
            "input#doc",
            "input[name='doc']",
            "input#nroDoc",
            "input[name='nroDoc']",
            "input[placeholder*='Documento de Identidad' i]",
            "input[id*='dni' i]",
            "input[name*='dni' i]",
            "input[id*='doc' i]",
            "input[placeholder*='DNI' i]",
            "input[placeholder*='documento' i]",
            "input[maxlength='8']",
        ]
        for frame in self._iter_sunedu_frames(context):
            for sel in selectors:
                locator = frame.locator(sel).first
                try:
                    if locator.is_visible(timeout=500):
                        locator.click()
                        locator.fill("")
                        locator.fill(dni)
                        return True
                except Exception:
                    continue
        return False

    def _extract_results_across_frames(
        self, context
    ) -> tuple[list[list[str]], str]:  # type: ignore[no-untyped-def]
        """Extrae filas de resultados y texto visible recorriendo solo los frames de SUNEDU."""
        rows_data: list[list[str]] = []
        text_chunks: list[str] = []

        for frame in self._iter_sunedu_frames(context):
            try:
                body_text = frame.locator("body").inner_text(timeout=1500)
                if body_text:
                    text_chunks.append(body_text)
            except Exception:
                pass

            # 1) Tablas HTML estándar (tbody tr o tr con td)
            for row_selector in ("table tbody tr", "table tr"):
                try:
                    trs = frame.locator(row_selector)
                    count = trs.count()
                    if count == 0:
                        continue
                    extracted_here: list[list[str]] = []
                    for i in range(count):
                        tr = trs.nth(i)
                        if not tr.is_visible():
                            continue
                        tds = tr.locator("td")
                        td_count = tds.count()
                        if td_count < 2:
                            continue
                        cells = [tds.nth(j).inner_text().strip() for j in range(td_count)]
                        extracted_here.append(cells)
                    if extracted_here:
                        rows_data.extend(extracted_here)
                        break
                except Exception as exc:
                    logger.debug(
                        "Error leyendo %s en frame %s: %s",
                        row_selector,
                        frame.url,
                        exc,
                    )

            # 2) Fallback para grids ARIA (Angular Material / PrimeNG / etc.)
            if not rows_data:
                try:
                    aria_rows = frame.locator("[role='row']")
                    for i in range(aria_rows.count()):
                        row_el = aria_rows.nth(i)
                        if not row_el.is_visible():
                            continue
                        cells_loc = row_el.locator("[role='cell'], [role='gridcell']")
                        c_count = cells_loc.count()
                        if c_count >= 2:
                            rows_data.append(
                                [cells_loc.nth(j).inner_text().strip() for j in range(c_count)]
                            )
                except Exception:
                    pass

        return rows_data, "\n".join(text_chunks)

    def _dump_dom_diagnostics(self, context) -> Path:  # type: ignore[no-untyped-def]
        """Guarda estructura resumida de frames SUNEDU (inputs, tablas, botones; sin PII)."""
        diag: dict[str, object] = {"pages": []}
        pages_list: list[dict[str, object]] = []

        for p_idx, pg in enumerate(context.pages):
            frames_info: list[dict[str, object]] = []
            for frame in pg.frames:
                if "sunedu.gob.pe" not in (frame.url or "").lower():
                    continue
                info: dict[str, object] = {
                    "url": frame.url,
                    "inputs": [],
                    "tables": [],
                    "aria_row_count": 0,
                    "card_count": 0,
                }
                try:
                    inputs = frame.locator("input")
                    in_list: list[dict[str, str]] = []
                    for i in range(min(inputs.count(), 20)):
                        el = inputs.nth(i)
                        in_list.append(
                            {
                                "id": el.get_attribute("id") or "",
                                "name": el.get_attribute("name") or "",
                                "type": el.get_attribute("type") or "",
                                "placeholder": el.get_attribute("placeholder") or "",
                                "visible": str(el.is_visible()),
                            }
                        )
                    info["inputs"] = in_list
                except Exception:
                    pass

                try:
                    tables = frame.locator("table")
                    tb_list: list[dict[str, object]] = []
                    for t in range(min(tables.count(), 10)):
                        tbl = tables.nth(t)
                        ths = tbl.locator("th")
                        headers = [ths.nth(h).inner_text().strip() for h in range(ths.count())]
                        tb_list.append(
                            {
                                "id": tbl.get_attribute("id") or "",
                                "class": tbl.get_attribute("class") or "",
                                "visible": tbl.is_visible(),
                                "headers": headers,
                                "tbody_tr_count": tbl.locator("tbody tr").count(),
                                "all_tr_count": tbl.locator("tr").count(),
                            }
                        )
                    info["tables"] = tb_list
                    info["aria_row_count"] = frame.locator("[role='row']").count()
                    info["card_count"] = frame.locator(".card, mat-card, .p-card").count()
                except Exception:
                    pass

                frames_info.append(info)
            pages_list.append({"page_index": p_idx, "url": pg.url, "frames": frames_info})

        diag["pages"] = pages_list
        self._debug_output_path.parent.mkdir(parents=True, exist_ok=True)
        self._debug_output_path.write_text(
            json.dumps(diag, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        return self._debug_output_path
