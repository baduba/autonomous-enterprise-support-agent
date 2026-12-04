export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/$/, "") ?? "http://localhost:8080/api/v1";

const TOKEN_KEY = "aesa.token";

export type Role = "employee" | "support_agent" | "sre" | "approver" | "auditor" | "admin";

export interface Me {
  user_id: string;
  tenant_id: string;
  email: string;
  full_name: string;
  role: Role;
  locale: string;
  permissions: string[];
}

export interface SessionSummary {
  id: string;
  title: string;
  status: string;
  scenario: string | null;
  user_id: string;
  created_at: string;
  updated_at: string;
}

export interface ChatMessage {
  id: string;
  session_id: string;
  role: "user" | "assistant";
  content: string;
  run_id: string | null;
  created_at: string;
  meta: Record<string, unknown>;
}

export interface RunStep {
  seq: number;
  node: string;
  agent: string;
  status: string;
  summary: string;
  latency_ms: number;
  detail: Record<string, unknown>;
  started_at: string;
  created_at: string;
}

export interface ToolCall {
  id: string;
  tool: string;
  args: Record<string, unknown>;
  status: string;
  risk: string;
  approval_id: string | null;
  result: Record<string, unknown> | null;
  error: string | null;
  blocked_reason: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface StageUsage {
  calls: number;
  prompt_tokens: number;
  completion_tokens: number;
  tokens: number;
  cost_usd: number;
  model: string;
}

export interface OpsRuntime {
  queue: {
    queued: number;
    running: number;
    awaiting_approval: number;
    wait: { samples: number; p50_seconds: number | null; p95_seconds: number | null };
    max_depth: number;
  };
  runs_by_status: Record<string, number>;
  workers: {
    concurrency_per_process: number;
    instances: number | null;
    active_runs: number | null;
    capacity: number | null;
    utilization: number | null;
  };
  dlq: { depth: number; items: DlqItem[] };
  circuits: Record<string, { open: boolean; failures: number }>;
  recovered_runs_total: number | null;
  components: Record<string, string>;
  sources: Record<string, string>;
  unavailable: Record<string, string>;
}

export interface RunDetail {
  run: {
    id: string;
    session_id: string;
    status: string;
    current_node: string;
    scenario: string | null;
    iterations: number;
    trace_id: string | null;
    error: string | null;
    started_at: string;
    finished_at: string | null;
    state: Record<string, unknown>;
  };
  steps: RunStep[];
  tool_calls: ToolCall[];
  approvals: Approval[];
  usage_by_stage?: Record<string, StageUsage>;
  stage_of_node?: Record<string, string>;
}

export interface Approval {
  id: string;
  run_id: string;
  session_id: string;
  tool: string;
  args: Record<string, unknown>;
  risk: string;
  reason: string;
  status: string;
  requested_by: string;
  decided_by: string | null;
  decision_note: string | null;
  created_at: string;
  expires_at: string;
  decided_at: string | null;
}

export interface Incident {
  id: string;
  ref: string;
  subject: string;
  description: string;
  severity: string;
  status: string;
  session_id: string | null;
  assignee: string | null;
  sla_due_at: string | null;
  resolution: string | null;
  evidence: Record<string, unknown>[];
  trace_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface GovernanceUser {
  user_id: string;
  email: string;
  role: string;
  blocked: boolean;
  allowed_models: string[];
  allowed_providers: string[];
  day_limit_usd: number;
  month_limit_usd: number;
  rpm: number | null;
  tpm: number | null;
  max_tokens: number | null;
  max_calls: number | null;
  max_concurrency: number | null;
  spent_usd: number;
  reserved_usd: number;
  unknown_usd: number;
  ratio: number;
}

export interface GovernanceSnapshot {
  disabled_models: string[];
  tenant_day_limit_usd: number;
  tenant_month_limit_usd: number;
  alert_thresholds: number[];
  users: GovernanceUser[];
}

export interface GovernanceUpdate {
  user_day_usd?: number | null;
  user_month_usd?: number | null;
  allowed_models?: string[] | null;
  allowed_providers?: string[] | null;
  rpm?: number | null;
  tpm?: number | null;
  max_tokens?: number | null;
  max_calls?: number | null;
  max_concurrency?: number | null;
  blocked?: boolean | null;
  reason?: string;
}

export interface FaultState {
  active: boolean;
  mode: string;
  delay_ms: number;
  expires_at: number;
}

export interface DlqItem {
  run_id: string;
  tenant_id: string;
  reason: string;
  attempts: number;
  at: string;
}

export interface DashboardSummary {
  window_hours: number;
  sessions_total: number;
  sessions_active: number;
  runs_total: number;
  runs_completed: number;
  runs_escalated: number;
  runs_failed: number;
  autonomous_resolution_rate: number;
  escalation_rate: number;
  tool_success_rate: number;
  policy_blocks: number;
  approvals_pending: number;
  incidents_open: number;
  p50_latency_ms: number;
  p95_latency_ms: number;
  p99_latency_ms: number;
  ttft_ms_p50: number;
  tokens_total: number;
  cost_usd_total: number;
  data_source: string;
  by_scenario: Record<string, number>;
  by_severity: Record<string, number>;
  timeseries: { ts: string; runs: number; cost_usd: number }[];
}

export interface FinOpsSummary {
  period_days: number;
  total_requests: number;
  total_cost_usd: number;
  simulated_requests: number;
  real_requests: number;
  avg_cost_per_session_usd: number;
  avg_latency_ms: number;
  cache_hit_rate: number;
  budget_user_usd_month: number;
  budget_tenant_usd_month: number;
  tenant_spend_usd_month: number;
  by_model: { key: string; requests: number; prompt_tokens: number; completion_tokens: number; cost_usd: number }[];
  by_stage: { key: string; requests: number; prompt_tokens: number; completion_tokens: number; cost_usd: number }[];
  tool_cost: {
    tool: string;
    runs: number;
    cost_usd: number;
    cost_per_run_usd: number;
    basis: string;
  }[];
  cost_per_resolved_incident_usd: number;
  avg_agent_iterations: number;
  soft_alert: boolean;
  token_quota: number;
  projected: Record<string, number>;
  assumptions: Record<string, number>;
}

export interface Scenario {
  id: string;
  intent: string;
  title_pt: string;
  title_en: string;
  description_pt: string;
  description_en: string;
  sample_pt: string;
  sample_en: string;
  expected: string;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null) {
  if (typeof window === "undefined") return;
  if (token) window.localStorage.setItem(TOKEN_KEY, token);
  else window.localStorage.removeItem(TOKEN_KEY);
}

export async function apiFetch<T>(
  path: string,
  init: RequestInit & { token?: string | null } = {},
): Promise<T> {
  const token = init.token ?? getToken();
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const response = await fetch(`${API_BASE}${path}`, { ...init, headers, cache: "no-store" });
  if (!response.ok) {
    let code = `http_${response.status}`;
    let message = response.statusText;
    try {
      const body = await response.json();
      code = body?.error?.code ?? code;
      message = body?.error?.message ?? message;
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(response.status, code, message);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export const api = {
  login: (email: string, password: string) =>
    apiFetch<{ access_token: string; expires_in: number; user: Me }>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
      token: null,
    }),
  me: () => apiFetch<Me>("/auth/me"),
  demoUsers: () =>
    apiFetch<{ demo_mode: boolean; password: string; users: { email: string; full_name: string; role: Role; tenant: string; locale: string }[] }>(
      "/auth/demo-users",
      { token: null },
    ),
  config: () =>
    apiFetch<{ demo_mode: boolean; llm_mode: string; llm_simulated: boolean; locales: string[] }>(
      "/config",
      { token: null },
    ),
  scenarios: () => apiFetch<{ scenarios: Scenario[] }>("/scenarios", { token: null }),
  sessions: () => apiFetch<{ items: SessionSummary[]; total: number }>("/sessions"),
  session: (id: string, token?: string) =>
    apiFetch<{ session: SessionSummary; messages: ChatMessage[]; runs: Record<string, unknown>[] }>(
      `/sessions/${id}`,
      { token },
    ),
  createSession: (title?: string, token?: string) =>
    apiFetch<SessionSummary>("/sessions", {
      method: "POST",
      body: JSON.stringify({ title }),
      token,
    }),
  sendMessage: (
    sessionId: string,
    content: string,
    options: { fault?: string | null; scenario?: string | null; token?: string } = {},
  ) =>
    apiFetch<{ run_id: string; session_id: string; message_id: string; status: string }>(
      `/sessions/${sessionId}/messages`,
      {
        method: "POST",
        body: JSON.stringify({
          content,
          fault: options.fault ?? null,
          scenario: options.scenario ?? null,
        }),
        token: options.token,
      },
    ),
  run: (id: string, token?: string) => apiFetch<RunDetail>(`/runs/${id}`, { token }),
  approvals: (status?: string) =>
    apiFetch<Approval[]>(`/approvals${status ? `?status=${status}` : ""}`),
  decide: (id: string, decision: "approved" | "rejected", note?: string, token?: string) =>
    apiFetch<Approval>(`/approvals/${id}/decision`, {
      method: "POST",
      body: JSON.stringify({ decision, note }),
      token,
    }),
  incidents: () => apiFetch<{ items: Incident[]; total: number }>("/incidents"),
  incidentStats: () =>
    apiFetch<{ by_status: Record<string, number>; by_severity: Record<string, number>; sla_breached: number }>(
      "/incidents/stats",
    ),
  dashboard: (hours = 24) => apiFetch<DashboardSummary>(`/metrics/summary?hours=${hours}`),
  finops: (days = 30) => apiFetch<FinOpsSummary>(`/finops/summary?days=${days}`),
  overview: (hours = 24) =>
    apiFetch<{
      dashboard: DashboardSummary;
      finops: FinOpsSummary;
      runtime: Record<string, unknown>;
    }>(`/observability/overview?hours=${hours}`),
  audit: (limit = 50) => apiFetch<{ items: AuditItem[]; total: number }>(`/audit?limit=${limit}`),
  verifyAudit: () =>
    apiFetch<{ valid: boolean; checked: number; reason: string | null; broken_at: number | null }>(
      "/audit/verify",
    ),
  policies: () => apiFetch<PolicyRule[]>("/policies"),
  tools: () => apiFetch<{ role: string; tools: ToolInfo[]; risks: Record<string, string> }>("/tools/catalog"),
  resetDemo: () => apiFetch<{ reset: boolean }>("/admin/demo/reset", { method: "POST" }),
  governance: () => apiFetch<GovernanceSnapshot>("/admin/governance"),
  governanceUpdate: (userId: string, payload: GovernanceUpdate) =>
    apiFetch<{ ok: boolean; user_id: string; effective: Record<string, unknown> }>(
      `/admin/governance/users/${userId}`,
      { method: "PUT", body: JSON.stringify(payload) },
    ),
  governanceToggleModel: (model: string, disabled: boolean) =>
    apiFetch<{ ok: boolean; disabled_models: string[] }>("/admin/governance/models", {
      method: "PUT",
      body: JSON.stringify({ model, disabled }),
    }),
  governanceInference: (enabled: boolean) =>
    apiFetch<{ ok: boolean; inference_enabled: boolean }>(
      `/admin/governance/inference?enabled=${enabled}`,
      { method: "POST" },
    ),
  governanceState: () =>
    apiFetch<{ inference_enabled: boolean; circuit_breakers: Record<string, { open: boolean; failures: number }> }>(
      "/admin/governance/state",
    ),
  failures: () =>
    apiFetch<{ modes: { mode: string; description: string }[]; current: FaultState }>(
      "/admin/failures",
    ),
  failureActivate: (mode: string, delayMs = 0, ttlSeconds = 300) =>
    apiFetch<{ ok: boolean; current: FaultState }>("/admin/failures", {
      method: "POST",
      body: JSON.stringify({ mode, delay_ms: delayMs, ttl_seconds: ttlSeconds }),
    }),
  failureClear: () =>
    apiFetch<{ ok: boolean; current: FaultState }>("/admin/failures", { method: "DELETE" }),
  opsRuntime: () => apiFetch<OpsRuntime>("/ops/runtime"),
  dlq: () => apiFetch<{ total: number; items: DlqItem[] }>("/admin/dlq"),
  dlqReprocess: (runId: string) =>
    apiFetch<{ ok: boolean; run_id: string; dispatched: boolean }>(
      `/admin/dlq/${runId}/reprocess`,
      { method: "POST" },
    ),
};

export interface AuditItem {
  seq: number;
  actor_id: string | null;
  actor_role: string;
  action: string;
  resource: string;
  decision: string;
  payload: Record<string, unknown>;
  prev_hash: string;
  entry_hash: string;
  created_at: string;
}

export interface PolicyRule {
  id: string;
  title: string;
  description: string;
  severity: string;
  enforcement: string;
}

export interface ToolInfo {
  name: string;
  description: string;
  risk: string;
  requires_approval: boolean;
  allowed_roles: string[];
  allowed_for_caller: boolean;
  parameters: Record<string, string>;
  category: string;
}
