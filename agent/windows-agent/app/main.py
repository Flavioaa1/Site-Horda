from __future__ import annotations

import asyncio
import configparser
import hashlib
import hmac
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import time
import zipfile
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psutil
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Query, status
from pydantic import BaseModel

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

TAILSCALE_CGNAT = ipaddress.ip_network("100.64.0.0/10")
LOOPBACK_NET = ipaddress.ip_network("127.0.0.0/8")

AGENT_HOST = os.getenv("AGENT_HOST", "100.88.7.12").strip()
AGENT_PORT = int(os.getenv("AGENT_PORT", "9000"))
AGENT_BEARER_TOKEN = os.getenv("AGENT_BEARER_TOKEN", "").strip()
ALLOW_NON_TAILSCALE_BIND = os.getenv("ALLOW_NON_TAILSCALE_BIND", "false").lower() == "true"

MONITORED_DRIVES = [
    d.strip().upper().rstrip("\\/")
    for d in os.getenv("MONITORED_DRIVES", "C:,E:,H:").split(",")
    if d.strip()
]
BACKUP_DIR = Path(os.path.expandvars(os.getenv("BACKUP_DIR", r"H:\MediaCenter\backups")))
TORRENT_DIR = Path(os.path.expandvars(os.getenv("TORRENT_DIR", r"E:\Torrent")))
STREAMS_DIR = Path(os.path.expandvars(os.getenv("STREAMS_DIR", r"H:\Streams")))
JELLYFIN_PLUGINS_DIR = Path(
    os.path.expandvars(os.getenv("JELLYFIN_PLUGINS_DIR", r"C:\ProgramData\Jellyfin\Server\plugins"))
)
QBITTORRENT_CONFIG_PATH = Path(
    os.path.expandvars(os.getenv("QBITTORRENT_CONFIG_PATH", r"%APPDATA%\qBittorrent\qBittorrent.ini"))
)
CONFIG_BACKUP_DIRS = [
    Path(os.path.expandvars(p.strip()))
    for p in os.getenv("CONFIG_BACKUP_DIRS", "").split(",")
    if p.strip()
]

ALLOWED_BACKUP_EXTENSIONS = {".ini", ".xml", ".json", ".yaml", ".yml", ".conf"}
MAX_BACKUP_FILE_BYTES = 10 * 1024 * 1024  # 10 MB por arquivo de config
INCOMPLETE_DOWNLOAD_SUFFIXES = (".!qb", ".torrent", ".part", ".aria2", ".tmp")
SERVICE_NAME_SAFE_RE = re.compile(r"^[A-Za-z0-9._-]+$")
SECRET_REDACT_PATTERNS = [
    re.compile(r"(?i)(authorization\s*[:=]\s*(?:bearer|basic)\s+)[A-Za-z0-9._~+/=-]+"),
    re.compile(r"(?i)((?:set-)?cookie\s*:\s*)[^\r\n]+"),
    re.compile(r"(?i)(['\"]?(?:api[_-]?key|apikey|token|access[_-]?token|password|passwd|secret|pass)['\"]?\s*[:=]\s*['\"]?)[^\s'\",;&<>]+"),
    re.compile(r"(?i)([?&](?:api_key|apikey|token|password|key)=)[^&\s]+"),
]
PLUGIN_VERSION_RE = re.compile(r"^(.+?)_(\d+(?:\.\d+)+.*)$")


@dataclass(frozen=True)
class ServiceSpec:
    id: str
    display_name: str
    host: str
    port: int
    protocol: str
    windows_service_env: str
    default_windows_service: str
    log_dir_env: str
    default_log_dir: str
    process_hints: tuple[str, ...]
    category: str


