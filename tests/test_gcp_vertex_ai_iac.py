# SPDX-License-Identifier: Apache-2.0

from pathlib import Path

from gcp_cost_estimator.core.iac.terraform_hcl import TerraformHclParser
from gcp_cost_estimator.core.iac.terraform_plan import TerraformPlanParser


def test_hcl_parses_google_vertex_ai_endpoint() -> None:
    parser = TerraformHclParser()
    model = parser.parse("tests/fixtures/terraform")

    # Dedicated endpoint
    dedicated = next(
        r for r in model.resources if r.resource_id == "google_vertex_ai_endpoint.dedicated"
    )
    assert dedicated.provider == "gcp"
    assert dedicated.service == "vertex_ai"
    assert dedicated.kind == "vertex_ai_endpoint"
    assert dedicated.region == "us-central1"
    assert dedicated.attributes["dedicated_endpoint_enabled"] is True

    # Shared endpoint
    shared = next(r for r in model.resources if r.resource_id == "google_vertex_ai_endpoint.shared")
    assert shared.provider == "gcp"
    assert shared.service == "vertex_ai"
    assert shared.kind == "vertex_ai_endpoint"
    assert shared.region == "us-central1"
    assert shared.attributes.get("dedicated_endpoint_enabled", False) is False


def test_plan_json_resolves_google_vertex_ai_endpoint() -> None:
    parser = TerraformPlanParser()
    model = parser.parse("tests/fixtures/terraform/vertex_ai_plan.json")

    # Dedicated endpoint
    dedicated = next(
        r for r in model.resources if r.resource_id == "google_vertex_ai_endpoint.dedicated"
    )
    assert dedicated.provider == "gcp"
    assert dedicated.service == "vertex_ai"
    assert dedicated.kind == "vertex_ai_endpoint"
    assert dedicated.region == "us-central1"
    assert dedicated.attributes["dedicated_endpoint_enabled"] is True

    # Shared endpoint
    shared = next(r for r in model.resources if r.resource_id == "google_vertex_ai_endpoint.shared")
    assert shared.provider == "gcp"
    assert shared.service == "vertex_ai"
    assert shared.kind == "vertex_ai_endpoint"
    assert shared.region == "us-central1"
    assert shared.attributes.get("dedicated_endpoint_enabled", False) is False


def test_hcl_parses_google_vertex_ai_reasoning_engine() -> None:
    parser = TerraformHclParser()
    model = parser.parse("tests/fixtures/terraform")

    agent = next(
        r for r in model.resources if r.resource_id == "google_vertex_ai_reasoning_engine.agent"
    )
    assert agent.provider == "gcp"
    assert agent.service == "vertex_ai"
    assert agent.kind == "vertex_ai_agent_engine"
    assert agent.region == "europe-west4"
    assert agent.attributes["vcpu"] == 2.0
    assert agent.attributes["memory_gib"] == 4.0
    assert agent.attributes["min_instances"] == 1
    assert agent.attributes["max_instances"] == 4
    assert agent.attributes["agent_framework"] == "google-adk"

    minimal = next(
        r
        for r in model.resources
        if r.resource_id == "google_vertex_ai_reasoning_engine.minimal_agent"
    )
    assert minimal.provider == "gcp"
    assert minimal.service == "vertex_ai"
    assert minimal.kind == "vertex_ai_agent_engine"
    assert minimal.region == "us-central1"


def test_plan_json_resolves_google_vertex_ai_reasoning_engine() -> None:
    parser = TerraformPlanParser()
    model = parser.parse("tests/fixtures/terraform/vertex_ai_agent_engine_plan.json")

    agent = next(
        r for r in model.resources if r.resource_id == "google_vertex_ai_reasoning_engine.agent"
    )
    assert agent.provider == "gcp"
    assert agent.service == "vertex_ai"
    assert agent.kind == "vertex_ai_agent_engine"
    assert agent.region == "europe-west4"
    assert agent.attributes["vcpu"] == 2.0
    assert agent.attributes["memory_gib"] == 4.0
    assert agent.attributes["min_instances"] == 1
    assert agent.attributes["max_instances"] == 4

    minimal = next(
        r
        for r in model.resources
        if r.resource_id == "google_vertex_ai_reasoning_engine.minimal_agent"
    )
    assert minimal.provider == "gcp"
    assert minimal.service == "vertex_ai"
    assert minimal.kind == "vertex_ai_agent_engine"
    assert minimal.region == "us-central1"


def test_hcl_reasoning_engine_unresolved_vars_records_assumptions(tmp_path: Path) -> None:
    tf_file = tmp_path / "main.tf"
    tf_file.write_text(
        """
resource "google_vertex_ai_reasoning_engine" "agent" {
  display_name = "var-agent"
  region       = "europe-west4"
  spec {
    deployment_spec {
      min_instances = var.min_instances
      resource_limits = {
        cpu    = var.cpu
        memory = var.memory
      }
    }
  }
}
""",
        encoding="utf-8",
    )
    parser = TerraformHclParser()
    model = parser.parse(str(tmp_path))
    agent = model.resources[0]
    assert agent.service == "vertex_ai"
    assert agent.kind == "vertex_ai_agent_engine"
    assert any("min_instances" in a for a in agent.assumptions)
    assert any("cpu" in a for a in agent.assumptions)
    assert any("memory" in a for a in agent.assumptions)
