FROM python:3.12-slim AS build
WORKDIR /app
RUN pip install --no-cache-dir poetry==2.1.1
COPY pyproject.toml poetry.lock ./
RUN poetry check --lock && POETRY_VIRTUALENVS_IN_PROJECT=true poetry install --only main --no-root --no-interaction

FROM python:3.12-slim
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
ENV PATH="/app/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY framesurfer/ ./
RUN mkdir /data /keys && chown 10001:10001 /data /keys
RUN python -c "import secrets,pathlib; pathlib.Path('/tmp/build-key').write_text(secrets.token_urlsafe(64))" \
 && SECRET_KEY_FILE=/tmp/build-key FRAME_HOST=localhost python manage.py collectstatic --noinput \
 && unlink /tmp/build-key
USER 10001:10001
CMD ["gunicorn","framesurfer.wsgi:application","--bind=0.0.0.0:8000","--workers=2","--forwarded-allow-ips=","--graceful-timeout=20"]
