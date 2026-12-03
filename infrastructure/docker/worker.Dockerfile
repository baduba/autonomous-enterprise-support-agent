# syntax=docker/dockerfile:1.7
FROM python:3.12-slim AS builder
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 UV_SYSTEM_PYTHON=1
WORKDIR /build
RUN pip install --no-cache-dir uv==0.5.13
COPY pyproject.toml README.md ./
COPY services ./services
COPY packages ./packages
RUN uv pip install --system --no-cache .

FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 AESA_RUN_DISPATCH=queue
RUN groupadd --gid 10001 aesa && useradd --uid 10001 --gid aesa --create-home aesa
WORKDIR /app
COPY --from=builder /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin
USER aesa
CMD ["python", "-m", "aesa_worker.main"]
