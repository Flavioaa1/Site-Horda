# Proteção na Borda — Cloudflare Access + Túnel Privado (Site Horda)

Este guia configura a camada dupla de segurança para `/admin*` e `/api/admin/*` sem expor nenhuma porta do PC Windows (`Jellyfin`, `ErsatzTV`, `*Arr`, `qBittorrent`, `dfindexer`) ou da VPS (`Seerr`, `Jellystat`, `Homarr`) na internet pública.

```text
Navegador (Proprietário)
   │  HTTPS + Cloudflare Access (login Zero Trust por e-mail)
   ▼
Cloudflare Worker (`horda`) — /admin* e /api/admin/* (`run_worker_first`)
   │  1) Valida JWT RS256 (`Cf-Access-Jwt-Assertion` / `CF_Authorization`) via JWKS
   │  2) Valida `iss`, `aud`, `exp`, `nbf` e `email` (`ADMIN_ALLOWED_EMAILS`)
   │  3) Aplica `Cache-Control: no-store`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`
   │  4) Encaminha `/api/admin/*` usando Bearer Token + Access Service Token (opcional)
   ▼
Cloudflare Tunnel (opcional/recomendado, apenas saída da VPS, zero portas abertas)
   ▼
VPS Ubuntu (`clawd` - 100.66.43.113:9100) — `vps-orchestrator` (Docker, socket `:ro`)
   │  Somente rede privada Tailscale (`Authorization: Bearer <WINDOWS_AGENT_TOKEN>`)
   ▼
PC Windows (`desktop-flavio` - 100.88.7.12:9000) — `windows-agent` (FastAPI)
```

---

## 1. Criar a aplicação no Cloudflare Access (Zero Trust)

1. Acesse o painel **Cloudflare Zero Trust** → **Access** → **Applications** → **Add an application**.
2. Selecione **Self-hosted**.
3. Configure:
   - **Application name:** `Site Horda — Admin`
   - **Session Duration:** `24 hours` (ou menor, conforme preferência)
   - **Application domain:**
     - Subdomain/Domain: `horda.site-horda.workers.dev` (ou seu domínio customizado, se houver)
     - Adicione duas rotas/aplicações cobrindo exatamente:
       - `horda.site-horda.workers.dev/admin*`
       - `horda.site-horda.workers.dev/api/admin*`
4. Em **Policies** (use uma **reusable policy**):
   - **Policy name:** `Somente Proprietario`
   - **Action:** `Allow`
   - **Include → Selector:** `Emails` → informe exclusivamente o seu e-mail.
   - *(Opcional e recomendado)* Adicione um requisito extra (`Require`) com **One-time PIN**, **Google/GitHub IdP** ou **MFA**.
5. Salve e copie dois valores:
   - **Team Domain** (`https://<seu-team>.cloudflareaccess.com`) — em *Settings → Custom Pages / Team Domain*.
   - **Application Audience (AUD) Tag** — na aba *Overview* da aplicação criada.

> **Importante:** A landing page (`/`), `/404`, `robots.txt` e `sitemap-index.xml` permanecem públicos e servidos diretamente da borda estática. O `run_worker_first` do `wrangler.jsonc` intercepta somente `/admin`, `/admin/*` e `/api/admin/*`.

---

## 2. Gravar secrets no Cloudflare Worker

Nunca coloque valores reais em `wrangler.jsonc`, `src/` ou `public/`. Execute no terminal em `f:\Site horda`:

```powershell
npx wrangler secret put CF_ACCESS_TEAM_DOMAIN
npx wrangler secret put CF_ACCESS_AUD
npx wrangler secret put ADMIN_ALLOWED_EMAILS
npx wrangler secret put ADMIN_API_BASE_URL
npx wrangler secret put ADMIN_API_TOKEN
```

Se o endpoint privado da VPS (`ADMIN_API_BASE_URL`) também estiver protegido por uma política **Service Auth** do Cloudflare Access, grave também:

```powershell
npx wrangler secret put CF_ACCESS_SERVICE_CLIENT_ID
npx wrangler secret put CF_ACCESS_SERVICE_CLIENT_SECRET
```

> **Fail-closed:** se `CF_ACCESS_TEAM_DOMAIN` ou `CF_ACCESS_AUD` não estiverem definidos em produção, ou se o JWT faltar/for inválido/expirado, `/admin` responde `401` exibindo apenas a tela neutra de acesso bloqueado e `/api/admin/*` responde `401` JSON.

---

## 3. Como o Worker alcança o `vps-orchestrator` sem abrir portas

O Worker roda na rede global da Cloudflare (fora da sua malha Tailscale), portanto ele **não** deve acessar `http://100.66.43.113:9100` diretamente. O caminho seguro é:

1. Na VPS Ubuntu (`clawd`), manter o `vps-orchestrator` com bind restrito a `100.66.43.113:9100`.
2. Instalar/usar um **Cloudflare Tunnel (`cloudflared`)** autenticado por token na VPS (somente conexão de saída; nenhuma porta de entrada aberta no firewall da VPS).
3. Apontar um hostname interno/exclusivo (ex.: `orchestrator-privado.seu-dominio.com`) para `http://100.66.43.113:9100`.
4. Proteger esse hostname com uma segunda aplicação do **Cloudflare Access** usando apenas política **Service Auth** vinculada ao **Service Token** (`CF_ACCESS_SERVICE_CLIENT_ID` / `CF_ACCESS_SERVICE_CLIENT_SECRET`) — nunca com acesso público aberto.
5. O `vps-orchestrator` ainda exige `Authorization: Bearer <ORCHESTRATOR_AUTH_TOKEN>` (idêntico a `ADMIN_API_TOKEN`) em todas as rotas `/api/*`.

---

## 4. Validar localmente antes do deploy

1. Copie `.dev.vars.example` para `.dev.vars` (já ignorado no Git).
2. Para testar somente a interface visual com `npm run dev`, defina temporariamente `ADMIN_DEV_BYPASS=true` no `.dev.vars`.
   - Esse bypass é ignorado automaticamente em builds de produção (`import.meta.env.DEV === false`).
3. Para testar o bloqueio real (`401`), mantenha `ADMIN_DEV_BYPASS=false` e acesse `/admin` e `/api/admin/overview`.
