#!/usr/bin/env python3
"""Generate the upgraded n8n workflow JSON files (inactive; env-based URLs).

Ships:
  - ai-research-assistant-advanced-workflow.json  (main workflow)
  - ai-research-assistant-error-workflow.json     (Error Trigger handler)
"""
from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
OUT = HERE / "ai-research-assistant-advanced-workflow.json"
OUT_ERROR = HERE / "ai-research-assistant-error-workflow.json"
BRIDGE = "={{ ($env.RESEARCH_BRIDGE_URL || 'http://127.0.0.1:8788') }}"


def nid(label: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"ai-research-assistant-v2/{label}"))


def http_node(
    label: str,
    path: str,
    position: list[int],
    *,
    note: str,
    timeout_ms: int = 180000,
    retry: bool = False,
    max_tries: int = 3,
    wait_ms: int = 2000,
    body_expression: str | None = None,
) -> dict[str, Any]:
    node: dict[str, Any] = {
        "parameters": {
            "method": "POST",
            "url": f"{BRIDGE}{path}",
            "sendHeaders": True,
            "headerParameters": {
                "parameters": [
                    {
                        "name": "Authorization",
                        "value": "={{ 'Bearer ' + ($env.RESEARCH_BRIDGE_TOKEN || '') }}",
                    }
                ]
            },
            "sendBody": True,
            "specifyBody": "json",
            "jsonBody": body_expression or "={{ JSON.stringify($json) }}",
            "options": {"timeout": timeout_ms},
        },
        "type": "n8n-nodes-base.httpRequest",
        "typeVersion": 4.5,
        "position": position,
        "id": nid(label),
        "name": label,
        "notes": note,
        "notesInFlow": True,
        "onError": "continueErrorOutput",
    }
    if retry:
        node.update(
            {
                "retryOnFail": True,
                "maxTries": max_tries,
                "waitBetweenTries": wait_ms,
            }
        )
    return node


def if_node(label: str, expression: str, position: list[int], *, note: str) -> dict[str, Any]:
    return {
        "parameters": {
            "conditions": {
                "options": {
                    "caseSensitive": True,
                    "leftValue": "",
                    "typeValidation": "loose",
                    "version": 2,
                },
                "conditions": [
                    {
                        "id": nid(f"cond/{label}"),
                        "leftValue": f"={{{{ {expression} }}}}",
                        "rightValue": True,
                        "operator": {
                            "type": "boolean",
                            "operation": "true",
                            "singleValue": True,
                        },
                    }
                ],
                "combinator": "and",
            },
            "options": {},
        },
        "type": "n8n-nodes-base.if",
        "typeVersion": 2.2,
        "position": position,
        "id": nid(label),
        "name": label,
        "notes": note,
        "notesInFlow": True,
    }


def stop_node(label: str, message: str, position: list[int], *, note: str) -> dict[str, Any]:
    return {
        "parameters": {"errorType": "errorMessage", "errorMessage": message},
        "type": "n8n-nodes-base.stopAndError",
        "typeVersion": 1,
        "position": position,
        "id": nid(label),
        "name": label,
        "notes": note,
        "notesInFlow": True,
    }


def main_to(target: str) -> list[list[dict[str, Any]]]:
    return [[{"node": target, "type": "main", "index": 0}]]


