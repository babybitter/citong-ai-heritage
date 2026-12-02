"""Inject disposable quality faults, record failed gates, and remove only owned files.

Run from an idle working tree. Existing fixture paths cause an immediate refusal.
The log retains gate results but never the generated noncredential token string.
"""

import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from secret_scan import redact

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / ".quality-results/fault-injection"


def execute(name, command):
    command[0] = shutil.which(command[0]) or command[0]
    result = subprocess.run(
        command,
        cwd=ROOT,
        check=False,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        env=dict(os.environ, PYTHONUTF8="1", UV_LINK_MODE="copy"),
    )
    (OUT / f"{name}.log").write_text(
        redact(result.stdout + result.stderr), encoding="utf-8"
    )
    return {
        "case": name,
        "exit_code": result.returncode,
        "expected": "nonzero",
        "passed": result.returncode != 0,
        "log": f"{name}.log",
    }


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    cases = []
    fixtures = {
        "typescript": (
            ROOT / "frontend/src/__quality_fault__.ts",
            'export const qualityFault: number = "intentionally not a number"\n',
        ),
        "test": (
            ROOT / "backend/tests/test_quality_fault.py",
            'def test_quality_fault():\n    assert False, "intentional quality gate probe"\n',
        ),
        "secret": (
            ROOT / "scripts/quality/__quality_secret_fixture__.txt",
            "gh" + "p_" + "A" * 36 + "\n",
        ),
        "build": (
            OUT / "invalid-vite.config.ts",
            'throw new Error("intentional invalid Vite configuration")\nexport default {}\n',
        ),
    }
    if any(path.exists() for path, _ in fixtures.values()):
        raise SystemExit("Refusing to overwrite an existing injection fixture")
    try:
        path, body = fixtures["typescript"]
        path.write_text(body, encoding="utf-8")
        cases.append(
            execute(
                "typescript-rejected",
                [
                    sys.executable,
                    "scripts/quality/run_checks.py",
                    "--only",
                    "frontend-types",
                    "--output",
                    str(OUT / "typescript"),
                ],
            )
        )
        path.unlink()

        path, body = fixtures["test"]
        path.write_text(body, encoding="utf-8")
        cases.append(
            execute(
                "test-failure-survives-successful-build",
                [
                    sys.executable,
                    "scripts/quality/run_checks.py",
                    "--only",
                    "frontend-build",
                    "backend-tests",
                    "--output",
                    str(OUT / "test"),
                ],
            )
        )
        path.unlink()

        path, body = fixtures["secret"]
        path.write_text(body, encoding="utf-8")
        cases.append(
            execute(
                "recognized-secret-rejected",
                [
                    sys.executable,
                    "scripts/quality/run_checks.py",
                    "--only",
                    "secrets",
                    "--output",
                    str(OUT / "secret"),
                ],
            )
        )
        path.unlink()

        path, body = fixtures["build"]
        path.write_text(body, encoding="utf-8")
        cases.append(
            execute(
                "invalid-build-config-rejected",
                [
                    "pnpm",
                    "--dir",
                    "frontend",
                    "exec",
                    "vite",
                    "build",
                    "--config",
                    str(path),
                ],
            )
        )
    finally:
        # Exact newly created files only; never remove a directory or preexisting file.
        for path, body in fixtures.values():
            if path.exists() and path.read_text(encoding="utf-8") == body:
                path.unlink()
    test_gates = json.loads((OUT / "test/results.json").read_text(encoding="utf-8"))
    statuses = {item["gate"]: item["exit_code"] for item in test_gates["results"]}
    cases[1]["successful_build_did_not_mask_failure"] = (
        statuses.get("frontend-build") == 0
        and statuses.get("backend-tests", 0) != 0
        and test_gates["passed"] is False
    )
    cases[1]["passed"] &= cases[1]["successful_build_did_not_mask_failure"]
    type_log = (OUT / "typescript/frontend-types.log").read_text(encoding="utf-8")
    type_run = json.loads((OUT / "typescript/results.json").read_text(encoding="utf-8"))
    cases[0]["target_diagnostic_found"] = (
        "TS2322" in type_log and "__quality_fault__.ts" in type_log
    )
    cases[0]["passed"] &= (
        cases[0]["target_diagnostic_found"] and type_run["inputs_unchanged"]
    )
    test_log = (OUT / "test/backend-tests.log").read_text(encoding="utf-8")
    cases[1]["target_diagnostic_found"] = (
        "test_quality_fault.py" in test_log
        and "intentional quality gate probe" in test_log
        and "FAILED" in test_log
    )
    cases[1]["passed"] &= (
        cases[1]["target_diagnostic_found"] and test_gates["inputs_unchanged"]
    )
    secret_report = json.loads(
        (OUT / "secret/secrets.json").read_text(encoding="utf-8")
    )
    findings = secret_report["findings"]
    cases[2]["exact_fixture_finding"] = (
        len(findings) == 1
        and findings[0]["location"] == "scripts/quality/__quality_secret_fixture__.txt"
        and findings[0]["kind"] == "github_token"
    )
    cases[2]["passed"] &= cases[2]["exact_fixture_finding"]
    build_log = (OUT / "invalid-build-config-rejected.log").read_text(encoding="utf-8")
    cases[3]["target_diagnostic_found"] = (
        "intentional invalid Vite configuration" in build_log
        and "invalid-vite.config.ts" in build_log
    )
    cases[3]["passed"] &= cases[3]["target_diagnostic_found"]
    payload = "NOT_A_REAL_PRIVATE_KEY_BODY"
    synthetic_pem = (
        "prefix\n-----BEGIN "
        + "PRIVATE KEY-----\n"
        + payload
        + "\n-----END "
        + "PRIVATE KEY-----\nsuffix"
    )
    redacted = redact(synthetic_pem)
    cases.append(
        {
            "case": "private-key-log-whole-block-redaction",
            "passed": payload not in redacted
            and "prefix" in redacted
            and "suffix" in redacted,
            "input_kind": "invalid synthetic text; no real key generated",
        }
    )
    result = {
        "checked_at": datetime.now(UTC).isoformat(),
        "cases": cases,
        "fixtures_removed": all(not path.exists() for path, _ in fixtures.values()),
        "passed": all(item["passed"] for item in cases),
    }
    (OUT / "fault-results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result["passed"] and result["fixtures_removed"] else 1)


if __name__ == "__main__":
    main()
