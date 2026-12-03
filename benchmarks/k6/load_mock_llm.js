// Load profile against the SIMULATED LLM provider, so the numbers measure the
// platform (API, orchestration, DB, sandbox) rather than vendor latency.
//
//   k6 run -e STAGE=100 benchmarks/k6/load_mock_llm.js
//
// Stages are explicit so every published number can be tied to a command and a
// duration. Only the numbers actually printed by a run may be reported.
import http from "k6/http";
import { check, sleep } from "k6";
import { Trend, Rate, Counter } from "k6/metrics";

const BASE = __ENV.BASE_URL || "http://localhost:8080/api/v1";
const PASSWORD = __ENV.DEMO_PASSWORD || "demo-only-ChangeMe1";
const STAGE = __ENV.STAGE || "10";
const DURATION = __ENV.DURATION || "2m";

const stageProfiles = {
  10: [{ duration: DURATION, target: 10 }],
  100: [{ duration: "1m", target: 50 }, { duration: DURATION, target: 100 }],
  500: [{ duration: "2m", target: 200 }, { duration: DURATION, target: 500 }],
  1000: [{ duration: "3m", target: 500 }, { duration: DURATION, target: 1000 }],
  2000: [{ duration: "4m", target: 1000 }, { duration: DURATION, target: 2000 }],
  4000: [{ duration: "5m", target: 2000 }, { duration: DURATION, target: 4000 }],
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
    // Thresholds encode the engineering target, not a measured claim.
    http_req_failed: ["rate<0.02"],
    http_req_duration: ["p(95)<3000"],
    aesa_run_completed: ["rate>0.9"],
  },
  summaryTrendStats: ["avg", "min", "med", "p(50)", "p(95)", "p(99)", "max"],
};

const runLatency = new Trend("aesa_run_latency_ms", true);
const runCompleted = new Rate("aesa_run_completed");
const runFailed = new Rate("aesa_run_failed");
const tokensSeen = new Counter("aesa_tokens_seen");

export function setup() {
  const login = http.post(
    `${BASE}/auth/login`,
    JSON.stringify({ email: "bruno.costa@acme.example", password: PASSWORD }),
    { headers: { "Content-Type": "application/json" } },
  );
  check(login, { "login ok": (r) => r.status === 200 });
  return { token: login.json("access_token") };
}

export default function (data) {
  const headers = {
    "Content-Type": "application/json",
    Authorization: `Bearer ${data.token}`,
  };

  const session = http.post(`${BASE}/sessions`, JSON.stringify({ title: "k6 load" }), { headers });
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
    { headers },
  );
  if (message.status !== 202) {
    runFailed.add(1);
    return;
  }
  const runId = message.json("run_id");

  const started = Date.now();
  let status = "queued";
  for (let attempt = 0; attempt < 60; attempt += 1) {
    sleep(0.25);
    const detail = http.get(`${BASE}/runs/${runId}`, { headers });
    if (detail.status !== 200) continue;
    status = detail.json("run.status");
    if (["completed", "escalated", "failed", "blocked", "awaiting_approval"].includes(status)) {
      break;
    }
  }
  runLatency.add(Date.now() - started);
  runCompleted.add(status === "completed");
  runFailed.add(status === "failed");

  const metrics = http.get(`${BASE.replace("/api/v1", "")}/metrics`);
  if (metrics.status === 200) {
    const match = metrics.body.match(/aesa_llm_tokens_total\{[^}]*\}\s+(\d+)/);
    if (match) tokensSeen.add(Number(match[1]));
  }
  sleep(1);
}

export function handleSummary(data) {
  const summary = {
    stage: STAGE,
    duration: DURATION,
    vus_max: data.metrics.vus_max ? data.metrics.vus_max.values.max : null,
    iterations: data.metrics.iterations ? data.metrics.iterations.values.count : null,
    http_req_duration_p95: data.metrics.http_req_duration
      ? data.metrics.http_req_duration.values["p(95)"]
      : null,
    http_req_failed_rate: data.metrics.http_req_failed
      ? data.metrics.http_req_failed.values.rate
      : null,
    run_latency_p95: data.metrics.aesa_run_latency_ms
      ? data.metrics.aesa_run_latency_ms.values["p(95)"]
      : null,
    run_completed_rate: data.metrics.aesa_run_completed
      ? data.metrics.aesa_run_completed.values.rate
      : null,
  };
  return {
    stdout: JSON.stringify(summary, null, 2) + "\n",
    "benchmarks/results/last-run.json": JSON.stringify(summary, null, 2),
  };
}
