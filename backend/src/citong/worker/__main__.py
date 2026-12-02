"""Module entry is available; dispatch must not silently pretend to process jobs."""

import argparse
import json


def main() -> int:
    parser = argparse.ArgumentParser(description="Citong worker entry")
    parser.add_argument(
        "--check", action="store_true", help="check module entry, not job readiness"
    )
    args = parser.parse_args()
    if args.check:
        print(json.dumps({"entry": "citong.worker", "job_processing_ready": False}))
        return 0
    parser.exit(2, "Worker dispatch is not implemented; complete T050 before starting jobs.\n")


if __name__ == "__main__":
    raise SystemExit(main())
