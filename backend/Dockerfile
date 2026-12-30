# syntax=docker/dockerfile:1.7
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/home/appuser/.local/bin:$PATH"
WORKDIR /app

RUN groupadd -g 10001 appgroup && \
    useradd -u 10001 -g appgroup -s /bin/sh -m appuser

COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --user -r requirements.txt && \
    mkdir -p /home/appuser/.local && \
    cp -a /root/.local/. /home/appuser/.local/ 2>/dev/null || true && \
    chown -R appuser:appgroup /home/appuser/.local

COPY --chown=appuser:appgroup app ./app
COPY --chown=appuser:appgroup alembic.ini .
COPY --chown=appuser:appgroup migrations ./migrations
RUN mkdir -p /app/data/medical_documents && chown -R appuser:appgroup /app/data

USER 10001:10001
EXPOSE 8000
CMD ["sh","-c","alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload"]
