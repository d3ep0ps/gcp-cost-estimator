# SPDX-License-Identifier: Apache-2.0
"""SKU mapper for Vertex AI inference endpoints and Agent Engine (Agent Platform).

Pricing sources:
- Inference endpoints: https://cloud.google.com/vertex-ai/pricing (verified 2026-06-15)
- Agent Engine / Agent Platform: https://cloud.google.com/gemini-enterprise-agent-platform/pricing
  (verified 2026-12-02)
"""

from __future__ import annotations

import sqlite3
from typing import Any

from gcp_cost_estimator.core.model import Resource

HOURS_PER_MONTH = 730

# Agent Platform active global SKUs
# Source: https://cloud.google.com/gemini-enterprise-agent-platform/pricing (verified 2026-12-02)
_AGENT_PLATFORM_COMPUTE_SKU = "D4E0-46FF-A0E0"
_AGENT_PLATFORM_COMPUTE_DESC = "Agent Platform Compute"
_AGENT_PLATFORM_MEMORY_SKU = "8184-BF16-D3F4"
_AGENT_PLATFORM_MEMORY_DESC = "Agent Platform Memory"
_AGENT_PLATFORM_STORAGE_SKU = "1B9B-8D66-DD5E"
_AGENT_PLATFORM_STORAGE_DESC = "Agent Platform Storage"

# Operation-to-compute conversion factors (vCPU-hours per operation/call)
_READ_OPS_PER_VCPU_HOUR = 3_000_000.0
_WRITE_OPS_PER_VCPU_HOUR = 1_000_000.0
_GATEWAY_CALLS_PER_VCPU_HOUR = 15_000.0
_GOVERNANCE_EVALS_PER_VCPU_HOUR = 15_000.0

# Per-node-hour rates for N1 prediction machines, us-central1
# Source: https://cloud.google.com/vertex-ai/pricing, verified 2026-06-15
_N1_PREDICTION_RATES: dict[str, float] = {
    "n1-standard-2": 0.1095,
    "n1-standard-4": 0.2190,
    "n1-standard-8": 0.4380,
    "n1-standard-16": 0.8760,
    "n1-highmem-2": 0.1370,
    "n1-highmem-4": 0.2740,
    "n1-highmem-8": 0.5480,
}
_DEFAULT_MACHINE_TYPE = "n1-standard-2"
_DEFAULT_NODE_COUNT = 1


