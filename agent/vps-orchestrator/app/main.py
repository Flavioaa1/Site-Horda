from __future__ import annotations

import asyncio
import hmac
import ipaddress
import os
import re
import socket
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import docker
import httpx
import psutil
from docker.errors import APIError, DockerException, ImageNotFound, NotFound
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Query, status
from pydantic import BaseModel

load_dotenv()

ORCHESTRATOR_AUTH_TOKEN = os.getenv("ORCHESTRATOR_AUTH_TOKEN", "").strip()
WINDOWS_AGENT_URL = os.getenv("WINDOWS_AGENT_URL", "http://100.88.7.12:9000").strip().rstrip("/")
WINDOWS_AGENT_TOKEN = os.getenv("WINDOWS_AGENT_TOKEN", "").strip()
VPS_DOCKER_CONTAINERS = [
    c.strip()
    for c in os.getenv("VPS_DOCKER_CONTAINERS", "seerr,jellystat,jellystat-db,homarr").split(",")
    if c.strip()
]
ALLOW_VPS_DOCKER_RESTART = os.getenv("ALLOW_VPS_DOCKER_RESTART", "false").lower() == "true"

SECRET_REDACT_PATTERNS = [
    re.compile(r"(?i)(authorization\s*[:=]\s*(?:bearer|basic)\s+)[A-Za-z0-9._~+/=-]+"),
    re.compile(r"(?i)((?:set-)?cookie\s*:\s*)[^\r\n]+"),
    re.compile(r"(?i)(['\"]?(?:api[_-]?key|apikey|token|access[_-]?token|password|passwd|secret|pass)['\"]?\s*[:=]\s*['\"]?)[^\s'\",;&<>]+"),
    re.compile(r"(?i)([?&](?:api_key|apikey|token|password|key)=)[^&\s]+"),
]
ALLOWED_SERVICE_ID_RE = re.compile(r"^[a-z0-9-]+$")
ALLOWED_CHECK_ID_RE = re.compile(r"^[a-z0-9_-]+$")
TAILSCALE_CGNAT = ipaddress.ip_network("100.64.0.0/10")


def validate_startup_config() -> None:
    if (
        not ORCHESTRATOR_AUTH_TOKEN
        or len(ORCHESTRATOR_AUTH_TOKEN) < 24
        or "CHANGE_ME" in ORCHESTRATOR_AUTH_TOKEN
    ):
        raise RuntimeError(
            "ORCHESTRATOR_AUTH_TOKEN ausente ou fraco. Configure um token aleatório com >= 24 caracteres."
        )
    if (
        not WINDOWS_AGENT_TOKEN
        or len(WINDOWS_AGENT_TOKEN) < 24
        or "CHANGE_ME" in WINDOWS_AGENT_TOKEN
    ):
        raise RuntimeError(
            "WINDOWS_AGENT_TOKEN ausente ou fraco. Configure o mesmo token do windows-agent."
        )
    parsed = urlparse(WINDOWS_AGENT_URL)
    if parsed.scheme == "https" and parsed.hostname:
        return
    if parsed.scheme == "http" and parsed.hostname:
        try:
            addr = ipaddress.ip_address(parsed.hostname)
            if addr in TAILSCALE_CGNAT:
                return
        except ValueError:
            pass
    raise RuntimeError(
        "WINDOWS_AGENT_URL deve usar HTTPS ou um IP privado da faixa Tailscale (100.64.0.0/10)."
    )


@asynccontextmanager
async def lifespan(_: FastAPI):
    validate_startup_config()
    yield


def require_auth(authorization: str | None = Header(default=None)) -> None:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Cabeçalho Authorization: Bearer obrigatório.",
        )
    provided = authorization[7:].strip()
    if not provided or not hmac.compare_digest(provided, ORCHESTRATOR_AUTH_TOKEN):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token de autenticação inválido.",
        )


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def redact_secrets(text: str) -> str:
    sanitized = text
    for pattern in SECRET_REDACT_PATTERNS:
        sanitized = pattern.sub(r"\1[REDACTED]", sanitized)
    return sanitized


