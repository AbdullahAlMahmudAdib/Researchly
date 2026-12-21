# Running and Configuration

## Prerequisites

- Local 9Router reachable at `ROUTER_URL` (default `http://127.0.0.1:20128/v1`).
- Free model available: default `oc/deepseek-v4.1-flash-free`.
- Node/npx so Playwright MCP can start:
  `npx -y @playwright/mcp@0.0.84 --headless --isolated`.
- Python 3.11+ standard library only (no pip packages required).

## Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `ROUTER_URL` | `http://127.0.0.1:20128/v1` | 9Router OpenAI-compatible base URL |
| `RESEARCH_MODEL` | `oc/deepseek-v4.1-flash-free` | Model id (only configured model is used) |
| `ROUTER_API_KEY` / `NINEROUTER_API_KEY` / `9ROUTER_API_KEY` | read from active key in `~/.9router/db/data.sqlite` | API key, never printed or logged |
| `ROUTER_DB_PATH` | `~/.9router/db/data.sqlite` | 9Router DB for read-only key lookup |
| `RESEARCH_MAX_ITERATIONS` | `3` | Loop cap, clamped 1–5 |
| `RESEARCH_MAX_QUERIES` | `5` | Max planned/gap queries per step, 1–8 |
| `RESEARCH_MAX_CANDIDATES` | `24` | Search candidate cap |
| `RESEARCH_MIN_SOURCES` | `2` | Min pages per adaptive budget |
| `RESEARCH_MAX_SOURCES` | `4` | Max total extracted pages |
| `RESEARCH_MAX_EVIDENCE_PER_PAGE` | `5` | Cap per page |
| `RESEARCH_MAX_CLAIMS` | `18` | Cap on verification claims |
| `RESEARCH_OUTDATED_AFTER_DAYS` | `730` | Recency threshold for `Outdated` |
| `RESEARCH_REQUIRE_CORROBORATION` | `true` | Require ≥2 independent source groups for `Verified` |
| `RESEARCH_CACHE_TTL_HOURS` | `72` | Search/page cache TTL |
| `RESEARCH_CACHE_DIR` | `.cache/research` | File cache directory |
| `RESEARCH_MEMORY_DB` | `data/research_memory.sqlite` | SQLite memory DB |
| `RESEARCH_REPORTS_DIR` | `reports` | Report/export output dir |
| `RESEARCH_MAX_CRITIQUE_ROUNDS` | `2` | Adversarial critique rounds with follow-up (0–5) |
| `RESEARCH_MAX_TOTAL_TOKENS` | `120000` | Per-run estimated token budget |
| `RESEARCH_MAX_COST_USD` | `0.0` | Per-run cost budget (0 = disabled) |
| `RESEARCH_MAX_WALL_SECONDS` | `900` | Per-run wall-clock budget |
| `RESEARCH_MIN_NEW_SOURCES` | `1` | Low-yield threshold per iteration |
| `RESEARCH_MIN_NEW_CLAIMS` | `1` | Low-yield threshold per iteration |
| `RESEARCH_DIMINISHING_ROUNDS` | `2` | Consecutive low-yield rounds before stop |
| `RESEARCH_SOURCE_TYPES` | `web` | Comma-separated: `web`, `academic` |
| `RESEARCH_ACADEMIC_CONCURRENCY` | `4` | Academic connector worker cap 1–8 |
| `RESEARCH_MAX_ACADEMIC_RESULTS` | `8` | Academic result cap |
| `RESEARCH_CITATION_EXPANSION_K` | `1` | Citation graph expansion depth/count (0 disables) |
| `RESEARCH_OUTPUT_LANGUAGE` | `English` | Report language prompt |
| `RESEARCH_AUDIENCE` | `general` | Report audience prompt |
| `RESEARCH_CITATION_STYLE` | `APA` | `APA`, `IEEE` or `BibTeX` |
| `RESEARCH_COST_PER_1K_TOKENS` | `0.0` | Optional cost estimate rate (free model default 0) |
| `RESEARCH_RUN_DB` | `data/research_runs.sqlite` | RunStore SQLite path |
| `RESEARCH_APPROVAL_TTL_HOURS` | `24` | Approval request expiry in hours (1–168); expired runs end with status `expired` |
| `RESEARCH_APPROVAL_WAIT_HOURS` | `24` | Build-time Wait-node `limitWaitTime` for the approval form (fractional allowed); keep aligned with the bridge TTL |
| `RESEARCH_LLM_PROVIDER` | `9router` | LLM provider: `9router`, `openai_compatible`, `ollama`, `anthropic`, `gemini` (see provider guide) |
| `RESEARCH_LLM_MODEL` | unset | Provider-specific model id; required for non-default providers |
| `RESEARCH_LLM_BASE_URL` | unset | Explicit base URL; required for `openai_compatible`, optional for `9router`/`ollama` |
| `RESEARCH_LLM_TIMEOUT_SECONDS` | `180` | Per-request LLM timeout |
| `RESEARCH_LLM_MAX_RETRIES` | `3` | Adapter retry cap per chat call |
| `RESEARCH_LLM_API_KEY_ENV` | unset | Name of a single env var to read as the API key (override) |
| `OLLAMA_BASE_URL` | unset | Ollama host override (fallback `http://localhost:11434`) |
| `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` / `GEMINI_API_KEY` | unset | Per-provider keys; precedence and aliases in the provider guide |
| `RESEARCH_DELIVERY_CHANNELS` | empty | Optional channel list config |
| `UNPAYWALL_EMAIL` | empty | Optional Unpaywall contact email for open-access enrichment |
| `PLAYWRIGHT_MCP_CMD` | `npx -y @playwright/mcp@0.0.84 --headless --isolated` | MCP command override |

