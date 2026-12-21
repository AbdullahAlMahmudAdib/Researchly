from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from researchly import config_store, doctor, paths
from researchly.validation import ValidationResult
from run_store import RunStore


class DoctorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.env = mock.patch.dict(
            os.environ,
            {
                "RESEARCHLY_CONFIG_DIR": str(self.tmp / "cfg"),
                "RESEARCHLY_DATA_DIR": str(self.tmp / "data"),
                "RESEARCHLY_DISABLE_KEYRING": "1",
            },
            clear=False,
        )
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        self._tmp.cleanup()

    def test_collect_checks_with_valid_9router_config(self) -> None:
        config_store.save_config(
            config_store.mark_validated(config_store.default_config())
        )
        checks = doctor.collect_checks(live=False)
        statuses = {check.name: check.status for check in checks}
        self.assertEqual(statuses["Python"], doctor.PASS)
        self.assertEqual(statuses["Researchly"], doctor.PASS)
        self.assertEqual(statuses["Configuration"], doctor.PASS)
        self.assertIn("Run database", statuses)
        self.assertNotIn(doctor.FAIL, [check.status for check in checks if check.name != "Provider SDK"])

    def test_missing_config_warns_not_fails(self) -> None:
        output: list[str] = []
        code = doctor.run_doctor(live=False, io=output.append)
        self.assertEqual(code, 0)
        text = "\n".join(output)
        self.assertIn("[WARN] Configuration", text)
        self.assertIn("Tip:", text)

    def test_invalid_config_fails(self) -> None:
        target = paths.config_file()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("{broken", encoding="utf-8")
        output: list[str] = []
        code = doctor.run_doctor(live=False, io=output.append)
        self.assertEqual(code, 1)
        self.assertIn("[FAIL] Configuration", "\n".join(output))

    def test_openai_compatible_requires_base_url(self) -> None:
        cfg = config_store.set_value(config_store.default_config(), "provider", "openai_compatible")
        cfg = config_store.set_value(cfg, "model", "gpt-test")
        config_store.save_config(cfg)
        checks = doctor.collect_checks(live=False)
        statuses = {check.name: check for check in checks}
        self.assertEqual(statuses["Base URL"].status, doctor.FAIL)

    def test_anthropic_requires_credentials_and_sdk(self) -> None:
        cfg = config_store.set_value(config_store.default_config(), "provider", "anthropic")
        cfg = config_store.set_value(cfg, "model", "claude-test")
        config_store.save_config(cfg)
        with mock.patch.object(doctor, "_module_available", side_effect=lambda name: name == "mcp"):
            checks = doctor.collect_checks(live=False)
        statuses = {check.name: check for check in checks}
        self.assertEqual(statuses["Credentials"].status, doctor.FAIL)
        self.assertEqual(statuses["Provider SDK"].status, doctor.FAIL)
        self.assertIn("anthropic", statuses["Provider SDK"].detail)

    def test_anthropic_credentials_from_environment_pass(self) -> None:
        cfg = config_store.set_value(config_store.default_config(), "provider", "anthropic")
        cfg = config_store.set_value(cfg, "model", "claude-test")
        config_store.save_config(cfg)
        with (
            mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-xxx"}, clear=False),
            mock.patch.object(doctor, "_module_available", return_value=True),
        ):
            checks = doctor.collect_checks(live=False)
        statuses = {check.name: check for check in checks}
        self.assertEqual(statuses["Credentials"].status, doctor.PASS)
        self.assertEqual(statuses["Provider SDK"].status, doctor.PASS)

    def test_database_count_is_reported(self) -> None:
        config_store.save_config(config_store.default_config())
        store = RunStore(paths.database_path())
        store.save_run("run-1", {"topic": "T"}, status="completed", summary={"topic": "T"})
        checks = doctor.collect_checks(live=False)
        db = {check.name: check for check in checks}["Run database"]
        self.assertEqual(db.status, doctor.PASS)
        self.assertIn("1 run(s)", db.detail)

    def test_live_probe_pass(self) -> None:
        config_store.save_config(config_store.mark_validated(config_store.default_config()))
        ok = ValidationResult(True, "9router", "m", 0, "ok", "connection successful")
        with mock.patch.object(doctor, "validate_configuration", return_value=ok):
            checks = doctor.collect_checks(live=True)
        probe = {check.name: check for check in checks}["Live provider probe"]
        self.assertEqual(probe.status, doctor.PASS)

    def test_live_probe_failure_redacts_secrets(self) -> None:
        config_store.save_config(config_store.mark_validated(config_store.default_config()))
        failure = ValidationResult(
            False,
            "9router",
            "m",
            3,
            "authentication",
            "failed with sk-supersecret123456",
        )
        with mock.patch.object(doctor, "validate_configuration", return_value=failure):
            checks = doctor.collect_checks(live=True)
        probe = {check.name: check for check in checks}["Live provider probe"]
        self.assertEqual(probe.status, doctor.FAIL)
        self.assertNotIn("sk-supersecret123456", probe.detail)

    def test_harness_detection_output(self) -> None:
        from researchly.integrations.detection import Harness

        harnesses = [
            Harness("opencode", "OpenCode", True, "/bin/opencode", "/tmp/opencode.json", "v1", "9router/m"),
            Harness("claude", "Claude Code CLI", False),
        ]
        with mock.patch("researchly.integrations.detection.detect_all", return_value=harnesses):
            checks = doctor._check_harnesses()
        statuses = {check.name: check for check in checks}
        self.assertEqual(statuses["OpenCode"].status, doctor.PASS)
        self.assertIn("cannot use a host harness model", statuses["OpenCode"].detail)
        self.assertEqual(statuses["Claude Code CLI"].status, doctor.WARN)


if __name__ == "__main__":
    unittest.main()