def map_vertex_ai_endpoint(
    resource: Resource,
    cursor: sqlite3.Cursor,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Map google_vertex_ai_endpoint to SKU line items.

    Returns (mappings, unpriced).
    """
    mappings: list[dict[str, Any]] = []
    unpriced: list[dict[str, Any]] = []

    region = resource.region
    if region is None:
        return mappings, unpriced

    attrs = resource.attributes
    dedicated = attrs.get("dedicated_endpoint_enabled", False)

    # Both dedicated and shared endpoints have traffic-dependent inference costs that are unpriced
    unpriced.append(
        {
            "resource_id": resource.resource_id,
            "reason": (
                "Vertex AI inference traffic costs (per-prediction) are not estimable "
                "from Terraform IaC; depends on deployed model and request volume. "
                "Source: https://cloud.google.com/vertex-ai/pricing#prediction-and-explanation"
            ),
        }
    )

    if not dedicated:
        unpriced.insert(
            0,
            {
                "resource_id": resource.resource_id,
                "reason": (
                    "Vertex AI shared endpoint: no idle infrastructure cost. "
                    "Inference billed per request based on deployed model machine type "
                    "(not in IaC)."
                ),
            },
        )
        return mappings, unpriced

    # Dedicated endpoint: compute node hours cost
    machine_type = attrs.get("machine_type", _DEFAULT_MACHINE_TYPE)
    node_count = int(attrs.get("node_count", _DEFAULT_NODE_COUNT))
    hours = float(resource.usage.get("runtime_hours_per_month", HOURS_PER_MONTH))

    cursor.execute(
        """
        SELECT sku_id, unit, unit_price
        FROM pricing_cache
        WHERE provider = 'gcp' AND region = ? AND description LIKE ?
        """,
        (region, f"%Vertex AI%Prediction%{machine_type}%"),
    )
    rows = cursor.fetchall()

    if rows:
        sku_id, unit, unit_price = rows[0]
    else:
        sku_id = f"SKU-VERTEXAI-PREDICTION-{machine_type.upper()}"
        unit = "node-hour"
        unit_price = _N1_PREDICTION_RATES.get(
            machine_type, _N1_PREDICTION_RATES[_DEFAULT_MACHINE_TYPE]
        )

    qty = node_count * hours * resource.quantity
    mappings.append(
        {
            "sku_id": sku_id,
            "component": "compute",
            "unit": unit,
            "unit_price": unit_price,
            "qty": qty,
        }
    )

    return mappings, unpriced


def _lookup_global_agent_platform_sku(
    cursor: sqlite3.Cursor,
    sku_id: str,
    description: str,
) -> tuple[str, str, float] | None:
    """Look up a priced global Agent Platform SKU by exact ID, then description fallback."""
    cursor.execute(
        """
        SELECT sku_id, unit, unit_price
        FROM pricing_cache
        WHERE provider = 'gcp' AND region = 'global' AND sku_id = ? AND unit_price > 0
        """,
        (sku_id,),
    )
    row = cursor.fetchone()
    if row:
        return (str(row[0]), str(row[1]), float(row[2]))

    cursor.execute(
        """
        SELECT sku_id, unit, unit_price
        FROM pricing_cache
        WHERE provider = 'gcp' AND region = 'global' AND description = ? AND unit_price > 0
        """,
        (description,),
    )
    row = cursor.fetchone()
    if row:
        return (str(row[0]), str(row[1]), float(row[2]))
    return None


def _compute_operation_vcpu_hours(usage: dict[str, Any], attrs: dict[str, Any]) -> float:
    """Convert Sessions, Memory Bank, Skill Registry, Gateway & Governance ops to vCPU-hours."""

    def _val(key: str) -> float:
        return float(usage.get(key, attrs.get(key, 0.0)))

    read_ops = (
        _val("session_read_ops_per_month")
        + _val("memory_bank_read_ops_per_month")
        + _val("skill_registry_read_ops_per_month")
    )
    write_ops = (
        _val("session_write_ops_per_month")
        + _val("memory_bank_write_ops_per_month")
        + _val("skill_registry_write_ops_per_month")
    )
    gateway_calls = _val("agent_gateway_calls_per_month")
    governance_evals = _val("semantic_governance_evals_per_month")

    return (
        read_ops / _READ_OPS_PER_VCPU_HOUR
        + write_ops / _WRITE_OPS_PER_VCPU_HOUR
        + gateway_calls / _GATEWAY_CALLS_PER_VCPU_HOUR
        + governance_evals / _GOVERNANCE_EVALS_PER_VCPU_HOUR
    )


def map_vertex_ai_agent_engine(
    resource: Resource,
    cursor: sqlite3.Cursor,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Map Vertex AI Agent Engine (google_vertex_ai_reasoning_engine) to global Agent Platform SKUs.

    Note: Uses components 'compute', 'memory', 'storage', and 'operations' (not 'vcpu'/'ram')
    so core/calc.py bills the exact vCPU-h, GiB-h, GiB-mo, and converted op quantities directly.
    """
    mappings: list[dict[str, Any]] = []
    unpriced: list[dict[str, Any]] = []

    if resource.region is None:
        return mappings, unpriced

    attrs = resource.attributes
    usage = resource.usage

    vcpu = float(attrs.get("vcpu", 1.0))
    memory_gib = float(attrs.get("memory_gib", 4.0))
    min_instances = int(attrs.get("min_instances", 0))

    default_hours = float(HOURS_PER_MONTH) if min_instances >= 1 else 100.0
    active_hours = float(
        usage.get(
            "active_hours_per_month",
            usage.get(
                "runtime_hours_per_month",
                attrs.get("active_hours_per_month", default_hours),
            ),
        )
    )
    billed_hours = (
        max(active_hours, float(min_instances) * HOURS_PER_MONTH)
        if min_instances >= 1
        else active_hours
    )
    storage_gib = float(usage.get("storage_gib", attrs.get("storage_gib", 1.0)))
    ops_vcpu_hours = _compute_operation_vcpu_hours(usage, attrs)

    compute_qty = vcpu * billed_hours * resource.quantity
    memory_qty = memory_gib * billed_hours * resource.quantity
    storage_qty = storage_gib * resource.quantity
    ops_qty = ops_vcpu_hours * resource.quantity

    compute_sku = _lookup_global_agent_platform_sku(
        cursor, _AGENT_PLATFORM_COMPUTE_SKU, _AGENT_PLATFORM_COMPUTE_DESC
    )
    if compute_qty > 0 or ops_qty > 0:
        if compute_sku:
            c_sku_id, c_unit, c_price = compute_sku
            if compute_qty > 0:
                mappings.append(
                    {
                        "sku_id": c_sku_id,
                        "component": "compute",
                        "unit": c_unit,
                        "unit_price": c_price,
                        "qty": compute_qty,
                    }
                )
            if ops_qty > 0:
                mappings.append(
                    {
                        "sku_id": c_sku_id,
                        "component": "operations",
                        "unit": c_unit,
                        "unit_price": c_price,
                        "qty": ops_qty,
                    }
                )
        else:
            unpriced.append(
                {
                    "resource_id": resource.resource_id,
                    "reason": (
                        f"Missing priced global SKU '{_AGENT_PLATFORM_COMPUTE_SKU}' "
                        f"({_AGENT_PLATFORM_COMPUTE_DESC}) in pricing_cache. "
                        "Run refresh_pricing_cache(force=True)."
                    ),
                }
            )

    if memory_qty > 0:
        memory_sku = _lookup_global_agent_platform_sku(
            cursor, _AGENT_PLATFORM_MEMORY_SKU, _AGENT_PLATFORM_MEMORY_DESC
        )
        if memory_sku:
            m_sku_id, m_unit, m_price = memory_sku
            mappings.append(
                {
                    "sku_id": m_sku_id,
                    "component": "memory",
                    "unit": m_unit,
                    "unit_price": m_price,
                    "qty": memory_qty,
                }
            )
        else:
            unpriced.append(
                {
                    "resource_id": resource.resource_id,
                    "reason": (
                        f"Missing priced global SKU '{_AGENT_PLATFORM_MEMORY_SKU}' "
                        f"({_AGENT_PLATFORM_MEMORY_DESC}) in pricing_cache. "
                        "Run refresh_pricing_cache(force=True)."
                    ),
                }
            )

    if storage_qty > 0:
        storage_sku = _lookup_global_agent_platform_sku(
            cursor, _AGENT_PLATFORM_STORAGE_SKU, _AGENT_PLATFORM_STORAGE_DESC
        )
        if storage_sku:
            s_sku_id, s_unit, s_price = storage_sku
            mappings.append(
                {
                    "sku_id": s_sku_id,
                    "component": "storage",
                    "unit": s_unit,
                    "unit_price": s_price,
                    "qty": storage_qty,
                }
            )
        else:
            unpriced.append(
                {
                    "resource_id": resource.resource_id,
                    "reason": (
                        f"Missing priced global SKU '{_AGENT_PLATFORM_STORAGE_SKU}' "
                        f"({_AGENT_PLATFORM_STORAGE_DESC}) in pricing_cache. "
                        "Run refresh_pricing_cache(force=True)."
                    ),
                }
            )

    unpriced.append(
        {
            "resource_id": resource.resource_id,
            "reason": (
                "Vertex AI Agent Engine: LLM inference tokens (e.g., Gemini calls) and "
                "Memory Bank embedding tokens are billed separately under their respective "
                "model SKUs. "
                "Source: https://cloud.google.com/gemini-enterprise-agent-platform/pricing"
            ),
        }
    )

    return mappings, unpriced
