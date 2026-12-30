# The box the scraper runs in. Build it from the top folder of the repository (jobs/compose.yaml does that).
ARG BASE=python:3.12-slim-trixie

# Job Finder's readers: exactly this version of them, without its saved jobs. Change the number to take a newer one.
FROM ${BASE} AS job-finder
ARG JOB_FINDER_VERSION=e389d9af75a122cc03bfbe77aca5766a82fdbc45
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates
WORKDIR /job-finder
RUN git init -q . \
    && git remote add origin https://github.com/jologuevarra555-hue/Job-board.git \
    && git sparse-checkout set --no-cone /pipeline/ /scripts/ /sources.json \
    && git fetch -q --depth 1 --filter=blob:none origin ${JOB_FINDER_VERSION} \
    && git checkout -q FETCH_HEAD \
    && rm -rf .git

FROM ${BASE}

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PLAYWRIGHT_BROWSERS_PATH=/opt/browsers HOME=/tmp JOBS_OUTPUT=/output
WORKDIR /app

# Exact versions, each checked against its fingerprint (see requirements.txt)
COPY jobs/requirements.txt /tmp/requirements.txt
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates openssh-client \
    && pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt \
    && python -m patchright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/* /tmp/*

COPY scrapling /app/scrapling
COPY jobs /app/jobs
COPY --from=job-finder /job-finder /job-finder

# From here on nothing runs as administrator
RUN useradd --uid 1000 --no-create-home --shell /usr/sbin/nologin scraper && install -d -o scraper /output /work /post \
    && install -d -o scraper -m 700 /key
USER scraper

ENTRYPOINT ["python", "-m", "jobs"]
CMD ["--help"]
