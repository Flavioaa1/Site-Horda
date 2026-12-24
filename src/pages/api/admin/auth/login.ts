import type { APIRoute } from 'astro';
import {
  applyAdminSecurityHeaders,
  createOwnerSessionCookie,
  isOwnerPasswordLoginEnabled,
  verifyOwnerPasscode,
} from '../../../../lib/admin-auth';

export const prerender = false;

function jsonResponse(status: number, payload: Record<string, unknown>, setCookie?: string): Response {
  const response = new Response(JSON.stringify(payload), {
    status,
    headers: { 'Content-Type': 'application/json; charset=utf-8' },
  });
  if (setCookie) {
    response.headers.set('Set-Cookie', setCookie);
  }
  applyAdminSecurityHeaders(response.headers);
  return response;
}

function isSameOrigin(request: Request, url: URL): boolean {
  const origin = request.headers.get('Origin');
  if (origin && origin !== url.origin) return false;
  const fetchSite = request.headers.get('Sec-Fetch-Site');
  if (fetchSite && fetchSite !== 'same-origin' && fetchSite !== 'none') return false;
  return true;
}

export const POST: APIRoute = async ({ request, url }) => {
  if (!isOwnerPasswordLoginEnabled()) {
    return jsonResponse(404, { ok: false, error: 'disabled', message: 'Login por chave não habilitado.' });
  }

  if (!isSameOrigin(request, url)) {
    return jsonResponse(403, { ok: false, error: 'csrf_blocked', message: 'Origem não autorizada.' });
  }

  let passcode = '';
  try {
    const body = (await request.json()) as { passcode?: unknown };
    passcode = typeof body?.passcode === 'string' ? body.passcode : '';
  } catch {
    return jsonResponse(400, { ok: false, error: 'invalid_json', message: 'Corpo JSON inválido.' });
  }

  const valid = await verifyOwnerPasscode(passcode);
  if (!valid) {
    return jsonResponse(401, { ok: false, error: 'invalid_passcode', message: 'Chave de acesso inválida.' });
  }

  const cookie = await createOwnerSessionCookie(url);
  return jsonResponse(200, { ok: true, message: 'Sessão iniciada.' }, cookie);
};
