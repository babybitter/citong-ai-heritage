"""Export the actual application OpenAPI without opening DB/storage connections."""

import argparse
import json
from pathlib import Path

from citong.main import create_app
from citong.settings import Settings


def document():
    # Export a documented local/test cookie configuration; no credentials are loaded.
    return create_app(Settings(_env_file=None, app_env="test")).openapi()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    rendered = json.dumps(document(), ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    if args.check:
        if not args.output.exists() or args.output.read_text(encoding="utf-8") != rendered:
            raise SystemExit("openapi_baseline_drift")
        print("OpenAPI baseline matches actual registered routes.")
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
        print("Exported implemented-route OpenAPI.")


if __name__ == "__main__":
    main()
