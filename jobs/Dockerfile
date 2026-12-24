# The box the scraper runs in. Build it from the top folder of the repository (jobs/compose.yaml does that).
ARG BASE=python:3.12-slim-trixie
FROM ${BASE}

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PLAYWRIGHT_BROWSERS_PATH=/opt/browsers HOME=/tmp JOBS_OUTPUT=/output
WORKDIR /app

# Exact versions, each checked against its fingerprint (see requirements.txt)
COPY jobs/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt \
    && python -m patchright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/* /tmp/*

COPY scrapling /app/scrapling
COPY jobs /app/jobs

# From here on nothing runs as administrator
RUN useradd --uid 1000 --no-create-home --shell /usr/sbin/nologin scraper && install -d -o scraper /output
USER scraper

ENTRYPOINT ["python", "-m", "jobs"]
CMD ["--help"]
