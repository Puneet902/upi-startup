# syntax=docker/dockerfile:1.7
# Build from the repository root:  docker build -f services/{{ cookiecutter.service_name }}/Dockerfile .
# Non-root, no build tools in the final image, read-only filesystem friendly (docs/06 §3.6).
ARG SERVICE_DIR=services/{{ cookiecutter.service_name }}

FROM python:3.12.16-slim-bookworm AS build
ARG SERVICE_DIR
COPY --from=ghcr.io/astral-sh/uv:0.5.11 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
COPY libs/py-common libs/py-common
COPY ${SERVICE_DIR}/pyproject.toml ${SERVICE_DIR}/uv.lock ${SERVICE_DIR}/
WORKDIR /src/${SERVICE_DIR}
RUN uv sync --frozen --no-dev --no-editable
COPY ${SERVICE_DIR}/app ./app
COPY ${SERVICE_DIR}/migrations ./migrations
COPY ${SERVICE_DIR}/alembic.ini ./alembic.ini

FROM python:3.12.16-slim-bookworm
ARG SERVICE_DIR
# Apply Debian security updates published after the base image snapshot (Trivy gate, docs/06 §3.6).
RUN apt-get update \
    && apt-get -y upgrade \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
COPY --from=build /opt/venv /opt/venv
COPY --from=build /src/${SERVICE_DIR}/app /srv/app
COPY --from=build /src/${SERVICE_DIR}/migrations /srv/migrations
COPY --from=build /src/${SERVICE_DIR}/alembic.ini /srv/alembic.ini
ENV PATH=/opt/venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
USER 10001
EXPOSE 8000
CMD ["uvicorn", "app.main:build_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]
