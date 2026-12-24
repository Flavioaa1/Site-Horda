import type { APIRoute } from 'astro';
import { applyAdminSecurityHeaders, clearOwnerSessionCookie } from '../../../../lib/admin-auth';

export const prerender = false;

function isSameOrigin(request: Request, url: URL): boolean {
  const origin = request.headers.get('Origin');
  if (origin && origin !== url.origin) return false;
  const fetchSite = request.headers.get('Sec-Fetch-Site');
  if (fetchSite && fetchSite !== 'same-origin' && fetchSite !== 'none') return false;
  return true;
}

export const POST: APIRoute = async ({ request, url }) => {
  if (!isSameOrigin(request, url)) {
    const blocked = new Response(JSON.stringify({ ok: false, error: 'csrf_blocked' }), {
      status: 403,
      headers: { 'Content-Type': 'application/json; charset=utf-8' },
    });
    applyAdminSecurityHeaders(blocked.headers);
    return blocked;
  }

  const response = new Response(JSON.stringify({ ok: true }), {
    status: 200,
    headers: { 'Content-Type': 'application/json; charset=utf-8' },
  });
  response.headers.set('Set-Cookie', clearOwnerSessionCookie(url));
  applyAdminSecurityHeaders(response.headers);
  return response;
};
