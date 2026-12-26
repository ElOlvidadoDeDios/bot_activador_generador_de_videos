"""Adaptador de Google Sheets vía Service Account gratuita (gspread)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import gspread
from google.oauth2.service_account import Credentials

from laec.adapters.sources.header_mapper import build_header_index, row_to_raw_form
from laec.domain.models import RawFormRow

_SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]


class GoogleSheetsAdapter:
    """Lee `Form Responses 1` en modo solo lectura y escribe en pestañas operativas dedicadas."""

    def __init__(
        self,
        credentials_path: Path,
        spreadsheet_id: str,
        raw_worksheet_name: str = "Form Responses 1",
        validacion_worksheet_name: str = "Validacion_Plantel",
        wa_queue_worksheet_name: str = "Cola_WhatsApp",
    ) -> None:
        if not spreadsheet_id.strip():
            raise ValueError(
                "LAEC_GSHEETS_SPREADSHEET_ID no está configurado en `.env`."
            )
        if not credentials_path.exists():
            raise FileNotFoundError(
                f"No se encontró el archivo de Service Account en {credentials_path}."
            )
        self._credentials_path = credentials_path
        self._spreadsheet_id = spreadsheet_id.strip()
        self._raw_worksheet_name = raw_worksheet_name
        self._validacion_worksheet_name = validacion_worksheet_name
        self._wa_queue_worksheet_name = wa_queue_worksheet_name
        self._spreadsheet: gspread.Spreadsheet | None = None

    def _get_spreadsheet(self) -> gspread.Spreadsheet:
        if self._spreadsheet is None:
            creds = Credentials.from_service_account_file(
                str(self._credentials_path), scopes=_SCOPES
            )
            client = gspread.authorize(creds)
            self._spreadsheet = client.open_by_key(self._spreadsheet_id)
        return self._spreadsheet

    def read_raw_rows(self) -> list[RawFormRow]:
        sh = self._get_spreadsheet()
        ws = sh.worksheet(self._raw_worksheet_name)
        all_values = ws.get_all_values()
        if not all_values:
            return []

        col_map = build_header_index(all_values[0])
        results: list[RawFormRow] = []
        for row_idx, raw_row in enumerate(all_values[1:], start=2):
            if not any(cell.strip() for cell in raw_row):
                continue
            results.append(row_to_raw_form(row_idx, raw_row, col_map))
        return results

    def _replace_worksheet_data(
        self,
        worksheet_name: str,
        headers: Sequence[str],
        rows: Sequence[Sequence[object]],
    ) -> None:
        sh = self._get_spreadsheet()
        try:
            ws = sh.worksheet(worksheet_name)
        except gspread.WorksheetNotFound:
            ws = sh.add_worksheet(
                title=worksheet_name,
                rows=max(len(rows) + 50, 100),
                cols=max(len(headers), 10),
            )

        ws.clear()
        payload = [list(headers)] + [
            ["" if val is None else str(val) for val in row] for row in rows
        ]
        ws.update(range_name="A1", values=payload, value_input_option="USER_ENTERED")
        ws.freeze(rows=1)

    def publish_validation_sheet(
        self,
        headers: Sequence[str],
        rows: Sequence[Sequence[object]],
    ) -> None:
        self._replace_worksheet_data(self._validacion_worksheet_name, headers, rows)

    def publish_wa_queue_sheet(
        self,
        headers: Sequence[str],
        rows: Sequence[Sequence[object]],
    ) -> None:
        self._replace_worksheet_data(self._wa_queue_worksheet_name, headers, rows)
