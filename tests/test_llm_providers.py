"""Phase 4 Step 2: OpenAI-compatible adapter + factory/config tests (mocked)."""
from __future__ import annotations

import io
import json
import os
import sys
import types
import unittest
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from advanced_research import BudgetedClient
from agent_core import DeepSeekClient
from llm_adapter import (
    AnthropicAdapter,
    DeepSeekRouterAdapter,
    GeminiAdapter,
    LLMAuthenticationError,
    LLMConfigurationError,
    LLMConnectionError,
    LLMInvalidRequestError,
    LLMModelUnavailableError,
    LLMRateLimitError,
    LLMResponseError,
    LLMTimeoutError,
    LLMUnavailableError,
    OllamaAdapter,
    OpenAICompatibleAdapter,
    create_llm_client,
)
from research_config import ResearchConfig

FAKE_KEY = "sk-fake-openai-key"


class FakeResponse:
    def __init__(self, body):
        self._body = body

    def read(self, size=-1):
        if size is None or size < 0:
            return self._body
        return self._body[:size]

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def ok_body(text="hello", usage=None):
    payload = {"choices": [{"message": {"content": text}}]}
    if usage is not None:
        payload["usage"] = usage
    return json.dumps(payload).encode("utf-8")


def http_error(code, retry_after=None, body_text="provider error"):
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return urllib.error.HTTPError(
        "http://provider.test/v1/chat/completions",
        code,
        "error",
        headers,
        io.BytesIO(body_text.encode("utf-8")),
    )


class CaptureURLopen:
    def __init__(self, *results):
        self.results = list(results)
        self.requests = []
        self.timeouts = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        self.timeouts.append(timeout)
        result = self.results.pop(0) if self.results else FakeResponse(ok_body())
        if isinstance(result, Exception):
            raise result
        return result


def make_adapter(**overrides):
    kwargs = {
        "model": "test-model",
        "base_url": "http://provider.test/v1",
        "api_key": FAKE_KEY,
        "timeout_seconds": 42,
        "max_retries": 3,
    }
    kwargs.update(overrides)
    return OpenAICompatibleAdapter(**kwargs)


class OpenAICompatibleSuccessTests(unittest.TestCase):
    def test_success_payload_headers_and_timeout(self) -> None:
        capture = CaptureURLopen(FakeResponse(ok_body("hello")))
        adapter = make_adapter()
        with mock.patch("llm_adapter.urllib.request.urlopen", capture):
            result = adapter.chat(
                [{"role": "user", "content": "hi"}], max_tokens=10, temperature=0.5, retries=1
            )
        self.assertEqual(result, "hello")
        self.assertEqual(capture.timeouts, [42])
        request = capture.requests[0]
        self.assertEqual(request.full_url, "http://provider.test/v1/chat/completions")
        self.assertEqual(request.get_method(), "POST")
        self.assertTrue(request.get_header("Authorization").startswith("Bearer "))
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["model"], "test-model")
        self.assertEqual(payload["messages"], [{"role": "user", "content": "hi"}])
        self.assertFalse(payload["stream"])
        self.assertEqual(payload["max_tokens"], 10)
        self.assertEqual(payload["temperature"], 0.5)

    def test_base_url_trailing_slash_normalized(self) -> None:
        capture = CaptureURLopen(FakeResponse(ok_body()))
        adapter = make_adapter(base_url="http://provider.test/v1/")
        with mock.patch("llm_adapter.urllib.request.urlopen", capture):
            adapter.chat([{"role": "user", "content": "hi"}], retries=1)
        self.assertEqual(capture.requests[0].full_url, "http://provider.test/v1/chat/completions")

    def test_generate_reports_usage_when_present(self) -> None:
        usage = {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15}
        capture = CaptureURLopen(FakeResponse(ok_body("hi", usage=usage)))
        adapter = make_adapter()
        with mock.patch("llm_adapter.urllib.request.urlopen", capture):
            response = adapter.generate([{"role": "user", "content": "hi"}], retries=1)
        self.assertEqual(response.text, "hi")
        self.assertEqual(response.provider, "openai_compatible")
        self.assertIsNotNone(response.usage)
        self.assertEqual(response.usage.total_tokens, 15)
        self.assertFalse(response.usage.estimated)

    def test_capabilities_are_honest(self) -> None:
        caps = make_adapter().get_capabilities()
        self.assertTrue(caps.text_generation)
        self.assertTrue(caps.structured_json)
        self.assertFalse(caps.native_structured_json)
        self.assertFalse(caps.streaming)
        self.assertFalse(caps.tool_calling)
        self.assertTrue(caps.usage_reporting)
        info = make_adapter().get_model_info()
        self.assertEqual(info.provider, "openai_compatible")
        self.assertEqual(info.adapter, "openai-compatible-http")


class OpenAICompatibleConfigTests(unittest.TestCase):
    def test_missing_model_and_base_url_fail_explicitly(self) -> None:
        with self.assertRaises(LLMConfigurationError):
            OpenAICompatibleAdapter(base_url="http://provider.test/v1", api_key=FAKE_KEY)
        with self.assertRaises(LLMConfigurationError):
            OpenAICompatibleAdapter(model="m", api_key=FAKE_KEY)

    def test_key_env_precedence_and_cross_provider_isolation(self) -> None:
        adapter = OpenAICompatibleAdapter(model="m", base_url="http://provider.test/v1")
        cases = [
            ({"OPENAI_COMPATIBLE_API_KEY": "compat-key", "OPENAI_API_KEY": "std-key", "LLM_API_KEY": "gen-key"}, "compat-key"),
            ({"OPENAI_API_KEY": "std-key", "LLM_API_KEY": "gen-key"}, "std-key"),
            ({"LLM_API_KEY": "gen-key"}, "gen-key"),
        ]
        for env, expected in cases:
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(adapter._key(), expected)
        with mock.patch.dict(os.environ, {"ROUTER_API_KEY": "router-key", "ANTHROPIC_API_KEY": "anth-key"}, clear=True):
            with self.assertRaises(LLMConfigurationError) as caught:
                adapter._key()
            self.assertNotIn("router-key", str(caught.exception))
            self.assertIn("OPENAI_API_KEY", str(caught.exception))

    def test_explicit_api_key_env_name(self) -> None:
        adapter = OpenAICompatibleAdapter(
            model="m", base_url="http://provider.test/v1", api_key_env="MY_PROVIDER_KEY"
        )
        with mock.patch.dict(os.environ, {"MY_PROVIDER_KEY": "mine", "OPENAI_API_KEY": "std"}, clear=True):
            self.assertEqual(adapter._key(), "mine")


