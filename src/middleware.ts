import { defineMiddleware } from 'astro:middleware';
import { applyAdminSecurityHeaders, verifyAdminRequest } from './lib/admin-auth';

function isAdminApiPath(pathname: string): boolean {
  return pathname === '/api/admin' || pathname.startsWith('/api/admin/');
}

function isAdminAuthEndpoint(pathname: string): boolean {
  return pathname === '/api/admin/auth/login' || pathname === '/api/admin/auth/logout';
}

function isAdminPagePath(pathname: string): boolean {
  return pathname === '/admin' || pathname.startsWith('/admin/');
}

export const onRequest = defineMiddleware(async (context, next) => {
  const { pathname } = context.url;

  if (!isAdminApiPath(pathname) && !isAdminPagePath(pathname)) {
    return next();
  }

  if (isAdminAuthEndpoint(pathname) && context.request.method === 'POST') {
    const response = await next();
    const wrapped = new Response(response.body, {
      status: response.status,
      statusText: response.statusText,
      headers: new Headers(response.headers),
    });
    applyAdminSecurityHeaders(wrapped.headers);
    return wrapped;
  }

  const auth = await verifyAdminRequest(context.request);
  context.locals.adminAuth = auth;

  if (isAdminApiPath(pathname)) {
    if (!auth.authenticated) {
      const denied = new Response(
        JSON.stringify({
          ok: false,
          error: 'unauthorized',
          reason: auth.reason,
          message: auth.message,
        }),
        {
          status: 401,
          headers: { 'Content-Type': 'application/json; charset=utf-8' },
        },
      );
      applyAdminSecurityHeaders(denied.headers);
      return denied;
    }

    const response = await next();
    const wrapped = new Response(response.body, {
      status: response.status,
      statusText: response.statusText,
      headers: new Headers(response.headers),
    });
    applyAdminSecurityHeaders(wrapped.headers);
    return wrapped;
  }

  const response = await next();
  const headers = new Headers(response.headers);
  applyAdminSecurityHeaders(headers);

  if (!auth.authenticated) {
    return new Response(response.body, {
      status: 401,
      statusText: 'Unauthorized',
      headers,
    });
  }

  return new Response(response.body, {
    status: response.status,
    statusText: response.statusText,
    headers,
  });
});
