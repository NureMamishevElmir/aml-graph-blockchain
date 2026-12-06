# Образ для сервісів api та oracle (Python 3.13 + залежності ML для оцінювання).
# Збірка з кореня репозиторію: docker build -f docker/python.Dockerfile -t aml-python .
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app PIP_NO_CACHE_DIR=1
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 curl \
    && rm -rf /var/lib/apt/lists/*

# Залежності з requirements.txt без ноутбуків і графіків; torch — CPU-збірка.
COPY requirements.txt /tmp/requirements.txt
RUN grep -vE '^(nbconvert|nbformat|ipykernel|matplotlib|seaborn|pytest)==' /tmp/requirements.txt > /tmp/req.txt \
    && pip install --extra-index-url https://download.pytorch.org/whl/cpu -r /tmp/req.txt

COPY api /app/api
COPY oracle /app/oracle
COPY ml/__init__.py /app/ml/__init__.py
COPY ml/src /app/ml/src

EXPOSE 8000
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
