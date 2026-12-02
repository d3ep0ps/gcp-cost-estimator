# SPDX-License-Identifier: Apache-2.0

import json
import sqlite3
from pathlib import Path

import pytest

from gcp_cost_estimator.core.advisory import find_unpriced
from gcp_cost_estimator.core.compare import compare_regions
from gcp_cost_estimator.core.model import ResourceModel
from gcp_cost_estimator.core.pricing.cache import init_db, update_cache
from gcp_cost_estimator.core.service import estimate_infrastructure
from gcp_cost_estimator.core.validate import validate_resource_model


@pytest.fixture
def populated_agent_engine_db(temp_db_path: str) -> str:
    """Pre-populate a temporary cache database with Agent Platform SKU fixtures."""
    conn = sqlite3.connect(temp_db_path)
    init_db(conn)
    conn.close()

    with Path("tests/fixtures/vertex_ai_agent_engine_skus.json").open() as f:
        mock_skus = json.load(f)

    mock_skus = [s for s in mock_skus if s["sku_id"] != "METADATA-CITATION"]
    update_cache(temp_db_path, "gcp", mock_skus, "2026-12-02T10:00:00Z")
    return temp_db_path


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


# ==========================================
# SKU Mapping & Known-Answer Cost Tests
# ==========================================


def test_agent_engine_known_answer_100h_cost(populated_agent_engine_db: str) -> None:
    """1 vCPU + 4 GiB x 100 hrs + 1 GiB storage = $8.50 + $3.60 + $0.30 = $12.40/mo."""
    model = ResourceModel(
        resources=[
            {
                "provider": "gcp",
                "resource_id": "agent-100h",
                "service": "vertex_ai",
                "kind": "vertex_ai_agent_engine",
                "region": "europe-west4",
                "attributes": {"vcpu": 1.0, "memory_gib": 4.0},
                "usage": {"active_hours_per_month": 100.0, "storage_gib": 1.0},
            }
        ]
    )
    est = estimate_infrastructure(populated_agent_engine_db, model)
    assert est.monthly_total == pytest.approx(12.40, abs=1e-6)
    by_comp = {li.component: li for li in est.line_items}
    assert set(by_comp) == {"compute", "memory", "storage"}
    assert by_comp["compute"].sku_id == "D4E0-46FF-A0E0"
    assert by_comp["compute"].qty == pytest.approx(100.0)
    assert by_comp["compute"].monthly_cost == pytest.approx(8.50, abs=1e-6)
    assert by_comp["memory"].sku_id == "8184-BF16-D3F4"
    assert by_comp["memory"].qty == pytest.approx(400.0)
    assert by_comp["memory"].monthly_cost == pytest.approx(3.60, abs=1e-6)
    assert by_comp["storage"].sku_id == "1B9B-8D66-DD5E"
    assert by_comp["storage"].qty == pytest.approx(1.0)
    assert by_comp["storage"].monthly_cost == pytest.approx(0.30, abs=1e-6)
    assert any(
        "llm inference tokens" in u.reason.lower() and "embedding tokens" in u.reason.lower()
        for u in est.unpriced
    )


def test_agent_engine_known_answer_730h_cost(populated_agent_engine_db: str) -> None:
    """1 vCPU + 4 GiB x 730 hrs + 5 GiB storage = $62.05 + $26.28 + $1.50 = $89.83/mo."""
    model = ResourceModel(
        resources=[
            {
                "provider": "gcp",
                "resource_id": "agent-730h",
                "service": "vertex_ai",
                "kind": "vertex_ai_agent_engine",
                "region": "europe-west4",
                "attributes": {"vcpu": 1.0, "memory_gib": 4.0},
                "usage": {"active_hours_per_month": 730.0, "storage_gib": 5.0},
            }
        ]
    )
    est = estimate_infrastructure(populated_agent_engine_db, model)
    assert est.monthly_total == pytest.approx(89.83, abs=1e-6)