class OpenAICompatibleErrorTests(unittest.TestCase):
    def test_auth_failure_never_retries_and_never_leaks_key(self) -> None:
        capture = CaptureURLopen(http_error(401, body_text="bad key " + FAKE_KEY))
        adapter = make_adapter()
        with mock.patch("llm_adapter.urllib.request.urlopen", capture), mock.patch(
            "llm_adapter.time.sleep"
        ) as sleep_mock, self.assertRaises(LLMAuthenticationError) as caught:
            adapter.chat([{"role": "user", "content": "hi"}], retries=3)
        self.assertEqual(len(capture.requests), 1)
        sleep_mock.assert_not_called()
        self.assertNotIn(FAKE_KEY, str(caught.exception))

    def test_rate_limit_retries_then_succeeds_honoring_retry_after(self) -> None:
        capture = CaptureURLopen(http_error(429, retry_after=3), FakeResponse(ok_body("later")))
        adapter = make_adapter()
        with mock.patch("llm_adapter.urllib.request.urlopen", capture), mock.patch(
            "llm_adapter.time.sleep"
        ) as sleep_mock:
            result = adapter.chat([{"role": "user", "content": "hi"}], retries=3)
        self.assertEqual(result, "later")
        self.assertEqual(len(capture.requests), 2)
        self.assertEqual([call.args[0] for call in sleep_mock.call_args_list], [3.0])

    def test_rate_limit_exhausted_after_configured_cap(self) -> None:
        capture = CaptureURLopen(http_error(429), http_error(429))
        adapter = make_adapter(max_retries=2)
        with mock.patch("llm_adapter.urllib.request.urlopen", capture), mock.patch(
            "llm_adapter.time.sleep", lambda *args, **kwargs: None
        ), self.assertRaises(LLMRateLimitError):
            adapter.chat([{"role": "user", "content": "hi"}], retries=5)
        self.assertEqual(len(capture.requests), 2)

    def test_transient_500_then_success(self) -> None:
        capture = CaptureURLopen(http_error(500), FakeResponse(ok_body("recovered")))
        adapter = make_adapter()
        with mock.patch("llm_adapter.urllib.request.urlopen", capture), mock.patch(
            "llm_adapter.time.sleep", lambda *args, **kwargs: None
        ):
            self.assertEqual(adapter.chat([{"role": "user", "content": "hi"}], retries=2), "recovered")

    def test_invalid_request_and_model_not_found_are_immediate(self) -> None:
        adapter = make_adapter()
        capture = CaptureURLopen(http_error(400))
        with mock.patch("llm_adapter.urllib.request.urlopen", capture), self.assertRaises(
            LLMInvalidRequestError
        ):
            adapter.chat([{"role": "user", "content": "hi"}], retries=3)
        self.assertEqual(len(capture.requests), 1)
        capture = CaptureURLopen(http_error(404))
        with mock.patch("llm_adapter.urllib.request.urlopen", capture), self.assertRaises(
            LLMModelUnavailableError
        ):
            adapter.chat([{"role": "user", "content": "hi"}], retries=3)
        self.assertEqual(len(capture.requests), 1)

    def test_connection_and_timeout_errors_are_normalized_without_secrets(self) -> None:
        adapter = make_adapter(base_url="http://user:pass-secret@127.0.0.1:9999/v1")
        capture = CaptureURLopen(urllib.error.URLError("Connection refused"))
        with mock.patch("llm_adapter.urllib.request.urlopen", capture), self.assertRaises(
            LLMConnectionError
        ) as caught:
            adapter.chat([{"role": "user", "content": "hi"}], retries=1)
        self.assertNotIn("pass-secret", str(caught.exception))
        capture = CaptureURLopen(urllib.error.URLError(TimeoutError("timed out")))
        with mock.patch("llm_adapter.urllib.request.urlopen", capture), self.assertRaises(LLMTimeoutError):
            adapter.chat([{"role": "user", "content": "hi"}], retries=1)

    def test_malformed_and_empty_responses_are_response_errors(self) -> None:
        adapter = make_adapter()
        capture = CaptureURLopen(FakeResponse(b"not json"))
        with mock.patch("llm_adapter.urllib.request.urlopen", capture), self.assertRaises(LLMResponseError):
            adapter.chat([{"role": "user", "content": "hi"}], retries=1)
        capture = CaptureURLopen(FakeResponse(json.dumps({"choices": []}).encode("utf-8")))
        with mock.patch("llm_adapter.urllib.request.urlopen", capture), self.assertRaises(LLMResponseError):
            adapter.chat([{"role": "user", "content": "hi"}], retries=1)


class OpenAICompatibleHealthTests(unittest.TestCase):
    def test_health_probe_false_never_touches_network(self) -> None:
        adapter = make_adapter()
        with mock.patch("llm_adapter.urllib.request.urlopen", side_effect=AssertionError("network")):
            status = adapter.health_check(probe=False)
        self.assertTrue(status.ok)
        self.assertFalse(status.probed)

    def test_health_probe_false_reports_missing_key_without_network(self) -> None:
        adapter = OpenAICompatibleAdapter(model="m", base_url="http://provider.test/v1")
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch(
            "llm_adapter.urllib.request.urlopen", side_effect=AssertionError("network")
        ):
            status = adapter.health_check(probe=False)
        self.assertFalse(status.ok)
        self.assertIn("api key not configured", status.detail)

    def test_health_probe_true_uses_models_endpoint_and_sanitizes(self) -> None:
        capture = CaptureURLopen(FakeResponse(b'{"data": []}'))
        adapter = make_adapter()
        with mock.patch("llm_adapter.urllib.request.urlopen", capture):
            status = adapter.health_check(probe=True)
        self.assertTrue(status.ok)
        self.assertTrue(status.probed)
        self.assertEqual(capture.requests[0].full_url, "http://provider.test/v1/models")
        self.assertEqual(capture.requests[0].get_method(), "GET")
        capture = CaptureURLopen(http_error(401, body_text="bad " + FAKE_KEY))
        with mock.patch("llm_adapter.urllib.request.urlopen", capture):
            status = adapter.health_check(probe=True)
        self.assertFalse(status.ok)
        self.assertNotIn(FAKE_KEY, status.detail)