SERVICES: dict[str, ServiceSpec] = {
    "jellyfin": ServiceSpec(
        id="jellyfin",
        display_name="Jellyfin",
        host="127.0.0.1",
        port=8096,
        protocol="http",
        windows_service_env="SVC_JELLYFIN_NAME",
        default_windows_service="JellyfinServer",
        log_dir_env="LOG_DIR_JELLYFIN",
        default_log_dir=r"C:\ProgramData\Jellyfin\Server\log",
        process_hints=("jellyfin",),
        category="streaming",
    ),
    "ersatztv": ServiceSpec(
        id="ersatztv",
        display_name="ErsatzTV",
        host="127.0.0.1",
        port=8409,
        protocol="http",
        windows_service_env="SVC_ERSATZTV_NAME",
        default_windows_service="ErsatzTV",
        log_dir_env="LOG_DIR_ERSATZTV",
        default_log_dir=r"C:\ProgramData\ErsatzTV\logs",
        process_hints=("ersatztv",),
        category="iptv",
    ),
    "prowlarr": ServiceSpec(
        id="prowlarr",
        display_name="Prowlarr",
        host="127.0.0.1",
        port=9696,
        protocol="http",
        windows_service_env="SVC_PROWLARR_NAME",
        default_windows_service="Prowlarr",
        log_dir_env="LOG_DIR_PROWLARR",
        default_log_dir=r"C:\ProgramData\Prowlarr\logs",
        process_hints=("prowlarr",),
        category="arr",
    ),
    "radarr": ServiceSpec(
        id="radarr",
        display_name="Radarr",
        host="127.0.0.1",
        port=7878,
        protocol="http",
        windows_service_env="SVC_RADARR_NAME",
        default_windows_service="Radarr",
        log_dir_env="LOG_DIR_RADARR",
        default_log_dir=r"C:\ProgramData\Radarr\logs",
        process_hints=("radarr",),
        category="arr",
    ),
    "sonarr": ServiceSpec(
        id="sonarr",
        display_name="Sonarr",
        host="127.0.0.1",
        port=8989,
        protocol="http",
        windows_service_env="SVC_SONARR_NAME",
        default_windows_service="Sonarr",
        log_dir_env="LOG_DIR_SONARR",
        default_log_dir=r"C:\ProgramData\Sonarr\logs",
        process_hints=("sonarr",),
        category="arr",
    ),
    "bazarr": ServiceSpec(
        id="bazarr",
        display_name="Bazarr",
        host="127.0.0.1",
        port=6767,
        protocol="http",
        windows_service_env="SVC_BAZARR_NAME",
        default_windows_service="Bazarr",
        log_dir_env="LOG_DIR_BAZARR",
        default_log_dir=r"C:\ProgramData\Bazarr\log",
        process_hints=("bazarr",),
        category="arr",
    ),
    "qbittorrent": ServiceSpec(
        id="qbittorrent",
        display_name="qBittorrent",
        host="127.0.0.1",
        port=8085,
        protocol="http",
        windows_service_env="SVC_QBITTORRENT_NAME",
        default_windows_service="qBittorrent",
        log_dir_env="LOG_DIR_QBITTORRENT",
        default_log_dir=r"%LOCALAPPDATA%\qBittorrent\logs",
        process_hints=("qbittorrent",),
        category="download",
    ),
    "dfindexer": ServiceSpec(
        id="dfindexer",
        display_name="dfindexer",
        host="127.0.0.1",
        port=7006,
        protocol="http",
        windows_service_env="SVC_DFINDEXER_NAME",
        default_windows_service="dfindexer",
        log_dir_env="LOG_DIR_DFINDEXER",
        default_log_dir="",
        process_hints=("dfindexer",),
        category="indexer",
    ),
}

MEDIA_PORTS = sorted({spec.port for spec in SERVICES.values()})


def validate_runtime_security() -> None:
    if not AGENT_BEARER_TOKEN or len(AGENT_BEARER_TOKEN) < 24 or "CHANGE_ME" in AGENT_BEARER_TOKEN:
        raise RuntimeError(
            "AGENT_BEARER_TOKEN inválido ou ausente. Defina um token aleatório com >= 24 caracteres no .env."
        )
    if not ALLOW_NON_TAILSCALE_BIND:
        try:
            addr = ipaddress.ip_address(AGENT_HOST)
        except ValueError as exc:
            raise RuntimeError(f"AGENT_HOST inválido: {AGENT_HOST}") from exc
        if addr not in TAILSCALE_CGNAT and addr not in LOOPBACK_NET:
            raise RuntimeError(
                f"Bind recusado em {AGENT_HOST}. Utilize o IP Tailscale (100.64.0.0/10) ou 127.0.0.1."
            )


@asynccontextmanager
async def lifespan(_: FastAPI):
    validate_runtime_security()
    yield


def require_bearer_token(authorization: str | None = Header(default=None)) -> None:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Cabeçalho Authorization: Bearer obrigatório.",
        )
    provided = authorization[7:].strip()
    if not provided or not hmac.compare_digest(provided, AGENT_BEARER_TOKEN):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token de autenticação inválido.",
        )


def redact_secrets(text: str) -> str:
    sanitized = text
    for pattern in SECRET_REDACT_PATTERNS:
        sanitized = pattern.sub(r"\1[REDACTED]", sanitized)
    return sanitized


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_service_windows_name(spec: ServiceSpec) -> str:
    candidate = os.getenv(spec.windows_service_env, spec.default_windows_service).strip()
    if not candidate or not SERVICE_NAME_SAFE_RE.match(candidate):
        return spec.default_windows_service
    return candidate


def get_service_log_dir(spec: ServiceSpec) -> Path | None:
    raw = os.getenv(spec.log_dir_env, spec.default_log_dir).strip()
    if not raw:
        return None
    expanded = os.path.expandvars(raw)
    return Path(expanded)


def get_service_web_url(spec: ServiceSpec) -> str | None:
    env_key = f"WEB_URL_{spec.id.upper().replace('-', '_')}"
    raw = os.getenv(env_key, "").strip()
    if raw:
        if raw.lower() == "none":
            return None
        if raw.startswith(("http://", "https://")):
            return raw.rstrip("/")
        return None
    return f"http://{AGENT_HOST}:{spec.port}"


def probe_tcp(host: str, port: int, timeout: float = 1.2) -> tuple[bool, float | None]:
    start = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            latency_ms = round((time.perf_counter() - start) * 1000, 1)
            return True, latency_ms
    except OSError:
        return False, None


def _hidden_subprocess_kwargs() -> dict[str, Any]:
    if os.name != "nt":
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = subprocess.SW_HIDE
    return {
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        "startupinfo": si,
    }


def get_windows_service_state(service_name: str) -> str | None:
    if os.name != "nt" or not SERVICE_NAME_SAFE_RE.match(service_name):
        return None
    try:
        result = subprocess.run(
            ["sc", "query", service_name],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
            **_hidden_subprocess_kwargs(),
        )
        if result.returncode != 0:
            return None
        match = re.search(r"STATE\s*:\s*\d+\s+([A-Z_]+)", result.stdout)
        return match.group(1).lower() if match else "unknown"
    except (OSError, subprocess.SubprocessError):
        return None


