// Carga de CONEXÕES SSE simultâneas, separada da carga de workflows.
//
//   k6 run -e CONNECTIONS=50 -e HOLD=60s benchmarks/k6/sse_connections.js
//
// Mede um recurso diferente: quantos streams o servidor mantém abertos e por
// quanto tempo. "Conexões abertas" nunca deve ser reportado como "workflows".
import http from "k6/http";
import exec from "k6/execution";
import { Counter, Trend } from "k6/metrics";

const BASE = __ENV.BASE_URL || "http://localhost:8080/api/v1";
const PASSWORD = __ENV.DEMO_PASSWORD || "demo-only-ChangeMe1";
const CONNECTIONS = Number(__ENV.CONNECTIONS || "10");
const HOLD = __ENV.HOLD || "60s";
const USERS = (
  __ENV.USERS || "ana.silva,joao.pereira,bruno.costa,carla.souza,diego.lima,elisa.rocha"
)
  .split(",")
  .map((name) => `${name.trim()}@acme.example`);

export const options = {
  scenarios: {
    sse_streams: {
      executor: "per-vu-iterations",
      vus: CONNECTIONS,
      iterations: 1,
      maxDuration: "3m",
    },
  },
  thresholds: {
    http_req_failed: [{ threshold: "rate<0.10", abortOnFail: true, delayAbortEval: "15s" }],
  },
};

const streamOpened = new Counter("aesa_sse_streams_opened");
const streamDuration = new Trend("aesa_sse_stream_seconds", true);

let token = null;

function login(email) {
  const response = http.post(`${BASE}/auth/login`, JSON.stringify({ email, password: PASSWORD }), {
    headers: { "Content-Type": "application/json" },
    tags: { name: "auth_login" },
  });
  return response.status === 200 ? response.json("access_token") : null;
}

export default function () {
  if (token === null) token = login(USERS[(exec.vu.idInTest - 1) % USERS.length]);
  if (!token) return;
  const headers = { "Content-Type": "application/json", Authorization: `Bearer ${token}` };

  const session = http.post(`${BASE}/sessions`, JSON.stringify({ title: "k6 sse" }), {
    headers,
    tags: { name: "session_create" },
  });
  if (session.status !== 201) return;
  const message = http.post(
    `${BASE}/sessions/${session.json("id")}/messages`,
    JSON.stringify({ content: "Minha conta está bloqueada, preciso de acesso." }),
    { headers, tags: { name: "message_create" } },
  );
  if (message.status !== 202) return;
  const runId = message.json("run_id");

  const holdSeconds = Number(String(HOLD).replace("s", "")) || 60;
  const started = Date.now();
  // A single long-lived request per VU: this is what an open browser tab holds.
  http.get(`${BASE}/runs/${runId}/events?token=${token}`, {
    tags: { name: "sse_stream" },
    timeout: `${holdSeconds + 20}s`,
  });
  streamOpened.add(1);
  streamDuration.add((Date.now() - started) / 1000);
}

export function handleSummary(data) {
  const metric = (name, key) => (data.metrics[name] ? data.metrics[name].values[key] : null);
  const summary = {
    scenario: "sse_connections",
    connections: CONNECTIONS,
    hold: HOLD,
    streams_opened: metric("aesa_sse_streams_opened", "count"),
    stream_seconds_p95: metric("aesa_sse_stream_seconds", "p(95)"),
    http_req_duration_p95: metric("http_req_duration", "p(95)"),
    http_req_failed_rate: metric("http_req_failed", "rate"),
  };
  return {
    stdout: JSON.stringify(summary, null, 2) + "\n",
    [__ENV.SUMMARY_PATH || "benchmarks/results/last-sse.json"]: JSON.stringify(summary, null, 2),
  };
}
