"""Phase 2 universal LLM adapter tests."""
from __future__ import annotations

import json
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from advanced_research import BudgetedClient, ensure_budgeted_client
from agent_core import DeepSeekClient
from llm_adapter import (
    DeepSeekRouterAdapter,
    LLMConfigurationError,
    LLMResponseError,
    LLMUnsupportedCapabilityError,
    create_llm_client,
)
from research_config import FREE_MODEL, ResearchConfig


class ChatOnlyFake:
    model = "fake-model"

    def __init__(self, text="hello"):
        self.text = text
        self.calls = 0
        self.kwargs_history = []

    def chat(self, messages, **kwargs):
        self.calls += 1
        self.kwargs_history.append(dict(kwargs))
        return self.text


class FailingFake:
    model = "fake-model"

    def __init__(self):
        self.calls = 0

    def chat(self, messages, **kwargs):
        self.calls += 1
        raise RuntimeError("boom")


class FakeHTTPResponse:
    def __init__(self, body):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _ok_body():
    return json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode("utf-8")


class FactoryTests(unittest.TestCase):
    def test_factory_default_is_deepseek_adapter(self) -> None:
        client = create_llm_client(ResearchConfig.from_env({}))
        self.assertIsInstance(client, DeepSeekRouterAdapter)
        self.assertEqual(client.model, FREE_MODEL)
        self.assertEqual(client.timeout_seconds, 180)
        self.assertEqual(client.max_retries, 3)

    def test_unknown_provider_fails_explicitly_without_echoing_secret(self) -> None:
        cfg = ResearchConfig.from_env(
            {
                "RESEARCH_LLM_PROVIDER": "evil-secret-value",
                "ROUTER_API_KEY": "sk-fake-test-key",
            }
        )
        with self.assertRaises(LLMConfigurationError) as caught:
            create_llm_client(cfg)
        message = str(caught.exception)
        self.assertNotIn("evil-secret-value", message)
        self.assertNotIn("sk-fake-test-key", message)
        self.assertIn("only '9router', 'openai_compatible', 'ollama', 'anthropic' and 'gemini' are implemented", message)

    def test_task_model_selection(self) -> None:
        cfg = ResearchConfig.from_env(
            {
                "RESEARCH_TASK_MODELS": "planner=custom-model,claim_verification=verify-model",
            }
        )
        self.assertEqual(create_llm_client(cfg, task="planner").model, "custom-model")
        self.assertEqual(create_llm_client(cfg, task="claim_verification").model, "verify-model")
        self.assertEqual(create_llm_client(cfg).model, FREE_MODEL)


class CapabilityAndHealthTests(unittest.TestCase):
    def test_deepseek_capabilities_are_explicit(self) -> None:
        caps = DeepSeekRouterAdapter().get_capabilities()
        self.assertEqual(caps.provider, "9router")
        self.assertEqual(caps.adapter, "deepseek-router")
        self.assertTrue(caps.text_generation)
        self.assertTrue(caps.structured_json)
        self.assertFalse(caps.native_structured_json)
        self.assertFalse(caps.streaming)
        self.assertFalse(caps.tool_calling)
        self.assertFalse(caps.usage_reporting)
        self.assertIsNone(caps.context_window)

    def test_health_without_probe_makes_no_network_call(self) -> None:
        adapter = DeepSeekRouterAdapter()

        def forbidden_chat(*args, **kwargs):
            raise AssertionError("health_check(probe=False) must not call chat")

        adapter._inner.chat = forbidden_chat
        with mock.patch("agent_core.urllib.request.urlopen", side_effect=AssertionError("network used")):
            status = adapter.health_check(probe=False)
        self.assertTrue(status.ok)
        self.assertFalse(status.probed)
        self.assertNotIn("sk-", status.detail)

    def test_health_probe_success_and_sanitized_failure(self) -> None:
        adapter = DeepSeekRouterAdapter()
        adapter._inner.chat = lambda *args, **kwargs: "pong"
        ok = adapter.health_check(probe=True)
        self.assertTrue(ok.ok)
        self.assertTrue(ok.probed)

        def failing_chat(*args, **kwargs):
            raise RuntimeError("HTTP 401 sk-fake-test-key")

        adapter._inner.chat = failing_chat
        bad = adapter.health_check(probe=True)
        self.assertFalse(bad.ok)
        self.assertTrue(bad.probed)
        self.assertEqual(bad.detail, "probe failed")
        self.assertNotIn("sk-fake-test-key", bad.detail)
        self.assertNotIn("sk-fake-test-key", repr(bad))

    def test_stream_and_tool_call_are_unsupported_not_silent(self) -> None:
        adapter = DeepSeekRouterAdapter()
        with self.assertRaises(LLMUnsupportedCapabilityError):
            adapter.stream([{"role": "user", "content": "hi"}])
        with self.assertRaises(LLMUnsupportedCapabilityError):
            adapter.tool_call([{"role": "user", "content": "hi"}], [])

    def test_generate_structured_parse_and_schema(self) -> None:
        adapter = DeepSeekRouterAdapter()
        adapter._inner.chat = lambda *args, **kwargs: '{"a": 1}'
        self.assertEqual(adapter.generate_structured([{"role": "user", "content": "x"}]), {"a": 1})
        with self.assertRaises(LLMResponseError):
            adapter.generate_structured(
                [{"role": "user", "content": "x"}],
                schema={"type": "object", "required": ["missing"]},
            )
        adapter._inner.chat = lambda *args, **kwargs: "not json"
        with self.assertRaises(LLMResponseError):
            adapter.generate_structured([{"role": "user", "content": "x"}])