def find_matching_process(hints: tuple[str, ...]) -> bool:
    lowered_hints = tuple(h.lower() for h in hints)
    for proc in psutil.process_iter(attrs=["name", "cmdline"]):
        try:
            name = (proc.info.get("name") or "").lower()
            if any(h in name for h in lowered_hints):
                return True
            cmdline = " ".join(proc.info.get("cmdline") or []).lower()
            if any(h in cmdline for h in lowered_hints):
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return False


def get_gpu_nvenc_metrics() -> dict[str, Any]:
    if not shutil.which("nvidia-smi"):
        return {"available": False, "reason": "nvidia-smi não encontrado"}
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,utilization.gpu,utilization.encoder,utilization.decoder,temperature.gpu,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
            **_hidden_subprocess_kwargs(),
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {"available": False, "reason": "GPU NVIDIA indisponível"}
        parts = [p.strip() for p in proc.stdout.strip().splitlines()[0].split(",")]
        if len(parts) < 7:
            return {"available": False, "reason": "Resposta inesperada do nvidia-smi"}
        return {
            "available": True,
            "name": parts[0],
            "utilization_pct": float(parts[1]),
            "encoder_pct": float(parts[2]),
            "decoder_pct": float(parts[3]),
            "temperature_c": float(parts[4]),
            "memory_used_mb": float(parts[5]),
            "memory_total_mb": float(parts[6]),
        }
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"available": False, "reason": "Erro ao consultar GPU/NVENC"}


def get_disk_metrics() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for drive in MONITORED_DRIVES:
        mount = f"{drive}\\" if re.match(r"^[A-Z]:$", drive) else drive
        if not os.path.exists(mount):
            items.append(
                {
                    "drive": drive,
                    "mounted": False,
                    "total_gb": 0.0,
                    "used_gb": 0.0,
                    "free_gb": 0.0,
                    "percent_used": 0.0,
                }
            )
            continue
        try:
            usage = shutil.disk_usage(mount)
            total_gb = round(usage.total / (1024**3), 2)
            used_gb = round(usage.used / (1024**3), 2)
            free_gb = round(usage.free / (1024**3), 2)
            pct = round((usage.used / usage.total) * 100, 1) if usage.total > 0 else 0.0
            items.append(
                {
                    "drive": drive,
                    "mounted": True,
                    "total_gb": total_gb,
                    "used_gb": used_gb,
                    "free_gb": free_gb,
                    "percent_used": pct,
                }
            )
        except OSError:
            items.append(
                {
                    "drive": drive,
                    "mounted": False,
                    "total_gb": 0.0,
                    "used_gb": 0.0,
                    "free_gb": 0.0,
                    "percent_used": 0.0,
                }
            )
    return items


def check_drive_t() -> dict[str, Any]:
    drive_t_exists = os.path.exists("T:\\")
    nova_pasta_exists = os.path.exists(r"T:\Nova pasta")
    qbit_refs_t = False
    if QBITTORRENT_CONFIG_PATH.exists():
        try:
            raw_ini = QBITTORRENT_CONFIG_PATH.read_text(encoding="utf-8", errors="ignore")
            qbit_refs_t = bool(re.search(r"(?i)(?:^|[=;,\"'\s])T:[\\/]", raw_ini))
        except OSError:
            pass

    if nova_pasta_exists or qbit_refs_t:
        reasons = []
        if nova_pasta_exists:
            reasons.append("pasta T:\\Nova pasta presente")
        if qbit_refs_t:
            reasons.append("referências a T:\\ detectadas no qBittorrent.ini")
        return {
            "id": "drive_t_check",
            "title": "Unidade T: / caminho legado detectado",
            "severity": "critical",
            "summary": f"Atenção: {', '.join(reasons)}.",
            "details": "Mapeamentos antigos em T:\\Nova pasta quebram importações e hardlinks no Radarr/Sonarr/qBittorrent. Migre para E:\\Torrent e H:\\Streams.",
            "remediable": False,
            "remediation_label": None,
        }
    if drive_t_exists:
        return {
            "id": "drive_t_check",
            "title": "Unidade T: detectada",
            "severity": "warn",
            "summary": "A unidade T: está montada neste PC. Confirme se não é um mapeamento antigo/fantasma usado pelos *Arr.",
            "details": "Mapeamentos antigos em T: causam falhas de importação e caminhos quebrados no qBittorrent/Radarr/Sonarr.",
            "remediable": False,
            "remediation_label": None,
        }
    return {
        "id": "drive_t_check",
        "title": "Unidade T: ausente (limpa)",
        "severity": "ok",
        "summary": "Nenhuma unidade T:, T:\\Nova pasta ou referência no qBittorrent.ini detectada.",
        "details": "Sem risco imediato de caminhos órfãos em T:.",
        "remediable": False,
        "remediation_label": None,
    }


