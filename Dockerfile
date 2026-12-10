# Nifty Options Desk: hosted image (see deploy/README.md). Same code as the Mac; DESK_PASSWORD turns on hosted mode.
FROM python:3.15-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Asia/Kolkata
WORKDIR /app
COPY requirements.txt .
# uvicorn[standard] speed-ups may lack wheels for a new Python: fall back to the plain packages (same behaviour)
RUN pip install --no-cache-dir -r requirements.txt || pip install --no-cache-dir fastapi uvicorn httpx pyyaml
COPY app app
COPY config config
COPY static static
COPY local_mcp local_mcp
RUN mkdir -p data .secrets
# only the local reverse proxy (Caddy, HTTPS) talks to it
CMD ["uvicorn", "app.gateway:app", "--host", "127.0.0.1", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "127.0.0.1"]
