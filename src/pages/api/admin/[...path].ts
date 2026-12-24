import type { APIRoute } from 'astro';
import { applyAdminSecurityHeaders, proxyToOrchestrator } from '../../../lib/admin-auth';

export const prerender = false;

const LOGS_ROUTE_RE = /^services\/(windows|vps)\/([a-z0-9-]+)\/logs$/;
const RESTART_ROUTE_RE = /^services\/(windows|vps)\/([a-z0-9-]+)\/restart$/;
const REMEDIATE_ROUTE_RE = /^audit\/remediate\/([a-z0-9_-]+)$/;

function jsonError(status: number, error: string, message: string): Response {
  const response = new Response(JSON.stringify({ ok: false, error, message }), {
    status,
    headers: { 'Content-Type': 'application/json; charset=utf-8' },
  });
  applyAdminSecurityHeaders(response.headers);
  return response;
}

function isSameOriginRequest(request: Request, targetUrl: URL): boolean {
  const origin = request.headers.get('Origin');
  if (origin && origin !== targetUrl.origin) return false;
  const fetchSite = request.headers.get('Sec-Fetch-Site');
  if (fetchSite && fetchSite !== 'same-origin' && fetchSite !== 'none') return false;
  return true;
}

async function readConfirmedJson(request: Request): Promise<Response | string> {
  try {
    const parsed = (await request.json()) as { confirm?: boolean };
    if (parsed?.confirm !== true) {
      return jsonError(400, 'confirmation_required', 'Confirmação explícita obrigatória.');
    }
    return JSON.stringify({ confirm: true });
  } catch {
    return jsonError(400, 'invalid_json', 'Corpo JSON inválido.');
  }
}

export const GET: APIRoute = async ({ locals, params, url }) => {
  if (!locals.adminAuth?.authenticated) {
    return jsonError(401, 'unauthorized', 'Sessão administrativa não autenticada.');
  }

  const rawPath = (params.path ?? '').replace(/^\/+|\/+$/g, '');

  if (rawPath === 'overview') return proxyToOrchestrator('/api/overview');
  if (rawPath === 'services') return proxyToOrchestrator('/api/services');
  if (rawPath === 'audit') return proxyToOrchestrator('/api/audit');
  if (rawPath === 'backups') return proxyToOrchestrator('/api/backups');
  if (rawPath === 'libraries') return proxyToOrchestrator('/api/libraries');

  const logsMatch = rawPath.match(LOGS_ROUTE_RE);
  if (logsMatch) {
    const [, target, serviceName] = logsMatch;
    const requestedLines = Number.parseInt(url.searchParams.get('lines') ?? '100', 10);
    const safeLines = Number.isFinite(requestedLines)
      ? Math.min(Math.max(requestedLines, 1), 500)
      : 100;
    return proxyToOrchestrator(`/api/services/${target}/${serviceName}/logs?lines=${safeLines}`);
  }

  return jsonError(404, 'not_found', 'Rota administrativa inexistente.');
};

export const POST: APIRoute = async ({ locals, params, request, url }) => {
  if (!locals.adminAuth?.authenticated) {
    return jsonError(401, 'unauthorized', 'Sessão administrativa não autenticada.');
  }

  if (!isSameOriginRequest(request, url)) {
    return jsonError(403, 'csrf_blocked', 'Origem da requisição não autorizada.');
  }

  const contentType = (request.headers.get('Content-Type') ?? '').toLowerCase();
  if (!contentType.includes('application/json')) {
    return jsonError(415, 'unsupported_media_type', 'Envie Content-Type: application/json.');
  }

  const rawPath = (params.path ?? '').replace(/^\/+|\/+$/g, '');

  const restartMatch = rawPath.match(RESTART_ROUTE_RE);
  if (restartMatch) {
    const [, target, serviceName] = restartMatch;
    const bodyOrError = await readConfirmedJson(request);
    if (bodyOrError instanceof Response) return bodyOrError;
    return proxyToOrchestrator(`/api/services/${target}/${serviceName}/restart`, {
      method: 'POST',
      body: bodyOrError,
    });
  }

  const remediateMatch = rawPath.match(REMEDIATE_ROUTE_RE);
  if (remediateMatch) {
    const [, checkId] = remediateMatch;
    const bodyOrError = await readConfirmedJson(request);
    if (bodyOrError instanceof Response) return bodyOrError;
    return proxyToOrchestrator(`/api/audit/remediate/${checkId}`, {
      method: 'POST',
      body: bodyOrError,
    });
  }

  if (rawPath === 'backups') {
    const bodyOrError = await readConfirmedJson(request);
    if (bodyOrError instanceof Response) return bodyOrError;
    return proxyToOrchestrator('/api/backups', {
      method: 'POST',
      body: bodyOrError,
    });
  }

  return jsonError(404, 'not_found', 'Ação administrativa inexistente.');
};
