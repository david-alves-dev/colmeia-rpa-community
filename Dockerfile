FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

# backend/, frontend/, sdk/ and, when present, landing/ (the site is optional):
# .dockerignore lets only those in
COPY . .

RUN useradd --create-home --uid 1000 monitor && chown -R monitor /app
USER monitor

WORKDIR /app/backend
EXPOSE 8000

# --proxy-headers: behind a load balancer/reverse proxy doing HTTPS. Only
# the proxies in FORWARDED_ALLOW_IPS (read by uvicorn; default 127.0.0.1)
# may set X-Forwarded-For/-Proto: trusting any address would let anyone
# reaching the port fake their IP past the login limits. Set it to the
# proxy's address, or "*" only when the port is reachable by the proxy alone.
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
