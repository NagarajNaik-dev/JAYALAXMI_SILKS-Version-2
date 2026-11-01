# ==============================================================================
# Jayalaxmi Silks — Production Dockerfile
# Optimized for cloud deployments (Render, Railway, Fly.io, Cloud Run, etc.)
# ==============================================================================

FROM python:3.11-slim

# Prevent Python from writing bytecode (.pyc) files and enable unbuffered logging
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=5000

# Set work directory
WORKDIR /app

# Install minimal OS dependencies if needed (curl for healthchecks)
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Layer Caching: Copy requirements first and install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -U pip \
    && pip install --no-cache-dir -r requirements.txt

# Copy the application source code into the container
COPY . .

# Expose default HTTP port
EXPOSE 5000

# Run production WSGI server via Gunicorn
# Binds dynamically to the $PORT env var injected by cloud platforms (defaults to 5000)
# --forwarded-allow-ips="*" ensures Gunicorn forwards proxy headers (X-Forwarded-Proto, etc.) from Render
CMD exec gunicorn --bind 0.0.0.0:${PORT:-5000} --workers 2 --threads 4 --timeout 120 --forwarded-allow-ips="*" --access-logfile - --error-logfile - app:app
