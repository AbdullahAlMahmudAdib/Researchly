# Provider Configuration Guide

This guide documents how to select and configure an LLM provider for Researchly.
All behavior described here is taken from the actual implementation in
`llm_adapter.py` and `research_config.py`.

Five providers are supported through one factory, `create_llm_client()`:

| Provider identifier | Summary |
|---|---|
| `9router` (default) | Existing local 9Router route (your configured model) |
| `openai_compatible` | Any OpenAI Chat Completions-compatible HTTP endpoint |
| `ollama` | Local Ollama native API (no cloud fallback, ever) |
| `anthropic` | Anthropic Messages API via the official SDK (optional) |
| `gemini` | Google Gemini via the official google-genai SDK (optional) |

**No provider silently falls back to another.** Unknown providers, missing
models, missing base URLs, missing keys, and missing SDKs all raise a clear
`LLMConfigurationError`. Credentials are read only from environment variables
(or an explicit programmatic key) and are never stored in the database,
written to files by this project, printed, or included in error messages.

> Validation status: provider behavior is covered by mocked unit tests (180
> tests). Real Anthropic/Google SDK compatibility and live API integration
> are **unverified** — see `Validation status` at the end.

---

## 1. Common settings

Provider selection and shared options (all optional except where noted):

| Variable | Default | Purpose |
|---|---|---|
| `RESEARCH_LLM_PROVIDER` | `9router` | Provider identifier from the table above |
| `RESEARCH_LLM_MODEL` | *(unset)* | Provider-specific model; preferred model setting for non-default providers |
| `RESEARCH_MODEL` | *(9Router code default)* | Model id (honored for every provider if set); set it to a model your provider offers |
| `RESEARCH_LLM_BASE_URL` | *(unset)* | Explicit base URL; required for `openai_compatible`, optional elsewhere (`9router`/`ollama`) |
| `RESEARCH_LLM_TIMEOUT_SECONDS` | `180` | Per-request timeout (adapter-level, clamped 1–3600) |
| `RESEARCH_LLM_MAX_RETRIES` | `3` | Maximum attempts per chat call (adapter-owned retries; 0 = caller value) |
| `RESEARCH_LLM_API_KEY_ENV` | *(unset)* | Override: name of a single env var to read as the API key |
| `RESEARCH_TASK_MODELS` | *(unset)* | Route-level model overrides, e.g. `planner=my-model,claim_verification=other-model` |

Model selection rule for non-default providers: a model must be configured
explicitly (task model, `RESEARCH_LLM_MODEL`, or `RESEARCH_MODEL`). The
factory never invents a default model for `openai_compatible`, `ollama`,
`anthropic`, or `gemini`, and never substitutes the 9Router default model into them.

Retry ownership: the provider adapter is the single retry owner. SDK-internal
retries are disabled where the SDK allows it, and `BudgetedClient` never
retries. Only transient failures (rate limit, 5xx, connection, timeout) are
retried with bounded backoff; authentication, invalid-request, and
model-not-found failures are never retried.

---

## 2. 9router (default, existing behavior unchanged)

- **Model:** set `RESEARCH_MODEL` to a model id offered by your 9Router
  instance (a code default exists for `9router`).
- **Base URL:** `ROUTER_URL` (default `http://127.0.0.1:20128/v1`), overridable
  with `RESEARCH_LLM_BASE_URL`.
- **API key precedence:** `ROUTER_API_KEY` → `NINEROUTER_API_KEY` →
  `9ROUTER_API_KEY` → legacy fallback: active key read read-only from
  `~/.9router/db/data.sqlite`. For portability on other machines, prefer
  setting `ROUTER_API_KEY` in the environment; the database fallback only
  works where that local 9Router installation exists.
- **SDK:** none (stdlib HTTP).
- **Health:** `health_check(probe=False)` is config-only. `probe=True` sends
  one tiny ping chat (max_tokens=1) — it uses the endpoint.
- **Usage:** not reported by this route; the engine estimates tokens from
  text length for budgeting.

Example (defaults — usually nothing to set):

```bash
RESEARCH_LLM_PROVIDER=9router
RESEARCH_MODEL=<your-9router-model-id>
# ROUTER_API_KEY=<your-local-9router-key>   # only if the DB fallback is unavailable
```

---

## 3. openai_compatible

For any service implementing the OpenAI Chat Completions API shape.

