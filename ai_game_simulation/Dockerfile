# Stage 1: Build frontend
FROM node:22-alpine AS frontend-builder

WORKDIR /app/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: Python backend (non-root)
FROM python:3.12-slim

WORKDIR /app

# Create unprivileged runtime user
RUN addgroup --system appgroup && adduser --system --ingroup appgroup appuser

# Install dependencies
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Copy backend source and built frontend
COPY src/ ./src/
COPY --from=frontend-builder /app/frontend/dist ./frontend/dist

# Create writable data/art directories owned by appuser
RUN mkdir -p /app/data/art && chown -R appuser:appgroup /app

ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app
ENV DATABASE_PATH=/app/data/games.db
ENV ART_DIR=/app/data/art

EXPOSE 8080

USER appuser

CMD ["python", "-m", "uvicorn", "src.api.main:app", "--host", "0.0.0.0", "--port", "8080"]
