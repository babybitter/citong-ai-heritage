"""Run identical quality gates locally and in CI; retain failures and exit nonzero."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

from secret_scan import redact

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TIMEOUT_SECONDS = 900
MAX_TIMEOUT_SECONDS = 1800
TEST_ENV_NAMES = ("CITONG_TEST_ENV_FILE", "CITONG_STORAGE_TEST_ENV_FILE")


def input_versions():
    paths = set()
    for directory in [
        "frontend/src",
        "frontend/tests",
        "frontend/scripts",
        "frontend/LICENSES",
        "frontend/public",
        "packages/contracts/src",
        "packages/contracts/tests",
        "backend/src",
        "backend/tests",
        "backend/migrations",
        "scripts/quality",
        ".github",
        "test-data/images",
    ]:
        paths.update(
            path
            for path in (ROOT / directory).rglob("*")
            if path.is_file() and "__pycache__" not in path.parts
        )
    paths.update(
        path
        for path in (ROOT / "infra").rglob("*")
        if path.is_file()
        and "__pycache__" not in path.parts
        and path.suffix in {".py", ".yaml", ".yml"}
    )
    paths.update(
        ROOT / path
        for path in [
            "frontend/pnpm-lock.yaml",
            "frontend/pnpm-workspace.yaml",
            "backend/uv.lock",
            "frontend/package.json",
            "backend/pyproject.toml",
            "frontend/tsconfig.json",
            "frontend/vite.config.ts",
            "frontend/.prettierrc.json",
            "frontend/index.html",
            "frontend/component-lab.html",
            "packages/contracts/package.json",
            "packages/contracts/pnpm-lock.yaml",
            "packages/contracts/tsconfig.json",
            "packages/contracts/openapi.json",
            "backend/alembic.ini",
            "backend/logging.json",
            "app.js",
            "benchmarks/minnan_heritage_rag_kb.json",
            "docs/deliverables/T034/review-record.json",
            "docs/deliverables/T034/business-state-matrix.json",
            "docs/deliverables/T037/candidate-provenance-fixtures.json",
            "docs/deliverables/T041/preparation/legacy-mapping.json",
            "docs/deliverables/T067/legacy-knowledge-manifest.json",
            "docs/deliverables/T068/knowledge-verification-ledger.json",
            ".node-version",
            ".python-version",
            "backend/.python-version",
        ]
    )
    return [
        {
            "path": path.relative_to(ROOT).as_posix(),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
        for path in sorted(paths)
    ]


def commands(output):
    uv = ["uv", "run", "--project", "backend", "--locked"]
    return [
        (
            "quality-runner-tests",
            [sys.executable, "scripts/quality/test_run_checks.py"],
        ),
        ("frontend-format", ["pnpm", "--dir", "frontend", "format:check"]),
        ("frontend-types", ["pnpm", "--dir", "frontend", "typecheck"]),
        ("frontend-tests", ["pnpm", "--dir", "frontend", "test"]),
        ("frontend-build", ["pnpm", "--dir", "frontend", "build"]),
        ("frontend-peers", ["pnpm", "--dir", "frontend", "peers", "check"]),
        ("contracts-check", ["pnpm", "--dir", "packages/contracts", "check"]),
        (
            "api-contract-check",
            uv
            + [
                "python",
                "-m",
                "citong.api.export_openapi",
                "--check",
                "--output",
                "packages/contracts/openapi.json",
            ],
        ),
        (
            "backend-format",
            uv
            + [
                "ruff",
                "format",
                "--check",
                "backend/src",
                "backend/tests",
                "backend/migrations",
                "scripts/quality",
            ],
        ),
        (
            "backend-lint",
            uv
            + [
                "ruff",
                "check",
                "backend/src",
                "backend/tests",
                "backend/migrations",
                "scripts/quality",
            ],
        ),
        (
            "backend-tests",
            uv
            + [
                "pytest",
                "-q",
                "-c",
                "backend/pyproject.toml",
                "backend/tests",
                f"--junitxml={output / 'pytest.xml'}",
            ],
        ),
        (
            "secrets",
            [
                sys.executable,
                "scripts/quality/secret_scan.py",
                "--output",
                str(output / "secrets.json"),
            ],
        ),
        (
            "frontend-audit",
            [
                "pnpm",
                "--dir",
                "frontend",
                "audit",
                "--registry",
                "https://registry.npmjs.org",
                "--audit-level",
                "low",
                "--json",
            ],
        ),
        (
            "contracts-audit",
            [
                "pnpm",
                "--dir",
                "packages/contracts",
                "audit",
                "--registry",
                "https://registry.npmjs.org",
                "--audit-level",
                "low",
                "--json",
            ],
        ),
        (
            "backend-export",
            [
                "uv",
                "export",
                "--project",
                "backend",
                "--locked",
                "--no-emit-project",
                "--no-hashes",
                "--no-annotate",
                "--no-header",
                "--format",
                "requirements.txt",
                "--output-file",
                str(output / "requirements.txt"),
            ],
        ),
        (
            "backend-audit",
            [
                "uv",
                "tool",
                "run",
                "--from",
                "pip-audit==2.10.1",
                "pip-audit",
                "--disable-pip",
                "--no-deps",
                "--requirement",
                str(output / "requirements.txt"),
                "--format",
                "json",
                "--output",
                str(output / "python-audit.json"),
            ],
        ),
    ]


def test_counts(path):
    """Require fresh, nonempty pytest-style JUnit; count actual case elements."""
    if not path.is_file() or path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("JUnit report missing or oversized")
    raw = path.read_bytes()
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise ValueError("JUnit declarations are not allowed")
    try:
        document = ET.fromstring(raw)
    except ET.ParseError as error:
        raise ValueError("JUnit report is not valid XML") from error
    if document.tag not in {"testsuite", "testsuites"}:
        raise ValueError("JUnit report has an unsupported root")
    cases = list(document.iter("testcase"))
    counts = {"tests": len(cases)}
    counts.update(
        {
            name: sum(case.find(tag) is not None for case in cases)
            for name, tag in (
                ("failures", "failure"),
                ("errors", "error"),
                ("skipped", "skipped"),
            )
        }
    )
    suites = [
        suite for suite in document.iter("testsuite") if suite.find("testsuite") is None
    ]
    if not suites or sum(len(suite.findall("testcase")) for suite in suites) != len(
        cases
    ):
        raise ValueError("JUnit suite/case structure is inconsistent")
    declared = {name: 0 for name in counts}
    for suite in suites:
        for name in declared:
            value = suite.get(name)
            if value is None or not value.isascii() or not value.isdecimal():
                raise ValueError("JUnit counts are missing or invalid")
            declared[name] += int(value)
    if declared != counts:
        raise ValueError("JUnit declared counts do not match actual cases")
    return counts


def command_environment():
    # Never let an unrelated production CITONG_* setting override an explicit test file.
    keep = {*TEST_ENV_NAMES, "CITONG_TEST_FIXTURE_DIR"}
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("CITONG_") or key in keep
    }
    return dict(env, PYTHONUTF8="1", UV_LINK_MODE="copy", CITONG_APP_ENV="test")


def require_test_environment(env):
    # Actual credentials, service authentication and isolation remain verified by the tests.
    for name in TEST_ENV_NAMES:
        value = env.get(name)
        if not value or not Path(value).is_file():
            raise ValueError(
                f"Explicit existing {name} is required; refusing a skipped integration run"
            )
    fixture = env.get("CITONG_TEST_FIXTURE_DIR")
    if fixture and Path(fixture).resolve() != (ROOT / "test-data/images").resolve():
        raise ValueError(
            "Image fixtures must be the input-hashed test-data/images of this source tree"
        )


def require_repository_root():
    # A copied tree nested inside another repository otherwise scans the wrong Git paths.
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=True,
            timeout=15,
        )
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        raise ValueError(
            "Secret scan requires this source tree to be an actual Git root"
        ) from error
    if Path(result.stdout.strip()).resolve() != ROOT.resolve():
        raise ValueError(
            "Secret scan root differs from source tree; refusing partial parent-repo coverage"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / ".quality-results")
    parser.add_argument(
        "--only", nargs="+", help="Diagnostic subset; never equivalent to all CI gates"
    )
    parser.add_argument(
        "--timeout-seconds",
        type=int,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"Per-command deadline, 1..{MAX_TIMEOUT_SECONDS}; default {DEFAULT_TIMEOUT_SECONDS}. Timeout is failure.",
    )
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    all_commands = commands(output)
    if args.only and set(args.only) - {name for name, _ in all_commands}:
        parser.error("Unknown gate name")
    if args.only and "backend-audit" in args.only and "backend-export" not in args.only:
        args.only.append("backend-export")
    if not 1 <= args.timeout_seconds <= MAX_TIMEOUT_SECONDS:
        parser.error("timeout-seconds is outside the supported range")
    if any((output / name).exists() for name in ("results.json", "pytest.xml")):
        parser.error(
            "Output contains prior results; choose a fresh directory to preserve evidence"
        )
    inputs_before = input_versions()
    results = []
    for name, command in all_commands:
        if args.only and name not in args.only:
            continue
        # Windows pnpm is a .cmd shim. Resolve explicitly; no shell command interpolation.
        command[0] = shutil.which(command[0]) or command[0]
        env = command_environment()
        started = datetime.now(UTC).isoformat()
        clock = time.monotonic()
        counts = None
        process_code = None
        try:
            if name == "backend-tests":
                require_test_environment(env)
            if name == "secrets":
                require_repository_root()
            if name == "backend-audit" and any(
                item["gate"] == "backend-export" and item["exit_code"] != 0
                for item in results
            ):
                raise OSError(
                    "Dependency export failed; refusing to audit stale requirements"
                )
            proc = subprocess.run(
                command,
                check=False,
                cwd=ROOT,
                env=env,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=args.timeout_seconds,
            )
            code, logs = proc.returncode, proc.stdout + proc.stderr
            process_code = code
            if name == "backend-tests":
                try:
                    counts = test_counts(output / "pytest.xml")
                    if counts["tests"] == 0 or any(
                        counts[key] for key in ("failures", "errors", "skipped")
                    ):
                        code = code or 1
                        logs += "\nQuality gate rejected empty, failed, errored or skipped backend tests.\n"
                except ValueError as error:
                    code = code or 2
                    logs += f"\n{error}\n"
        except subprocess.TimeoutExpired as error:
            partial = [
                part.decode("utf-8", errors="replace")
                if isinstance(part, bytes)
                else (part or "")
                for part in (error.stdout, error.stderr)
            ]
            code, logs = (
                2,
                "".join(partial)
                + f"\nCommand exceeded {args.timeout_seconds}s; gate failed.\n",
            )
        except (OSError, ValueError) as error:
            code, logs = 2, str(error)
        logs = redact(logs)
        (output / f"{name}.log").write_text(logs, encoding="utf-8")
        results.append(
            {
                "gate": name,
                "command": command,
                "started_at": started,
                "exit_code": code,
                "process_exit_code": process_code,
                "timeout_seconds": args.timeout_seconds,
                "elapsed_seconds": round(time.monotonic() - clock, 3),
                **({"test_counts": counts} if name == "backend-tests" else {}),
                "log": f"{name}.log",
            }
        )
        print(f"{name}: {'PASS' if code == 0 else 'FAIL'} ({code})", flush=True)
    inputs_after = input_versions()
    inputs_unchanged = inputs_before == inputs_after
    result = {
        "completed_at": datetime.now(UTC).isoformat(),
        "scope": "subset" if args.only else "all",
        "results": results,
        "inputs_before": inputs_before,
        "inputs_after": inputs_after,
        "inputs_unchanged": inputs_unchanged,
        "required_gates": [name for name, _ in all_commands],
        "passed": inputs_unchanged and all(x["exit_code"] == 0 for x in results),
    }
    (output / "results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    raise SystemExit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()