class RetryOwnershipTests(unittest.TestCase):
    def test_adapter_caps_caller_retries_at_configured_maximum(self) -> None:
        adapter = DeepSeekRouterAdapter(max_retries=1)
        fake = ChatOnlyFake("ok")
        adapter._inner = fake
        result = adapter.chat([{"role": "user", "content": "hi"}], retries=3)
        self.assertEqual(result, "ok")
        self.assertEqual(fake.calls, 1)
        self.assertEqual(fake.kwargs_history[0]["retries"], 1)

    def test_budgeted_client_never_retries_inner_chat(self) -> None:
        fake = FailingFake()
        budgeted = BudgetedClient(fake, {"budget": {}}, ResearchConfig.from_env({}))
        with self.assertRaises(RuntimeError):
            budgeted.chat([{"role": "user", "content": "hi"}], retries=3)
        self.assertEqual(fake.calls, 1)

    def test_deepseek_client_transport_retry_count_preserved(self) -> None:
        calls = {"count": 0}

        def failing_urlopen(request, timeout=None):
            calls["count"] += 1
            raise urllib.error.URLError("down")

        client = DeepSeekClient(timeout_seconds=5)
        with mock.patch.dict("os.environ", {"ROUTER_API_KEY": "sk-fake-test-key"}), mock.patch(
            "agent_core.urllib.request.urlopen", side_effect=failing_urlopen
        ), mock.patch("agent_core.time.sleep", lambda *args, **kwargs: None), self.assertRaises(
            RuntimeError
        ):
            client.chat([{"role": "user", "content": "hi"}], retries=2)
        self.assertEqual(calls["count"], 2)


class TimeoutTests(unittest.TestCase):
    def test_deepseek_default_and_custom_timeout(self) -> None:
        seen = []

        def fake_urlopen(request, timeout=None):
            seen.append(timeout)
            return FakeHTTPResponse(_ok_body())

        with mock.patch.dict("os.environ", {"ROUTER_API_KEY": "sk-fake-test-key"}), mock.patch(
            "agent_core.urllib.request.urlopen", side_effect=fake_urlopen
        ):
            self.assertEqual(DeepSeekClient().chat([{"role": "user", "content": "hi"}]), "ok")
            self.assertEqual(
                DeepSeekClient(timeout_seconds=7).chat([{"role": "user", "content": "hi"}]),
                "ok",
            )
        self.assertEqual(seen, [180, 7])

    def test_invalid_timeout_falls_back_to_180(self) -> None:
        self.assertEqual(DeepSeekClient(timeout_seconds=0).timeout_seconds, 180)
        self.assertEqual(DeepSeekClient(timeout_seconds="bad").timeout_seconds, 180)