async def call_windows_agent(
    path: str,
    *,
    method: str = "GET",
    json_body: dict[str, Any] | None = None,
    timeout: float = 8.0,
) -> tuple[dict[str, Any] | None, float | None, str | None]:
    url = f"{WINDOWS_AGENT_URL}{path}"
    headers = {"Authorization": f"Bearer {WINDOWS_AGENT_TOKEN}", "Accept": "application/json"}
    start = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.request(method, url, headers=headers, json=json_body)
        latency_ms = round((time.perf_counter() - start) * 1000, 1)
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail", f"HTTP {response.status_code}")
            except ValueError:
                detail = f"HTTP {response.status_code}"
            return None, latency_ms, str(detail)
        try:
            return response.json(), latency_ms, None
        except ValueError:
            return None, latency_ms, "Resposta inválida (não-JSON) do agente Windows."
    except httpx.TimeoutException:
        return None, None, "Tempo limite excedido ao contatar o agente Windows via Tailscale."
    except httpx.HTTPError:
        return None, None, "Agente Windows inacessível pela rede privada Tailscale."


_net_prev: tuple[float, int, int] | None = None


def get_vps_network_rate() -> dict[str, Any]:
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
        return {"interface": "eth0/tailscale0", "rx_kbps": rx_kbps, "tx_kbps": tx_kbps}
    prev_ts, prev_sent, prev_recv = _net_prev
    dt = max(now - prev_ts, 0.05)
    tx_kbps = max(0.0, round(((io.bytes_sent - prev_sent) / 1024.0) / dt, 1))
    rx_kbps = max(0.0, round(((io.bytes_recv - prev_recv) / 1024.0) / dt, 1))
    _net_prev = (now, io.bytes_sent, io.bytes_recv)
    return {"interface": "eth0/tailscale0", "rx_kbps": rx_kbps, "tx_kbps": tx_kbps}


def get_vps_host_metrics() -> dict[str, Any]:
    cpu_pct = psutil.cpu_percent(interval=0.2)
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    return {
        "node": "vps",
        "hostname": socket.gethostname(),
        "timestamp": utc_now_iso(),
        "uptime_seconds": int(time.time() - psutil.boot_time()),
        "cpu": {"percent": round(cpu_pct, 1), "cores": psutil.cpu_count(logical=True) or 0},
        "ram": {
            "total_gb": round(mem.total / (1024**3), 2),
            "used_gb": round(mem.used / (1024**3), 2),
            "free_gb": round(mem.available / (1024**3), 2),
            "percent": round(mem.percent, 1),
        },
        "disk": {
            "drive": "/",
            "total_gb": round(disk.total / (1024**3), 2),
            "used_gb": round(disk.used / (1024**3), 2),
            "free_gb": round(disk.free / (1024**3), 2),
            "percent_used": round((disk.used / disk.total) * 100, 1) if disk.total > 0 else 0.0,
        },
        "network": get_vps_network_rate(),
    }


def _extract_public_bindings(ports: dict[str, Any] | None) -> list[str]:
    exposed: list[str] = []
    if not ports:
        return exposed
    for container_port, bindings in ports.items():
        if not bindings:
            continue
        for binding in bindings:
            host_ip = str(binding.get("HostIp", ""))
            host_port = str(binding.get("HostPort", ""))
            if host_ip in ("", "0.0.0.0", "::"):
                exposed.append(f"{host_ip or '0.0.0.0'}:{host_port}->{container_port}")
    return exposed


def get_vps_service_web_url(name: str) -> str | None:
    env_key = f"VPS_WEB_URL_{name.upper().replace('-', '_')}"
    raw = os.getenv(env_key, "").strip()
    if not raw or raw.lower() == "none":
        return None
    if raw.startswith(("http://", "https://")):
        return raw.rstrip("/")
    return None