class FactoryAndConfigTests(unittest.TestCase):
    def test_factory_openai_compatible_from_env_config(self) -> None:
        cfg = ResearchConfig.from_env(
            {
                "RESEARCH_LLM_PROVIDER": "openai_compatible",
                "RESEARCH_LLM_BASE_URL": "http://provider.test/v1",
                "RESEARCH_LLM_MODEL": "env-model",
                "RESEARCH_LLM_TIMEOUT_SECONDS": "9",
            }
        )
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": FAKE_KEY}, clear=True):
            client = create_llm_client(cfg)
        self.assertIsInstance(client, OpenAICompatibleAdapter)
        self.assertEqual(client.model, "env-model")
        self.assertEqual(client.base_url, "http://provider.test/v1")
        self.assertEqual(client.timeout_seconds, 9)

    def test_factory_openai_missing_base_url_fails_explicitly(self) -> None:
        cfg = ResearchConfig.from_env(
            {
                "RESEARCH_LLM_PROVIDER": "openai_compatible",
                "RESEARCH_LLM_MODEL": "env-model",
            }
        )
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": FAKE_KEY}, clear=True), self.assertRaises(
            LLMConfigurationError
        ) as caught:
            create_llm_client(cfg)
        self.assertIn("RESEARCH_LLM_BASE_URL", str(caught.exception))

    def test_factory_openai_missing_model_fails_explicitly(self) -> None:
        cfg = ResearchConfig.from_env(
            {
                "RESEARCH_LLM_PROVIDER": "openai_compatible",
                "RESEARCH_LLM_BASE_URL": "http://provider.test/v1",
            }
        )
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": FAKE_KEY}, clear=True), self.assertRaises(
            LLMConfigurationError
        ) as caught:
            create_llm_client(cfg)
        self.assertIn("model is required", str(caught.exception))

    def test_factory_default_still_deepseek_and_base_url_wired(self) -> None:
        cfg = ResearchConfig.from_env({"RESEARCH_LLM_BASE_URL": "http://router.test/v9/"})
        client = create_llm_client(cfg)
        self.assertIsInstance(client, DeepSeekRouterAdapter)
        self.assertEqual(client.base_url, "http://router.test/v9")
        self.assertEqual(client._inner.base_url, "http://router.test/v9")

    def test_deepseek_client_base_url_default_and_custom(self) -> None:
        body = ok_body("ok")
        seen = []

        def fake_urlopen(request, timeout=None):
            seen.append(request.full_url)
            return FakeResponse(body)

        with mock.patch.dict(os.environ, {"ROUTER_API_KEY": "sk-fake-router"}, clear=True), mock.patch(
            "agent_core.urllib.request.urlopen", side_effect=fake_urlopen
        ):
            DeepSeekClient().chat([{"role": "user", "content": "hi"}], retries=1)
            DeepSeekClient(base_url="http://router.test/v9/").chat(
                [{"role": "user", "content": "hi"}], retries=1
            )
        self.assertEqual(seen[0], "http://127.0.0.1:20128/v1/chat/completions")
        self.assertEqual(seen[1], "http://router.test/v9/chat/completions")

    def test_unknown_and_future_providers_fail_without_fallback(self) -> None:
        for provider in ("nope",):
            cfg = ResearchConfig.from_env({"RESEARCH_LLM_PROVIDER": provider})
            with self.assertRaises(LLMConfigurationError):
                create_llm_client(cfg)

    def test_budgeted_client_with_openai_adapter(self) -> None:
        capture = CaptureURLopen(FakeResponse(ok_body("budgeted-ok")))
        adapter = make_adapter()
        state = {"budget": {}}
        budgeted = BudgetedClient(adapter, state, ResearchConfig.from_env({}))
        with mock.patch("llm_adapter.urllib.request.urlopen", capture):
            result = budgeted.chat([{"role": "user", "content": "hi"}], retries=1)
        self.assertEqual(result, "budgeted-ok")
        self.assertGreater(state["budget"]["tokens_used"], 0)
        self.assertEqual(budgeted.get_model_info().provider, "openai_compatible")
        self.assertTrue(budgeted.get_capabilities().usage_reporting)



