# Stage 1: Build React Dashboard
FROM node:22-alpine AS frontend_builder
WORKDIR /frontend
COPY frontend/package.json ./
RUN npm install
COPY frontend/ .
RUN npm run build

# Stage 2: Combined FastAPI + Python Automation Worker + Static Dashboard
FROM python:3.12-slim
WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ENABLE_EMBEDDED_WORKER=true \
    STATIC_DASHBOARD_DIR=/app/static_dashboard

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc libpq-dev curl && \
    rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ .
COPY templates/ /app/templates/
COPY --from=frontend_builder /frontend/dist /app/static_dashboard

EXPOSE 8000

CMD ["sh", "-c", "uvicorn api.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
