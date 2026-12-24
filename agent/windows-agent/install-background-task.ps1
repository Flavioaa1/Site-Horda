#Requires -Version 5.1
<#
.SYNOPSIS
  Instala (ou remove) a tarefa agendada silenciosa do Site Horda Windows Agent.
.DESCRIPTION
  Configura o windows-agent para rodar em segundo plano via pythonw.exe, sem janela
  de terminal e sem depender do Antigravity ou de outro aplicativo aberto.
  Inicia automaticamente no logon do usuario atual (sem exigir privilegios de Admin).
#>
[CmdletBinding()]
param(
  [switch]$Uninstall,
  [string]$TaskName = "SiteHordaWindowsAgent"
)

$ErrorActionPreference = "Stop"

if ($Uninstall) {
  $Existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
  if ($Existing) {
    try {
      Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    } catch {
      # Ignora erro se a tarefa ja estiver parada
    }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Tarefa agendada '$TaskName' parada e removida com sucesso."
  } else {
    Write-Host "Tarefa agendada '$TaskName' nao encontrada."
  }
  exit 0
}

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RunnerScript = Join-Path $ScriptDir "run_background.py"
$EnvFile = Join-Path $ScriptDir ".env"
$PythonwExe = "D:\Android\Cache\venvs\horda-windows-agent\Scripts\pythonw.exe"

foreach ($RequiredPath in @($EnvFile, $RunnerScript, $PythonwExe)) {
  if (-not (Test-Path $RequiredPath)) {
    Write-Error "Arquivo obrigatorio nao encontrado: '$RequiredPath'."
    exit 1
  }
}

$Action = New-ScheduledTaskAction `
  -Execute $PythonwExe `
  -Argument "`"$RunnerScript`"" `
  -WorkingDirectory $ScriptDir

$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$Trigger.Delay = "PT15S"

$Principal = New-ScheduledTaskPrincipal `
  -UserId $env:USERNAME `
  -LogonType Interactive `
  -RunLevel Limited

$Settings = New-ScheduledTaskSettingsSet `
  -AllowStartIfOnBatteries `
  -DontStopIfGoingOnBatteries `
  -StartWhenAvailable `
  -MultipleInstances IgnoreNew `
  -ExecutionTimeLimit (New-TimeSpan -Seconds 0) `
  -RestartCount 3 `
  -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask `
  -TaskName $TaskName `
  -Action $Action `
  -Trigger $Trigger `
  -Principal $Principal `
  -Settings $Settings `
  -Description "Site Horda Windows Media Agent (Tailscale-only background daemon)" `
  -Force | Out-Null

Start-ScheduledTask -TaskName $TaskName
Write-Host "Tarefa agendada '$TaskName' registrada e iniciada com sucesso."
