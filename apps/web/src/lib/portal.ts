/**
 * Portão de acesso da demonstração (camada anterior ao login do AESA).
 *
 * A POC fica pública na internet. Sem esta camada, qualquer pessoa que descubra
 * a URL chega na tela de login — onde as contas de demonstração estão listadas.
 *
 * Aqui a credencial é única (usuário/senha de convite), guardada em variável de
 * ambiente, e o acesso é lembrado por um cookie assinado com HMAC. Não é um
 * sistema de identidade: é uma porta de entrada para a demo. Depois dela, cada
 * pessoa escolhe o perfil do AESA com que quer entrar.
 *
 * Sem `PORTAL_USER`, `PORTAL_PASS` e `PORTAL_SECRET` no ambiente o portão fica
 * desligado — é o caso de quem roda `npm run dev` sem configuração.
 */

export const GATE_COOKIE = "aesa_gate";
export const GATE_TTL_SECONDS = 60 * 60 * 12;

export function gateConfigured(): boolean {
  return Boolean(process.env.PORTAL_USER && process.env.PORTAL_PASS && process.env.PORTAL_SECRET);
}

const encoder = new TextEncoder();

async function hmacHex(secret: string, message: string): Promise<string> {
  const key = await crypto.subtle.importKey(
    "raw",
    encoder.encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const signature = await crypto.subtle.sign("HMAC", key, encoder.encode(message));
  return Array.from(new Uint8Array(signature))
    .map((byte) => byte.toString(16).padStart(2, "0"))
    .join("");
}

/** Gera o valor do cookie: `<expiração_unix>.<assinatura HMAC>`. */
export async function createGateToken(secret: string, ttlSeconds = GATE_TTL_SECONDS) {
  const expiresAt = Math.floor(Date.now() / 1000) + ttlSeconds;
  const signature = await hmacHex(secret, String(expiresAt));
  return { value: `${expiresAt}.${signature}`, maxAge: ttlSeconds };
}

/** Valida assinatura e prazo. Retorna false para qualquer cookie adulterado. */
export async function verifyGateToken(secret: string, token: string | undefined): Promise<boolean> {
  if (!token) return false;
  const separator = token.indexOf(".");
  if (separator <= 0) return false;
  const expiresAt = Number(token.slice(0, separator));
  if (!Number.isFinite(expiresAt) || expiresAt <= Math.floor(Date.now() / 1000)) return false;
  const expected = await hmacHex(secret, String(expiresAt));
  const provided = token.slice(separator + 1);
  if (provided.length !== expected.length) return false;
  let diff = 0;
  for (let index = 0; index < provided.length; index += 1) {
    diff |= provided.charCodeAt(index) ^ expected.charCodeAt(index);
  }
  return diff === 0;
}