class OllamaAdapterTests(unittest.TestCase):
    def make_ollama(self, **overrides):
        kwargs = {"model": "llama3.1", "base_url": "http://localhost:11434", "timeout_seconds": 42, "max_retries": 3}
        kwargs.update(overrides)
        return OllamaAdapter(**kwargs)

    def test_factory_creates_ollama_from_env_config(self) -> None:
        cfg = ResearchConfig.from_env(
            {
                "RESEARCH_LLM_PROVIDER": "ollama",
                "RESEARCH_LLM_MODEL": "llama3.1:8b",
                "OLLAMA_BASE_URL": "http://localhost:11434/",
                "RESEARCH_LLM_TIMEOUT_SECONDS": "9",
            }
        )
        client = create_llm_client(cfg)
        self.assertIsInstance(client, OllamaAdapter)
        self.assertEqual(client.model, "llama3.1:8b")
        self.assertEqual(client.base_url, "http://localhost:11434")
        self.assertEqual(client.timeout_seconds, 9)

    def test_factory_default_base_url_and_precedence(self) -> None:
        default_cfg = ResearchConfig.from_env(
            {"RESEARCH_LLM_PROVIDER": "ollama", "RESEARCH_LLM_MODEL": "llama3.1"}
        )
        self.assertEqual(create_llm_client(default_cfg).base_url, "http://localhost:11434")
        env_cfg = ResearchConfig.from_env(
            {
                "RESEARCH_LLM_PROVIDER": "ollama",
                "RESEARCH_LLM_MODEL": "llama3.1",
                "OLLAMA_BASE_URL": "http://ollama-env.test:11434",
            }
        )
        self.assertEqual(create_llm_client(env_cfg).base_url, "http://ollama-env.test:11434")
        generic_cfg = ResearchConfig.from_env(
            {
                "RESEARCH_LLM_PROVIDER": "ollama",
                "RESEARCH_LLM_MODEL": "llama3.1",
                "RESEARCH_LLM_BASE_URL": "http://generic.test:9999/",
                "OLLAMA_BASE_URL": "http://ollama-env.test:11434",
            }
        )
        self.assertEqual(create_llm_client(generic_cfg).base_url, "http://generic.test:9999")

    def test_missing_model_fails_explicitly(self) -> None:
        with self.assertRaises(LLMConfigurationError):
            OllamaAdapter(base_url="http://localhost:11434")
        cfg = ResearchConfig.from_env(
            {
                "RESEARCH_LLM_PROVIDER": "ollama",
                "RESEARCH_LLM_BASE_URL": "http://localhost:11434",
            }
        )
        with mock.patch.dict(os.environ, {}, clear=True), self.assertRaises(LLMConfigurationError) as caught:
            create_llm_client(cfg)
        self.assertIn("RESEARCH_LLM_MODEL", str(caught.exception))

    def test_chat_payload_no_auth_header_and_trailing_slash(self) -> None:
        capture = CaptureURLopen(FakeResponse(json.dumps({"message": {"content": "local ok"}}).encode("utf-8")))
        adapter = self.make_ollama(base_url="http://localhost:11434/")
        env = {"OPENAI_API_KEY": "sk-fake-openai", "ROUTER_API_KEY": "sk-fake-router"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch(
            "llm_adapter.urllib.request.urlopen", capture
        ):
            result = adapter.chat([{"role": "user", "content": "hi"}], retries=1)
        self.assertEqual(result, "local ok")
        request = capture.requests[0]
        self.assertEqual(request.full_url, "http://localhost:11434/api/chat")
        self.assertIsNone(request.get_header("Authorization"))
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["model"], "llama3.1")
        self.assertEqual(payload["messages"], [{"role": "user", "content": "hi"}])
        self.assertFalse(payload["stream"])
        self.assertEqual(capture.timeouts, [42])

    def test_generate_usage_present_and_absent(self) -> None:
        body = json.dumps(
            {"message": {"content": "hi"}, "prompt_eval_count": 11, "eval_count": 4}
        ).encode("utf-8")
        capture = CaptureURLopen(FakeResponse(body))
        adapter = self.make_ollama()
        with mock.patch("llm_adapter.urllib.request.urlopen", capture):
            response = adapter.generate([{"role": "user", "content": "hi"}], retries=1)
        self.assertEqual(response.provider, "ollama")
        self.assertIsNotNone(response.usage)
        self.assertEqual(response.usage.input_tokens, 11)
        self.assertEqual(response.usage.output_tokens, 4)
        self.assertEqual(response.usage.total_tokens, 15)
        self.assertFalse(response.usage.estimated)
        capture = CaptureURLopen(FakeResponse(json.dumps({"message": {"content": "hi"}}).encode("utf-8")))
        with mock.patch("llm_adapter.urllib.request.urlopen", capture):
            response = adapter.generate([{"role": "user", "content": "hi"}], retries=1)
        self.assertIsNone(response.usage)

    def test_capabilities_and_model_info_are_honest(self) -> None:
        adapter = self.make_ollama()
        caps = adapter.get_capabilities()
        self.assertTrue(caps.text_generation)
        self.assertTrue(caps.structured_json)
        self.assertFalse(caps.native_structured_json)
        self.assertFalse(caps.streaming)
        self.assertFalse(caps.tool_calling)
        self.assertTrue(caps.usage_reporting)
        self.assertIsNone(caps.context_window)
        info = adapter.get_model_info()
        self.assertEqual(info.provider, "ollama")
        self.assertEqual(info.model, "llama3.1")

    def test_health_probe_false_makes_no_network_call(self) -> None:
        adapter = self.make_ollama()
        with mock.patch("llm_adapter.urllib.request.urlopen", side_effect=AssertionError("network")):
            status = adapter.health_check(probe=False)
        self.assertTrue(status.ok)
        self.assertFalse(status.probed)

    def test_health_probe_true_tags_model_matching_variants(self) -> None:
        cases = [
            ("llama3.1", [{"name": "llama3.1:latest"}], True),
            ("llama3.1:latest", [{"name": "llama3.1:latest"}], True),
            ("llama3.1:8b", [{"model": "llama3.1"}], True),
            ("llama3.1", [{"name": "mistral:latest"}], False),
        ]
        for model, models, expected in cases:
            body = json.dumps({"models": models}).encode("utf-8")
            capture = CaptureURLopen(FakeResponse(body))
            adapter = self.make_ollama(model=model)
            with mock.patch("llm_adapter.urllib.request.urlopen", capture):
                status = adapter.health_check(probe=True)
            self.assertEqual(status.ok, expected, model)
            self.assertTrue(status.probed)
            self.assertEqual(capture.requests[0].full_url, "http://localhost:11434/api/tags")
            self.assertEqual(capture.requests[0].get_method(), "GET")
            self.assertIsNone(capture.requests[0].get_header("Authorization"))

    def test_health_probe_connection_failure_is_sanitized(self) -> None:
        adapter = self.make_ollama(base_url="http://user:pass-secret@127.0.0.1:9999")
        capture = CaptureURLopen(urllib.error.URLError("Connection refused"))
        with mock.patch("llm_adapter.urllib.request.urlopen", capture):
            status = adapter.health_check(probe=True)
        self.assertFalse(status.ok)
        self.assertNotIn("pass-secret", status.detail)
        self.assertNotIn("pass-secret", repr(status))

    def test_model_not_found_404_and_400_body_are_sanitized(self) -> None:
        adapter = self.make_ollama()
        body_text = "model SECRETBODY not found"
        capture = CaptureURLopen(http_error(404, body_text=body_text))
        with mock.patch("llm_adapter.urllib.request.urlopen", capture), mock.patch(
            "llm_adapter.time.sleep"
        ) as sleep_mock, self.assertRaises(LLMModelUnavailableError) as caught:
            adapter.chat([{"role": "user", "content": "hi"}], retries=3)
        self.assertEqual(len(capture.requests), 1)
        sleep_mock.assert_not_called()
        self.assertIn("llama3.1", str(caught.exception))
        self.assertIn("pull it manually", str(caught.exception))
        self.assertNotIn("SECRETBODY", str(caught.exception))
        not_found_body = json.dumps({"error": "model 'llama3.1' not found, try pulling it"}).encode("utf-8")
        capture = CaptureURLopen(http_error(400, body_text=not_found_body.decode("utf-8")))
        with mock.patch("llm_adapter.urllib.request.urlopen", capture), self.assertRaises(
            LLMModelUnavailableError
        ):
            adapter.chat([{"role": "user", "content": "hi"}], retries=3)
        self.assertEqual(len(capture.requests), 1)

    def test_invalid_and_auth_errors_are_immediate(self) -> None:
        adapter = self.make_ollama()
        capture = CaptureURLopen(http_error(400, body_text="bad request SECRETBODY"))
        with mock.patch("llm_adapter.urllib.request.urlopen", capture), self.assertRaises(
            LLMInvalidRequestError
        ) as caught:
            adapter.chat([{"role": "user", "content": "hi"}], retries=3)
        self.assertEqual(len(capture.requests), 1)
        self.assertNotIn("SECRETBODY", str(caught.exception))
        capture = CaptureURLopen(http_error(401))
        with mock.patch("llm_adapter.urllib.request.urlopen", capture), self.assertRaises(
            LLMAuthenticationError
        ):
            adapter.chat([{"role": "user", "content": "hi"}], retries=3)
        self.assertEqual(len(capture.requests), 1)

    def test_retry_transient_then_success_and_cap(self) -> None:
        ok = FakeResponse(json.dumps({"message": {"content": "later"}}).encode("utf-8"))
        capture = CaptureURLopen(http_error(429, retry_after=3), ok)
        adapter = self.make_ollama()
        with mock.patch("llm_adapter.urllib.request.urlopen", capture), mock.patch(
            "llm_adapter.time.sleep"
        ) as sleep_mock:
            result = adapter.chat([{"role": "user", "content": "hi"}], retries=3)
        self.assertEqual(result, "later")
        self.assertEqual([call.args[0] for call in sleep_mock.call_args_list], [3.0])
        capture = CaptureURLopen(http_error(500), http_error(500))
        adapter = self.make_ollama(max_retries=2)
        with mock.patch("llm_adapter.urllib.request.urlopen", capture), mock.patch(
            "llm_adapter.time.sleep", lambda *args, **kwargs: None
        ), self.assertRaises(LLMUnavailableError):
            adapter.chat([{"role": "user", "content": "hi"}], retries=5)
        self.assertEqual(len(capture.requests), 2)

    def test_connection_and_timeout_normalization(self) -> None:
        adapter = self.make_ollama()
        capture = CaptureURLopen(urllib.error.URLError("Connection refused"))
        with mock.patch("llm_adapter.urllib.request.urlopen", capture), self.assertRaises(LLMConnectionError):
            adapter.chat([{"role": "user", "content": "hi"}], retries=1)
        capture = CaptureURLopen(urllib.error.URLError(TimeoutError("timed out")))
        with mock.patch("llm_adapter.urllib.request.urlopen", capture), self.assertRaises(LLMTimeoutError):
            adapter.chat([{"role": "user", "content": "hi"}], retries=1)

    def test_budgeted_client_with_ollama_adapter(self) -> None:
        body = json.dumps({"message": {"content": "budgeted"}, "prompt_eval_count": 5, "eval_count": 2}).encode("utf-8")
        capture = CaptureURLopen(FakeResponse(body))
        adapter = self.make_ollama()
        state = {"budget": {}}
        budgeted = BudgetedClient(adapter, state, ResearchConfig.from_env({}))
        with mock.patch("llm_adapter.urllib.request.urlopen", capture):
            result = budgeted.chat([{"role": "user", "content": "hi"}], retries=1)
        self.assertEqual(result, "budgeted")
        self.assertGreater(state["budget"]["tokens_used"], 0)
        self.assertEqual(budgeted.get_model_info().provider, "ollama")
        self.assertEqual(budgeted.get_capabilities().provider, "ollama")



