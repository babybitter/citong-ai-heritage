"""Scan recognized secret patterns; emit locations, never matched values.

Scans Git tracked + nonignored untracked files, generated frontend dist, and
every reachable local Git commit. Binary/oversized files are explicitly counted.
This is a bounded pattern check, not a guarantee that arbitrary secrets are absent.
"""

import argparse
import hashlib
import json
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path

PATTERNS = {
    "openai_key": r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}\b",
    "github_token": r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b",
    "aws_access_id": r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b",
    "private_key": r"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----",
    "credential_url": r"\b(?:postgres(?:ql)?|redis|https?)://[^\s/:]+:[^\s/@]+@",
}
MAX_BYTES = 5 * 1024 * 1024


def redact(text):
    text = re.sub(
        r"-----BEGIN (?P<label>(?:[A-Z0-9]+ )?PRIVATE KEY)-----[\s\S]*?"
        r"(?:-----END (?P=label)-----|$)",
        "[REDACTED PRIVATE KEY BLOCK]",
        text,
    )
    for pattern in PATTERNS.values():
        text = re.sub(pattern, "[REDACTED]", text)
    return text


def inspect_bytes(data, location):
    if len(data) > MAX_BYTES:
        return [], "oversized"
    if b"\x00" in data:
        return [], "binary"
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return [], "non_utf8"
    found = []
    for kind, pattern in PATTERNS.items():
        for match in re.finditer(pattern, content):
            found.append(
                {
                    "location": location,
                    "line": content.count("\n", 0, match.start()) + 1,
                    "kind": kind,
                    "match_sha256": hashlib.sha256(match.group().encode()).hexdigest(),
                }
            )
    return found, "text"


def git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True
    ).stdout


def scan(root, history=True):
    report = {
        "scope": "tracked+nonignored-untracked+frontend-dist+reachable-local-commits",
        "patterns": list(PATTERNS),
        "max_file_bytes": MAX_BYTES,
        "files": 0,
        "history_commits": 0,
        "history_unique_blobs": 0,
        "skipped": {},
        "findings": [],
        "reviewed_nonsecret_matches": [],
    }
    allow_path = root / "scripts/quality/secret-nonsecrets.json"
    allowances = (
        json.loads(allow_path.read_text(encoding="utf-8"))
        if allow_path.exists()
        else []
    )
    today = datetime.now(UTC).date().isoformat()

    def inspect(data, location, source_path=None):
        findings, kind = inspect_bytes(data, location)
        for finding in findings:
            allowed = next(
                (
                    item
                    for item in allowances
                    if item["path"] == (source_path or finding["location"])
                    and item["kind"] == finding["kind"]
                    and item["match_sha256"] == finding["match_sha256"]
                    and item["expires_on"] >= today
                ),
                None,
            )
            finding.pop("match_sha256")
            if allowed:
                report["reviewed_nonsecret_matches"].append(
                    dict(finding, exception_id=allowed["id"], reason=allowed["reason"])
                )
            else:
                report["findings"].append(finding)
        if kind != "text":
            report["skipped"][kind] = report["skipped"].get(kind, 0) + 1

    paths = {
        p.decode("utf-8")
        for p in git(
            root, "ls-files", "-z", "--cached", "--others", "--exclude-standard"
        ).split(b"\0")
        if p
    }
    paths.update(
        p.relative_to(root).as_posix()
        for p in (root / "frontend/dist").rglob("*")
        if p.is_file()
    )
    for relative in sorted(paths):
        path = root / relative
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            report["findings"].append(
                {
                    "location": relative,
                    "line": 0,
                    "kind": "unscanned_external_or_symlink",
                }
            )
            continue
        if not path.is_file():
            continue
        report["files"] += 1
        if path.stat().st_size > MAX_BYTES:
            report["skipped"]["oversized"] = report["skipped"].get("oversized", 0) + 1
            continue
        inspect(path.read_bytes(), relative)
    if history:
        commits = git(root, "rev-list", "--all").decode().splitlines()
        report["history_commits"] = len(commits)
        seen = set()
        for commit in commits:
            for row in git(root, "ls-tree", "-r", "-z", commit).split(b"\0"):
                if not row:
                    continue
                meta, raw_path = row.split(b"\t", 1)
                _, object_type, blob = meta.decode().split()
                if object_type != "blob" or blob in seen:
                    continue
                seen.add(blob)
                size = int(git(root, "cat-file", "-s", blob))
                if size > MAX_BYTES:
                    report["skipped"]["oversized"] = (
                        report["skipped"].get("oversized", 0) + 1
                    )
                    continue
                inspect(
                    git(root, "cat-file", "blob", blob),
                    f"{commit}:{raw_path.decode('utf-8')}",
                    raw_path.decode("utf-8"),
                )
        report["history_unique_blobs"] = len(seen)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[2]
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = scan(args.root.resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"Secret pattern scan: {len(report['findings'])} findings; details={args.output}"
    )
    raise SystemExit(1 if report["findings"] else 0)


if __name__ == "__main__":
    main()
