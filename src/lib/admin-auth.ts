import { env as workerEnv } from 'cloudflare:workers';

export interface AdminWorkerEnv {
  CF_ACCESS_TEAM_DOMAIN?: string;
  CF_ACCESS_AUD?: string;
  ADMIN_ALLOWED_EMAILS?: string;
  ADMIN_API_BASE_URL?: string;
  ADMIN_API_TOKEN?: string;
  CF_ACCESS_SERVICE_CLIENT_ID?: string;
  CF_ACCESS_SERVICE_CLIENT_SECRET?: string;
  ADMIN_DEV_BYPASS?: string;
}

export interface AdminAuthState {
  authenticated: boolean;
  email: string | null;
  mode: 'cloudflare-access' | 'local-dev' | 'blocked';
  reason: string;
  message: string;
  orchestratorConfigured: boolean;
}

interface JwkKey {
  kid?: string;
  kty: string;
  alg?: string;
  n?: string;
  e?: string;
  use?: string;
}

interface JwksResponse {
  keys?: JwkKey[];
}

interface AccessJwtPayload {
  iss?: string;
  aud?: string | string[];
  exp?: number;
  nbf?: number;
  iat?: number;
  email?: string;
  sub?: string;
}

const JWKS_TTL_MS = 5 * 60 * 1000;
const jwksCache = new Map<string, { fetchedAt: number; keys: JwkKey[] }>();

function getEnv(): AdminWorkerEnv {
  return (workerEnv ?? {}) as AdminWorkerEnv;
}

function normalizeTeamDomain(raw?: string): string | null {
  if (!raw) return null;
  const trimmed = raw.trim().replace(/\/+$/, '');
  if (!trimmed) return null;
  if (trimmed.startsWith('https://')) return trimmed;
  if (trimmed.startsWith('http://')) return null;
  return `https://${trimmed}`;
}

function parseAllowedEmails(raw?: string): string[] {
  if (!raw) return [];
  return raw
    .split(',')
    .map((entry) => entry.trim().toLowerCase())
    .filter(Boolean);
}

function parseCookieValue(cookieHeader: string | null, name: string): string | null {
  if (!cookieHeader) return null;
  const parts = cookieHeader.split(';');
  for (const part of parts) {
    const idx = part.indexOf('=');
    if (idx === -1) continue;
    const key = part.slice(0, idx).trim();
    if (key === name) {
      const value = part.slice(idx + 1).trim();
      if (!value) return null;
      try {
        return decodeURIComponent(value);
      } catch {
        return null;
      }
    }
  }
  return null;
}