class FakeSDKError(Exception):
    def __init__(self, message="fake sdk error", status_code=None, headers=None):
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code
        if headers is not None:
            self.response = SimpleNamespace(headers=headers)


def _fake_anthropic_module(results):
    calls = []
    instances = []

    class FakeMessages:
        def create(self, **kwargs):
            calls.append(kwargs)
            result = results.pop(0)
            if isinstance(result, Exception):
                raise result
            return result

    class FakeModels:
        def list(self):
            return iter([SimpleNamespace(id="fake-model")])

    class FakeAnthropicClient:
        def __init__(self, api_key=None, timeout=None, max_retries=None):
            self.api_key = api_key
            self.timeout = timeout
            self.max_retries = max_retries
            self.messages = FakeMessages()
            self.models = FakeModels()
            instances.append(self)

    module = types.ModuleType("anthropic")
    module.Anthropic = FakeAnthropicClient
    return module, calls, instances


def _anthropic_response(texts, usage=None):
    blocks = [SimpleNamespace(type="text", text=text) for text in texts]
    return SimpleNamespace(
        content=blocks,
        usage=SimpleNamespace(input_tokens=10, output_tokens=5) if usage else None,
    )


class AnthropicAdapterTests(unittest.TestCase):
    def make_anthropic(self, **overrides):
        kwargs = {"model": "fake-claude", "api_key": FAKE_KEY, "timeout_seconds": 42, "max_retries": 3}
        kwargs.update(overrides)
        return AnthropicAdapter(**kwargs)

    def test_lazy_import_other_providers_do_not_require_sdk(self) -> None:
        self.assertNotIn("anthropic", sys.modules)
        self.assertNotIn("google.genai", sys.modules)
        self.assertIsInstance(DeepSeekRouterAdapter(), DeepSeekRouterAdapter)
        self.assertIsInstance(make_adapter(), OpenAICompatibleAdapter)
        self.assertIsInstance(OllamaAdapter(model="llama3.1"), OllamaAdapter)
        self.assertIsInstance(self.make_anthropic(), AnthropicAdapter)
        self.assertIsInstance(GeminiAdapter(model="fake-gemini"), GeminiAdapter)
        self.assertNotIn("anthropic", sys.modules)
        self.assertNotIn("google.genai", sys.modules)

    def test_missing_sdk_gives_install_instruction(self) -> None:
        adapter = self.make_anthropic()
        with mock.patch.dict(sys.modules, {"anthropic": None}), self.assertRaises(
            LLMConfigurationError
        ) as caught:
            adapter.chat([{"role": "user", "content": "hi"}], retries=1)
        self.assertIn("pip install anthropic", str(caught.exception))
        self.assertNotIn(FAKE_KEY, str(caught.exception))

    def test_missing_key_and_cross_provider_isolation(self) -> None:
        module, _calls, instances = _fake_anthropic_module([])
        adapter = AnthropicAdapter(model="fake-claude")
        env = {"OPENAI_API_KEY": "sk-openai-x", "ROUTER_API_KEY": "sk-router-x", "GEMINI_API_KEY": "gem-x"}
        with mock.patch.dict(sys.modules, {"anthropic": module}), mock.patch.dict(
            os.environ, env, clear=True
        ), self.assertRaises(LLMConfigurationError) as caught:
            adapter.chat([{"role": "user", "content": "hi"}], retries=1)
        self.assertIn("ANTHROPIC_API_KEY", str(caught.exception))
        self.assertNotIn("sk-openai-x", str(caught.exception))
        self.assertEqual(instances, [])

    def test_payload_system_and_multiple_blocks_and_usage(self) -> None:
        module, calls, instances = _fake_anthropic_module(
            [_anthropic_response(["Hel", "lo"], usage=True)]
        )
        adapter = self.make_anthropic()
        messages = [
            {"role": "system", "content": "Be precise."},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
        ]
        with mock.patch.dict(sys.modules, {"anthropic": module}):
            response = adapter.generate(messages, max_tokens=99, temperature=0.5, retries=1)
        self.assertEqual(response.text, "Hello")
        self.assertEqual(response.usage.total_tokens, 15)
        self.assertFalse(response.usage.estimated)
        self.assertEqual(instances[0].timeout, 42.0)
        self.assertEqual(instances[0].max_retries, 0)
        self.assertEqual(calls[0]["system"], "Be precise.")
        self.assertEqual(calls[0]["model"], "fake-claude")
        self.assertEqual(calls[0]["max_tokens"], 99)
        self.assertEqual(
            calls[0]["messages"],
            [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}],
        )

    def test_non_text_blocks_ignored_and_empty_is_response_error(self) -> None:
        response = SimpleNamespace(
            content=[SimpleNamespace(type="thinking", text="secret thought"), SimpleNamespace(type="text", text="answer")],
            usage=None,
        )
        module, _calls, _instances = _fake_anthropic_module([response])
        adapter = self.make_anthropic()
        with mock.patch.dict(sys.modules, {"anthropic": module}):
            self.assertEqual(adapter.chat([{"role": "user", "content": "hi"}], retries=1), "answer")
        empty = SimpleNamespace(content=[SimpleNamespace(type="thinking", text="x")], usage=None)
        module, _calls, _instances = _fake_anthropic_module([empty])
        adapter = self.make_anthropic()
        with mock.patch.dict(sys.modules, {"anthropic": module}), self.assertRaises(LLMResponseError):
            adapter.chat([{"role": "user", "content": "hi"}], retries=1)

    def test_auth_400_404_mapping_no_retry_no_leak(self) -> None:
        cases = [
            (FakeSDKError("bad key SECRET", status_code=401), LLMAuthenticationError),
            (FakeSDKError("bad request SECRET", status_code=400), LLMInvalidRequestError),
            (FakeSDKError("model not found SECRET", status_code=404), LLMModelUnavailableError),
        ]
        for error, expected in cases:
            module, calls, _instances = _fake_anthropic_module([error])
            adapter = self.make_anthropic()
            with mock.patch.dict(sys.modules, {"anthropic": module}), self.assertRaises(expected) as caught:
                adapter.chat([{"role": "user", "content": "hi"}], retries=3)
            self.assertEqual(len(calls), 1)
            self.assertNotIn("SECRET", str(caught.exception))

    def test_rate_limit_retry_after_and_cap(self) -> None:
        rate = FakeSDKError("slow down", status_code=429, headers={"Retry-After": "3"})
        module, calls, _instances = _fake_anthropic_module([rate, _anthropic_response(["later"])])
        adapter = self.make_anthropic()
        with mock.patch.dict(sys.modules, {"anthropic": module}), mock.patch(
            "llm_adapter.time.sleep"
        ) as sleep_mock:
            result = adapter.chat([{"role": "user", "content": "hi"}], retries=3)
        self.assertEqual(result, "later")
        self.assertEqual([call.args[0] for call in sleep_mock.call_args_list], [3.0])
        module, calls, _instances = _fake_anthropic_module(
            [FakeSDKError("x", status_code=500), FakeSDKError("y", status_code=500)]
        )
        adapter = self.make_anthropic(max_retries=2)
        with mock.patch.dict(sys.modules, {"anthropic": module}), mock.patch(
            "llm_adapter.time.sleep", lambda *args, **kwargs: None
        ), self.assertRaises(LLMUnavailableError):
            adapter.chat([{"role": "user", "content": "hi"}], retries=5)
        self.assertEqual(len(calls), 2)

    def test_connection_and_timeout_mapping(self) -> None:
        class FakeConnectionError(Exception):
            pass

        class FakeTimeoutError(Exception):
            pass

        module, _calls, _instances = _fake_anthropic_module([FakeConnectionError("down")])
        adapter = self.make_anthropic()
        with mock.patch.dict(sys.modules, {"anthropic": module}), self.assertRaises(LLMConnectionError):
            adapter.chat([{"role": "user", "content": "hi"}], retries=1)
        module, _calls, _instances = _fake_anthropic_module([FakeTimeoutError("slow")])
        adapter = self.make_anthropic()
        with mock.patch.dict(sys.modules, {"anthropic": module}), self.assertRaises(LLMTimeoutError):
            adapter.chat([{"role": "user", "content": "hi"}], retries=1)

    def test_health_probe_false_no_import_no_network(self) -> None:
        adapter = self.make_anthropic()
        with mock.patch.dict(sys.modules, {"anthropic": None}):
            status = adapter.health_check(probe=False)
        self.assertTrue(status.ok)
        self.assertFalse(status.probed)

    def test_health_probe_true_success_and_auth_failure(self) -> None:
        module, _calls, _instances = _fake_anthropic_module([])
        adapter = self.make_anthropic()
        with mock.patch.dict(sys.modules, {"anthropic": module}):
            status = adapter.health_check(probe=True)
        self.assertTrue(status.ok)
        self.assertTrue(status.probed)
        module, _calls, _instances = _fake_anthropic_module([])
        adapter = self.make_anthropic()

        def failing_list():
            raise FakeSDKError("bad key SECRET", status_code=401)

        adapter._client = SimpleNamespace()
        adapter._client.models = SimpleNamespace(list=failing_list)
        adapter._client.messages = SimpleNamespace(create=lambda **kwargs: None)
        status = adapter.health_check(probe=True)
        self.assertFalse(status.ok)
        self.assertIn("authentication failed", status.detail)
        self.assertNotIn("SECRET", status.detail)

    def test_factory_anthropic_and_missing_model(self) -> None:
        cfg = ResearchConfig.from_env(
            {"RESEARCH_LLM_PROVIDER": "anthropic", "RESEARCH_LLM_MODEL": "env-claude"}
        )
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": FAKE_KEY}, clear=True):
            client = create_llm_client(cfg)
        self.assertIsInstance(client, AnthropicAdapter)
        self.assertEqual(client.model, "env-claude")
        cfg = ResearchConfig.from_env(
            {"RESEARCH_LLM_PROVIDER": "anthropic", "RESEARCH_LLM_BASE_URL": "http://unused.test"}
        )
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": FAKE_KEY}, clear=True), self.assertRaises(
            LLMConfigurationError
        ):
            create_llm_client(cfg)

    def test_budgeted_client_with_anthropic_adapter(self) -> None:
        module, _calls, _instances = _fake_anthropic_module([_anthropic_response(["budgeted"])])
        adapter = self.make_anthropic()
        state = {"budget": {}}
        budgeted = BudgetedClient(adapter, state, ResearchConfig.from_env({}))
        with mock.patch.dict(sys.modules, {"anthropic": module}):
            result = budgeted.chat([{"role": "user", "content": "hi"}], retries=1)
        self.assertEqual(result, "budgeted")
        self.assertGreater(state["budget"]["tokens_used"], 0)
        self.assertEqual(budgeted.get_model_info().provider, "anthropic")


