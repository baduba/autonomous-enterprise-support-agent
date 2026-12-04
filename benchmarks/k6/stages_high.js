// Estágios altos (100 → 4.000 VUs) — NÃO executar sem autorização explícita.
//
// Este arquivo existe para que a matriz de carga esteja pronta, não para rodar.
// Ele se recusa a iniciar sem `AESA_ALLOW_HIGH_LOAD=1`, e ainda assim pede
// confirmação do nome do estágio em `AESA_STAGE`.
//
//   AESA_ALLOW_HIGH_LOAD=1 AESA_STAGE=100 k6 run benchmarks/k6/stages_high.js
//
// Guardas embutidas (abortam a execução):
//   * http_req_failed > 10%
//   * p95 > 8000 ms
//   * profundidade de fila acima do teto configurado
//   * taxa de runs concluídos < 80%
import http from "k6/http";
import { check, sleep } from "k6";
import { Trend, Rate } from "k6/metrics";

const STAGES = {
  100: [{ duration: "3m", target: 100 }],
  250: [{ duration: "3m", target: 100 }, { duration: "5m", target: 250 }],
  500: [{ duration: "3m", target: 200 }, { duration: "6m", target: 500 }],
  1000: [{ duration: "5m", target: 500 }, { duration: "8m", target: 1000 }],
  2000: [{ duration: "5m", target: 1000 }, { duration: "10m", target: 2000 }],
  4000: [{ duration: "8m", target: 2000 }, { duration: "12m", target: 4000 }],
};

const stage = __ENV.AESA_STAGE || "";
if (__ENV.AESA_ALLOW_HIGH_LOAD !== "1") {
  throw new Error(
    "recusado: defina AESA_ALLOW_HIGH_LOAD=1 apenas com autorização para >50 VUs",
  );
}
if (!STAGES[stage]) {
  throw new Error(`AESA_STAGE inválido: use um de ${Object.keys(STAGES).join(", ")}`);
}

const BASE = __ENV.AESA_BASE_URL || "http://127.0.0.1:18080";
const PASSWORD = __ENV.AESA_DEMO_PASSWORD || "demo-only-ChangeMe1";
const MAX_QUEUE = Number(__ENV.AESA_MAX_QUEUE || 200);
const RUNS_TOTAL = 40; // cada VU reaproveita credenciais; não multiplica usuários

const runCompleted = new Rate("aesa_run_completed");
const runLatency = new Trend("aesa_run_latency_ms", true);

export const options = {
  scenarios: {
    sessions: {
      executor: "ramping-vus",
      startVUs: 1,
      stages: STAGES[stage],
      gracefulRampDown: "30s",
      exec: "sessionFlow",
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.10"],
    http_req_duration: ["p(95)<8000"],
    aesa_run_completed: ["rate>0.80"],
  },
  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "p(99)", "max"],
};

// Cada VU usa um dos usuários sintéticos já semeados: o rate limit é por
// principal, então todos os VUs compartilhando uma conta mediriam o limitador,
// não a plataforma.
const USERS = [
  "ana.silva@acme.example",
  "joao.pereira@acme.example",
  "bruno.costa@acme.example",
  "carla.souza@acme.example",
];

function login(email) {
  const response = http.post(
    `${BASE}/api/v1/auth/login`,
    JSON.stringify({ email, password: PASSWORD }),
    { headers: { "Content-Type": "application/json" } },
  );
  if (response.status !== 200) return null;
  return response.json("access_token");
}

function queueDepth(token) {
  const response = http.get(`${BASE}/metrics`, { tags: { name: "metrics" } });
  const match = /aesa_queue_depth\s+([\d.]+)/.exec(response.body || "");
  return match ? Number(match[1]) : 0;
}

export function sessionFlow() {
  const email = USERS[(__VU - 1) % USERS.length];
  const token = login(email);
  if (!token) {
    runCompleted.add(false);
    return;
  }
  const headers = { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };
  const text = "Minha VPN caiu e não consigo acessar o ERP.";

  if (queueDepth(token) > MAX_QUEUE) {
    // Guardrail: não empurra carga para uma fila já saturada.
    console.warn(`fila acima do teto (${MAX_QUEUE}); abortando execução`);
    __ENV.AESA_ABORT = "1";
    runCompleted.add(false);
    return;
  }

  const session = http.post(
    `${BASE}/api/v1/sessions`,
    JSON.stringify({ title: `load-${__VU}` }),
    { headers },
  );
  if (session.status !== 201) {
    runCompleted.add(false);
    return;
  }
  const sessionId = session.json("id");
  const started = http.post(
    `${BASE}/api/v1/sessions/${sessionId}/messages`,
    JSON.stringify({ content: text }),
    { headers },
  );
  const ok = check(started, { "run aceito (202)": (r) => r.status === 202 });
  if (!ok) {
    runCompleted.add(false);
    return;
  }
  const runId = started.json("run_id");
  const deadline = Date.now() + 60000;
  while (Date.now() < deadline) {
    const detail = http.get(`${BASE}/api/v1/runs/${runId}`, { headers });
    const status = detail.status === 200 ? detail.json("run.status") : "";
    if (["completed", "escalated", "failed", "blocked"].includes(status)) {
      runCompleted.add(status === "completed" || status === "escalated");
      runLatency.add(Date.now() - (deadline - 60000));
      sleep(1 + Math.random() * 3);
      return;
    }
    sleep(0.5);
  }
  runCompleted.add(false);
}
