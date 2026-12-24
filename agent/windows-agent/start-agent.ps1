#Requires -Version 5.1
<#
.SYNOPSIS
  Inicia o Site Horda Windows Agent restrito à interface Tailscale (100.88.7.12:9000).
.NOTES
  1. Copie .env.example para .env e gere um AGENT_BEARER_TOKEN forte.
  2. Opcional (como Administrador) — regra de Firewall restrita à sub-rede Tailscale:
     New-NetFirewallRule -DisplayName "Horda Windows Agent (Tailscale Only)" `
       -Direction Inbound -Protocol TCP -LocalPort 9000 `
       -RemoteAddress 100.64.0.0/10 -Action Allow -Profile Any
#>

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$EnvFile = Join-Path $ScriptDir ".env"

if (-not (Test-Path $EnvFile)) {
  Write-Error "Arquivo .env não encontrado em '$EnvFile'. Copie .env.example para .env e configure AGENT_BEARER_TOKEN."
  exit 1
}

Get-Content $EnvFile | ForEach-Object {
  $line = $_.Trim()
  if (-not $line -or $line.StartsWith("#")) { return }
  $parts = $line -split "=", 2
  if ($parts.Length -eq 2) {
    $key = $parts[0].Trim()
    $val = $parts[1].Trim()
    [Environment]::SetEnvironmentVariable($key, $val, "Process")
  }
}

$AgentHost = if ($env:AGENT_HOST) { $env:AGENT_HOST } else { "100.88.7.12" }
$AgentPort = if ($env:AGENT_PORT) { $env:AGENT_PORT } else { "9000" }
$AllowNonTs = if ($env:ALLOW_NON_TAILSCALE_BIND) { $env:ALLOW_NON_TAILSCALE_BIND.ToLower() } else { "false" }

if (-not $env:AGENT_BEARER_TOKEN -or $env:AGENT_BEARER_TOKEN.Length -lt 24 -or $env:AGENT_BEARER_TOKEN -match "CHANGE_ME") {
  Write-Error "AGENT_BEARER_TOKEN inválido no .env. Gere um token com >= 24 caracteres."
  exit 1
}

if ($AllowNonTs -ne "true" -and $AgentHost -ne "127.0.0.1") {
  $LocalIp = Get-NetIPAddress -IPAddress $AgentHost -ErrorAction SilentlyContinue
  if (-not $LocalIp) {
    Write-Error "IP Tailscale $AgentHost não está ativo neste host. Verifique se o Tailscale está conectado."
    exit 1
  }
}

$VenvDir = "D:\Android\Cache\venvs\horda-windows-agent"
$PythonExe = Join-Path $VenvDir "Scripts\python.exe"

if (-not (Test-Path $PythonExe)) {
  Write-Host "Criando ambiente virtual em $VenvDir ..."
  New-Item -ItemType Directory -Force -Path (Split-Path -Parent $VenvDir) | Out-Null
  python -m venv $VenvDir
}

Write-Host "Instalando/verificando dependências..."
& $PythonExe -m pip install --quiet --disable-pip-version-check -r (Join-Path $ScriptDir "requirements.txt")

Write-Host "Iniciando Site Horda Windows Agent em http://${AgentHost}:${AgentPort} (somente Tailscale)..."
Push-Location $ScriptDir
try {
  & $PythonExe -m uvicorn app.main:app --host $AgentHost --port $AgentPort --no-server-header
} finally {
  Pop-Location
}