def check_qbittorrent_save_path() -> dict[str, Any]:
    if not QBITTORRENT_CONFIG_PATH.exists():
        return {
            "id": "empty_save_path",
            "title": "Configuração do qBittorrent não localizada",
            "severity": "warn",
            "summary": f"Arquivo esperado não encontrado: {QBITTORRENT_CONFIG_PATH.name}.",
            "details": "Ajuste QBITTORRENT_CONFIG_PATH no .env do windows-agent para auditar DefaultSavePath.",
            "remediable": False,
            "remediation_label": None,
        }

    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str  # type: ignore[assignment]
    try:
        raw_ini = QBITTORRENT_CONFIG_PATH.read_text(encoding="utf-8", errors="ignore")
        parser.read_string(raw_ini)
    except (OSError, configparser.Error):
        return {
            "id": "empty_save_path",
            "title": "Erro ao ler qBittorrent.ini",
            "severity": "warn",
            "summary": "Não foi possível interpretar o arquivo INI do qBittorrent.",
            "details": "Verifique codificação e permissões do arquivo de configuração.",
            "remediable": False,
            "remediation_label": None,
        }

    save_path = (
        parser.get("BitTorrent", "Session\\DefaultSavePath", fallback="").strip()
        or parser.get("Preferences", "Downloads\\SavePath", fallback="").strip()
    )

    if not save_path:
        return {
            "id": "empty_save_path",
            "title": "save_path padrão vazio no qBittorrent",
            "severity": "critical",
            "summary": "DefaultSavePath / SavePath está vazio no qBittorrent.ini.",
            "details": f"Configure explicitamente o caminho padrão para {TORRENT_DIR} para evitar downloads em C: ou diretórios errados.",
            "remediable": False,
            "remediation_label": None,
        }

    normalized_save = save_path.replace("/", "\\").rstrip("\\").lower()
    normalized_streams = str(STREAMS_DIR).replace("/", "\\").rstrip("\\").lower()
    if normalized_save == normalized_streams or normalized_save.startswith(normalized_streams + "\\"):
        return {
            "id": "empty_save_path",
            "title": "qBittorrent salvando dentro de H:\\Streams",
            "severity": "critical",
            "summary": "O diretório de download padrão aponta para a pasta de streams curados.",
            "details": f"Valor atual detectado: {save_path}. Altere para {TORRENT_DIR} imediatamente.",
            "remediable": False,
            "remediation_label": None,
        }

    return {
        "id": "empty_save_path",
        "title": "save_path padrão do qBittorrent configurado",
        "severity": "ok",
        "summary": f"Diretório padrão válido configurado ({save_path}).",
        "details": "Separado da pasta de streams curados.",
        "remediable": False,
        "remediation_label": None,
    }


def _find_duplicate_jellyfin_plugins() -> dict[str, list[Path]]:
    grouped: dict[str, list[Path]] = {}
    if not JELLYFIN_PLUGINS_DIR.exists():
        return {}
    try:
        entries = sorted(JELLYFIN_PLUGINS_DIR.iterdir())
    except OSError:
        return {}
    for entry in entries:
        if not entry.is_dir():
            continue
        match = PLUGIN_VERSION_RE.match(entry.name)
        base_name = match.group(1) if match else entry.name
        grouped.setdefault(base_name.lower(), []).append(entry)
    return {name: paths for name, paths in grouped.items() if len(paths) > 1}


def _plugin_version_key(path: Path) -> tuple[tuple[int, ...], float]:
    match = PLUGIN_VERSION_RE.match(path.name)
    nums: tuple[int, ...] = ()
    if match:
        nums = tuple(int(part) for part in re.findall(r"\d+", match.group(2))[:6])
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = 0.0
    return (nums, mtime)


def check_jellyfin_duplicate_plugins() -> dict[str, Any]:
    if not JELLYFIN_PLUGINS_DIR.exists():
        return {
            "id": "jellyfin_duplicate_plugins",
            "title": "Diretório de plugins do Jellyfin não encontrado",
            "severity": "warn",
            "summary": "Caminho configurado para plugins do Jellyfin não existe neste host.",
            "details": "Ajuste JELLYFIN_PLUGINS_DIR no .env do windows-agent.",
            "remediable": False,
            "remediation_label": None,
        }

    duplicates = _find_duplicate_jellyfin_plugins()
    if duplicates:
        summary_list = ", ".join(
            f"{name} ({len(paths)} pastas)" for name, paths in sorted(duplicates.items())
        )
        return {
            "id": "jellyfin_duplicate_plugins",
            "title": "Plugins duplicados detectados no Jellyfin",
            "severity": "warn",
            "summary": f"Foram encontradas versões duplicadas: {summary_list}.",
            "details": "A correção automática cria backup em ZIP e move apenas as pastas mais antigas para quarentena dentro de H:\\MediaCenter\\backups.",
            "remediable": True,
            "remediation_label": "Quarentenar versões antigas (com backup)",
        }

    return {
        "id": "jellyfin_duplicate_plugins",
        "title": "Plugins do Jellyfin sem duplicidade",
        "severity": "ok",
        "summary": "Nenhuma pasta de plugin duplicada foi encontrada.",
        "details": "Estrutura de plugins consistente.",
        "remediable": False,
        "remediation_label": None,
    }


