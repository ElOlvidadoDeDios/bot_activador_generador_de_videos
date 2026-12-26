<#
.SYNOPSIS
    Registra una tarea diaria en el Programador de Tareas de Windows para ejecutar
    `laec content run-daily` automáticamente cada mañana.

.EXAMPLE
    .\scripts\install_daily_task.ps1 -Hora "08:00"
#>
param(
    [string]$Hora = "08:00",
    [string]$TaskName = "LAEC_Contenido_Diario_TikTok_WA"
)

$ProjectDir = (Resolve-Path "$PSScriptRoot\..").Path
$PythonExe = Join-Path $ProjectDir ".venv\Scripts\python.exe"

if (-not (Test-Path $PythonExe)) {
    Write-Error "No se encontró el entorno virtual en $PythonExe. Ejecuta primero `uv sync`."
    exit 1
}

$Action = New-ScheduledTaskAction `
    -Execute $PythonExe `
    -Argument "-m laec.cli content run-daily" `
    -WorkingDirectory $ProjectDir

$Trigger = New-ScheduledTaskTrigger -Daily -At $Hora
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Description "Generación diaria de video TikTok (Ingeniería Civil) y activación comunidad WhatsApp LAEC." `
    -Force

Write-Host "Tarea programada '$TaskName' registrada correctamente para ejecutarse diario a las $Hora." -ForegroundColor Green
