// Load profile against the SIMULATED LLM provider, so the numbers measure the
// platform (API, orchestration, DB, sandbox) rather than vendor latency.
//
//   k6 run -e STAGE=10 -e DURATION=2m benchmarks/k6/load_mock_llm.js
//
// Stages are explicit so every published number can be tied to a command and a
// duration. Only the numbers actually printed by a run may be reported.
//
// Each VU authenticates as its own seeded user: the API rate limit is per
// principal, so a single shared token would measure the guardrail instead of the
// platform. See benchmarks/RESULTS.md for both measurements.
import http from "k6/http";
import exec from "k6/execution";
import { check, sleep } from "k6";
import { Trend, Rate, Counter } from "k6/metrics";

const BASE = __ENV.BASE_URL || "http://localhost:8080/api/v1";
const PASSWORD = __ENV.DEMO_PASSWORD || "demo-only-ChangeMe1";
const STAGE = __ENV.STAGE || "10";
const DURATION = __ENV.DURATION || "2m";
const POLL_MS = Number(__ENV.POLL_MS || "500");
const POLL_TIMEOUT_MS = Number(__ENV.POLL_TIMEOUT_MS || "30000");
const USERS = (
  __ENV.USERS ||
  "ana.silva,joao.pereira,bruno.costa,carla.souza,diego.lima,elisa.rocha"
)
  .split(",")
  .map((name) => `${name.trim()}@acme.example`);

const stageProfiles = {
  10: [{ duration: DURATION, target: 10 }],
  50: [
    { duration: "1m", target: 25 },
    { duration: DURATION, target: 50 },
  ],
  100: [
    { duration: "1m", target: 50 },
    { duration: DURATION, target: 100 },
  ],
  250: [
    { duration: "2m", target: 125 },
    { duration: DURATION, target: 250 },
  ],
  500: [
    { duration: "2m", target: 200 },
    { duration: DURATION, target: 500 },
  ],
  1000: [
    { duration: "3m", target: 500 },
    { duration: DURATION, target: 1000 },
  ],
  2000: [
    { duration: "4m", target: 1000 },
    { duration: DURATION, target: 2000 },
  ],
  4000: [
    { duration: "5m", target: 2000 },
    { duration: DURATION, target: 4000 },
  ],
};

export const options = {
  scenarios: {
    support_sessions: {
      executor: "ramping-vus",
      startVUs: 0,
      stages: stageProfiles[STAGE] || stageProfiles[10],
      gracefulRampDown: "30s",
    },
  },
  thresholds: {
    // Thresholds encode the engineering target, not a measured claim. The two
    // safety thresholds abort the run instead of letting a saturated stack keep
    // consuming the shared host.
    http_req_failed: [{ threshold: "rate<0.10", abortOnFail: true, delayAbortEval: "15s" }],
    http_req_duration: [{ threshold: "p(95)<8000", abortOnFail: true, delayAbortEval: "15s" }],
    aesa_run_completed: [{ threshold: "rate>0.80", abortOnFail: true, delayAbortEval: "60s" }],
  },
  summaryTrendStats: ["avg", "min", "med", "p(50)", "p(95)", "p(99)", "max"],
};

const runLatency = new Trend("aesa_run_latency_ms", true);
const runCompleted = new Rate("aesa_run_completed");
const runFailed = new Rate("aesa_run_failed");
const runPaused = new Rate("aesa_run_paused");
const rateLimited = new Counter("aesa_rate_limited");

const SETTLED = ["completed", "escalated", "failed", "blocked", "awaiting_approval"];
const MAX_QUEUE = Number(__ENV.MAX_QUEUE || "80");
const METRICS_URL = __ENV.METRICS_URL || BASE.replace("/api/v1", "") + "/metrics";

function abortIfSaturated() {
  // Cheap guard: a growing queue means the workers are behind and the next stage
  // would only add noise (and load) to a machine that is already saturated.
  const response = http.get(METRICS_URL, { tags: { name: "guard_metrics" } });
  if (response.status !== 200) return;
  const match = response.body.match(/aesa_queue_depth\s+(\d+)/);
  if (match && Number(match[1]) > MAX_QUEUE) {
    exec.test.abort(`queue depth ${match[1]} exceeded MAX_QUEUE=${MAX_QUEUE}`);
  }
}

