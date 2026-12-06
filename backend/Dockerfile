FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends g++ && rm -rf /var/lib/apt/lists/*
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend ./backend
COPY ml ./ml
COPY reports ./reports
RUN mkdir -p /data && useradd --system --uid 10001 --home /app debugmind && chown -R debugmind:debugmind /app /data
USER 10001
ENV PYTHONPATH=/app:/app/backend
EXPOSE 8000
# Railway and other hosts inject PORT; local Docker runs retain port 8000.
CMD ["sh", "-c", "python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