Bridge-only and n8n-related:

| Variable | Where | Purpose |
| --- | --- | --- |
| `RESEARCH_BRIDGE_TOKEN` | bridge env + n8n env | Enables required bearer auth on bridge routes; n8n HTTP nodes send it via `Authorization` header |
| `RESEARCH_BRIDGE_URL` | n8n env | Bridge base URL for workflow HTTP nodes (no hardcoding) |
| `RESEARCH_DELIVERY_WEBHOOK_URL` | n8n env | Optional generic webhook for completed report summary delivery |

Invalid integers in env fall back to defaults and are clamped to bounds.
Secrets must be provided via environment/lookup, never written into JSON configs.
For provider selection, required variables, precedence, capabilities, health
checks, and troubleshooting, see [PROVIDER_CONFIGURATION.md](PROVIDER_CONFIGURATION.md).

Depth presets override iteration/source/claim/critique/budget limits per request:
`quick` (1 iteration, 2 sources, 8 claims, 45k tokens, 240s), `standard`
(3, 4, 18, 2 critique rounds, 120k, 900s), `deep` (5, 6, 30, 3 critique rounds,
240k, 1800s).

## Run the CLI

```bash
cd ~/ai-research-assistant-v2
python3 research_agent.py --topic "Model Context Protocol (MCP) overview"
```

Useful options:

```bash
python3 research_agent.py --help
python3 research_agent.py --topic "Topic" --max-iterations 1 --out /tmp/reports
python3 research_agent.py --topic "Topic" --no-memory --no-verify
python3 research_agent.py --topic "Topic" --memory-db /tmp/research-memory.sqlite
```

## Run the local bridge

For local-only use:

```bash
cd ~/ai-research-assistant-v2
python3 n8n_bridge.py --host 127.0.0.1 --port 8788
```

For the Docker-hosted n8n in this environment, the bridge was started on the
host LAN address with the Docker bridge CIDR allowed:

```bash
python3 n8n_bridge.py --host <host-lan-ip> --port 8788 --allow-cidr 172.17.0.0/16
# optional auth:
RESEARCH_BRIDGE_TOKEN=<secret> python3 n8n_bridge.py --host <host-lan-ip> --port 8788 --allow-cidr 172.17.0.0/16
```

Health check: `curl http://<host-lan-ip>:8788/health`.

Then set inside the n8n runtime environment (example; use the actual reachable
host address, never a hardcoded IP inside workflow JSON):

```bash
RESEARCH_BRIDGE_URL=http://<host-lan-ip>:8788
RESEARCH_BRIDGE_TOKEN=<same token as bridge>            # optional but recommended
RESEARCH_DELIVERY_WEBHOOK_URL=https://example/...        # optional delivery
```

