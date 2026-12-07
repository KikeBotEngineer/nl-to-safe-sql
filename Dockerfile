# ponytail: tag sin digest; para builds reproducibles fijar python:3.12-slim-bookworm@sha256:...
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    CHINOOK_DB=/srv/data/chinook.db

WORKDIR /srv

# Código, dependencias y modelo spaCy (versión fija). Todo queda como root, solo lectura para "app".
COPY pyproject.toml ./
COPY app ./app
COPY scripts ./scripts
RUN pip install . \
 && pip install https://github.com/explosion/spacy-models/releases/download/es_core_news_sm-3.8.0/es_core_news_sm-3.8.0-py3-none-any.whl#sha256=e451a83d6df79b87e9eed0cb553f03e99e36a3bab18a7b79f0dcfd1fdf875e12

# Chinook con versión fija + SHA-256 (el script aborta si no coincide)
RUN python scripts/download_chinook.py

# Sin LLM por defecto: no se incluye ninguna clave; se inyecta en runtime si se quiere activar.
RUN useradd --system --no-create-home --shell /usr/sbin/nologin app
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health', timeout=3)"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
