"""Pruebas de integración E2E del pipeline completo sobre Excel + SQLite + Dry-Run."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from openpyxl import Workbook, load_workbook

from laec.adapters.notifications.mailer import DryRunMailAdapter
from laec.adapters.notifications.templates import TemplateRenderer
from laec.adapters.sources.excel_adapter import ExcelLocalAdapter
from laec.adapters.storage.db import create_db_engine, create_session_factory
from laec.adapters.storage.repository import StateRepository
from laec.config import NotificationRules, RulesConfig, Settings, ValidationRules, WhatsAppGroupRule
from laec.domain.models import ApplicationStatus, SuneduDegree, SuneduRecord
from laec.services.pipeline import ValidationPipeline


class FakeSuneduVerifier:
    def __init__(self, responses: dict[str, SuneduRecord]) -> None:
        self._responses = responses
        self.calls: list[str] = []

    def verify_batch(self, items: Sequence[tuple[str, str]]) -> list[SuneduRecord]:
        out: list[SuneduRecord] = []
        for dni, _ in items:
            self.calls.append(dni)
            out.append(self._responses.get(dni, SuneduRecord(dni=dni, found=False)))
        return out


def _create_sample_excel(path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Form Responses 1"
    ws.append(
        [
            "Timestamp",
            "Nombres y apellidos",
            "Numero de WhatsApp ",
            "Correo electrónico ",
            "  Perfil principal:  ",
            "  ¿A qué comunidades deseas solicitar acceso? ",
            "Profesión ",
            "Número de DNI (lo usaremos para verificar en SUNEDU)",
            "  ¿Estás titulado y/o colegiado?  ",
        ]
    )
    # 1. Aprobado válido (con cero a la izquierda en DNI)
    ws.append(
        [
            "7/10/2026 11:39:18",
            "Leonardo Huamani Torres",
            "964640490",
            "levimax@gmail.com",
            "Profesional titulado",
            "Plantel Profesional Técnico",
            "Ingeniero civil",
            "06684572",
            "Titulado y colegiado",
        ]
    )
    # 2. Duplicado del mismo DNI/teléfono
    ws.append(
        [
            "7/12/2026 10:00:00",
            "Leonardo Huamani Torres",
            "964640490",
            "levimax@gmail.com",
            "Profesional titulado",
            "Plantel Profesional Técnico",
            "Ingeniero civil",
            "06684572",
            "Titulado y colegiado",
        ]
    )
    # 3. Extranjero -> rechazado antes de SUNEDU
    ws.append(
        [
            "7/13/2026 10:47:25",
            "Franklin Zamora",
            "+505 88285975",
            "frank@gmail.com",
            "Profesional titulado",
            "Plantel Profesional Técnico",
            "Ingeniero civil",
            "0012801850040R",
            "Titulado y colegiado",
        ]
    )
    # 4. No pide Plantel -> ignorado completamente
    ws.append(
        [
            "7/14/2026 09:00:00",
            "Empresa Proveedora SAC",
            "999111222",
            "ventas@empresa.pe",
            "Proveedor",
            "Proveedores de Materiales, Servicios y Subcontratos",
            "",
            "",
            "",
        ]
    )
    # 5. No figura en SUNEDU -> OBSERVADO
    ws.append(
        [
            "7/15/2026 10:00:00",
            "Liliana Quezada Macarlupu",
            "941450165",
            "valeria@gmail.com",
            "Profesional titulado",
            "Plantel Profesional Técnico",
            "Ingeniero civil",
            "70675003",
            "Titulado y colegiado",
        ]
    )
    wb.save(path)


def test_full_pipeline_end_to_end(tmp_path: Path) -> None:
    excel_in = tmp_path / "raw.xlsx"
    excel_out = tmp_path / "out.xlsx"
    db_path = tmp_path / "laec.db"
    outbox_dir = tmp_path / "outbox"
    _create_sample_excel(excel_in)

    settings = Settings(
        database_url=f"sqlite:///{db_path}",
        excel_path=excel_in,
        excel_output_path=excel_out,
        templates_dir=Path("config/templates"),
        wa_plantel_2_link="https://chat.whatsapp.com/TESTLINK2",
        dry_run_outbox_dir=outbox_dir,
    )
    rules = RulesConfig(
        validation=ValidationRules(
            name_match_min_score=80.0,
            accept_bachelor=False,
            accepted_degree_keywords=["titulo profesional", "ingeniero"],
            bachelor_degree_keywords=["bachiller"],
            allowed_career_keywords=["ingeniero civil", "ingenieria civil"],
            test_noise_tokens=["test"],
        ),
        whatsapp_groups=[
            WhatsAppGroupRule(
                code="plantel_2",
                display_name="Plantel 2",
                invite_link_env="LAEC_WA_PLANTEL_2_LINK",
                initial_members=400,
                max_capacity=950,
                active=True,
            )
        ],
        notifications=NotificationRules(
            send_on_approved=True,
            send_on_observed=True,
            send_on_rejected=False,
        ),
    )

    engine = create_db_engine(settings.database_url)
    repo = StateRepository(create_session_factory(engine))
    source = ExcelLocalAdapter(
        input_path=excel_in,
        raw_sheet_name="Form Responses 1",
        output_path=excel_out,
    )
    renderer = TemplateRenderer(settings.templates_dir)
    pipeline = ValidationPipeline(
        settings=settings, rules=rules, repo=repo, source=source, renderer=renderer
    )

    # 1. Sync (idempotente)
    sync_1 = pipeline.sync()
    assert sync_1["raw_rows"] == 5
    assert sync_1["plantel_rows"] == 4
    assert sync_1["newly_ingested"] == 4

    sync_2 = pipeline.sync()
    assert sync_2["newly_ingested"] == 0
    assert sync_2["already_known"] == 4

    # 2. Validate SUNEDU (solo los 2 DNIs únicos pendientes; duplicado y extranjero excluidos)
    verifier = FakeSuneduVerifier(
        {
            "06684572": SuneduRecord(
                dni="06684572",
                found=True,
                full_name="HUAMANI TORRES LEONARDO",
                degrees=[
                    SuneduDegree(
                        degree_title="TÍTULO PROFESIONAL DE INGENIERO CIVIL",
                        university="UNMSM",
                    )
                ],
            ),
            "70675003": SuneduRecord(dni="70675003", found=False),
        }
    )
    val_res = pipeline.validate_sunedu(verifier)
    assert val_res == {"queued": 2, "consulted": 2, "found": 1}
    assert sorted(verifier.calls) == ["06684572", "70675003"]

    # Re-correr validate no debe consultar nada porque ya está en caché
    assert pipeline.validate_sunedu(verifier)["queued"] == 0

    # 3. Evaluate
    eval_res = pipeline.evaluate()
    assert eval_res["evaluated"] == 2
    assert eval_res["by_status"] == {
        ApplicationStatus.APROBADO.value: 1,
        ApplicationStatus.OBSERVADO.value: 1,
    }

    # 4. Publish
    pub_res = pipeline.publish()
    assert pub_res["validacion_rows"] == 4
    assert pub_res["wa_queue_rows"] == 1
    assert excel_out.exists()

    wb_out = load_workbook(excel_out)
    assert "Validacion_Plantel" in wb_out.sheetnames
    assert "Cola_WhatsApp" in wb_out.sheetnames
    wa_ws = wb_out["Cola_WhatsApp"]
    link_cell = wa_ws["G2"].value
    assert isinstance(link_cell, str)
    assert link_cell.startswith("https://wa.me/51964640490?text=")
    assert "TESTLINK2" in link_cell
    wb_out.close()

    # 5. Notify (Dry-Run -> 1 aprobado + 1 observado = 2 archivos HTML)
    mailer = DryRunMailAdapter(outbox_dir)
    notif_dry = pipeline.notify(mailer=mailer, dry_run=True)
    assert notif_dry["processed"] == 2
    assert notif_dry["sent"] == 2
    assert len(list(outbox_dir.glob("*.html"))) == 2

    # Simular envío real -> idempotente en la segunda corrida
    notif_real_1 = pipeline.notify(mailer=mailer, dry_run=False)
    assert notif_real_1["sent"] == 2
    notif_real_2 = pipeline.notify(mailer=mailer, dry_run=False)
    assert notif_real_2["processed"] == 0

    # 6. Backup SQLite y limpieza de caché SUNEDU
    backup_file = pipeline.backup_sqlite(backups_dir=tmp_path / "backups")
    assert backup_file.exists()

    cleared, requeued = repo.clear_sunedu_cache(only_not_found=True)
    assert cleared == 1
    assert requeued == 1
    assert repo.get_sunedu_record("70675003") is None
    engine.dispose()


def test_newer_submission_with_dni_supersedes_incomplete_phone_record(tmp_path: Path) -> None:
    excel_in = tmp_path / "supersede.xlsx"
    excel_out = tmp_path / "out.xlsx"
    db_path = tmp_path / "laec.db"

    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Form Responses 1"
    ws.append(
        [
            "Timestamp",
            "Nombres y apellidos",
            "Numero de WhatsApp ",
            "Correo electrónico ",
            "  Perfil principal:  ",
            "  ¿A qué comunidades deseas solicitar acceso? ",
            "Profesión ",
            "Número de DNI (lo usaremos para verificar en SUNEDU)",
        ]
    )
    # Fila antigua sin DNI (como filas 2-54 del formulario real)
    ws.append(
        [
            "7/2/2026 12:56:52",
            "Hernán Peña Vinces",
            "937626432",
            "hernan@example.com",
            "Profesional titulado",
            "Plantel Profesional Técnico",
            "Ingeniero civil",
            "",
        ]
    )
    # Fila nueva del mismo teléfono pero ya con DNI válido
    ws.append(
        [
            "11/17/2026 8:49:53",
            "Hernán Peña Vinces",
            "937626432",
            "hernan@example.com",
            "Profesional titulado",
            "Plantel Profesional Técnico",
            "Ingeniero civil",
            "00323197",
        ]
    )
    wb.save(excel_in)

    settings = Settings(
        database_url=f"sqlite:///{db_path}",
        excel_path=excel_in,
        excel_output_path=excel_out,
    )
    engine = create_db_engine(settings.database_url)
    repo = StateRepository(create_session_factory(engine))
    source = ExcelLocalAdapter(
        input_path=excel_in,
        raw_sheet_name="Form Responses 1",
        output_path=excel_out,
    )
    pipeline = ValidationPipeline(
        settings=settings, rules=RulesConfig(), repo=repo, source=source
    )
    pipeline.sync()

    apps = repo.list_all_applications()
    assert len(apps) == 2
    assert apps[0].status == ApplicationStatus.DUPLICADO.value
    assert apps[1].status == ApplicationStatus.PENDIENTE_SUNEDU.value
    assert apps[1].dni == "00323197"
    engine.dispose()
