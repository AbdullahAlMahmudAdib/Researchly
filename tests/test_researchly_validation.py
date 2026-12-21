from __future__ import annotations

import os
import unittest
from unittest import mock

import llm_adapter
from researchly import providers, validation


class FakeHealth:
    def __init__(self, ok: bool, detail: str = "") -> None:
        self.ok = ok
        self.detail = detail


class FakeClient:
    def __init__(
        self,
        *,
        health_ok: bool = True,
        health_detail: str = "configured (not probed)",
        probe_ok: bool = True,
        probe_detail: str = "probe succeeded",
        chat_text: str = "pong",
        chat_exc: Exception | None = None,
        probe_exc: Exception | None = None,
        health_exc: Exception | None = None,
    ) -> None:
        self.health_ok = health_ok
        self.health_detail = health_detail
        self.probe_ok = probe_ok
        self.probe_detail = probe_detail
        self.chat_text = chat_text
        self.chat_exc = chat_exc
        self.probe_exc = probe_exc
        self.health_exc = health_exc
        self.calls: list[str] = []

    def health_check(self, *, probe: bool = False):
        self.calls.append("probe" if probe else "health")
        if not probe:
            if self.health_exc:
                raise self.health_exc
            return FakeHealth(self.health_ok, self.health_detail)
        if self.probe_exc:
            raise self.probe_exc
        return FakeHealth(self.probe_ok, self.probe_detail)

    def chat(self, messages, **kwargs):
        self.calls.append("chat")
        if self.chat_exc:
            raise self.chat_exc
        return self.chat_text


def _cfg(**overrides):
    cfg = {
        "provider": "anthropic",
        "model": "claude-test",
        "base_url": None,
        "api_key_env": "ANTHROPIC_API_KEY",
        "ollama_base_url": None,
    }
    cfg.update(overrides)
    return cfg


class ProviderCatalogTests(unittest.TestCase):
    def test_catalog_matches_implemented_adapters(self) -> None:
        expected = {
            llm_adapter.SUPPORTED_PROVIDER,
            llm_adapter.OPENAI_COMPATIBLE_PROVIDER,
            llm_adapter.OLLAMA_PROVIDER,
            llm_adapter.ANTHROPIC_PROVIDER,
            llm_adapter.GEMINI_PROVIDER,
        }
        self.assertEqual(set(providers.PROVIDER_ORDER), expected)
        self.assertEqual(set(providers.PROVIDERS), expected)

    def test_9router_defaults_match_engine(self) -> None:
        spec = providers.get_provider("9router")
        self.assertEqual(spec.default_model, llm_adapter.MODEL)
        self.assertFalse(spec.needs_key)
        self.assertEqual(providers.default_key_env("ollama"), None)
        self.assertEqual(providers.default_key_env("anthropic"), "ANTHROPIC_API_KEY")


class ValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.env = mock.patch.dict(
            os.environ,
            {"RESEARCHLY_DISABLE_KEYRING": "1", "ANTHROPIC_API_KEY": "sk-env-existing"},
            clear=False,
        )
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()

    def _run(self, client=None, *, cfg=None, probe=True, secret=None, create_exc=None):
        fake = client or FakeClient()
        with mock.patch.object(validation, "create_llm_client") as factory:
            if create_exc is not None:
                factory.side_effect = create_exc
            else:
                factory.return_value = fake
            result = validation.validate_configuration(cfg or _cfg(), probe=probe, secret=secret)
        return result, fake, factory

    def test_successful_three_step_validation(self) -> None:
        result, fake, factory = self._run()
        self.assertTrue(result.ok)
        self.assertEqual(result.step, 0)
        self.assertEqual(result.category, "ok")
        self.assertEqual(fake.calls, ["health", "probe", "chat"])
        self.assertTrue(factory.called)

    def test_probe_false_stops_after_credentials(self) -> None:
        result, fake, _ = self._run(probe=False)
        self.assertTrue(result.ok)
        self.assertEqual(fake.calls, ["health"])

    def test_credentials_failure_step_one(self) -> None:
        client = FakeClient(health_ok=False, health_detail="api key not configured")
        result, _, _ = self._run(client)
        self.assertFalse(result.ok)
        self.assertEqual(result.step, 1)
        self.assertEqual(result.category, "credentials")

    def test_network_failure_step_two(self) -> None:
        client = FakeClient(probe_ok=False, probe_detail="probe failed")
        result, _, _ = self._run(client)
        self.assertFalse(result.ok)
        self.assertEqual(result.step, 2)
        self.assertEqual(result.category, "network")

    def test_9router_generic_probe_failure_falls_back_to_chat(self) -> None:
        client = FakeClient(probe_ok=False, probe_detail="probe failed")
        result, fake, _ = self._run(
            client,
            cfg=_cfg(provider="9router", model="oc/deepseek-v4.1-flash-free", api_key_env=None),
        )
        self.assertTrue(result.ok)
        self.assertEqual(result.step, 0)
        self.assertEqual(fake.calls, ["health", "probe", "chat", "chat"])

    def test_9router_probe_fallback_reports_timeout(self) -> None:
        client = FakeClient(
            probe_ok=False,
            probe_detail="probe failed",
            chat_exc=llm_adapter.LLMTimeoutError("provider request timed out"),
        )
        result, fake, _ = self._run(
            client,
            cfg=_cfg(provider="9router", model="oc/deepseek-v4.1-flash-free", api_key_env=None),
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.step, 2)
        self.assertEqual(result.category, "timeout")
        self.assertEqual(fake.calls, ["health", "probe", "chat"])

    def test_9router_probe_fallback_reports_empty_response(self) -> None:
        client = FakeClient(probe_ok=False, probe_detail="probe failed", chat_text="   ")
        result, _, _ = self._run(
            client,
            cfg=_cfg(provider="9router", model="oc/deepseek-v4.1-flash-free", api_key_env=None),
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.step, 2)
        self.assertEqual(result.category, "invalid_response")

    def test_authentication_failure_step_two(self) -> None:
        client = FakeClient(probe_ok=False, probe_detail="probe failed: authentication failed")
        result, _, _ = self._run(client)
        self.assertEqual(result.step, 2)
        self.assertEqual(result.category, "authentication")

    def test_model_not_installed_step_two(self) -> None:
        client = FakeClient(
            probe_ok=False,
            probe_detail="probe succeeded; model not installed locally (pull it manually)",
        )
        result, _, _ = self._run(client, cfg=_cfg(provider="ollama", model="llama3", api_key_env=None))
        self.assertEqual(result.step, 2)
        self.assertEqual(result.category, "invalid_model")

    def test_rate_limit_on_chat_step_three(self) -> None:
        client = FakeClient(chat_exc=llm_adapter.LLMRateLimitError("provider rate limit exceeded (HTTP 429)"))
        result, _, _ = self._run(client)
        self.assertFalse(result.ok)
        self.assertEqual(result.step, 3)
        self.assertEqual(result.category, "rate_limit")

    def test_authentication_on_chat_step_three(self) -> None:
        client = FakeClient(chat_exc=llm_adapter.LLMAuthenticationError("provider authentication failed (HTTP 401)"))
        result, _, _ = self._run(client)
        self.assertEqual(result.step, 3)
        self.assertEqual(result.category, "authentication")

    def test_timeout_on_chat_step_three(self) -> None:
        client = FakeClient(chat_exc=llm_adapter.LLMTimeoutError("provider request timed out"))
        result, _, _ = self._run(client)
        self.assertEqual(result.step, 3)
        self.assertEqual(result.category, "timeout")

    def test_text_429_is_classified_as_rate_limit(self) -> None:
        exc = RuntimeError(
            'DeepSeek request failed after 1 attempts: HTTP 429: '
            '{"error":{"type":"FreeUsageLimitError","message":"Free usage limit reached"}}'
        )
        self.assertEqual(validation.category_for_exception(exc), "rate_limit")

    def test_text_401_is_classified_as_authentication(self) -> None:
        exc = RuntimeError("request failed: HTTP 401 unauthorized")
        self.assertEqual(validation.category_for_exception(exc), "authentication")

    def test_invalid_model_on_chat(self) -> None:
        client = FakeClient(chat_exc=llm_adapter.LLMModelUnavailableError("provider model not found"))
        result, _, _ = self._run(client)
        self.assertEqual(result.step, 3)
        self.assertEqual(result.category, "invalid_model")

    def test_missing_dependency_reported(self) -> None:
        result, _, _ = self._run(
            create_exc=llm_adapter.LLMConfigurationError(
                "anthropic SDK is not installed; install it with: pip install anthropic"
            )
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.step, 1)
        self.assertEqual(result.category, "missing_dependency")

    def test_empty_chat_response_fails(self) -> None:
        client = FakeClient(chat_text="   ")
        result, _, _ = self._run(client)
        self.assertFalse(result.ok)
        self.assertEqual(result.step, 3)
        self.assertEqual(result.category, "invalid_response")

    def test_secret_values_are_redacted(self) -> None:
        client = FakeClient(
            chat_exc=llm_adapter.LLMAuthenticationError(
                "authentication failed with key sk-supersecret123456 and Authorization: Bearer abc.def"
            )
        )
        result, _, _ = self._run(client)
        self.assertNotIn("sk-supersecret123456", result.message)
        self.assertNotIn("abc.def", result.message)
        self.assertIn("[redacted]", result.message)

    def test_temporary_environment_is_restored(self) -> None:
        before = os.environ.get("RESEARCH_LLM_PROVIDER")
        self._run()
        self.assertEqual(os.environ.get("RESEARCH_LLM_PROVIDER"), before)


if __name__ == "__main__":
    unittest.main()
