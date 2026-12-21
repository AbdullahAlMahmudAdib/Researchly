# Bridge Implementation / Patch List

Companion to [`BRIDGE_CONTRACT.md`](BRIDGE_CONTRACT.md). This lists what was
changed or added in `n8n_bridge.py` and supporting modules, and what remains.

## Changed files

| File | Change |
| --- | --- |
| `n8n_bridge.py` | New `/api/advanced/*` routes, optional bearer auth, approval gate, RunStore persistence and run lookup; legacy routes preserved |
| `run_store.py` | New: `runs` + `run_steps` persistence, idempotent upsert, summary-preserving status updates |
| `advanced_research.py` | `run_id`, budget guards, diminishing returns, academic sources, adversarial critique loop, exporters, RunStore trace |
| `research_state.py` | `run_id`, `budget`, `coverage_map`, `diminishing_streak`, critique fields, approval/delivery fields |
| `research_config.py` | Depth presets, budget/critique/academic/run-store config |
| `research_planner.py` | Subquestions, coverage map, expanded fallback plan, source/date/language/audience |
| `research_critic.py` | `adversarial_critique` + bounded feedback decision |
| `claim_verification.py` | Labels, heuristic confidence/rationale, `source_credibility`, `last_verified` |
| `evidence_extraction.py`, `agent_core.py` | Prompt-safety neutralisation of untrusted source text |
| `prompt_safety.py` | New: injection marker detection/neutralisation |
| `academic_sources.py` | New: OpenAlex/Crossref/arXiv/Semantic Scholar connectors, Unpaywall, citation expansion |
| `embeddings.py` | New: deterministic feature-hashing lexical vectors |
| `exporters.py` | New: Markdown/PDF/BibTeX/RIS export |
| `memory.py` | Additive `run_id`/`last_verified` columns and indexes; idempotent `save_run` |
| `report_writer.py` | Label/confidence columns, citation styles, methodology/limitations |
| `workflows/build_advanced_workflow.py` | Generates 27-node main + 2-node error workflow |

## New bridge endpoints

- `POST /api/advanced/start`
- `POST /api/advanced/step`
- `POST /api/advanced/verify`
- `POST /api/advanced/critique` (adversarial loop)
- `POST /api/advanced/report`
- `POST /api/advanced/save`
- `POST /api/advanced/followup`
- `POST /api/advanced/run` (full pipeline)
- `POST /api/advanced/approve`
- `GET /api/advanced/run/{run_id}`
- `GET /api/advanced/run/{run_id}/state`

## Auth and approval behavior

- `RESEARCH_BRIDGE_TOKEN` unset: current behavior (bind address + `--allow-cidr`
  only). Set: every route except unauthenticated `/health` requires
  `Authorization: Bearer <token>`; missing/invalid returns 401.
- `require_human_approval=true`: `report`/`save`/`followup` return an approval
  error until `POST /api/advanced/approve {"run_id": ...}`; approval is stored
  in RunStore (`status=approved`).
- `/health` reports `auth_required` and hides model/memory path unless
  authorized or auth disabled.

## Compatibility

- Legacy routes (`/api/recall`, `/api/plan`, `/api/search`, `/api/select`,
  `/api/extract`, `/api/report`, `/api/verify-save`, `/api/followup`) keep their
  original fields. `/api/plan` additionally returns `plan`; `/api/critique` is
  now the adversarial loop.
- Original workflow `XtPSqHL778FLzFhd` and the original project directory were
  not modified.

## Remaining bridge work

See [`BACKLOG.md`](BACKLOG.md): approval **resume** (currently stop with
instructions), follow-up idempotency, rate limiting/TLS, RunStore retention, and
live verification of token auth + delivery webhook.
