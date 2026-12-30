FROM python:3.12-slim-bookworm AS base
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN useradd --create-home --uid 10001 scout

FROM base AS worker
COPY requirements.txt .
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/browsers
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1
RUN pip install --no-cache-dir -r requirements.txt && python -m playwright install --with-deps --only-shell chromium && rm -rf /var/lib/apt/lists/*
COPY scout/ scout/
USER scout
CMD ["python","-m","scout.worker"]

FROM node:24-bookworm-slim AS frontend
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM base AS web
COPY requirements-web.txt .
RUN pip install --no-cache-dir -r requirements-web.txt
COPY scout/ scout/
COPY --from=frontend /build/scout/static/dist/ scout/static/dist/
USER scout
EXPOSE 8000
CMD ["sh","-c","exec python -m uvicorn scout.web:app --host 0.0.0.0 --port ${PORT:-8000} --no-access-log"]