class ConfigAndBridgeTests(unittest.TestCase):
    def test_config_defaults_and_env_overrides(self) -> None:
        cfg = ResearchConfig.from_env({})
        self.assertEqual(cfg.provider, "9router")
        self.assertEqual(cfg.llm_timeout_seconds, 180)
        self.assertEqual(cfg.llm_max_retries, 3)
        self.assertEqual(cfg.execution_mode, "engine")
        self.assertEqual(cfg.task_models, ())
        self.assertEqual(cfg.model, FREE_MODEL)

        custom = ResearchConfig.from_env(
            {
                "RESEARCH_LLM_TIMEOUT_SECONDS": "abc",
                "RESEARCH_LLM_MAX_RETRIES": "1",
                "RESEARCH_EXECUTION_MODE": "bogus",
                "RESEARCH_TASK_MODELS": "Planner=plan-model,broken,critique=critic-model",
            }
        )
        self.assertEqual(custom.llm_timeout_seconds, 180)
        self.assertEqual(custom.llm_max_retries, 1)
        self.assertEqual(custom.execution_mode, "engine")
        self.assertEqual(custom.task_models, (("planner", "plan-model"), ("critique", "critic-model")))

    def test_with_depth_preserves_provider_settings(self) -> None:
        cfg = ResearchConfig.from_env(
            {
                "RESEARCH_LLM_TIMEOUT_SECONDS": "42",
                "RESEARCH_TASK_MODELS": "planner=plan-model",
            }
        )
        quick = cfg.with_depth("quick")
        self.assertEqual(quick.provider, "9router")
        self.assertEqual(quick.llm_timeout_seconds, 42)
        self.assertEqual(quick.task_models, (("planner", "plan-model"),))
        self.assertEqual(quick.max_iterations, 1)

    def test_bridge_llm_helper_preserves_model_and_task_selection(self) -> None:
        from n8n_bridge import _llm_client

        cfg = ResearchConfig.from_env(
            {
                "RESEARCH_MODEL": "bridge-model",
                "RESEARCH_TASK_MODELS": "planner=plan-model",
            }
        )
        self.assertEqual(_llm_client(cfg).model, "bridge-model")
        self.assertEqual(_llm_client(cfg, task="planner").model, "plan-model")


class BudgetedCompatibilityTests(unittest.TestCase):
    def test_chat_only_fake_still_works_and_generates(self) -> None:
        fake = ChatOnlyFake('{"a": 1}')
        state = {"budget": {}}
        cfg = ResearchConfig.from_env({})
        budgeted = BudgetedClient(fake, state, cfg)
        response = budgeted.generate([{"role": "user", "content": "hi"}])
        self.assertEqual(response.text, '{"a": 1}')
        self.assertEqual(response.model, "fake-model")
        self.assertEqual(budgeted.generate_structured([{"role": "user", "content": "hi"}]), {"a": 1})
        self.assertGreater(state["budget"]["tokens_used"], 0)
        self.assertEqual(budgeted.get_model_info().model, "fake-model")
        self.assertEqual(budgeted.get_capabilities().provider, "9router")
        self.assertTrue(budgeted.health_check(probe=False).ok)

    def test_ensure_budgeted_client_creates_adapter_once(self) -> None:
        state = {"budget": {}}
        cfg = ResearchConfig.from_env({})
        wrapped = ensure_budgeted_client(None, state, cfg)
        self.assertIsInstance(wrapped, BudgetedClient)
        self.assertIsInstance(wrapped.inner, DeepSeekRouterAdapter)
        self.assertIs(ensure_budgeted_client(wrapped, state, cfg), wrapped)


class EngineSeparationTests(unittest.TestCase):
    def test_agent_core_helpers_accept_interface_client(self) -> None:
        from agent_core import answer_follow_up, make_search_plan

        plan_fake = ChatOnlyFake('{"queries": ["q one", "q two"]}')
        self.assertEqual(make_search_plan(plan_fake, "Topic"), ["q one", "q two"])
        answer_fake = ChatOnlyFake("the answer")
        result = answer_follow_up(answer_fake, "Topic", "report", "question?")
        self.assertEqual(result, "the answer")

    def test_planner_accepts_adapter_not_deepseek_instance(self) -> None:
        from research_planner import make_research_plan

        adapter = DeepSeekRouterAdapter()
        adapter._inner = ChatOnlyFake(
            '{"subtopics": ["S"], "subquestions": ["Q?"], '
            '"queries": ["query one"], "evidence_requirements": [], '
            '"needs_current_information": false}'
        )
        self.assertNotIsInstance(adapter, DeepSeekClient)
        plan = make_research_plan(adapter, "Topic")
        self.assertEqual(plan["queries"], ["query one"])

    def test_verification_accepts_interface_client(self) -> None:
        from verification import verify_findings

        adapter = DeepSeekRouterAdapter()
        adapter._inner = ChatOnlyFake(
            '{"findings": [{"index": 1, "status": "supported", '
            '"evidence": "exact supporting quote here", "source": 1, "note": "ok"}]}'
        )
        pages = [
            {
                "title": "Source",
                "url": "https://example.com/a",
                "text": "exact supporting quote here is present",
            }
        ]
        results = verify_findings(adapter, ["A supported finding"], pages)
        self.assertEqual(results[0]["status"], "supported")


if __name__ == "__main__":
    unittest.main()