- **Model:** required, explicit (see common rule above).
- **Base URL:** **required** via `RESEARCH_LLM_BASE_URL`, including the API
  prefix, e.g. `https://provider.example/v1`. There is no hardcoded vendor URL.
- **API key precedence:** `OPENAI_COMPATIBLE_API_KEY` →
  `OPENAI_API_KEY` → `LLM_API_KEY`. Keys belonging to other providers are
  never read. With `RESEARCH_LLM_API_KEY_ENV` set, only that single env var
  name is read.
- **SDK:** none (stdlib HTTP; no vendor SDK required).
- **Health:** `probe=True` calls `GET {base}/models` with the configured key.
- **Usage:** reported when the endpoint returns usage fields.

Example:

```bash
RESEARCH_LLM_PROVIDER=openai_compatible
RESEARCH_LLM_MODEL=<your-model-id>
RESEARCH_LLM_BASE_URL=https://provider.example/v1
OPENAI_API_KEY=<your-key>
```

---

## 4. ollama (local only)

- **Model:** required and **must already be installed locally**. The
  application never downloads models, never runs `ollama pull` for you, and
  never falls back to a cloud provider. Install/pull models yourself first,
  e.g. `ollama pull llama3.1` (model names are examples only).
- **Base URL precedence:** `RESEARCH_LLM_BASE_URL` → `OLLAMA_BASE_URL` →
  `http://localhost:11434` (default).
- **API key:** none. The adapter sends no Authorization header and reads no
  credential env vars, whatever else is set in your environment.
- **SDK:** none (stdlib HTTP to the native `/api/chat` API).
- **Health:** `probe=True` calls `GET /api/tags` and distinguishes
  connectivity from model availability: server reachable but model missing
  returns `ok=False` with "model not installed locally (pull it manually)".
- **Usage:** from `prompt_eval_count`/`eval_count` when the server returns them.

Example:

```bash
RESEARCH_LLM_PROVIDER=ollama
RESEARCH_LLM_MODEL=<your-installed-model>
OLLAMA_BASE_URL=http://localhost:11434
```

If the server is not running you will get a connection error telling you to
check that the local Ollama server is running — the application will not
silently switch to another provider.

---

## 5. anthropic (optional SDK)

- **Model:** required, explicit (no default Anthropic model is hardcoded).
- **API key:** `ANTHROPIC_API_KEY` only (plus the single-name override
  `RESEARCH_LLM_API_KEY_ENV`). Other providers' keys are never read.
- **Base URL:** fixed by the SDK; `RESEARCH_LLM_BASE_URL` is ignored.
- **SDK:** optional, lazily imported:

```bash
pip install anthropic
```

Selecting any other provider never requires this package. If it is missing,
chat calls raise a configuration error telling you to install it.
- **Health:** `probe=True` performs a minimal model-list call via the SDK.

Example:

```bash
RESEARCH_LLM_PROVIDER=anthropic
RESEARCH_LLM_MODEL=<your-model-id>
ANTHROPIC_API_KEY=<your-key>
```

---

## 6. gemini (optional SDK)

- **Model:** required, explicit (no default Gemini model is hardcoded).
- **API key precedence:** `GEMINI_API_KEY` → `GOOGLE_API_KEY` (same-provider
  alias). Other providers' keys are never read.
- **Base URL:** fixed by the SDK; `RESEARCH_LLM_BASE_URL` is ignored.
- **SDK:** optional, lazily imported, official Google Gen AI SDK:

```bash
pip install google-genai
```

The deprecated `google.generativeai` package is not used. If the SDK is
missing, chat calls raise a configuration error with the install command.
- **Health:** `probe=True` performs a minimal model-list call via the SDK.

Example:

```bash
RESEARCH_LLM_PROVIDER=gemini
RESEARCH_LLM_MODEL=<your-model-id>
GEMINI_API_KEY=<your-key>
```

---

## 7. Capability matrix (actual implementation)

| Capability | 9router | openai_compatible | ollama | anthropic | gemini |
|---|---|---|---|---|---|
| Text generation | Yes | Yes | Yes | Yes | Yes |
| Structured output (prompt + parse) | Yes | Yes | Yes | Yes | Yes |
| Native structured JSON mode | No | No | No | No | No |
| Streaming | No | No | No | No | No |
| Tool/function calling | No | No | No | No | No |
| Usage reporting | No (engine estimates) | When returned | When returned | When returned | When returned |
| Context window metadata | Unknown | Unknown | Unknown | Unknown | Unknown |
| Health check | Yes (tiny ping on probe) | Yes (`GET /models`) | Yes (`GET /api/tags`) | Yes (SDK list) | Yes (SDK list) |

