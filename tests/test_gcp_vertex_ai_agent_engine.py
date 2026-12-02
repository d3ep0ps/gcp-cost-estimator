# SPDX-License-Identifier: Apache-2.0

import pytest

from gcp_cost_estimator.core.model import ResourceModel
from gcp_cost_estimator.core.validate import validate_resource_model

# ==========================================
# Validation & Normalisation Tests
# ==========================================


def test_validate_agent_engine_valid_europe_west4() -> None:
    model = ResourceModel(
        resources=[
            {
                "provider": "gcp",
                "resource_id": "agent-ew4",
                "service": "vertex_ai",
                "kind": "vertex_ai_agent_engine",
                "region": "europe-west4",
                "attributes": {
                    "vcpu": 1.0,
                    "memory_gib": 4.0,
                    "min_instances": 0,
                    "max_instances": 3,
                },
                "usage": {
                    "active_hours_per_month": 100.0,
                    "storage_gib": 1.0,
                },
            }
        ]
    )
    result = validate_resource_model(model)
    assert result["valid"] is True
    assert result["errors"] == []
    assert result["warnings"] == []
    # Validation must NOT add to unpriced so estimate_infrastructure runs SKU mapping.
    assert result["unpriced"] == []


@pytest.mark.parametrize(
    "region",
    ["europe-west4", "us-central1", "europe-west1", "asia-northeast1"],
)
def test_validate_agent_engine_known_regions_no_warning(region: str) -> None:
    model = ResourceModel(
        resources=[
            {
                "provider": "gcp",
                "resource_id": f"agent-{region}",
                "service": "vertex_ai",
                "kind": "vertex_ai_agent_engine",
                "region": region,
            }
        ]
    )
    result = validate_resource_model(model)
    assert result["valid"] is True
    assert result["warnings"] == []


def test_validate_agent_engine_unknown_region_warns() -> None:
    model = ResourceModel(
        resources=[
            {
                "provider": "gcp",
                "resource_id": "agent-unknown-reg",
                "service": "vertex_ai",
                "kind": "vertex_ai_agent_engine",
                "region": "antarctica-south1",
            }
        ]
    )
    result = validate_resource_model(model)
    assert result["valid"] is True
    assert any("antarctica-south1" in w for w in result["warnings"])


@pytest.mark.parametrize(
    ("attributes", "usage", "expected_substr"),
    [
        ({"vcpu": 0}, {}, "vcpu"),
        ({"vcpu": -1}, {}, "vcpu"),
        ({"vcpu": "not-a-number"}, {}, "vcpu"),
        ({"memory_gib": 0}, {}, "memory_gib"),
        ({"memory_gib": -2.5}, {}, "memory_gib"),
        ({"memory_gib": "invalid"}, {}, "memory_gib"),
        ({}, {"active_hours_per_month": -10}, "active_hours_per_month"),
        ({}, {"runtime_hours_per_month": -1}, "runtime_hours_per_month"),
        ({}, {"storage_gib": -0.5}, "storage_gib"),
        ({}, {"session_read_ops_per_month": -5}, "session_read_ops_per_month"),
        ({}, {"agent_gateway_calls_per_month": -1}, "agent_gateway_calls_per_month"),
        ({"min_instances": -1}, {}, "min_instances"),
        ({"min_instances": 4, "max_instances": 2}, {}, "min_instances"),
        ({"max_instances": 0}, {}, "max_instances"),
    ],
)
def test_validate_agent_engine_invalid_values_error(
    attributes: dict[str, object],
    usage: dict[str, object],
    expected_substr: str,
) -> None:
    model = ResourceModel(
        resources=[
            {
                "provider": "gcp",
                "resource_id": "agent-bad",
                "service": "vertex_ai",
                "kind": "vertex_ai_agent_engine",
                "region": "europe-west4",
                "attributes": attributes,
                "usage": usage,
            }
        ]
    )
    result = validate_resource_model(model)
    assert result["valid"] is False
    assert any("agent-bad" in err and expected_substr in err for err in result["errors"])


def test_normalize_agent_engine_region_and_k8s_quantities() -> None:
    model = ResourceModel(
        resources=[
            {
                "provider": "gcp",
                "resource_id": "agent-k8s",
                "service": "vertex_ai",
                "kind": "vertex_ai_agent_engine",
                "region": "EUROPE-WEST4",
                "attributes": {
                    "location": "EUROPE-WEST4",
                    "cpu": "2000m",
                    "memory": "4Gi",
                },
            }
        ]
    )
    result = validate_resource_model(model)
    assert result["valid"] is True
    norm = result["normalized_model"]
    assert norm is not None
    res = norm.resources[0]
    assert res.region == "europe-west4"
    assert res.attributes["location"] == "europe-west4"
    assert res.attributes["vcpu"] == pytest.approx(2.0)
    assert res.attributes["memory_gib"] == pytest.approx(4.0)


def test_normalize_agent_engine_applies_adr014_defaults_serverless() -> None:
    model = ResourceModel(
        resources=[
            {
                "provider": "gcp",
                "resource_id": "agent-defaults",
                "service": "vertex_ai",
                "kind": "vertex_ai_agent_engine",
                "region": "europe-west4",
            }
        ]
    )
    result = validate_resource_model(model)
    assert result["valid"] is True
    norm = result["normalized_model"]
    assert norm is not None
    res = norm.resources[0]
    assert res.attributes["vcpu"] == pytest.approx(1.0)
    assert res.attributes["memory_gib"] == pytest.approx(4.0)
    assert res.attributes["min_instances"] == 0
    assert res.usage["active_hours_per_month"] == pytest.approx(100.0)
    assert res.usage["storage_gib"] == pytest.approx(1.0)
    assert any("vcpu" in a for a in res.assumptions)
    assert any("memory_gib" in a for a in res.assumptions)
    assert any("active_hours_per_month" in a for a in res.assumptions)
    assert any("storage_gib" in a for a in res.assumptions)


def test_normalize_agent_engine_min_instances_defaults_to_730_hours() -> None:
    model = ResourceModel(
        resources=[
            {
                "provider": "gcp",
                "resource_id": "agent-warm",
                "service": "vertex_ai",
                "kind": "vertex_ai_agent_engine",
                "region": "europe-west4",
                "attributes": {"min_instances": 1},
            }
        ]
    )
    result = validate_resource_model(model)
    assert result["valid"] is True
    norm = result["normalized_model"]
    assert norm is not None
    res = norm.resources[0]
    assert res.usage["active_hours_per_month"] == pytest.approx(730.0)
    assert any("730" in a for a in res.assumptions)


def test_normalize_agent_engine_honors_runtime_hours_override() -> None:
    model = ResourceModel(
        resources=[
            {
                "provider": "gcp",
                "resource_id": "agent-runtime-override",
                "service": "vertex_ai",
                "kind": "vertex_ai_agent_engine",
                "region": "europe-west4",
                "usage": {"runtime_hours_per_month": 250.0},
            }
        ]
    )
    result = validate_resource_model(model)
    assert result["valid"] is True
    norm = result["normalized_model"]
    assert norm is not None
    res = norm.resources[0]
    assert res.usage["active_hours_per_month"] == pytest.approx(250.0)