def check_firewall_conflicts() -> dict[str, Any]:
    if os.name != "nt":
        return {
            "id": "firewall_conflicts",
            "title": "Auditoria de Firewall indisponível fora do Windows",
            "severity": "warn",
            "summary": "Host atual não é Windows; consulta ao Windows Firewall ignorada.",
            "details": "Execute o agente no PC Windows para validar regras Inbound nas portas da stack.",
            "remediable": False,
            "remediation_label": None,
        }

    port_csv = ",".join(str(p) for p in MEDIA_PORTS)
    ps_script = (
        f"$ports = @({port_csv}); "
        "$portMap = @{}; "
        "Get-NetFirewallPortFilter -Protocol TCP -ErrorAction SilentlyContinue | ForEach-Object { "
        "  $rawPorts = @($_.LocalPort); "
        "  $matched = $false; "
        "  foreach ($rp in $rawPorts) { "
        "    $s = ($rp -as [string]).Trim(); "
        "    if ($s -eq 'Any') { $matched = $true; break } "
        "    if ($s -match '^(\\d+)-(\\d+)$') { "
        "      $lo = [int]$matches[1]; $hi = [int]$matches[2]; "
        "      foreach ($p in $ports) { if ($p -ge $lo -and $p -le $hi) { $matched = $true; break } } "
        "    } elseif ($s -match '^\\d+$') { "
        "      if ($ports -contains [int]$s) { $matched = $true } "
        "    } "
        "    if ($matched) { break } "
        "  } "
        "  if ($matched) { $portMap[$_.InstanceID] = ($rawPorts -join ',') } "
        "}; "
        "$hits = @(); "
        "Get-NetFirewallRule -Direction Inbound -Enabled True -Action Allow -ErrorAction SilentlyContinue | ForEach-Object { "
        "  if (($_.Profile -match 'Public|Any') -and $portMap.ContainsKey($_.InstanceID)) { "
        "    $hits += [PSCustomObject]@{ Name=$_.DisplayName; Port=$portMap[$_.InstanceID]; Profile=($_.Profile -as [string]) } "
        "  } "
        "}; "
        "$hits | ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            **_hidden_subprocess_kwargs(),
        )
        raw = proc.stdout.strip()
        if not raw:
            return {
                "id": "firewall_conflicts",
                "title": "Firewall Windows sem exposição pública detectada",
                "severity": "ok",
                "summary": "Nenhuma regra Inbound Allow em perfil Public/Any para as portas da stack de mídia.",
                "details": f"Portas verificadas: {port_csv}.",
                "remediable": False,
                "remediation_label": None,
            }
        parsed = json.loads(raw)
        hits = parsed if isinstance(parsed, list) else [parsed]
        names = ", ".join(f"{h.get('Name')} (porta {h.get('Port')}, perfil {h.get('Profile')})" for h in hits[:6])
        return {
            "id": "firewall_conflicts",
            "title": "Conflitos de Firewall detectados",
            "severity": "critical",
            "summary": f"{len(hits)} regra(s) Inbound Allow exposta(s) em perfil Public/Any.",
            "details": f"Regras: {names}. Restrinja o escopo remoto apenas à sub-rede Tailscale (100.64.0.0/10).",
            "remediable": False,
            "remediation_label": None,
        }
    except (OSError, json.JSONDecodeError, subprocess.SubprocessError):
        return {
            "id": "firewall_conflicts",
            "title": "Falha ao consultar regras de Firewall",
            "severity": "warn",
            "summary": "Não foi possível completar a leitura de regras do Windows Firewall.",
            "details": "Verifique permissões de leitura do processo do windows-agent.",
            "remediable": False,
            "remediation_label": None,
        }


def check_streams_isolation() -> dict[str, Any]:
    if not STREAMS_DIR.exists():
        return {
            "id": "streams_isolation",
            "title": "Diretório H:\\Streams não encontrado",
            "severity": "warn",
            "summary": f"A pasta configurada ({STREAMS_DIR}) não existe ou não está montada.",
            "details": "Garanta que a unidade H: esteja disponível antes de iniciar o Jellyfin/ErsatzTV.",
            "remediable": False,
            "remediation_label": None,
        }

    try:
        same_root = STREAMS_DIR.resolve() == TORRENT_DIR.resolve() if TORRENT_DIR.exists() else False
    except OSError:
        same_root = False

    if same_root:
        return {
            "id": "streams_isolation",
            "title": "Violação crítica: Streams e Torrents no mesmo diretório",
            "severity": "critical",
            "summary": "H:\\Streams aponta para o mesmo diretório físico de E:\\Torrent.",
            "details": "Separe imediatamente downloads ativos dos diretórios curados de streaming.",
            "remediable": False,
            "remediation_label": None,
        }

    leaked_files: list[str] = []
    scanned = 0
    for root, _, files in os.walk(STREAMS_DIR):
        for fname in files:
            scanned += 1
            if fname.lower().endswith(INCOMPLETE_DOWNLOAD_SUFFIXES):
                leaked_files.append(fname)
                if len(leaked_files) >= 10:
                    break
        if len(leaked_files) >= 10 or scanned >= 15000:
            break

    if leaked_files:
        return {
            "id": "streams_isolation",
            "title": "Artefatos de torrent dentro de H:\\Streams",
            "severity": "warn",
            "summary": f"{len(leaked_files)} arquivo(s) incompleto(s) ou .torrent detectado(s) em H:\\Streams.",
            "details": f"Amostra: {', '.join(leaked_files[:5])}. Revise clientes de download e filtros de importação.",
            "remediable": False,
            "remediation_label": None,
        }

    return {
        "id": "streams_isolation",
        "title": "Isolamento de H:\\Streams preservado",
        "severity": "ok",
        "summary": "H:\\Streams está isolado de E:\\Torrent e livre de artefatos de download incompleto.",
        "details": f"{scanned} arquivo(s) inspecionado(s) sem ocorrências.",
        "remediable": False,
        "remediation_label": None,
    }


