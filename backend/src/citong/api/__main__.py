"""Local API entry with mandatory safe logging and no raw access/proxy headers."""

import argparse
from pathlib import Path

import uvicorn


def main():
    parser = argparse.ArgumentParser(description="Citong API with T039 value-free logging")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be in 1..65535")
    config = Path(__file__).resolve().parents[3] / "logging.json"
    if not config.is_file():
        parser.error("bundled safe logging configuration is missing")
    uvicorn.run(
        "citong.main:app",
        host="127.0.0.1",
        port=args.port,
        log_config=str(config),
        access_log=False,
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