### n8n container reachability (measured 2026-12-20)

- Container `n8n` runs in Docker default bridge network (`172.17.0.0/16`),
  IP `172.17.0.2`, gateway `172.17.0.1`.
- Bridge bound to `172.17.0.1:8790` was **not reachable** from inside the
  container (`ECONNREFUSED`); `host.docker.internal` resolved to
  `192.168.65.254` and also refused.
- Bridge bound to the host LAN address `192.168.0.125:8788` **was reachable**
  from inside the container (HTTP 200) and is the currently working path.
- Smallest working exposure found: bind to that specific interface
  (`--host 192.168.0.125`, not `0.0.0.0`) with `RESEARCH_BRIDGE_TOKEN` enabled
  and `--allow-cidr 172.17.0.0/16`. Token auth was verified on a local test
  instance (401 without/wrong token, 200 with token; minimal open `/health`).
- Changing the n8n container environment requires user approval (see
  `docs/PHASE2_REPORT.md`).

Note: in the tested environment the bridge was restarted from
`~/ai-research-assistant-v2` and listened on the host LAN IP; the n8n container's
own environment was not modified without user approval, so the imported workflow
has not been executed from inside n8n. See `docs/KNOWN_LIMITATIONS.md`.

## n8n workflows

```bash
python3 workflows/build_advanced_workflow.py
# to link the imported error workflow at build time:
RESEARCH_ERROR_WORKFLOW_ID=<error-workflow-id> python3 workflows/build_advanced_workflow.py
```

Generated files:

- `workflows/ai-research-assistant-advanced-workflow.json` (main, 34 nodes,
  inactive)
- `workflows/ai-research-assistant-error-workflow.json` (Error Trigger, 2 nodes,
  inactive template)

Imported in this environment:

- Main: `pYUsVhJxS5ztuXom`, `active=false` at rest, 34 nodes, settings
  `errorWorkflow=48NFx4NRoB2DDGkm`.
- Error: `48NFx4NRoB2DDGkm`, `active=true`, 2 nodes. n8n 2.x only runs an error
  workflow that has an `activeVersion`; it contains only an Error Trigger and
  cannot start research. Keep it active; keep the main workflow inactive except
  during approved test windows.

To run from n8n:

1. Set `RESEARCH_BRIDGE_URL` (and optional `RESEARCH_BRIDGE_TOKEN`,
   `RESEARCH_DELIVERY_WEBHOOK_URL`) in the n8n container environment.
2. Ensure the bridge is running with a matching bind address and allowed CIDR.
3. Use manual trigger or the Form (`/form/...` displayed by n8n) / Webhook
   (`POST /webhook/ai-research-assistant/run` once active) or edit `topic`,
   `follow_up`, `max_iterations`, `depth`, etc. in
   `Research Request (edit values)`; execute manually. `Validate Input JSON`
   rejects empty/too-long topics, `max_iterations` outside integer 1–5, invalid
   `depth`, and invalid `source_types`.
4. Approval gate: set `require_human_approval=true` (or tick the Form Trigger
   checkbox); the execution pauses after planning and shows an approval Wait
   form. Approve/reject there, optionally editing queries/sub-questions. A
   missing/unknown decision fails closed as `expired`; Wait timeout
   (`limitWaitTime`, default 24 h) also ends cleanly as `expired`. Approve/resume
   resets the research wall-clock budget so human wait time is not counted.
5. Activate only intentionally (delivered workflows are inactive). During test
   windows activate the main workflow, run the scenario, then deactivate and
   read back `active=false`.

## Tests, benchmarks and evaluation

```bash
cd ~/ai-research-assistant-v2
python3 -m unittest discover -s tests -v
ruff check .
python3 -m py_compile *.py benchmarks/*.py workflows/*.py tests/*.py
python3 benchmarks/run_benchmark.py
python3 benchmarks/run_evaluation.py --mode all
```

Latest results and commands are recorded in
[`TEST_AND_BENCHMARK_RESULTS.md`](TEST_AND_BENCHMARK_RESULTS.md).