function login(email) {
  const response = http.post(
    `${BASE}/auth/login`,
    JSON.stringify({ email, password: PASSWORD }),
    { headers: { "Content-Type": "application/json" }, tags: { name: "auth_login" } },
  );
  check(response, { "login ok": (r) => r.status === 200 });
  return response.status === 200 ? response.json("access_token") : null;
}

// VU-scoped token: one login per VU lifetime, not per iteration.
let vuToken = null;

export function setup() {
  // Fail fast on a broken stack instead of producing minutes of noise.
  const token = login(USERS[0]);
  if (!token) throw new Error("cannot authenticate the load generator");
  return { ok: true };
}

export default function () {
  if (__ITER % 5 === 0) abortIfSaturated();
  if (vuToken === null) {
    vuToken = login(USERS[(exec.vu.idInTest - 1) % USERS.length]);
  }
  if (!vuToken) {
    runFailed.add(1);
    return;
  }
  const headers = { "Content-Type": "application/json", Authorization: `Bearer ${vuToken}` };

  const session = http.post(`${BASE}/sessions`, JSON.stringify({ title: "k6 load" }), {
    headers,
    tags: { name: "session_create" },
  });
  if (session.status === 429) {
    rateLimited.add(1);
    sleep(1);
    return;
  }
  if (session.status !== 201) {
    runFailed.add(1);
    return;
  }
  const sessionId = session.json("id");

  const prompts = [
    "Minha conta está bloqueada, preciso de acesso.",
    "Não consigo conectar na VPN, diz que o certificado expirou.",
    "O checkout está retornando erro 500 para todos os clientes.",
  ];
  const message = http.post(
    `${BASE}/sessions/${sessionId}/messages`,
    JSON.stringify({ content: prompts[Math.floor(Math.random() * prompts.length)] }),
    { headers, tags: { name: "message_create" } },
  );
  if (message.status === 429) {
    rateLimited.add(1);
    sleep(1);
    return;
  }
  if (message.status !== 202) {
    runFailed.add(1);
    return;
  }
  const runId = message.json("run_id");

  const started = Date.now();
  let status = "queued";
  while (Date.now() - started < POLL_TIMEOUT_MS) {
    sleep(POLL_MS / 1000);
    const detail = http.get(`${BASE}/runs/${runId}`, { headers, tags: { name: "run_poll" } });
    if (detail.status === 429) {
      rateLimited.add(1);
      continue;
    }
    if (detail.status !== 200) continue;
    status = detail.json("run.status");
    if (SETTLED.includes(status)) break;
  }
  runLatency.add(Date.now() - started);
  runCompleted.add(status === "completed");
  runFailed.add(status === "failed");
  runPaused.add(status === "awaiting_approval");

  sleep(1);
}

export function handleSummary(data) {
  const metric = (name, key) => (data.metrics[name] ? data.metrics[name].values[key] : null);
  const summary = {
    stage: STAGE,
    duration: DURATION,
    poll_ms: POLL_MS,
    vus_max: metric("vus_max", "max"),
    iterations: metric("iterations", "count"),
    requests: metric("http_reqs", "count"),
    http_req_duration_p50: metric("http_req_duration", "p(50)"),
    http_req_duration_p95: metric("http_req_duration", "p(95)"),
    http_req_duration_p99: metric("http_req_duration", "p(99)"),
    http_req_failed_rate: metric("http_req_failed", "rate"),
    run_latency_p95: metric("aesa_run_latency_ms", "p(95)"),
    run_completed_rate: metric("aesa_run_completed", "rate"),
    run_failed_rate: metric("aesa_run_failed", "rate"),
    run_paused_rate: metric("aesa_run_paused", "rate"),
    rate_limited: metric("aesa_rate_limited", "count"),
  };
  const path = __ENV.SUMMARY_PATH || "benchmarks/results/last-run.json";
  return {
    stdout: JSON.stringify(summary, null, 2) + "\n",
    [path]: JSON.stringify(summary, null, 2),
  };
}
