FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV STATE_DIR=/data PYTHONUNBUFFERED=1
# One worker, because runs in progress are kept in memory.
CMD ["sh", "-c", "uvicorn oauth_guide.site:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*' --timeout-graceful-shutdown 5"]
