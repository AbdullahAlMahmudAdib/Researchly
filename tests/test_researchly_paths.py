from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from researchly import paths


class ResearchlyPathTests(unittest.TestCase):
    def test_researchly_home_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            os.environ,
            {"RESEARCHLY_HOME": tmp},
            clear=False,
        ):
            for key in ("RESEARCHLY_CONFIG_DIR", "RESEARCHLY_DATA_DIR"):
                os.environ.pop(key, None)
            self.assertEqual(paths.config_dir(), Path(tmp) / "config")
            self.assertEqual(paths.data_dir(), Path(tmp) / "data")

    def test_explicit_directory_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            os.environ,
            {
                "RESEARCHLY_CONFIG_DIR": str(Path(tmp) / "cfg"),
                "RESEARCHLY_DATA_DIR": str(Path(tmp) / "dat"),
            },
            clear=False,
        ):
            self.assertEqual(paths.config_dir(), Path(tmp) / "cfg")
            self.assertEqual(paths.data_dir(), Path(tmp) / "dat")

    def test_linux_xdg_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            os.environ,
            {
                "XDG_CONFIG_HOME": str(Path(tmp) / "xdg-config"),
                "XDG_DATA_HOME": str(Path(tmp) / "xdg-data"),
                "HOME": tmp,
            },
            clear=False,
        ):
            for key in ("RESEARCHLY_HOME", "RESEARCHLY_CONFIG_DIR", "RESEARCHLY_DATA_DIR"):
                os.environ.pop(key, None)
            if paths.sys.platform == "win32" or paths.sys.platform == "darwin":
                self.skipTest("Linux-specific XDG expectation")
            self.assertEqual(paths.config_dir(), Path(tmp) / "xdg-config" / "researchly")
            self.assertEqual(paths.data_dir(), Path(tmp) / "xdg-data" / "researchly")

    def test_runtime_env_defaults_point_to_data_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            os.environ,
            {"RESEARCHLY_DATA_DIR": tmp},
            clear=False,
        ):
            env = paths.runtime_env_defaults()
            self.assertEqual(env["RESEARCH_RUN_DB"], str(Path(tmp) / "research_runs.sqlite"))
            self.assertEqual(env["RESEARCH_REPORTS_DIR"], str(Path(tmp) / "reports"))
            self.assertEqual(env["RESEARCH_CACHE_DIR"], str(Path(tmp) / "cache"))
            self.assertEqual(env["RESEARCH_MEMORY_DB"], str(Path(tmp) / "research_memory.sqlite"))

    def test_ensure_app_dirs_creates_directories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            os.environ,
            {
                "RESEARCHLY_CONFIG_DIR": str(Path(tmp) / "cfg"),
                "RESEARCHLY_DATA_DIR": str(Path(tmp) / "dat"),
            },
            clear=False,
        ):
            paths.ensure_app_dirs()
            self.assertTrue((Path(tmp) / "cfg").is_dir())
            self.assertTrue((Path(tmp) / "dat").is_dir())

    def test_apply_runtime_defaults_does_not_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            os.environ,
            {"RESEARCHLY_DATA_DIR": tmp},
            clear=False,
        ):
            env = {"RESEARCH_RUN_DB": "/custom/runs.sqlite"}
            paths.apply_runtime_defaults(env)
            self.assertEqual(env["RESEARCH_RUN_DB"], "/custom/runs.sqlite")
            self.assertEqual(env["RESEARCH_REPORTS_DIR"], str(Path(tmp) / "reports"))


if __name__ == "__main__":
    unittest.main()
