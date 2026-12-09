FROM node:24-alpine AS frontend
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    iputils-ping \
    ca-certificates \
    gcc \
    build-essential \
    libssl-dev \
    libffi-dev \
  && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt && useradd --uid 10001 --create-home oti
COPY backend ./backend
COPY inventory ./inventory
COPY demo ./demo
COPY scripts/initialize_container.py ./scripts/initialize_container.py
COPY scripts/pki.py ./scripts/pki.py
COPY --from=frontend /build/dist ./frontend/dist
RUN mkdir -p /app/data/v2/app /app/data/v2/demo && chown -R oti:oti /app/data
USER oti
EXPOSE 8080
CMD ["python","-m","uvicorn","backend.app:app","--host","0.0.0.0","--port","8080","--no-access-log"]
