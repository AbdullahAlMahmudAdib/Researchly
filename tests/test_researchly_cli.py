from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from researchly import cli, config_store
from researchly.integrations.opencode import RegisterResult


class ResearchlyCliTests(unittest.TestCase):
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

    def _run(self, argv):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(argv)
            except SystemExit as exc:
                code = int(exc.code or 0)
        return code, out.getvalue(), err.getvalue()

    def test_version_flag(self) -> None:
        code, out, _ = self._run(["--version"])
        self.assertEqual(code, 0)
        self.assertIn("researchly 2.0.1", out)

    def test_parser_supports_required_commands(self) -> None:
        parser = cli.build_parser()
        for argv in (
            ["setup"],
            ["ask", "question"],
            ["mcp"],
            ["doctor"],
            ["config", "show"],
            ["config", "set", "depth", "quick"],
            ["config", "unset", "depth"],
            ["config", "path"],
            ["integrate", "--harness", "both"],
        ):
            parsed = parser.parse_args(argv)
            self.assertIsNotNone(parsed.command)

    def test_config_path(self) -> None:
        code, out, _ = self._run(["config", "path"])
        self.assertEqual(code, 0)
        self.assertIn(str(self.tmp / "cfg" / "config.json"), out)
        self.assertIn(str(self.tmp / "data"), out)

    def test_config_show_never_prints_secret(self) -> None:
        cfg = config_store.set_value(config_store.default_config(), "provider", "anthropic")
        cfg = config_store.set_value(cfg, "model", "claude-test")
        cfg = config_store.set_value(cfg, "api_key_env", "MY_KEY")
        config_store.save_config(cfg)
        config_store.store_secret("anthropic", "sk-super-secret-value", allow_file=True)
        code, out, _ = self._run(["config", "show"])
        self.assertEqual(code, 0)
        self.assertIn("Anthropic", out)
        self.assertIn("MY_KEY", out)
        self.assertNotIn("sk-super-secret-value", out)
        code, out_json, _ = self._run(["config", "show", "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out_json)
        self.assertTrue(data["credential_stored"])
        self.assertNotIn("sk-super-secret-value", out_json)

    def test_config_without_subcommand_shows_sanitized(self) -> None:
        code, out, _ = self._run(["config"])
        self.assertEqual(code, 0)
        self.assertIn("Provider:", out)
        self.assertIn("Config file:", out)

    def test_config_set_and_unset(self) -> None:
        code, out, _ = self._run(["config", "set", "depth", "quick"])
        self.assertEqual(code, 0)
        self.assertIn("Updated 'depth'", out)
        self.assertEqual(config_store.load_config()["depth"], "quick")
        code, out, _ = self._run(["config", "unset", "depth"])
        self.assertEqual(code, 0)
        self.assertIsNone(config_store.load_config()["depth"])

    def test_config_set_rejects_secret_like_keys(self) -> None:
        code, _, err = self._run(["config", "set", "api_key", "sk-whatever"])
        self.assertEqual(code, 2)
        self.assertIn("Configuration error", err)
        self.assertFalse((self.tmp / "cfg" / "config.json").exists())

    def test_ask_requires_existing_configuration(self) -> None:
        code, _, err = self._run(["ask", "Explain MCP"])
        self.assertEqual(code, 2)
        self.assertIn("No configuration found", err)

    def test_ask_runs_engine_and_exports(self) -> None:
        cfg = config_store.mark_validated(config_store.default_config())
        config_store.save_config(cfg)
        state = {
            "run_id": "run-1",
            "topic": "Explain MCP",
            "report": "# Report\n\nBody",
            "report_path": str(self.tmp / "data" / "reports" / "explain-mcp-advanced-run-1.md"),
            "pages": [{"url": "https://example.com", "title": "Example"}],
            "verification_counts": {"Verified": 1},
            "exports": {},
        }
        out_dir = self.tmp / "exports"
        with mock.patch.object(cli, "run_research", return_value=state) as runner:
            code, out, err = self._run(
                ["ask", "Explain", "MCP", "--format", "markdown", "--out", str(out_dir)]
            )
        self.assertEqual(code, 0)
        self.assertIn("# Report", out)
        self.assertIn("Report saved", err)
        self.assertIn("Exported markdown", err)
        runner.assert_called_once()
        self.assertTrue((out_dir / "explain-mcp-advanced-run-1.md").exists())

    def test_ask_json_mode(self) -> None:
        config_store.save_config(config_store.mark_validated(config_store.default_config()))
        state = {
            "run_id": "run-2",
            "topic": "Q",
            "report": "# R",
            "report_path": str(self.tmp / "data" / "reports" / "r.md"),
            "pages": [],
            "verification_counts": {},
            "exports": {},
        }
        with mock.patch.object(cli, "run_research", return_value=state):
            code, out, _ = self._run(["ask", "Q", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["run_id"], "run-2")
        self.assertEqual(payload["status"], "completed")

    def test_mcp_dispatches_to_server_main(self) -> None:
        fake_module = types.ModuleType("mcp_server")
        fake_module.main = mock.Mock(return_value=0)
        with mock.patch.dict(sys.modules, {"mcp_server": fake_module}):
            code, _, _ = self._run(["mcp"])
        self.assertEqual(code, 0)
        fake_module.main.assert_called_once()

    def test_doctor_dispatch_passes_live_flag(self) -> None:
        with mock.patch("researchly.doctor.run_doctor", return_value=0) as doctor:
            code, _, _ = self._run(["doctor", "--live"])
        self.assertEqual(code, 0)
        doctor.assert_called_once_with(live=True)

    def test_setup_dispatch_passes_options(self) -> None:
        with mock.patch.object(cli, "run_setup", return_value=0) as setup:
            code, _, _ = self._run(
                ["setup", "--non-interactive", "--provider", "9router", "--model", "m", "--force"]
            )
        self.assertEqual(code, 0)
        kwargs = setup.call_args.kwargs
        self.assertTrue(kwargs["non_interactive"])
        self.assertTrue(kwargs["force"])
        self.assertEqual(kwargs["provider"], "9router")
        self.assertEqual(kwargs["model"], "m")

    def test_interactive_without_config_and_non_tty_fails_cleanly(self) -> None:
        with mock.patch.object(sys.stdin, "isatty", return_value=False):
            code, out, err = self._run([])
        self.assertEqual(code, 2)
        self.assertIn("RESEARCHLY", out)
        self.assertIn("No configuration found", err)

    def test_interactive_runs_question_and_skips_export(self) -> None:
        config_store.save_config(config_store.mark_validated(config_store.default_config()))
        state = {
            "run_id": "run-3",
            "topic": "Hello",
            "report": "# Hello",
            "report_path": str(self.tmp / "data" / "reports" / "hello.md"),
            "pages": [],
            "verification_counts": {},
            "exports": {},
        }
        with (
            mock.patch.object(sys.stdin, "isatty", return_value=True),
            mock.patch("builtins.input", side_effect=["What is MCP?", "5"]),
            mock.patch.object(cli, "run_research", return_value=state) as runner,
        ):
            code, out, _ = self._run([])
        self.assertEqual(code, 0)
        self.assertIn("Provider: 9Router", out)
        self.assertIn("# Hello", out)
        runner.assert_called_once()

    def test_integrate_dry_run_with_installed_harnesses(self) -> None:
        from researchly.integrations.detection import Harness

        harnesses = [
            Harness("opencode", "OpenCode", True, "/bin/opencode", "/tmp/opencode.json", "v1", "model"),
            Harness("claude", "Claude Code CLI", True, "/bin/claude", None, "v2", None),
        ]
        result = RegisterResult(True, "dry-run", "would add", verified=False)
        with (
            mock.patch("researchly.integrations.detection.detect_all", return_value=harnesses),
            mock.patch("researchly.integrations.opencode.register", return_value=result) as oc,
            mock.patch("researchly.integrations.claude_code.register", return_value=result) as cc,
        ):
            code, out, _ = self._run(
                ["integrate", "--harness", "both", "--yes", "--dry-run"]
            )
        self.assertEqual(code, 0)
        self.assertIn("OpenCode", out)
        self.assertIn("Claude Code CLI", out)
        oc.assert_called_once()
        cc.assert_called_once()

    def test_integrate_missing_harness_returns_failure(self) -> None:
        from researchly.integrations.detection import Harness

        harnesses = [Harness("opencode", "OpenCode", False, None, None, None, None)]
        with mock.patch("researchly.integrations.detection.detect_all", return_value=harnesses):
            code, out, _ = self._run(["integrate", "--harness", "opencode", "--yes"])
        self.assertEqual(code, 1)
        self.assertIn("not detected", out)


if __name__ == "__main__":
    unittest.main()
