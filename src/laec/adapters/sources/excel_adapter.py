"""Adaptador local de Excel (.xlsx) para desarrollo, auditoría y operación offline."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

from laec.adapters.sources.header_mapper import build_header_index, row_to_raw_form
from laec.domain.models import RawFormRow

_HEADER_FILL = PatternFill(start_color="1B4332", end_color="1B4332", fill_type="solid")
_HEADER_FONT = Font(color="FFFFFF", bold=True)


def _format_excel_cell(value: object) -> object:
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return value


class ExcelLocalAdapter:
    """Lee respuestas crudas en modo solo lectura y publica resultados en un archivo de salida."""

    def __init__(
        self,
        input_path: Path,
        raw_sheet_name: str,
        output_path: Path,
        validacion_sheet_name: str = "Validacion_Plantel",
        wa_queue_sheet_name: str = "Cola_WhatsApp",
    ) -> None:
        self._input_path = input_path
        self._raw_sheet_name = raw_sheet_name
        self._output_path = output_path
        self._validacion_sheet_name = validacion_sheet_name
        self._wa_queue_sheet_name = wa_queue_sheet_name

    def read_raw_rows(self) -> list[RawFormRow]:
        if not self._input_path.exists():
            raise FileNotFoundError(f"No se encontró el archivo Excel en {self._input_path}")

        wb = load_workbook(filename=self._input_path, read_only=True, data_only=True)
        try:
            if self._raw_sheet_name not in wb.sheetnames:
                raise ValueError(
                    f"La hoja '{self._raw_sheet_name}' no existe en {self._input_path}. "
                    f"Hojas disponibles: {wb.sheetnames}"
                )
            ws = wb[self._raw_sheet_name]
            rows_iter = ws.iter_rows(values_only=True)
            try:
                raw_headers = next(rows_iter)
            except StopIteration:
                return []

            col_map = build_header_index(raw_headers)
            results: list[RawFormRow] = []
            for row_idx, raw_row in enumerate(rows_iter, start=2):
                if not any(cell is not None and str(cell).strip() for cell in raw_row):
                    continue
                formatted = [_format_excel_cell(c) for c in raw_row]
                results.append(row_to_raw_form(row_idx, formatted, col_map))
            return results
        finally:
            wb.close()

    def _load_or_create_output_wb(self) -> Workbook:
        if self._output_path.exists():
            return load_workbook(filename=self._output_path)
        wb = Workbook()
        # Se renombrará/eliminará la hoja por defecto al escribir las nuestras
        return wb

    def _write_sheet(
        self,
        sheet_name: str,
        headers: Sequence[str],
        rows: Sequence[Sequence[object]],
    ) -> None:
        self._output_path.parent.mkdir(parents=True, exist_ok=True)
        wb = self._load_or_create_output_wb()

        if sheet_name in wb.sheetnames:
            del wb[sheet_name]
        ws = wb.create_sheet(title=sheet_name)

        if "Sheet" in wb.sheetnames and len(wb.sheetnames) > 1:
            del wb["Sheet"]

        ws.append(list(headers))
        for cell in ws[1]:
            cell.fill = _HEADER_FILL
            cell.font = _HEADER_FONT
        ws.freeze_panes = "A2"

        for row in rows:
            ws.append(list(row))

        # Forzar formato texto en columnas de DNI y Teléfono para preservar ceros a la izquierda
        for col_idx, header in enumerate(headers, start=1):
            col_letter = ws.cell(row=1, column=col_idx).column_letter
            max_len = len(str(header))
            for r_idx in range(2, len(rows) + 2):
                cell = ws.cell(row=r_idx, column=col_idx)
                val_str = str(cell.value or "")
                if header.upper() in ("DNI", "TELEFONO_NORM"):
                    cell.number_format = "@"
                if header == "Link_WA_Rapido" and val_str.startswith("https://wa.me/"):
                    cell.hyperlink = val_str
                    cell.font = Font(color="0563C1", underline="single")
                max_len = max(max_len, min(len(val_str), 48))
            ws.column_dimensions[col_letter].width = max_len + 4

        wb.save(self._output_path)

    def publish_validation_sheet(
        self,
        headers: Sequence[str],
        rows: Sequence[Sequence[object]],
    ) -> None:
        self._write_sheet(self._validacion_sheet_name, headers, rows)

    def publish_wa_queue_sheet(
        self,
        headers: Sequence[str],
        rows: Sequence[Sequence[object]],
    ) -> None:
        self._write_sheet(self._wa_queue_sheet_name, headers, rows)
