# SPDX-License-Identifier: Apache-2.0
"""Validation and normalisation for Vertex AI resources."""

from __future__ import annotations

import contextlib
from typing import Any

from gcp_cost_estimator.core.model import Resource
from gcp_cost_estimator.core.validation.utils import parse_k8s_quantity

_SUPPORTED_LOCATIONS = {
    "us-central1",
    "us-east1",
    "us-east4",
    "us-west1",
    "europe-west1",
    "europe-west2",
    "europe-west4",
    "asia-east1",
    "asia-northeast1",
    "asia-southeast1",
}

_AGENT_ENGINE_REGIONS = _SUPPORTED_LOCATIONS | {
    "us-west4",
    "europe-west3",
    "europe-west6",
    "europe-west9",
    "asia-south1",
    "australia-southeast1",
}

_AGENT_ENGINE_NON_NEGATIVE_USAGE_FIELDS = (
    "active_hours_per_month",
    "runtime_hours_per_month",
    "storage_gib",
    "session_read_ops_per_month",
    "session_write_ops_per_month",
    "memory_bank_read_ops_per_month",
    "memory_bank_write_ops_per_month",
    "skill_registry_read_ops_per_month",
    "skill_registry_write_ops_per_month",
    "agent_gateway_calls_per_month",
    "semantic_governance_evals_per_month",
)

_DEFAULT_AGENT_VCPU = 1.0
_DEFAULT_AGENT_MEMORY_GIB = 4.0
_DEFAULT_AGENT_STORAGE_GIB = 1.0
_DEFAULT_AGENT_SERVERLESS_HOURS = 100.0
_DEFAULT_AGENT_WARM_HOURS = 730.0


def _parse_float_spec(val: Any, is_cpu: bool | None = None) -> float | None:
    """Parse a numeric or optional Kubernetes quantity value into float."""
    if isinstance(val, bool):
        return None
    if isinstance(val, int | float):
        return float(val)
    raw = str(val).strip()
    if is_cpu is not None:
        raw = parse_k8s_quantity(raw, is_cpu=is_cpu)
    try:
        return float(raw)
    except ValueError, TypeError:
        return None


def _parse_int_spec(val: Any) -> int | None:
    """Parse a non-boolean integer specification value."""
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(val) if val.is_integer() else None
    try:
        return int(str(val).strip())
    except ValueError, TypeError:
        return None


def validate_vertex_ai_endpoint(
    r: Resource,
    _errors: list[str],
    warnings: list[str],
    unpriced: list[dict[str, Any]],
) -> None:
    """Validate a google_vertex_ai_endpoint resource."""
    dedicated = r.attributes.get("dedicated_endpoint_enabled", False)
    if not dedicated:
        unpriced.append(
            {
                "resource_id": r.resource_id,
                "reason": (
                    "Vertex AI shared endpoint: inference costs depend on deployed model "
                    "machine type and traffic, which are not declared in this Terraform resource. "
                    "See https://cloud.google.com/vertex-ai/pricing#prediction-and-explanation"
                ),
            }
        )

    loc = r.attributes.get("location", "")
    if loc and loc.lower() not in _SUPPORTED_LOCATIONS:
        warnings.append(
            f"Resource '{r.resource_id}' location '{loc}' is not in the known "
            "Vertex AI region list; pricing may fall back to us-central1 rates."
        )


def normalize_vertex_ai_endpoint(r: Resource) -> None:
    """Normalise a google_vertex_ai_endpoint resource in-place."""
    if "location" in r.attributes:
        r.attributes["location"] = str(r.attributes["location"]).lower()
    if "dedicated_endpoint_enabled" not in r.attributes:
        r.attributes["dedicated_endpoint_enabled"] = False


def validate_vertex_ai_agent_engine(
    r: Resource,
    errors: list[str],
    warnings: list[str],
    _unpriced: list[dict[str, Any]],
) -> None:
    """Validate a Vertex AI Agent Engine (google_vertex_ai_reasoning_engine) resource."""
    attrs = r.attributes
    usage = r.usage

    region = str(r.region or attrs.get("location") or "").strip().lower()
    if region and region not in _AGENT_ENGINE_REGIONS:
        warnings.append(
            f"Resource '{r.resource_id}' region '{region}' is not in the known "
            "Vertex AI Agent Engine region list; Agent Platform SKUs use global list pricing."
        )

    for field, alias, is_cpu in (("vcpu", "cpu", True), ("memory_gib", "memory", False)):
        key = field if field in attrs else (alias if alias in attrs else None)
        if key is not None:
            parsed = _parse_float_spec(attrs[key], is_cpu=is_cpu)
            if parsed is None or parsed <= 0:
                errors.append(
                    f"Resource '{r.resource_id}' {field} must be a positive number; "
                    f"got {attrs[key]!r}."
                )

    for field in _AGENT_ENGINE_NON_NEGATIVE_USAGE_FIELDS:
        val = usage[field] if field in usage else attrs.get(field)
        if val is not None:
            parsed = _parse_float_spec(val)
            if parsed is None or parsed < 0:
                errors.append(
                    f"Resource '{r.resource_id}' {field} must be a non-negative number; "
                    f"got {val!r}."
                )

    min_inst: int | None = None
    max_inst: int | None = None
    if "min_instances" in attrs and attrs["min_instances"] is not None:
        min_inst = _parse_int_spec(attrs["min_instances"])
        if min_inst is None or min_inst < 0:
            errors.append(
                f"Resource '{r.resource_id}' min_instances must be a non-negative integer; "
                f"got {attrs['min_instances']!r}."
            )
    if "max_instances" in attrs and attrs["max_instances"] is not None:
        max_inst = _parse_int_spec(attrs["max_instances"])
        if max_inst is None or max_inst < 1:
            errors.append(
                f"Resource '{r.resource_id}' max_instances must be a positive integer; "
                f"got {attrs['max_instances']!r}."
            )
    if min_inst is not None and max_inst is not None and min_inst > max_inst:
        errors.append(
            f"Resource '{r.resource_id}' min_instances ({min_inst}) cannot exceed "
            f"max_instances ({max_inst})."
        )