function base64UrlToUint8Array(input: string): Uint8Array<ArrayBuffer> {
  const normalized = input.replace(/-/g, '+').replace(/_/g, '/');
  const padded = normalized + '='.repeat((4 - (normalized.length % 4)) % 4);
  const binary = atob(padded);
  const buffer = new ArrayBuffer(binary.length);
  const bytes = new Uint8Array(buffer);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

function decodeBase64UrlJson<T>(segment: string): T | null {
  try {
    const bytes = base64UrlToUint8Array(segment);
    const text = new TextDecoder().decode(bytes);
    return JSON.parse(text) as T;
  } catch {
    return null;
  }
}

async function fetchJwks(teamDomain: string, forceRefresh = false): Promise<JwkKey[]> {
  const cached = jwksCache.get(teamDomain);
  if (!forceRefresh && cached && Date.now() - cached.fetchedAt < JWKS_TTL_MS) {
    return cached.keys;
  }

  const certsUrl = `${teamDomain}/cdn-cgi/access/certs`;
  const response = await fetch(certsUrl, {
    method: 'GET',
    headers: { Accept: 'application/json' },
    signal: AbortSignal.timeout(8000),
  });

  if (!response.ok) {
    throw new Error('Falha ao obter chaves públicas do provedor de acesso.');
  }

  const data = (await response.json()) as JwksResponse;
  const keys = Array.isArray(data.keys) ? data.keys : [];
  jwksCache.set(teamDomain, { fetchedAt: Date.now(), keys });
  return keys;
}

async function verifyRs256Jwt(token: string, teamDomain: string, expectedAud: string): Promise<AccessJwtPayload | null> {
  const segments = token.split('.');
  if (segments.length !== 3) return null;

  const [headerSeg, payloadSeg, sigSeg] = segments;
  const header = decodeBase64UrlJson<{ alg?: string; kid?: string }>(headerSeg);
  const payload = decodeBase64UrlJson<AccessJwtPayload>(payloadSeg);
  if (!header || !payload) return null;
  if (header.alg !== 'RS256') return null;

  const nowSec = Math.floor(Date.now() / 1000);
  if (typeof payload.exp !== 'number' || payload.exp <= nowSec) return null;
  if (typeof payload.nbf === 'number' && payload.nbf > nowSec + 30) return null;

  const issuer = typeof payload.iss === 'string' ? payload.iss.replace(/\/+$/, '') : '';
  if (issuer !== teamDomain) return null;

  const audiences = Array.isArray(payload.aud)
    ? payload.aud
    : typeof payload.aud === 'string'
      ? [payload.aud]
      : [];
  if (!audiences.includes(expectedAud)) return null;

  let keys = await fetchJwks(teamDomain);
  let candidateKeys = header.kid
    ? keys.filter((k) => k.kid === header.kid && k.kty === 'RSA')
    : keys.filter((k) => k.kty === 'RSA');

  if (candidateKeys.length === 0 && header.kid) {
    keys = await fetchJwks(teamDomain, true);
    candidateKeys = keys.filter((k) => k.kid === header.kid && k.kty === 'RSA');
  }

  if (candidateKeys.length === 0) return null;

  const signedData = new TextEncoder().encode(`${headerSeg}.${payloadSeg}`);
  const signatureBytes = base64UrlToUint8Array(sigSeg);

  for (const jwk of candidateKeys) {
    try {
      const cryptoKey = await crypto.subtle.importKey(
        'jwk',
        jwk as JsonWebKey,
        { name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256' },
        false,
        ['verify'],
      );
      const valid = await crypto.subtle.verify(
        'RSASSA-PKCS1-v1_5',
        cryptoKey,
        signatureBytes,
        signedData,
      );
      if (valid) {
        return payload;
      }
    } catch {
      continue;
    }
  }

  return null;
}

export async function verifyAdminRequest(request: Request): Promise<AdminAuthState> {
  const cfg = getEnv();
  const orchestratorConfigured = Boolean(
    cfg.ADMIN_API_BASE_URL &&
      cfg.ADMIN_API_BASE_URL.trim().startsWith('https://') &&
      cfg.ADMIN_API_TOKEN &&
      cfg.ADMIN_API_TOKEN.trim().length >= 24 &&
      !cfg.ADMIN_API_TOKEN.includes('CHANGE_ME'),
  );

  // Bypass permitido EXCLUSIVAMENTE em desenvolvimento local (`npm run dev`).
  if (import.meta.env.DEV && String(cfg.ADMIN_DEV_BYPASS ?? '').toLowerCase() === 'true') {
    return {
      authenticated: true,
      email: 'modo-dev-local@preview',
      mode: 'local-dev',
      reason: 'dev-bypass',
      message: 'Prévia local de desenvolvimento ativa.',
      orchestratorConfigured,
    };
  }

  const teamDomain = normalizeTeamDomain(cfg.CF_ACCESS_TEAM_DOMAIN);
  const expectedAud = cfg.CF_ACCESS_AUD?.trim() ?? '';

  if (!teamDomain || !expectedAud || expectedAud.includes('CHANGE_ME')) {
    return {
      authenticated: false,
      email: null,
      mode: 'blocked',
      reason: 'access-not-configured',
      message:
        'A proteção de borda (Cloudflare Access) ainda não está configurada neste ambiente. O painel permanece bloqueado por segurança (fail-closed).',
      orchestratorConfigured,
    };
  }

  const headerJwt = request.headers.get('Cf-Access-Jwt-Assertion')?.trim() || null;
  const cookieJwt = parseCookieValue(request.headers.get('Cookie'), 'CF_Authorization');
  const jwt = headerJwt ?? cookieJwt;

  if (!jwt) {
    return {
      authenticated: false,
      email: null,
      mode: 'blocked',
      reason: 'missing-token',
      message: 'Sessão não autenticada. Acesse esta rota através da camada de login do Cloudflare Access.',
      orchestratorConfigured,
    };
  }

  let payload: AccessJwtPayload | null = null;
  try {
    payload = await verifyRs256Jwt(jwt, teamDomain, expectedAud);
  } catch {
    return {
      authenticated: false,
      email: null,
      mode: 'blocked',
      reason: 'verification-error',
      message: 'Não foi possível validar o token de acesso neste momento. Acesso negado por segurança.',
      orchestratorConfigured,
    };
  }

  if (!payload) {
    return {
      authenticated: false,
      email: null,
      mode: 'blocked',
      reason: 'invalid-token',
      message: 'Token de acesso inválido, expirado ou destinado a outra aplicação.',
      orchestratorConfigured,
    };
  }

  const email = typeof payload.email === 'string' ? payload.email.trim().toLowerCase() : null;
  const allowedEmails = parseAllowedEmails(cfg.ADMIN_ALLOWED_EMAILS);

  if (allowedEmails.length > 0 && (!email || !allowedEmails.includes(email))) {
    return {
      authenticated: false,
      email: null,
      mode: 'blocked',
      reason: 'email-not-allowed',
      message: 'Esta identidade não possui permissão para acessar o painel administrativo.',
      orchestratorConfigured,
    };
  }

  return {
    authenticated: true,
    email: email ?? payload.sub ?? 'proprietario-autenticado',
    mode: 'cloudflare-access',
    reason: 'ok',
    message: 'Sessão autenticada via Cloudflare Access.',
    orchestratorConfigured,
  };
}

export function applyAdminSecurityHeaders(headers: Headers): void {
  headers.set('X-Frame-Options', 'DENY');
  headers.set('X-Content-Type-Options', 'nosniff');
  headers.set('Referrer-Policy', 'no-referrer');
  headers.set('Permissions-Policy', 'camera=(), microphone=(), geolocation=(), interest-cohort=()');
  headers.set('Cache-Control', 'no-store, no-cache, must-revalidate, private');
  headers.set('Pragma', 'no-cache');
  headers.set('X-Robots-Tag', 'noindex, nofollow, noarchive');
  headers.set(
    'Content-Security-Policy',
    "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
  );
}

export async function proxyToOrchestrator(
  upstreamPath: string,
  options: { method?: 'GET' | 'POST'; body?: string } = {},
): Promise<Response> {
  const cfg = getEnv();
  const baseUrl = cfg.ADMIN_API_BASE_URL?.trim().replace(/\/+$/, '') ?? '';
  const apiToken = cfg.ADMIN_API_TOKEN?.trim() ?? '';

  if (!baseUrl || !baseUrl.startsWith('https://') || apiToken.length < 24 || apiToken.includes('CHANGE_ME')) {
    const response = new Response(
      JSON.stringify({
        ok: false,
        error: 'orchestrator_not_configured',
        message:
          'Orquestrador ainda não vinculado ao Worker. Configure os secrets ADMIN_API_BASE_URL e ADMIN_API_TOKEN no Cloudflare Worker.',
      }),
      {
        status: 503,
        headers: { 'Content-Type': 'application/json; charset=utf-8' },
      },
    );
    applyAdminSecurityHeaders(response.headers);
    return response;
  }

  const targetUrl = `${baseUrl}${upstreamPath.startsWith('/') ? '' : '/'}${upstreamPath}`;
  const headers = new Headers({
    Accept: 'application/json',
    Authorization: `Bearer ${apiToken}`,
  });

  if (options.body !== undefined) {
    headers.set('Content-Type', 'application/json');
  }

  if (cfg.CF_ACCESS_SERVICE_CLIENT_ID?.trim() && cfg.CF_ACCESS_SERVICE_CLIENT_SECRET?.trim()) {
    headers.set('CF-Access-Client-Id', cfg.CF_ACCESS_SERVICE_CLIENT_ID.trim());
    headers.set('CF-Access-Client-Secret', cfg.CF_ACCESS_SERVICE_CLIENT_SECRET.trim());
  }

  try {
    const upstreamResponse = await fetch(targetUrl, {
      method: options.method ?? 'GET',
      headers,
      body: options.body,
      redirect: 'manual',
      signal: AbortSignal.timeout(12000),
    });

    if (upstreamResponse.status >= 300 && upstreamResponse.status < 400) {
      const blockedRedirect = new Response(
        JSON.stringify({
          ok: false,
          error: 'upstream_auth_redirect',
          message:
            'O túnel do orquestrador redirecionou para login. Verifique a política Service Auth e os secrets CF_ACCESS_SERVICE_CLIENT_ID/SECRET.',
        }),
        {
          status: 502,
          headers: { 'Content-Type': 'application/json; charset=utf-8' },
        },
      );
      applyAdminSecurityHeaders(blockedRedirect.headers);
      return blockedRedirect;
    }

    const contentType = upstreamResponse.headers.get('Content-Type') ?? 'application/json; charset=utf-8';
    const responseBody = await upstreamResponse.text();
    const response = new Response(responseBody, {
      status: upstreamResponse.status,
      headers: { 'Content-Type': contentType },
    });
    applyAdminSecurityHeaders(response.headers);
    return response;
  } catch {
    const unavailable = new Response(
      JSON.stringify({
        ok: false,
        error: 'orchestrator_unreachable',
        message: 'Orquestrador indisponível no momento. Verifique se o serviço e o túnel privado na VPS estão ativos.',
      }),
      {
        status: 503,
        headers: { 'Content-Type': 'application/json; charset=utf-8' },
      },
    );
    applyAdminSecurityHeaders(unavailable.headers);
    return unavailable;
  }
}
