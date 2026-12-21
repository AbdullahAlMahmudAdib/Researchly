"""Researchly — AI-Powered Autonomous Research Assistant.

The engine itself lives in the existing top-level modules (``advanced_research``,
``llm_adapter``, ``run_store``, ``mcp_server`` and friends). This package adds the
user-facing product layer: configuration, the setup wizard, the ``researchly``
CLI, the doctor, and AI-harness integrations. It deliberately does not
re-implement the research engine.
"""

from __future__ import annotations

__version__ = "2.0.1"

PRODUCT_NAME = "Researchly"
PRODUCT_TAGLINE = "AI-Powered Autonomous Research Assistant"
MCP_SERVER_NAME = "Researchly"

__all__ = ["MCP_SERVER_NAME", "PRODUCT_NAME", "PRODUCT_TAGLINE", "__version__"]