def _fake_gemini_modules(results):
    calls = []
    instances = []

    class FakeContent:
        def __init__(self, role=None, parts=None):
            self.role = role
            self.parts = parts or []

    class FakePart:
        def __init__(self, text=None):
            self.text = text

    class FakeConfig:
        def __init__(self, system_instruction=None, max_output_tokens=None, temperature=None):
            self.system_instruction = system_instruction
            self.max_output_tokens = max_output_tokens
            self.temperature = temperature

    class FakeHttpOptions:
        def __init__(self, timeout=None):
            self.timeout = timeout

    types_ns = SimpleNamespace(Content=FakeContent, Part=FakePart, GenerateContentConfig=FakeConfig, HttpOptions=FakeHttpOptions)

    class FakeModels:
        def generate_content(self, model=None, contents=None, config=None):
            calls.append({"model": model, "contents": contents, "config": config})
            result = results.pop(0)
            if isinstance(result, Exception):
                raise result
            return result

        def list(self):
            return iter([SimpleNamespace(name="models/fake")])

    class FakeClient:
        def __init__(self, api_key=None, http_options=None):
            self.api_key = api_key
            self.http_options = http_options
            self.models = FakeModels()
            instances.append(self)

    genai_module = types.ModuleType("google.genai")
    genai_module.Client = FakeClient
    genai_module.types = types_ns
    google_pkg = types.ModuleType("google")
    google_pkg.genai = genai_module
    return {"google": google_pkg, "google.genai": genai_module}, calls, instances


