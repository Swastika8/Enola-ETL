FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ENOLA_MODE=hosted \
    HOME=/home/enola

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --user-group --uid 10001 enola \
    && install -d -m 0750 -o enola -g enola /data

COPY app.py etl.py imports.py sources.py validation.py workspace.css ./
COPY .streamlit/config.toml .streamlit/config.toml

USER enola
EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8501/_stcore/health', timeout=3).close()"]
CMD ["streamlit", "run", "app.py", "--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true"]
