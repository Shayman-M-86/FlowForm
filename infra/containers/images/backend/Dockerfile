# syntax=docker/dockerfile:1
ARG PYTHON_IMAGE=python:3.15.2-slim-trixie@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e

# Build stage: resolves the locked environment. ada-url (via auth0-api-python,
# which caps it below 2.0) has no CPython 3.15 wheel, so it compiles from source
# here; the compiler stays out of the runtime image.
FROM ${PYTHON_IMAGE} AS build

COPY --from=ghcr.io/astral-sh/uv:0.11.31@sha256:ecd4de2f060c64bea0ff8ecb182ddf46ba3fcccdc8a60cfdbaf20d1a047d7437 /uv /uvx /bin/

RUN apt-get update \
    && apt-get install -y --no-install-recommends g++ \
    && rm -rf /var/lib/apt/lists/*

ENV UV_PROJECT_ENVIRONMENT=/opt/flowform/backend-venv \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=0

WORKDIR /app

# Local wheel/workspace inputs must exist before resolving the locked project.
COPY backend/pyproject.toml backend/uv.lock ./
COPY backend/packages/flowform-cache/wheels/ packages/flowform-cache/wheels/
RUN uv sync --frozen --no-default-groups --no-install-project

# Runtime stage: the same base image, the built environment, and the app.
FROM ${PYTHON_IMAGE}

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/opt/flowform/backend-venv \
    PATH="/opt/flowform/backend-venv/bin:$PATH"

WORKDIR /app

COPY --from=build /opt/flowform/backend-venv /opt/flowform/backend-venv
# RDS IAM authentication requires TLS. Pin the regional AWS trust bundle so
# verify-full validates both the certificate chain and the RDS endpoint name.
ADD --checksum=sha256:d73890748b5a95551800df8a6f07c9c800e32ed34da7e6c9505918bf8ac2398b \
    https://truststore.pki.rds.amazonaws.com/ap-southeast-2/ap-southeast-2-bundle.pem \
    /etc/ssl/certs/aws-rds-ap-southeast-2-bundle.pem

COPY backend/app/ app/
COPY backend/scripts/healthcheck.py backend/scripts/start.sh backend/scripts/seed-permissions.sh scripts/

EXPOSE 5000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "/app/scripts/healthcheck.py"]

CMD ["bash", "/app/scripts/start.sh"]
