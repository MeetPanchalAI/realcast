#!/usr/bin/env bash
# Scheduled fleet build. Runs inside the SageMaker Processing Job container.
#
# `set -u` is deliberate: an unset REALCAST_S3_OUTPUT would otherwise make the run
# succeed while publishing nowhere — a job that reports success and produces no
# artefact is the worst of both outcomes.
set -euo pipefail

echo "realcast fleet build starting at $(date -u +%FT%TZ)"
echo "  output : ${REALCAST_S3_OUTPUT}"
echo "  state  : ${REALCAST_S3_STATE:-<unset — cache will not persist between runs>}"
echo "  data   : ${REALCAST_S3_DATA:-<unset — manual-tier microdata unavailable>}"

if [[ -z "${REALCAST_S3_STATE:-}" ]]; then
  # Not fatal, but it means every run re-downloads and re-parses every survey
  # period from scratch. Loud, because the symptom is a slow job, not a failure.
  echo "WARNING: REALCAST_S3_STATE is unset. The parse cache will not persist," >&2
  echo "         so this run starts cold and refetches everything." >&2
fi

python -m realcast.cli fleet --verbose
status=$?

echo "realcast fleet build finished at $(date -u +%FT%TZ) with status ${status}"
exit "${status}"
