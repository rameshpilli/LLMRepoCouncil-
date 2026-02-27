FROM python:3.11-slim

WORKDIR /app

# Install git (needed for repo cloning)
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*

# Copy project files
COPY pyproject.toml README.md ./
COPY backend/ ./backend/

# Install Python dependencies
RUN pip install --no-cache-dir .

# Create data directory
RUN mkdir -p /app/data/runs

# Environment
ENV HOST=0.0.0.0
ENV PORT=8001
ENV CORS_ORIGINS=""

EXPOSE 8001

# Health check
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8001/')"

CMD ["python", "-m", "backend.main"]
