# Single-command offline container build and clean-room run path:
#   docker compose build --no-cache && docker compose run --rm verify
# Clean teardown, volumes included:
#   docker compose down -v --remove-orphans
# The image installs the pinned real drivers from requirements.lock
# and packages only the starting business source, the database init
# script, the fixtures and the task instruction. Grading material,
# solution material and audit material never enter the image.
FROM python:3.12.7-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/workspace

WORKDIR /app

COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock

COPY workspace/ ./workspace/
COPY db/init/ ./db/init/
COPY fixtures/ ./fixtures/
COPY instruction.md ./

RUN useradd --create-home --uid 10001 sandbox \
    && chown -R sandbox:sandbox /app
USER sandbox

CMD ["python3", "-B", "-m", "app"]