def test_agent_engine_operation_to_compute_conversions(populated_agent_engine_db: str) -> None:
    """Verify Sessions/Memory Bank/Skill Registry ops and Gateway/Governance calls bill vCPU-h."""
    model = ResourceModel(
        resources=[
            {
                "provider": "gcp",
                "resource_id": "agent-ops",
                "service": "vertex_ai",
                "kind": "vertex_ai_agent_engine",
                "region": "europe-west4",
                "attributes": {"vcpu": 1.0, "memory_gib": 4.0},
                "usage": {
                    "active_hours_per_month": 0.0,
                    "storage_gib": 0.0,
                    "session_read_ops_per_month": 3_000_000,
                    "session_write_ops_per_month": 1_000_000,
                    "memory_bank_read_ops_per_month": 3_000_000,
                    "memory_bank_write_ops_per_month": 1_000_000,
                    "skill_registry_read_ops_per_month": 3_000_000,
                    "skill_registry_write_ops_per_month": 1_000_000,
                    "agent_gateway_calls_per_month": 15_000,
                    "semantic_governance_evals_per_month": 15_000,
                },
            }
        ]
    )
    est = estimate_infrastructure(populated_agent_engine_db, model)
    # 8 operation categories * 1.0 vCPU-h each = 8.0 vCPU-h * $0.085 = $0.68
    ops_items = [li for li in est.line_items if li.component == "operations"]
    assert len(ops_items) == 1
    assert ops_items[0].sku_id == "D4E0-46FF-A0E0"
    assert ops_items[0].qty == pytest.approx(8.0, abs=1e-6)
    assert ops_items[0].monthly_cost == pytest.approx(0.68, abs=1e-6)
    assert est.monthly_total == pytest.approx(0.68, abs=1e-6)


def test_agent_engine_min_instances_warm_floor_and_quantity(
    populated_agent_engine_db: str,
) -> None:
    """Verify min_instances=2 sets warm floor of 1460h and quantity=2 doubles all quantities."""
    model = ResourceModel(
        resources=[
            {
                "provider": "gcp",
                "resource_id": "agent-warm-2",
                "service": "vertex_ai",
                "kind": "vertex_ai_agent_engine",
                "region": "europe-west4",
                "quantity": 2,
                "attributes": {"vcpu": 1.0, "memory_gib": 4.0, "min_instances": 2},
                "usage": {"active_hours_per_month": 100.0, "storage_gib": 1.0},
            }
        ]
    )
    est = estimate_infrastructure(populated_agent_engine_db, model)
    # Per resource: 1460 * 0.085 + 4 * 1460 * 0.009 + 1 * 0.30 = 124.10 + 52.56 + 0.30 = 176.96
    # Times quantity=2 -> $353.92
    assert est.monthly_total == pytest.approx(353.92, abs=1e-6)


def test_agent_engine_fails_loud_when_cache_empty_or_zero_price(temp_db_path: str) -> None:
    """Missing or $0.0 global SKUs must never invent prices; fail loud in unpriced[]."""
    conn = sqlite3.connect(temp_db_path)
    init_db(conn)
    conn.close()

    # Seed stale $0.00 rows like pre-GA cache
    stale_zero_skus = [
        {
            "provider": "gcp",
            "sku_id": "D4E0-46FF-A0E0",
            "service": "vertex ai",
            "region": "global",
            "description": "Agent Platform Compute",
            "unit": "h",
            "unit_price": 0.0,
            "sku_group": "AiPlatform",
        },
        {
            "provider": "gcp",
            "sku_id": "8184-BF16-D3F4",
            "service": "vertex ai",
            "region": "global",
            "description": "Agent Platform Memory",
            "unit": "GiBy.h",
            "unit_price": 0.0,
            "sku_group": "AiPlatform",
        },
        {
            "provider": "gcp",
            "sku_id": "1B9B-8D66-DD5E",
            "service": "vertex ai",
            "region": "global",
            "description": "Agent Platform Storage",
            "unit": "GiBy.mo",
            "unit_price": 0.0,
            "sku_group": "AiPlatform",
        },
    ]
    update_cache(temp_db_path, "gcp", stale_zero_skus, "2026-10-12T00:00:00Z")

    model = ResourceModel(
        resources=[
            {
                "provider": "gcp",
                "resource_id": "agent-stale",
                "service": "vertex_ai",
                "kind": "vertex_ai_agent_engine",
                "region": "europe-west4",
            }
        ]
    )
    est = estimate_infrastructure(temp_db_path, model)
    assert est.monthly_total == 0.0
    assert est.line_items == []
    assert any("D4E0-46FF-A0E0" in u.reason for u in est.unpriced)
    assert any("8184-BF16-D3F4" in u.reason for u in est.unpriced)
    assert any("1B9B-8D66-DD5E" in u.reason for u in est.unpriced)


