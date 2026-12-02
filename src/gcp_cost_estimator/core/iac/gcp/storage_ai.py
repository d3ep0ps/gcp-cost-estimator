# SPDX-License-Identifier: Apache-2.0

import contextlib
from typing import Any

from gcp_cost_estimator.core.iac.gcp.context import ParserContext
from gcp_cost_estimator.core.model import Resource
from gcp_cost_estimator.core.validation.utils import parse_k8s_quantity


def parse_filestore_instance(
    res_id: str,
    ctx: ParserContext,
    _labels: dict[str, str],
) -> Resource:
    attributes: dict[str, Any] = {}
    tier_val = ctx.get("tier")
    if tier_val is not None:
        attributes["tier"] = tier_val
        if ctx.is_unresolved(tier_val):
            ctx.add_assumption(f"Unresolved attribute tier: '{tier_val}'")

    file_shares = ctx.attrs.get("file_shares", [])
    if isinstance(file_shares, list) and file_shares:
        fs = file_shares[0]
        if isinstance(fs, dict):
            cap = ctx.resolve(fs.get("capacity_gb"))
            if cap is not None:
                attributes["capacity_gb"] = cap
                if ctx.is_unresolved(cap):
                    ctx.add_assumption(f"Unresolved attribute capacity_gb: '{cap}'")
    elif isinstance(file_shares, dict):
        cap = ctx.resolve(file_shares.get("capacity_gb"))
        if cap is not None:
            attributes["capacity_gb"] = cap
            if ctx.is_unresolved(cap):
                ctx.add_assumption(f"Unresolved attribute capacity_gb: '{cap}'")

    for k, v in ctx.attrs.items():
        if k not in ("tier", "file_shares"):
            val = ctx.resolve(v)
            if val is not None:
                attributes[k] = val

    region = ctx.extract_region()
    if region and len(region.split("-")) == 3 and len(region.split("-")[-1]) == 1:
        region = "-".join(region.split("-")[:-1])

    quantity = ctx.extract_quantity()
    return Resource(
        provider="gcp",
        resource_id=res_id,
        service="filestore",
        kind="filestore_instance",
        region=region,
        attributes=attributes,
        quantity=quantity,
        assumptions=ctx.assumptions,
    )


def parse_vertex_ai_endpoint(
    res_id: str,
    ctx: ParserContext,
    _labels: dict[str, str],
) -> Resource:
    attributes: dict[str, Any] = {}
    for k, v in ctx.attrs.items():
        val = ctx.resolve(v)
        if val is not None:
            attributes[k] = val

    ded = ctx.get("dedicated_endpoint_enabled")
    if ded is not None:
        attributes["dedicated_endpoint_enabled"] = ded

    region = ctx.extract_region()
    quantity = ctx.extract_quantity()
    return Resource(
        provider="gcp",
        resource_id=res_id,
        service="vertex_ai",
        kind="vertex_ai_endpoint",
        region=region,
        attributes=attributes,
        quantity=quantity,
        assumptions=ctx.assumptions,
    )


def parse_artifact_registry_repository(
    res_id: str,
    ctx: ParserContext,
    _labels: dict[str, str],
) -> Resource:
    attributes: dict[str, Any] = {}
    for k, v in ctx.attrs.items():
        val = ctx.resolve(v)
        if val is not None:
            attributes[k] = val

    fmt = ctx.get("format")
    if fmt is not None:
        attributes["format"] = fmt

    region = ctx.extract_region()
    quantity = ctx.extract_quantity()
    return Resource(
        provider="gcp",
        resource_id=res_id,
        service="artifact_registry",
        kind="artifact_registry_repository",
        region=region,
        attributes=attributes,
        quantity=quantity,
        assumptions=ctx.assumptions,
    )


def _as_dict_list(val: Any) -> list[dict[str, Any]]:
    """Normalize an HCL/plan nested block value into a list of dicts."""
    if isinstance(val, dict):
        return [val]
    if isinstance(val, list):
        return [item for item in val if isinstance(item, dict)]
    return []


def _extract_resource_limits(
    limits_raw: Any, ctx: ParserContext, attributes: dict[str, Any]
) -> None:
    """Extract CPU and memory limits from a deployment_spec resource_limits map."""
    for limits in _as_dict_list(limits_raw):
        raw_cpu = ctx.resolve(limits.get("cpu"))
        if raw_cpu is not None:
            if ctx.is_unresolved(raw_cpu):
                ctx.add_assumption(f"Unresolved attribute cpu: '{raw_cpu}'")
            else:
                parsed_cpu = parse_k8s_quantity(raw_cpu, is_cpu=True)
                try:
                    attributes["vcpu"] = float(parsed_cpu)
                except ValueError, TypeError:
                    attributes["vcpu"] = raw_cpu

        raw_mem = ctx.resolve(limits.get("memory"))
        if raw_mem is not None:
            if ctx.is_unresolved(raw_mem):
                ctx.add_assumption(f"Unresolved attribute memory: '{raw_mem}'")
            else:
                parsed_mem = parse_k8s_quantity(raw_mem, is_cpu=False)
                try:
                    attributes["memory_gib"] = float(parsed_mem)
                except ValueError, TypeError:
                    attributes["memory_gib"] = raw_mem


def parse_vertex_ai_reasoning_engine(
    res_id: str,
    ctx: ParserContext,
    _labels: dict[str, str],
) -> Resource:
    """Parse google_vertex_ai_reasoning_engine into a canonical vertex_ai_agent_engine Resource."""
    attributes: dict[str, Any] = {}

    display_name = ctx.get("display_name")
    if display_name is not None:
        attributes["display_name"] = display_name

    for spec in _as_dict_list(ctx.attrs.get("spec")):
        framework = ctx.resolve(spec.get("agent_framework"))
        if framework is not None:
            attributes["agent_framework"] = framework

        for deploy_spec in _as_dict_list(spec.get("deployment_spec")):
            for int_field in ("min_instances", "max_instances", "container_concurrency"):
                val = ctx.resolve(deploy_spec.get(int_field))
                if val is not None:
                    if ctx.is_unresolved(val):
                        ctx.add_assumption(f"Unresolved attribute {int_field}: '{val}'")
                    else:
                        with contextlib.suppress(ValueError, TypeError):
                            attributes[int_field] = int(val)

            if "resource_limits" in deploy_spec:
                _extract_resource_limits(deploy_spec["resource_limits"], ctx, attributes)

    override_keys = (
        "vcpu",
        "memory_gib",
        "storage_gib",
        "min_instances",
        "max_instances",
        "location",
    )
    for override_key in override_keys:
        if override_key not in attributes:
            val = ctx.get(override_key)
            if val is not None:
                attributes[override_key] = val

    region = ctx.extract_region()
    quantity = ctx.extract_quantity()
    return Resource(
        provider="gcp",
        resource_id=res_id,
        service="vertex_ai",
        kind="vertex_ai_agent_engine",
        region=region,
        attributes=attributes,
        quantity=quantity,
        assumptions=ctx.assumptions,
    )
