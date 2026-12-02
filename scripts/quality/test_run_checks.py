"""Isolated gate failure probes; synthetic commands are never application acceptance."""

import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import run_checks as runner


class QualityRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.watched = self.root / "input.txt"
        self.watched.write_text("unchanged", encoding="utf-8")
        self.env_file = self.root / "explicit-empty-test.env"
        self.env_file.write_text(
            "# Synthetic test configuration; no credentials\n", encoding="utf-8"
        )
        self.sequence = 0

    def versions(self):
        return [
            {
                "path": "input.txt",
                "sha256": hashlib.sha256(self.watched.read_bytes()).hexdigest(),
            }
        ]

    def run_gate(
        self,
        xml=None,
        *,
        process_code=0,
        environment=True,
        mutate=False,
        subset=False,
        timeout=False,
        report=True,
        kind="backend-tests",
    ):
        self.sequence += 1
        out = self.root / str(self.sequence)
        out.mkdir()
        program = self.root / f"probe{self.sequence}.py"
        body = "from pathlib import Path\nimport sys,time\n"
        body += "print('synthetic command ran', flush=True)\n"
        if timeout:
            body += "time.sleep(3)\n"
        if report:
            body += f"Path({str(out / 'pytest.xml')!r}).write_text({xml!r}, encoding='utf-8')\n"
        if mutate:
            body += (
                f"Path({str(self.watched)!r}).write_text('changed', encoding='utf-8')\n"
            )
        body += f"sys.exit({process_code})\n"
        program.write_text(body, encoding="utf-8")
        argv = ["run_checks.py", "--output", str(out)]
        if subset:
            argv += ["--only", kind]
        if timeout:
            argv += ["--timeout-seconds", "1"]
        env = {k: v for k, v in os.environ.items() if not k.startswith("CITONG_")}
        if environment:
            env.update({name: str(self.env_file) for name in runner.TEST_ENV_NAMES})
        with (
            patch.object(runner, "ROOT", self.root),
            patch.object(runner, "input_versions", self.versions),
            patch.object(
                runner,
                "commands",
                lambda output: [(kind, [sys.executable, str(program)])],
            ),
            patch.object(sys, "argv", argv),
            patch.object(os, "environ", env),
            contextlib.redirect_stdout(io.StringIO()),
            self.assertRaises(SystemExit) as stopped,
        ):
            runner.main()
        return (
            stopped.exception.code,
            json.loads((out / "results.json").read_text(encoding="utf-8")),
            out,
        )

    @staticmethod
    def junit(*, status="pass", declared_tests=1):
        child = "" if status == "pass" else f"<{status}/>"
        counts = {
            "failures": int(status == "failure"),
            "errors": int(status == "error"),
            "skipped": int(status == "skipped"),
        }
        attrs = " ".join(f'{k}="{v}"' for k, v in counts.items())
        return f'<testsuites><testsuite tests="{declared_tests}" {attrs}><testcase name="synthetic">{child}</testcase></testsuite></testsuites>'

    def test_required_environment_blocks_before_process_without_revealing_values(self):
        code, result, out = self.run_gate(self.junit(), environment=False)
        self.assertNotEqual(code, 0)
        self.assertFalse(result["passed"])
        log = (out / "backend-tests.log").read_text(encoding="utf-8")
        self.assertIn("CITONG_TEST_ENV_FILE", log)
        self.assertNotIn("synthetic command ran", log)
        self.assertFalse((out / "pytest.xml").exists())

    def test_success_requires_nonempty_zero_failure_error_skip_report(self):
        code, result, _ = self.run_gate(self.junit())
        self.assertEqual(code, 0)
        self.assertTrue(result["passed"])
        self.assertEqual(result["scope"], "all")
        self.assertEqual(
            result["results"][0]["test_counts"],
            {"tests": 1, "failures": 0, "errors": 0, "skipped": 0},
        )
        for status in ["failure", "error", "skipped"]:
            with self.subTest(status=status):
                code, result, _ = self.run_gate(self.junit(status=status))
                self.assertNotEqual(code, 0)
                self.assertFalse(result["passed"])
                self.assertEqual(result["results"][0]["process_exit_code"], 0)

    def test_empty_malformed_missing_and_inconsistent_reports_fail(self):
        reports = [
            '<testsuites><testsuite tests="0" failures="0" errors="0" skipped="0"/></testsuites>',
            "<testsuites>",
            self.junit(declared_tests=2),
            '<testsuite tests="1"><testcase/></testsuite>',
            '<!DOCTYPE testsuite><testsuite tests="0" failures="0" errors="0" skipped="0"/>',
        ]
        for xml in reports:
            with self.subTest(xml=xml):
                code, result, _ = self.run_gate(xml)
                self.assertNotEqual(code, 0)
                self.assertFalse(result["passed"])
        code, result, _ = self.run_gate(report=False)
        self.assertNotEqual(code, 0)
        self.assertFalse(result["passed"])

    def test_process_failure_survives_valid_junit(self):
        code, result, _ = self.run_gate(self.junit(), process_code=7)
        self.assertNotEqual(code, 0)
        self.assertEqual(result["results"][0]["exit_code"], 7)
        self.assertFalse(result["passed"])

    def test_input_mutation_invalidates_otherwise_successful_run(self):
        code, result, _ = self.run_gate(self.junit(), mutate=True)
        self.assertNotEqual(code, 0)
        self.assertFalse(result["inputs_unchanged"])
        self.assertFalse(result["passed"])
        self.assertEqual(result["results"][0]["exit_code"], 0)

    def test_timeout_fails_and_retains_partial_output(self):
        code, result, out = self.run_gate(self.junit(), timeout=True)
        self.assertNotEqual(code, 0)
        self.assertFalse(result["passed"])
        log = (out / "backend-tests.log").read_text(encoding="utf-8")
        self.assertIn("synthetic command ran", log)
        self.assertIn("exceeded 1s", log)
        self.assertEqual(result["results"][0]["timeout_seconds"], 1)

    def test_successful_subset_stays_subset(self):
        code, result, _ = self.run_gate(self.junit(), subset=True)
        self.assertEqual(code, 0)
        self.assertTrue(result["passed"])
        self.assertEqual(result["scope"], "subset")

    def test_existing_report_is_not_reused_or_overwritten(self):
        _, _, out = self.run_gate(self.junit())
        prior = (out / "results.json").read_bytes()
        with (
            patch.object(sys, "argv", ["run_checks.py", "--output", str(out)]),
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit) as stopped,
        ):
            runner.main()
        self.assertNotEqual(stopped.exception.code, 0)
        self.assertEqual((out / "results.json").read_bytes(), prior)

    def test_environment_discards_unrelated_application_overrides(self):
        with patch.object(
            os,
            "environ",
            {
                **os.environ,
                "CITONG_DATABASE_URL": "SIM_UNRELATED_VALUE",
                "CITONG_TEST_ENV_FILE": str(self.env_file),
                "CITONG_STORAGE_TEST_ENV_FILE": str(self.env_file),
            },
        ):
            env = runner.command_environment()
        self.assertNotIn("CITONG_DATABASE_URL", env)
        self.assertEqual(env["CITONG_TEST_ENV_FILE"], str(self.env_file))
        self.assertEqual(env["CITONG_APP_ENV"], "test")
        runner.require_test_environment(env)
        env["CITONG_STORAGE_TEST_ENV_FILE"] = str(self.root / "missing.env")
        with self.assertRaises(ValueError):
            runner.require_test_environment(env)
        env["CITONG_STORAGE_TEST_ENV_FILE"] = str(self.env_file)
        env["CITONG_TEST_FIXTURE_DIR"] = str(self.root / "other-fixtures")
        with self.assertRaises(ValueError):
            runner.require_test_environment(env)

    def test_secret_scan_cannot_claim_parent_repository_coverage_for_nested_source(
        self,
    ):
        initialized = subprocess.run(
            ["git", "init", "--quiet", str(self.root)],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(initialized.returncode, 0, initialized.stderr)
        with patch.object(runner, "ROOT", self.root):
            runner.require_repository_root()
        nested = self.root / "copied-source"
        nested.mkdir()
        with patch.object(runner, "ROOT", nested), self.assertRaises(ValueError):
            runner.require_repository_root()

    def test_registered_checks_cover_components_contracts_and_migrations(self):
        command = dict(runner.commands(self.root))
        self.assertEqual(command["frontend-build"][-1], "build")
        self.assertNotIn("exec", command["frontend-build"])
        self.assertIn("packages/contracts", command["contracts-check"])
        self.assertIn("citong.api.export_openapi", command["api-contract-check"])
        self.assertIn("--check", command["api-contract-check"])
        self.assertIn("backend/migrations", command["backend-lint"])
        self.assertIn("backend/migrations", command["backend-format"])
        self.assertEqual(runner.DEFAULT_TIMEOUT_SECONDS, 900)

    def test_source_inventory_covers_new_execution_inputs(self):
        paths = {row["path"] for row in runner.input_versions()}
        for required in [
            "frontend/scripts/check-components.mjs",
            "frontend/scripts/generate-contract-runtime.mjs",
            "frontend/component-lab.html",
            "frontend/pnpm-workspace.yaml",
            "packages/contracts/openapi.json",
            "packages/contracts/src/openapi.d.ts",
            "packages/contracts/pnpm-lock.yaml",
            "backend/logging.json",
            "backend/migrations/versions/0011_evidence_storage.py",
            "test-data/images/inspection-test-01.png",
            "docs/deliverables/T037/candidate-provenance-fixtures.json",
        ]:
            self.assertIn(required, paths)
        self.assertFalse(
            any(
                "node_modules/" in p or "/.venv/" in p or p.endswith(".env")
                for p in paths
            )
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