Unsupported operations raise `LLMUnsupportedCapabilityError` explicitly;
nothing here advertises streaming, tools, or native JSON mode.

---

## 8. Health checks

Health checking is programmatic (there is no CLI subcommand for it yet;
the bridge `/health` endpoint reports bridge auth, not provider health):

```python
from llm_adapter import create_llm_client

client = create_llm_client()                 # builds from RESEARCH_* env config
print(client.health_check(probe=False))       # config only — no network, no SDK call
print(client.health_check(probe=True))        # real connectivity check (provider-specific)
print(client.get_capabilities())              # honest capability report
print(client.get_model_info())                # provider + model + adapter (no secrets)
```

- `probe=False` never touches the network. For cloud SDK providers it still
  checks that a key is configured.
- `probe=True` performs the provider-specific minimal call listed in the
  matrix. Failures are sanitized to `ok=False` with a short generic detail
  (authentication failures are distinguished; keys and bodies never appear).

---

## 9. Troubleshooting common configuration errors

| Normalized error | Likely cause | Fix |
|---|---|---|
| `LLMConfigurationError` (model) | No explicit model for a non-default provider | Set `RESEARCH_LLM_MODEL` (or `RESEARCH_MODEL`) |
| `LLMConfigurationError` (base URL) | `openai_compatible` without `RESEARCH_LLM_BASE_URL` | Set it including the `/v1` prefix |
| `LLMConfigurationError` (API key) | Provider key env var unset | Set the exact env var named in the message |
| `LLMConfigurationError` (SDK not installed) | Optional SDK missing | Run the `pip install` command in the message |
| `LLMAuthenticationError` | Wrong/expired key for that provider | Replace that provider's key; keys are isolated per provider |
| `LLMRateLimitError` | Quota/rate limit (retried up to the configured cap) | Wait, reduce concurrency, or raise limits with your provider |
| `LLMTimeoutError` / `LLMConnectionError` | Endpoint unreachable or slow | Check base URL/host; for Ollama check the local server is running |
| `LLMModelUnavailableError` | Model name wrong or (Ollama) not installed locally | Correct the model id; for Ollama pull it manually first |
| `LLMInvalidRequestError` | Request rejected by provider (400) | Check model id and message content |
| `LLMResponseError` | Empty/malformed provider response | Retry once; if persistent, check provider status/model |

Note on tracebacks: formatted error messages from this project are sanitized
(status codes and generic text only), but Python exception chaining can retain
the original SDK/HTTP exception object. Prefer logging the normalized message
(as the bridge and CLI do) over printing full chained tracebacks in shared logs.

---

## 10. Security notes

- Store keys only in environment variables (or your OS secret manager).
  **Never commit a `.env` file or a real API key** to the repository, issues,
  or reports. All examples in this guide use placeholders.
- Never paste real credentials into logs, reports, prompts, or chat sessions.
  Rotate a key immediately if it is ever exposed.
- Keep provider keys separate: each adapter reads only its own env names, so
  a leaked or rotated key affects only its provider.
- `RESEARCH_LLM_API_KEY_ENV` should name the variable, never hold the key itself.
- For 9Router portability, prefer `ROUTER_API_KEY` in the environment over
  the legacy local-database fallback.
- The bridge (`n8n_bridge.py`) additionally supports `RESEARCH_BRIDGE_TOKEN`
  for its own HTTP auth — that is separate from LLM provider credentials and
  is never sent to LLM providers.

---

## 11. Validation status

| Level | Status |
|---|---|
| Static (Ruff) | Verified — clean |
| Mocked unit tests | Verified — 180 tests pass, all provider HTTP/SDK interactions faked |
| Real SDK compatibility | **Unverified** — neither the Anthropic nor google-genai SDK is installed in the development environment, by design; adapters code defensively against documented surfaces |
| Live provider smoke tests | **Unverified** — no live calls made; requires user-approved installs + credentials |
| End-to-end workflow per provider | Partial — historically verified live for the default 9Router route; not yet run live for the other four providers |

Run the mocked suite any time with:

```bash
ruff check .
python3 -m unittest discover -s tests
python3 -m pytest -q tests
```
