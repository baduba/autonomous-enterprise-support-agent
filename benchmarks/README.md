# Benchmarks

Two modes exist on purpose, and their numbers are never mixed:

1. **Mock LLM** (`benchmarks/k6/load_mock_llm.js`) — the deterministic simulated
   provider. Latency here measures the platform: HTTP, orchestration, Postgres,
   the sandbox and SSE. It is the only mode used for capacity claims.
2. **Real LLM** — the same script with `AESA_LLM_MODE=litellm`. Numbers depend on
   the vendor and the network, and cost real money.

## Running

```bash
# stack up (mock LLM)
make up

# progressive stages: 10 -> 100 -> 500 -> 1000 -> 2000 -> 4000 virtual users
k6 run -e STAGE=10   -e DURATION=2m benchmarks/k6/load_mock_llm.js
k6 run -e STAGE=100  -e DURATION=2m benchmarks/k6/load_mock_llm.js
k6 run -e STAGE=500  -e DURATION=3m benchmarks/k6/load_mock_llm.js
k6 run -e STAGE=1000 -e DURATION=3m benchmarks/k6/load_mock_llm.js
k6 run -e STAGE=2000 -e DURATION=3m benchmarks/k6/load_mock_llm.js
k6 run -e STAGE=4000 -e DURATION=3m benchmarks/k6/load_mock_llm.js
```

## Recording results

`benchmarks/results/last-run.json` is written by the script. Copy it to a dated
file and fill `benchmarks/RESULTS.md` with:

- hardware (CPU, RAM, disk), OS and Docker version;
- the exact command, stage and duration;
- measured throughput, error rate, p50/p95/p99, run latency and completion rate;
- resource usage (Grafana/Prometheus snapshots);
- observed limits and the first bottleneck.

**Nothing goes in RESULTS.md that was not printed by an actual run.** Until a
run is performed on a given machine, the file states `No run recorded yet`.

## Vocabulary

Connected sessions, sessions issuing requests, workflows running and concurrent
LLM calls are different quantities. Report them separately — a "4000 session"
claim means nothing if it means "4000 idle SSE connections".