def _gemini_response(text="gemini hi", usage=True):
    metadata = None
    if usage:
        metadata = SimpleNamespace(prompt_token_count=7, candidates_token_count=3, total_token_count=10)
    return SimpleNamespace(text=text, candidates=[], usage_metadata=metadata)


class GeminiAdapterTests(unittest.TestCase):
    def make_gemini(self, **overrides):
        kwargs = {"model": "fake-gemini", "api_key": FAKE_KEY, "timeout_seconds": 42, "max_retries": 3}
        kwargs.update(overrides)
        return GeminiAdapter(**kwargs)

    def test_missing_sdk_gives_install_instruction(self) -> None:
        adapter = self.make_gemini()
        with mock.patch.dict(sys.modules, {"google": None, "google.genai": None}), self.assertRaises(
            LLMConfigurationError
        ) as caught:
            adapter.chat([{"role": "user", "content": "hi"}], retries=1)
        self.assertIn("pip install google-genai", str(caught.exception))
        self.assertNotIn(FAKE_KEY, str(caught.exception))

    def test_key_precedence_and_cross_provider_isolation(self) -> None:
        adapter = GeminiAdapter(model="fake-gemini")
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "gem-key", "GOOGLE_API_KEY": "goog-key"}, clear=True):
            self.assertEqual(adapter._key(), "gem-key")
        with mock.patch.dict(os.environ, {"GOOGLE_API_KEY": "goog-key"}, clear=True):
            self.assertEqual(adapter._key(), "goog-key")
        env = {"OPENAI_API_KEY": "sk-openai-x", "ANTHROPIC_API_KEY": "anth-x", "ROUTER_API_KEY": "sk-router-x"}
        with mock.patch.dict(os.environ, env, clear=True), self.assertRaises(LLMConfigurationError) as caught:
            adapter._key()
        self.assertIn("GEMINI_API_KEY", str(caught.exception))
        self.assertNotIn("sk-openai-x", str(caught.exception))

    def test_payload_system_roles_and_text_extraction(self) -> None:
        modules, calls, instances = _fake_gemini_modules([_gemini_response("gemini hi")])
        adapter = self.make_gemini()
        messages = [
            {"role": "system", "content": "Be precise."},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
        ]
        with mock.patch.dict(sys.modules, modules):
            response = adapter.generate(messages, max_tokens=77, temperature=0.5, retries=1)
        self.assertEqual(response.text, "gemini hi")
        self.assertEqual(response.usage.total_tokens, 10)
        self.assertFalse(response.usage.estimated)
        self.assertEqual(instances[0].http_options.timeout, 42000)
        self.assertEqual(calls[0]["model"], "fake-gemini")
        self.assertEqual(calls[0]["config"].system_instruction, "Be precise.")
        self.assertEqual(calls[0]["config"].max_output_tokens, 77)
        roles = [content.role for content in calls[0]["contents"]]
        self.assertEqual(roles, ["user", "model"])
        texts = [content.parts[0].text for content in calls[0]["contents"]]
        self.assertEqual(texts, ["hi", "hello"])

    def test_text_fallback_from_candidates_and_absent_usage(self) -> None:
        part = SimpleNamespace(text="from candidates")
        content = SimpleNamespace(parts=[part])
        candidate = SimpleNamespace(content=content)
        response = SimpleNamespace(text=None, candidates=[candidate], usage_metadata=None)
        modules, _calls, _instances = _fake_gemini_modules([response])
        adapter = self.make_gemini()
        with mock.patch.dict(sys.modules, modules):
            generated = adapter.generate([{"role": "user", "content": "hi"}], retries=1)
        self.assertEqual(generated.text, "from candidates")
        self.assertIsNone(generated.usage)

    def test_auth_quota_invalid_and_not_found_mapping(self) -> None:
        cases = [
            (FakeSDKError("bad key SECRET", status_code=401), LLMAuthenticationError),
            (FakeSDKError("quota SECRET", status_code=429), LLMRateLimitError),
            (FakeSDKError("bad request SECRET", status_code=400), LLMInvalidRequestError),
            (FakeSDKError("model not found SECRET", status_code=404), LLMModelUnavailableError),
        ]
        for error, expected in cases:
            modules, calls, _instances = _fake_gemini_modules([error])
            adapter = self.make_gemini()
            with mock.patch.dict(sys.modules, modules), self.assertRaises(expected) as caught:
                adapter.chat([{"role": "user", "content": "hi"}], retries=1)
            self.assertEqual(len(calls), 1)
            self.assertNotIn("SECRET", str(caught.exception))

    def test_retry_then_success_and_cap(self) -> None:
        modules, calls, _instances = _fake_gemini_modules(
            [FakeSDKError("quota", status_code=429, headers={"Retry-After": "3"}), _gemini_response("later")]
        )
        adapter = self.make_gemini()
        with mock.patch.dict(sys.modules, modules), mock.patch("llm_adapter.time.sleep") as sleep_mock:
            result = adapter.chat([{"role": "user", "content": "hi"}], retries=3)
        self.assertEqual(result, "later")
        self.assertEqual([call.args[0] for call in sleep_mock.call_args_list], [3.0])
        modules, calls, _instances = _fake_gemini_modules(
            [FakeSDKError("x", status_code=500), FakeSDKError("y", status_code=500)]
        )
        adapter = self.make_gemini(max_retries=2)
        with mock.patch.dict(sys.modules, modules), mock.patch(
            "llm_adapter.time.sleep", lambda *args, **kwargs: None
        ), self.assertRaises(LLMUnavailableError):
            adapter.chat([{"role": "user", "content": "hi"}], retries=5)
        self.assertEqual(len(calls), 2)

    def test_connection_and_timeout_mapping(self) -> None:
        class FakeConnectionProblem(Exception):
            pass

        class FakeTimeoutProblem(Exception):
            pass

        modules, _calls, _instances = _fake_gemini_modules([FakeConnectionProblem("down")])
        adapter = self.make_gemini()
        with mock.patch.dict(sys.modules, modules), self.assertRaises(LLMConnectionError):
            adapter.chat([{"role": "user", "content": "hi"}], retries=1)
        modules, _calls, _instances = _fake_gemini_modules([FakeTimeoutProblem("slow")])
        adapter = self.make_gemini()
        with mock.patch.dict(sys.modules, modules), self.assertRaises(LLMTimeoutError):
            adapter.chat([{"role": "user", "content": "hi"}], retries=1)

    def test_health_probe_false_and_true(self) -> None:
        adapter = self.make_gemini()
        with mock.patch.dict(sys.modules, {"google": None, "google.genai": None}):
            status = adapter.health_check(probe=False)
        self.assertTrue(status.ok)
        self.assertFalse(status.probed)
        modules, _calls, _instances = _fake_gemini_modules([])
        adapter = self.make_gemini()
        with mock.patch.dict(sys.modules, modules):
            status = adapter.health_check(probe=True)
        self.assertTrue(status.ok)
        self.assertTrue(status.probed)

    def test_factory_gemini_and_missing_model(self) -> None:
        cfg = ResearchConfig.from_env(
            {"RESEARCH_LLM_PROVIDER": "gemini", "RESEARCH_LLM_MODEL": "env-gemini"}
        )
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": FAKE_KEY}, clear=True):
            client = create_llm_client(cfg)
        self.assertIsInstance(client, GeminiAdapter)
        self.assertEqual(client.model, "env-gemini")
        cfg = ResearchConfig.from_env({"RESEARCH_LLM_PROVIDER": "gemini"})
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": FAKE_KEY}, clear=True), self.assertRaises(
            LLMConfigurationError
        ):
            create_llm_client(cfg)

    def test_budgeted_client_with_gemini_adapter(self) -> None:
        modules, _calls, _instances = _fake_gemini_modules([_gemini_response("budgeted-gemini")])
        adapter = self.make_gemini()
        state = {"budget": {}}
        budgeted = BudgetedClient(adapter, state, ResearchConfig.from_env({}))
        with mock.patch.dict(sys.modules, modules):
            result = budgeted.chat([{"role": "user", "content": "hi"}], retries=1)
        self.assertEqual(result, "budgeted-gemini")
        self.assertGreater(state["budget"]["tokens_used"], 0)
        self.assertEqual(budgeted.get_model_info().provider, "gemini")
        caps = budgeted.get_capabilities()
        self.assertTrue(caps.usage_reporting)
        self.assertFalse(caps.streaming)


if __name__ == "__main__":
    unittest.main()