def create_config_snapshot(label: str = "manual") -> dict[str, Any]:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    safe_label = re.sub(r"[^a-zA-Z0-9_-]", "", label)[:24] or "manual"
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    zip_name = f"horda-config-{safe_label}-{timestamp}.zip"
    zip_path = BACKUP_DIR / zip_name

    included: list[str] = []
    skipped = 0

    candidate_files: list[Path] = []
    if QBITTORRENT_CONFIG_PATH.exists():
        candidate_files.append(QBITTORRENT_CONFIG_PATH)

    for folder in CONFIG_BACKUP_DIRS:
        if not folder.exists() or not folder.is_dir():
            continue
        for root, _, files in os.walk(folder):
            for fname in files:
                fpath = Path(root) / fname
                if fpath.suffix.lower() in ALLOWED_BACKUP_EXTENSIONS:
                    candidate_files.append(fpath)

    try:
        with zipfile.ZipFile(zip_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for fpath in candidate_files:
                try:
                    if fpath.stat().st_size > MAX_BACKUP_FILE_BYTES:
                        skipped += 1
                        continue
                    arcname = str(fpath).replace(":", "").replace("\\", "/").lstrip("/")
                    zf.write(fpath, arcname=arcname)
                    included.append(arcname)
                except OSError:
                    skipped += 1

            manifest = {
                "created_at": utc_now_iso(),
                "label": safe_label,
                "files_count": len(included),
                "skipped_count": skipped,
                "files": included[:200],
            }
            zf.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
    except Exception:
        zip_path.unlink(missing_ok=True)
        raise

    digest = hashlib.sha256()
    with zip_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)

    stat_info = zip_path.stat()
    return {
        "filename": zip_name,
        "created_at": utc_now_iso(),
        "size_bytes": stat_info.st_size,
        "sha256": digest.hexdigest(),
        "files_included": len(included),
        "files_skipped": skipped,
    }


def list_dir_summary(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"exists": False, "path": str(path), "top_level_items": 0, "free_gb": 0.0, "total_gb": 0.0}
    try:
        items = sum(1 for _ in path.iterdir())
    except OSError:
        items = 0
    try:
        usage = shutil.disk_usage(path)
        free_gb = round(usage.free / (1024**3), 2)
        total_gb = round(usage.total / (1024**3), 2)
    except OSError:
        free_gb = 0.0
        total_gb = 0.0
    return {
        "exists": True,
        "path": str(path),
        "top_level_items": items,
        "free_gb": free_gb,
        "total_gb": total_gb,
    }


class ConfirmBody(BaseModel):
    confirm: bool = False


app = FastAPI(
    title="Site Horda — Windows Agent",
    version="1.0.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
    dependencies=[Depends(require_bearer_token)],
)


_net_prev: tuple[float, int, int] | None = None


def get_network_rate() -> dict[str, Any]:
    global _net_prev
    now = time.monotonic()
    io = psutil.net_io_counters()
    if _net_prev is None:
        _net_prev = (now, io.bytes_sent, io.bytes_recv)
        time.sleep(0.15)
        now2 = time.monotonic()
        io2 = psutil.net_io_counters()
        dt = max(now2 - now, 0.05)
        tx_kbps = max(0.0, round(((io2.bytes_sent - io.bytes_sent) / 1024.0) / dt, 1))
        rx_kbps = max(0.0, round(((io2.bytes_recv - io.bytes_recv) / 1024.0) / dt, 1))
        _net_prev = (now2, io2.bytes_sent, io2.bytes_recv)
        return {"interface": "host/tailscale", "rx_kbps": rx_kbps, "tx_kbps": tx_kbps}
    prev_ts, prev_sent, prev_recv = _net_prev
    dt = max(now - prev_ts, 0.05)
    tx_kbps = max(0.0, round(((io.bytes_sent - prev_sent) / 1024.0) / dt, 1))
    rx_kbps = max(0.0, round(((io.bytes_recv - prev_recv) / 1024.0) / dt, 1))
    _net_prev = (now, io.bytes_sent, io.bytes_recv)
    return {"interface": "host/tailscale", "rx_kbps": rx_kbps, "tx_kbps": tx_kbps}


@app.get("/health")
async def health() -> dict[str, Any]:
    cpu_pct = await asyncio.to_thread(psutil.cpu_percent, 0.2)
    mem = psutil.virtual_memory()
    uptime_s = int(time.time() - psutil.boot_time())
    return {
        "node": "windows",
        "hostname": socket.gethostname(),
        "timestamp": utc_now_iso(),
        "uptime_seconds": uptime_s,
        "cpu": {
            "percent": round(cpu_pct, 1),
            "cores": psutil.cpu_count(logical=True) or 0,
        },
        "ram": {
            "total_gb": round(mem.total / (1024**3), 2),
            "used_gb": round(mem.used / (1024**3), 2),
            "free_gb": round(mem.available / (1024**3), 2),
            "percent": round(mem.percent, 1),
        },
        "gpu": await asyncio.to_thread(get_gpu_nvenc_metrics),
        "disks": await asyncio.to_thread(get_disk_metrics),
        "network": await asyncio.to_thread(get_network_rate),
    }


