from __future__ import annotations

import tomllib
import unittest
from pathlib import Path

import researchly
import researchly.integrations
import researchly.setup_wizard

ROOT = Path(__file__).resolve().parents[1]


class PackagingMetadataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    def test_project_identity(self) -> None:
        project = self.data["project"]
        self.assertEqual(project["name"], "researchly")
        self.assertEqual(project["description"], "AI-Powered Autonomous Research Assistant")
        self.assertIn(project["requires-python"], {">=3.11"})
        self.assertEqual(researchly.__version__, "2.0.0")

    def test_console_script_entry_point(self) -> None:
        scripts = self.data["project"]["scripts"]
        self.assertEqual(scripts["researchly"], "researchly.cli:main")

    def test_runtime_dependencies_are_stdlib_only(self) -> None:
        self.assertEqual(self.data["project"].get("dependencies", []), [])

    def test_optional_dependency_groups(self) -> None:
        optional = self.data["project"]["optional-dependencies"]
        self.assertIn("anthropic", optional)
        self.assertIn("gemini", optional)
        self.assertIn("mcp", optional)
        self.assertIn("secure", optional)
        self.assertIn("all", optional)
        self.assertTrue(any("google-genai" in item for item in optional["gemini"]))
        self.assertTrue(any("mcp" in item for item in optional["all"]))

    def test_all_root_modules_are_declared(self) -> None:
        declared = set(self.data["tool"]["setuptools"]["py-modules"])
        actual = {path.stem for path in ROOT.glob("*.py")}
        self.assertEqual(declared, actual)
        self.assertIn("mcp_server", declared)
        self.assertIn("advanced_research", declared)

    def test_package_discovery(self) -> None:
        packages = self.data["tool"]["setuptools"]["packages"]
        self.assertIn("researchly", packages)
        self.assertIn("researchly.integrations", packages)

    def test_dynamic_version(self) -> None:
        self.assertEqual(self.data["project"]["dynamic"], ["version"])
        self.assertEqual(
            self.data["tool"]["setuptools"]["dynamic"]["version"]["attr"],
            "researchly.__version__",
        )

    def test_package_imports(self) -> None:
        self.assertEqual(researchly.PRODUCT_NAME, "Researchly")
        self.assertIsNotNone(researchly.integrations)
        self.assertIsNotNone(researchly.setup_wizard)

    def test_no_machine_specific_home_paths_in_new_package(self) -> None:
        home_marker = "/" + "home" + "/" + "adib"
        user_marker = "ad" + "ib"
        for path in list((ROOT / "researchly").rglob("*.py")) + [ROOT / "pyproject.toml"]:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn(home_marker, text, str(path))
            self.assertNotIn(user_marker, text, str(path))

    def test_mcp_server_branding(self) -> None:
        import mcp_server

        self.assertEqual(mcp_server.SERVER_NAME, "Researchly")
        self.assertEqual(mcp_server.SERVER_VERSION, researchly.__version__)


if __name__ == "__main__":
    unittest.main()
