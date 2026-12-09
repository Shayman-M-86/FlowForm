# syntax=docker/dockerfile:1
FROM python:3.14.6-slim-trixie@sha256:cea0e6040540fb2b965b6e7fb5ffa00871e632eef63719f0ea54bca189ce14a6

COPY --from=ghcr.io/astral-sh/uv:0.11.31@sha256:ecd4de2f060c64bea0ff8ecb182ddf46ba3fcccdc8a60cfdbaf20d1a047d7437 /uv /uvx /bin/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/opt/flowform/backend-venv \
    UV_LINK_MODE=copy \
    PATH="/opt/flowform/backend-venv/bin:$PATH"

WORKDIR /app

# Retain FlowForm's regional trust bundle for verified RDS TLS connections.
ADD --checksum=sha256:d73890748b5a95551800df8a6f07c9c800e32ed34da7e6c9505918bf8ac2398b \
    https://truststore.pki.rds.amazonaws.com/ap-southeast-2/ap-southeast-2-bundle.pem \
    /etc/ssl/certs/aws-rds-ap-southeast-2-bundle.pem

# Local wheel/workspace inputs must exist before resolving the locked project.
COPY pyproject.toml uv.lock ./
COPY packages/flowcheck/pyproject.toml packages/flowcheck/pyproject.toml
COPY packages/flowform-cache/wheels/ packages/flowform-cache/wheels/
RUN uv sync --locked --no-default-groups --no-install-project

COPY app/ app/
COPY scripts/healthcheck.py scripts/start.sh scripts/

EXPOSE 5000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "/app/scripts/healthcheck.py"]

CMD ["bash", "/app/scripts/start.sh"]