def normalize_vertex_ai_agent_engine(r: Resource) -> None:
    """Normalise a Vertex AI Agent Engine resource and apply ADR-014 defaults in-place."""
    attrs = r.attributes
    usage = r.usage

    if "location" in attrs and attrs["location"] is not None:
        attrs["location"] = str(attrs["location"]).strip().lower()

    # Normalize vcpu (supports K8s cpu strings via 'vcpu' or 'cpu')
    raw_vcpu = attrs.get("vcpu", attrs.get("cpu"))
    if raw_vcpu is not None:
        parsed_vcpu = _parse_float_spec(raw_vcpu, is_cpu=True)
        if parsed_vcpu is not None:
            attrs["vcpu"] = parsed_vcpu
    else:
        attrs["vcpu"] = _DEFAULT_AGENT_VCPU
        r.assumptions.append(f"Defaulted Agent Engine vcpu to {_DEFAULT_AGENT_VCPU}.")

    # Normalize memory_gib (supports K8s memory strings via 'memory_gib' or 'memory')
    raw_mem = attrs.get("memory_gib", attrs.get("memory"))
    if raw_mem is not None:
        parsed_mem = _parse_float_spec(raw_mem, is_cpu=False)
        if parsed_mem is not None:
            attrs["memory_gib"] = parsed_mem
    else:
        attrs["memory_gib"] = _DEFAULT_AGENT_MEMORY_GIB
        r.assumptions.append(
            f"Defaulted Agent Engine memory_gib to {_DEFAULT_AGENT_MEMORY_GIB} GiB."
        )

    # Normalize min_instances
    if "min_instances" in attrs and attrs["min_instances"] is not None:
        parsed_min = _parse_int_spec(attrs["min_instances"])
        if parsed_min is not None:
            attrs["min_instances"] = parsed_min
    else:
        attrs["min_instances"] = 0

    min_instances = int(attrs.get("min_instances", 0))

    # Normalize active_hours_per_month (honoring active_hours_per_month or runtime_hours_per_month)
    raw_hours = usage.get(
        "active_hours_per_month",
        attrs.get("active_hours_per_month", usage.get("runtime_hours_per_month")),
    )
    if raw_hours is not None:
        with contextlib.suppress(ValueError, TypeError):
            usage["active_hours_per_month"] = float(raw_hours)
    else:
        default_hours = (
            _DEFAULT_AGENT_WARM_HOURS if min_instances >= 1 else _DEFAULT_AGENT_SERVERLESS_HOURS
        )
        usage["active_hours_per_month"] = default_hours
        r.assumptions.append(f"Defaulted Agent Engine active_hours_per_month to {default_hours}.")

    # Normalize storage_gib
    raw_storage = usage.get("storage_gib", attrs.get("storage_gib"))
    if raw_storage is not None:
        with contextlib.suppress(ValueError, TypeError):
            usage["storage_gib"] = float(raw_storage)
    else:
        usage["storage_gib"] = _DEFAULT_AGENT_STORAGE_GIB
        r.assumptions.append(
            f"Defaulted Agent Engine storage_gib to {_DEFAULT_AGENT_STORAGE_GIB} GiB."
        )

    # Normalize optional operation counters from attributes/usage into usage
    for op_field in _AGENT_ENGINE_NON_NEGATIVE_USAGE_FIELDS[3:]:
        raw_op = usage.get(op_field, attrs.get(op_field))
        if raw_op is not None:
            with contextlib.suppress(ValueError, TypeError):
                usage[op_field] = float(raw_op)


def validate_vertex_ai(
    r: Resource,
    errors: list[str],
    warnings: list[str],
    unpriced: list[dict[str, Any]],
) -> None:
    """Dispatch Vertex AI validation by resource kind."""
    if r.kind == "vertex_ai_agent_engine":
        validate_vertex_ai_agent_engine(r, errors, warnings, unpriced)
        return
    validate_vertex_ai_endpoint(r, errors, warnings, unpriced)


def normalize_vertex_ai(r: Resource) -> None:
    """Dispatch Vertex AI normalization by resource kind."""
    if r.kind == "vertex_ai_agent_engine":
        normalize_vertex_ai_agent_engine(r)
        return
    normalize_vertex_ai_endpoint(r)
