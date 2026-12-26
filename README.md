# Automatizador LAEC — Validación Plantel Profesional Técnico

Sistema modular en Python para automatizar la validación de postulantes de la comunidad **Plantel Profesional Técnico (LAEC)** contra el Registro Nacional de Grados y Títulos de **SUNEDU**, diseñado para operar con **costo S/ 0 en Fase 1** y escalar fácilmente a un **VPS (Docker + FastAPI + PostgreSQL + n8n)** en Fase 2.

## Arquitectura

- **Ingesta inmutable**: lee `Form Responses 1` (Excel local o Google Sheets vía Service Account) en modo solo lectura; nunca sobrescribe datos crudos.
- **Normalización y deduplicación**: limpia DNI preservando ceros a la izquierda, normaliza WhatsApp a `+519XXXXXXXX`, filtra registros de prueba y detecta duplicados y postulantes extranjeros.
- **Persistencia + Caché SUNEDU**: SQLite con modo WAL (`data/laec.db`), listo para migrar a PostgreSQL cambiando solo `LAEC_DATABASE_URL`. Evita re-consultar DNIs ya verificados y previene correos duplicados.
- **SUNEDU Human-in-the-Loop (HITL)**: Playwright abre el portal oficial en navegador visible, precarga el DNI y captura automáticamente la tabla tras resolver el CAPTCHA manualmente (~2 segundos por DNI, 0 % riesgo de bloqueo).
- **Motor de reglas declarativo (`config/rules.yaml`)**: permite ajustar carreras permitidas, aceptación de Bachiller, umbral de similitud de nombres y capacidad de grupos sin modificar código ni repetir consultas a SUNEDU.
- **WhatsApp seguro (riesgo 0 % de baneo)**: genera las pestañas `Validacion_Plantel` y `Cola_WhatsApp` con enlaces `wa.me` precargados y correos automáticos con enlace privado de ingreso (usando **Aprobar nuevos miembros** en el grupo).

## Cómo correr en otra PC (paso a paso)

Solo necesitas **Python 3.12+** (o `uv`) y tu archivo `.env` copiado desde tu PC principal:

### Opción A — Con `uv` (Recomendada, más rápida)
```powershell
git clone https://github.com/ElOlvidadoDeDios/bot_activador_generador_de_videos.git
cd bot_activador_generador_de_videos

# 1. Instalar dependencias exactas (incluye FFmpeg empaquetado vía imageio-ffmpeg)
uv sync --extra dev

# 2. Copiar tu .env (o crear uno nuevo desde la plantilla)
Copy-Item .env.example .env

# 3. Verificar que todo funciona en la nueva PC
uv run pytest
```

### Opción B — Con `pip` estándar (sin `uv`)
```powershell
git clone https://github.com/ElOlvidadoDeDios/bot_activador_generador_de_videos.git
cd bot_activador_generador_de_videos

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -e .

Copy-Item .env.example .env
laec --help
```

*(Opcional: solo si usarás el modo navegador Playwright `--mode hitl` para SUNEDU, ejecuta una sola vez `uv run playwright install chromium`.)*

> **Seguridad:** `.env`, `credentials/`, `data/`, `logs/` y `output/` están en `.gitignore` para proteger tus API keys y los datos personales (DNIs/correos) de la comunidad. Al cambiar de PC, copia únicamente tu `.env` (y `data/laec.db` si deseas conservar el historial/caché) por un medio privado.

## Flujo diario de comandos (`laec`)

```powershell
uv run laec check-api             # 0. Verifica tu token de ApisTED (sin gastar créditos SUNEDU)
uv run laec sync                  # 1. Importa nuevas respuestas, limpia y deduplica
uv run laec validate --limit 25   # 2. Consulta DNIs pendientes vía ApisTED (100 % automático)
uv run laec evaluate              # 3. Aplica config/rules.yaml sobre la caché SUNEDU
uv run laec publish               # 4. Publica Validacion_Plantel y Cola_WhatsApp
uv run laec notify --dry-run      # 5. Previsualiza correos HTML antes de enviar
uv run laec notify --send         # 6. Envía correos reales (requiere LAEC_MAIL_MODE=smtp)
uv run laec stats                 # Dashboard de estado y cupos de grupos
```

## Módulo de Contenido Diario (`laec content` — TikTok + WhatsApp)

Genera videos verticales `1080×1920` (9:16) de 40–55 s sobre actualidad de ingeniería civil con voz femenina peruana (`es-PE-CamilaNeural`), subtítulos sincronizados, clips HD (Pexels) o tarjetas LAEC, publicación vía TikTok API v2 y activación de la comunidad de WhatsApp:

```powershell
uv run laec content discover            # Explora noticias y tendencias nuevas de Ing. Civil
uv run laec content run-daily           # Flujo completo: Radar -> Guion -> MP4 -> TikTok -> WA
uv run laec content generate --topic "Norma E.030 en edificaciones"
uv run laec content publish-tiktok      # Sube el último video a TikTok (local / inbox / direct)
uv run laec content activate-wa         # Genera o envía el mensaje de debate + encuesta WA
uv run laec content list                # Historial de videos generados

# Programar ejecución automática diaria en Windows (ej. 08:00 AM):
.\scripts\install_daily_task.ps1 -Hora "08:00"
```

Consulta la guía operativa completa en [docs/runbook_operacion.md](docs/runbook_operacion.md).
