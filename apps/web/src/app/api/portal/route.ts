import { timingSafeEqual } from "node:crypto";

import { cookies } from "next/headers";
import { NextResponse } from "next/server";

import { GATE_COOKIE, createGateToken, gateConfigured } from "@/lib/portal";

/** Compara sem vazar tempo: diferença de tamanho não revela prefixo válido. */
function sameSecret(left: string, right: string): boolean {
  const a = Buffer.from(left);
  const b = Buffer.from(right);
  if (a.length !== b.length) return false;
  return timingSafeEqual(a, b);
}

export async function POST(request: Request) {
  if (!gateConfigured()) {
    return NextResponse.json(
      { error: { code: "gate_disabled", message: "portal gate is not configured" } },
      { status: 503 },
    );
  }

  let body: { user?: unknown; password?: unknown } = {};
  try {
    body = (await request.json()) as typeof body;
  } catch {
    return NextResponse.json(
      { error: { code: "invalid_body", message: "JSON inválido" } },
      { status: 400 },
    );
  }

  const user = typeof body.user === "string" ? body.user.trim() : "";
  const password = typeof body.password === "string" ? body.password : "";
  const expectedUser = process.env.PORTAL_USER as string;
  const expectedPassword = process.env.PORTAL_PASS as string;

  if (!sameSecret(user, expectedUser) || !sameSecret(password, expectedPassword)) {
    // Atraso pequeno e constante: encarece tentativa por força bruta sem travar a demo.
    await new Promise((resolve) => setTimeout(resolve, 400));
    return NextResponse.json(
      { error: { code: "invalid_credentials", message: "Credencial inválida." } },
      { status: 401 },
    );
  }

  const { value, maxAge } = await createGateToken(process.env.PORTAL_SECRET as string);
  const store = await cookies();
  store.set(GATE_COOKIE, value, {
    httpOnly: true,
    sameSite: "lax",
    secure: process.env.NODE_ENV === "production",
    path: "/",
    maxAge,
  });
  return NextResponse.json({ ok: true });
}

export async function DELETE() {
  const store = await cookies();
  store.delete(GATE_COOKIE);
  return NextResponse.json({ ok: true });
}