def build() -> dict[str, Any]:
    wait_hours_raw = float(os.environ.get("RESEARCH_APPROVAL_WAIT_HOURS", "24"))
    approval_wait_hours = int(wait_hours_raw) if wait_hours_raw.is_integer() else wait_hours_raw
    validate_input_code = """
// Why Code: multi-trigger input arrives in different shapes (manual/Form/webhook body).
const incoming = $input.first()?.json ?? {};
const raw = (incoming.body && typeof incoming.body === 'object') ? incoming.body : incoming;
const topic = typeof raw.topic === 'string' ? raw.topic.trim() : '';
if (!topic) {
  throw new Error('Validation failed: topic must be a non-empty string');
}
if (topic.length > 2000) {
  throw new Error('Validation failed: topic too long (max 2000 characters)');
}
const followUp = typeof raw.follow_up === 'string' ? raw.follow_up.trim() : '';
if (followUp.length > 2000) {
  throw new Error('Validation failed: follow_up too long (max 2000 characters)');
}
const executionId = (typeof $execution !== 'undefined' && $execution && $execution.id) ? String($execution.id) : 'manual';
const runId = typeof raw.run_id === 'string' && raw.run_id.trim()
  ? raw.run_id.trim()
  : ('n8n-' + executionId + '-' + Date.now().toString(36));
const followUpId = followUp ? (typeof raw.follow_up_id === 'string' && raw.follow_up_id.trim() ? raw.follow_up_id.trim() : (runId + '-followup')) : '';
const maxProvided = raw.max_iterations;
let maxIterations = 3;
if (maxProvided !== undefined && maxProvided !== null && String(maxProvided).trim() !== '') {
  const maxRaw = Number(maxProvided);
  if (!Number.isFinite(maxRaw) || !Number.isInteger(maxRaw) || maxRaw < 1 || maxRaw > 5) {
    throw new Error('Validation failed: max_iterations must be an integer between 1 and 5');
  }
  maxIterations = maxRaw;
}
const depths = ['quick', 'standard', 'deep'];
const rawDepth = String(raw.depth ?? '').trim().toLowerCase();
if (rawDepth && !depths.includes(rawDepth)) {
  throw new Error('Validation failed: depth must be one of quick, standard, deep');
}
const depth = rawDepth || 'standard';
const toList = (value) => {
  if (Array.isArray(value)) return value.map((v) => String(v).trim()).filter(Boolean);
  if (typeof value === 'string') return value.split(',').map((v) => v.trim()).filter(Boolean);
  return [];
};
const sourceTypes = toList(raw.source_types);
if (sourceTypes.length && !sourceTypes.includes('web') && !sourceTypes.includes('academic')) {
  throw new Error('Validation failed: source_types must include web and/or academic');
}
const truthy = (value) => value === true || ['true', '1', 'yes', 'on'].includes(String(value).toLowerCase());
const payload = {
  topic,
  follow_up: followUp,
  follow_up_id: followUpId,
  run_id: runId,
  max_iterations: maxIterations,
  depth,
  output_language: String(raw.output_language || 'English').trim() || 'English',
  audience: String(raw.audience || 'general').trim() || 'general',
  citation_style: String(raw.citation_style || 'APA').trim() || 'APA',
  require_human_approval: truthy(raw.require_human_approval),
  delivery_channel: String(raw.delivery_channel || 'none').trim() || 'none',
};
if (sourceTypes.length) payload.source_types = sourceTypes;
return [{ json: payload }];
""".strip()

    validate_final_code = """
const state = $input.first()?.json ?? {};
if (typeof state.report !== 'string' || !state.report.trim()) {
  throw new Error('Validation failed: final state has no report');
}
// JSON round-trip guard: state must be serialisable before downstream use.
const serialised = JSON.stringify(state);
const parsed = JSON.parse(serialised);
const counts = parsed.verification_counts || {};
const iterationLog = Array.isArray(parsed.iteration_log) ? parsed.iteration_log : [];
return [{
  json: {
    run_id: parsed.run_id || '',
    topic: parsed.topic || '',
    memory_id: parsed.memory_id ?? null,
    report_path: parsed.report_path || '',
    exports: parsed.exports || {},
    issues: Array.isArray(parsed.issues) ? parsed.issues : [],
    sources: Array.isArray(parsed.pages) ? parsed.pages.length : 0,
    claims: Array.isArray(parsed.verification) ? parsed.verification.length : 0,
    verification_counts: counts,
    iterations: iterationLog.length,
    iteration_decisions: iterationLog.map((entry) => ({
      iteration: entry.iteration,
      decision: entry.decision,
      reason: entry.reason,
    })),
    follow_up: parsed.follow_up || '',
    follow_up_answer: parsed.follow_up_answer || '',
    delivery_channel: parsed.delivery_channel || 'none',
    report_excerpt: parsed.report.slice(0, 1200),
  },
}];
""".strip()

    approval_request_code = """
// Why Code: merges the approval form submission with the run_id/plan stored by the Start node.
// n8n Wait/Form submissions key fields by fieldLabel (verified live in execution data), not fieldName.
const start = $('1 · Start (Recall + Plan)').first().json;
const form = $input.first()?.json ?? {};
// On Wait timeout the node passes the original pre-wait item (no form fields);
// treat that as expiry so the execution ends cleanly instead of auto-approving.
const submitted = Boolean(
  form.submittedAt || form.formMode ||
  Object.prototype.hasOwnProperty.call(form, 'Decision') ||
  Object.prototype.hasOwnProperty.call(form, 'decision')
);
if (!submitted) {
  return [{
    json: {
      run_id: start.run_id || '',
      decision: 'expire',
      edited_queries: '',
      edited_subquestions: '',
      resume: false,
    },
  }];
}
const pick = (...keys) => {
  for (const key of keys) {
    if (typeof form[key] === 'string' && form[key].trim()) return form[key];
  }
  return '';
};
const decisionRaw = String(pick('decision', 'Decision', 'field-0')).trim().toLowerCase();
// Fail closed: a missing/unknown decision must never auto-approve.
const decision = decisionRaw === 'approve' ? 'approve' : decisionRaw === 'reject' ? 'reject' : 'expire';
const editedQueries = pick('edited_queries', 'Edited queries (one per line or comma separated)', 'field-1');
const editedSubquestions = pick('edited_subquestions', 'Edited sub-questions (one per line)', 'field-2');
return [{
  json: {
    run_id: start.run_id || '',
    decision,
    edited_queries: editedQueries,
    edited_subquestions: editedSubquestions,
    resume: false,
  },
}];
""".strip()

    approval_closed_code = """
const state = $input.first()?.json ?? {};
const status = String(state.approval_status || 'not_approved');
return [{
  json: {
    run_id: state.run_id || '',
    topic: state.topic || '',
    approval_status: status,
    rejected: Boolean(state.rejected),
    report_generated: false,
    message: status === 'expired' ? 'Approval expired; run not executed.' : 'Run rejected or not approved; report not generated.',
  },
}];
""".strip()

    form_fields = {
        "values": [
            {
                "fieldLabel": "Research topic",
                "fieldName": "topic",
                "fieldType": "text",
                "placeholder": "What should the assistant research?",
                "requiredField": True,
            },
            {
                "fieldLabel": "Follow-up question (optional)",
                "fieldName": "follow_up",
                "fieldType": "textarea",
                "placeholder": "Optional question answered from the saved report",
                "requiredField": False,
            },
            {
                "fieldLabel": "Max iterations (1-5)",
                "fieldName": "max_iterations",
                "fieldType": "number",
                "defaultValue": 3,
                "requiredField": False,
            },
            {
                "fieldLabel": "Depth",
                "fieldName": "depth",
                "fieldType": "dropdown",
                "fieldOptions": {
                    "values": [
                        {"option": "quick"},
                        {"option": "standard"},
                        {"option": "deep"},
                    ]
                },
                "defaultValue": "standard",
                "requiredField": False,
            },
            {
                "fieldLabel": "Source types (web,academic)",
                "fieldName": "source_types",
                "fieldType": "text",
                "placeholder": "web",
                "defaultValue": "web",
                "requiredField": False,
            },
            {
                "fieldLabel": "Output language",
                "fieldName": "output_language",
                "fieldType": "text",
                "defaultValue": "English",
                "requiredField": False,
            },
            {
                "fieldLabel": "Audience",
                "fieldName": "audience",
                "fieldType": "text",
                "defaultValue": "general",
                "requiredField": False,
            },
            {
                "fieldLabel": "Citation style (APA/IEEE/BibTeX)",
                "fieldName": "citation_style",
                "fieldType": "text",
                "defaultValue": "APA",
                "requiredField": False,
            },
            {
                "fieldLabel": "Require human approval before report/save",
                "fieldName": "require_human_approval",
                "fieldType": "checkbox",
                "fieldOptions": {"values": [{"option": "yes"}]},
                "requiredField": False,
            },
            {
                "fieldLabel": "Delivery channel (none/webhook)",
                "fieldName": "delivery_channel",
                "fieldType": "text",
                "defaultValue": "none",
                "requiredField": False,
            },
        ]
    }

    nodes: list[dict[str, Any]] = [
        {
            "parameters": {},
            "type": "n8n-nodes-base.manualTrigger",
            "typeVersion": 1,
            "position": [-460, -140],
            "id": nid("trigger"),
            "name": "When clicking ‘Execute workflow’",
            "notes": "Manual trigger (existing). Uses the defaults below when no input is provided.",
            "notesInFlow": True,
        },
        {
            "parameters": {
                "httpMethod": "POST",
                "path": "ai-research-assistant/run",
                "responseMode": "lastNode",
                "responseData": "firstEntryJson",
                "options": {},
            },
            "type": "n8n-nodes-base.webhook",
            "typeVersion": 2.1,
            "position": [-460, 60],
            "id": nid("trigger/webhook"),
            "name": "NEW · Webhook Trigger (dynamic input)",
            "webhookId": nid("webhook/ai-research-assistant/run"),
            "notes": "NEW: POST JSON {topic, follow_up, max_iterations, depth, source_types, ...}. Enable header auth with an n8n credential for non-local use.",
            "notesInFlow": True,
        },
        {
            "parameters": {
                "formTitle": "AI Research Assistant",
                "formDescription": "Enter a research topic. The autonomous research engine will plan, search, extract, verify, critique, and write a cited report.",
                "formFields": form_fields,
                "responseMode": "onReceived",
                "options": {},
            },
            "type": "n8n-nodes-base.formTrigger",
            "typeVersion": 2.5,
            "position": [-460, 280],
            "id": nid("trigger/form"),
            "name": "NEW · Form Trigger (dynamic input)",
            "webhookId": nid("webhook/ai-research-assistant/form"),
            "notes": "NEW: browser form for dynamic research requests. Runs when the workflow is active.",
            "notesInFlow": True,
        },
        {
            "parameters": {"updates": ["message"], "additionalFields": {}},
            "type": "n8n-nodes-base.telegramTrigger",
            "typeVersion": 1.5,
            "position": [-460, 500],
            "id": nid("trigger/telegram"),
            "name": "NEW · Telegram Trigger (optional, disabled)",
            "disabled": True,
            "notes": "NEW/optional: enable after adding a Telegram credential. Message text should include the topic; map fields in Validate Input JSON.",
            "notesInFlow": True,
        },
        {
            "parameters": {
                "assignments": {
                    "assignments": [
                        {
                            "id": nid("assign/topic"),
                            "name": "topic",
                            "value": "={{ (($json.body || $json).topic ?? ($json.body || $json)['Research topic'] ?? 'What is Model Context Protocol (MCP), and how does it work?') }}",
                            "type": "string",
                        },
                        {
                            "id": nid("assign/follow_up"),
                            "name": "follow_up",
                            "value": "={{ (($json.body || $json).follow_up ?? ($json.body || $json)['Follow-up question (optional)'] ?? '') }}",
                            "type": "string",
                        },
                        {
                            "id": nid("assign/max_iterations"),
                            "name": "max_iterations",
                            "value": "={{ (($json.body || $json).max_iterations ?? ($json.body || $json)['Max iterations (1-5)'] ?? 3) }}",
                            "type": "number",
                        },
                        {
                            "id": nid("assign/depth"),
                            "name": "depth",
                            "value": "={{ (($json.body || $json).depth ?? ($json.body || $json)['Depth'] ?? 'standard') }}",
                            "type": "string",
                        },
                        {
                            "id": nid("assign/source_types"),
                            "name": "source_types",
                            "value": "={{ (($json.body || $json).source_types ?? ($json.body || $json)['Source types (web,academic)'] ?? 'web') }}",
                            "type": "string",
                        },
                        {
                            "id": nid("assign/output_language"),
                            "name": "output_language",
                            "value": "={{ (($json.body || $json).output_language ?? ($json.body || $json)['Output language'] ?? 'English') }}",
                            "type": "string",
                        },
                        {
                            "id": nid("assign/audience"),
                            "name": "audience",
                            "value": "={{ (($json.body || $json).audience ?? ($json.body || $json)['Audience'] ?? 'general') }}",
                            "type": "string",
                        },
                        {
                            "id": nid("assign/citation_style"),
                            "name": "citation_style",
                            "value": "={{ (($json.body || $json).citation_style ?? ($json.body || $json)['Citation style (APA/IEEE/BibTeX)'] ?? 'APA') }}",
                            "type": "string",
                        },
                        {
                            "id": nid("assign/require_human_approval"),
                            "name": "require_human_approval",
                            "value": "={{ ['true','1','yes','on'].includes(String(($json.body || $json).require_human_approval ?? ($json.body || $json)['Require human approval before report/save'] ?? false).toLowerCase()) }}",
                            "type": "boolean",
                        },
                        {
                            "id": nid("assign/delivery_channel"),
                            "name": "delivery_channel",
                            "value": "={{ (($json.body || $json).delivery_channel ?? ($json.body || $json)['Delivery channel (none/webhook)'] ?? 'none') }}",
                            "type": "string",
                        },
                    ]
                },
                "options": {},
            },
            "type": "n8n-nodes-base.set",
            "typeVersion": 3.5,
            "position": [-220, 120],
            "id": nid("set/request"),
            "name": "Research Request (edit values)",
            "notes": "Dynamic input from manual/Form/Webhook: edit topic, follow_up, max_iterations, depth, source_types, language, audience, citation style, approval, delivery.",
            "notesInFlow": True,
        },
        {
            "parameters": {"jsCode": validate_input_code, "mode": "runOnceForAllItems"},
            "type": "n8n-nodes-base.code",
            "typeVersion": 2,
            "position": [0, 120],
            "id": nid("code/validate-input"),
            "name": "Validate Input JSON",
            "notes": "Why Code: normalises multi-trigger input (manual/Form/webhook body) and rejects invalid values before any network call.",
            "notesInFlow": True,
        },
        http_node(
            "1 · Start (Recall + Plan)",
            "/api/advanced/start",
            [220, 120],
            note="Recall prior memory as context only; generate a structured plan and run_id. Pauses after planning when approval is required.",
        ),
        if_node(
            "Paused for Approval? (new)",
            "Boolean($json.paused) && Boolean($json.require_human_approval) && $json.approved !== true",
            [440, 120],
            note="NEW: when require_human_approval=true the run pauses after planning and waits for a form decision.",
        ),
        {
            "parameters": {
                "resume": "form",
                "limitWaitTime": True,
                "limitType": "afterTimeInterval",
                "resumeAmount": approval_wait_hours,
                "resumeUnit": "hours",
                "formTitle": "Approve AI research run",
                "formDescription": "=Run {{ $json.run_id }} is paused after planning. Approve, reject, or edit queries/sub-questions before execution.",
                "formFields": {
                    "values": [
                        {
                            "fieldLabel": "Decision",
                            "fieldName": "decision",
                            "fieldType": "dropdown",
                            "fieldOptions": {
                                "values": [{"option": "approve"}, {"option": "reject"}]
                            },
                            "defaultValue": "approve",
                            "requiredField": True,
                        },
                        {
                            "fieldLabel": "Edited queries (one per line or comma separated)",
                            "fieldName": "edited_queries",
                            "fieldType": "textarea",
                            "placeholder": "Leave blank to keep planned queries",
                            "requiredField": False,
                        },
                        {
                            "fieldLabel": "Edited sub-questions (one per line)",
                            "fieldName": "edited_subquestions",
                            "fieldType": "textarea",
                            "placeholder": "Leave blank to keep planned sub-questions",
                            "requiredField": False,
                        },
                    ]
                },
            },
            "type": "n8n-nodes-base.wait",
            "typeVersion": 1.3,
            "position": [660, 20],
            "id": nid("wait/approval-form"),
            "name": "Wait for Approval (form · new)",
            "notes": "NEW: Wait node v1.3 resume=form. Resumes the same execution when the approval form is submitted.",
            "notesInFlow": True,
        },
        {
            "parameters": {"jsCode": approval_request_code, "mode": "runOnceForAllItems"},
            "type": "n8n-nodes-base.code",
            "typeVersion": 2,
            "position": [880, 20],
            "id": nid("code/approval-request"),
            "name": "Approval Request (new)",
            "notes": "Why Code: combines the stored run_id with approval form fields for POST /api/advanced/approve.",
            "notesInFlow": True,
        },
        http_node(
            "Approval Decision (new)",
            "/api/advanced/approve",
            [1100, 20],
            note="Approve/reject the stored run; optional edited queries/sub-questions are applied; resume=false here.",
            timeout_ms=60000,
        ),
        if_node(
            "Approval Granted? (new)",
            "$json.approval_status === 'approved' && $json.approved === true",
            [1320, 20],
            note="NEW: approve → resume stored run; reject/expired → clean terminal outcome.",
        ),
        http_node(
            "Resume Approved Run (new)",
            "/api/advanced/resume",
            [1540, -40],
            note="Resume the approved run from RunStore state (no re-planning); returns the final state.",
            timeout_ms=540000,
            body_expression="={{ JSON.stringify({ run_id: $json.run_id }) }}",
        ),
        {
            "parameters": {"jsCode": approval_closed_code, "mode": "runOnceForAllItems"},
            "type": "n8n-nodes-base.code",
            "typeVersion": 2,
            "position": [1540, 140],
            "id": nid("code/approval-closed"),
            "name": "Approval Closed (new)",
            "notes": "Why Code: compact terminal output for rejected/expired approval.",
            "notesInFlow": True,
        },
        if_node(
            "Planned Queries?",
            "Array.isArray($json.pending_queries) && $json.pending_queries.length > 0",
            [440, 260],
            note="Hard guard: research loop needs at least one fresh planned query.",
        ),
        http_node(
            "2 · Research Step (bounded loop)",
            "/api/advanced/step",
            [660, 280],
            note="Search + rank + extract + evidence + coverage critic; repeat via loop edge. Non-idempotent: no automatic retry.",
        ),
        if_node(
            "Continue Research Loop?",
            "Boolean($json.needs_more_research) && Number($json.iteration) < Number($json.max_iterations) && Array.isArray($json.pending_queries) && $json.pending_queries.length > 0",
            [880, 280],
            note="Loop only while the coverage critic requests more research, cap is not reached, and fresh queries exist.",
        ),
        if_node(
            "Has Sources?",
            "Array.isArray($json.pages) && $json.pages.length > 0",
            [1100, 460],
            note="Stop early with a clear error when no page content was extracted.",
        ),
        http_node(
            "3 · Verify Claims",
            "/api/advanced/verify",
            [1320, 580],
            note="Validate exact quotes, corroboration, conflicts, recency; assign statuses and heuristic confidence.",
        ),
        http_node(
            "4 · Final Critique",
            "/api/advanced/critique",
            [1540, 580],
            note="Adversarial critique with bounded feedback: exact-passage and source checks, optional follow-up research requests.",
        ),
        if_node(
            "Critique Feedback Needed? (new)",
            "Boolean($json.adversarial_critique && $json.adversarial_critique.needs_more_research) && Number($json.iteration || 0) < Number($json.max_iterations || 0) && Array.isArray($json.pending_queries) && $json.pending_queries.length > 0",
            [1760, 580],
            note="NEW: critique feedback edge back to the research step when more evidence is requested.",
        ),
        if_node(
            "Approval Required? (new)",
            "Boolean($json.require_human_approval) && $json.approved !== true",
            [1980, 580],
            note="NEW: optional human approval gate. Approve a run with POST /api/advanced/approve.",
        ),
        stop_node(
            "Approval Required (StopAndError · new)",
            "=Human approval required for run {{ $json.run_id || '(unknown)' }}. Approve via POST /api/advanced/approve and resume.",
            [1980, 380],
            note="NEW: stops before report/save when approval is required and not yet granted.",
        ),
        http_node(
            "5 · Write Report",
            "/api/advanced/report",
            [2200, 580],
            note="Write the sectioned claim-level report with code-inserted citations. Non-idempotent: no automatic retry.",
        ),
        http_node(
            "6 · Save Report & Memory",
            "/api/advanced/save",
            [2420, 580],
            note="Save markdown/PDF/BibTeX/RIS exports and idempotent SQLite memory (keyed by run_id). Retry 3x (fixed 2s) is safe because save is an idempotent upsert.",
            timeout_ms=120000,
            retry=True,
            max_tries=3,
            wait_ms=2000,
        ),
        if_node(
            "Follow-up Requested?",
            "typeof $json.follow_up === 'string' && $json.follow_up.trim().length > 0",
            [2640, 580],
            note="Route to follow-up only when a non-empty question was supplied.",
        ),
        http_node(
            "7 · Answer Follow-up",
            "/api/advanced/followup",
            [2860, 760],
            note="Answer from the saved report and extracted sources; idempotent by (run_id, follow_up_id). Retry 3x (fixed 2s).",
            timeout_ms=120000,
            retry=True,
            max_tries=3,
            wait_ms=2000,
        ),
        {
            "parameters": {"jsCode": validate_final_code, "mode": "runOnceForAllItems"},
            "type": "n8n-nodes-base.code",
            "typeVersion": 2,
            "position": [3100, 580],
            "id": nid("code/validate-output"),
            "name": "Validate Final JSON",
            "notes": "Why Code: validates report presence and JSON round-trip; outputs a compact run summary including exports and run_id.",
            "notesInFlow": True,
        },
        if_node(
            "Delivery Configured? (new)",
            "Boolean($json.delivery_channel && $json.delivery_channel !== 'none') && Boolean($env.RESEARCH_DELIVERY_WEBHOOK_URL)",
            [3320, 580],
            note="NEW: optional generic webhook delivery. Set RESEARCH_DELIVERY_WEBHOOK_URL in n8n env and request delivery_channel=webhook.",
        ),
        {
            "parameters": {
                "method": "POST",
                "url": "={{ $env.RESEARCH_DELIVERY_WEBHOOK_URL }}",
                "sendBody": True,
                "specifyBody": "json",
                "jsonBody": "={{ JSON.stringify({ event: 'research_report_completed', topic: $json.topic, run_id: $json.run_id, report_path: $json.report_path, exports: $json.exports, verification_counts: $json.verification_counts, report_excerpt: $json.report_excerpt }) }}",
                "options": {"timeout": 30000},
            },
            "type": "n8n-nodes-base.httpRequest",
            "typeVersion": 4.5,
            "position": [3540, 760],
            "id": nid("http/deliver-webhook"),
            "name": "NEW · Deliver to Webhook (optional)",
            "notes": "NEW: delivers a compact completion payload to RESEARCH_DELIVERY_WEBHOOK_URL. Delivery failure does not discard the saved report. No automatic retry because the receiver's idempotency is not verified.",
            "notesInFlow": True,
            "onError": "continueRegularOutput",
        },
        {
            "parameters": {},
            "type": "n8n-nodes-base.noOp",
            "typeVersion": 1,
            "position": [3760, 580],
            "id": nid("noop/done"),
            "name": "NEW · Done (summary output)",
            "notes": "NEW: terminal node so webhook callers using lastNode receive the compact summary.",
            "notesInFlow": True,
        },
        stop_node(
            "Error Handler (stop with detail)",
            "=Bridge request failed at {{ $json.step_failed || $json.step_ok || 'bridge-step' }}. Error: {{ typeof $json.error === 'string' ? $json.error : JSON.stringify($json.error || $json) }}",
            [1760, -140],
            note="StopAndError (upgraded from Code throw): error branch target for every HTTP step after retries are exhausted.",
        ),
        stop_node(
            "No Queries Error",
            "No fresh research queries were returned by the planner. Check the topic, source types, budget, or bridge logs.",
            [660, 60],
            note="StopAndError: raised when the planner returns no fresh queries.",
        ),
        stop_node(
            "No Sources Error",
            "No source pages were extracted; cannot verify or write a grounded report. Check search/academic connectivity or bridge logs.",
            [1320, 340],
            note="StopAndError: raised when no webpage content could be extracted.",
        ),
    ]

    def branch(true_target: str, false_target: str) -> dict[str, Any]:
        return {"main": [main_to(true_target)[0], main_to(false_target)[0]]}

    def single(target: str) -> dict[str, Any]:
        return {"main": main_to(target)}

    def with_error(target: str, error_target: str = "Error Handler (stop with detail)") -> dict[str, Any]:
        return {"main": [main_to(target)[0], main_to(error_target)[0]]}

    connections: dict[str, Any] = {
        "When clicking ‘Execute workflow’": single("Research Request (edit values)"),
        "NEW · Webhook Trigger (dynamic input)": single("Research Request (edit values)"),
        "NEW · Form Trigger (dynamic input)": single("Research Request (edit values)"),
        "NEW · Telegram Trigger (optional, disabled)": single("Research Request (edit values)"),
        "Research Request (edit values)": single("Validate Input JSON"),
        "Validate Input JSON": single("1 · Start (Recall + Plan)"),
        "1 · Start (Recall + Plan)": with_error("Paused for Approval? (new)"),
        "Paused for Approval? (new)": branch(
            "Wait for Approval (form · new)", "Planned Queries?"
        ),
        "Wait for Approval (form · new)": single("Approval Request (new)"),
        "Approval Request (new)": single("Approval Decision (new)"),
        "Approval Decision (new)": with_error("Approval Granted? (new)"),
        "Approval Granted? (new)": branch("Resume Approved Run (new)", "Approval Closed (new)"),
        "Resume Approved Run (new)": with_error("Validate Final JSON"),
        "Approval Closed (new)": single("NEW · Done (summary output)"),
        "Planned Queries?": branch("2 · Research Step (bounded loop)", "No Queries Error"),
        "2 · Research Step (bounded loop)": with_error("Continue Research Loop?"),
        "Continue Research Loop?": branch("2 · Research Step (bounded loop)", "Has Sources?"),
        "Has Sources?": branch("3 · Verify Claims", "No Sources Error"),
        "3 · Verify Claims": with_error("4 · Final Critique"),
        "4 · Final Critique": with_error("Critique Feedback Needed? (new)"),
        "Critique Feedback Needed? (new)": branch("2 · Research Step (bounded loop)", "Approval Required? (new)"),
        "Approval Required? (new)": branch("Approval Required (StopAndError · new)", "5 · Write Report"),
        "5 · Write Report": with_error("6 · Save Report & Memory"),
        "6 · Save Report & Memory": with_error("Follow-up Requested?"),
        "Follow-up Requested?": branch("7 · Answer Follow-up", "Validate Final JSON"),
        "7 · Answer Follow-up": with_error("Validate Final JSON"),
        "Validate Final JSON": single("Delivery Configured? (new)"),
        "Delivery Configured? (new)": branch("NEW · Deliver to Webhook (optional)", "NEW · Done (summary output)"),
        "NEW · Deliver to Webhook (optional)": single("NEW · Done (summary output)"),
    }

    settings: dict[str, Any] = {"executionOrder": "v1", "availableInMCP": False}
    error_workflow_id = os.environ.get("RESEARCH_ERROR_WORKFLOW_ID", "").strip()
    if error_workflow_id:
        settings["errorWorkflow"] = error_workflow_id

    return {
        "name": "AI Research Assistant — Advanced Autonomous Workflow",
        "active": False,
        "nodes": nodes,
        "connections": connections,
        "settings": settings,
        "pinData": {},
        "meta": {
            "templateCredsSetupCompleted": False,
            "description": (
                "Main workflow (inactive by design): env-based RESEARCH_BRIDGE_URL/ RESEARCH_DELIVERY_WEBHOOK_URL; "
                "Webhook/Form/optional Telegram + manual triggers; bounded research loop; adversarial critique feedback edge; "
                "StopAndError branches; retries/timeouts; approval gate; exports; follow-up routing; JSON validation."
            ),
        },
        "tags": [],
    }


