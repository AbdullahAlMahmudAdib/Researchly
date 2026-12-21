from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from researchly.integrations import claude_code, detection, opencode


class OpencodeIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.path = self.tmp / "opencode.json"
        self.command = ["/usr/bin/researchly", "mcp"]
        self.env = {"RESEARCH_RUN_DB": "/data/runs.sqlite"}

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write(self, data):
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def test_register_preserves_existing_config(self) -> None:
        original = {
            "providers": {"9router": {"models": {"m1": {}}}},
            "model": "9router/m1",
            "agents": {"build": {"mode": "primary"}},
            "mcp": {"servers": {"other": {"type": "local", "command": ["other"]}}},
        }
        self._write(original)
        result = opencode.register(
            "researchly", self.command, self.env, path=self.path
        )
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.status, "added")
        self.assertTrue(result.verified)
        self.assertTrue(result.backup and Path(result.backup).exists())
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["providers"], original["providers"])
        self.assertEqual(data["model"], original["model"])
        self.assertEqual(data["agents"], original["agents"])
        self.assertEqual(data["mcp"]["servers"]["other"], original["mcp"]["servers"]["other"])
        entry = data["mcp"]["servers"]["researchly"]
        self.assertEqual(entry["type"], "local")
        self.assertEqual(entry["command"], self.command)
        self.assertEqual(entry["environment"], self.env)

    def test_register_is_idempotent(self) -> None:
        self._write({"mcp": {"servers": {}}})
        first = opencode.register("researchly", self.command, self.env, path=self.path)
        self.assertTrue(first.ok)
        backups_after_first = list(self.tmp.glob("opencode.json.bak-researchly-*"))
        second = opencode.register("researchly", self.command, self.env, path=self.path)
        self.assertTrue(second.ok)
        self.assertEqual(second.status, "already")
        self.assertTrue(second.verified)
        self.assertIsNone(second.backup)
        self.assertEqual(len(list(self.tmp.glob("opencode.json.bak-researchly-*"))), len(backups_after_first))
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(list(data["mcp"]["servers"]), ["researchly"])

    def test_different_entry_requires_force(self) -> None:
        self._write({"mcp": {"servers": {}}})
        opencode.register("researchly", self.command, self.env, path=self.path)
        before = self.path.read_text(encoding="utf-8")
        blocked = opencode.register(
            "researchly", ["/other/researchly", "mcp"], self.env, path=self.path
        )
        self.assertFalse(blocked.ok)
        self.assertEqual(blocked.status, "exists")
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)
        updated = opencode.register(
            "researchly", ["/other/researchly", "mcp"], self.env, path=self.path, force=True
        )
        self.assertTrue(updated.ok)
        self.assertEqual(updated.status, "updated")
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["mcp"]["servers"]["researchly"]["command"], ["/other/researchly", "mcp"])

    def test_dry_run_does_not_write(self) -> None:
        result = opencode.register(
            "researchly", self.command, self.env, path=self.path, dry_run=True
        )
        self.assertTrue(result.ok)
        self.assertEqual(result.status, "dry-run")
        self.assertFalse(self.path.exists())

    def test_invalid_json_returns_error(self) -> None:
        self.path.write_text("{broken", encoding="utf-8")
        result = opencode.register("researchly", self.command, self.env, path=self.path)
        self.assertFalse(result.ok)
        self.assertEqual(result.status, "error")

    def test_missing_file_creates_config_and_preserves_mode(self) -> None:
        result = opencode.register("researchly", self.command, self.env, path=self.path)
        self.assertTrue(result.ok)
        self.assertTrue(self.path.exists())
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_unregister_removes_only_researchly(self) -> None:
        self._write(
            {
                "mcp": {
                    "servers": {
                        "other": {"type": "local", "command": ["other"]},
                        "researchly": {"type": "local", "command": self.command},
                    }
                }
            }
        )
        result = opencode.unregister("researchly", path=self.path)
        self.assertTrue(result.ok)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(list(data["mcp"]["servers"]), ["other"])

    def test_config_path_env_override(self) -> None:
        target = self.tmp / "custom.json"
        with mock.patch.dict(os.environ, {"RESEARCHLY_OPENCODE_CONFIG": str(target)}, clear=False):
            self.assertEqual(opencode.config_path("global"), target)

    def test_project_scope_path(self) -> None:
        self.assertEqual(opencode.config_path("project", cwd=self.tmp), self.tmp / "opencode.json")


class ClaudeCodeIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.script = self.tmp / "claude"
        self.state = self.tmp / "state"
        self.state.mkdir()
        self.log = self.tmp / "claude.log"
        self.script.write_text(
            """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
state = os.environ["FAKE_CLAUDE_STATE"]
log = os.environ["FAKE_CLAUDE_LOG"]
with open(log, "a", encoding="utf-8") as handle:
    handle.write(json.dumps(args) + "\\n")
if args[:2] == ["mcp", "get"]:
    sys.exit(0 if os.path.exists(os.path.join(state, args[2])) else 1)
if args[:2] == ["mcp", "add"]:
    with open(os.path.join(state, args[2]), "w", encoding="utf-8") as handle:
        handle.write("registered")
    print("Added stdio MCP server " + args[2])
    sys.exit(0)
if args[:2] == ["mcp", "remove"]:
    path = os.path.join(state, args[2])
    if os.path.exists(path):
        os.remove(path)
    sys.exit(0)
sys.exit(0)
""",
            encoding="utf-8",
        )
        self.script.chmod(0o755)
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "FAKE_CLAUDE_STATE": str(self.state),
                "FAKE_CLAUDE_LOG": str(self.log),
            },
            clear=False,
        )
        self.env_patch.start()

    def tearDown(self) -> None:
        self.env_patch.stop()
        self._tmp.cleanup()

    def _calls(self):
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def test_register_uses_official_cli_and_verifies(self) -> None:
        result = claude_code.register(
            "researchly",
            ["/usr/bin/researchly", "mcp"],
            {"RESEARCH_RUN_DB": "/data/runs.sqlite"},
            scope="user",
            cli=str(self.script),
        )
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.status, "added")
        self.assertTrue(result.verified)
        calls = self._calls()
        self.assertEqual(calls[0], ["mcp", "get", "researchly"])
        add = calls[1]
        self.assertEqual(add[:4], ["mcp", "add", "researchly", "-s"])
        self.assertEqual(add[4], "user")
        self.assertIn("-e", add)
        self.assertIn("RESEARCH_RUN_DB=/data/runs.sqlite", add)
        self.assertLess(add.index("--"), add.index("/usr/bin/researchly"))
        self.assertEqual(calls[-1], ["mcp", "get", "researchly"])

    def test_register_is_idempotent(self) -> None:
        claude_code.register("researchly", ["/usr/bin/researchly", "mcp"], {}, cli=str(self.script))
        before = len(self._calls())
        second = claude_code.register("researchly", ["/usr/bin/researchly", "mcp"], {}, cli=str(self.script))
        self.assertTrue(second.ok)
        self.assertEqual(second.status, "already")
        calls = self._calls()[before:]
        self.assertEqual(calls, [["mcp", "get", "researchly"]])

    def test_force_replaces_existing_registration(self) -> None:
        claude_code.register("researchly", ["/usr/bin/researchly", "mcp"], {}, cli=str(self.script))
        result = claude_code.register(
            "researchly",
            ["/other/researchly", "mcp"],
            {},
            force=True,
            cli=str(self.script),
        )
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.status, "updated")
        calls = self._calls()
        self.assertTrue(any(call[:3] == ["mcp", "remove", "researchly"] for call in calls))
        last_add = [call for call in calls if call[:3] == ["mcp", "add", "researchly"]][-1]
        self.assertIn("/other/researchly", last_add)

    def test_missing_claude_cli(self) -> None:
        result = claude_code.register("researchly", ["x"], {}, cli="/nonexistent/claude-binary")
        self.assertFalse(result.ok)
        self.assertEqual(result.status, "missing")

    def test_dry_run_does_not_modify_registration(self) -> None:
        result = claude_code.register(
            "researchly", ["/usr/bin/researchly", "mcp"], {}, cli=str(self.script), dry_run=True
        )
        self.assertTrue(result.ok)
        self.assertEqual(result.status, "dry-run")
        calls = self._calls()
        self.assertTrue(all(call[:2] == ["mcp", "get"] for call in calls))
        self.assertFalse((self.state / "researchly").exists())

    def test_unregister(self) -> None:
        claude_code.register("researchly", ["/usr/bin/researchly", "mcp"], {}, cli=str(self.script))
        result = claude_code.unregister("researchly", cli=str(self.script))
        self.assertTrue(result.ok)
        self.assertFalse((self.state / "researchly").exists())

    def test_scope_validation(self) -> None:
        result = claude_code.register(
            "researchly", ["x"], {}, scope="bogus", cli=str(self.script)
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.status, "error")


class DetectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.config = self.tmp / "opencode.json"
        self.config.write_text(json.dumps({"model": "9router/m1", "mcp": {"servers": {}}}), encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_detect_all_with_both_harnesses(self) -> None:
        with (
            mock.patch.dict(os.environ, {"RESEARCHLY_OPENCODE_CONFIG": str(self.config)}, clear=False),
            mock.patch.object(detection, "_which", side_effect=lambda name: f"/fake/{name}"),
            mock.patch.object(detection, "_version", return_value="vX"),
        ):
            harnesses = {item.key: item for item in detection.detect_all()}
        self.assertTrue(harnesses["opencode"].installed)
        self.assertTrue(harnesses["claude"].installed)
        self.assertEqual(harnesses["opencode"].config_path, str(self.config))
        self.assertEqual(harnesses["opencode"].model, "9router/m1")
        self.assertEqual(harnesses["opencode"].version, "vX")

    def test_detect_all_with_no_harnesses(self) -> None:
        with (
            mock.patch.dict(os.environ, {"RESEARCHLY_OPENCODE_CONFIG": str(self.config)}, clear=False),
            mock.patch.object(detection, "_which", return_value=None),
        ):
            harnesses = {item.key: item for item in detection.detect_all()}
        self.assertFalse(harnesses["opencode"].installed)
        self.assertFalse(harnesses["claude"].installed)

    def test_mcp_command_and_env(self) -> None:
        with mock.patch.dict(os.environ, {"RESEARCHLY_DATA_DIR": str(self.tmp / "data")}, clear=False):
            with mock.patch.object(detection.shutil, "which", return_value=None):
                command = detection.mcp_command()
            env = detection.mcp_env()
        self.assertEqual(command[1:], ["-m", "researchly", "mcp"])
        self.assertIn("RESEARCH_RUN_DB", env)
        self.assertTrue(env["RESEARCH_RUN_DB"].startswith(str(self.tmp / "data")))

    def test_mcp_command_prefers_installed_console_script(self) -> None:
        with mock.patch.object(detection.shutil, "which", return_value="/usr/local/bin/researchly"):
            self.assertEqual(detection.mcp_command(), ["/usr/local/bin/researchly", "mcp"])


if __name__ == "__main__":
    unittest.main()
