import { NextResponse, type NextRequest } from "next/server";

import { GATE_COOKIE, gateConfigured, verifyGateToken } from "@/lib/portal";

/**
 * Portão de entrada: nenhuma rota do app é servida sem o cookie de acesso.
 *
 * A tela do portão (`/portao`) e o endpoint que valida a credencial
 * (`/api/portal`) ficam de fora do bloqueio, senão ninguém conseguiria entrar.
 */
const OPEN_PATHS = ["/portao", "/api/portal"];

export async function middleware(request: NextRequest) {
  if (!gateConfigured()) {
    return NextResponse.next();
  }

  const { pathname, search } = request.nextUrl;
  if (OPEN_PATHS.some((open) => pathname === open || pathname.startsWith(`${open}/`))) {
    return NextResponse.next();
  }

  const allowed = await verifyGateToken(
    process.env.PORTAL_SECRET as string,
    request.cookies.get(GATE_COOKIE)?.value,
  );
  if (allowed) {
    return NextResponse.next();
  }

  const target = request.nextUrl.clone();
  target.pathname = "/portao";
  target.search = "";
  if (pathname !== "/") {
    target.searchParams.set("next", `${pathname}${search}`);
  }
  return NextResponse.redirect(target);
}

export const config = {
  // Assets estáticos, ícones e o otimizador de imagem não passam pelo portão.
  matcher: ["/((?!_next/static|_next/image|favicon.ico|.*\\.(?:svg|png|jpg|jpeg|ico|webp)$).*)"],
};
