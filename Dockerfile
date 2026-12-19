FROM python:3.12-slim AS base

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
	PYTHONUNBUFFERED=1 \
	PIP_NO_CACHE_DIR=1 \
	PIP_DISABLE_PIP_VERSION_CHECK=1

COPY requirements-common.txt ./

FROM base AS api
COPY requirements-api.txt ./
RUN pip install -r requirements-api.txt
COPY core ./core
COPY contracts ./contracts
COPY models ./models
COPY helpers ./helpers
COPY routers ./routers
COPY schemas ./schemas
COPY service ./service
COPY AI ./AI
COPY alembic ./alembic
COPY alembic.ini main.py ./
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--log-level", "warning"]
