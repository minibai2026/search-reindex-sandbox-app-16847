# Pinned offline runtime. No package installation step exists, so
# the build needs nothing beyond the base image already present on
# the host. The single-command build and clean-room run path is:
#   docker compose build --no-cache && docker compose run --rm sandbox
FROM python:3.12.7-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/workspace

WORKDIR /app

# Solve container isolation: only the task statement and the
# starting business code, fixtures included, are copied into the
# image. The .dockerignore file excludes the same material from
# the build context, so isolation holds at both layers.
COPY instruction.md ./
COPY workspace/ ./workspace/

RUN useradd --create-home --uid 10001 sandbox \
    && chown -R sandbox:sandbox /app
USER sandbox

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python3 -c "from app.fixtures import make_old_index; make_old_index()"

CMD ["python3", "-m", "app"]
