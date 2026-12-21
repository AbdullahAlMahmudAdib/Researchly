"""Static validation tests for the upgraded n8n workflow JSON."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

WORKFLOW = ROOT / "workflows" / "ai-research-assistant-advanced-workflow.json"


class AdvancedWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.raw = WORKFLOW.read_text(encoding="utf-8")
        cls.workflow = json.loads(cls.raw)
        cls.nodes = {node["name"]: node for node in cls.workflow["nodes"]}

    def test_inactive_and_has_required_nodes(self) -> None:
        self.assertFalse(self.workflow["active"])
        for name in (
            "Research Request (edit values)",
            "Validate Input JSON",
            "1 · Start (Recall + Plan)",
            "Planned Queries?",
            "2 · Research Step (bounded loop)",
            "Continue Research Loop?",
            "Has Sources?",
            "3 · Verify Claims",
            "4 · Final Critique",
            "5 · Write Report",
            "6 · Save Report & Memory",
            "Follow-up Requested?",
            "7 · Answer Follow-up",
            "Validate Final JSON",
            "Error Handler (stop with detail)",
        ):
            self.assertIn(name, self.nodes)

    def test_all_urls_are_env_based_and_no_private_ips(self) -> None:
        http_nodes = [n for n in self.workflow["nodes"] if n["type"] == "n8n-nodes-base.httpRequest"]
        self.assertEqual(len(http_nodes), 10)
        for node in http_nodes:
            url = node["parameters"]["url"]
            if "$env.RESEARCH_DELIVERY_WEBHOOK_URL" in url:
                continue
            self.assertIn("$env.RESEARCH_BRIDGE_URL", url, node["name"])
        for node in http_nodes:
            url = node["parameters"]["url"]
            self.assertNotRegex(url, r"\b(?:10\.|192\.168\.|172\.(?:1[6-9]|2\d|3[01])\.)")
        self.assertNotRegex(self.raw, r"\b(?:10\.\d+\.|192\.168\.|172\.(?:1[6-9]|2\d|3[01])\.)")

    def test_http_nodes_retry_only_idempotent_steps_and_route_errors(self) -> None:
        idempotent_retry = {"6 · Save Report & Memory", "7 · Answer Follow-up"}
        for node in self.workflow["nodes"]:
            if node["type"] != "n8n-nodes-base.httpRequest":
                continue
            outputs = self.workflow["connections"][node["name"]]["main"]
            if node["name"] == "NEW · Deliver to Webhook (optional)":
                self.assertEqual(node.get("onError"), "continueRegularOutput", node["name"])
                self.assertFalse(bool(node.get("retryOnFail")), node["name"])
                self.assertEqual(outputs[0][0]["node"], "NEW · Done (summary output)")
                continue
            self.assertEqual(node.get("onError"), "continueErrorOutput", node["name"])
            self.assertEqual(len(outputs), 2, node["name"])
            self.assertEqual(outputs[1][0]["node"], "Error Handler (stop with detail)")
            if node["name"] in idempotent_retry:
                self.assertTrue(node.get("retryOnFail"), node["name"])
                self.assertEqual(node.get("maxTries"), 3, node["name"])
                self.assertEqual(node.get("waitBetweenTries"), 2000, node["name"])
            else:
                self.assertFalse(bool(node.get("retryOnFail")), node["name"])
            self.assertLessEqual(node["parameters"]["options"]["timeout"], 540000, node["name"])

    def test_loop_edge_is_bounded_and_followup_is_conditional(self) -> None:
        loop_connections = self.workflow["connections"]["Continue Research Loop?"]["main"]
        self.assertEqual(loop_connections[0][0]["node"], "2 · Research Step (bounded loop)")
        self.assertEqual(loop_connections[1][0]["node"], "Has Sources?")
        condition = self.nodes["Continue Research Loop?"]["parameters"]["conditions"]["conditions"][0]["leftValue"]
        for token in ("needs_more_research", "iteration", "max_iterations", "pending_queries"):
            self.assertIn(token, condition)

        followup = self.workflow["connections"]["Follow-up Requested?"]["main"]
        self.assertEqual(followup[0][0]["node"], "7 · Answer Follow-up")
        self.assertEqual(followup[1][0]["node"], "Validate Final JSON")
        followup_expr = self.nodes["Follow-up Requested?"]["parameters"]["conditions"]["conditions"][0]["leftValue"]
        self.assertIn("follow_up", followup_expr)

    def test_json_validation_nodes_present_and_connections_valid(self) -> None:
        code_names = {node["name"] for node in self.workflow["nodes"] if node["type"] == "n8n-nodes-base.code"}
        self.assertIn("Validate Input JSON", code_names)
        self.assertIn("Validate Final JSON", code_names)
        self.assertIn("JSON.parse", self.nodes["Validate Final JSON"]["parameters"]["jsCode"])
        self.assertEqual(self.nodes["Error Handler (stop with detail)"]["type"], "n8n-nodes-base.stopAndError")
        names = set(self.nodes)
        for source, connections in self.workflow["connections"].items():
            self.assertIn(source, names)
            for branch in connections["main"]:
                for link in branch:
                    self.assertIn(link["node"], names)
        self.assertNotIn("credentials", self.raw)

    def test_triggers_error_workflow_and_new_edges(self) -> None:
        types = {node["type"] for node in self.workflow["nodes"]}
        for expected in (
            "n8n-nodes-base.webhook",
            "n8n-nodes-base.formTrigger",
            "n8n-nodes-base.telegramTrigger",
            "n8n-nodes-base.stopAndError",
        ):
            self.assertIn(expected, types)
        names = set(self.nodes)
        self.assertIn("NEW · Webhook Trigger (dynamic input)", names)
        self.assertIn("NEW · Form Trigger (dynamic input)", names)
        self.assertTrue(self.nodes["NEW · Telegram Trigger (optional, disabled)"]["disabled"])
        critique_edges = self.workflow["connections"]["Critique Feedback Needed? (new)"]["main"]
        self.assertEqual(critique_edges[0][0]["node"], "2 · Research Step (bounded loop)")
        self.assertEqual(critique_edges[1][0]["node"], "Approval Required? (new)")
        delivery_edges = self.workflow["connections"]["Delivery Configured? (new)"]["main"]
        self.assertEqual(delivery_edges[0][0]["node"], "NEW · Deliver to Webhook (optional)")
        self.assertEqual(delivery_edges[1][0]["node"], "NEW · Done (summary output)")
        self.assertIn("n8n-nodes-base.wait", types)
        for name in (
            "Paused for Approval? (new)",
            "Wait for Approval (form · new)",
            "Approval Request (new)",
            "Approval Decision (new)",
            "Approval Granted? (new)",
            "Resume Approved Run (new)",
            "Approval Closed (new)",
        ):
            self.assertIn(name, names)
        input_code = self.nodes["Validate Input JSON"]["parameters"]["jsCode"]
        self.assertIn("run_id", input_code)
        self.assertIn("follow_up_id", input_code)
        self.assertIn("topic.length > 2000", input_code)
        approval_code = self.nodes["Approval Request (new)"]["parameters"]["jsCode"]
        self.assertIn("'Decision'", approval_code)
        self.assertIn("Edited queries (one per line or comma separated)", approval_code)
        self.assertIn("'expire'", approval_code)
        self.assertIn("submittedAt", approval_code)
        self.assertIn("Fail closed", approval_code)
        self.assertIn("'field-0'", approval_code)
        self.assertIn("'field-1'", approval_code)
        self.assertIn("'field-2'", approval_code)
        wait_params = self.nodes["Wait for Approval (form · new)"]["parameters"]
        self.assertEqual(wait_params["resume"], "form")
        self.assertTrue(wait_params["limitWaitTime"])
        self.assertEqual(wait_params["limitType"], "afterTimeInterval")
        self.assertEqual(wait_params["resumeUnit"], "hours")
        self.assertGreaterEqual(int(wait_params["resumeAmount"]), 1)
        input_code = self.nodes["Validate Input JSON"]["parameters"]["jsCode"]
        self.assertIn("max_iterations must be an integer between 1 and 5", input_code)
        self.assertIn("depth must be one of quick, standard, deep", input_code)
        set_params = str(self.nodes["Research Request (edit values)"]["parameters"])
        self.assertIn("Research topic", set_params)
        self.assertIn("Max iterations (1-5)", set_params)
        self.assertIn("Require human approval before report/save", set_params)
        self.assertIn("['true','1','yes','on']", set_params)
        form_fields = self.nodes["NEW · Form Trigger (dynamic input)"]["parameters"]["formFields"]["values"]
        approval_field = next(f for f in form_fields if f.get("fieldName") == "require_human_approval")
        self.assertEqual(approval_field["fieldType"], "checkbox")
        self.assertTrue(approval_field.get("fieldOptions", {}).get("values"))
        self.assertIn(").topic ?? ", set_params)
        self.assertNotIn(").topic || ", set_params)

    def test_error_workflow_file_is_valid(self) -> None:
        error_path = ROOT / "workflows" / "ai-research-assistant-error-workflow.json"
        raw = error_path.read_text(encoding="utf-8")
        error_workflow = json.loads(raw)
        self.assertFalse(error_workflow["active"])
        types = {node["type"] for node in error_workflow["nodes"]}
        self.assertIn("n8n-nodes-base.errorTrigger", types)
        self.assertIn("n8n-nodes-base.code", types)
        self.assertNotRegex(raw, r"\b(?:10\.\d+\.|192\.168\.|172\.(?:1[6-9]|2\d|3[01])\.)")

    def test_no_hardcoded_credentials(self) -> None:
        self.assertNotRegex(self.raw, r"(api[_-]?key|password|bearer\s+[A-Za-z0-9]|secret\s*[:=])")
        self.assertNotIn("@", self.raw)


if __name__ == "__main__":
    unittest.main()