def inspect_vps_containers() -> tuple[list[dict[str, Any]], str | None]:
    items: list[dict[str, Any]] = []
    try:
        client = docker.from_env()
    except DockerException:
        return (
            [
                {
                    "id": name,
                    "name": name,
                    "target": "vps",
                    "category": "docker",
                    "port": None,
                    "online": False,
                    "latency_ms": None,
                    "status": "unknown",
                    "health": None,
                    "image": None,
                    "exposed_public_ports": [],
                    "web_url": get_vps_service_web_url(name),
                }
                for name in VPS_DOCKER_CONTAINERS
            ],
            "Docker socket indisponível para o orquestrador.",
        )

    try:
        for name in VPS_DOCKER_CONTAINERS:
            try:
                container = client.containers.get(name)
                attrs = container.attrs or {}
                state = attrs.get("State") or {}
                net_settings = attrs.get("NetworkSettings") or {}
                raw_status = str(container.status or "unknown").lower()
                health = None
                if isinstance(state.get("Health"), dict):
                    health = state["Health"].get("Status")
                exposed_public = _extract_public_bindings(net_settings.get("Ports"))
                image_name = str((attrs.get("Config") or {}).get("Image", ""))
                try:
                    tags = container.image.tags if container.image else []
                    if tags:
                        image_name = tags[0]
                except (ImageNotFound, DockerException):
                    pass

                items.append(
                    {
                        "id": name,
                        "name": name,
                        "target": "vps",
                        "category": "docker",
                        "port": None,
                        "online": raw_status == "running",
                        "latency_ms": None,
                        "status": "online" if raw_status == "running" else "offline",
                        "service_state": raw_status,
                        "health": health,
                        "image": image_name,
                        "exposed_public_ports": exposed_public,
                        "web_url": get_vps_service_web_url(name),
                        "restart_enabled": ALLOW_VPS_DOCKER_RESTART,
                    }
                )
            except NotFound:
                items.append(
                    {
                        "id": name,
                        "name": name,
                        "target": "vps",
                        "category": "docker",
                        "port": None,
                        "online": False,
                        "latency_ms": None,
                        "status": "offline",
                        "service_state": "not_found",
                        "health": None,
                        "image": None,
                        "exposed_public_ports": [],
                        "web_url": get_vps_service_web_url(name),
                        "restart_enabled": False,
                    }
                )
    except (APIError, DockerException) as exc:
        return items, f"Erro ao consultar Docker: {exc.__class__.__name__}"
    finally:
        client.close()

    return items, None


