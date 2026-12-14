FROM python:3.13-slim AS base
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 HF_HOME=/hf-cache
# Security fixes for the base image's packages, and the packaging tools it ships with.
RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/* \
    && pip install --upgrade "setuptools>=78.1.1" "wheel>=0.46.2"
COPY requirements.txt constraints.txt ./
RUN pip install -c constraints.txt torch --index-url https://download.pytorch.org/whl/cpu
RUN pip install -r requirements.txt -c constraints.txt
RUN useradd --uid 10001 --create-home app && mkdir /hf-cache && chown app /hf-cache
COPY app ./app

FROM base AS dev
COPY requirements-dev.txt pytest.ini ./
RUN pip install -r requirements-dev.txt
COPY tests ./tests

FROM base AS runtime
USER app
EXPOSE 8100
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8100"]
