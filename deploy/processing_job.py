"""SageMaker Processing Job + EventBridge schedule.

Two subcommands:

    python deploy/processing_job.py run       --image ... --role ...   # once, now
    python deploy/processing_job.py schedule  --image ... --role ...   # daily, durable

**Use `schedule`, not a cron inside a Studio space.** A crontab in a SageMaker
Studio notebook dies when the space stops, and it dies *silently* — the panel
simply stops updating while every dashboard still shows the last good file. An
EventBridge schedule invoking a Processing Job survives restarts, bills only the
minutes it runs, and records every firing.

Always `run` once before installing the schedule. The first execution is the one
that discovers a missing IAM permission or a wrong bucket, and finding that out
at 06:30 tomorrow is worse than finding it out now.
"""

from __future__ import annotations

import argparse
import json
import sys

import boto3

JOB_PREFIX = "realcast-fleet"
DEFAULT_INSTANCE = "ml.m5.2xlarge"
# A cold cache with survey microdata can legitimately take hours. The stopping
# condition is a runaway backstop, not an expected duration.
DEFAULT_MAX_RUNTIME_SECONDS = 4 * 60 * 60


def _environment(args: argparse.Namespace) -> dict[str, str]:
    env = {
        "REALCAST_S3_OUTPUT": args.s3_out,
        "REALCAST_OUTPUT_DIR": "/opt/ml/processing/output",
        "REALCAST_CACHE_DIR": "/opt/ml/processing/cache",
        "REALCAST_DATA_DIR": "/opt/ml/processing/data",
    }
    if args.s3_state:
        env["REALCAST_S3_STATE"] = args.s3_state
    if args.s3_data:
        env["REALCAST_S3_DATA"] = args.s3_data
    if args.cpi_base:
        env["REALCAST_CPI_BASE"] = args.cpi_base
    return env


def _job_definition(args: argparse.Namespace, job_name: str) -> dict:
    return {
        "ProcessingJobName": job_name,
        "AppSpecification": {"ImageUri": args.image},
        "RoleArn": args.role,
        "Environment": _environment(args),
        "ProcessingResources": {
            "ClusterConfig": {
                "InstanceCount": 1,
                "InstanceType": args.instance_type,
                # Brazil's PNADC alone is ~11 GB across its quarters; the volume
                # has to hold a cold-cache download plus the parsed cache.
                "VolumeSizeInGB": args.volume_gb,
            }
        },
        "StoppingCondition": {"MaxRuntimeInSeconds": args.max_runtime},
    }


def run_once(args: argparse.Namespace) -> None:
    client = boto3.client("sagemaker", region_name=args.region)
    stamp = __import__("time").strftime("%Y%m%d-%H%M%S")
    job_name = f"{JOB_PREFIX}-{stamp}"
    definition = _job_definition(args, job_name)

    print(json.dumps(definition, indent=2))
    client.create_processing_job(**definition)
    print(f"\nstarted {job_name}")
    print(
        f"follow it:  aws sagemaker describe-processing-job "
        f"--processing-job-name {job_name} --region {args.region}"
    )
    print(f"then check: aws s3 cp {args.s3_out.rstrip('/')}/MANIFEST.json -")


def install_schedule(args: argparse.Namespace) -> None:
    """Create an EventBridge schedule that fires a Processing Job daily."""
    client = boto3.client("scheduler", region_name=args.region)

    # The job name must be unique per firing; <aws.scheduler.scheduled-time> is
    # substituted by EventBridge at invocation. Reusing one fixed name would make
    # every firing after the first fail with a name conflict — and the failure
    # would sit in EventBridge's logs, not anywhere anyone looks.
    payload = _job_definition(args, f"{JOB_PREFIX}-<aws.scheduler.scheduled-time>")

    definition = {
        "Name": args.schedule_name,
        "ScheduleExpression": args.cron,
        "ScheduleExpressionTimezone": "UTC",
        "FlexibleTimeWindow": {"Mode": "OFF"},
        "Target": {
            "Arn": "arn:aws:scheduler:::aws-sdk:sagemaker:createProcessingJob",
            "RoleArn": args.schedule_role,
            "Input": json.dumps(payload),
            "RetryPolicy": {"MaximumRetryAttempts": 2},
        },
        "Description": "Daily realcast fleet build: real GDP per capita, 40 economies",
    }

    try:
        client.create_schedule(**definition)
        print(f"created schedule {args.schedule_name} ({args.cron} UTC)")
    except client.exceptions.ConflictException:
        client.update_schedule(**definition)
        print(f"updated existing schedule {args.schedule_name} ({args.cron} UTC)")

    print(
        "\nMost days every source is unchanged and the run finishes fast; the run "
        "after each national-accounts release does the real work."
    )
    print("Verify tomorrow's firing wrote a fresh MANIFEST.json before relying on it.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    for name in ("run", "schedule"):
        p = sub.add_parser(name)
        p.add_argument("--image", required=True, help="ECR image URI")
        p.add_argument("--role", required=True, help="SageMaker execution role ARN")
        p.add_argument("--s3-out", required=True, help="s3://bucket/exports")
        p.add_argument("--s3-state", default="", help="s3://bucket/state (parse cache)")
        p.add_argument("--s3-data", default="", help="s3://bucket/data/raw (manual microdata)")
        p.add_argument("--region", default="us-east-1")
        p.add_argument("--instance-type", default=DEFAULT_INSTANCE)
        p.add_argument("--volume-gb", type=int, default=100)
        p.add_argument("--max-runtime", type=int, default=DEFAULT_MAX_RUNTIME_SECONDS)
        p.add_argument("--cpi-base", default="", help="CPI base period, e.g. 2015")
        if name == "schedule":
            p.add_argument("--schedule-role", required=True, help="EventBridge Scheduler role ARN")
            p.add_argument("--schedule-name", default="realcast-daily")
            p.add_argument("--cron", default="cron(30 6 * * ? *)")

    return parser


def main() -> int:
    args = build_parser().parse_args()
    if not args.s3_state:
        print(
            "WARNING: --s3-state is unset. The parse cache will not persist between "
            "runs, so every run re-downloads and re-parses every survey period.",
            file=sys.stderr,
        )
    if args.command == "run":
        run_once(args)
    else:
        install_schedule(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
