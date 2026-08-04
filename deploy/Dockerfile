# Image for the scheduled SageMaker Processing Job.
#
# The scheduled build runs NO LLM — it is deterministic. No Anthropic key is
# baked in or needed at run time; the box needs only outbound HTTPS for the free
# statistical APIs and S3 access. Discovery (the agentic part) runs on a
# developer's machine, and its output is committed, reviewed YAML.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

# libgomp is needed by scipy/statsmodels wheels; curl is for container health checks.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgomp1 curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/realcast

# Dependencies first, so a code change does not invalidate the wheel layer.
COPY pyproject.toml ./
RUN pip install --upgrade pip && pip install '.[microdata]' || pip install .

COPY realcast/ ./realcast/
COPY configs/ ./configs/
COPY deploy/entrypoint.sh ./deploy/entrypoint.sh
RUN pip install --no-deps -e . && chmod +x deploy/entrypoint.sh

ENTRYPOINT ["/opt/realcast/deploy/entrypoint.sh"]
