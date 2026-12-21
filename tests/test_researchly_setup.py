from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from researchly import config_store, setup_wizard
from researchly.validation import ValidationResult


class ScriptedIO(setup_wizard.SetupIO):
    def __init__(self, inputs=None, secrets=None) -> None:
        self.inputs = list(inputs or [])
        self.secrets = list(secrets or [])
        self.prompts: list[str] = []
        self.secret_prompts: list[str] = []
        self.lines: list[str] = []
        super().__init__(
            input_fn=self._input,
            secret_fn=self._secret,
            output_fn=self.lines.append,
        )

    def _input(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if not self.inputs:
            raise EOFError
        return self.inputs.pop(0)

    def _secret(self, prompt: str) -> str:
        self.secret_prompts.append(prompt)
        if not self.secrets:
            raise EOFError
        return self.secrets.pop(0)

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def _ok(provider="9router", model="model-x"):
    return ValidationResult(True, provider, model, 0, "ok", "connection successful")


def _fail(provider="9router", model="model-x", step=2, category="network", message="unreachable"):
    return ValidationResult(False, provider, model, step, category, message)


class SetupWizardTests(unittest.TestCase):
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

    def test_non_interactive_success_saves_validated_config(self) -> None:
        io = ScriptedIO()
        with mock.patch.object(setup_wizard, "validate_configuration", return_value=_ok()) as validate:
            code = setup_wizard.run_setup(
                non_interactive=True,
                provider="9router",
                model="my-model",
                io=io,
                offer_integration=False,
            )
        self.assertEqual(code, 0)
        self.assertTrue(config_store.config_exists())
        cfg = config_store.load_config()
        self.assertEqual(cfg["provider"], "9router")
        self.assertEqual(cfg["model"], "my-model")
        self.assertTrue(cfg["validated"])
        validate.assert_called_once()

    def test_non_interactive_failure_does_not_save(self) -> None:
        io = ScriptedIO()
        failure = _fail(category="authentication", message="bad key")
        with mock.patch.object(setup_wizard, "validate_configuration", return_value=failure):
            code = setup_wizard.run_setup(
                non_interactive=True,
                provider="9router",
                model="my-model",
                io=io,
                offer_integration=False,
            )
        self.assertEqual(code, 1)
        self.assertFalse(config_store.config_exists())
        self.assertIn("authentication", io.text)
        self.assertIn("Setup is not complete", io.text)

    def test_non_interactive_requires_provider_and_model(self) -> None:
        io = ScriptedIO()
        code = setup_wizard.run_setup(
            non_interactive=True,
            provider=None,
            model=None,
            io=io,
            offer_integration=False,
        )
        self.assertEqual(code, 2)
        self.assertFalse(config_store.config_exists())

    def test_non_interactive_requires_base_url_for_openai_compatible(self) -> None:
        io = ScriptedIO()
        code = setup_wizard.run_setup(
            non_interactive=True,
            provider="openai_compatible",
            model="gpt-test",
            io=io,
            offer_integration=False,
        )
        self.assertEqual(code, 2)
        self.assertFalse(config_store.config_exists())

    def test_existing_config_requires_confirmation(self) -> None:
        cfg = config_store.set_value(config_store.default_config(), "depth", "quick")
        config_store.save_config(cfg)
        io = ScriptedIO(inputs=["n"])
        code = setup_wizard.run_setup(io=io, offer_integration=False)
        self.assertEqual(code, 0)
        self.assertEqual(config_store.load_config()["depth"], "quick")
        self.assertIn("Keeping existing configuration", io.text)

    def test_cancel_writes_nothing(self) -> None:
        io = ScriptedIO(inputs=["q"])
        code = setup_wizard.run_setup(io=io, offer_integration=False)
        self.assertEqual(code, 130)
        self.assertFalse(config_store.config_exists())

    def test_interactive_9router_uses_default_model(self) -> None:
        io = ScriptedIO(inputs=["1", ""])
        with mock.patch.object(setup_wizard, "validate_configuration", return_value=_ok()):
            code = setup_wizard.run_setup(io=io, offer_integration=False)
        self.assertEqual(code, 0)
        cfg = config_store.load_config()
        self.assertEqual(cfg["provider"], "9router")
        self.assertEqual(cfg["model"], config_store.PROVIDERS["9router"].default_model)
        self.assertEqual(io.secret_prompts, [])

    def test_interactive_anthropic_key_not_saved_when_declined(self) -> None:
        io = ScriptedIO(inputs=["3", "claude-test", "1", "n"], secrets=["sk-test-key"])
        with mock.patch.object(setup_wizard, "validate_configuration", return_value=_ok("anthropic", "claude-test")) as validate:
            code = setup_wizard.run_setup(io=io, offer_integration=False)
        self.assertEqual(code, 0)
        self.assertEqual(io.secret_prompts, ["Paste your API key:\n> "])
        self.assertEqual(validate.call_args.kwargs.get("secret"), "sk-test-key")
        cfg = config_store.load_config()
        self.assertEqual(cfg["provider"], "anthropic")
        self.assertEqual(cfg["api_key_env"], "ANTHROPIC_API_KEY")
        self.assertFalse(config_store.paths.credentials_file().exists())
        self.assertNotIn("sk-test-key", config_store.paths.config_file().read_text(encoding="utf-8"))

    def test_interactive_anthropic_key_file_fallback_requires_consent(self) -> None:
        io = ScriptedIO(inputs=["3", "claude-test", "1", "y", "y"], secrets=["sk-test-key"])
        with mock.patch.object(setup_wizard, "validate_configuration", return_value=_ok("anthropic", "claude-test")):
            code = setup_wizard.run_setup(io=io, offer_integration=False)
        self.assertEqual(code, 0)
        self.assertTrue(config_store.paths.credentials_file().exists())
        self.assertEqual(config_store.load_secret("anthropic"), "sk-test-key")
        self.assertIn("0600", io.text)
        self.assertNotIn("sk-test-key", config_store.paths.config_file().read_text(encoding="utf-8"))

    def test_never_overwrites_existing_credential_without_confirmation(self) -> None:
        config_store.store_secret("anthropic", "sk-old-key", allow_file=True)
        io = ScriptedIO(inputs=["3", "claude-test", "1", "n"], secrets=["sk-new-key"])
        with mock.patch.object(setup_wizard, "validate_configuration", return_value=_ok("anthropic", "claude-test")):
            code = setup_wizard.run_setup(io=io, offer_integration=False)
        self.assertEqual(code, 0)
        self.assertEqual(config_store.load_secret("anthropic"), "sk-old-key")
        self.assertIn("Keeping the existing stored credential", io.text)

    def test_failed_validation_allows_retry(self) -> None:
        io = ScriptedIO(inputs=["1", "", "r"])
        with mock.patch.object(
            setup_wizard,
            "validate_configuration",
            side_effect=[_fail(), _ok()],
        ) as validate:
            code = setup_wizard.run_setup(io=io, offer_integration=False)
        self.assertEqual(code, 0)
        self.assertEqual(validate.call_count, 2)
        self.assertTrue(config_store.load_config()["validated"])

    def test_failed_validation_allows_change_provider(self) -> None:
        io = ScriptedIO(inputs=["1", "", "c", "1", ""])
        with mock.patch.object(
            setup_wizard,
            "validate_configuration",
            side_effect=[_fail(), _ok()],
        ) as validate:
            code = setup_wizard.run_setup(io=io, offer_integration=False)
        self.assertEqual(code, 0)
        self.assertEqual(validate.call_count, 2)

    def test_failed_validation_abort_saves_nothing(self) -> None:
        io = ScriptedIO(inputs=["1", "", "q"])
        with mock.patch.object(setup_wizard, "validate_configuration", return_value=_fail()):
            code = setup_wizard.run_setup(io=io, offer_integration=False)
        self.assertEqual(code, 130)
        self.assertFalse(config_store.config_exists())

    def test_ollama_does_not_ask_for_api_key(self) -> None:
        io = ScriptedIO(inputs=["5", "", "llama3"])
        with (
            mock.patch.object(setup_wizard, "_list_ollama_models", return_value=["llama3", "qwen2.5"]),
            mock.patch.object(
                setup_wizard,
                "validate_configuration",
                return_value=_ok("ollama", "llama3"),
            ),
        ):
            code = setup_wizard.run_setup(io=io, offer_integration=False)
        self.assertEqual(code, 0)
        self.assertEqual(io.secret_prompts, [])
        cfg = config_store.load_config()
        self.assertEqual(cfg["provider"], "ollama")
        self.assertEqual(cfg["model"], "llama3")
        self.assertEqual(cfg["ollama_base_url"], "http://localhost:11434")
        self.assertIn("llama3", io.text)


if __name__ == "__main__":
    unittest.main()
