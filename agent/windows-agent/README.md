# Site Horda — Windows Agent

Agente FastAPI local para monitoramento, auditoria, leitura segura de logs, reinício de serviços e snapshots de configuração no PC Windows (`desktop-flavio` — `100.88.7.12:9000`).

## Segurança
- Escuta exclusivamente no IP privado **Tailscale** (`100.88.7.12:9000`). Recusa `0.0.0.0` ou IP público por padrão.
- Exige `Authorization: Bearer <AGENT_BEARER_TOKEN>` em todos os endpoints (comparação em tempo constante via `hmac.compare_digest`).
- Não expõe `docs`, `redoc` ou `openapi.json`.
- Aplica mascaramento automático de segredos (`apikey`, `token`, `password`, `Authorization: Bearer`) em logs.
- Usa apenas Tailscale — não instala nem depende de VPN P2P externa.

## Como subir no Windows

1. Copie `.env.example` para `.env`:
   ```powershell
   Copy-Item "f:\Site horda\agent\windows-agent\.env.example" "f:\Site horda\agent\windows-agent\.env"
   ```
2. Gere um token forte e cole em `AGENT_BEARER_TOKEN`:
   ```powershell
   python -c "import secrets; print(secrets.token_hex(32))"
   ```
3. Ajuste caminhos de logs (`LOG_DIR_*`), nomes de serviços Windows (`SVC_*_NAME`) e diretórios de configuração (`CONFIG_BACKUP_DIRS`) se necessário.
4. *(Recomendado, PowerShell como Administrador)* Crie a regra de Firewall aceitando TCP `9000` apenas da sub-rede Tailscale:
   ```powershell
   New-NetFirewallRule -DisplayName "Horda Windows Agent (Tailscale Only)" `
     -Direction Inbound -Protocol TCP -LocalPort 9000 `
     -RemoteAddress 100.64.0.0/10 -Action Allow -Profile Any
   ```
5. Execute o script de inicialização (cria o venv em `D:\Android\Cache\venvs\horda-windows-agent`):
   ```powershell
   powershell -ExecutionPolicy Bypass -File "f:\Site horda\agent\windows-agent\start-agent.ps1"
   ```

## Teste rápido via Tailscale (a partir da VPS `clawd`)

```bash
curl -s -H "Authorization: Bearer SEU_TOKEN" http://100.88.7.12:9000/health
curl -s -H "Authorization: Bearer SEU_TOKEN" http://100.88.7.12:9000/services/status
curl -s -H "Authorization: Bearer SEU_TOKEN" http://100.88.7.12:9000/audit
```
