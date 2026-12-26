# Runbook de Operación — Automatizador LAEC

Guía práctica para operar la validación del backlog inicial y el flujo diario de nuevos postulantes a **Plantel Profesional Técnico**.

---

## 1. Configuración inicial (una sola vez)

### A. Preparar entorno local
```powershell
uv sync --extra dev
uv run playwright install chromium
Copy-Item .env.example .env
```

### B. Elegir fuente de datos en `.env`
- **Modo pruebas / Excel descargado** (`LAEC_SOURCE_MODE=excel`):
  - Coloca el archivo descargado en `data/respuestas_laec.xlsx` (ignorado por Git).
  - Los resultados se generarán en `output/validacion_laec.xlsx` sin tocar el archivo original.
- **Modo producción / Google Sheets vivo** (`LAEC_SOURCE_MODE=gsheets`):
  1. Crea una **Service Account** gratuita en Google Cloud Console y habilita **Google Sheets API**.
  2. Descarga la clave JSON y guárdala en `credentials/service_account.json` (ignorado por Git).
  3. Comparte el Google Sheet del formulario con el correo de la Service Account (`...@...iam.gserviceaccount.com`) con permiso de **Editor**.
  4. Copia el ID del Spreadsheet en `LAEC_GSHEETS_SPREADSHEET_ID` dentro de `.env`.

### C. Configurar correos (Gmail SMTP gratuito)
1. Activa la verificación en 2 pasos en la cuenta Gmail de la comunidad.
2. Genera una **Contraseña de aplicación** (App Password) de 16 caracteres.
3. Completa `LAEC_SMTP_USER` y `LAEC_SMTP_PASSWORD` en `.env`.
4. Mantén `LAEC_MAIL_MODE=dry_run` mientras revisas las plantillas; cámbialo a `smtp` cuando estés listo para enviar correos reales.

### D. Configurar WhatsApp (riesgo 0 % de baneo)
1. En el grupo activo (**Plantel 2**), activa **Ajustes del grupo -> Aprobar nuevos miembros**.
2. Copia el enlace de invitación del grupo en `LAEC_WA_PLANTEL_2_LINK` dentro de `.env`.
3. Ajusta `initial_members` y `max_capacity` en `config/rules.yaml` para controlar cuándo el sistema empezará a asignar automáticamente a **Plantel 3**.

---

## 2. Operación del backlog inicial y operación diaria

Antes de procesar un lote grande, genera un respaldo de la base local:
```powershell
uv run laec backup
```

### Paso 1: Sincronizar respuestas nuevas
```powershell
uv run laec sync
```
Lee `Form Responses 1`, filtra quienes pidieron `Plantel`, normaliza teléfonos y DNIs (preservando ceros a la izquierda), detecta duplicados y clasifica extranjeros o registros sin DNI.

### Paso 2: Consultar DNIs pendientes en SUNEDU (HITL asistido)
```powershell
uv run laec validate --limit 30
```
- Se abrirá Chromium en el portal oficial de SUNEDU.
- Para cada postulante, el script llena automáticamente el DNI.
- Ingresa el CAPTCHA, haz clic en **Buscar** y presiona **Enter** en la consola.
- Cada DNI consultado se guarda **de inmediato** en `data/laec.db`. Puedes escribir `q` en cualquier momento y retomar después sin perder avance.

### Paso 3: Evaluar reglas de admisión
```powershell
uv run laec evaluate
```
Aplica `config/rules.yaml` sobre toda la caché SUNEDU. Si Efraín decide cambiar una carrera permitida o habilitar Bachilleres, edita `config/rules.yaml` y vuelve a ejecutar `uv run laec evaluate` (toma menos de 1 segundo y **no repite consultas a SUNEDU**).

### Paso 4: Publicar hojas operativas
```powershell
uv run laec publish
```
Actualiza las pestañas `Validacion_Plantel` y `Cola_WhatsApp` (con enlaces `wa.me` clickeables).

### Paso 5: Previsualizar y enviar correos
```powershell
# Primero revisar los HTML generados en output/outbox_preview/
uv run laec notify --dry-run

# Cuando todo esté validado (y LAEC_MAIL_MODE=smtp en .env):
uv run laec notify --send
```
El registro de notificaciones en SQLite impide reenviar el mismo correo a un postulante ya notificado.

---

## 3. Gestión de casos OBSERVADO y apelaciones

1. Listar casos observados:
   ```powershell
   uv run laec review --status OBSERVADO
   ```
2. Si un postulante envía su diploma o constancia por correo y se valida manualmente:
   ```powershell
   uv run laec decide <ID> APROBADO --reason "Apelación aprobada con constancia CIP/SUNEDU"
   ```
   *(Las decisiones manuales quedan protegidas con `manual_override=True` para no sobrescribirse en futuras corridas de `laec evaluate`.)*
3. Publicar y notificar el cambio:
   ```powershell
   uv run laec publish
   uv run laec notify --send
   ```

---

## 4. Evolución a Fase 2 (VPS Hostinger + n8n)

Cuando el VPS esté listo:
1. Instala extras de API: `uv sync --extra api`.
2. Cambia `LAEC_DATABASE_URL` a `postgresql+psycopg://usuario:clave@host:5432/laec`.
3. Expón los servicios de `laec.services.pipeline` detrás de FastAPI y conecta **n8n** para ejecutar `sync` automáticamente cada 15 minutos y alertar por Telegram/correo cuando existan nuevos DNIs pendientes de validación.