def build_vps_audit_checks(
    vps_containers: list[dict[str, Any]],
    docker_error: str | None,
    windows_online: bool,
    windows_latency_ms: float | None,
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []

    if docker_error:
        checks.append(
            {
                "id": "vps_docker_socket",
                "title": "Acesso Docker na VPS",
                "severity": "warn",
                "summary": docker_error,
                "details": "Verifique o volume /var/run/docker.sock:/var/run/docker.sock:ro no docker-compose.",
                "remediable": False,
                "remediation_label": None,
            }
        )
    else:
        exposed_all = [
            f"{c['name']} ({', '.join(c['exposed_public_ports'])})"
            for c in vps_containers
            if c.get("exposed_public_ports")
        ]
        if exposed_all:
            checks.append(
                {
                    "id": "vps_public_ports",
                    "title": "Portas Docker expostas em 0.0.0.0/:: na VPS",
                    "severity": "critical",
                    "summary": f"{len(exposed_all)} container(s) com bind amplo detectado.",
                    "details": f"Afetados: {'; '.join(exposed_all)}. Restrinja o bind ao IP privado Tailscale.",
                    "remediable": False,
                    "remediation_label": None,
                }
            )
        else:
            checks.append(
                {
                    "id": "vps_public_ports",
                    "title": "Isolamento de portas Docker na VPS",
                    "severity": "ok",
                    "summary": "Nenhum container monitorado está publicado em 0.0.0.0 ou ::.",
                    "details": f"Containers verificados: {', '.join(VPS_DOCKER_CONTAINERS)}.",
                    "remediable": False,
                    "remediation_label": None,
                }
            )

    if windows_online:
        checks.append(
            {
                "id": "tailscale_windows_link",
                "title": "Ponte privada Tailscale (VPS → Windows)",
                "severity": "ok",
                "summary": f"Agente Windows acessível via Tailscale (RTT {windows_latency_ms} ms).",
                "details": "Comunicação privada ativa sem exposição pública.",
                "remediable": False,
                "remediation_label": None,
            }
        )
    else:
        checks.append(
            {
                "id": "tailscale_windows_link",
                "title": "Ponte privada Tailscale (VPS → Windows)",
                "severity": "warn",
                "summary": "Agente Windows não respondeu pela rede Tailscale.",
                "details": "Verifique se o PC Windows está ligado, conectado ao Tailscale e com start-agent.ps1 em execução.",
                "remediable": False,
                "remediation_label": None,
            }
        )

    return checks


class ConfirmBody(BaseModel):
    confirm: bool = False


app = FastAPI(
    title="Site Horda — VPS Orchestrator",
    version="1.0.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/overview", dependencies=[Depends(require_auth)])
async def api_overview() -> dict[str, Any]:
    vps_metrics_task = asyncio.to_thread(get_vps_host_metrics)
    vps_containers_task = asyncio.to_thread(inspect_vps_containers)
    win_health_task = call_windows_agent("/health")
    win_services_task = call_windows_agent("/services/status")

    vps_metrics, (vps_containers, docker_error), (win_health, win_latency, win_error), (win_services_data, _, _) = (
        await asyncio.gather(vps_metrics_task, vps_containers_task, win_health_task, win_services_task)
    )

    win_services = (win_services_data or {}).get("services", [])
    return {
        "timestamp": utc_now_iso(),
        "tailscale_latency_ms": win_latency,
        "windows": {
            "online": win_health is not None,
            "error": win_error,
            "metrics": win_health,
            "services_online": sum(1 for s in win_services if s.get("online")),
            "services_total": len(win_services) if win_services else 8,
        },
        "vps": {
            "online": True,
            "docker_error": docker_error,
            "metrics": vps_metrics,
            "containers": vps_containers,
            "services_online": sum(1 for c in vps_containers if c.get("online")),
            "services_total": len(vps_containers),
        },
    }


@app.get("/api/services", dependencies=[Depends(require_auth)])
async def api_services() -> dict[str, Any]:
    (win_data, win_latency, win_error), (vps_containers, docker_error) = await asyncio.gather(
        call_windows_agent("/services/status"),
        asyncio.to_thread(inspect_vps_containers),
    )
    return {
        "timestamp": utc_now_iso(),
        "tailscale_latency_ms": win_latency,
        "windows_error": win_error,
        "docker_error": docker_error,
        "windows": (win_data or {}).get("services", []),
        "vps": vps_containers,
    }


@app.post("/api/services/{target}/{name}/restart", dependencies=[Depends(require_auth)])
async def api_restart_service(target: str, name: str, body: ConfirmBody) -> dict[str, Any]:
    if not body.confirm:
        raise HTTPException(status_code=400, detail="Confirmação explícita obrigatória.")
    if not ALLOWED_SERVICE_ID_RE.match(name):
        raise HTTPException(status_code=400, detail="Nome de serviço inválido.")

    if target == "windows":
        data, _, err = await call_windows_agent(
            f"/services/{name}/restart",
            method="POST",
            json_body={"confirm": True},
            timeout=35.0,
        )
        if err or data is None:
            raise HTTPException(status_code=502, detail=err or "Falha ao reiniciar serviço Windows.")
        return data

    if target == "vps":
        if name not in VPS_DOCKER_CONTAINERS:
            raise HTTPException(status_code=404, detail="Container não permitido.")
        if not ALLOW_VPS_DOCKER_RESTART:
            raise HTTPException(
                status_code=403,
                detail="Reinício de containers VPS desabilitado (socket montado em modo somente leitura :ro).",
            )

        def _restart_container() -> None:
            client = docker.from_env()
            try:
                container = client.containers.get(name)
                container.restart(timeout=15)
            finally:
                client.close()

        try:
            await asyncio.to_thread(_restart_container)
        except (NotFound, APIError, DockerException) as exc:
            raise HTTPException(status_code=502, detail=f"Falha ao reiniciar container: {exc.__class__.__name__}") from exc
        return {"ok": True, "service": name, "target": "vps", "message": f"Container {name} reiniciado."}

    raise HTTPException(status_code=404, detail="Alvo inválido.")


@app.get("/api/services/{target}/{name}/logs", dependencies=[Depends(require_auth)])
async def api_service_logs(
    target: str,
    name: str,
    lines: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
    if not ALLOWED_SERVICE_ID_RE.match(name):
        raise HTTPException(status_code=400, detail="Nome de serviço inválido.")

    if target == "windows":
        data, _, err = await call_windows_agent(f"/services/{name}/logs?lines={lines}", timeout=12.0)
        if err or data is None:
            raise HTTPException(status_code=502, detail=err or "Falha ao consultar logs no Windows.")
        return data

    if target == "vps":
        if name not in VPS_DOCKER_CONTAINERS:
            raise HTTPException(status_code=404, detail="Container não permitido.")

        def _read_logs() -> list[str]:
            client = docker.from_env()
            try:
                container = client.containers.get(name)
                raw = container.logs(tail=lines, stdout=True, stderr=True).decode("utf-8", errors="replace")
                return [redact_secrets(line) for line in raw.splitlines()]
            finally:
                client.close()

        try:
            log_lines = await asyncio.to_thread(_read_logs)
        except (NotFound, APIError, DockerException) as exc:
            raise HTTPException(status_code=502, detail=f"Falha ao ler logs Docker: {exc.__class__.__name__}") from exc
        return {"service": name, "target": "vps", "file": f"docker:{name}", "count": len(log_lines), "lines": log_lines}

    raise HTTPException(status_code=404, detail="Alvo inválido.")


@app.get("/api/audit", dependencies=[Depends(require_auth)])
async def api_audit() -> dict[str, Any]:
    (win_audit, win_latency, win_error), (vps_containers, docker_error) = await asyncio.gather(
        call_windows_agent("/audit", timeout=20.0),
        asyncio.to_thread(inspect_vps_containers),
    )

    checks = build_vps_audit_checks(vps_containers, docker_error, win_audit is not None, win_latency)
    if win_audit and isinstance(win_audit.get("checks"), list):
        checks.extend(win_audit["checks"])

    summary = {
        "ok": sum(1 for c in checks if c.get("severity") == "ok"),
        "warn": sum(1 for c in checks if c.get("severity") == "warn"),
        "critical": sum(1 for c in checks if c.get("severity") == "critical"),
    }
    return {
        "timestamp": utc_now_iso(),
        "windows_error": win_error,
        "summary": summary,
        "checks": checks,
    }


@app.post("/api/audit/remediate/{check_id}", dependencies=[Depends(require_auth)])
async def api_remediate(check_id: str, body: ConfirmBody) -> dict[str, Any]:
    if not body.confirm:
        raise HTTPException(status_code=400, detail="Confirmação explícita obrigatória.")
    if not ALLOWED_CHECK_ID_RE.match(check_id):
        raise HTTPException(status_code=400, detail="Identificador de auditoria inválido.")

    data, _, err = await call_windows_agent(
        f"/audit/remediate/{check_id}",
        method="POST",
        json_body={"confirm": True},
        timeout=30.0,
    )
    if err or data is None:
        raise HTTPException(status_code=502, detail=err or "Falha ao executar correção no Windows.")
    return data


@app.get("/api/backups", dependencies=[Depends(require_auth)])
async def api_backups_list() -> dict[str, Any]:
    data, _, err = await call_windows_agent("/backups/list", timeout=15.0)
    if err or data is None:
        raise HTTPException(status_code=502, detail=err or "Falha ao listar backups no Windows.")
    return data


@app.post("/api/backups", dependencies=[Depends(require_auth)])
async def api_backups_create(body: ConfirmBody) -> dict[str, Any]:
    if not body.confirm:
        raise HTTPException(status_code=400, detail="Confirmação explícita obrigatória.")
    data, _, err = await call_windows_agent(
        "/backups/create",
        method="POST",
        json_body={"confirm": True},
        timeout=45.0,
    )
    if err or data is None:
        raise HTTPException(status_code=502, detail=err or "Falha ao criar backup no Windows.")
    return data


@app.get("/api/libraries", dependencies=[Depends(require_auth)])
async def api_libraries() -> dict[str, Any]:
    data, _, err = await call_windows_agent("/libraries/overview", timeout=15.0)
    if err or data is None:
        raise HTTPException(status_code=502, detail=err or "Falha ao consultar bibliotecas no Windows.")
    if isinstance(data.get("shortcuts"), list):
        for sc in data["shortcuts"]:
            if sc.get("node") == "vps" and sc.get("id"):
                vps_url = get_vps_service_web_url(str(sc["id"]))
                if vps_url:
                    sc["web_url"] = vps_url
    return data