@app.get("/services/status")
async def services_status() -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for spec in SERVICES.values():
        online, latency_ms = await asyncio.to_thread(probe_tcp, spec.host, spec.port)
        win_service_name = get_service_windows_name(spec)
        svc_state = await asyncio.to_thread(get_windows_service_state, win_service_name)
        proc_running = online or await asyncio.to_thread(find_matching_process, spec.process_hints)
        items.append(
            {
                "id": spec.id,
                "name": spec.display_name,
                "target": "windows",
                "category": spec.category,
                "port": spec.port,
                "online": online,
                "latency_ms": latency_ms,
                "service_state": svc_state,
                "process_running": proc_running,
                "web_url": get_service_web_url(spec),
                "status": "online" if online else ("degraded" if proc_running else "offline"),
            }
        )
    return {"timestamp": utc_now_iso(), "services": items}


def read_tail_lines(path: Path, max_lines: int, max_bytes: int = 2 * 1024 * 1024) -> list[str]:
    file_size = path.stat().st_size
    read_size = min(file_size, max_bytes)
    with path.open("rb") as fh:
        if file_size > read_size:
            fh.seek(file_size - read_size)
        raw = fh.read(read_size)
    text = raw.decode("utf-8", errors="replace")
    all_lines = text.splitlines()
    if file_size > read_size and all_lines:
        all_lines = all_lines[1:]
    return [redact_secrets(line) for line in all_lines[-max_lines:]]


@app.post("/services/{name}/restart")
async def restart_service(name: str, body: ConfirmBody) -> dict[str, Any]:
    if name not in SERVICES:
        raise HTTPException(status_code=404, detail="Serviço não permitido ou inexistente.")
    if not body.confirm:
        raise HTTPException(status_code=400, detail="Confirmação explícita obrigatória.")

    spec = SERVICES[name]
    win_service_name = get_service_windows_name(spec)

    if os.name != "nt":
        raise HTTPException(status_code=501, detail="Restart de serviço disponível apenas em Windows.")

    svc_state = await asyncio.to_thread(get_windows_service_state, win_service_name)
    if svc_state is None:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Serviço Windows '{win_service_name}' não encontrado no Service Manager. "
                "Defina a variável de ambiente correta no .env se o serviço roda como app de bandeja/tarefa."
            ),
        )

    try:
        proc = await asyncio.to_thread(
            subprocess.run,
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", f"Restart-Service -Name '{win_service_name}' -Force -ErrorAction Stop"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            **_hidden_subprocess_kwargs(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(
            status_code=504,
            detail=f"Tempo limite ou erro ao reiniciar '{win_service_name}': {exc.__class__.__name__}",
        ) from exc

    if proc.returncode != 0:
        raise HTTPException(
            status_code=500,
            detail=f"Falha ao reiniciar '{win_service_name}': {redact_secrets(proc.stderr.strip() or 'erro desconhecido')}",
        )

    online, latency_ms = await asyncio.to_thread(probe_tcp, spec.host, spec.port, 2.0)
    return {
        "ok": True,
        "service": name,
        "windows_service": win_service_name,
        "online": online,
        "latency_ms": latency_ms,
        "message": f"Serviço {spec.display_name} reiniciado com sucesso.",
    }


@app.get("/services/{name}/logs")
async def service_logs(name: str, lines: int = Query(default=100, ge=1, le=500)) -> dict[str, Any]:
    if name not in SERVICES:
        raise HTTPException(status_code=404, detail="Serviço não permitido ou inexistente.")

    spec = SERVICES[name]
    log_dir = get_service_log_dir(spec)
    if not log_dir or not log_dir.exists() or not log_dir.is_dir():
        return {
            "service": name,
            "target": "windows",
            "file": None,
            "lines": [],
            "message": "Diretório de logs não configurado ou inexistente para este serviço.",
        }

    candidates_with_mtime: list[tuple[float, Path]] = []
    try:
        for p in log_dir.iterdir():
            try:
                if p.is_file() and p.suffix.lower() in {".log", ".txt"}:
                    candidates_with_mtime.append((p.stat().st_mtime, p))
            except OSError:
                continue
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Falha ao listar diretório de logs: {exc.__class__.__name__}") from exc

    if not candidates_with_mtime:
        return {
            "service": name,
            "target": "windows",
            "file": None,
            "lines": [],
            "message": "Nenhum arquivo de log encontrado no diretório configurado.",
        }

    latest = max(candidates_with_mtime, key=lambda item: item[0])[1]
    resolved_dir = log_dir.resolve()
    if resolved_dir not in latest.resolve().parents:
        raise HTTPException(status_code=403, detail="Caminho de log inválido.")

    try:
        tail_lines = await asyncio.to_thread(read_tail_lines, latest, lines)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Falha ao ler arquivo de log: {exc.__class__.__name__}") from exc

    return {
        "service": name,
        "target": "windows",
        "file": latest.name,
        "count": len(tail_lines),
        "lines": tail_lines,
    }


