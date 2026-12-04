import { NextResponse, type NextRequest } from "next/server";

/**
 * Portão de acesso da demonstração.
 *
 * A POC fica pública na internet, então toda página exige credencial única de
 * demonstração via HTTP Basic. Sem `BASIC_AUTH_USER`/`BASIC_AUTH_PASS` no
 * ambiente o portão fica desligado — é o caso do desenvolvimento local, para não
 * atrapalhar o `npm run dev`.
 *
 * Isto não substitui autenticação de aplicação: cada pessoa continua entrando com
 * o próprio usuário do AESA. Serve para que só quem recebeu a credencial chegue à
 * tela de login.
 */
function constantTimeEqual(left: string, right: string): boolean {
  if (left.length !== right.length) return false;
  let diff = 0;
  for (let index = 0; index < left.length; index += 1) {
    diff |= left.charCodeAt(index) ^ right.charCodeAt(index);
  }
  return diff === 0;
}

export function middleware(request: NextRequest) {
  const expectedUser = process.env.BASIC_AUTH_USER ?? "";
  const expectedPass = process.env.BASIC_AUTH_PASS ?? "";
  if (!expectedUser || !expectedPass) {
    return NextResponse.next();
  }

  const header = request.headers.get("authorization") ?? "";
  if (header.startsWith("Basic ")) {
    let decoded = "";
    try {
      decoded = atob(header.slice(6));
    } catch {
      decoded = "";
    }
    const separator = decoded.indexOf(":");
    if (separator >= 0) {
      const user = decoded.slice(0, separator);
      const pass = decoded.slice(separator + 1);
      if (constantTimeEqual(user, expectedUser) && constantTimeEqual(pass, expectedPass)) {
        return NextResponse.next();
      }
    }
  }

  return new NextResponse("Acesso restrito: credencial de demonstração ausente.\n", {
    status: 401,
    headers: {
      "WWW-Authenticate": 'Basic realm="AESA demo", charset="UTF-8"',
      "Content-Type": "text/plain; charset=utf-8",
      "Cache-Control": "no-store",
    },
  });
}

export const config = {
  // Assets do Next e ícones ficam de fora; todo o resto passa pelo portão.
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