def build_error_workflow() -> dict[str, Any]:
    format_code = """
// Why Code: formats n8n Error Trigger payload into a compact, safe log record.
const data = $input.first()?.json ?? {};
const execution = data.execution || {};
const workflow = data.workflow || {};
const error = execution.error || data.error || {};
return [{
  json: {
    handler: 'ai-research-assistant-error-workflow',
    failed_workflow_id: workflow.id || '',
    failed_workflow_name: workflow.name || '',
    execution_id: execution.id || '',
    execution_url: execution.url || '',
    last_node_executed: execution.lastNodeExecuted || '',
    error_message: String(error.message || data.error_message || 'unknown error').slice(0, 1000),
    error_stack: String(error.stack || '').slice(0, 2000),
    failed_at: new Date().toISOString(),
  },
}];
""".strip()
    nodes = [
        {
            "parameters": {},
            "type": "n8n-nodes-base.errorTrigger",
            "typeVersion": 1,
            "position": [0, 0],
            "id": nid("error-trigger"),
            "name": "Error Trigger",
            "notes": "Workflow-level Error Trigger: fires when the main workflow fails. Set this workflow as the main workflow's errorWorkflow.",
            "notesInFlow": True,
        },
        {
            "parameters": {"jsCode": format_code, "mode": "runOnceForAllItems"},
            "type": "n8n-nodes-base.code",
            "typeVersion": 2,
            "position": [220, 0],
            "id": nid("code/format-error"),
            "name": "Format Workflow Error (new)",
            "notes": "Why Code: normalises Error Trigger payload (execution/workflow/error) for logs without exposing secrets.",
            "notesInFlow": True,
        },
    ]
    return {
        "name": "AI Research Assistant — Error Workflow (new)",
        "active": False,
        "nodes": nodes,
        "connections": {"Error Trigger": {"main": main_to("Format Workflow Error (new)")}},
        "settings": {"executionOrder": "v1", "availableInMCP": False},
        "pinData": {},
        "meta": {
            "templateCredsSetupCompleted": False,
            "description": "NEW: Error Trigger workflow to capture failures from the main research workflow.",
        },
        "tags": [],
    }


def main() -> int:
    workflow = build()
    OUT.write_text(json.dumps(workflow, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    error_workflow = build_error_workflow()
    OUT_ERROR.write_text(json.dumps(error_workflow, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(
        f"Wrote {OUT} ({len(workflow['nodes'])} nodes, {len(workflow['connections'])} connection sources)\n"
        f"Wrote {OUT_ERROR} ({len(error_workflow['nodes'])} nodes)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
