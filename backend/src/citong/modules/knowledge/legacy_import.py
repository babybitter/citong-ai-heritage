import argparse
import hashlib
import json
from getpass import getpass
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

import httpx


def payloads(manifest, ledger):
    rows = {r["original_id"]: r for r in ledger["rows"]}
    if len(rows) != len(manifest["records"]) or ledger["approved_for_publication"] != 0:
        raise ValueError("knowledge quarantine ledger disagrees with this import")
    for record in manifest["records"]:
        raw = json.dumps(record["original_record"], sort_keys=True, ensure_ascii=False)
        digest = hashlib.sha256(raw.encode()).hexdigest()
        identifier = record["legacy_id"]
        if digest != rows[identifier]["original_record_sha256"]:
            raise ValueError("source hash differs from knowledge quarantine ledger")
        content = record["original_record"]
        yield {
            "code": "legacy." + identifier,
            "edition": digest,
            "title": content["title"],
            "source_reference": manifest["source_path"],
            "rights_reference": "未取得正式可发布用途核准",
            "professional_scope": "heritage.knowledge",
            "materials": ["未核验"],
            "applicability": rows[identifier]["conclusion"],
            "original_text": raw,
            "origin": "legacy_quarantine",
            "valid_from": "2026-12-01T00:00:00Z",
            "reason": "保留历史清单原记录和核验分流结论",
        }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--origin", required=True)
    parser.add_argument("--project", type=UUID, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--ledger", type=Path, required=True)
    args = parser.parse_args()
    url = urlsplit(args.origin)
    if (
        url.path not in {"", "/"}
        or url.query
        or url.fragment
        or url.username
        or (url.scheme != "https" and (url.scheme != "http" or url.hostname != "127.0.0.1"))
    ):
        parser.error("trusted HTTPS or loopback HTTP origin required")
    materials = list(
        payloads(
            json.loads(args.manifest.read_text(encoding="utf-8")),
            json.loads(args.ledger.read_text(encoding="utf-8")),
        )
    )
    cookie = "__Host-citong_session" if url.scheme == "https" else "citong_dev_session"
    with httpx.Client(
        base_url=args.origin, cookies={cookie: getpass("Session token: ")}, follow_redirects=False
    ) as client:
        session = client.get("/api/auth/session")
        session.raise_for_status()
        csrf = session.json()["csrf_token"]
        for body in materials:
            response = client.post(
                f"/api/projects/{args.project}/knowledge/documents/import",
                json=body,
                headers={
                    "Origin": args.origin.rstrip("/"),
                    "X-CSRF-Token": csrf,
                    "Idempotency-Key": "legacy-" + body["edition"],
                },
            )
            response.raise_for_status()
            if response.json()["result"]["state"] != "quarantined":
                raise ValueError("expected quarantined import")
            print(body["code"], "quarantined")


if __name__ == "__main__":
    main()
