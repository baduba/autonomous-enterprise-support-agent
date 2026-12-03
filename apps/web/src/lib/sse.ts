"use client";

import { useEffect, useRef, useState } from "react";

import { API_BASE, getToken } from "./api";

export interface StreamEvent {
  id: number;
  type: string;
  data: Record<string, unknown>;
  at: number;
}

export type StreamState = "idle" | "connecting" | "open" | "closed" | "error";

/**
 * Subscribes to a run's SSE stream. EventSource cannot send headers, so the token
 * goes in the query string — the API accepts it for this endpoint only, and the
 * connection is read-only.
 */
export function useRunStream(runId: string | null) {
  const [events, setEvents] = useState<StreamEvent[]>([]);
  const [state, setState] = useState<StreamState>("idle");
  const sourceRef = useRef<EventSource | null>(null);

  useEffect(() => {
    setEvents([]);
    if (!runId) {
      setState("idle");
      return;
    }
    const token = getToken();
    if (!token) {
      setState("error");
      return;
    }

    const url = `${API_BASE}/runs/${runId}/events?token=${encodeURIComponent(token)}`;
    let closed = false;
    let attempt = 0;

    function connect() {
      if (closed) return;
      setState("connecting");
      const source = new EventSource(url, { withCredentials: false });
      sourceRef.current = source;

      source.onopen = () => {
        attempt = 0;
        setState("open");
      };

      source.onmessage = (event) => ingest(event);
      const knownTypes = [
        "step.started",
        "step.completed",
        "tool.started",
        "tool.completed",
        "policy.decision",
        "approval.requested",
        "approval.decided",
        "verification.completed",
        "run.completed",
        "run.failed",
      ];
      for (const type of knownTypes) {
        source.addEventListener(type, (event) => ingest(event as MessageEvent));
      }

      function ingest(event: MessageEvent) {
        try {
          const data = JSON.parse(event.data) as Record<string, unknown>;
          const id = Number(event.lastEventId || 0);
          setEvents((current) =>
            current.some((item) => item.id === id && id !== 0)
              ? current
              : [...current, { id, type: event.type, data, at: Date.now() }],
          );
        } catch {
          /* ignore malformed frame */
        }
      }

      source.onerror = () => {
        source.close();
        if (closed) return;
        const finished = events.some(
          (event) => event.type === "run.completed" || event.type === "run.failed",
        );
        if (finished) {
          setState("closed");
          return;
        }
        attempt += 1;
        setState("error");
        const backoff = Math.min(8000, 500 * 2 ** attempt);
        window.setTimeout(connect, backoff);
      };
    }

    connect();
    return () => {
      closed = true;
      sourceRef.current?.close();
      sourceRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runId]);

  return { events, state };
}
