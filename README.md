<div align="center">

<img src="assets/banner.svg" alt="Researchly — AI-Powered Autonomous Research Assistant" width="100%">

# Researchly

[![PyPI version](https://img.shields.io/pypi/v/researchly)](https://pypi.org/project/researchly/2.0.1/)
[![Python versions](https://img.shields.io/pypi/pyversions/researchly)](https://pypi.org/project/researchly/2.0.1/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green)](LICENSE)

**AI-Powered Autonomous Research Assistant**

Autonomous research with evidence-level verification, a local MCP server,
and OpenCode / Claude Code integration — install once with `pipx`, configure
in minutes.

</div>

> **Quick start:** `pipx install researchly` → `researchly setup` →
> `researchly ask "your question"` — or register the MCP server with your AI
> harness via `researchly integrate`.

Researchly is an autonomous, evidence-aware research system. It wraps the
existing research engine (local **9Router** — use the model your own
9Router instance offers — and **Playwright MCP**, Python standard library
and local SQLite) in a pip-installable product with a CLI, first-run setup
wizard, provider validation, a local STDIO MCP server, and AI-harness
integration.

Original project `~/ai-research-assistant` is untouched. Legacy engine CLI
flags (`research_agent.py`) and legacy bridge routes remain supported.

## ✨ At a glance

| | |
| --- | --- |
| 🔬 **Research engine** | Planner → bounded search/extract loop → claim verification → adversarial critic → cited report |
| 🔌 **5 providers** | 9Router (default), OpenAI-compatible, Anthropic, Gemini, Ollama — no silent fallback |
| 🤖 **MCP server** | Local STDIO server `Researchly` 2.0.1, 6 tools + resources + prompts |
| 🧩 **Harness integration** | One-command registration for OpenCode and Claude Code CLI |
| 📄 **Exports** | Markdown, PDF, BibTeX, RIS |
| 💾 **Local-first** | SQLite run history + memory, platform config/data dirs, keys never in `config.json` |

## 🧭 Contents

- [✨ At a glance](#-at-a-glance)
- [🏗️ How it works](#-how-it-works)
- [🚀 Install](#-install)
- [💻 Example](#-example)
- [🔁 n8n workflow](#-n8n-workflow)
- [🖥️ CLI commands](#-cli-commands)
- [🛠️ First-run setup wizard](#-first-run-setup-wizard)
- [🔌 Provider configuration and validation](#-provider-configuration-and-validation)
- [🔬 Research experience](#-research-experience)
- [🤖 AI harness integration](#-ai-harness-integration)
- [⚙️ Configuration and data directories](#-configuration-and-data-directories)
- [🛟 Troubleshooting](#-troubleshooting)
- [🔒 Security](#-security)
- [📊 How Researchly compares](#-how-researchly-compares)
- [✅ Supported and unsupported](#-supported-and-unsupported)
- [📄 License](#-license)

## 🏗️ How it works

```mermaid
flowchart TD
    U["You: CLI or AI harness"] --> C["Researchly CLI<br/>setup · ask · doctor · config"]
    C --> P["Planner<br/>subtopics + queries"]
    P --> S["Search & extract<br/>Playwright MCP"]
    S --> V["Claim verification<br/>evidence-level status"]
    V --> R["Critic + report writer"]
    R --> O["Report + exports<br/>Markdown · PDF · BibTeX · RIS"]
    H["OpenCode / Claude Code"] -->|"researchly mcp (STDIO)"| M["MCP server<br/>6 tools · resources · prompts"]
    M --> P
    M --> O
    C -.->|"BYOK provider config"| L["LLM adapters<br/>9router · openai_compatible<br/>anthropic · gemini · ollama"]
    P -.-> L
```

## 🚀 Install

Researchly is published on PyPI as
[`researchly` 2.0.1](https://pypi.org/project/researchly/2.0.1/).

### Recommended: pipx

Researchly is a CLI application, so **pipx is the recommended install
method**. pipx installs it into its own isolated virtual environment (no
conflict with your system Python) and puts `researchly` on your PATH:

```bash
pipx install researchly
researchly --version        # researchly 2.0.1
researchly setup            # first-run configuration wizard
```

The pipx binary lands at `~/.local/bin/researchly`, which is the same path
`researchly integrate` registers with OpenCode and Claude Code, so no
harness configuration change is needed. Optional extras work the same way
(quote them so your shell does not expand the brackets):

```bash
pipx install 'researchly[mcp]'      # official MCP Python SDK (FastMCP transport)
pipx install 'researchly[all]'      # anthropic + gemini + mcp + keyring support
```

Extras available individually: `anthropic`, `gemini`, `mcp`, `secure`, `all`.

### Alternative: venv + pip

```bash
python3 -m venv ~/researchly-env
source ~/researchly-env/bin/activate
pip install researchly
researchly --version
```

### Ubuntu/Debian PEP 668 note

On Ubuntu/Debian, a plain `pip install researchly` against the system Python
fails with `error: externally-managed-environment`. This is Debian's PEP 668
protection for the system interpreter, not a Researchly problem. Use pipx
(recommended, above) or a virtual environment. Avoid passing
`--break-system-packages` for a system-wide install; if you must do a
user-local install, use it together with `--user`:

```bash
pip install --user --break-system-packages researchly
```

From a local checkout, use `pipx install .` or `pip install .` inside a
virtual environment.

## 🖥️ CLI commands

```bash
researchly                 # first-run setup wizard, then interactive research
researchly setup           # configure provider/model and validate the connection
researchly ask "..."       # non-interactive research for scripting
researchly mcp             # start the STDIO MCP server
researchly doctor          # check installation, config, storage and harnesses
researchly doctor --live   # opt-in real provider connectivity test
researchly config show     # sanitized configuration (never prints secrets)
researchly config set provider anthropic
researchly config set model <model>
researchly config set base_url <url>
researchly config set api_key_env MY_API_KEY
researchly config path
researchly integrate --harness opencode|claude|both
```

`--version` prints `researchly 2.0.1`; `python -m researchly` is equivalent to
the console script.

## 💻 Example

Real output from a verified run (trimmed):

```bash
$ researchly doctor
[PASS] Researchly: 2.0.1
[PASS] MCP SDK: official `mcp` SDK installed (FastMCP transport)
[PASS] Run database: ~/.local/share/researchly/research_runs.sqlite (0 run(s))
10 check(s): 8 passed, 2 warning(s), 0 failure(s)

$ researchly ask "What is the Python programming language used for?" --depth quick
# planner → search → evidence extraction → claim verification → critic → report
# exports: Markdown · PDF · BibTeX · RIS
```

## 🔁 n8n workflow

Researchly ships a ready-to-import n8n workflow that drives the full
research pipeline through the local Researchly bridge (`n8n_bridge.py` —
routes in [docs/API.md](docs/API.md)):

```bash
docker run -d --name n8n -p 5678:5678 -v n8n_data:/home/node/.n8n n8nio/n8n:latest
python3 n8n_bridge.py --host 127.0.0.1 --port 8788   # bridge the workflow calls
# then import workflows/ai-research-assistant-advanced-workflow.json in the n8n UI
```

If bridge bearer auth is enabled, also pass `RESEARCH_BRIDGE_URL` /
`RESEARCH_BRIDGE_TOKEN` in the n8n container environment.

**What the workflow does** (34 nodes):

- **Triggers & input** — manual *Execute workflow*, Webhook, or Form trigger
  (Telegram trigger included, disabled by default). Edit the *Research
  Request* node for manual runs, or send dynamic input via webhook/form;
  the request is validated as JSON before anything runs.
- **Plan, with optional approval gate** — `1 · Start (Recall + Plan)` calls
  the bridge. When approval is required, the run pauses on a form
  (*Paused for Approval?* → *Wait for Approval* → *Approval Decision*);
  continuing without approval stops with an explicit error.
- **Bounded research loop** — `2 · Research Step` runs the engine's bounded
  search/extract loop, gated by *Planned Queries?*, *Continue Research
  Loop?* and *Has Sources?*, with StopAndError branches for empty
  queries/sources instead of silently continuing.
- **Verify & critique** — `3 · Verify Claims` checks every claim against
  evidence, then `4 · Final Critique` either loops feedback or proceeds.
- **Write, save & follow-up** — `5 · Write Report` and
  `6 · Save Report & Memory` persist the result through the bridge;
  follow-up questions route to `7 · Answer Follow-up`.
- **Validate & deliver** — the final JSON is validated, optionally delivered
  to a configured webhook, and finished with a summary output (*Done*). A
  companion error workflow (`workflows/ai-research-assistant-error-workflow.json`)
  handles workflow-level errors.

<div align="center">
<img src="assets/n8n-workflow.png" alt="Researchly advanced research workflow (34 nodes) open in a local n8n editor" width="100%">
</div>

*Screenshot: `AI Research Assistant — Advanced Autonomous Workflow` (34 nodes)
open in a local n8n instance via Docker (zoom-to-fit view).*

## 🛠️ First-run setup wizard

`researchly setup` (or running `researchly` without a configuration) shows:

```text
========================================
              RESEARCHLY
========================================
AI-Powered Autonomous Research Assistant

Welcome! Let's configure your research engine.

Select your LLM provider:

1. 9Router
2. OpenAI-compatible API
3. Anthropic
4. Google Gemini
5. Ollama (Local LLM)
```

Providers reflect the implemented adapters in `llm_adapter.py`: `9router`,
`openai_compatible`, `anthropic`, `gemini`, `ollama`.

Setup behaviour:

- API keys use hidden input (`getpass`).
- Keys are never written to `config.json`, logs, or command output.
- Keys can instead be supplied through an environment variable (only the
  variable name is stored).
- Secure storage uses the OS keyring when available (`keyring`). If no keyring
  backend exists, Researchly explains the limitation and asks for explicit
  consent before writing a local `credentials.json` with `0600` permissions.
- Existing credentials are never overwritten without confirmation.
- `q` (or Ctrl+C) cancels without saving.
- Ollama asks only for the endpoint and an already-installed local model; it
  never asks for a cloud key and never downloads models.
- After collecting settings, setup validates immediately:
  `[1/3] Checking credentials`, `[2/3] Checking API connectivity`,
  `[3/3] Testing model response`. Failure shows a sanitized category
  (authentication, network, rate limit, invalid model, missing dependency,
  configuration) and allows retry, changing provider/model, or aborting.
  Configuration is marked validated and saved only after a successful check.
- Existing configuration requires confirmation before reconfiguration.

## 🔌 Provider configuration and validation

- The adapter factory (`create_llm_client` in `llm_adapter.py`) is unchanged;
  unknown providers fail explicitly and no provider silently substitutes another.
- Supported: `9router` (default), `openai_compatible`, `anthropic`, `gemini`,
  `ollama`. See [`docs/PROVIDER_CONFIGURATION.md`](docs/PROVIDER_CONFIGURATION.md)
  for environment variable precedence and SDK requirements.
- `researchly doctor` is offline by default; `researchly doctor --live` performs
  a real provider probe through the existing adapter health checks and a small
  chat request. Unit tests mock the adapter. A live probe against the local
  9Router free route was verified (`connection successful`); paid providers
  were not probed. For the 9Router reasoning model, whose 1-token adapter
  health probe can return empty content, validation falls back to a short
  real chat before reporting a failure.
- Optional SDKs (`anthropic`, `google-genai`, `mcp`) are lazy imports. Missing
  SDKs are reported as `missing_dependency` with an install hint.

## 🔬 Research experience

- Interactive: `researchly` prompts for a research question, runs the existing
  engine (planner, bounded loop, verification, critic, report writer, RunStore,
  SQLite memory), prints the final report, and offers Markdown, PDF, BibTeX and
  RIS exports.
- Non-interactive: `researchly ask "question" [--depth quick|standard|deep]
  [--max-iterations N] [--out DIR] [--format markdown|pdf|bibtex|ris] [--json]
  [--no-memory] [--no-verify]`. Progress goes to stderr; the report goes to
  stdout (or JSON with `--json`).
- Reports and exports are written to the Researchly data directory unless
  `--out` is given. Bridge routes and `research_agent.py` are unchanged.

## 🤖 AI harness integration

```bash
researchly integrate --harness opencode --yes   # or claude / both
researchly integrate --dry-run --harness both
```

- Only harnesses actually detected on `PATH` are offered.
- Registration is idempotent; rerunning does not create duplicates.
- Existing settings are preserved; OpenCode config writes are atomic and back up
  the previous file first.
- The registered command uses the installed `researchly` executable when
  available, otherwise `python -m researchly mcp` with the active interpreter.
- Environment passed to the server contains only non-secret data-directory
  variables.

### OpenCode

- Verified config schema (Phase 6/7): `mcp.servers.<name>` with
  `{ "type": "local", "command": [...], "environment": {...} }` inside
  `~/.config/opencode/opencode.json` (global) or project `opencode.json`.
- Registration preserves providers, models, agents, and all other MCP servers.
- Verified on this machine: OpenCode v2.6.5 detection; registration tested
  against temporary config files (preservation, idempotency, force update,
  backup, invalid JSON). Live registration into the existing OpenCode config was
  **not** performed in this phase (the existing config was preserved).
- OpenCode v2.6.5 connection and actual tool invocation over our STDIO server
  were verified in Phase 7 (`opencode run`, 6 tools discovered and invoked).

### Claude Code CLI

- Uses the official commands: `claude mcp add <name> -s user|project|local
  -e KEY=VALUE -- <command> <args...>`, verified via `claude mcp get <name>`.
- Verified on this machine: Claude Code CLI 2.1.195 detection; add/get/
  idempotency/force-replace tested with a fake `claude` executable. Live
  registration into the user's Claude configuration was **not** performed in
  this phase.

### Harness model reuse / delegation

MCP provides no standard mechanism for a server to use the calling harness's
current model, model list, or credentials. Researchly therefore keeps its own
BYOK provider configuration. `researchly doctor` may display a detected harness
model for information only; it never claims the MCP server can call it and never
reuses harness credentials without a configured, supported mechanism. The MCP
server remains independent and works with any ordinary MCP client.

## ⚙️ Configuration and data directories

Platform-appropriate defaults (Linux shown; macOS/Windows use the standard
application directories):

| Purpose | Linux default |
| --- | --- |
| Config | `~/.config/researchly/config.json` |
| Credentials (only if consented and no keyring) | `~/.config/researchly/credentials.json` (`0600`) |
| Data | `~/.local/share/researchly/` |
| SQLite run database | `~/.local/share/researchly/research_runs.sqlite` |
| SQLite memory | `~/.local/share/researchly/research_memory.sqlite` |
| Reports/exports | `~/.local/share/researchly/reports/` |
| Cache | `~/.local/share/researchly/cache/` |

Overrides: `RESEARCHLY_CONFIG_DIR`, `RESEARCHLY_DATA_DIR`, or `RESEARCHLY_HOME`
(config under `<home>/config`, data under `<home>/data`). Existing engine
variables `RESEARCH_RUN_DB`, `RESEARCH_REPORTS_DIR`, `RESEARCH_CACHE_DIR`, and
`RESEARCH_MEMORY_DB` still take precedence. Nothing is stored inside the
installed package directory, and existing databases are used in place. To keep
using an existing checkout's `data/research_runs.sqlite` and memory database,
point `RESEARCH_RUN_DB` / `RESEARCH_MEMORY_DB` (or `RESEARCHLY_DATA_DIR`) at the
existing data location; Researchly does not migrate or delete existing data.

## 🛟 Troubleshooting

- **No configuration found:** run `researchly setup`, or
  `researchly config set provider ...` / `config set model ...`.
- **Authentication error:** check the provider key/environment variable; rerun
  `researchly setup` or `researchly doctor --live`.
- **Network/timeout:** verify connectivity/base URL; Ollama must be running
  locally (`ollama serve`).
- **Rate limit:** the free 9Router route can hit HTTP 429; wait or use another
  configured provider. No silent provider switch occurs.
- **Invalid model / missing local model:** set a valid model; for Ollama pull it
  manually (`ollama pull <model>`). Researchly never downloads models.
- **Missing SDK:** install the matching extra (`pip install
  'researchly[anthropic]'`, `'researchly[gemini]'`, or `'researchly[mcp]'`).
- **Keyring unavailable:** use an environment variable, or consent to the
  `0600` local credentials file.
- **Harness not found:** ensure `opencode`/`claude` is on `PATH`; registration
  can also be done manually with `researchly mcp`.
- **OpenCode does not list the server in `opencode mcp list`:** v2.6.5 CLI
  listing has shown a quirk; the core client connected when the entry existed
  in `mcp.servers` (verified Phase 7).

## 🔒 Security

- API keys are never written to `config.json`, logged, or printed.
- Validation and doctor messages redact key-like tokens and bearer headers.
- Credential storage prefers the OS keyring; local file storage requires
  explicit consent and uses owner-only permissions.
- Harness registrations pass only non-secret data-directory environment
  variables; existing harness configuration is backed up before editing.

## 📊 How Researchly compares

Researchly focuses on **verifiable, local-first research**: per-claim
verification verdicts, an MCP server other tools can call, and SQLite
history you own. Against general deep-research agents, its strengths are
evidence traceability and harness interoperability — not raw report
length, which depends on the model you configure.

| Dimension | Researchly | STORM | GPT Researcher | Open Deep Research |
| --- | --- | --- | --- | --- |
| Claim-level verification | ✓ per-claim status + critic | — citations only | — context filtering | — |
| Evidence traceability | ✓ | ✓ | ✓ | ✓ |
| Multi-step orchestration | ✓ | ✓ | ✓ recursive deep mode | ✓ |
| Provider flexibility | ✓ 5 adapters, BYOK | ✓ via LiteLLM | ✓ many providers | ✓ many providers |
| MCP | ✓ is an MCP server (6 tools) | — | ◐ MCP client + separate server | ◐ MCP client |
| History / reproducibility | ✓ SQLite run store | ◐ output files | ◐ memory + tracing | ◐ LangSmith |
| Exports | ✓ MD/PDF/BibTeX/RIS | ◐ article text | ✓ PDF/Word/MD | ◐ report text |
| Local-first | ✓ | ✓ | ◐ self-host + APIs | ◐ self-host app |

Feature presence from public documentation (accessed 2026-12-21); sources
and full methodology in [docs/BENCHMARK.md](docs/BENCHMARK.md). Verified
internal benchmark (offline scripted model, 12 questions / 60 claims):
exact claim-status accuracy **60/60 (100%)** vs **24/60 (40%)**
pre-upgrade baseline, unsafe accepts **0** vs 24 — reproduce with
`python3 benchmarks/run_benchmark.py`. That measures verification logic
under controlled conditions, not live LLM quality, and is not a ranking
against the projects above.

## ✅ Supported and unsupported

Supported: pip/venv install, `researchly setup/ask/mcp/doctor/config/integrate`,
the providers listed above, Markdown/PDF/BibTeX/RIS exports, local SQLite
persistence, and OpenCode / Claude Code CLI MCP registration.

Not supported / unverified: automatic use of a host harness's model or
credentials; universal compatibility with every MCP client or harness; live
registration into the user's existing OpenCode/Claude configs in this phase;
live paid-provider validation; Windows/macOS execution (paths implemented, not
run here).

## Verification status (Phase 7/8)

- **Built-in stdio JSON-RPC transport: verified** with OpenCode v2.6.5 and
  direct stdio probes (protocol negotiation, malformed JSON, notifications,
  Unicode, disconnect/reconnect, concurrent read-only calls).
- **FastMCP via official `mcp` SDK 2.4.0: verified** in an isolated venv using
  the official `mcp` client (tools/schemas, resources, templates, prompts, tool
  invocation, `isError` handling). System Python still lacks `mcp`, so the
  stdio fallback is the active transport here.
- **OpenCode connection and tool invocation: verified** with `opencode run`
  (`get_provider_capabilities`, `list_research_runs`, invalid-ID errors,
  `start_research`).
- **Live research through MCP: verified** (run persisted in SQLite; report and
  Markdown export retrievable). Quality is provider-dependent: the free 9router
  model returned 0 Verified / 8 Partially Verified claims with 2 sources on the
  last run, and HTTP 429 quota limits can force deterministic fallbacks.
- **Live provider validation: verified** against the local 9Router free route
  (`researchly doctor --live` reported `connection successful`); a later attempt
  hit the route's free-usage HTTP 429 limit, which is now classified as
  `rate_limit`. Paid providers were not probed live.
- **Packaging: verified** by building sdist + wheel (0 warnings), installing the
  wheel into a clean venv (`researchly 2.0.0`), installing the sdist, and running
  the installed console script, `doctor`, and MCP stdio handshake. OpenCode
  project-scope config resolution and an `opencode run` tool call against the
  installed `researchly mcp` were also verified using temporary configs.
- **Phase 8 tests:** 309 automated tests pass; packaging metadata, setup wizard,
  config/credential safety, validation error categories, CLI, doctor, and
  harness integration (isolated/mocked) are covered. Not universal: only
  OpenCode v2.6.5 and the official Python SDK client were tested; other MCP
  hosts remain unverified.

## What changed

- **Structured research plan** (`research_planner.py`): subtopics, 2–5 queries,
  evidence requirements, current-information flag, gap queries, repeated-query
  detection, coverage map, deterministic fallback.
- **Bounded research loop** (`advanced_research.py`): search → source ranking →
  extraction → validated evidence → coverage critic → gap re-research.
  - max 3 iterations default (clamped 1–5), configurable via env/request/depth;
  - depth presets: `quick` (1 iteration, 2 sources), `standard` (3, 4),
    `deep` (5, 6);
  - hard stops on cap, source budget, repeated queries, no new candidates/pages,
    critic sufficient, **diminishing returns** (low-yield rounds),
    **wall-clock / token / cost budget**, and no infinite loops.
- **Source evaluation** (`source_evaluation.py`): authority/recency/relevance/
  evidence-quality heuristics, canonical URL + content-signature dedupe,
  domain-diverse ranking, plus lexical-embedding near-duplicate filtering.
- **Validated evidence** (`evidence_extraction.py`, `prompt_safety.py`):
  untrusted-content wrappers, prompt-injection marker neutralisation, exact-passage
  validation, deterministic fallback.
- **Claim-level verification** (`claim_verification.py`) with five statuses:
  `Verified`, `Partially Verified`, `Conflicting Evidence`, `Unsupported`,
  `Outdated`; plus `label`, transparent heuristic `confidence` (0–1, not
  calibrated), `rationale`, `source_credibility`, `last_verified`, weakest-claim
  listing. Enforces exact quotes in extracted text, independent corroboration,
  validated contradictions, and recency.
- **Adversarial critique loop** (`research_critic.py`):
  coverage critic (gap queries) + post-verification adversarial critic with
  structured gaps, optional bounded follow-up research rounds, and deterministic
  exact-rule fallback. Records critique rounds and weakest claims.
- **Academic sources** (`academic_sources.py`): OpenAlex, Crossref, arXiv,
  Semantic Scholar and optional Unpaywall/PyPI-style connectors with cache,
  bounded concurrency, dedupe and citation expansion; abstract-based pages avoid
  paywall fetching.
- **Report + exports** (`report_writer.py`, `exporters.py`): 11-section
  claim-level report with confidence column and citation styles
  (APA/IEEE/BibTeX), output language/audience; Markdown, PDF (headless Chrome
  with minimal PDF fallback), BibTeX and RIS exports.
- **Additive SQLite memory** (`memory.py`): plans, search history, source
  metadata, evidence, claims, iterations, follow-ups, `run_id` idempotency;
  existing `research` rows preserved.
- **Run observability** (`run_store.py`): persistent run state + per-step trace
  (duration, token estimate, cost) in `data/research_runs.sqlite`, queryable by
  `run_id` through the bridge.
- **Bridge upgrades** (`n8n_bridge.py`): optional `RESEARCH_BRIDGE_TOKEN` bearer
  auth, `run_id` persistence, `GET /api/advanced/run/{run_id}[/state]`, optional
  human-approval gate (`POST /api/advanced/approve`), and legacy routes kept.
- **Upgraded n8n workflows** (`workflows/build_advanced_workflow.py`):
  - main workflow: 27 nodes, inactive; manual + Webhook + Form triggers, optional
    disabled Telegram trigger; bounded loop; adversarial critique feedback edge;
    approval gate; StopAndError error branches; retries/timeouts; optional
    webhook delivery switch; JSON validation; follow-up routing; env-based URLs
    and optional Authorization header.
  - separate Error Workflow (Error Trigger → formatter) linked via
    `settings.errorWorkflow`.

## Model and constraints

- Default provider: 9Router via your local 9Router endpoint. Set any model
  id your 9Router instance offers with `RESEARCH_MODEL` or
  `researchly config set model <model>`; no specific model is recommended
  here. The default route needs no paid API key. Other providers use your
  own env credentials and lazily imported optional SDKs (see the provider
  guide below).
- API key lookup checks env vars, then reads active key from
  `~/.9router/db/data.sqlite` in read-only mode; secrets are never printed.
- Memory is context-only, never evidence or a citation source.
- No LangGraph dependency; the state machine is explicit, JSON-serialisable, and
  inspectable.
- Optional providers — `openai_compatible`, `ollama` (local, no downloads,
  no cloud fallback), `anthropic`, `gemini` — are selected with
  `RESEARCH_LLM_PROVIDER` and configured per
  [`docs/PROVIDER_CONFIGURATION.md`](docs/PROVIDER_CONFIGURATION.md): required
  model/base-URL/key env vars and precedence, optional lazy SDKs
  (`pip install anthropic` / `pip install google-genai`), health checks,
  capability matrix, and troubleshooting. The 9Router default above is
  unchanged, and no provider ever silently falls back to another.

## Run

```bash
git clone https://github.com/AbdullahAlMahmudAdib/Researchly.git
cd Researchly
python3 research_agent.py --topic "Model Context Protocol (MCP) overview"
python3 research_agent.py --topic "Topic" --follow-up "Question?" --max-iterations 2
python3 research_agent.py --help
```

Bridge (local / n8n):

```bash
python3 n8n_bridge.py --host 127.0.0.1 --port 8788
# verified environment setup:
python3 n8n_bridge.py --host <host-lan-ip> --port 8788 --allow-cidr 172.17.0.0/16
```

## MCP server (engine surface)

Run the local MCP server over stdio (stdout is protocol-only; diagnostics go to
stderr):

```bash
researchly mcp          # installed console script (recommended)
python3 mcp_server.py   # direct from a checkout
```

The MCP server display name is **Researchly** (`serverInfo.name`). When the
official `mcp` SDK is installed via `researchly[mcp]`, the FastMCP transport is
used; otherwise the built-in stdio JSON-RPC transport serves the same surface.
Both were verified (see "Verification status (Phase 7/8)" above).

Generic MCP client configuration:

```json
{
  "mcpServers": {
    "researchly": {
      "command": "researchly",
      "args": ["mcp"],
      "env": {
        "RESEARCHLY_DATA_DIR": "/home/you/.local/share/researchly"
      }
    }
  }
}
```

Tools: `start_research`, `get_research_status`, `get_research_report`,
`list_research_runs`, `export_research_report` (markdown/pdf/bibtex/ris),
`get_provider_capabilities`. Resources: `research://runs`,
`research://runs/{run_id}`, `research://runs/{run_id}/report`,
`research://configuration/status`. Prompts: `deep_research`,
`academic_literature_review`, `fact_check`. Provider selection, credentials,
capabilities and troubleshooting: see
[docs/PROVIDER_CONFIGURATION.md](docs/PROVIDER_CONFIGURATION.md).

Tests, benchmarks and golden evaluation:

```bash
python3 -m unittest discover -s tests -v   # 309 tests passed
ruff check .                               # All checks passed
python3 benchmarks/run_benchmark.py        # 12 questions / 60 claims
python3 benchmarks/run_evaluation.py --mode all  # 18-question golden set + live runs
```

## 📄 License

MIT License — see [LICENSE](LICENSE). Researchly itself is MIT-licensed.
Optional third-party dependencies (for example the `anthropic`,
`google-genai`, `mcp`, and `keyring` packages) remain under their own
licenses and are not relicensed by this project.

## Documentation

| Document | Contents |
| --- | --- |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | Component map, state machine, status rules, diagrams |
| [`docs/DATABASE_SCHEMA.md`](docs/DATABASE_SCHEMA.md) | All SQLite tables, relationships, additive migration |
| [`docs/API.md`](docs/API.md) | CLI flags, bridge routes, request/response contract, n8n nodes |
| [`docs/BRIDGE_CONTRACT.md`](docs/BRIDGE_CONTRACT.md) | Detailed request/response schemas and error contract |
| [`docs/RUNNING.md`](docs/RUNNING.md) | Environment variables, setup, running, tests |
| [`docs/MIGRATION_TEST_PLAN.md`](docs/MIGRATION_TEST_PLAN.md) | Migration steps, test plan and rollback |
| [`docs/PHASE_REPORT.md`](docs/PHASE_REPORT.md) | Phase summaries, changes, what to test |
| [`docs/BACKLOG.md`](docs/BACKLOG.md) | Prioritized unimplemented items |
| [`docs/KNOWN_LIMITATIONS.md`](docs/KNOWN_LIMITATIONS.md) | Honest limits and unverified areas |
| [`docs/TEST_AND_BENCHMARK_RESULTS.md`](docs/TEST_AND_BENCHMARK_RESULTS.md) | Commands and actual results |
| [`docs/EXISTING_PROJECT_AUDIT.md`](docs/EXISTING_PROJECT_AUDIT.md) | Audit of original project and capability map |
| [`docs/GITHUB_REFERENCE_ANALYSIS.md`](docs/GITHUB_REFERENCE_ANALYSIS.md) | Analysis of 8 reference repositories |

## Result summary

- Tests: **309/309 passing**, `ruff`: clean, `py_compile`: OK. Includes Phase 8
  packaging, setup-wizard, config/credential safety, validation, CLI, doctor and
  harness-integration (isolated/mocked) tests.
- Offline verification benchmark (12 questions, 60 claims, scripted adversarial
  model): upgraded **60/60 (100%)** vs baseline **24/60 (40%)** exact status
  accuracy; unsafe acceptance **0/36** vs **24/36**.
- Golden evaluation synthetic (18 questions, 90 claims): baseline exact 36/90
  (40%), upgraded **90/90 (100%)**; unsafe acceptance baseline 36/54 (66.7%),
  upgraded **0/54**; contradictions detected 18/18; citation precision 100%;
  coverage 94.45%. Scripted model output isolates validator rules, not live LLM
  accuracy.
- Live runs scored from the RunStore (2 real quick-depth runs): mean keyword
  recall 1.0, mean citation precision 1.0, total 33,488 estimated tokens,
  total traced latency 210.5s. Both runs produced reports with 0 validation
  issues, Markdown/PDF/BibTeX/RIS exports, and completed RunStore records.
- n8n: main workflow validated (27 nodes, 36 connections, 0 errors/warnings) and
  imported/updated **inactive** (`pYUsVhJxS5ztuXom`, `active=false`); error
  workflow imported inactive (`48NFx4NRoB2DDGkm`) and linked. Not activated and
  not executed from inside n8n because the container environment was not changed
  without approval.