@app.get("/audit")
async def audit() -> dict[str, Any]:
    checks = await asyncio.to_thread(
        lambda: [
            check_drive_t(),
            check_qbittorrent_save_path(),
            check_jellyfin_duplicate_plugins(),
            check_firewall_conflicts(),
            check_streams_isolation(),
        ]
    )
    summary = {
        "ok": sum(1 for c in checks if c["severity"] == "ok"),
        "warn": sum(1 for c in checks if c["severity"] == "warn"),
        "critical": sum(1 for c in checks if c["severity"] == "critical"),
    }
    return {"timestamp": utc_now_iso(), "summary": summary, "checks": checks}


@app.post("/audit/remediate/{check_id}")
async def remediate(check_id: str, body: ConfirmBody) -> dict[str, Any]:
    if not body.confirm:
        raise HTTPException(status_code=400, detail="Confirmação explícita obrigatória.")

    if check_id != "jellyfin_duplicate_plugins":
        raise HTTPException(
            status_code=400,
            detail="Este item exige correção manual segura (nenhuma mídia ou regra crítica é apagada automaticamente).",
        )

    duplicates = await asyncio.to_thread(_find_duplicate_jellyfin_plugins)
    if not duplicates:
        return {"ok": True, "check_id": check_id, "message": "Nenhuma duplicidade encontrada no momento."}

    backup_info = await asyncio.to_thread(create_config_snapshot, "pre-plugin-cleanup")
    quarantine_root = BACKUP_DIR / f"quarantine-jellyfin-plugins-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    quarantine_root.mkdir(parents=True, exist_ok=True)

    moved: list[str] = []
    failed: list[str] = []
    for _, paths in duplicates.items():
        ordered = sorted(paths, key=_plugin_version_key, reverse=True)
        for older in ordered[1:]:
            dest = quarantine_root / older.name
            try:
                await asyncio.to_thread(shutil.move, str(older), str(dest))
                moved.append(older.name)
            except OSError:
                failed.append(older.name)

    return {
        "ok": len(failed) == 0,
        "check_id": check_id,
        "backup": backup_info,
        "quarantined": moved,
        "failed": failed,
        "message": (
            f"{len(moved)} pasta(s) antiga(s) movida(s) para quarentena após backup seguro."
            + (f" ({len(failed)} bloqueada(s) em uso — pare o Jellyfin e tente novamente.)" if failed else "")
        ),
    }


@app.post("/backups/create")
async def backups_create(body: ConfirmBody) -> dict[str, Any]:
    if not body.confirm:
        raise HTTPException(status_code=400, detail="Confirmação explícita obrigatória.")
    info = await asyncio.to_thread(create_config_snapshot, "manual")
    return {"ok": True, "backup": info}


@app.get("/backups/list")
async def backups_list() -> dict[str, Any]:
    if not BACKUP_DIR.exists():
        return {"backup_dir": str(BACKUP_DIR), "backups": []}

    items: list[dict[str, Any]] = []
    for entry in sorted(BACKUP_DIR.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True):
        st = entry.stat()
        digest = hashlib.sha256()
        try:
            with entry.open("rb") as fh:
                for chunk in iter(lambda: fh.read(65536), b""):
                    digest.update(chunk)
            sha256 = digest.hexdigest()
        except OSError:
            sha256 = "unavailable"
        items.append(
            {
                "filename": entry.name,
                "created_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
                "size_bytes": st.st_size,
                "sha256": sha256,
            }
        )
    return {"backup_dir": str(BACKUP_DIR), "backups": items}


def count_strm_files(path: Path, limit: int = 20000) -> int:
    if not path.exists() or not path.is_dir():
        return 0
    count = 0
    scanned = 0
    try:
        for _, _, files in os.walk(path):
            for fname in files:
                scanned += 1
                if fname.lower().endswith(".strm"):
                    count += 1
                if scanned >= limit:
                    return count
    except OSError:
        return count
    return count


@app.get("/libraries/overview")
async def libraries_overview() -> dict[str, Any]:
    torrent = await asyncio.to_thread(list_dir_summary, TORRENT_DIR)
    streams = await asyncio.to_thread(list_dir_summary, STREAMS_DIR)
    strm_count = await asyncio.to_thread(count_strm_files, STREAMS_DIR)
    streams["strm_count"] = strm_count
    isolation = await asyncio.to_thread(check_streams_isolation)
    return {
        "timestamp": utc_now_iso(),
        "torrent": torrent,
        "streams": streams,
        "isolation": isolation,
        "shortcuts": [
            {"id": "jellyfin", "name": "Jellyfin", "role": "Servidor de mídia e transcoding", "node": "windows", "port": 8096, "web_url": get_service_web_url(SERVICES["jellyfin"])},
            {"id": "seerr", "name": "Seerr", "role": "Pedidos de filmes e séries", "node": "vps", "port": 5055, "web_url": None},
            {"id": "jellystat", "name": "Jellystat", "role": "Métricas e histórico de reprodução", "node": "vps", "port": 3005, "web_url": None},
            {"id": "bazarr", "name": "Bazarr", "role": "Legendas automáticas (PT-BR)", "node": "windows", "port": 6767, "web_url": get_service_web_url(SERVICES["bazarr"])},
            {"id": "ersatztv", "name": "ErsatzTV", "role": "Canais lineares / IPTV local", "node": "windows", "port": 8409, "web_url": get_service_web_url(SERVICES["ersatztv"])},
        ],
    }
