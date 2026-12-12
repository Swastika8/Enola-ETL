FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ENOLA_MODE=hosted \
    HOME=/home/enola

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --gid 1000 enola-secrets \
    && useradd --create-home --user-group --uid 10001 enola \
    && usermod -aG enola-secrets enola \
    && install -d -m 0750 -o enola -g enola /data

COPY app.py etl.py generate_sample_data.py hosting.py imports.py sources.py validation.py workspace.css ./
COPY .streamlit/config.toml .streamlit/config.toml
RUN printf '\n[secrets]\nfiles = ["/home/enola/.streamlit/secrets.toml", "/app/.streamlit/secrets.toml", "/etc/secrets/enola-secrets.toml"]\n' \
    >> .streamlit/config.toml

USER enola
EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s \
    CMD ["python", "-c", "import os; from urllib.request import urlopen; port = os.getenv('PORT') or os.getenv('STREAMLIT_SERVER_PORT') or '8501'; urlopen('http://127.0.0.1:' + port + '/_stcore/health', timeout=3).close()"]
CMD ["python", "-m", "hosting"]
