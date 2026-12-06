import argparse
import json
import os

from citong.settings import Settings
from citong.worker.runner import WorkerRunner, check_worker_readiness


def main() -> int:
    parser = argparse.ArgumentParser(description="Citong durable background job worker")
    parser.add_argument("--check", action="store_true", help="check PG + Redis worker readiness")
    parser.add_argument("--once", action="store_true", help="reconcile and process at most one job")
    parser.add_argument("--drain", action="store_true", help="drain ready jobs then exit")
    parser.add_argument("--loop", action="store_true", help="run continuous worker loop")
    parser.add_argument("--worker-id", default=None, help="explicit worker identifier")
    parser.add_argument("--max-jobs", type=int, default=None, help="stop after N processed jobs")
    parser.add_argument("--poll-seconds", type=float, default=1.0, help="queue wait interval")
    parser.add_argument(
        "--env-file",
        default=None,
        help="explicit env file path overriding CITONG_WORKER_ENV_FILE/.env",
    )
    parser.add_argument(
        "--service-token-env",
        default="CITONG_WORKER_SERVICE_TOKEN",
        help="env var holding optional worker service credential token",
    )
    args = parser.parse_args()
    env_file = args.env_file or os.environ.get("CITONG_TEST_ENV_FILE")
    settings = Settings(_env_file=env_file) if env_file else Settings()

    if args.check:
        report = check_worker_readiness(settings)
        print(json.dumps(report, ensure_ascii=False))
        return 0 if report["job_processing_ready"] else 2

    if not settings.database_url or not settings.redis_url:
        print(json.dumps({"error": "worker_configuration_missing"}, ensure_ascii=False))
        return 2

    service_token = os.environ.get(args.service_token_env) if args.service_token_env else None
    with WorkerRunner(settings, worker_id=args.worker_id, service_token=service_token) as runner:
        if args.once:
            result = runner.run_once(wait_seconds=0.0)
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.drain:
            items = runner.drain(max_jobs=args.max_jobs or 100)
            print(json.dumps({"drained": len(items), "outcomes": items}, ensure_ascii=False))
            return 0
        if args.loop:
            summary = runner.run_loop(poll_seconds=args.poll_seconds, max_jobs=args.max_jobs)
            print(json.dumps(summary, ensure_ascii=False))
            return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
