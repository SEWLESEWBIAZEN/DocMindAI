# syntax=docker/dockerfile:1
#
# Targets:
#   dev      - all dependencies incl. dev tools; source bind-mounted by Compose.
#   runtime  - minimal production image: no compilers, no uv, non-root user.

ARG PYTHON_VERSION=3.12

# --------------------------------------------------------------------------- #
FROM python:${PYTHON_VERSION}-slim-bookworm AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
# Tesseract OCR (scanned PDFs, ADR 0011) with English language data.
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
 && rm -rf /var/lib/apt/lists/*
RUN pip install "uv==0.11.32"
WORKDIR /app

# --------------------------------------------------------------------------- #
FROM base AS dev
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project
COPY . .
RUN uv sync --frozen
ENV PATH="/opt/venv/bin:${PATH}"
EXPOSE 8000
CMD ["uvicorn", "documind.asgi:app", "--host", "0.0.0.0", "--port", "8000", "--reload", "--reload-dir", "src"]

# --------------------------------------------------------------------------- #
FROM base AS builder
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

# --------------------------------------------------------------------------- #
# The DocuMind product guide (docs/product-guide), indexed as platform knowledge by
# `documind-manage platform-knowledge ingest` (ADR 0044). It lives outside this build
# context, so it comes in through a named build context:
#   docker build --build-context product-guide=docs/product-guide --target runtime backend
# Without one this empty stage is used: the image has no guide and ingestion reports it.
FROM scratch AS product-guide

# --------------------------------------------------------------------------- #
FROM python:${PYTHON_VERSION}-slim-bookworm AS runtime
# Tesseract OCR (scanned PDFs, ADR 0011) with English language data.
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
 && rm -rf /var/lib/apt/lists/*
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:${PATH}"
RUN groupadd --system --gid 10001 documind \
 && useradd --system --uid 10001 --gid documind --no-create-home --shell /usr/sbin/nologin documind
WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY alembic.ini ./
COPY alembic ./alembic
COPY alembic_dataplane ./alembic_dataplane
COPY --from=product-guide / /app/product-guide/
# Fail the build, not production, when a runtime import is missing (e.g. kombu's
# undeclared dependency on packaging).
RUN python -c "import kombu.transport.redis, celery, documind.main, documind.worker.tasks, documind.cli"
USER documind
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/live', timeout=4).status != 200)"]
# Trusted proxy IPs come from FORWARDED_ALLOW_IPS (read by uvicorn), set at deploy time.
CMD ["uvicorn", "documind.asgi:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--timeout-graceful-shutdown", "20"]

# --------------------------------------------------------------------------- #
# Customer-hosted processing worker (MI-7): runs in the customer's network.
FROM runtime AS customer-worker
HEALTHCHECK NONE
ENTRYPOINT ["documind-worker"]

# --------------------------------------------------------------------------- #
# Scheduled encrypted backups (infra/backup): runtime + PostgreSQL 16 client tools.
FROM runtime AS backup
USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl gnupg \
 && install -d /usr/share/postgresql-common/pgdg \
 && curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
 && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt bookworm-pgdg main" > /etc/apt/sources.list.d/pgdg.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends postgresql-client-16 \
 && apt-get purge -y gnupg curl && apt-get autoremove -y && rm -rf /var/lib/apt/lists/*
# Scripts come from infra/backup via a named build context:
#   docker build --build-context backup-scripts=infra/backup --target backup backend
COPY --chmod=0755 --from=backup-scripts backup.sh restore.sh schedule.sh /usr/local/bin/
# The archive directory must exist, owned by the backup user: otherwise Docker creates the
# "backups" volume's mount point as root and every run fails with "Permission denied".
RUN install -d -o documind -g documind -m 0700 /backups
USER documind
HEALTHCHECK NONE
ENTRYPOINT ["/usr/local/bin/schedule.sh"]
