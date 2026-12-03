# Security policy

## Reporting

Do not open a public issue for a vulnerability. Report privately to the maintainer of this
repository (see the GitHub profile) with: affected component, reproduction steps and impact.

## Scope

This project is a portfolio reference implementation running on **synthetic data**. It does not
connect to real corporate systems and ships no production credentials.

## Security design in one page

- The LLM is never the security authority: `PolicyEngine` denies by rule, not by model opinion.
- Every tool declares risk, allowed roles and whether approval is required; unknown tools are denied.
- The sandbox independently re-checks role and tenant on each call (defense in depth).
- High-risk actions require a human approval bound to action, target and expiry, with segregation
  of duties.
- Audit is append-only with a per-tenant SHA-256 hash chain; `GET /api/v1/audit/verify` detects
  tampering.
- Untrusted content is scanned for instruction-injection in data mode; the request itself is
  scanned in request mode and forces a security classification when it matches.
- Inputs and outputs are validated with Pydantic and sanitised before persistence or display.
- Secrets come from environment variables; production startup refuses development defaults.

Full mapping of threats to controls: [docs/threat-model.md](docs/threat-model.md).

## Supported versions

Only the `main` branch is supported. This is a demonstration project, not a supported product.

## License

Apache-2.0 — see [LICENSE](LICENSE).
