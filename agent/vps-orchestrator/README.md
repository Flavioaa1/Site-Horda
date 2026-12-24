# Site Horda — VPS Orchestrator

Orquestrador FastAPI para rodar na VPS Ubuntu (`clawd` — `100.66.43.113`), responsável por agregar:
- Status dos containers Docker da VPS (`seerr`, `jellystat`, `jellystat-db`, `homarr`) sem vazar variáveis de ambiente ou segredos;
- Telemetria, serviços, auditoria, logs sanitizados e snapshots do `windows-agent` via **Tailscale** (`http://100.88.7.12:9000`);
- Auditoria de portas Docker para impedir binds públicos acidentais (`0.0.0.0`/`::`).

## Segurança
- Bind restrito no `docker-compose` exclusivamente a `100.66.43.113:9100`.
- Autenticação obrigatória por `Authorization: Bearer <ORCHESTRATOR_AUTH_TOKEN>` em todos os endpoints `/api/*`.
- Container não-root (`appuser`), filesystem `read_only`, `cap_drop: [ALL]`, `no-new-privileges:true` e socket Docker montado `:ro` por padrão.
- Zero exposição direta de portas do *Arr, Jellyfin, ErsatzTV, qBittorrent, Seerr, Jellystat ou Homarr.

## Como subir na VPS Ubuntu (`clawd`)

1. Faça backup do `docker-compose.yml` atual antes de alterar:
   ```bash
   sudo cp /opt/media-stack/docker-compose.yml /opt/media-stack/docker-compose.yml.$(date +%Y%m%d-%H%M%S).bak
   ```
2. Copie o diretório `agent/vps-orchestrator/` para `/opt/media-stack/horda-orchestrator/`.
3. Crie o `.env` seguro:
   ```bash
   cd /opt/media-stack/horda-orchestrator
   cp .env.example .env
   chmod 600 .env
   python3 -c "import secrets; print(secrets.token_hex(32))"
   ```
   - Preencha `ORCHESTRATOR_AUTH_TOKEN` (deve ser igual ao secret `ADMIN_API_TOKEN` do Cloudflare Worker).
   - Preencha `WINDOWS_AGENT_TOKEN` (deve ser igual ao `AGENT_BEARER_TOKEN` do PC Windows).
4. Descubra o GID do socket Docker (`stat -c '%g' /var/run/docker.sock`) e, se necessário, descomente `group_add` no snippet antes de mesclá-lo ao `/opt/media-stack/docker-compose.yml`.
5. Suba o serviço e valide o healthcheck local via Tailscale:
   ```bash
   cd /opt/media-stack
   docker compose up -d --build horda-orchestrator
   docker ps --filter name=horda-orchestrator
   curl -s http://100.66.43.113:9100/healthz
   ```
6. Conecte ao Cloudflare Worker usando **Cloudflare Tunnel (`cloudflared`)** protegido por **Access Service Auth** (veja `docs/cloudflare-access-setup.md`).
