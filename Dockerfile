FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATABASE_PATH=/app/data/volunteers.db
RUN groupadd -g 10001 volunteer && useradd --no-log-init -u 10001 -g volunteer volunteer
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir data && chown volunteer:volunteer data
COPY app.py llm.py schema.sql ./
COPY templates templates
COPY static static
USER volunteer
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).close()"
CMD ["waitress-serve", "--listen=0.0.0.0:8000", "--call", "app:create_app"]
