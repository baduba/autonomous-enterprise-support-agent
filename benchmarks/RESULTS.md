# Benchmark results

Status: **no run recorded yet.**

This file is intentionally empty of numbers. Publishing figures that were not
produced by a reproducible run would be misleading, so the table stays blank
until someone executes the commands in [README.md](./README.md) on a documented
machine.

## Template

| Date | Machine | Mode | Stage (VUs) | Duration | Iterations | Req/s | Error rate | p95 | Run p95 | Completed | First bottleneck |
|---|---|---|---|---|---|---|---|---|---|---|---|
| _pending_ | _pending_ | mock | 10 | 2m | | | | | | | |
| _pending_ | _pending_ | mock | 100 | 2m | | | | | | | |
| _pending_ | _pending_ | mock | 500 | 3m | | | | | | | |
| _pending_ | _pending_ | mock | 1000 | 3m | | | | | | | |
| _pending_ | _pending_ | mock | 2000 | 3m | | | | | | | |
| _pending_ | _pending_ | mock | 4000 | 3m | | | | | | | |

The 4,000 concurrent session target is an engineering goal, not a measured
result. `AESA_RUN_DISPATCH=queue` plus the worker service is the configuration
intended for that scale; see [docs/architecture.md](../docs/architecture.md).
