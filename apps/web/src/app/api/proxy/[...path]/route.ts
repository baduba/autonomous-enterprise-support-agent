import type { NextRequest } from "next/server";

/**
 * BFF (backend-for-frontend) da demonstração.
 *
 * O navegador fala **só** com o host do web, que está atrás do portão de
 * credencial. Este handler repassa para a API adicionando o header
 * `X-AESA-Gate`, cujo valor só existe no servidor.
 *
 * Motivo: o portão protege o front, mas a API vive em outro host. Sem o BFF,
 * quem descobrisse a URL da API faria login direto e contornaria o portão.
 *
 * O corpo da resposta é repassado como stream, sem buffer — SSE funciona porque
 * o `ReadableStream` do upstream é devolvido sem acumular.
 */

export const dynamic = "force-dynamic";
export const runtime = "nodejs";

const HOP_BY_HOP = new Set([
  "connection",
  "keep-alive",
  "transfer-encoding",
  "upgrade",
  "host",
  "content-length",
  "accept-encoding",
]);

async function forward(request: NextRequest, path: string[]) {
  const origin = process.env.API_ORIGIN;
  const secret = process.env.API_GATE_SECRET;
  if (!origin || !secret) {
    return Response.json(
      { error: { code: "proxy_not_configured", message: "BFF sem API_ORIGIN/API_GATE_SECRET" } },
      { status: 503 },
    );
  }

  const target = new URL(`${origin.replace(/\/$/, "")}/api/${path.join("/")}`);
  target.search = request.nextUrl.search;

  const headers = new Headers();
  request.headers.forEach((value, key) => {
    if (!HOP_BY_HOP.has(key.toLowerCase())) {
      headers.set(key, value);
    }
  });
  headers.set("X-AESA-Gate", secret);

  const method = request.method.toUpperCase();
  const hasBody = !["GET", "HEAD"].includes(method);

  let upstream: Response;
  try {
    upstream = await fetch(target, {
      method,
      headers,
      body: hasBody ? await request.arrayBuffer() : undefined,
      redirect: "manual",
      cache: "no-store",
    });
  } catch {
    return Response.json(
      { error: { code: "proxy_unreachable", message: "API indisponível" } },
      { status: 502 },
    );
  }

  const responseHeaders = new Headers();
  upstream.headers.forEach((value, key) => {
    if (!HOP_BY_HOP.has(key.toLowerCase())) {
      responseHeaders.set(key, value);
    }
  });
  // EventSource não pode ser bufferizado por cache intermediário.
  if ((upstream.headers.get("content-type") ?? "").includes("text/event-stream")) {
    responseHeaders.set("Cache-Control", "no-store");
    responseHeaders.set("X-Accel-Buffering", "no");
  }

  return new Response(upstream.body, {
    status: upstream.status,
    statusText: upstream.statusText,
    headers: responseHeaders,
  });
}

type Context = { params: Promise<{ path: string[] }> };

async function handler(request: NextRequest, context: Context) {
  const { path } = await context.params;
  return forward(request, path);
}

export const GET = handler;
export const POST = handler;
export const PUT = handler;
export const PATCH = handler;
export const DELETE = handler;