def test_agent_engine_description_fallback_ignores_zero_rate_legacy_sku(
    temp_db_path: str,
) -> None:
    """Description fallback must pick unit_price > 0 and ignore $0 legacy rows."""
    conn = sqlite3.connect(temp_db_path)
    init_db(conn)
    conn.close()

    skus = [
        {
            "provider": "gcp",
            "sku_id": "B46C-7A99-5B18",
            "service": "vertex ai",
            "region": "global",
            "description": "Agent Platform Compute",
            "unit": "h",
            "unit_price": 0.0,
            "sku_group": "AiPlatform",
        },
        {
            "provider": "gcp",
            "sku_id": "ALT-COMPUTE-ID",
            "service": "vertex ai",
            "region": "global",
            "description": "Agent Platform Compute",
            "unit": "h",
            "unit_price": 0.085,
            "sku_group": "AiPlatform",
        },
        {
            "provider": "gcp",
            "sku_id": "8184-BF16-D3F4",
            "service": "vertex ai",
            "region": "global",
            "description": "Agent Platform Memory",
            "unit": "GiBy.h",
            "unit_price": 0.009,
            "sku_group": "AiPlatform",
        },
        {
            "provider": "gcp",
            "sku_id": "1B9B-8D66-DD5E",
            "service": "vertex ai",
            "region": "global",
            "description": "Agent Platform Storage",
            "unit": "GiBy.mo",
            "unit_price": 0.30,
            "sku_group": "AiPlatform",
        },
    ]
    update_cache(temp_db_path, "gcp", skus, "2026-12-02T10:00:00Z")

    model = ResourceModel(
        resources=[
            {
                "provider": "gcp",
                "resource_id": "agent-fallback",
                "service": "vertex_ai",
                "kind": "vertex_ai_agent_engine",
                "region": "europe-west4",
            }
        ]
    )
    est = estimate_infrastructure(temp_db_path, model)
    assert est.monthly_total == pytest.approx(12.40, abs=1e-6)
    compute_item = next(li for li in est.line_items if li.component == "compute")
    assert compute_item.sku_id == "ALT-COMPUTE-ID"


def test_agent_engine_find_unpriced_and_compare_regions(populated_agent_engine_db: str) -> None:
    """Verify find_unpriced surfaces LLM/embedding tokens and compare_regions works globally."""
    model = ResourceModel(
        resources=[
            {
                "provider": "gcp",
                "resource_id": "agent-multi-reg",
                "service": "vertex_ai",
                "kind": "vertex_ai_agent_engine",
                "region": "europe-west4",
                "attributes": {"vcpu": 1.0, "memory_gib": 4.0},
                "usage": {"active_hours_per_month": 100.0, "storage_gib": 1.0},
            }
        ]
    )
    gaps = find_unpriced(populated_agent_engine_db, model)
    assert any("llm inference tokens" in g["reason"].lower() for g in gaps)

    cmp_res = compare_regions(
        populated_agent_engine_db,
        model,
        ["europe-west4", "us-central1", "asia-northeast1"],
    )
    assert len(cmp_res["estimates"]) == 3
    for reg in ("europe-west4", "us-central1", "asia-northeast1"):
        assert cmp_res["estimates"][reg].monthly_total == pytest.approx(12.40, abs=1e-6)
