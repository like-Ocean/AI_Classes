FROM python:3.12-slim AS base

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
	PYTHONUNBUFFERED=1 \
	PIP_NO_CACHE_DIR=1 \
	PIP_DISABLE_PIP_VERSION_CHECK=1

COPY requirements.txt .

RUN pip install --upgrade pip && \
	pip install --index-url https://download.pytorch.org/whl/cpu \
	--extra-index-url https://pypi.org/simple \
	-r requirements.txt

# Native office parser runs only in the worker image, under a separate UID.
FROM base AS media-worker
RUN apt-get update && apt-get install -y --no-install-recommends \
    libreoffice-impress fonts-dejavu-core fonts-liberation util-linux passwd && \
    rm -rf /var/lib/apt/lists/* && \
    useradd --uid 10001 --no-create-home converter && \
    mkdir -p /root/uploads /root/processed /work && chmod 700 /root && \
    chmod 711 /work && ln -s /root/uploads /app/uploads && ln -s /root/processed /app/processed
COPY . .
CMD ["python", "-m", "worker"]

FROM base AS api
COPY . .
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
