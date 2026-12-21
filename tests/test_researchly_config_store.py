from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from researchly import config_store


class ResearchlyConfigStoreTests(unittest.TestCase):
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

    def test_default_config_is_9router(self) -> None:
        cfg = config_store.default_config()
        self.assertEqual(cfg["provider"], "9router")
        self.assertTrue(cfg["model"])
        self.assertFalse(cfg["validated"])

    def test_save_and_load_roundtrip(self) -> None:
        cfg = config_store.default_config()
        cfg = config_store.set_value(cfg, "depth", "quick")
        path = config_store.save_config(cfg)
        self.assertTrue(path.exists())
        loaded = config_store.load_config()
        self.assertEqual(loaded["depth"], "quick")
        self.assertEqual(loaded["provider"], "9router")
        mode = stat.S_IMODE(path.stat().st_mode)
        self.assertEqual(mode, 0o600)

    def test_provider_change_resets_model(self) -> None:
        cfg = config_store.default_config()
        cfg = config_store.set_value(cfg, "provider", "anthropic")
        self.assertEqual(cfg["model"], "")
        cfg = config_store.set_value(cfg, "model", "claude-test")
        self.assertEqual(cfg["model"], "claude-test")
        cfg = config_store.set_value(cfg, "provider", "9router")
        self.assertEqual(cfg["model"], config_store.PROVIDERS["9router"].default_model)

    def test_rejects_secret_like_and_invalid_keys(self) -> None:
        cfg = config_store.default_config()
        for key in ("api_key", "secret", "token", "unknown"):
            with self.assertRaises(config_store.ConfigError):
                config_store.set_value(cfg, key, "value")
        with self.assertRaises(config_store.ConfigError):
            config_store.set_value(cfg, "provider", "not-a-provider")
        with self.assertRaises(config_store.ConfigError):
            config_store.set_value(cfg, "depth", "ultra")
        with self.assertRaises(config_store.ConfigError):
            config_store.set_value(cfg, "max_iterations", "9")
        with self.assertRaises(config_store.ConfigError):
            config_store.set_value(cfg, "api_key_env", "not a var name")

    def test_apply_to_env_uses_defaults_and_respects_existing(self) -> None:
        cfg = config_store.set_value(config_store.default_config(), "provider", "anthropic")
        cfg = config_store.set_value(cfg, "model", "claude-test")
        cfg = config_store.set_value(cfg, "api_key_env", "MY_ANTHROPIC_KEY")
        env: dict[str, str] = {"RESEARCH_LLM_PROVIDER": "gemini"}
        config_store.apply_to_env(cfg, env)
        self.assertEqual(env["RESEARCH_LLM_PROVIDER"], "gemini")
        self.assertEqual(env["RESEARCH_MODEL"], "claude-test")
        self.assertEqual(env["RESEARCH_LLM_API_KEY_ENV"], "MY_ANTHROPIC_KEY")
        self.assertTrue(env["RESEARCH_RUN_DB"].endswith("research_runs.sqlite"))

    def test_sanitized_config_has_no_secret(self) -> None:
        cfg = config_store.mark_validated(config_store.default_config())
        config_store.store_secret("9router", "router-secret-value", allow_file=True)
        data = config_store.sanitized_config(cfg)
        self.assertTrue(data["validated"])
        self.assertTrue(data["credential_stored"])
        text = json.dumps(data)
        self.assertNotIn("router-secret-value", text)

    def test_file_credential_roundtrip_and_permissions(self) -> None:
        result = config_store.store_secret("anthropic", "sk-test-secret", allow_file=True)
        self.assertTrue(result.ok)
        self.assertEqual(result.backend, "file")
        cred_path = config_store.paths.credentials_file()
        self.assertTrue(cred_path.exists())
        self.assertEqual(stat.S_IMODE(cred_path.stat().st_mode), 0o600)
        config_text = cred_path.read_text(encoding="utf-8")
        self.assertIn("sk-test-secret", config_text)
        self.assertEqual(config_store.load_secret("anthropic"), "sk-test-secret")
        self.assertTrue(config_store.delete_secret("anthropic"))
        self.assertIsNone(config_store.load_secret("anthropic"))

    def test_store_secret_without_keyring_or_consent_fails(self) -> None:
        result = config_store.store_secret("anthropic", "sk-test", allow_file=False)
        self.assertFalse(result.ok)
        self.assertEqual(result.backend, "none")

    def test_inject_secret_does_not_write_config_json(self) -> None:
        config_store.store_secret("anthropic", "sk-injected", allow_file=True)
        cfg = config_store.set_value(config_store.default_config(), "provider", "anthropic")
        cfg = config_store.set_value(cfg, "model", "claude-test")
        path = config_store.save_config(cfg)
        self.assertNotIn("sk-injected", path.read_text(encoding="utf-8"))
        env: dict[str, str] = {}
        self.assertTrue(config_store.inject_secret(cfg, env))
        self.assertEqual(env["ANTHROPIC_API_KEY"], "sk-injected")
        # Existing environment value is never overwritten.
        env2 = {"ANTHROPIC_API_KEY": "already-set"}
        self.assertFalse(config_store.inject_secret(cfg, env2))
        self.assertEqual(env2["ANTHROPIC_API_KEY"], "already-set")

    def test_env_for_config_overrides_stale_values_and_injects_secret(self) -> None:
        config_store.store_secret("anthropic", "sk-env", allow_file=True)
        cfg = config_store.set_value(config_store.default_config(), "provider", "anthropic")
        cfg = config_store.set_value(cfg, "model", "claude-test")
        base = {
            "RESEARCH_LLM_PROVIDER": "9router",
            "RESEARCH_MODEL": "old-model",
            "RESEARCH_LLM_BASE_URL": "http://stale",
            "ANTHROPIC_API_KEY": "",
        }
        env = config_store.env_for_config(cfg, base_env=base)
        self.assertEqual(env["RESEARCH_LLM_PROVIDER"], "anthropic")
        self.assertEqual(env["RESEARCH_MODEL"], "claude-test")
        self.assertNotIn("RESEARCH_LLM_BASE_URL", env)
        self.assertEqual(env["ANTHROPIC_API_KEY"], "sk-env")

    def test_unset_and_mark_validated(self) -> None:
        cfg = config_store.default_config()
        cfg = config_store.set_value(cfg, "max_iterations", 2)
        cfg = config_store.mark_validated(cfg)
        self.assertTrue(cfg["validated"])
        self.assertTrue(cfg["validated_at"])
        cfg = config_store.unset_value(cfg, "max_iterations")
        self.assertIsNone(cfg["max_iterations"])
        self.assertFalse(cfg["validated"])
        with self.assertRaises(config_store.ConfigError):
            config_store.unset_value(cfg, "provider")

    def test_invalid_json_config_raises(self) -> None:
        path = config_store.paths.config_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{not-json", encoding="utf-8")
        with self.assertRaises(config_store.ConfigError):
            config_store.load_config()

    def test_mark_validated_sets_created_at(self) -> None:
        cfg = config_store.mark_validated(config_store.default_config())
        self.assertEqual(cfg["created_at"], cfg["validated_at"])


if __name__ == "__main__":
    unittest.main()
